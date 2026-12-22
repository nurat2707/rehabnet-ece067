"""Passwords (bcrypt), login tokens (JWT naming a server-side session), two-factor codes (TOTP, single use) and
encryption of stored health data (Fernet, with key rotation).

Keys (docs/OPERATIONS.md):
  REHABNET_JWT_SECRET   signs login tokens
  REHABNET_DATA_KEY     encrypts health data; several keys separated by commas = key rotation (the first encrypts,
                        all decrypt; tools/rotate_key.py re-encrypts everything with the first)
In production both must come from the environment (a secrets manager) - never from a file next to the database.
In development (REHABNET_ENV=development) they are generated into app/data/secrets.json on first start.
"""
from __future__ import annotations

import base64
import hmac
import io
import json
import os
import secrets
import time

import bcrypt
import jwt
import pyotp
import qrcode
from cryptography.fernet import Fernet, MultiFernet

from .config import DATA_DIR, production

_SECRETS_FILE = os.environ.get("REHABNET_SECRETS_FILE", os.path.join(DATA_DIR, "secrets.json"))


class ConfigError(RuntimeError):
    pass


def _load_secrets():
    jwt_secret, data_key = os.environ.get("REHABNET_JWT_SECRET"), os.environ.get("REHABNET_DATA_KEY")
    if jwt_secret and data_key:
        return jwt_secret, data_key
    if production() and "REHABNET_SECRETS_FILE" not in os.environ:
        raise ConfigError("Production mode: set REHABNET_JWT_SECRET and REHABNET_DATA_KEY in the environment (see "
                          "docs/OPERATIONS.md), or run the local demo with REHABNET_ENV=development.")
    os.makedirs(os.path.dirname(_SECRETS_FILE) or ".", exist_ok=True)
    s = json.load(open(_SECRETS_FILE)) if os.path.exists(_SECRETS_FILE) else {}
    changed = False
    if "jwt" not in s:
        s["jwt"] = secrets.token_urlsafe(48); changed = True
    if "data_key" not in s:
        s["data_key"] = Fernet.generate_key().decode(); changed = True
    if changed:
        with open(_SECRETS_FILE, "w") as f:
            json.dump(s, f)
    return jwt_secret or s["jwt"], data_key or s["data_key"]


JWT_SECRET, _DATA_KEYS = _load_secrets()
if len(JWT_SECRET) < 32:
    raise ConfigError("REHABNET_JWT_SECRET must be at least 32 characters")
_FERNET = MultiFernet([Fernet(k.strip().encode()) for k in _DATA_KEYS.split(",") if k.strip()])


# ------------------------------------------------------------------ passwords
def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode()[:72], bcrypt.gensalt(rounds=12)).decode()


def check_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode()[:72], hashed.encode())
    except ValueError:
        return False


# checked for unknown usernames too, so the answer takes as long as for a real account (no username enumeration)
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))

_TEMP_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"   # no 0/o, 1/l/i: easy to read out and type


def new_temp_password() -> str:
    """15 random characters (~74 bits) in three groups, e.g. 'k7mqp-x3hwa-r9tze'."""
    return "-".join("".join(secrets.choice(_TEMP_ALPHABET) for _ in range(5)) for _ in range(3))


_COMMON = {
    "password", "passw0rd", "password1", "password12", "password123", "password1234", "p@ssw0rd", "qwerty", "qwertyuiop",
    "qwerty123", "qwerty12345", "123456", "1234567", "12345678", "123456789", "1234567890", "12345678910", "111111111111",
    "000000000000", "123123123123", "abc123", "abcdef", "abcdefgh", "abcdefghijkl", "iloveyou", "letmein", "welcome",
    "welcome123", "admin", "admin123", "administrator", "monkey", "dragon", "football", "baseball", "sunshine", "princess",
    "starwars", "trustno1", "whatever", "master", "superman", "batman", "shadow", "michael", "jennifer", "computer",
    "internet", "secret", "changeme", "changeme123", "rehabnet", "rehabnet123", "doctor", "patient", "hospital",
    "physio", "physiotherapy", "india123", "chennai", "bangalore", "mumbai", "zaq12wsx", "1q2w3e4r", "1qaz2wsx",
    "asdfghjkl", "zxcvbnm", "passwordpassword", "letmein123", "welcome1234",
}


