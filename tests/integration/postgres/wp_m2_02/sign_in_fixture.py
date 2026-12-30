"""Email credentials for the synthetic users of every suite that signs in (VS-001).

The suites create users by username. The product signs in with a verified email only, so this
module enrolls each user under `<username>@example.test`, as the database administrator of the
disposable cluster. The runtime role receives only what a sign-in needs. It never gets a write
on the credential table.

Migration 0018 refuses its reversal while a credential exists, and 0019 while kept evidence exists. A
runner that proves an older migration calls clear() first, so both guards stay whole and the older
guard is reached.

Tenant isolation (migration 0020) needs a key and an administrator's step after each migration, as in a
deployment. The two migration signals do both here: they remove the key before a migration, and they
prepare the isolation after it. The runtime role is never a member of another role and never skips a policy.
The MIGRATOR of the disposable cluster may skip them, so that a suite can seed and check two companies. A
custodian that it becomes with SET ROLE may not.
"""
import os
import secrets
from threading import Lock

from wp_m2_01 import MIGRATOR, RUNNER

os.environ.setdefault("GLOBIQ_TENANT_PROOF_KEY", secrets.token_urlsafe(48))  # Before the settings are read.
KEY_TABLE = "identity_tenantproofkey"

_state = {"cluster": None, "enrolled": frozenset()}
_lock = Lock()


def bind(cluster):
    if _state["cluster"] is not cluster:
        from django.db.models.signals import post_migrate, pre_migrate

        _state.update(cluster=cluster, enrolled=frozenset())
        pre_migrate.connect(close_isolation, dispatch_uid="close_isolation")
        post_migrate.connect(open_isolation, dispatch_uid="open_isolation")
        migrator_skips_policies(True)


def migrator_skips_policies(allowed):
    cluster = _state["cluster"]
    cluster.admin(f"ALTER ROLE {MIGRATOR} {'BYPASSRLS' if allowed else 'NOBYPASSRLS'};", database=cluster.name)


def close_isolation(sender=None, using="default", **_):
    """In the migrating connection itself, so that it also works inside a transaction."""
    from django.db import connections

    if sender is None or sender.label == "identity":
        with connections[using].cursor() as cursor:
            cursor.execute("SELECT to_regclass(%s) IS NOT NULL", [KEY_TABLE])
            if cursor.fetchone()[0]:
                cursor.execute(f"DELETE FROM {KEY_TABLE}")


def open_isolation(sender=None, using="default", **_):
    """As the administrator. An uncommitted migration is not visible to it, so nothing is prepared for one."""
    from django.db import connections
    from globiq.platform.identity import tenancy

    if sender is not None and sender.label != "identity" or connections[using].in_atomic_block:
        return
    if _admin(f"SELECT to_regclass('{KEY_TABLE}') IS NOT NULL;").strip() == "t":
        _admin("BEGIN;" + "".join(tenancy.provisioning("proof")) + "COMMIT;")


def enter(organization_id):
    """For a case that calls an internal port directly: its owner would have proven the company already."""
    from globiq.platform.identity import tenancy

    tenancy.enter(organization_id, tenancy.Basis.ACTOR)


def enter_company_of(user_id):
    """For a synthetic owner: the resolver names the person's company, as the trusted context does."""
    from django.db import connection
    from globiq.platform.identity import tenancy

    tenancy.prove_actor(user_id)
    with connection.cursor() as cursor:
        cursor.execute("SELECT globiq_own_memberships()->0->>'organization_id'")
        [organization_id] = cursor.fetchone()
    if organization_id is not None:
        enter(organization_id)


def _admin(statements):
    cluster = _state["cluster"]
    cluster.verify_receipt(cluster.receipt)
    return cluster.admin("SET search_path TO proof, pg_catalog; " + statements, database=cluster.name)


def enrolled(username):
    """The verified address of a synthetic user. The first call enrolls every user that exists."""
    with _lock:
        if username not in _state["enrolled"]:
            names = _admin(f"""
                GRANT SELECT ON identity_emailcredential TO {RUNNER};
                -- Every protected operation reads its whole trusted context in one statement.
                GRANT SELECT ON identity_admingrant TO {RUNNER};
                GRANT SELECT, INSERT ON identity_signinfailure TO {RUNNER};
                GRANT USAGE ON identity_signinfailure_id_seq TO {RUNNER};
                -- The kept authorization evidence of a protected change, and the signal of a refused try.
                GRANT SELECT ON identity_policyversion, identity_membershipversion TO {RUNNER};
                GRANT SELECT, INSERT ON identity_rightsversion TO {RUNNER};
                GRANT INSERT ON identity_authorizationevidence, identity_refusalsignal TO {RUNNER};
                INSERT INTO identity_emailcredential(user_id, email_key, state, created_at, verified_at)
                    SELECT id, lower(username) || '@example.test', 'VERIFIED', clock_timestamp(), clock_timestamp()
                    FROM auth_user ON CONFLICT DO NOTHING;
                SELECT username FROM auth_user;
            """)
            _state["enrolled"] = frozenset(names.splitlines())
            if username not in _state["enrolled"]:
                raise AssertionError("Unknown synthetic user")
    return f"{username.lower()}@example.test"


def clear():
    """Before a reversal: remove the synthetic credentials and evidence, if any suite step created them, and the key."""
    with _lock:
        if _state["enrolled"]:
            _admin("DELETE FROM identity_emailcredential; TRUNCATE identity_authorizationevidence;")
            _state["enrolled"] = frozenset()
    close_isolation()
