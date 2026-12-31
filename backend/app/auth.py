import base64
import hashlib
import hmac
import os
import time
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

bearer = HTTPBearer(auto_error=False)
TOKEN_TTL_SECONDS = 43200

def _secret() -> bytes:
    value = os.getenv("APP_SECRET_KEY", "")
    if len(value) < 32:
        raise RuntimeError("APP_SECRET_KEY must contain at least 32 characters")
    return value.encode()

def password_matches(password: str) -> bool:
    try:
        algorithm, iterations, salt, expected = os.getenv("AUTH_PASSWORD_HASH", "").split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations)).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False

def issue_token(username: str) -> str:
    payload = f"{username}:{int(time.time()) + TOKEN_TTL_SECONDS}".encode()
    signature = hmac.new(_secret(), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload + b"." + signature).decode().rstrip("=")

def require_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    unauthorized = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required",
                                 headers={"WWW-Authenticate": "Bearer"})
    if credentials is None:
        raise unauthorized
    try:
        raw = base64.urlsafe_b64decode(credentials.credentials + "=" * (-len(credentials.credentials) % 4))
        signature_size = hashlib.sha256().digest_size
        if len(raw) <= signature_size + 1 or raw[-signature_size - 1] != ord("."):
            raise unauthorized
        payload = raw[: -signature_size - 1]
        signature = raw[-signature_size:]
        expected = hmac.new(_secret(), payload, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            raise unauthorized
        username, expires = payload.decode().rsplit(":", 1)
        if int(expires) < int(time.time()) or not username:
            raise unauthorized
        return username
    except (ValueError, UnicodeDecodeError, RuntimeError):
        raise unauthorized
