# WP-M2-02 — VS-001 increment 1: email sign-in and the session

**Status: DRAFT. The product suites are NOT RUN on this change.** Nothing here is a verification, an approval or a risk acceptance. The Founder / Backend Lead records those in a dated PR comment and the ledger (FLV-3, FLV-4). GQ-12 is NOT_PERFORMED (not required under v1.1). VS-001 stays incomplete until every layer is integrated and independently verified.

Branch `feat/vs-001-authenticated-workspace`, on the contract baseline `26fda9b`. Contract: VS-001 v1.0.2, IC-EP01-SESSION v3.1.0. The contract files are unchanged.

## Results

| Check | Class | Result |
| --- | --- | --- |
| `tests/integration/vs001_session` (routes, 128 order cases, invalid examples, waits, proxy source, cookies) | contract test, no database | passed on this machine, 20 tests |
| `live_smoke.py` against `scripts/dev/identity_server.py` | local developer check, real HTTP and PostgreSQL 17 | passed, 263 checks |
| Account services, constraints, races, limits, migration 0018 forward, reverse and populated refusal | local developer check, throwaway PostgreSQL 17 | passed, 36 checks; the script is not in the repository |
| `wp_m2_02/run.py`: 18 identity cases, 6 account cases, migration 0018 proof | product suite, **hosted CI only** | **NOT RUN** |
| Every other suite in `backend-harness.yml` that signs in | product suite, **hosted CI only** | **NOT RUN** |

`backend-harness.yml` starts for a pull request, for a push to `main`, or by hand. A push of this branch alone starts nothing. The hosted results need a Draft PR or a manual run on the final head.

The edited suites were loaded here without running a case. 24 of 30 runners load with their cases. The other 6 (`wp_m3_08`, `wp_m3_09`, `wp_m3_10`, `wp_m3_12`, `wp_m4_01`, `wp_s09_03`) could not be loaded this way, with the same import error on the baseline `26fda9b`.

The commits `eb6d0ec` and `ff5840f` belong together: between them, the old routes call services that no longer exist.

A local developer check is not product evidence. On this machine the product runners stop with `BLOCKED_ENV` by design, and that gate was not bypassed.

Suites that must pass in hosted CI before a merge, because this change edits their sign-in or their migration proof: `wp_m2_02` to `wp_m2_06`, `wp_m3_01` to `wp_m3_12` (with `o22`, `s2`), `wp_m4_01`, `wp_m4_02`, `wp_m4_03`, `wp_m4_06`, `wp_m5_01` to `wp_m5_04`, `wp_m5_06` and `wp_s09_03`. They now enroll synthetic addresses through `wp_m2_02/sign_in_fixture.py`. Before a reversal past 0018 they remove those synthetic credentials, so each older guard is still the one that is proven.

## Acceptance criteria of this increment (37)

"Local" means covered by a check above that passed on this machine. "Hosted" names the product case that must still pass. No criterion is accepted.

| Criteria | Local | Hosted case (NOT RUN) |
| --- | --- | --- |
| AC-001-01, 02, 03, 05 | yes | sign-in, neutral refusals, CSRF, audit failure |
| AC-001-12 | yes | `test_rolling_limits_and_the_wait`, `test_parallel_guesses_cannot_pass_a_limit_together` |
| AC-001-13 | yes | `test_every_sign_in_replaces_the_presented_session` |
| AC-001-14 | service only; no public sign-up route exists | `test_one_pending_identity_until_the_address_is_verified`, `test_parallel_requests_for_one_address_make_one_identity` |
| AC-001-15 | server part; trimming typed spaces is Frontend | contract tests |
| AC-001-16 | service only; "earlier reset intents" do not exist in this slice | `test_a_verified_change_moves_sign_in_and_ends_every_session` |
| AC-001-17 | yes | `test_existing_accounts_move_only_with_a_proven_address` |
| AC-001-18 | server part; the browser part is Frontend and QA | sign-in replacement and sign-out cases |
| AC-010-01, 02, 03, 05, 06, 10, 13, 16 to 20 | server part | sign-out, binding, race and audit failure cases |
| AC-010-07 | yes: the synthetic accounts have no membership | sign-out cases |
| AC-010-09 | **partial**, see AC-011-14 | race cases |
| AC-011-01, 02, 03, 04, 06, 07, 17 | yes | expiry, lock, no-extension and binding cases |
| AC-011-05, AC-011-14 | **partial**, see below | race cases here; the write suites of WP-M3 and later |
| AC-011-10 | server part only | shared-cookie sign-out case |
| AC-011-13 | server part; the routes of VS-001 and one read and one write of the other groups | contract tests |
| AC-011-15 | **not covered**: background jobs are outside VS-001. `extraction_jobs.py` still requires the live session of the requester | none |

### Open on AC-011-05 and AC-011-14

1. The membership commands read the session before their last lock and not after it. This belongs to WP-M2-03 and is planned for increment 3.
2. The legacy S1 comparison path does not read the authority again after its advisory lock. No route reaches it. It is not changed here; it needs the Founder's decision.

## Where the contract is silent

The implementation chose the following, and none of it changes a contract file: a 405 keeps the framework body; a 401 also carries `WWW-Authenticate: Session`; query parameters on the two reads are ignored; an address that an account gave up stays reserved for that account.

## Known limits

* A source is one exact address. IPv6 clients that change addresses inside one network are counted apart.
* `GLOBIQ_TRUSTED_PROXIES` must be set before the API runs behind a proxy.
* No mail is sent. `provision` and `request_change` return the token to the caller, and no route calls them.
* Old rows of the attempt table go away only when an operator runs `purge-attempts`.
* This change uses migration number 0018. The deferred WP-M5-03 S3c-2 work had planned that number and must take the next free one.
