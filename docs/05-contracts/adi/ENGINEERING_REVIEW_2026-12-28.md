# ADI-01 / ADI-02: engineering review, hardening and completion pass (2026-12-28)

Scope: the code merged by pull request #100 (`4dd0d0f`, `fbdae23`; merge commit `251991a`), reviewed requirement by requirement against the repository, not against earlier reports. Mocked services and synthetic data only: **no Twilio request and no Gemini request was made, and no live WhatsApp message was sent.** Live delivery is therefore **not verified**.

## 1. Starting state and branch

`origin/main` already contained both ADI commits (pull request #100 was merged), so the old feature branch could not carry further work into that pull request. This pass is on a new branch, `feat/adi-01-02-hardening`, created from `origin/main` (`251991a`). The merged commits and the old branch were not touched, and nothing was amended, reset or force-pushed.

## 2. Method

Every module of `adi/` was read; the two verifiers were swept with single-field mutations (delete, null, NaN, wrong type, empty list, empty object, at every path: 3,018 for the Excel result and 2,913 for the PDF report in the final test); the PDF verifier and formatter were run over **eight further real Local Document Agent reports** (a clean match, a match with a missing value, a mismatch, an over-receipt, a not-comparable pair, a credit note over its invoice, a refused document and an unsupported pair) instead of the one fixture used before; the privacy gate was probed with realistic sensitive strings; the CLI was driven with operator mistakes; the dependency graph was inspected; all existing suites were rerun.

## 3. Findings

| Id | Severity | Workstream | Finding | Status |
|---|---|---|---|---|
| F-01 | **High** | WS-13 | A send interrupted by Ctrl+C, or a process that died after claiming the key, left the ledger entry `ATTEMPTING`: it blocked every resend and `resolve` accepted only `AMBIGUOUS`, so the operator had no way out | fixed, `de6a526` |
| F-02 | **High** | WS-10, WS-14 | A **refused document or an unsupported pair** crashed the PDF formatter with `AttributeError`: the engine still emits a comparison envelope (pair null, nothing compared), and the formatter tested only for a missing envelope. Found only by running real reports; the single fixture used before never exercised it | fixed, `8f690e8` |
| F-03 | Medium | WS-14, WS-09 | In the first, ad-hoc sweep about 235 malformed Excel results and about 118 malformed PDF reports ended in `KeyError`, `TypeError` or `AttributeError` tracebacks; `NaN` and `Infinity` were accepted as decimals. (They failed closed, because no text was produced, but not cleanly.) | fixed, `6ea680d` |
| F-04 | Medium | WS-06 | The outbound gate passed a grouped IBAN, a grouped or dashed card number, a link, a JWT, a Bearer token and a PEM key header on both the WhatsApp and the LLM channel | fixed, `7669148` |
| F-05 | Medium | WS-09, WS-10, WS-12 | PDF verification did not check the overall category or the human-review flag against the findings; a message could be labelled "synthetic test data" for a report the agent never attested as synthetic | fixed, `fbd6d1b` |
| F-06 | Medium | WS-13 | Status updates were not monotonic: a late `queued` or `sent` callback overwrote `delivered`/`read` provider status, and a contradictory late terminal answer could flip a recorded failure | fixed, `ced8588` |
| F-07 | Medium | WS-05, WS-16 | A mistyped Account SID (an API key SID, a message SID) or the same number as sender and recipient surfaced only as an opaque failure after a request; `config` gave one generic line instead of naming what blocks a send | fixed, `a5a3d7b` |
| F-08 | Low | WS-14 | A missing `--env-file`, a missing workbook, a negative `--max-findings` (it silently sliced the wrong rows) and an unusable state folder ended in tracebacks or wrong output | fixed, `5241ddb` |
| F-09 | Low | WS-11, WS-06 | Excel said "not confirmed losses" only, so a quantity difference could read as a physical shortage; PDF detailed lines cut the check label mid-word, left an empty side blank and disclosed party names even with opaque references | fixed, `270c604` |
| F-10 | Low | WS-16 | No single page of PowerShell commands; one sentence in the privacy document still referred to a commit that had already merged | fixed, `0a62df3`, `451c19b` |
| F-11 | Low (self-inflicted) | WS-15 | The privacy tests added by `7669148` carried a public sample JWT and PEM header literals, which `check_secrets.py` rightly refuses | fixed, `fa48e41`; **`7669148` alone fails the scanner, every commit after it passes** |
| F-12 | Informational | WS-07 | SentinelX still has **no executable implementation** (web dashboard with hardcoded demo data, plus planning text). Re-verified on the merged tree. Only the contract and the "unavailable" gate exist | open: owner decision D-ADI-03 |
| F-13 | Informational | WS-09 | The real 97 / 2 / 2 / 52 KWD case is still **not reproducible**: the tester's UI confirmations were never saved, and the engine's financial rework is still uncommitted in another worktree (not on `main`) | open: owner decisions D-ADI-01, D-ADI-02 |
| F-14 | Informational | WS-15 | `tests/harness/run.py` cannot pass on this machine (Python 3.10 and 3.14 only; the repository pins 3.12 to 3.13): `BLOCKED_ENV`, which is not a pass | open: run under the pinned `.venv` before merging |

Reviewed and **found correct, no change**: dependency direction and lazy SDK imports (now enforced by `test_architecture.py`); no command can reach the LLM; `Secret` never renders; `NOTIFICATION_DRY_RUN` beats every provider name; approval bound to digest, recipient and data class; atomic ledger claim; safe retry only for HTTP 429; timeouts and 5xx are ambiguous and never retried; Twilio callback signature (matches Twilio's documented vector and the official validator); exact decimal arithmetic and currency precision in the Excel verifier; the Excel engine, the Local Document Agent and the NLP stages are byte-for-byte unchanged (`git diff` against `origin/main` shows only `adi/` and `docs/05-contracts/adi/`).

## 4. Requirement traceability

Legend: **V** implemented and verified (mocked or synthetic); **T** implemented but was insufficiently tested before this review; **P** partially implemented; **I** incorrect before this review; **B** blocked by something outside this repository.

| Requirement | Class | Evidence |
|---|---|---|
| Validated configuration, safe defaults, no real `.env` read | V | `test_config_privacy_llm.py`; `.env.example` test; `config` blockers (`test_hardening_twilio.py`) |
| Secure credential handling, sanitised logs | V | `Secret`, `scrub`; tests for repr, errors, status, tokens (`test_hardening_privacy.py`) |
| Provider-independent LLM adapter, Gemini via `google-genai`, model and key external, disabled | V | `llm.py`; fake client tests; `test_architecture.py` (no command imports it) |
| No live Gemini request in ADI-01/02 | V | architecture test; no network in any test |
| Shared notification interface, mock, dry-run, Twilio (official SDK) isolated | V | `notifications/`; SDK imported only in `providers.py` (architecture test) |
| Twilio authentication, address format, message construction, timeouts, status | T, then V | request shape, address spellings, SID and number checks added (`test_hardening_twilio.py`) |
| Privacy gateway: allowlists, redaction, opaque references, placeholders, validation | T, then V | IBAN, card, link, token refusals added (`test_hardening_privacy.py`) |
| Separate outbound policy for WhatsApp | V | `CHANNEL_NOTIFICATION` vs `CHANNEL_LLM` |
| SentinelX reused, no duplicate detector, boundaries documented | B | contract only; no implementation exists to reuse (F-12) |
| Excel integration does not modify reconciliation | V | engine files unchanged; digest-equality test |
| Excel financial verification, exact decimals, currency, evidence, unresolved | V (T for malformed input) | 17 / 18 checks; mutation sweep (`test_hardening_reports.py`) |
| Real Excel case reproduced | B | F-13; synthetic reference-shaped fixture used and labelled |
| PDF integration with existing contracts | I, then V | refused and unsupported reports (F-02); assessment and attestation checks (F-05); eight real reports verified |
| WhatsApp report quality, evidence-grounded, unresolved stated, length bound | V | `REPORT_PREVIEWS.md` regenerated; `test_hardening_wording.py` |
| Documentary vs confirmed shortage or loss | T, then V | wording extended (F-09) |
| Recipient authorisation, approval bound to content | V | `PolicyTests` |
| Persistent duplicate prevention, message ids, state transitions | T, then V | interrupted sends and ordering (F-01, F-06) |
| Safe retries, ambiguous outcomes never blindly retried | V | `DuplicateAndRetryTests`; Ctrl+C now ambiguous |
| Failure handling: credentials, configuration, provider, malformed, incomplete, unsupported, unavailable | I/T, then V | F-02, F-03, F-07, F-08 |
| Mocked tests, no network, no credit | V | socket-level guard in every test |
| Local demonstration commands | T, then V | `LOCAL_DEMONSTRATION.md` |
| Callback authenticity | P | signature verification implemented and tested; no HTTP endpoint (needs a public URL); local status query is the supported path |
| Live Twilio delivery | B | needs the owner's credentials and an explicit decision; **not performed** |
| Extension points only for ADI-03/04/05, no framework | V | `extension_points.py` (Protocols); no LangGraph, CrewAI or AutoGen |

## 5. Test results (after the last commit)

| Suite | Result |
|---|---|
| ADI (`adi/tests`) | **204 OK, 1 skipped** (the official-validator comparison needs the Twilio SDK). **204 OK, 0 skipped** in a scratch environment with `twilio` 9.14.1 and `google-genai` 3.12.0 installed (still no network: the guard is in every test). Also 204 OK on Python 3.10 |
| Excel engine | 57 OK |
| Local Document Agent security and boundaries | 33 OK |
| Local Document Agent Excel flow | 11 OK |
| NLP stages 01 to 08 (`pytest ragab_nlp`) | 1073 passed, 1 skipped, **1 failed**: `test_the_seven_stages_and_their_configuration_are_unchanged`, the known Stage 08 snapshot failure that predates ADI (identical to the baseline before this review) |
| `scripts/docs_integrity` unit tests | 29 OK |
| `check_source_inventory`, `check_embedded_manifests`, `check_source_pins`, `check_links`, `check_secrets`, `check_files` | all OK on the final tree |
| `tests/harness/run.py` | not a pass: `BLOCKED_ENV` (unsupported Python); needs the pinned `.venv` |

ADI grew from 125 to 204 tests. Every new test uses mocks or bundled synthetic data under the same no-network guard.

## 6. What this review did not and could not establish

Nothing was sent through Twilio and the live status values, error codes and timing are as documented by Twilio, not observed. Twilio's sandbox rules were not re-checked in this pass. The Arabic wording has not been reviewed by a native business reader. The `authorized_real` data class remains an operator statement; the Excel result has no way to contradict it. SentinelX, the Gemini model choice and data policy (ADI-03), and the Excel contract decision stay open (see [ACCEPTANCE_AND_LIMITATIONS.md](ACCEPTANCE_AND_LIMITATIONS.md)).
