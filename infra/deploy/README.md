# VS-001: run the application with Docker

How to start the VS-001 application on your own computer with fictional data. You do not need to know DevOps, and you do not need Python, Node or PostgreSQL. **Nothing is deployed, and this is not a production guide.** No real data, account or document may be entered. The rules of the shared environments are in [the DevOps handoff](../../docs/07-operations/vs-001-devops-handoff.md).

## 1. What runs

| Part | What it does |
| --- | --- |
| `web` | Shows the pages and passes sign-in requests to the API (Caddy) |
| `api` | The backend |
| `db` | The database (PostgreSQL 17) |
| `certs`, `setup` | Run once, prepare everything and stop. **`Exited (0)` is correct** |

An *image* is a packaged, ready-to-run copy of one part. A *tag* such as `v0.1.0` is its version number.

## 2. Before you start

* Install [Docker](https://docs.docker.com/get-docker/) and start it. On Windows, use a WSL (Ubuntu) terminal.
* The images are built for Intel/AMD computers. On an Apple silicon Mac, run `export DOCKER_DEFAULT_PLATFORM=linux/amd64` first. This was not tried.

## 3. Testers: run a published version

You need only two files from this folder: `compose.yml` and `gen-env.sh`. Put them in an empty folder and open a terminal there.

```sh
sh gen-env.sh        # creates .env with random passwords. Run it once
```

Open `.env` in a text editor. Set the version you were asked to test, and who published it (lower case):

```sh
IMAGE_PREFIX=ghcr.io/<publisher>     # add this line
IMAGE_TAG=v0.1.0                     # change this line
```

```sh
docker compose up -d     # downloads and starts. The first time takes a few minutes
docker compose ps -a     # db, api, web: Up. certs, setup: Exited (0)
docker compose run --rm --no-deps -T setup cat /seed/accounts.json
```

The last command prints the test accounts and **one password for all of them**.

Open `https://localhost/sign-in`. The browser warns about the certificate, because it was made on your computer. Choose **Advanced**, then **Proceed to localhost**.

## 4. What to test

In scope: sign-in, sign-out, the end of a session and the workspace screen. Registration, password reset, the dashboard pages and AI are **not** in scope.

| Account | What you should see |
| --- | --- |
| `huda@example.test`, `karim@example.test` | Sign-in works. Founders of two different companies |
| `sara@example.test` | Sign-in works. Reviewer |
| `nour@example.test` | Sign-in works, with no workspace |
| `locked@example.test` | Sign-in is refused |

The `contexts` list in `accounts.json` says what every account that can sign in must see.

**Report a problem** with: the `IMAGE_TAG`, the account email, the steps, what you expected and what happened. Never send `.env` or the password.

## 5. Developers: build from your code

From the repository root:

```sh
cd infra/deploy
sh gen-env.sh
docker compose -f compose.yml -f compose.local.yml up --build -d
```

Run the last command again after you change code.

## 6. Stop, reset, change version

| You want to | Command |
| --- | --- |
| Stop | `docker compose down` |
| Delete all data and accounts | `docker compose down -v` |
| Change version | Edit `IMAGE_TAG`, then `docker compose up -d` |

Going back to an older version may need `docker compose down -v` first, because the database is not downgraded.

## 7. When something fails

| You see | Do this |
| --- | --- |
| `address already in use` | Add `HTTP_PORT=8080` and `HTTPS_PORT=8443` to `.env`, run `up -d` again, open `https://localhost:8443/sign-in` |
| `unauthorized` or `denied` while downloading | Check `IMAGE_PREFIX` and `IMAGE_TAG`. The package may still be private: ask the publisher |
| The page says sign-in is unavailable | `docker compose logs api setup --tail=40` and send the output to the developers |
| `.env already exists` | Nothing to do: keep using it |

## 8. A second environment: staging

`development` is the default. A separate `staging` with its own data can run beside it. Use different ports:

```sh
sh gen-env.sh staging .env.staging
printf 'HTTP_PORT=8081\nHTTPS_PORT=8444\n' >> .env.staging    # also set IMAGE_PREFIX and IMAGE_TAG
docker compose -p globiq-staging --env-file .env.staging up -d
```

Use the same `-p` and `--env-file` in every later command for staging. Both run on `localhost` and share browser cookies, so test each in a separate browser profile.

## 9. Automation

`.github/workflows/images.yml` builds both images, starts them and runs `scripts/dev/shared_smoke.py`. It publishes only after those pass, never from a pull request. In the `globiq` organization it publishes from the shared VS-001 branch (tag `dev`) and from `v*` tags.

## 10. Open items before any hosting

* Waitress listens on `0.0.0.0` inside its container. No port is published, but the handoff guide asks for a private address.
* `GLOBIQ_TRUSTED_PROXIES` covers the Docker network ranges and must be narrowed.
* The database certificate is self-made and lasts 825 days. There is no backup, monitoring or HSTS here.
