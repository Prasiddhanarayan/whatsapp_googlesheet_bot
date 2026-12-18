"""FastAPI server exposing the Mobile Voice Web App (PWA), /api/* endpoints, and optional /webhook."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Dict, Optional
from xml.sax.saxutils import escape as xml_escape

from fastapi import FastAPI, File, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from src.config import Settings
from src.digest import build_weekly_digest
from src.handlers import BotOrchestrator, ClarificationStore
from src.router import GeminiRouter
from src.security import is_sender_allowed, verify_access_pin, verify_twilio_signature
from src.sheets_client import (
    BaseSheetsClient,
    GSpreadSheetsClient,
    create_charter_royale_fixture,
)
from src.transcribe import download_and_transcribe_voice_note, transcribe_audio_bytes

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"


def build_twiml_reply(message: str) -> str:
    """Wrap plain text into Twilio's TwiML XML response format safely."""
    safe_msg = xml_escape(message)
    return f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{safe_msg}</Message></Response>'


class MessageRequest(BaseModel):
    """JSON payload for the Mobile Voice PWA, Siri Shortcuts, or local testing."""

    message: str
    sender: str = "mobile-web"


def _reply_supports_undo(reply: str) -> bool:
    return "Reply UNDO" in reply


def create_app(
    *,
    settings: Optional[Settings] = None,
    sheets_client: Optional[BaseSheetsClient] = None,
    orchestrator: Optional[BotOrchestrator] = None,
    voice_transcriber: Optional[Callable[[bytes, str], str]] = None,
) -> FastAPI:
    """Application factory so both production and tests can configure dependencies cleanly."""
    cfg = settings or Settings.from_env()

    if sheets_client is not None:
        sheets = sheets_client
        mode = "custom"
    elif cfg.google_sheet_id and cfg.has_google_credentials():
        sheets = GSpreadSheetsClient(
            cfg.google_sheet_id,
            service_account_file=cfg.google_service_account_file,
            service_account_json=cfg.google_service_account_json,
        )
        mode = "live"
    else:
        logger.warning(
            "Google Service Account credentials not configured yet; starting in offline dry-run mode."
        )
        sheets = create_charter_royale_fixture()
        mode = "dry_run"

    bot = orchestrator or BotOrchestrator(
        sheets=sheets,
        router=GeminiRouter(
            api_key=cfg.gemini_api_key,
            model=cfg.gemini_model,
            timezone_name=cfg.bot_timezone,
        ),
        clarifications=ClarificationStore(ttl_seconds=cfg.clarify_ttl_seconds),
    )

    transcriber = voice_transcriber or (
        lambda audio_bytes, mime_type: transcribe_audio_bytes(
            audio_bytes,
            api_key=cfg.gemini_api_key,
            model=cfg.gemini_model,
            mime_type=mime_type,
        )
    )

    app = FastAPI(
        title="Charter Royale · Voice & WhatsApp to Google Sheets Bot",
        description=(
            "100% free-forever Mobile Voice Web App (PWA) + Siri Shortcut API + optional "
            "WhatsApp webhook for multi-tab Google Sheets."
        ),
        version="1.1.0",
    )
    app.state.settings = cfg
    app.state.sheets = sheets
    app.state.orchestrator = bot
    app.state.mode = mode

    def require_pin(x_access_pin: str) -> None:
        if not verify_access_pin(x_access_pin, cfg.app_access_pin):
            raise HTTPException(status_code=401, detail="Invalid or missing access PIN.")

    # ------------------------------------------------------------------
    # Mobile Voice Web App (PWA) static routes — zero extra apps needed
    # ------------------------------------------------------------------
    @app.get("/", include_in_schema=False)
    def serve_pwa() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def serve_manifest() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "manifest.webmanifest",
            media_type="application/manifest+json",
        )

    @app.get("/icon.svg", include_in_schema=False)
    def serve_icon() -> FileResponse:
        return FileResponse(STATIC_DIR / "icon.svg", media_type="image/svg+xml")

    @app.get("/health")
    def health() -> Dict[str, str]:
        return {
            "status": "ok",
            "mode": app.state.mode,
            "sheet_id": cfg.google_sheet_id or "(dry-run-fixture)",
        }

    # ------------------------------------------------------------------
    # PIN-protected Mobile PWA & Siri Shortcut API endpoints
    # ------------------------------------------------------------------
    @app.get("/api/auth-check")
    def api_auth_check(x_access_pin: str = Header(default="")) -> Dict[str, object]:
        return {
            "mode": app.state.mode,
            "pin_required": bool(cfg.app_access_pin),
            "authorized": verify_access_pin(x_access_pin, cfg.app_access_pin),
        }

    @app.post("/api/message")
    def api_message(
        payload: MessageRequest,
        x_access_pin: str = Header(default=""),
    ) -> Dict[str, object]:
        require_pin(x_access_pin)
        try:
            reply = bot.handle_message(sender=payload.sender, message_text=payload.message)
        except Exception as exc:
            logger.exception("Error handling /api/message")
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {
            "reply": reply,
            "can_undo": _reply_supports_undo(reply),
            "mode": app.state.mode,
        }

    @app.post("/api/voice")
    async def api_voice(
        audio: UploadFile = File(...),
        x_access_pin: str = Header(default=""),
    ) -> Dict[str, object]:
        require_pin(x_access_pin)
        audio_bytes = await audio.read()
        if not audio_bytes:
            raise HTTPException(status_code=400, detail="Empty audio file uploaded.")

        mime_type = audio.content_type or "audio/webm"
        try:
            transcript = transcriber(audio_bytes, mime_type)
        except Exception as exc:
            logger.exception("Voice transcription failed on /api/voice")
            raise HTTPException(
                status_code=502,
                detail=f"Could not transcribe voice note: {exc}",
            ) from exc

        if not transcript.strip():
            return {
                "transcript": "",
                "reply": "I couldn't hear any speech in that recording — try speaking a little closer to the mic.",
                "can_undo": False,
                "mode": app.state.mode,
            }

        try:
            reply = bot.handle_message(sender="mobile-web", message_text=transcript)
        except Exception as exc:
            logger.exception("Error executing routed action from /api/voice")
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        return {
            "transcript": transcript,
            "reply": reply,
            "can_undo": _reply_supports_undo(reply),
            "mode": app.state.mode,
        }

    @app.post("/api/undo")
    def api_undo(x_access_pin: str = Header(default="")) -> Dict[str, str]:
        require_pin(x_access_pin)
        reply = bot.handle_message(sender="mobile-web", message_text="undo")
        return {"reply": reply}

    @app.get("/api/digest")
    def api_digest(x_access_pin: str = Header(default="")) -> Dict[str, str]:
        require_pin(x_access_pin)
        digest_text = build_weekly_digest(sheets, timezone_name=cfg.bot_timezone)
        return {"digest": digest_text}

    # ------------------------------------------------------------------
    # Optional Twilio WhatsApp webhook & local simulation endpoints
    # ------------------------------------------------------------------
    @app.post("/webhook")
    async def twilio_webhook(request: Request) -> Response:
        form = await request.form()
        params = {k: str(v) for k, v in form.items()}

        if cfg.verify_twilio_signature:
            sig = request.headers.get("X-Twilio-Signature", "")
            proto = request.headers.get("X-Forwarded-Proto", request.url.scheme)
            host = request.headers.get("X-Forwarded-Host", request.url.netloc)
            public_url = f"{proto}://{host}{request.url.path}"
            if request.url.query:
                public_url = f"{public_url}?{request.url.query}"
            if not verify_twilio_signature(public_url, params, sig, cfg.twilio_auth_token):
                raise HTTPException(status_code=403, detail="Invalid Twilio signature.")

        sender = params.get("From", "")
        body = params.get("Body", "").strip()
        num_media = int(params.get("NumMedia", "0") or "0")

        if cfg.allowed_phone_number and not is_sender_allowed(sender, cfg.allowed_phone_number):
            logger.warning("Blocked unauthorized WhatsApp sender: %s", sender)
            return Response(
                content=build_twiml_reply(
                    "Sorry, this personal Google Sheets assistant is restricted to authorized users."
                ),
                media_type="application/xml",
            )

        message_text = body
        if num_media > 0:
            media_url = params.get("MediaUrl0", "")
            media_type = params.get("MediaContentType0", "audio/ogg")
            if media_url and media_type.startswith("audio/"):
                try:
                    transcript = download_and_transcribe_voice_note(
                        media_url,
                        account_sid=cfg.twilio_account_sid,
                        auth_token=cfg.twilio_auth_token,
                        gemini_api_key=cfg.gemini_api_key,
                        gemini_model=cfg.gemini_model,
                        mime_type=media_type,
                    )
                    logger.info("Voice note transcript: %s", transcript)
                    message_text = transcript
                except Exception as exc:
                    logger.exception("Voice transcription failed")
                    return Response(
                        content=build_twiml_reply(
                            f"Sorry, I couldn't transcribe that voice note ({exc}). Try texting it instead!"
                        ),
                        media_type="application/xml",
                    )

        try:
            reply_text = bot.handle_message(sender=sender, message_text=message_text)
        except Exception as exc:
            logger.exception("Error processing WhatsApp message")
            reply_text = f"Oops, something went wrong while updating your sheet: {exc}"

        return Response(content=build_twiml_reply(reply_text), media_type="application/xml")

    @app.post("/simulate")
    def simulate(payload: MessageRequest) -> Dict[str, str]:
        """Local dev endpoint to test routing & sheet actions via Swagger UI or curl."""
        reply = bot.handle_message(sender=payload.sender, message_text=payload.message)
        return {"reply": reply, "mode": app.state.mode}

    @app.get("/digest/preview")
    def digest_preview() -> Dict[str, str]:
        """Preview the Weekly Life-OS Digest generated from your live Charter Royale sheet."""
        digest_text = build_weekly_digest(sheets, timezone_name=cfg.bot_timezone)
        return {"digest": digest_text}

    @app.post("/digest/send")
    def digest_send(x_cron_secret: str = Header(default="")) -> Dict[str, str]:
        """Protected cron endpoint to send the Weekly Life-OS Digest over Twilio WhatsApp."""
        if not cfg.digest_cron_secret or x_cron_secret != cfg.digest_cron_secret:
            raise HTTPException(status_code=403, detail="Invalid or missing cron secret.")
        if not (cfg.twilio_account_sid and cfg.twilio_auth_token and cfg.allowed_phone_number):
            raise HTTPException(
                status_code=400,
                detail="Twilio credentials and ALLOWED_PHONE_NUMBER must be configured.",
            )
        import httpx

        digest_text = build_weekly_digest(sheets, timezone_name=cfg.bot_timezone)
        to_num = cfg.allowed_phone_number.split(",")[0].strip()
        if not to_num.startswith("whatsapp:"):
            to_num = f"whatsapp:{to_num}"

        url = f"https://api.twilio.com/2010-04-01/Accounts/{cfg.twilio_account_sid}/Messages.json"
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                url,
                auth=(cfg.twilio_account_sid, cfg.twilio_auth_token),
                data={
                    "From": cfg.twilio_whatsapp_number,
                    "To": to_num,
                    "Body": digest_text,
                },
            )
            resp.raise_for_status()
        return {"status": "sent", "to": to_num}

    return app


app = create_app()
