"""Sign in through the running API and read the context. Usage: smoke.py URL ACCOUNTS_JSON"""
import json
import sys
import urllib.request
from http.cookies import SimpleCookie

base, accounts = sys.argv[1], json.load(open(sys.argv[2], encoding="utf-8"))
jar = {}


def call(path, body=None, token=None):
    headers = {"Host": "localhost", "X-Forwarded-Proto": "https", "Origin": "https://localhost",
               "Content-Type": "application/json", "Cookie": "; ".join(f"{k}={v}" for k, v in jar.items())}
    if token:
        headers["X-CSRFToken"] = token
    data = json.dumps(body).encode() if body else None
    with urllib.request.urlopen(urllib.request.Request(base + path, data, headers), timeout=10) as reply:
        for line in reply.headers.get_all("Set-Cookie") or []:
            jar.update({k: v.value for k, v in SimpleCookie(line).items()})
        raw = reply.read()
        return reply.status, json.loads(raw) if raw else None


token = call("/auth/csrf/")[1]["csrfToken"]
assert call("/auth/login/", {"email": "huda@example.test", "password": accounts["password"]}, token)[0] == 204
assert call("/auth/context/")[0] == 200
print("smoke: sign-in and context OK")
