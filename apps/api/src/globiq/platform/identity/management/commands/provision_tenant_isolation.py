"""Prepare or close tenant isolation as the database administrator (IC-EP04-065)."""
from django.core.management.base import BaseCommand
from django.db import connection, transaction

from ... import tenancy


class Command(BaseCommand):
    help = ("After the migrations, and after each new GLOBIQ_TENANT_PROOF_KEY: create the resolver role and store "
            "the key for the database. Needs an administrator connection, never the runtime role. "
            "--close removes the key, so every protected read stops.")

    def add_arguments(self, parser):
        parser.add_argument("--close", action="store_true")

    def handle(self, *args, close, **options):
        with transaction.atomic(), connection.cursor() as cursor:
            if close:
                cursor.execute("DELETE FROM identity_tenantproofkey")
            else:
                cursor.execute("SELECT current_schema()")
                for statement in tenancy.provisioning(cursor.fetchone()[0]):
                    cursor.execute(statement)
        self.stdout.write("Tenant isolation is closed" if close else "Tenant isolation is ready")
