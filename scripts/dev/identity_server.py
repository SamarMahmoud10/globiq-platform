"""Run the real VS-001 session server on this machine, with its own throwaway PostgreSQL.

    python scripts/dev/identity_server.py [--port 8000] [--db-port 55438] [--session-seconds N] [--reset]

It needs the PostgreSQL 17 programs (initdb, pg_ctl) and a Python environment with apps/api/requirements.lock.
Everything it creates lives in .devenv/identity-server-vs001/, which Git ignores: a new database cluster, a random database
password, a random secret key and synthetic accounts with a random password. It never connects to another PostgreSQL
server. Stop it with Ctrl+C. The steps for the browser are in apps/api/SESSION_API.md.

This is a development aid. It is not product evidence: that comes from the hosted PostgreSQL suites.
"""
import argparse
from contextlib import contextmanager
import csv
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".devenv/identity-server-vs001"
CLUSTER = STATE / "pgdata"
DATABASE, USER = "globiq_local_identity", "globiq_local"
ACCOUNTS = ("sara", "omar", "locked", "inactive", "pending")


def program(name):
    found = shutil.which(name, path=os.environ.get("GLOBIQ_LOCAL_PG_BIN")) or shutil.which(name)
    if found is None:
        sys.exit(f"BLOCKED_ENV: {name} was not found. Set GLOBIQ_LOCAL_PG_BIN to the bin folder of PostgreSQL 17.")
    return found


def kept_secret(name):
    path = STATE / name
    if not path.exists():
        path.write_text(secrets.token_urlsafe(48), encoding="ascii")
        path.chmod(0o600)
    return path.read_text(encoding="ascii")


def stop_database():
    """Stop the cluster of this script only, by its own data folder. Also after a run that was killed."""
    if (CLUSTER / "postmaster.pid").exists():
        subprocess.run([program("pg_ctl"), "-D", str(CLUSTER), "-m", "fast", "-w", "stop"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def start_database(port):
    if not (CLUSTER / "PG_VERSION").exists():
        kept_secret("db-password")
        subprocess.run([program("initdb"), "-D", str(CLUSTER), "-U", USER, "-E", "UTF8", "--locale=C",
                        "-A", "scram-sha-256", f"--pwfile={STATE / 'db-password'}"],
                       check=True, stdout=subprocess.DEVNULL)
    if (CLUSTER / "PG_VERSION").read_text().strip() != "17":
        sys.exit("BLOCKED_ENV: PostgreSQL 17 is required")
    subprocess.run([program("pg_ctl"), "-D", str(CLUSTER), "-w", "-l", str(STATE / "postgresql.log"),
                    "-o", f"-p {port} -c listen_addresses=127.0.0.1 -c unix_socket_directories=", "start"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def seed():
    """Create the synthetic accounts once, through the services of the product."""
    from django.contrib.auth import get_user_model
    from globiq.platform.identity import email_accounts, services
    from globiq.platform.identity.models import EmailCredential

    if EmailCredential.objects.exists():
        return
    generated = secrets.token_urlsafe(18)
    ids = {}
    for name in ACCOUNTS:
        token = email_accounts.provision(f"{name}@example.test", generated)
        if name != "pending":
            ids[name] = email_accounts.verify(token)
    services.set_account_lock(ids["locked"], locked=True)
    get_user_model().objects.filter(pk=ids["inactive"]).update(is_active=False)
    (STATE / "accounts.json").write_text(json.dumps({
        "note": "Synthetic accounts of this machine. sara and omar can sign in; the others are refused.",
        "password": generated, "emails": [f"{name}@example.test" for name in ACCOUNTS],
    }, indent=2), encoding="utf-8")


def private_state():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "nt":
        # chmod cannot restrict Windows ACLs. Remove inherited access before writing any secret.
        line = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"], text=True)
        sid = next(csv.reader([line.strip()]))[1]
        subprocess.run(["icacls", str(STATE), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"],
                       check=True, stdout=subprocess.DEVNULL)
    else:
        STATE.chmod(0o700)


@contextmanager
def database(port, seconds=3600):
    """One private loopback cluster for the duration of this developer process."""
    private_state()
    for name in [name for name in os.environ if name.startswith("PG") or name == "DATABASE_URL"]:
        del os.environ[name]
    start_database(port)
    try:
        os.environ.update({
            "DJANGO_SETTINGS_MODULE": "globiq.config.local_synthetic", "GLOBIQ_ENV": "local-synthetic",
            "GLOBIQ_SECRET_KEY": kept_secret("secret-key"), "GLOBIQ_ALLOWED_HOSTS": "localhost,127.0.0.1",
            "GLOBIQ_TRUSTED_PROXIES": "127.0.0.1/32,::1/128", "GLOBIQ_LOCAL_DB_PORT": str(port),
            "GLOBIQ_LOCAL_DB_PASSWORD": kept_secret("db-password"),
            "GLOBIQ_LOCAL_SESSION_SECONDS": str(seconds),
        })
        sys.path.insert(0, str(ROOT / "apps/api/src"))
        import psycopg
        with psycopg.connect(host="127.0.0.1", port=port, user=USER, dbname="postgres",
                             password=os.environ["GLOBIQ_LOCAL_DB_PASSWORD"], autocommit=True) as server:
            directory = Path(server.execute("SHOW data_directory").fetchone()[0])
            if not directory.samefile(CLUSTER):
                sys.exit("BLOCKED_ENV: unexpected PostgreSQL cluster")
            if server.execute("SELECT 1 FROM pg_database WHERE datname=%s", (DATABASE,)).fetchone() is None:
                server.execute(f"CREATE DATABASE {DATABASE}")
        import django
        from django.core.management import call_command
        django.setup()
        call_command("migrate", interactive=False, verbosity=0)
        yield
    finally:
        stop_database()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db-port", type=int, default=55438)
    parser.add_argument("--session-seconds", type=int, default=3600, help="a shorter session, to test its expiry")
    parser.add_argument("--reset", action="store_true", help="delete .devenv/identity-server-vs001 first")
    args = parser.parse_args()
    if not 1 <= args.session_seconds <= 3600:
        parser.error("--session-seconds must be 1 to 3600")
    if STATE.is_symlink() or STATE.is_junction() or CLUSTER.is_symlink() or CLUSTER.is_junction():
        parser.error("Refusing redirected local database storage")
    if not 1 <= args.db_port <= 65535 or not 1 <= args.port <= 65535:
        parser.error("Ports must be in 1..65535")
    stop_database()
    if args.reset and STATE.exists():
        shutil.rmtree(STATE)
    with database(args.db_port, args.session_seconds):
        from django.core.management import call_command
        seed()
        print(f"Session server: http://127.0.0.1:{args.port} behind an HTTPS proxy (see apps/api/SESSION_API.md)\n"
              f"Synthetic accounts: {STATE / 'accounts.json'}", flush=True)
        call_command("runserver", f"127.0.0.1:{args.port}", use_reloader=False)


if __name__ == "__main__":
    main()
