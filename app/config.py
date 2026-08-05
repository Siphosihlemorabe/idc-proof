"""Configuration. Everything is env-overridable so the same code runs
locally, on a laptop during a workshop, and on a deployed host."""
import os
import secrets
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("IDC_DATA_DIR", BASE_DIR.parent / "data"))
MEDIA_DIR = DATA_DIR / "media"
DB_PATH = DATA_DIR / "idc.db"

DATA_DIR.mkdir(parents=True, exist_ok=True)
MEDIA_DIR.mkdir(parents=True, exist_ok=True)


def _secret_key() -> str:
    """Persist a generated key so cookies survive a restart in dev."""
    env = os.environ.get("IDC_SECRET_KEY")
    if env:
        return env
    key_file = DATA_DIR / "secret.key"
    if not key_file.exists():
        key_file.write_text(secrets.token_hex(32))
        key_file.chmod(0o600)
    return key_file.read_text().strip()


SECRET_KEY = _secret_key()

# How long a signing form stays valid once the student opens it.
SIGN_TOKEN_TTL = int(os.environ.get("IDC_SIGN_TTL", 15 * 60))
# How long after it started a session still accepts new signatures.
SESSION_MAX_AGE = int(os.environ.get("IDC_SESSION_MAX_AGE", 6 * 60 * 60))
# Login cookie lifetime.
AUTH_TTL = int(os.environ.get("IDC_AUTH_TTL", 30 * 24 * 60 * 60))

MAX_UPLOAD_BYTES = int(os.environ.get("IDC_MAX_UPLOAD", 12 * 1024 * 1024))
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/heic"}

# Public base URL, used to build the QR link. On a laptop serving a room,
# set this to the LAN address, e.g. http://10.0.0.14:8000
BASE_URL = os.environ.get("IDC_BASE_URL", "").rstrip("/")

TZ = ZoneInfo(os.environ.get("IDC_TZ", "Africa/Johannesburg"))

INSTITUTION = os.environ.get("IDC_INSTITUTION", "WeThinkCode_")

# Who may hold an account, and who may claim peer-tutor credit on a workshop.
# This is institution policy rather than a property of the code, so it stays
# overridable — an empty list turns the check off entirely.
ALLOWED_EMAIL_DOMAINS = tuple(
    part.strip().lower().lstrip("@")
    for part in os.environ.get(
        "IDC_ALLOWED_EMAIL_DOMAINS", "wethinkcode.co.za,student.wethinkcode.co.za"
    ).split(",")
    if part.strip()
)

# How many students must have signed before a session ends without the tutor
# confirming they meant it. Not a hard floor: a tutor may only have one session
# open at a time, so refusing outright would strand them when signing genuinely
# failed. See end_session() in routers/sessions.py.
MIN_STUDENTS = {
    "one_on_one": int(os.environ.get("IDC_MIN_ONE_ON_ONE", 1)),
    "workshop": int(os.environ.get("IDC_MIN_WORKSHOP", 3)),
}
