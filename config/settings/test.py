from .base import *  # noqa: F401,F403

DEBUG = False
SECRET_KEY = "test-secret-key-not-for-production"
# In-memory SQLite by default; set DATABASE_URL=postgres://... to run the suite (including the
# row-locking concurrency tests) against PostgreSQL.
_url = env("DATABASE_URL", "")
if _url.startswith(("postgres://", "postgresql://")):
    DATABASES = {"default": database_from_url(_url)}
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
AUTH_PASSWORD_VALIDATORS = []
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
CELERY_TASK_ALWAYS_EAGER = True


class _DisableMigrations:
    """Build tables straight from models: faster tests, no migration files needed."""

    def __contains__(self, item):
        return True

    def __getitem__(self, item):
        return None


MIGRATION_MODULES = _DisableMigrations()
