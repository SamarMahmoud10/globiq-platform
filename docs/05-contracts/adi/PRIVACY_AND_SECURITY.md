# ADI-01/02 privacy and security assessment

Status: local implementation, verified with mocked services only. This is not a production security review and it claims nothing about Twilio, Meta or Google beyond what is stated below.

## 1. Data boundary

Two outbound channels are defined in [`adi/privacy.py`](../../../services/document-processor/adi/privacy.py):

| Channel | Used by | Rule |
|---|---|---|
| `notification` | a report text to the one authorised WhatsApp recipient | text only, 1000 characters at most, validated by `validate_outbound` before any provider call |
| `llm` | an external model provider (ADI-03, **not used now**) | structured payloads only, and only keys on an explicit allowlist; free text may not name files, cells, paths, people or numbers that look like identifiers |

Controls:

- **Explicit allowlists.** A report can only state what its formatter reads from the verified result: counts, categories, currency, totals, finding ids, and (detailed level only) item code plus the two compared values. Item descriptions, workbook names, company names, sheet names, cell references and SHA-256 digests of source files are never part of the text. For the `llm` channel a dict with any other key is refused.
- **Data minimisation.** The default detail level is `summary` (no item codes at all). `detailed` adds up to five findings; `--opaque-refs` replaces item codes by `ITEM-001` tokens whose reverse map stays in memory on this machine.
- **Redaction.** `redact_text` removes e-mail addresses, phone numbers, long digit runs, credential shapes and file paths. `single_line` removes control and bidirectional-override characters and neutralises `{{ }}`, so a hostile cell value cannot forge a placeholder or reorder text.
- **Placeholder assembly.** Message templates contain named placeholders; `assemble` fails when a placeholder has no value or a value has no placeholder. This is the mechanism a later LLM step must use: the model writes the sentence, local code fills in every number.
- **Outbound validation.** Refuses raw bytes, `%PDF` / ZIP markers, base64 blobs, file paths, links, credential shapes (Twilio and Google keys, JWTs, Bearer tokens, PEM key headers), e-mails, international phone numbers, long digit runs, IBANs (mod-97 checksum), card numbers (13-19 digits, grouped or not, Luhn checksum), cell references, file names, control characters, unresolved placeholders and over-length text. The refusal lists rule codes and never repeats the payload.
- **Data class.** Every message is `synthetic` or `authorized_real`. Real results must be given an explicit `--data-class`; the class is part of the approval, so an approval for synthetic text cannot send authorised-real text. `authorized_real` is a statement by the operator, not something the software verifies.

Raw PDF and Excel files never cross either channel: the formatters read the structured result, and the validator refuses file content and paths.

## 2. What the WhatsApp channel still discloses

A report that is sent is disclosed to Twilio and to WhatsApp (Meta) and appears on the recipient's phone. Twilio's console can keep message logs for the account. Treat every sent report as disclosed, send only synthetic or explicitly authorised data, and check Twilio's retention settings before the first real-data send. Counts and totals are business information; the default `summary` level minimises, it does not make them non-confidential.

## 3. Credentials and logs

- `Secret` objects never render; `config` prints `set`/`unset`; phone numbers are masked (`whatsapp:+***001`) and excluded from dataclass `repr`.
- Provider errors pass through `scrub` (known secrets, Twilio ids, API keys, phone numbers, long hex) before they are stored or printed.
- The ledger stores a hash and a masked form of the recipient, the content hash, the message id and the state. It never stores message text.
- `.env` / `.env.*` are ignored by Git; `.env.example` has empty credentials; the secret scanner (`scripts/docs_integrity/check_secrets.py`) passes on all added files.
- The CLI reads an env file only when the operator names one, and never prints its values.

## 4. SentinelX: what exists, what does not

Inspection result (repository and all local worktrees):

