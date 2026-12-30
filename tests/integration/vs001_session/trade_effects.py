"""Protected case and document operations on a real PostgreSQL, through the product routes (VS-001 GO 2).

Not a runner: developer_postgres.py is the host. A developer check of one machine, not product evidence.
The private file custody works on Linux only. Here the approved synthetic bytes come from the repository
instead, so these cases say nothing about custody. Everything else is the product.
"""
from datetime import timedelta
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from unittest import mock
from uuid import uuid4

from django.db import connections, transaction
from django.test import override_settings
from django.utils import timezone

from globiq.capabilities.trade_execution.documents import staging
from globiq.platform.authorization import case_authority, document_authority

from membership_effects import Workspace

ROOT = Path(__file__).resolve().parents[3]
API = "/api/v1/"
HIDDEN_CASE = HIDDEN_DOCUMENT = {"error": {"code": "RESOURCE_NOT_AVAILABLE", "message": "This item is not available."}}
OUTAGE = {"error": {"code": "AUTHORIZATION_UNAVAILABLE", "message": "Service unavailable."}}
ENDED = {"error": {"code": "AUTHENTICATION_REQUIRED", "message": "Please sign in again."}}
SETTINGS = {
    "SYNTHETIC_ORG_BOOTSTRAP": True, "CASE_AUTHORITY_KEY": secrets.token_urlsafe(48),
    "DOCUMENT_AUTHORITY_KEY": secrets.token_urlsafe(48),
}


def approved(path):
    """The approved bytes. A Windows checkout may have changed the line ends."""
    return (ROOT / path).read_bytes().replace(b"\r\n", b"\n")


