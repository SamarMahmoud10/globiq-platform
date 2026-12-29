"""Local, synthetic PostgreSQL 17 checks. Never connects to a supplied database or calls a CI runner."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import secrets
import socket
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Thread

import live_smoke

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/dev"))
import identity_server as local


def parallel(count, action):
    from django.db import connections
    start = Barrier(count, timeout=15)

    def run(index):
        try:
            start.wait()
            return action(index)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(run, range(count)))


def checks():
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    from django.db import connection, IntegrityError, transaction
    from globiq.platform.identity import email_accounts as accounts, services
    from globiq.platform.identity.clock import database_now
    from globiq.platform.identity.models import EmailCredential, SecurityEvent, SessionGrant

    results = []

    def check(condition, label):
        if not condition:
            raise AssertionError(label)
        results.append(label)

    def refused(fn):
        try:
            fn()
        except accounts.EmailUnavailable:
            return True
        return False

    def reverse():
        call_command("migrate", "identity", "0017", interactive=False, verbosity=0)

    def guarded():
        try:
            reverse()
        except RuntimeError as error:
            return str(error) == "Email sign-in evidence exists; reversal refused"
        return False

    tables = connection.introspection.table_names
    call_command("makemigrations", check_changes=True, dry_run=True, interactive=False)
    check("identity_emailcredential" in tables(), "credential table")
    check("identity_signinfailure" in tables(), "counter table")
    reverse()
    check("identity_emailcredential" not in tables(), "empty rollback")
    check("identity_signinfailure" not in tables(), "counter rollback")
    users = get_user_model().objects
    user = users.create(username="legacy", email="shared@example.test")
    other = users.create(username="second", email="SHARED@example.test")
    now = database_now()
    with connection.cursor() as cursor:
        cursor.execute("INSERT INTO identity_sessiongrant (digest,user_id,issued_at,expires_at) VALUES (%s,%s,%s,%s)",
                       ("a" * 64, user.pk, now, now + services.MAX_SESSION))
    call_command("migrate", interactive=False, verbosity=0)
    check(SessionGrant.objects.get().binding is None, "old grant unbound")
    check(users.count() == 2, "legacy accounts preserved")
    check(not EmailCredential.objects.exists(), "no implicit enrollment")
    check(list(accounts.classify().values()) == ["SHARED", "SHARED"], "case collision")
    check(refused(lambda: accounts.enroll({user.pk: user.email})), "unresolved shared")
    check(refused(lambda: accounts.enroll({user.pk: user.email, other.pk: other.email})), "duplicate batch")
    check(not SecurityEvent.objects.exists(), "no partial audit")
    check(accounts.enroll({user.pk: user.email, other.pk: "other@example.test"}) == 2, "resolved batch")
    check(SecurityEvent.objects.count() == 2, "enrollment audit")
    check(guarded(), "populated guard")
    check(EmailCredential.objects.count() == 2, "refusal preserved credentials")
    EmailCredential.objects.all().delete()
    check(guarded(), "event only guard")
    check(SecurityEvent.objects.count() == 2, "refusal preserved events")
    generated = secrets.token_urlsafe(24)
    address = "race@example.test"
    tokens = parallel(4, lambda n: accounts.provision(address.upper() if n % 2 else address, generated))
    check(tokens.count(None) == 3, "one reservation")
    check(users.count() == 3, "one new account")
    check(EmailCredential.objects.get().state == "PENDING", "pending")
    token = next(x for x in tokens if x)
    check(token != EmailCredential.objects.get().intent_digest, "token not stored raw")
    losers = parallel(4, lambda _: refused(lambda: accounts.verify(token)))
    check(sum(losers) == 3, "one verification")
    credential = EmailCredential.objects.get()
    check(credential.state == "VERIFIED", "verified")
    check(credential.intent_digest is None, "intent consumed")
    check(refused(lambda: accounts.verify(token)), "token replay")
    check(accounts.provision(address, generated) is None, "reserved key")
    second = accounts.verify(accounts.provision("another@example.test", generated))
    owners = [credential.user_id, second]
    target = "target@example.test"
    losers = parallel(2, lambda n: refused(lambda: accounts.request_change(owners[n], target)))
    check(sum(losers) == 1, "one change wins")
    winner = owners[losers.index(False)]
    check(EmailCredential.objects.get(email_key=target).user_id == winner, "winner owns reservation")
    grant = SessionGrant.objects.create(user_id=winner, digest="b" * 64, binding="A" * 43,
                                        issued_at=now, expires_at=now + services.MAX_SESSION)
    first = accounts.request_change(winner, "new@example.test")
    final = accounts.request_change(winner, "final@example.test")
    check(refused(lambda: accounts.verify(first)), "replaced intent")
    check(SessionGrant.objects.get(pk=grant.pk).revoked_at is None, "pending preserves grant")
    check(accounts.verify(final) == winner, "verified change")
    check(SessionGrant.objects.get(pk=grant.pk).revoked_at is not None, "change revokes grant")
    check(EmailCredential.objects.filter(user_id=winner, state="RETIRED").count() == 1, "old reserved")
    for key in ("final@example.test", "INVALID@example.test"):
        try:
            with transaction.atomic():
                EmailCredential.objects.create(user=user, email_key=key, state="RETIRED", created_at=now, verified_at=now)
        except IntegrityError as exc:
            check(exc.__cause__.diag.constraint_name == "identity_email_key_canonical" if key.startswith("INVALID")
                  else exc.__cause__.sqlstate == "23505", "database key constraint")
        else:
            raise AssertionError("invalid key accepted")
    check(SecurityEvent.objects.filter(action="EMAIL_CHANGED").count() == 1, "one change audit")
    if len(results) != 36:
        raise AssertionError(len(results))
    print("LOCAL_DEVELOPER_CHECK: 36 account, concurrency and migration checks passed", flush=True)


def main():
    with TemporaryDirectory(prefix="vs001-") as folder, socket.socket() as sock:
        local.STATE = Path(folder)
        local.CLUSTER = local.STATE / "pgdata"
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        with local.database(port):
            from django.core.servers.basehttp import ThreadedWSGIServer, WSGIRequestHandler
            from django.core.wsgi import get_wsgi_application
            from django.db import connections
            local.seed()
            with ThreadedWSGIServer(("127.0.0.1", 0), WSGIRequestHandler) as server:
                server.set_app(get_wsgi_application())
                thread = Thread(target=server.serve_forever)
                thread.start()
                try:
                    live_smoke.main(local.STATE, server.server_port)
                finally:
                    server.shutdown()
                    thread.join()
            # Rebuild only this temporary database for the migration scenarios.
            from django.core.management import call_command
            call_command("flush", interactive=False, verbosity=0)
            checks()
            connections.close_all()


if __name__ == "__main__":
    main()