| Finding | Evidence |
|---|---|
| A SentinelX **web dashboard** exists | `apps/web/src/pages/dashboard/sentinel/` |
| It shows **hardcoded demo data** (alerts, "document integrity" rows, policies) and calls no service | `data.js` literals |
| No Python, API, model, rule set or tests implement SentinelX | repository search |
| Project documents classify SentinelX as **not an independent deliverable** for the first pilot, and say a monitor such as SentinelX observes and alerts but does not replace authorisation checks | `docs/04-ai-architecture/source-package/documentation/09_Historical_References/` |

Consequences, all implemented in [`adi/security_contract.py`](../../../services/document-processor/adi/security_contract.py):

- **No prompt-injection detector was written.** It would duplicate SentinelX, and none was asked for.
- The integration is a **contract**: `SecurityGate.inspect(GateRequest) -> SecurityVerdict(allow | block | human_review | unavailable)` for text going to a model, text coming back, and tool requests.
- The only gate today is `UnavailableGate`, which answers `unavailable`. `GeminiAdapter` treats anything except `allow` as "do not send", so an LLM-enabled flow cannot run until a real SentinelX (or an approved substitute) implements the contract.
- `SENTINELX_STATUS` records `executable_component_found: false` and an empty capability list on purpose, so nothing downstream can claim a capability that does not exist.

Untrusted-content note: cell text and PDF text are attacker-influenced data. ADI-03 keeps them out of model prompts entirely (opaque references, closed vocabularies, a vault built from the whole result) and makes the model request local tools instead of reading files.

**Update for ADI-03 (re-inspected 2026-12-28): the finding above is unchanged.** The `SecurityGate` contract is now called at every model boundary (request, answer, tool request); the SentinelX slot is optional and holds `UnavailableGate`, whose answer is recorded in every run record and never counted as a pass. A deterministic `StructuralPolicyGate` checks provenance only and detects nothing. SentinelX support for Excel content or tool outputs is **not claimed**. Full assessment and required future work: [ADI03_REFLECTION.md](ADI03_REFLECTION.md) section 5.

## 5. Notification integrity

Recipient authorisation, approval bound to content, dry run, duplicate prevention, ambiguous-outcome handling, message-id tracking and sanitised errors are implemented in `adi/notifications/` and covered by `adi/tests/test_notifications.py`; the requirement-by-requirement table is in the "Notification reliability" section of this folder's `README.md`, (also covered by the `test_hardening_*.py` files: interrupted sends, out-of-order status, ledger failures).

## 6. Residual risks

- Approval is a digest the operator copies from the preview. It proves the operator saw that text; it does not authenticate who the operator is. Anyone with the machine, the env file and the command line can send.
- The ledger is a local file: deleting it re-enables a send. It is a safety net against accidental repeats, not a security control.
- The outbound validator is pattern-based. It cannot know that a free-text value is confidential; keeping free text out of the report (summary level) is the real control. It does not detect national-format phone numbers shorter than 13 digits (they cannot be told apart from PO numbers), company names, or addresses.
- The detailed PDF level states the two compared raw values, which can be a party name or an address. `--opaque-refs` withholds every text value that does not start with a digit; without it the operator is deciding to disclose those values by choosing `detailed` and `authorized_real`.
- The Excel result carries no synthetic attestation, so nothing stops an operator labelling real data `synthetic`. For PDF the agent's own attestation is required for the `synthetic` label.
- Twilio sandbox rules (join phrase, 24-hour window, rate limit) are enforced by Twilio, not here; the code only reports Twilio's answer.

## 7. Model boundary (ADI-03)

The external model receives only generic workflow types, block names, opaque finding and evidence references, categories, statuses, rule codes, counts of findings and approved placeholder names; never a file, a value, an item, a party, a file name or a credential. Four independent layers (no payload key can carry a value; a closed vocabulary per key; a vault built from the whole result with canary tests; an attested-request gate) apply to every request and every tool result, and the final report passes the existing notification policy and approval path unchanged. Details and the residual risks (finding-level categories and statuses are disclosed to the provider; counts are not secret; small whole numbers are protected structurally): [ADI03_REFLECTION.md](ADI03_REFLECTION.md) sections 4 and 12.
