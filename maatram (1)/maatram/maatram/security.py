import hashlib
import hmac
import secrets
from cryptography.fernet import Fernet
from flask import current_app, session, request, abort


def _fernet():
    key = current_app.config["AADHAAR_ENC_KEY"]
    if not key:
        # Dev fallback: key derived from SECRET_KEY. Set AADHAAR_ENC_KEY in production.
        import base64
        key = base64.urlsafe_b64encode(
            hashlib.sha256(current_app.config["SECRET_KEY"].encode()).digest()).decode()
    return Fernet(key.encode())


def encrypt_aadhaar(number: str) -> str:
    return _fernet().encrypt(number.encode()).decode()


def decrypt_aadhaar(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


def hash_aadhaar(number: str) -> str:
    """Keyed hash for duplicate checking without decrypting stored values."""
    key = current_app.config["AADHAAR_HASH_KEY"].encode()
    return hmac.new(key, number.encode(), hashlib.sha256).hexdigest()


def mask_aadhaar(last4: str) -> str:
    return f"XXXX XXXX {last4}"


def csrf_token() -> str:
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


def check_csrf():
    if request.method in ("POST", "PUT", "DELETE", "PATCH"):
        sent = request.form.get("_csrf", "") or request.headers.get("X-CSRF-Token", "")
        expected = session.get("_csrf", "")
        if not expected or not hmac.compare_digest(sent, expected):
            abort(400, "Invalid or missing CSRF token.")
