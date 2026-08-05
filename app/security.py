"""Auth and token signing, stdlib only.

Two separate concerns live here:
  * tutor login   -> a signed cookie
  * student signing -> a short-lived signed token embedded in the sign form

Both use the same HMAC envelope. Nothing here needs a database round trip,
which matters because the sign page has to be fast on a bad connection.
"""
import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Optional

from fastapi import Request

from .config import ALLOWED_EMAIL_DOMAINS, AUTH_TTL, INSTITUTION, SECRET_KEY
from .db import get_db

_PBKDF2_ROUNDS = 240_000
# Ambiguous characters removed: no O/0, no I/1/L. Students type these.
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

AUTH_COOKIE = "idc_auth"


# --------------------------------------------------------------------------
# passwords
# --------------------------------------------------------------------------
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${_PBKDF2_ROUNDS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, rounds, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(rounds)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


# --------------------------------------------------------------------------
# who the app is for
# --------------------------------------------------------------------------
def email_problem(email: str) -> Optional[str]:
    """None if this address may be used, otherwise what to tell the person.

    Registration and the workshop peer-tutor sign-in both call this, so the
    two can't drift apart: an address that can't hold an account can't claim
    peer-tutor credit either.
    """
    local, at, domain = email.strip().lower().partition("@")
    if not (at and local and domain and "." in domain):
        return "That doesn't look like an email address."
    if ALLOWED_EMAIL_DOMAINS and domain not in ALLOWED_EMAIL_DOMAINS:
        return f"Use your {INSTITUTION} email address — accounts are for {INSTITUTION} peer tutors."
    return None


# --------------------------------------------------------------------------
# signed tokens
# --------------------------------------------------------------------------
def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign_token(payload: dict, ttl: int) -> str:
    body = dict(payload, exp=int(time.time()) + ttl)
    raw = _b64e(json.dumps(body, separators=(",", ":")).encode())
    sig = hmac.new(SECRET_KEY.encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{raw}.{sig}"


def read_token(token: Optional[str]) -> Optional[dict]:
    if not token or "." not in token:
        return None
    raw, _, sig = token.rpartition(".")
    expected = hmac.new(SECRET_KEY.encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        body = json.loads(_b64d(raw))
    except (ValueError, json.JSONDecodeError):
        return None
    if body.get("exp", 0) < time.time():
        return None
    return body


# --------------------------------------------------------------------------
# session codes
# --------------------------------------------------------------------------
def new_session_code(conn) -> str:
    """Six characters a student can read off a projector and type correctly."""
    for _ in range(40):
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(6))
        row = conn.execute(
            "SELECT 1 FROM session WHERE code = ? AND status = 'open'", (code,)
        ).fetchone()
        if row is None:
            return code
    raise RuntimeError("could not allocate a free session code")


# --------------------------------------------------------------------------
# tutor identity
# --------------------------------------------------------------------------
def issue_auth_cookie(response, tutor_id: int) -> None:
    response.set_cookie(
        AUTH_COOKIE,
        sign_token({"tid": tutor_id}, AUTH_TTL),
        max_age=AUTH_TTL,
        httponly=True,
        samesite="lax",
        path="/",
    )


def clear_auth_cookie(response) -> None:
    response.delete_cookie(AUTH_COOKIE, path="/")


def current_tutor(request: Request) -> Optional[dict]:
    payload = read_token(request.cookies.get(AUTH_COOKIE))
    if not payload:
        return None
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, name, email, cohort FROM tutor WHERE id = ?", (payload["tid"],)
        ).fetchone()
    return dict(row) if row else None


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else ""
