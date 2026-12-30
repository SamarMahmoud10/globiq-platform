# WP-M2-04: authorization and safe denial (VS-001, increment 5)

**Status: implemented locally. NOT product evidence yet.** Independent review (GQ-12): NOT_PERFORMED (not required under v1.1). Founder verification and the risk acceptance of FLV-7: not recorded.

Contracts: IC-EP04-063, IC-EP04-065 (paths and scopes), IC-EP04-071 and IC-EP05-073. The resolver part is in the [record of increment 3](wp-m2-04-vs-001-trusted-context.md). The results of all checks are in the [closing record](vs-001-backend-closing.md).

## How it works

* `platform/authorization/registry.py` holds the 59 approved actions, the paths of each one and the 24 audit obligations. A contract test compares it with the published tables.
* `eligibility.py` answers the role and grant question. Neither authority replaces the other, an unknown action is refused, and `ELIGIBLE` is not a permission.
* `enforcement.py` binds one owner operation to one action. It resolves the trusted context, asks for eligibility and for a scope on each path, and does all of it again under the owner's lock. A scope is good for its own operation only. Rights, versions, purpose, holds and independence stay with the owner.
* `denial.py` and `http.py` choose the safe answer. `middleware.py` adds `no-store` and `Vary: Cookie` to every private answer, also to early framework errors.

## Changes that a caller can see

1. A refusal for acting on oneself also covers a second account of the same person, when the evidence identifies them.
2. Changing a role, suspending and removing need an ACTIVE target (US-063 rule 12). **A suspended member can no longer be removed**, because no command reactivates one yet.
3. Every route sends `no-store`. An error that no route declares is 500 `{"detail": "Something went wrong."}`, without its cause.
4. The case, document, reviewer and membership routes keep their own statuses and `{"detail"}` bodies. The five `/auth` routes are unchanged.

## Operations without an approved action name

These run on the trusted context and the owner's own guards only, get no scope, and need a decision before any new route exposes them: decision qualification, source read, storage seal, scope review, provenance metadata, extraction processing, link read and finding creation (O27).

## Outstanding gates

* **Reply bodies.** US-071 describes one `{"error"}` body. The older routes keep `{"detail"}`, because no reviewed contract of theirs changes it. The criteria affected are open: AC-EP04-071-04, -06 and -07.
* No route lists members, invitations or the membership history, so AC-EP04-063-16 has no implementation.
* Screens, hints and the client's request generation belong to the web app.
* Worker authority (US-070) is open and unchanged.
