"""GitHub webhook signature verification (X-Hub-Signature-256, HMAC-SHA256)."""

import hashlib
import hmac


def compute_signature(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify_signature(secret: str, body: bytes, signature_header: str | None) -> bool:
    """Constant-time comparison of the header against the expected signature."""
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    return hmac.compare_digest(compute_signature(secret, body), signature_header)
