# ADI-01 / ADI-02: results, acceptance checklist, limits and open decisions

> **ADI-03** (Gemini integration, reflection, controlled tools) is documented separately in [ADI03_REFLECTION.md](ADI03_REFLECTION.md), with its own acceptance matrix, limits and decisions (D-ADI03-01..05). Nothing below was marked as passed because of it: **the ADI-02 live Twilio acceptance is still not done.**

Everything below was measured on this machine; nothing is estimated. No request reached Twilio or Google at any point. "Verified" means verified with mocked services and synthetic data.

**Updated by the engineering review of 2026-12-28** (new branch `feat/adi-01-02-hardening`, because pull request #100 had already merged): the figures below are the post-review figures; what the review found and changed, with severities and a requirement-by-requirement traceability, is in [ENGINEERING_REVIEW_2026-12-28.md](ENGINEERING_REVIEW_2026-12-28.md). Live Twilio delivery remains **not verified**.

## 1. Test results

Python `D:\anaconda\python.exe` (3.14.6; the ADI tests also pass on 3.10), run from `services/document-processor`. The original implementation was built on `origin/main` at `6119461`; the review is based on `251991a` (the merge of that implementation).

| Suite | Command | Result |
|---|---|---|
| New ADI tests | `python -m unittest discover -s adi/tests -t .` | **204 tests OK** (125 at the original delivery; 1 skipped when the Twilio SDK is absent, because the official-validator comparison needs it; **0 skipped, 204 OK** in a scratch venv with `twilio` 9.14.1 and `google-genai` 3.12.0) |
| Excel engine (existing) | `python -m unittest discover -s excel_reconciliation/tests -t .` | 57 OK, before and after the ADI code was added |
| Local Document Agent security and boundaries (existing) | `... -s local_agent/tests -p "test_security_and_boundaries.py" -t .` | 33 OK |
| Local Document Agent Excel flow (existing) | `... -p "test_excel_flow.py" -t .` | 11 OK |
| NLP pipeline, Stages 01 to 08 (existing) | `python -m pytest ragab_nlp -q` | 1073 passed, 1 skipped, **1 failed**: `test_the_seven_stages_and_their_configuration_are_unchanged` (Stage 08 snapshot). It fails the same way on its own on the unchanged tree; it is the already-recorded failure that was deferred and is not touched here |
| PDF end to end (existing) | `python -m local_agent run --first-sample inv_base --second-sample ps_short9 --declare-synthetic` | completed, comparison `potential_mismatch`; its `report.json` is the PDF fixture |

`git diff` against `origin/main` shows no change to `excel_reconciliation/`, `local_agent/` or `ragab_nlp/`; the ADI test `test_excel_engine_output_is_identical_with_and_without_adi_imported` also checks that the engine digest is unchanged.

No real network: every ADI test runs with `socket.connect`, `connect_ex`, `create_connection` and `getaddrinfo` replaced by a function that fails the test. Twilio and Gemini are replaced by fakes with the SDKs' real call shapes (the real signatures were inspected in the scratch venv).

Repository pre-push checks (`CLAUDE.md`), run on the final tree: the 29 `scripts/docs_integrity` unit tests and `check_source_inventory`, `check_embedded_manifests`, `check_source_pins`, `check_links`, `check_secrets`, `check_files` all pass. `tests/harness/run.py` was run with `D:\anaconda\python.exe` and **does not pass here**: `test_running_python_is_supported` fails (this Python is not the pinned toolchain) and symlink tests are `BLOCKED_ENV`. That is an environment block, not a pass; run the harness under the pinned `.venv` before pushing. No harness file was changed.

## 2. Excel reconciliation: reproduction of the historical case

Historical observation (reference only, not an expected output): 97 matched items, two quantity discrepancies, two financial discrepancies, a system figure of 52 KWD, a manual figure of 53 KWD, an unresolved 1 KWD.

**Not reproduced end to end. A blocker, reported rather than worked around.**

| Fact | Evidence |
|---|---|
| The two workbooks exist locally in the Git-ignored `globiq-platform\Excel_data\` (and `D:\Downloads`) | file digests match |
| The only saved run on them (11 Dec 2026, 16:56, committed engine `xl-recon/0.1.0`) has no declared currency and unresolved event kinds. Its result: 112 findings, 0 fully matched, 102 unresolved, financial totals withheld | `agent_ws\xl_runs\xrun_99cd...` |
| The committed engine on `origin/main`, given those saved confirmations plus `KWD` declared for both workbooks: the same 112 findings, 0 fully matched, totals 0 | diagnostic run, aggregates only |
| The **uncommitted** financial work in `D:\gq_excel_wt` (about 26 modified files and new `financial.py`, `outcomes.py`; not on any branch), run read-only on the same inputs and confirmations: **2 quantity discrepancies** and a derived outstanding exposure with a **positive total of 52 over 2 items**, status `PENDING_BASIS`. 97 items remain `AMBIGUOUS` | diagnostic run, aggregates only |
| The tester's real confirmations (which dated columns are receipts, schedules or returns; outstanding valuation basis; currency attestation) were given in the browser UI and were **not stored**; the workspace is temporary | no file records them |

Reading: the 52 and the "two quantity" observation are consistent with the uncommitted engine, but the "97 matched" depends on confirmations that exist only in the owner's memory, and the "53 manual / 1 KWD" figure appears nowhere in the data this work could reach. Nothing was adjusted to match; no number from the manual observation appears in any template or test expectation.

What was done instead (as instructed): a **clearly labelled synthetic regression fixture** (`adi/demo.py`: 101 synthetic items; two received-quantity differences; two PO-amount differences of +30.250 and +21.750 in a declared test currency `KWD`). The existing engine, unchanged, gives 97 fully matched, 2 quantity, 2 monetary, +52.000 gross 52.000, evidence 24 of 24 verified. This proves the chain handles that shape and three-decimal precision; it says nothing about the real case.

To finish the real reproduction the owner must either commit the financial work (so one contract exists) and re-run the UI with the confirmations, or save the confirmations (`mapping_request.json`) from the run that produced the 97/2/2/52 observation.

## 3. Acceptance checklist

Legend: **Done** = implemented and verified with mocks or synthetic data. **Partly** = implemented, with a stated gap. **Not done** = not possible or not authorised in this phase.

### ADI-01

| Item | Status |
|---|---|
| Repository discovery, working tree, baseline tests recorded | Done (sections 1 and 2; final report) |
| Provider-independent LLM adapter, Gemini via official `google-genai`, all six `LLM_*` settings | Done (`adi/llm.py`, `adi/config.py`) |
| No hardcoded model; `LLM_ENABLED=false` default; works with no key | Done (tests: defaults, `test_enabled_but_unconfigured_is_refused`) |
| No live Gemini request in ADI-01/02 | Done: no command reaches the adapter; test patches `build_llm` and `generate` to fail if called |
| Shared notification interface: mock, dry-run, Twilio WhatsApp (official SDK) | Done |
| All eight notification settings; defaults disabled, dry-run, approval | Done |
| `.env.example` without credentials; secrets excluded from Git and logs | Done (`.env.example` test; `Secret`; `scrub`; secret scanner OK) |
| Privacy boundary: allowlists, minimisation, redaction, opaque references, placeholder assembly, outbound validation | Done (`adi/privacy.py`, tests) |
| Raw PDF/Excel never sent to an external LLM | Done by construction (validator refuses file content and paths; the LLM channel accepts allowlisted structured keys only) |
| SentinelX inspected, reused, no duplicate detector, capabilities documented honestly | Done as a **contract**; **no SentinelX implementation exists to reuse** (PRIVACY_AND_SECURITY.md section 4) |

### ADI-02

| Item | Status |
|---|---|
| Flow: agent output, deterministic validation, formatter, notification policy, approved delivery, Twilio | Done (`adi/delivery.py`) |
| No LLM in the phase | Done |
| Excel verification: calculations, matched records, quantity differences, currency, evidence, completeness, unresolved | Done (17 checks, 18 with workbook re-check); malformed or non-finite input is refused cleanly (`STRUCTURE_READABLE`) |
| PDF verification: consistency with the agent's own result | Done (14 checks plus the data-class label check): overall category and review flag against the findings, synthetic label against the agent's attestation; refused and unsupported pairs produce a "no comparison" report |
| Verification independent of any future LLM step | Done (no model imports; runs on the result alone) |
| Separate Excel and PDF formatters, concise, WhatsApp-readable, generated from results, language option | Done (en, ar; summary/detailed) |
| No unsupported commercial conclusions | Done (wording test; "recorded differences, not confirmed losses") |
| Exact decimals and currency precision | Done (`fmt_amount`, tests) |
| Manual smoke-test command; no automatic live message | Done (`python -m adi smoke-test`; needs config, digest and `--send`) |
| No paid resources | Done: none created |
| Sandbox restrictions documented (join, 24-hour window, rate, length) | Done, from Twilio's documentation (TWILIO_SANDBOX_GUIDE.md); **not exercised live** |
| Recipient authorisation, content-bound approval, dry run, duplicate prevention, timeouts, safe retry, ambiguity, message ids, status, sanitised errors | Done (README table; tests). Review additions: an interrupted or killed send is resolvable, status updates cannot move backwards, an unusable ledger sends nothing |
| Provider acceptance distinguished from delivery | Done (`ACCEPTED` vs `DELIVERED`; CLI prints "confirmed delivery: YES" only for delivered/read) |
| Callback authenticity | Partly: signature verification implemented and tested; **no HTTP endpoint** (needs a public URL). Local status query is the supported path |
| Excel case reproduced from the real files | **Not done**: blocked (section 2) |
| Live Twilio send | **Not done** by instruction; awaits the owner's credentials and explicit go-ahead |
| Clean Git history, push by owner | Done: the original implementation was two commits (merged as #100); the review is a series of atomic commits on `feat/adi-01-02-hardening`, pushed by the owner |

## 4. Known limitations

- **Contract target.** The verifier and formatter read `xl-reconciliation-result/0.1` as committed on `origin/main`. Run on the newer, uncommitted engine's output it fails closed (`COUNTS_MATCH_FINDINGS`, `FINANCIAL_TOTALS`, `EVIDENCE_PRESENT`): that engine reports headline counts that exclude clarifications and a new per-type financial structure. Once the financial work is committed, the verifier and the "amounts" block of the formatter need one small update and tests. This is the safe direction (no report) but it will block the real demonstration until done.
- **Verification mirrors engine logic.** Count recomputation re-implements the engine's counting rules; a deliberate engine change to those rules requires the matching change here.
- **Live behaviour unverified.** Twilio and Google were never contacted. SDK call shapes, status values and error codes come from the installed SDKs' signatures and Twilio's documentation. The first live test may reveal differences (for example sandbox status naming or timing).
- **24-hour window and templates.** Free-form text only works within 24 hours of the recipient's last message to the sandbox. Business-initiated messages outside it need approved templates; none are implemented.
- **Ambiguous delivery needs a human.** After a timeout nothing is retried and the operator must check the Twilio console.
- **Local ledger.** One machine, one file per key; deleting it removes the duplicate protection.
- **Arabic wording** was written by the implementer and has not been reviewed by a native business reviewer; numbers and structure are shared with the English text.
- **PDF side** covers the Local Document Agent's `local-agent-report/1` for synthetic pairs only. `MATCH` findings whose normalised values differ are reported as open items rather than failures, because the comparison engine may legitimately match with explanations.
- **Dependencies.** `twilio` is needed only for a real send (`pip install twilio`); `google-genai` only for ADI-03. Neither is added to a lock file (none exists for this service, and `requirements.lock` is not touched).
- **Length budget.** 1000 characters is a conservative choice between Twilio's 1600 and a quoted 1024 for non-template WhatsApp text; not confirmed with a live send.
- **Raw values in the detailed PDF level.** The two compared values can be a party name or an address; only `--opaque-refs` withholds text values. Short national-format phone numbers (under 13 digits) and company names are not detectable by pattern.
- **Synthetic label for Excel.** The Excel result carries no attestation, so the data class is the operator's statement alone (PDF requires the agent's own attestation for `synthetic`).
- **Intermediate commit.** `7669148` alone fails `check_secrets` (public sample token and key-header literals in a test); `fa48e41` and everything after it pass.
- **Security-sensitive scope.** This is not Backend work and touches no authorisation, tenancy or Backend state.

## 5. Open decisions for the owner

| Id | Decision |
|---|---|
| D-ADI-01 | Which Excel engine contract does the demonstration use: commit the financial rework first (then update the verifier), or demonstrate on the committed engine? |
| D-ADI-02 | Real-data policy: who may declare `authorized_real`, for which workbooks, and Twilio message-log retention before any real-data send |
| D-ADI-03 | SentinelX: no implementation exists. Build it, name a substitute, or accept that ADI-03 cannot enable a model until the gate exists |
| D-ADI-04 | Gemini model choice and the data policy for sending anything to Google (ADI-03) |
| D-ADI-05 | Whether a manual-versus-system reference comparison (the 53 vs 52 case) should become a product feature |
| D-ADI-06 | Status callback hosting (public URL) or keep the local status query only |
| D-ADI-07 | Commit trailer: `CLAUDE.md` says to end commits with the session's attribution trailer; the saved working preference is none. These commits carry none |
| D-ADI-08 | Location of `.env.example` (`services/document-processor/` here, not the repository root) |

## 6. Readiness for ADI-03 (Gemini integration and reflection)

Ready: the adapter, its refusal conditions, the outbound allowlist for the `llm` channel, placeholder assembly, the gate contract, the extension Protocols, and independent verification that can re-run after any model-assisted rewrite.

Not ready, and blocking: (1) no SentinelX or substitute behind `SecurityGate`, so an enabled model cannot be called by design; (2) no chosen model and no approved data policy for Google; (3) the Excel contract question (D-ADI-01); (4) no live Twilio evidence yet, so reports have not been seen on a phone; (5) no evaluation set for model-written wording versus verified numbers. Assessment: **conditionally ready to start design of ADI-03; not ready to enable a model.**
