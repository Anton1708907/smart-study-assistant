import os
import hmac
import hashlib
import time
import base64
import json


SECRET = os.getenv("SECRET_KEY", "fallback-secret")


def _sign(payload: dict) -> str:
    """Create a signed token from payload dict."""
    data = json.dumps(payload, separators=(",", ":")).encode()
    encoded = base64.urlsafe_b64encode(data).decode()
    sig = hmac.new(SECRET.encode(), encoded.encode(), hashlib.sha256).hexdigest()
    return f"{encoded}.{sig}"


def _verify(token: str) -> dict | None:
    """Verify token signature and expiry. Returns payload or None."""
    try:
        encoded, sig = token.rsplit(".", 1)
        expected = hmac.new(SECRET.encode(), encoded.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(encoded).decode())
        if payload.get("exp", 0) < time.time():
            return None
        return payload
    except Exception:
        return None


def create_token(telegram_id: str, days: int = 30) -> str:
    """Create auth token valid for N days."""
    payload = {
        "tid": telegram_id,
        "exp": time.time() + days * 86400,
    }
    return _sign(payload)


def verify_token(token: str) -> str | None:
    """Returns telegram_id if valid, else None."""
    payload = _verify(token)
    return payload["tid"] if payload else None
