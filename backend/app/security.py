"""Хеширование паролей (PBKDF2-SHA256 из стандартной библиотеки)."""

import base64
import hashlib
import hmac
import json
import secrets
import time

from app.config import settings

_ALGO = "pbkdf2_sha256"
_ITERATIONS = 390_000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return f"{_ALGO}${_ITERATIONS}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt_b64, digest_b64 = stored.split("$")
        iterations = int(iterations)
        salt = base64.b64decode(salt_b64, validate=True)
        expected = base64.b64decode(digest_b64, validate=True)
    except (ValueError, TypeError):
        return False
    if algo != _ALGO or not 1 <= iterations <= 2_000_000 or len(salt) != 16 or len(expected) != 32:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(iterations))
    return hmac.compare_digest(digest, expected)


def create_session_token(username: str, expires_at: int | None = None) -> str:
    payload = json.dumps(
        {"sub": username, "exp": expires_at or int(time.time()) + settings.auth_token_ttl_s},
        separators=(",", ":"),
    ).encode()
    encoded = base64.urlsafe_b64encode(payload).rstrip(b"=").decode()
    signature = hmac.new(settings.auth_secret.encode(), encoded.encode(), hashlib.sha256).digest()
    return f"{encoded}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode()}"


def verify_session_token(token: str) -> str | None:
    try:
        encoded, supplied_signature = token.split(".")
        signature = base64.urlsafe_b64decode(supplied_signature + "=" * (-len(supplied_signature) % 4))
        expected = hmac.new(settings.auth_secret.encode(), encoded.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            return None
        payload = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        claims = json.loads(payload)
        username, expires_at = claims["sub"], claims["exp"]
        if not isinstance(username, str) or not isinstance(expires_at, int) or expires_at <= int(time.time()):
            return None
        return username
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None
