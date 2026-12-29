# Globiq VS-001 Implementation Contract v1.0.2 — independent audit

**Design closure: PASS. Local publication candidate; not pushed, merged or deployed. Real product verification: NOT_RUN.**

Source: globiqq/globiq-synq, branch fix/vs-001-contract-clarifications, commit caa286ad9289515ab21c8ce36deac87a56c586c8, based on 199022b885402ea482dc94f794169ba6128d9e17 (PR #12).

Prior v1.0.1 archive was preserved. Its SHA-256 is f6791ad35b3e23d15c97a9fb52a2eefa6eeba4beb25245b73c8f7f302f787d53. All 80 manifest entries and 23 canonical files were verified against the original source commit. The package was updated from that verified candidate and canonical contract files were copied directly from the final commit. Historical approved register wording and earlier package are preserved.

## Design closure

- Team accepts the product owner's design approval, including RD-US001-03 to RD-US001-05 and the final closure, as confirmed on 2026-12-29. No individual independent review is asserted.
- BR-EP01-US010-02, BR-EP01-US011-03 and AC-010-17 now cite IC-EP01-SESSION v3.1.0; historical wording is retained.
- Only evaluated 401 AUTHENTICATION_FAILED increments both applicable rolling counters; refused 429 adds no failure, success clears neither, and failures age out in 15 minutes. Thresholds 10 per canonical email and 50 per trusted source; account-neutral behavior preserved.
- Old-tab sign-out: invalid CSRF -> 403 CSRF_REJECTED before binding evaluation; valid CSRF plus mismatched expected binding -> 412 SESSION_BINDING_MISMATCH. Neither revokes the newer session, emits a successful sign-out event or writes a cookie.
- Five HTTP operations, 188 criteria, nine canonical contract versions and Action Registry v1.1.0 preserved. No newly authorized operation or wire field. Version 1.0.2 is the package version; IC-EP01-SESSION remains 3.1.0.

## SynQ checks on exact source revision

| Check | Actual |
|---|---|
| Full test suite | 889 passed, 0 failed, 0 skipped |
| Type checking and production build | PASS |
| Contract export | 23 files, no drift |
| Desktop/mobile browser | 162 stories in 14 epics, 162 labs, 12954 checks, 640 s; all passed |
| Content inventory | 14 epics, 162 stories, 1,944 sections, 162 labs |
| Source-package privacy scan | 4 team names and 1,205 other patterns; 372 project files, 203 build files; clean |
| Release scan | 575 files, 0 findings |
| Outgoing history scan | 5 commits, 54 paths, 73 distinct changed path/blob pairs; 0 findings |

## Independent fresh-extract package checks

25 checks, 3,369 assertions; original package validation results are historical, not relabeled as new results. The fresh checker uses YAML 2.9.1 and Python jsonschema 4.26.0 with ECMAScript end-anchor semantics; all 23 canonical files equal the exact Git blobs. It checks the five operations and security conjunctions, references, schemas, examples, source criteria, QA, traceability and privacy.

| Check | Result | Assertions |
|---|---|---:|
| Fresh extraction equals archive and CRCs valid | PASS | 81 |
| Manifest covers all other files, hashes exact | PASS | 80 |
| Every canonical file byte-identical to final commit | PASS | 23 |
| OpenAPI 3.1 and package metadata | PASS | 1 |
| Exactly five expected operations | PASS | 5 |
| Response statuses equal route table | PASS | 26 |
| Extracted session routes match final TypeScript route table | PASS | 4 |
| OpenAPI security: session and CSRF cookie/header are conjunctive on the required routes | PASS | 5 |
| All OpenAPI references resolve internally | PASS | 95 |
| All canonical JSON Schemas compile and local references resolve | PASS | 13 |
| All internal examples validate | PASS | 27 |
| All HTTP response examples validate against OpenAPI and header invariants | PASS | 32 |
| All 188 distinct criteria equal final source wording | PASS | 188 |
| Owner acceptance and final three rule/criterion references are accurate | PASS | 5 |
| All source QA scenarios match source; every product check remains NOT_RUN | PASS | 498 |
| 210 product gates NOT_RUN; six team-design gates accepted | PASS | 216 |
| Complete traceability, no missing criterion or QA link | PASS | 188 |
| Scenario CSV agrees with JSON and acceptance checks covered | PASS | 498 |
| Every acceptance check is present in its story Markdown | PASS | 188 |
| Counter policy and limits match source | PASS | 1 |
| 128 combined sign-in fault examples follow approved precedence | PASS | 128 |
| Nine Retry-After examples equal independent rolling-window calculation | PASS | 9 |
| All packaged invalid context envelopes refused by final runtime schema | PASS | 81 |
| Mapped invalid fixtures rejected by published JSON Schemas | PASS | 896 |
| Package privacy scan: known credential and private path patterns absent | PASS | 81 |

## Limitations and remaining gates

- 81 complete context-envelope invalid fixtures checked against the final runtime reference schema separately; two RoleChangeGuardInput fixtures have no published schema. The 896 mapped invalid-schema comparisons passed.
- The original OpenAPI wire section is unchanged. This audit parsed YAML, checked operation/status/security/ref structure and validated the examples; it did not rerun the prior candidate's four dedicated OpenAPI validators, Swagger UI, or all 18 mutation tests.
- The package source leak scan reported four known benign findings: generated traceability and acceptance CSVs, and synthetic invalid long-email fixtures in Email.json and Login.json. The latter files are byte-identical to the previous package; no raw archives or real names were added. The repository and built assets have zero findings.
- 210 real product gates, 310 QA entries/scenarios, and 188 acceptance checks remain NOT_RUN. Team acceptance is not runtime verification; real PostgreSQL, CSRF browser security, concurrent throttling, release and deployment verification still require actual product evidence.
- No undocumented route/status/body/capability added. The earlier candidate's unspecified client timeout and real implementation qualification are not fabricated as proven behavior. No material contradiction in the approved closure was found.

The repository is ready for a human pull request; CI and deployment verification remain outstanding.
