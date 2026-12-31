"""Synthetic accounts and companies, using the seed of scripts/dev/identity_server.py."""
import os
import sys
from pathlib import Path

import django

root = Path(os.environ.get("GLOBIQ_ROOT", Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(root / "scripts/dev"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings_deploy")
django.setup()

from django.conf import settings  # noqa: E402

import identity_server  # noqa: E402

if not settings.SYNTHETIC_ORG_BOOTSTRAP:
    sys.exit("Seeding needs GLOBIQ_ENV=ci-synthetic")
identity_server.STATE = Path(os.environ.get("GLOBIQ_SEED_DIR", "/seed"))
identity_server.STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
identity_server.seed()
print(f"Accounts: {identity_server.STATE / 'accounts.json'}")
