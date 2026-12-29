# Session API for the web app (VS-001, increment 1)

How to call the four session routes that exist today and how to run them on your machine. The contract is [`packages/contracts/vs-001`](../../packages/contracts/vs-001/README.md) (IC-EP01-SESSION v3.1.0). If this page and the contract differ, the contract wins. `GET /auth/context/` is **not built yet**; it is increment 3.

## Routes

| Route | Send | Success | Refusals |
| --- | --- | --- | --- |
| `GET /auth/csrf/` | nothing | 200 `{"csrfToken"}`, CSRF cookie | 500, 503 |
| `POST /auth/login/` | `X-CSRFToken`, JSON with exactly `email` and `password` | 204, no body, session and CSRF cookies | 400, 401, 403, 429 with `Retry-After`, 500, 503 |
| `GET /auth/session/` | nothing | 200 `{"userId"}` and `X-Globiq-Session-Binding` | 401, 500, 503 |
| `POST /auth/logout/` | `X-CSRFToken`, `X-Globiq-Expected-Session-Binding`, no body, no query | 204, no body, **no cookie change** | 400, 401, 403, 412, 500, 503 |

Every refusal is `{"error": {"code", "message"}}`. Branch on `code`, never on `message`.

What the client must do:

* Read a new CSRF token after every sign-in. The older one gets 403.
* Read `GET /auth/session/` after a 204 sign-in. The 204 names no user.
* Keep the binding in memory only, and send back the one that belongs to the page that is signing out. A 412 means that the browser now holds another session: read the session again, and do not repeat the sign-out by itself.
* After a sign-out the browser still sends the old cookie. The server answers 401. This is expected.
* The cookies are HttpOnly and `__Host-`, so scripts cannot read them and they work over HTTPS only.
* Remove outer ASCII spaces from the typed email before sending it. The server refuses them with 400. Never change the password.
* `Retry-After` is a whole number of seconds. A session lasts at most one hour, and no request extends it.

The contract does not describe a method that a route does not support: the answer is 405 with the framework's `{"detail"}` body.

## Run it locally

You need Python with [`requirements.lock`](requirements.lock) installed and the PostgreSQL 17 programs. No PostgreSQL service is used or changed. The script makes its own database in `.devenv/identity-server-vs001/`, which Git ignores.

```sh
python scripts/dev/identity_server.py --port 8000
```

If `initdb` is not on the path, set `GLOBIQ_LOCAL_PG_BIN` first, for example to `C:\Program Files\PostgreSQL\17\bin`. The launcher uses a fresh path because the unpublished 0018 schema changed during audit. Earlier local clusters are left untouched. The accounts and their generated password are in `.devenv/identity-server-vs001/accounts.json`:

| Account | Use |
| --- | --- |
| `sara@example.test`, `omar@example.test` | can sign in; use both to test a change of person |
| `locked@`, `inactive@`, `pending@example.test` | the same neutral 401 as a wrong password |

`--session-seconds 60` gives a short session to test its end. `--reset` starts again with an empty database. That also clears the attempt limits.

In another terminal, `python tests/integration/vs001_session/live_smoke.py` checks the running server.

### The browser needs HTTPS on the same origin

The web app must reach `/auth` through its own HTTPS origin. For Vite, the settings that the server expects are:

```js
server: {
  https: { /* a local certificate */ },
  proxy: { '/auth': {
    target: 'http://127.0.0.1:8000', changeOrigin: false, xfwd: false,
    configure(proxy) {
      proxy.on('proxyReq', (out, req) => {
        for (const name of out.getHeaderNames()) {
          if (name === 'forwarded' || name.startsWith('x-forwarded-')) out.removeHeader(name)
        }
        out.setHeader('X-Forwarded-For', req.socket.remoteAddress)
        out.setHeader('X-Forwarded-Proto', req.socket.encrypted ? 'https' : 'http')
      })
    },
  } },
}
```

`changeOrigin: false` keeps the `Host` of the page, which the CSRF check compares with `Origin`. The proxy must replace forwarded headers from the client using its own socket. Only trusted peers may report HTTPS. Combined protocol values are discarded. Keep the upstream private. Local loopback trust assumes a single-user development machine. This proxy configuration was exercised with Vite 5.4.21 over loopback TLS and Django WSGI. The actual frontend and browser remain untested.

Run `python tests/integration/vs001_session/developer_postgres.py` in the existing API environment for a fresh temporary PostgreSQL 17 cluster, HTTP smoke and separate account, race and migration checks. It deletes only its temporary data. No hosted runner is invoked.

## Deployment settings

| Variable | Meaning |
| --- | --- |
| `GLOBIQ_TRUSTED_PROXIES` | Comma-separated networks of our own proxies. Empty by default. Only these may report a client address or HTTPS. Without it, everyone behind one proxy shares one source limit. |

Rotating `GLOBIQ_SECRET_KEY` ends every session and restarts the attempt counters.

## Accounts from before email sign-in

Migration 0018 adds the email and attempt tables, adds a nullable unique binding to session grants and widens security event actions. It copies no address, because no stored address was ever verified. Until an account is enrolled, it cannot sign in, and every session from before the migration is refused.

```sh
python manage.py email_accounts report                       # user numbers and states, never an address
python manage.py email_accounts enroll --file verified.json  # {"<user id>": "<verified address>"}, all or nothing
python manage.py email_accounts purge-attempts               # failures that no limit counts any more
```

Two accounts that store one address stay out until a person resolves both. Nothing is picked or merged.
