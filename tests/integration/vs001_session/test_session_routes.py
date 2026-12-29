"""VS-001 session routes: contract tests that need NO database.

SimpleTestCase forbids every query, so these cases prove the HTTP layer only: order of checks, exact answers, headers,
cookies, request validation, the waits of a 429 and the client source. They run the published examples of
packages/contracts/vs-001. Locks, transactions, the database clock and the counters are proven on a real PostgreSQL by
tests/integration/postgres/wp_m2_02/. A pass here is never product evidence.

Run (needs apps/api/requirements.lock):
    PYTHONPATH=apps/api/src python3 -m unittest discover -s tests/integration/vs001_session -v
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from ipaddress import ip_network
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[3]
CONTRACT = REPO / "packages/contracts/vs-001"
sys.path.insert(0, str(REPO / "apps/api/src"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "globiq.config.settings")
os.environ.setdefault("GLOBIQ_SECRET_KEY", secrets.token_urlsafe(64))
os.environ.setdefault("GLOBIQ_ALLOWED_HOSTS", "testserver")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.sessions.backends.signed_cookies import SessionStore  # noqa: E402
from django.db import InterfaceError, OperationalError  # noqa: E402
from django.middleware.csrf import rotate_token  # noqa: E402
from django.test import Client, RequestFactory, SimpleTestCase, override_settings  # noqa: E402

from globiq.platform.identity import attempts, services, views  # noqa: E402
from globiq.platform.identity.addresses import email_key  # noqa: E402

SESSION, CSRF = "__Host-globiq-session", "__Host-globiq-csrf"
ORIGIN = "https://testserver"
BINDING = secrets.token_urlsafe(32)
VALID = {"email": "sara@example.com", "password": "fixture-only"}
ROUTES = {"csrf": ("get", "/auth/csrf/"), "login": ("post", "/auth/login/"),
          "session": ("get", "/auth/session/"), "logout": ("post", "/auth/logout/")}


def load(path):
    return json.loads((CONTRACT / path).read_text(encoding="utf-8"))


PUBLISHED = {item["id"]: item for item in load("examples/http/responses.json")["examples"]}
ORDER = load("examples/http/sign-in-order.json")


class SessionRouteCase(SimpleTestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.http = Client(enforce_csrf_checks=True, raise_request_exception=False)
        self.token = self.http.get("/auth/csrf/", secure=True).json()["csrfToken"]

    def patch(self, target, name, **options):
        patcher = mock.patch.object(target, name, **options)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def login(self, body=VALID, *, csrf=True, content_type="application/json", path="/auth/login/", **headers):
        if csrf:
            headers.setdefault("HTTP_X_CSRFTOKEN", self.token)
        return self.http.post(path, body if isinstance(body, (str, bytes)) else json.dumps(body),
                              content_type=content_type, secure=True, **{"HTTP_ORIGIN": ORIGIN, **headers})

    def logout(self, binding=BINDING, *, body=b"", path="/auth/logout/", **headers):
        if binding is not None:
            headers["HTTP_X_GLOBIQ_EXPECTED_SESSION_BINDING"] = binding
        headers.setdefault("HTTP_X_CSRFTOKEN", self.token)
        return self.http.generic("POST", path, body, content_type="", secure=True,
                                 **{"HTTP_ORIGIN": ORIGIN, **headers})

    def assertBoundary(self, response):
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("Cookie", [item.strip() for item in response["Vary"].split(",")])

    def assertPublished(self, response, name):
        """The status, the exact body and the header names of one published answer."""
        example = PUBLISHED[name]
        self.assertBoundary(response)
        self.assertEqual(response.status_code, example["status"])
        headers = [header for header, _ in example["headers"]]
        if "body" in example:
            body = response.json()
            if name == "csrf-200":  # The published token is a placeholder.
                self.assertGreater(len(body["csrfToken"].strip()), 0)
                body["csrfToken"] = example["body"]["csrfToken"]
            self.assertEqual(body, example["body"])
            self.assertEqual(response["Content-Type"], "application/json")
        else:
            self.assertEqual(response.content, b"")
        for header in ("Retry-After", "X-Globiq-Session-Binding"):
            self.assertEqual(header in response.headers, header in headers, header)
        self.assertEqual(len(response.cookies), headers.count("Set-Cookie"))


class PublishedAnswers(SessionRouteCase):
    def test_every_published_refusal_of_the_four_routes(self):
        causes = {
            "INVALID_REQUEST": views.InvalidRequest(), "AUTHENTICATION_FAILED": services.AuthenticationFailed(),
            "AUTHENTICATION_REQUIRED": services.AuthenticationRequired(),
            "SESSION_BINDING_MISMATCH": services.BindingMismatch(), "RATE_LIMITED": attempts.RateLimited(420),
            "INTERNAL_ERROR": KeyError("synthetic"), "IDENTITY_UNAVAILABLE": OperationalError("synthetic"),
        }
        entry = {"csrf": (views, "get_token"), "login": (services, "sign_in"),
                 "session": (services, "current_session"), "logout": (services, "sign_out")}
        seen = 0
        for name, example in PUBLISHED.items():
            route = name.split("-", 1)[0]
            if route not in ROUTES or "body" not in example or "error" not in example["body"]:
                continue
            code = example["body"]["error"]["code"]
            seen += 1
            with self.subTest(name):
                if code == "CSRF_REJECTED":
                    response = (self.login(csrf=False) if route == "login"
                                else self.logout(HTTP_X_CSRFTOKEN="x" * 64))
                else:
                    with mock.patch.object(*entry[route], side_effect=causes[code]):
                        response = {"login": self.login, "logout": self.logout}.get(
                            route, lambda: self.http.get(ROUTES[route][1], secure=True))()
                self.assertPublished(response, name)
                if code == "RATE_LIMITED":
                    self.assertEqual(response["Retry-After"], "420")
        self.assertEqual(seen, 17)

    def test_published_successes_and_cookie_attributes(self):
        response = self.http.get("/auth/csrf/", secure=True)
        self.assertPublished(response, "csrf-200")
        self.patch(services, "current_session", return_value=(1042, BINDING))
        self.patch(services, "sign_out", return_value=None)

        def signed_in(request, *_):
            request.session["synthetic"] = "value"
            rotate_token(request)
        self.patch(services, "sign_in", side_effect=signed_in)
        current = self.http.get("/auth/session/", secure=True)
        self.assertPublished(current, "session-200")
        self.assertEqual(current["X-Globiq-Session-Binding"], BINDING)
        login = self.login()
        self.assertPublished(login, "login-204")
        self.assertEqual(set(login.cookies), {SESSION, CSRF})
        for cookie in (response.cookies[CSRF], *login.cookies.values()):
            self.assertTrue(cookie["secure"] and cookie["httponly"])
            self.assertEqual((cookie["samesite"], cookie["path"]), ("Lax", "/"))
            self.assertFalse(cookie["domain"] or cookie["expires"] or cookie["max-age"])
        self.token = self.http.get("/auth/csrf/", secure=True).json()["csrfToken"]
        self.assertPublished(self.logout(), "logout-204")

    def test_an_interface_error_is_an_outage_and_an_unsupported_method_is_not_a_contract_answer(self):
        self.patch(services, "current_session", side_effect=InterfaceError("synthetic"))
        self.assertPublished(self.http.get("/auth/session/", secure=True), "session-503-IDENTITY_UNAVAILABLE")
        response = self.http.get("/auth/login/", secure=True)
        self.assertEqual(response.status_code, 405)
        self.assertBoundary(response)
        self.assertBoundary(self.http.get("/auth/unknown/", secure=True))

    def test_errors_of_the_framework_get_the_contract_answer(self):
        bad_host = self.http.get("/auth/session/", secure=True, HTTP_HOST="foreign.invalid")
        self.assertEqual(bad_host.json()["error"]["code"], "INVALID_REQUEST")
        self.assertBoundary(bad_host)
        with mock.patch("django.middleware.common.CommonMiddleware.process_request", side_effect=KeyError("x")):
            broken = self.http.get("/auth/session/", secure=True)
        self.assertPublished(broken, "session-500-INTERNAL_ERROR")

    def test_a_read_ignores_what_the_contract_does_not_define(self):
        self.patch(services, "current_session", return_value=(1042, BINDING))
        response = self.http.get("/auth/session/?user_id=7&org_id=foreign", secure=True, HTTP_ACCEPT="text/html",
                                 HTTP_X_USER="7", HTTP_X_ROLE="Reviewer")
        self.assertEqual((response.status_code, response.json()), (200, {"userId": 1042}))


class SignInRequest(SessionRouteCase):
    def test_published_invalid_bodies_and_addresses(self):
        sign_in = self.patch(services, "sign_in")
        cases = load("examples/invalid/Login.json")["cases"]
        self.assertEqual(len(cases), 35)
        for case in cases:
            with self.subTest(case["id"]):
                self.assertPublished(self.login(case["value"]), "login-400-INVALID_REQUEST")
        for case in load("examples/invalid/Email.json")["cases"]:
            with self.subTest(case["id"]):
                self.assertIsNone(email_key(case["value"]))
        sign_in.assert_not_called()

    def test_other_malformed_requests(self):
        sign_in = self.patch(services, "sign_in")
        text = json.dumps(VALID)
        for name, options in {
            "not json": {"body": "{"}, "empty": {"body": ""}, "list": {"body": "[]"}, "null": {"body": "null"},
            "deep": {"body": "[" * 100_000}, "not utf-8": {"body": b"\xff\xfe"},
            "repeated member": {"body": text[:-1] + ', "email": "other@example.com"}'},
            "lone surrogate": {"body": '{"email": "sara@example.com", "password": "\\ud800"}'},
            "text body": {"content_type": "text/plain"},
            "form body": {"body": "email=sara%40example.com&password=x",
                          "content_type": "application/x-www-form-urlencoded"},
            "multipart body": {"body": b"--x\r\n\r\n--x--\r\n", "content_type": "multipart/form-data; boundary=x"},
            "query": {"path": "/auth/login/?email=sara@example.com"},
        }.items():
            with self.subTest(name):
                self.assertPublished(self.login(**options), "login-400-INVALID_REQUEST")
        sign_in.assert_not_called()

    def test_limits_of_length_and_exact_values(self):
        sign_in = self.patch(services, "sign_in", side_effect=services.AuthenticationFailed)
        local, label = "a" * 64, "b" * 61
        longest = f"{local}@{label}b.{label}.{label}.co"
        self.assertEqual(len(longest), 254)
        for body, accepted in (
            ({"email": longest, "password": "x"}, True), ({"email": "a" + longest, "password": "x"}, False),
            ({"email": longest + "m", "password": "x"}, False),
            ({**VALID, "password": "x" * 128}, True), ({**VALID, "password": "x" * 129}, False),
        ):
            self.assertEqual(self.login(body).status_code, 401 if accepted else 400)
        self.login({"email": "S.Ara+Work@Example.COM", "password": " Exact pass "})
        self.assertEqual(sign_in.call_args.args[1:3], ("s.ara+work@example.com", " Exact pass "))

    def test_csrf_is_first_and_needs_the_whole_pair_and_the_origin(self):
        sign_in = self.patch(services, "sign_in")
        for name, options in {
            "missing": {"csrf": False}, "wrong": {"HTTP_X_CSRFTOKEN": "x" * 64},
            "foreign origin": {"HTTP_ORIGIN": "https://foreign.invalid"},
            "malformed body": {"csrf": False, "body": "{"},
        }.items():
            with self.subTest(name):
                self.assertPublished(self.login(**options), "login-403-CSRF_REJECTED")
        self.http.cookies[CSRF] = "malformed"
        self.assertPublished(self.login(), "login-403-CSRF_REJECTED")
        del self.http.cookies[CSRF]
        self.assertPublished(self.login(), "login-403-CSRF_REJECTED")
        sign_in.assert_not_called()


class SignInOrder(SessionRouteCase):
    """The 128 published combinations of faults, through the real view and the real service."""

    def answer(self, facts):
        user = SimpleNamespace(pk=1042, backend="synthetic")
        grants, failures = mock.Mock(), []

        @contextmanager
        def transaction(**_):
            yield
            if not facts["grantCommitted"] and grants.objects.create.called:
                raise OperationalError("synthetic commit failure")

        def check(_):
            if not facts["limitStateAvailable"]:
                raise OperationalError("synthetic")
            if not facts["belowLimits"]:
                raise attempts.RateLimited(420)

        def authenticate(*_, **__):
            if not facts["identityAvailable"]:
                raise OperationalError("synthetic")
            return user if facts["credentialsAndEligibility"] else None

        def login(request, *_, **__):
            request.session["synthetic"] = "value"
            rotate_token(request)

        accounts = mock.Mock()
        accounts().objects.select_for_update().filter().order_by.return_value = [user]
        with (mock.patch.object(services.transaction, "atomic", transaction),
              mock.patch.object(services.Attempt, "check", check), mock.patch.object(services.Attempt, "lock"),
              mock.patch.object(services.Attempt, "record_failure", lambda _: failures.append(1)),
              mock.patch.multiple(services, authenticate=authenticate, get_user_model=accounts, SessionGrant=grants,
                                  login=login, record_event=mock.DEFAULT, _eligible=lambda *_: True,
                                  database_now=lambda: datetime.now(timezone.utc))):
            response = self.login(VALID if facts["shapeValid"] else {"username": "sara", "password": "x"},
                                  csrf=facts["csrfValid"])
        return response, failures

    def test_all_published_combinations(self):
        self.assertEqual(len(ORDER["order"]), 128)
        self.assertEqual(len({tuple(case["facts"].values()) for case in ORDER["order"]}), 128)
        for case in ORDER["order"]:
            with self.subTest(case["id"]):
                self.token = self.http.get("/auth/csrf/", secure=True).json()["csrfToken"]
                self.http.cookies.pop(SESSION, None)
                response, failures = self.answer(case["facts"])
                expected = case["expected"]
                name = f"login-{expected['status']}" + (f"-{expected['code']}" if expected["code"] else "")
                self.assertPublished(response, name)
                self.assertEqual(SESSION in response.cookies, expected["grant"])
                # Only the refused credentials count.
                self.assertEqual(len(failures), int(expected["status"] == 401))


class Waits(SimpleTestCase):
    NOW = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)

    def test_published_waits(self):
        self.assertEqual(len(ORDER["retryAfter"]), 9)
        for case in ORDER["retryAfter"]:
            with self.subTest(case["id"]):
                decisive = [
                    self.NOW - timedelta(seconds=case[key]["ageSeconds"]) if case[key]["count"] >= limit else None
                    for key, limit in (("emailFailures", attempts.EMAIL_LIMIT), ("sourceFailures", attempts.SOURCE_LIMIT))
                ]
                wait = attempts.retry_after(decisive, self.NOW)
                self.assertEqual(wait if wait is None else str(wait), case["retryAfter"])

    def test_the_limits_are_those_of_the_contract(self):
        policy = load("contracts/mixed/session-login.v1.policy.json")["limits"]
        self.assertEqual((attempts.EMAIL_LIMIT, attempts.SOURCE_LIMIT, attempts.WINDOW),
                         (policy["perEmail"], policy["perSource"], timedelta(minutes=policy["windowMinutes"])))


class ClientSource(SimpleTestCase):
    @override_settings(TRUSTED_PROXIES=[ip_network("127.0.0.1/32")],
                       SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"))
    def test_proxy_metadata_and_canonical_sources(self):
        self.assertEqual(self.source("::ffff:203.0.113.4"), "203.0.113.4")
        self.assertEqual(self.source("127.0.0.1", "fe80::1%zone"), "127.0.0.1")
        response = Client().get("/auth/csrf/", HTTP_X_FORWARDED_PROTO="https,http")
        self.assertEqual(response.status_code, 301)
        response = Client().get("/auth/csrf/", secure=True, REMOTE_ADDR="203.0.113.1",
                                HTTP_X_FORWARDED_FOR="192.0.2.1", HTTP_FORWARDED="proto=http")
        self.assertNotIn("HTTP_X_FORWARDED_FOR", response.wsgi_request.META)
        self.assertNotIn("HTTP_FORWARDED", response.wsgi_request.META)

    def source(self, peer, forwarded=None):
        extra = {} if forwarded is None else {"HTTP_X_FORWARDED_FOR": forwarded}
        return attempts.client_source(RequestFactory().post("/auth/login/", REMOTE_ADDR=peer, **extra))

    def test_a_forwarded_address_is_ignored_by_default(self):
        self.assertEqual(settings.TRUSTED_PROXIES, [])
        self.assertEqual(self.source("203.0.113.9", "198.51.100.7"), "203.0.113.9")

    @override_settings(TRUSTED_PROXIES=[ip_network("10.0.0.0/8"), ip_network("2001:db8::/64")])
    def test_only_a_trusted_proxy_reports_a_client(self):
        for peer, forwarded, expected in (
            ("203.0.113.9", "198.51.100.7", "203.0.113.9"),              # An unlisted peer cannot report.
            ("10.0.0.1", "198.51.100.7", "198.51.100.7"),
            ("10.0.0.1", "192.0.2.66, 198.51.100.7", "198.51.100.7"),    # The client wrote the left part.
            ("10.0.0.1", "198.51.100.7, 10.0.0.2", "198.51.100.7"),
            ("2001:db8::1", "198.51.100.7", "198.51.100.7"),
            ("::ffff:10.0.0.1", "::ffff:198.51.100.7", "198.51.100.7"),
            ("10.0.0.1", None, "10.0.0.1"), ("10.0.0.1", "", "10.0.0.1"), ("10.0.0.1", "unknown", "10.0.0.1"),
            ("10.0.0.1", "198.51.100.7, garbage", "10.0.0.1"),
        ):
            with self.subTest(peer=peer, forwarded=forwarded):
                self.assertEqual(self.source(peer, forwarded), expected)

    def test_the_https_marker_counts_only_from_a_trusted_proxy(self):
        marker = {"HTTP_X_FORWARDED_PROTO": "https"}
        with override_settings(SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https")):
            with override_settings(TRUSTED_PROXIES=[ip_network("127.0.0.0/8")]):
                self.assertEqual(Client().get("/auth/csrf/", **marker).status_code, 200)
                self.assertEqual(Client().get("/auth/csrf/", REMOTE_ADDR="203.0.113.9", **marker).status_code, 301)
        self.assertEqual(Client().get("/auth/csrf/", **marker).status_code, 301)


class SignOutRequest(SessionRouteCase):
    def test_exactly_one_canonical_binding_and_nothing_else(self):
        sign_out = self.patch(services, "sign_out")
        values = [case["value"] for case in load("examples/invalid/Binding.json")["cases"]]
        values = [value for value in values if isinstance(value, str)] + [None, f"{BINDING},{BINDING}"]
        for value in values:
            with self.subTest(value=value):
                self.assertPublished(self.logout(value), "logout-400-INVALID_REQUEST")
        for name, options in {"empty object": {"body": b"{}"}, "body": {"body": b'{"grant":"x"}'},
                              "query": {"path": "/auth/logout/?all=true"},
                              "chunked": {"HTTP_TRANSFER_ENCODING": "chunked"}}.items():
            with self.subTest(name):
                self.assertPublished(self.logout(**options), "logout-400-INVALID_REQUEST")
        sign_out.assert_not_called()

    def test_csrf_is_first(self):
        sign_out = self.patch(services, "sign_out")
        self.assertPublished(self.logout("not canonical", HTTP_X_CSRFTOKEN="x" * 64), "logout-403-CSRF_REJECTED")
        self.assertPublished(self.logout(HTTP_ORIGIN="https://foreign.invalid"), "logout-403-CSRF_REJECTED")
        sign_out.assert_not_called()

    def test_a_generated_binding_is_canonical(self):
        published = json.loads((CONTRACT / "contracts/http/session-binding.v1.schema.json").read_text("utf-8"))["pattern"]
        for _ in range(500):
            value = secrets.token_urlsafe(32)
            self.assertTrue(services.BINDING.fullmatch(value) and re.search(published, value))


class NoRefusalWritesACookie(SessionRouteCase):
    def test_no_cookie_and_unreadable_cookies(self):
        self.assertPublished(self.http.get("/auth/session/", secure=True), "session-401-AUTHENTICATION_REQUIRED")
        self.assertPublished(self.logout(), "logout-401-AUTHENTICATION_REQUIRED")
        expired = SessionStore()
        expired["synthetic"] = "value"
        with mock.patch("django.core.signing.time.time", return_value=1_000_000_000):
            expired.save()
        for value in ("tampered", expired.session_key):
            self.http.cookies[SESSION] = value
            with self.subTest(value=value[:8]):
                self.assertPublished(self.http.get("/auth/session/", secure=True),
                                     "session-401-AUTHENTICATION_REQUIRED")
                self.assertPublished(self.logout(), "logout-401-AUTHENTICATION_REQUIRED")
                # The same rule holds for every other protected route.
                self.assertNotIn(SESSION, self.http.get("/api/v1/trade-cases", secure=True).cookies)

    def test_enrollment_requires_unique_canonical_user_ids_in_an_object(self):
        from globiq.platform.identity.management.commands.email_accounts import _resolutions
        from django.core.management import CommandError, call_command
        import tempfile
        self.assertEqual(_resolutions([("1", "a@example.test")]), {1: "a@example.test"})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "verification.json"
            for raw in ('[["1","a@example.test"]]', '{"01":"a@example.test"}', '{"0":"a@example.test"}',
                        '{"1":"a@example.test","1":"b@example.test"}', '{" 1":"a@example.test"}'):
                path.write_text(raw, encoding="utf-8")
                with self.subTest(raw=raw), self.assertRaises(CommandError):
                    call_command("email_accounts", "enroll", file=path)

    def test_form_token_cannot_replace_the_header(self):
        for route in ("/auth/login/", "/auth/logout/"):
            response = self.http.post(route, {"csrfmiddlewaretoken": self.token}, secure=True, HTTP_ORIGIN=ORIGIN)
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()["error"]["code"], "CSRF_REJECTED")
            self.assertFalse(response.cookies)

    def test_membership_answers_are_unchanged(self):
        response = self.http.post("/membership/organizations/", "{}", content_type="application/json", secure=True)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(set(response.json()), {"detail"})
        self.assertBoundary(response)
        self.assertBoundary(self.http.get("/api/v1/trade-cases", secure=True))


if __name__ == "__main__":
    unittest.main()
