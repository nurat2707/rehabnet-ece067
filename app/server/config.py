"""Paths and security settings. See docs/OPERATIONS.md for every environment variable.

REHABNET_ENV
  production (default) - secure defaults: doctors must use two-factor sign-in, the API documentation is off, the
                         token secret and data key must come from the environment (never from a file next to the
                         data), HTTPS is enforced (HSTS + redirect) unless the request comes from localhost.
  development          - for running the demo on one computer (run_app.ps1): keys may live in
                         app/data/secrets.json, two-factor is optional, /docs is available.
"""
import os

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP_DIR)
DATA_DIR = os.environ.get("REHABNET_DATA_DIR", os.path.join(APP_DIR, "data"))
WEB_DIR = os.path.join(APP_DIR, "web")
REF_DIR = os.path.join(APP_DIR, "data", "references")
DB_URL = os.environ.get("REHABNET_DB_URL", "sqlite:///" + os.path.join(DATA_DIR, "rehabnet.db").replace("\\", "/"))
CUSTOM_DIR = os.path.join(DATA_DIR, "custom")   # built models of doctor-created exercises (Milestone 8)


def env() -> str:
    return os.environ.get("REHABNET_ENV", "production").strip().lower()


def production() -> bool:
    return env() != "development"


def flag(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


def require_doctor_mfa() -> bool:
    return flag("REHABNET_REQUIRE_DOCTOR_MFA", production())


# sessions
SESSION_HOURS = float(os.environ.get("REHABNET_SESSION_HOURS", 12))        # absolute lifetime of a sign-in
SESSION_IDLE_MINUTES = float(os.environ.get("REHABNET_SESSION_IDLE_MINUTES", 120))   # signed out after this idle time
TEMP_PASSWORD_HOURS = float(os.environ.get("REHABNET_TEMP_PASSWORD_HOURS", 72))      # a temporary password expires
# data protection (docs/DATA_PROTECTION.md)
RETENTION_DAYS = max(365, int(os.environ.get("REHABNET_RETENTION_DAYS", 365)))   # deleted data is erased after this; at least a year (DPDP rule 8(3))
MIN_AGE = 18


def privacy_contact() -> str:
    """The person patients can write to about their data (DPDP rule 9), e.g. "Dr. A. Rao, privacy@clinic.example"."""
    return os.environ.get("REHABNET_PRIVACY_CONTACT", "").strip()


# request limits
MAX_BODY_BYTES = int(os.environ.get("REHABNET_MAX_BODY_BYTES", 1_000_000))
MAX_UPLOAD_BYTES = int(os.environ.get("REHABNET_MAX_UPLOAD_BYTES", 12_000_000))   # exercise recordings only
# live sessions
WS_MAX_MESSAGE_BYTES = 64 * 1024
WS_MAX_FPS = 200          # messages per second per connection; faster senders are slowed down (backpressure)
WS_MAX_FRAMES = 60_000    # per session (30 min of a 30 fps camera)
WS_MAX_MINUTES = 30
WS_MAX_PER_USER = 2
# addresses of reverse proxies whose X-Forwarded-For may be trusted (comma separated)
TRUSTED_PROXIES = [x.strip() for x in os.environ.get("REHABNET_TRUSTED_PROXIES", "127.0.0.1").split(",") if x.strip()]
