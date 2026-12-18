"""Application configuration loaded from environment variables / .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    # Allow running tests in environments where python-dotenv isn't installed yet.
    pass


@dataclass(frozen=True)
class Settings:
    """Runtime settings for the WhatsApp -> Google Sheets bot."""

    google_sheet_id: str = ""
    google_service_account_file: str = "credentials/service_account.json"
    google_service_account_json: str = ""

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.1-flash-lite"

    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_whatsapp_number: str = "whatsapp:+14155238886"

    allowed_phone_number: str = ""
    verify_twilio_signature: bool = False
    app_access_pin: str = ""

    bot_timezone: str = "Asia/Kolkata"
    clarify_ttl_seconds: int = 300
    digest_cron_secret: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        """Build Settings from current process environment."""
        verify_raw = os.getenv("VERIFY_TWILIO_SIGNATURE", "false").strip().lower()
        return cls(
            google_sheet_id=os.getenv("GOOGLE_SHEET_ID", "").strip(),
            google_service_account_file=os.getenv(
                "GOOGLE_SERVICE_ACCOUNT_FILE", "credentials/service_account.json"
            ).strip(),
            google_service_account_json=os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip(),
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").strip()
            or "gemini-3.1-flash-lite",
            twilio_account_sid=os.getenv("TWILIO_ACCOUNT_SID", "").strip(),
            twilio_auth_token=os.getenv("TWILIO_AUTH_TOKEN", "").strip(),
            twilio_whatsapp_number=os.getenv(
                "TWILIO_WHATSAPP_NUMBER", "whatsapp:+14155238886"
            ).strip(),
            allowed_phone_number=os.getenv("ALLOWED_PHONE_NUMBER", "").strip(),
            verify_twilio_signature=verify_raw in ("1", "true", "yes", "on"),
            app_access_pin=os.getenv("APP_ACCESS_PIN", "").strip(),
            bot_timezone=os.getenv("BOT_TIMEZONE", "Asia/Kolkata").strip() or "Asia/Kolkata",
            clarify_ttl_seconds=int(os.getenv("CLARIFY_TTL_SECONDS", "300")),
            digest_cron_secret=os.getenv("DIGEST_CRON_SECRET", "").strip(),
        )

    def has_google_credentials(self) -> bool:
        """Return True if either inline service account JSON or a local key file exists."""
        if self.google_service_account_json:
            return True
        return bool(self.google_service_account_file) and Path(
            self.google_service_account_file
        ).is_file()
