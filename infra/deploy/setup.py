"""One-off job, run as the database administrator: migrate, isolate, grant, seed. Safe to run again."""
import os
import runpy
import sys
from io import StringIO
from pathlib import Path

import django

here = Path(__file__).resolve().parent
root = here.parents[1]
sys.path[:0] = [str(root / "tests/integration/vs001_session"), str(root / "scripts/dev")]
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings_deploy")
django.setup()

from django.core.management import call_command  # noqa: E402
from django.db import connection, transaction  # noqa: E402
from psycopg import sql  # noqa: E402

from developer_postgres import RUNTIME, RUNTIME_GRANTS  # noqa: E402  The tested list.

call_command("migrate", interactive=False, verbosity=1)
call_command("provision_tenant_isolation", stdout=StringIO())

with transaction.atomic(), connection.cursor() as cursor:
    for statement in filter(None, (part.strip() for part in RUNTIME_GRANTS.split(";"))):
        if statement.startswith("CREATE ROLE"):
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [statement.split()[2]])
            if cursor.fetchone():
                continue
        cursor.execute(statement)
    password = sql.Literal(os.environ["GLOBIQ_RUNTIME_PASSWORD"]).as_string(cursor.connection)
    cursor.execute(f"ALTER ROLE {RUNTIME} PASSWORD {password}")

runpy.run_path(str(here / "seed.py"), run_name="__main__")
print("setup: done")
