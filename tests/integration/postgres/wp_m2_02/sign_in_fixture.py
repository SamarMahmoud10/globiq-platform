"""Email credentials for the synthetic users of every suite that signs in (VS-001).

The suites create users by username. The product signs in with a verified email only, so this
module enrolls each user under `<username>@example.test`, as the database administrator of the
disposable cluster. The runtime role receives only what a sign-in needs. It never gets a write
on the credential table.

Migration 0018 refuses its reversal while a credential exists, and 0019 while kept evidence exists. A
runner that proves an older migration calls clear() first, so both guards stay whole and the older
guard is reached.
"""
from threading import Lock

from wp_m2_01 import RUNNER

_state = {"cluster": None, "enrolled": frozenset()}
_lock = Lock()


def bind(cluster):
    if _state["cluster"] is not cluster:
        _state.update(cluster=cluster, enrolled=frozenset())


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
    """Before a reversal: remove the synthetic credentials and evidence, if any suite step created them."""
    with _lock:
        if _state["enrolled"]:
            _admin("DELETE FROM identity_emailcredential; TRUNCATE identity_authorizationevidence;")
            _state["enrolled"] = frozenset()
