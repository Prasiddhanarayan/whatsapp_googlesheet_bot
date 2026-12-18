"""Access control (WhatsApp sender whitelist) and Twilio HMAC-SHA1 webhook verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from typing import Mapping


def normalize_phone(phone: str) -> str:
    """Normalize 'whatsapp:+91 98765-43210' or '+919876543210' into '+919876543210'."""
    cleaned = (phone or "").strip()
    if cleaned.lower().startswith("whatsapp:"):
        cleaned = cleaned.split(":", 1)[1].strip()
    digits_plus = re.sub(r"[^\d+]", "", cleaned)
    return digits_plus


def is_sender_allowed(sender: str, allowed_numbers_csv: str) -> bool:
    """Return True if sender matches ALLOWED_PHONE_NUMBER (supports comma-separated list)."""
    if not allowed_numbers_csv or not allowed_numbers_csv.strip():
        # Fail-closed in production when someone forgets to configure ALLOWED_PHONE_NUMBER
        return False
    norm_sender = normalize_phone(sender)
    if not norm_sender:
        return False
    allowed_set = {
        normalize_phone(item)
        for item in allowed_numbers_csv.split(",")
        if normalize_phone(item)
    }
    return norm_sender in allowed_set


def compute_twilio_signature(
    url: str, params: Mapping[str, str], auth_token: str
) -> str:
    """Compute Twilio's standard X-Twilio-Signature (HMAC-SHA1 + base64)."""
    payload = url
    for key in sorted(params.keys()):
        payload += f"{key}{params[key]}"
    digest = hmac.new(
        auth_token.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    return base64.b64encode(digest).decode("utf-8")


def verify_twilio_signature(
    url: str,
    params: Mapping[str, str],
    signature_header: str,
    auth_token: str,
) -> bool:
    """Constant-time verification of Twilio's X-Twilio-Signature header."""
    if not auth_token or not signature_header:
        return False
    expected = compute_twilio_signature(url, params, auth_token)
    return hmac.compare_digest(expected, signature_header.strip())


def verify_access_pin(provided_pin: str, expected_pin: str) -> bool:
    """Constant-time verification of the private PIN protecting the Mobile Voice PWA."""
    if not expected_pin:
        # Local dev convenience when APP_ACCESS_PIN is left blank
        return True
    if not provided_pin:
        return False
    return hmac.compare_digest(provided_pin.strip(), expected_pin.strip())

