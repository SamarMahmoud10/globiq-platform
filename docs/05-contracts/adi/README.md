# ADI-01 / ADI-02: verified Excel and PDF reports with approved WhatsApp delivery

Status: implemented locally, verified with mocked services and synthetic data only. **No LLM is used anywhere in this phase and none can be reached from any ADI command.** No live WhatsApp message has been sent. Not production ready.

Code: [`services/document-processor/adi/`](../../../services/document-processor/adi/) (run from `services/document-processor`). It only **reads** the structured results of the existing agents; the Excel engine, the NLP stages and the Local Document Agent are unchanged.

## Flow

```
Existing agent        Structured output            Deterministic            Report            Notification            Approved          Twilio
(Excel engine /  ->   reconciliation.json /   ->   verification       ->   formatter    ->   policy              ->  delivery      ->  WhatsApp
 Local Doc Agent)     report.json                  (adi/reports/*)          (en / ar)         (adi/notifications)     (digest +--send)  Sandbox
```

A failed verification stops the chain before any text exists. A refusal by the policy stops it before any provider is called. Each stage is independent of every other; verification never depends on a formatter or on a model.

## Components

| Component | File | Responsibility |
|---|---|---|
| Configuration | `adi/config.py`, `adi/secret_values.py` | environment settings with safe defaults; credentials that cannot print ([CONFIGURATION.md](CONFIGURATION.md)) |
| Privacy boundary | `adi/privacy.py` | allowlists, minimisation, redaction, opaque references, placeholder assembly, outbound validation ([PRIVACY_AND_SECURITY.md](PRIVACY_AND_SECURITY.md)) |
| LLM adapter | `adi/llm.py` | provider-independent interface, Gemini adapter (lazy `google-genai`), disabled by default, **never called in ADI-01/02** |
| SentinelX contract | `adi/security_contract.py` | the gate an LLM flow will need; documents that no SentinelX implementation exists |
| Excel verification and report | `adi/reports/excel.py` | 17 independent checks on `xl-reconciliation-result/0.1` (18 when the workbooks are supplied), then the WhatsApp text |
| PDF verification and report | `adi/reports/pdf.py` | 13 checks on `local-agent-report/1`, then the WhatsApp text |
| Notification layer | `adi/notifications/` | `Message`, `Approval`, providers (mock, dry-run, Twilio WhatsApp), policy service, local ledger |
| Delivery and CLI | `adi/delivery.py`, `adi/__main__.py` | the whole flow behind `python -m adi` |
| Synthetic inputs | `adi/demo.py`, `adi/fixtures/` | reference-shaped Excel pair generated on demand; one PDF `report.json` from the bundled synthetic PDFs |
| Future phases | `adi/extension_points.py` | Protocols only (ADI-03 reflection, ADI-04 local tools, ADI-05 gate); nothing implemented |

## Verification (what is re-derived before a report exists)

Excel (`verify_excel_result`): required keys and finding fields; schema; `llm_used` is false; no approval or settlement authority; content digest recomputed; finding ids unique and sequential; every headline count recomputed from the findings; category counts; matched-record count and that no matched item is also a mismatch; **every difference recomputed as B minus A in exact decimals**; one declared currency (or totals withheld); currency on every monetary finding; **every financial total recomputed per rule**; the engine's own evidence self-check; primary evidence cells on every mismatch; and, when the two workbooks are supplied (`--workbooks A B`), every evidence cell re-verified against the file bytes. Ambiguous, not-comparable, requires-review and data-quality findings, and withheld currency, are not failures: they are reported as open items.

PDF (`verify_pdf_report`): schema, content digest, no authority granted, both documents identified, comparison schema, finding ids, outcome counts recomputed, no mismatch whose normalised values are equal, evidence id and a located evidence status on every compared value, both documents fully processed. A comparison that was refused is reported as "no comparison was produced".

Any failed check raises `ReportRefused`; the CLI prints the failing check ids and exits with code 2.

## Reports

