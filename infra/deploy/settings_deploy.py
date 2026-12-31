"""Container settings for the synthetic dev/staging stacks. Not for production."""
import os

from django.core.exceptions import ImproperlyConfigured

from globiq.config.database import pooled
from globiq.config.settings import *  # noqa: F403

try:
    DATABASES = {"default": pooled({
        "ENGINE": "django.db.backends.postgresql",
        "HOST": os.environ["GLOBIQ_DB_HOST"],
        "PORT": os.environ.get("GLOBIQ_DB_PORT", "5432"),
        "NAME": os.environ["GLOBIQ_DB_NAME"],
        "USER": os.environ["GLOBIQ_DB_USER"],
        "PASSWORD": os.environ["GLOBIQ_DB_PASSWORD"],
    })}
except KeyError as missing:
    raise ImproperlyConfigured(f"{missing.args[0]} is required") from None
