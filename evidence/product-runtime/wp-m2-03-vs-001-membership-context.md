# WP-M2-03: organization context and membership effect time (VS-001, increment 3)

**Status: implemented locally. NOT product evidence yet.** The hosted PostgreSQL suites have not run on this change, so no criterion below is closed. Independent review (GQ-12): NOT_PERFORMED (not required under v1.1). Founder verification and the risk acceptance of FLV-7: not recorded.

Branch `feat/vs-001-authenticated-workspace`, on `6a099dc`. Contract: VS-001 v1.0.2, IC-EP03-CONTEXT v1.1.0. The contract files are unchanged. No migration and no dependency was added. The resolver behind the route has its own record: [WP-M2-04](wp-m2-04-vs-001-trusted-context.md).

## What changed

* `GET /auth/context/` gives the 200, 401, 403, 500 and 503 answers of the contract.
* The commands that create an organization, invite, accept, change a role, suspend and remove read the original session, account and authority again after their last lock, and once more after the effect and its audit event. An insert can wait too, for example for a company name that another open transaction uses.
* Invitation deadlines, effect times and audit times come from `clock_timestamp()` after the last lock.
* A command whose session or account ended while it waited answers 401 (AC-EP04-061-05) with the existing `{"detail"}` body of the membership routes. **It answered 404 before.** Other modules keep their 404.

## Results

Python 3.13.2, Django 5.2.19, PostgreSQL 17 on Windows, 2026-12-29.

| Check | Class | Result |
| --- | --- | --- |
| `python -m unittest discover -s tests/integration/vs001_session` | Contract, no database | 30 passed. 10 of the 11 published context answers match exactly. The 11th is a 403 without a binding, which this server never sends |
| `python tests/integration/vs001_session/developer_postgres.py` | Local developer check, private temporary cluster | 383 HTTP checks, 22 membership and context exercises, 36 account and migration checks passed |
| `python tests/integration/vs001_session/deliberate_defects.py` | Local developer check, copies of the code | 9 of 9 deliberate defects noticed |
| Seed on a database of `6a099dc`, then a restart | Local developer check | 383 HTTP checks passed both times |
| Seven repository checks and the reference harness | Reference only | Passed. One symlink test was skipped: this Windows account cannot create symlinks |
| Load, without running, of 28 hosted runners and their cases | Local developer check | 22 load. Six stop on the import order of the probe, the same six as in increment 1; the audit loaded them with their own paths |
| Hosted `wp_m2_03` (31 cases) and every other hosted suite | Product evidence | **NOT_RUN.** The local runner answers `BLOCKED_ENV` (exit 2), which is not a pass |

The 22 exercises are in `tests/integration/vs001_session/membership_effects.py`. The hosted suite runs the same file. Locally they ran under a role with a copy of the hosted runtime rights, not as the owner of the tables.

The nine defects are listed in that script: no check after the effect; checks only before the wait; the transaction clock for sessions; the transaction clock for audit times; 404 for an ended session; another membership accepted under the lock; an outage reported as no membership; a revoked grant counted; the first of two memberships chosen.

## Effect time: ET-01 to ET-06

Unless the row says otherwise, it ran for all six commands (create an organization, invite, accept, change a role, suspend, remove), and `pg_blocking_pids` confirmed the wait. "Zero" means that the command changed none of the six membership tables.

| Check | Local result |
| --- | --- |
| ET-01 expiry during the last wait | 401, zero |
| ET-02 revocation first, and sign-out first | 401, zero |
| ET-03 account lock first (note 1) | 401, zero |
| ET-04 write first, then revocation or sign-out | one effect and one audit event stay; the next attempt after the revocation gets 401 |
| ET-05 write first, then account lock (note 1) | the same |
| ET-06 failure at commit, after the audit event (note 2) | 503, zero; a retry then succeeds once |
| Expiry during a wait of the audit insert | 401, zero |
| Commit done, answer lost (note 2) | 503; the effect stays; a retry adds nothing |
| Admin Grant revoked during the wait (note 3) | 404, zero |

1. The test holds the real account lock and writes the lock and the revocation as the owner of the tables. It does not call the product command that locks an account.
2. No lock wait takes part. A temporary database trigger refuses the commit, or the test drops the answer of a commit that succeeded.
3. Five commands: creating an organization needs no Admin Grant. The revocation is written by the owner of the tables; see gate 4.

**Receipts: not applicable to these commands.** They write an effect and an audit event, and have no idempotency receipt. No receipt contract covers them, and adding one is GO 2 work. The receipt column of ET-01 to ET-06 is therefore not proven here.

## Criteria of US-047

| Criteria | Where it is checked |
| --- | --- |
| AC-EP03-047-01, -02, -05 to -10, -12, -16 | contract tests and exercises |
| AC-EP03-047-04 | server part: one 401 for a missing, expired, revoked or unbound session and a locked or inactive account |
| AC-EP03-047-11 | 503 when the membership, grant, organization or session table cannot be read, then recovery |
| AC-EP03-047-14 | two ACTIVE memberships, after the owner of the tables removed the index that forbids them |
| AC-EP03-047-15 | with a policy that the test installs; see the first gate |
| AC-EP03-047-03, -13, -17 | client criteria, increment 4: not covered |

## Outstanding gates

1. **No approved policy restricts a member.** The route reads an optional rule from `ORGANIZATION_CONTEXT_POLICY`, which is `None`. The 403 therefore never happens in the product today. Who may exclude a session, and where that is stored, needs a decision.
2. Hosted CI on the final head, with its run ID.
3. **Worker authority, AC-011-15 and US-070: open and unchanged.** `extraction_jobs.py` still requires the live session of the requester. Nothing here changes it.
4. No product command revokes an Admin Grant. The tests do it as the owner of the tables. A future command must take the organization lock, or a revocation could commit between the last check and the commit.
5. An invitation whose answer is lost cannot be read again: the token is stored as a digest only, and a retry gets 409 until the invitation expires after 24 hours. This is not new.
6. The browser, the action registry, the evidence shape, database isolation and the rest of GO 2 are not part of this change.