Separate formatters, no shared wording about money. Options: `--lang en|ar`, `--detail summary|detailed`, `--max-findings`, `--opaque-refs`, `--data-class`. The text is at most 1000 characters (Twilio accepts 1600; a 1024 limit is quoted for non-template WhatsApp bodies, so 1000 is used); optional lines are dropped whole and counted ("+N more in the full report"); if the mandatory lines alone do not fit, the report fails instead of truncating. Amounts keep exact decimals and are padded, never rounded, to the currency's minor units (KWD 3, USD 2). Findings are always "recorded differences", never losses, claims or settlements. Previews: [REPORT_PREVIEWS.md](REPORT_PREVIEWS.md).

## Notification reliability

| Requirement | Behaviour | Test |
|---|---|---|
| Recipient authorisation | only `TWILIO_WHATSAPP_TO`; any other recipient is `REFUSED_UNAUTHORIZED_RECIPIENT` before the provider | `test_unauthorised_recipient...`, `test_no_authorised_recipient...` |
| Approval bound to content | `--approve <12+ hex of the digest>`; the approval holds digest, recipient and data class, so edited text, another recipient or another data class is refused | `test_approval_is_required_and_bound...` |
| Dry run | `NOTIFICATION_DRY_RUN=true` beats every provider name; renders, sends nothing, writes no ledger entry | `DryRunTests` |
| Duplicate prevention | atomic ledger claim per provider, recipient and content digest; a second send is `DUPLICATE_BLOCKED` | `test_same_content...` |
| Timeouts | bounded HTTP timeout (15 s), no SDK retries; a timeout or reset is `AMBIGUOUS` | `test_timeouts_and_dropped_connections...` |
| Safe retry | only HTTP 429 (definitely not processed), at most 2 retries with 1 s and 3 s backoff; **never** after a timeout, reset or 5xx | `test_rate_limit_...`, `test_ambiguous_outcome_is_never_retried...` |
| Ambiguous outcomes | stay blocking; the operator checks the Twilio console and runs `python -m adi resolve --key K --sent` or `--not-sent` | `test_operator_resolution...` |
| Message id | stored in the ledger; `python -m adi list` | `test_message_id_...` |
| Acceptance is not delivery | `ACCEPTED` until a status query or callback says `delivered` or `read`; `sent` stays accepted; a late `queued` cannot undo `DELIVERED` | `StatusTests` |
| Status | local query: `python -m adi status --key K` (fetches the message by id) | `test_status_query...` |
| Callback authenticity | `NotificationService.apply_status_callback` verifies Twilio's HMAC-SHA1 signature (checked against Twilio's documented vector and, when the SDK is installed, against `RequestValidator`). No HTTP endpoint ships, because a public URL would be needed | `CallbackTests` |
| Sanitised errors | credentials, ids, numbers and keys are scrubbed; Twilio codes 63015, 63016, 21211, 20003 add a plain-language hint | `test_errors_are_sanitised` |

## Command reference

```
python -m adi config
python -m adi preview excel --demo        | preview excel --result reconciliation.json --workbooks A.xlsx B.xlsx --data-class authorized_real
python -m adi preview pdf   --demo        | preview pdf   --report report.json --data-class synthetic
python -m adi send    excel|pdf <source> --approve <digest> [--send]
python -m adi smoke-test [--kind excel|pdf] [--lang ar] [--detail detailed] --approve <digest> [--send]
python -m adi status --key <ledger key>   |  list  |  resolve --key <ledger key> --sent|--not-sent
```

Exit codes: 0 done (or simulated), 2 refused (disabled, recipient, outbound policy, duplicate, failed verification), 3 not approved, 4 provider failed or ambiguous, 64 configuration or usage.

Setup and the first live test: [TWILIO_SANDBOX_GUIDE.md](TWILIO_SANDBOX_GUIDE.md). Results, limits and open decisions: [ACCEPTANCE_AND_LIMITATIONS.md](ACCEPTANCE_AND_LIMITATIONS.md).