class TradeEffects(Workspace):
    TABLES = ("tradecase", "document", "uploadintent", "documentversion", "auditdecisionrecord", "committedintent")

    def setUp(self):
        super().setUp()
        manifest = Path(self.enterContext(TemporaryDirectory(prefix="vs001-manifest-"))) / "cases.json"
        manifest.write_bytes(approved("tests/integration/postgres/wp_m3_01/fixtures/cases.json"))
        self.enterContext(override_settings(**SETTINGS, CASE_MANIFEST_PATH=str(manifest)))
        self.enterContext(mock.patch.object(
            staging, "read_stable", lambda name, size: approved(f"tests/fixtures/synthetic/invoice_pl/{name}")))
        self.admin, self.neighbour = self.client(self.a), self.client(self.b)
        self.org, self.other_org = self.company(self.admin), self.company(self.neighbour, "fictional-b")
        self.worker, self.viewer = self.client(self.member), self.client(self.outsider)
        self.member_id = self.join(self.admin, self.org, self.worker, self.member, "CONTRIBUTOR")
        self.join(self.admin, self.org, self.viewer, self.outsider)

    def facts(self):
        """Read by the owner of the tables, so that a missing right of the application hides nothing."""
        with self.owner() as owner:
            return {table: owner.execute(f"SELECT * FROM identity_{table} ORDER BY 1").fetchall()
                    for table in self.TABLES}

    def custodian(self, authority, **decision):
        with transaction.atomic(using="custody"), connections["custody"].cursor() as cursor:
            cursor.execute(f"SET LOCAL ROLE {authority.CUSTODIAN}")
            return authority.provision(expires_at=timezone.now() + timedelta(minutes=15), using="custody", **decision)

    def allow_case(self, action, case=None, member=None, org=None):
        self.custodian(case_authority, organization_id=org or self.org, action=action,
                       recipient_id=member or self.member_id, case_id=case)

    def allow_document(self, case, *actions, revoke=False):
        for action in actions:
            self.custodian(document_authority, organization_id=self.org, case_id=case, membership_id=self.member_id,
                           action=action, fixture_id="IV-01", revoke=revoke)

    def send(self, client, path, body, key=None, **headers):
        return self.post(client, API + path, body, HTTP_IDEMPOTENCY_KEY=key or str(uuid4()), **headers)

    def new_case(self, key=None, **headers):
        return self.send(self.worker, "trade-cases", {"title": "Fictional Cedar Run"}, key, **headers)

    def opened(self):
        """A case that the contributor may read and fill."""
        self.allow_case(case_authority.CREATE)
        key = str(uuid4())
        self.assertEqual(self.new_case(key).status_code, 201)
        with self.owner() as owner:
            [[case]] = owner.execute("SELECT id FROM identity_tradecase").fetchall()
        self.allow_case(case_authority.READ, case)
        self.allow_document(case, document_authority.UPLOAD, document_authority.STORE, document_authority.COMMIT)
        return case, key

    def upload(self, case, client=None, key=None):
        return self.send(client or self.worker, f"trade-cases/{case}/document-uploads",
                         {"fixture_id": "IV-01", "family": staging.FIXTURES["IV-01"].family}, key)

    def commit(self, upload, client=None, key=None):
        return self.send(client or self.worker, f"document-uploads/{upload}/commit", {}, key)

    def assertRefused(self, reply, body, before, status=404):
        self.assertEqual((reply.status_code, reply.json()), (status, body))
        self.assertEqual((reply["Cache-Control"], reply["Vary"]), (reply["Cache-Control"], "Cookie"))
        self.assertIn("no-store", reply["Cache-Control"])
        self.assertEqual(self.facts(), before)

    def test_the_whole_path_and_its_replays(self):
        case, key = self.opened()
        self.assertEqual(self.new_case(key).json(), {"case_id": str(case), "title": "Fictional Cedar Run"})
        page = self.worker.get(API + "trade-cases", secure=True)
        self.assertEqual([row["case_id"] for row in page.json()["cases"]], [str(case)])
        self.assertEqual(self.worker.get(f"{API}trade-cases/{case}", secure=True).status_code, 200)
        key = str(uuid4())
        first = self.upload(case, key=key)
        self.assertEqual(first.status_code, 201)
        replay = self.upload(case, key=key)
        self.assertEqual((replay.status_code, replay.json()), (200, first.json()))
        upload, key = first.json()["upload_intent_id"], str(uuid4())
        self.assertEqual(self.commit(upload, key=key).status_code, 204)
        before = self.facts()
        self.assertEqual(self.commit(upload, key=key).status_code, 204)
        self.assertEqual(self.commit(upload).status_code, 409)
        self.assertEqual(self.facts(), before)
        self.assertEqual([len(before[table]) for table in self.TABLES], [1, 1, 1, 1, 3, 3])

    def test_no_role_and_no_grant_replaces_the_required_role(self):
        case, _ = self.opened()
        upload = self.upload(case).json()["upload_intent_id"]
        self.sql("UPDATE identity_membership SET role=NULL WHERE user_id=%s", self.a)  # Administers only.
        before = self.facts()
        for client in (self.viewer, self.admin, self.neighbour):
            self.assertRefused(client.get(f"{API}trade-cases/{case}", secure=True), HIDDEN_CASE, before)
            self.assertRefused(self.upload(case, client), HIDDEN_DOCUMENT, before)
            self.assertRefused(self.commit(upload, client), HIDDEN_DOCUMENT, before)
        for client in (self.viewer, self.admin):
            self.assertRefused(client.get(API + "trade-cases", secure=True), HIDDEN_CASE, before)
            self.assertRefused(self.send(client, "trade-cases", {"title": "Fictional Cedar Run"}), HIDDEN_CASE, before)
        self.assertEqual(self.neighbour.get(API + "trade-cases", secure=True).json()["cases"], [])
        # An object of another company and one that does not exist are the same bytes.
        hidden = [self.neighbour.get(f"{API}trade-cases/{item}", secure=True) for item in (case, uuid4())]
        self.assertEqual(len({(reply.status_code, reply.content, str(sorted(
            item for item in reply.items() if item[0] != "Expires"))) for reply in hidden}), 1)  # Expires is a clock.

    def test_an_eligible_role_is_not_an_authorization(self):
        """The owner's own rights stay necessary: the registry only narrows."""
        case, _ = self.opened()
        self.allow_document(case, document_authority.UPLOAD, revoke=True)
        before = self.facts()
        self.assertRefused(self.upload(case), HIDDEN_DOCUMENT, before)
        self.assertRefused(self.neighbour.get(f"{API}trade-cases/{case}", secure=True), HIDDEN_CASE, before)

    def test_authority_that_ends_during_the_last_wait(self):
        case, _ = self.opened()
        upload = self.upload(case).json()["upload_intent_id"]
        runs = {
            "create": lambda: self.new_case(), "upload": lambda: self.upload(case),
            "commit": lambda: self.commit(upload),
            "open": lambda: self.worker.get(f"{API}trade-cases/{case}", secure=True),
        }
        ends = {
            "session": ("UPDATE identity_sessiongrant SET expires_at=clock_timestamp()+%s*interval '1 second' "
                        "WHERE user_id=" + str(self.member), 0, 3600),
            "role": ("UPDATE identity_membership SET role=%s WHERE user_id=" + str(self.member), "VIEWER", "CONTRIBUTOR"),
            "status": ("UPDATE identity_membership SET status=%s WHERE user_id=" + str(self.member), "SUSPENDED", "ACTIVE"),
        }
        before = self.facts()
        for end, (statement, ended, restored) in ends.items():
            for name, run in runs.items():
                with self.subTest(end=end, operation=name):
                    [reply] = self.contend(lambda: self.org_lock(self.org), run,
                                           meanwhile=lambda: self.sql(statement, ended))
                    if end == "session":
                        self.assertRefused(reply, ENDED, before, 401)
                    else:
                        self.assertRefused(reply, HIDDEN_CASE, before)
                    self.sql(statement, restored)

    def test_target_lookup_failure_has_the_missing_response(self):
        case, _ = self.opened()
        before = self.facts()
        from django.db import OperationalError
        from globiq.capabilities.trade_execution.cases.services import TradeCase
        with mock.patch.object(TradeCase.objects, "filter", side_effect=OperationalError("private lookup")):
            self.assertRefused(self.worker.get(f"{API}trade-cases/{case}", secure=True), HIDDEN_CASE, before)
            self.assertRefused(self.upload(case), HIDDEN_DOCUMENT, before)

    def test_an_unreadable_authority_is_an_outage(self):
        case, _ = self.opened()
        before = self.facts()
        self.sql("ALTER TABLE identity_admingrant RENAME TO hidden_grant")
        try:
            self.assertRefused(self.worker.get(f"{API}trade-cases/{case}", secure=True),
                               OUTAGE, before, 503)
            self.assertRefused(self.upload(case), OUTAGE, before, 503)
        finally:
            self.sql("ALTER TABLE hidden_grant RENAME TO identity_admingrant")