def password_problem(pw: str, username: str = "") -> str | None:
    """Why a new password is not acceptable, or None. At least 12 characters, not a common password, not built from
    the username, not one repeated or sequential pattern."""
    if len(pw) < 12:
        return "Use at least 12 characters - a short sentence is easy to remember."
    if len(pw) > 128:
        return "Use at most 128 characters."
    low = pw.lower()
    if low in _COMMON or low.rstrip("!.0123456789") in _COMMON:
        return "That password is too common. Choose something less predictable."
    if username and len(username) >= 3 and username.lower() in low:
        return "Don't use your username in your password."
    if len(set(low)) < 5:
        return "Use more different characters."
    seq = "abcdefghijklmnopqrstuvwxyz0123456789"
    if any(low[i:i + 6] in seq or low[i:i + 6][::-1] in seq for i in range(len(low) - 5)):
        return "Avoid long sequences like 'abcdef' or '123456'."
    return None


# ------------------------------------------------------------------ tokens
def make_token(user_id: int, role: str, stage: str = "full", hours: float = 12, sid: str | None = None) -> str:
    """stage 'full' = signed in (sid = the server-side AuthSession); stage 'mfa' = password ok, waiting for the
    6-digit code (valid 5 minutes)."""
    now = int(time.time())
    exp = now + (300 if stage == "mfa" else int(hours * 3600))
    claims = {"sub": str(user_id), "role": role, "stage": stage, "iat": now, "exp": exp, "jti": secrets.token_urlsafe(12)}
    if sid:
        claims["sid"] = sid
    return jwt.encode(claims, JWT_SECRET, algorithm="HS256")


def read_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=["HS256"], options={"require": ["exp", "sub", "stage"]})
    except jwt.PyJWTError:
        return None


def new_session_id() -> str:
    return secrets.token_urlsafe(32)


# ------------------------------------------------------------------ two-factor (TOTP, e.g. Google Authenticator)
def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, username: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name="RehabNet")


def totp_qr_png_b64(uri: str) -> str:
    img = qrcode.make(uri)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def totp_step(secret: str, code: str, last_step: int = 0, at: float | None = None) -> int | None:
    """The 30-second time step the code belongs to (current one +-1), or None. A code is accepted only for a step
    after `last_step`, so each code works once (no replay)."""
    code = str(code or "").strip()
    if not secret or len(code) != 6 or not code.isdigit():
        return None
    t = time.time() if at is None else at
    totp = pyotp.TOTP(secret)
    step = int(t // 30)
    for d in (0, -1, 1):
        if hmac.compare_digest(totp.at(t + d * 30), code) and step + d > (last_step or 0):
            return step + d
    return None


def check_totp(secret: str, code: str) -> bool:
    """Code check without replay protection (only for confirming a NEW secret during set-up)."""
    return totp_step(secret, code, 0) is not None


# ------------------------------------------------------------------ encryption at rest
def encrypt_json(obj) -> bytes:
    return _FERNET.encrypt(json.dumps(obj, separators=(",", ":")).encode())


def decrypt_json(blob: bytes):
    return json.loads(_FERNET.decrypt(blob).decode()) if blob else None


def encrypt_text(t: str) -> str:
    return _FERNET.encrypt(t.encode()).decode()


def decrypt_text(t: str) -> str:
    return _FERNET.decrypt(t.encode()).decode()


def encrypt_bytes(b: bytes) -> bytes:
    return _FERNET.encrypt(b)


def decrypt_bytes(blob: bytes) -> bytes:
    return _FERNET.decrypt(blob)


def rotate_blob(blob: bytes) -> bytes:
    """Re-encrypt with the current (first) key - tools/rotate_key.py."""
    return _FERNET.rotate(blob) if blob else blob
