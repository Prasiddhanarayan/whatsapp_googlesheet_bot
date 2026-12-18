"""Download Twilio WhatsApp voice notes (.ogg) and transcribe English/Hindi/Hinglish via Gemini Audio."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

HINGLISH_TRANSCRIPTION_PROMPT = (
    "Transcribe this voice note accurately. The speaker may use English, Hindi, "
    "or Hinglish (Hindi-English code-switching). Preserve numbers, rupee amounts, account names "
    "(HDFC, SBI, IOB, Aurum, Mariott, Sapphiro), and exact Charter Royale segment/tab names "
    "(Wealth Maxx, Health Maxx, Look Maxx, Friends & Family, Intimacy & Romance, Ubermensch, "
    "General Maintainence, Task Layout, Money Mgmg + Audit, Therapy, Goa Plan). Output ONLY the "
    "clean transcript text in Latin/English script (romanized Hinglish where Hindi words appear), "
    "with no extra commentary."
)


def download_twilio_audio(
    media_url: str,
    *,
    account_sid: str,
    auth_token: str,
    suffix: str = ".ogg",
    timeout_seconds: float = 20.0,
) -> Path:
    """Download a Twilio media attachment using Basic Auth into a temporary file."""
    import httpx

    if not account_sid or not auth_token:
        raise RuntimeError(
            "TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN are required to download voice notes."
        )

    with httpx.Client(follow_redirects=True, timeout=timeout_seconds) as client:
        resp = client.get(media_url, auth=(account_sid, auth_token))
        resp.raise_for_status()
        audio_bytes = resp.content

    tmp = tempfile.NamedTemporaryFile(prefix="temp_voice_", suffix=suffix, delete=False)
    try:
        tmp.write(audio_bytes)
        tmp.flush()
    finally:
        tmp.close()

    path = Path(tmp.name)
    logger.info("Downloaded Twilio voice note (%d bytes) to %s", len(audio_bytes), path)
    return path


def normalize_audio_mime_type(mime_type: str) -> str:
    """Strip codec parameters (e.g. 'audio/webm;codecs=opus' -> 'audio/webm') for Gemini."""
    base = (mime_type or "audio/webm").split(";", 1)[0].strip().lower()
    if base in ("audio/x-m4a", "audio/m4a", "video/mp4"):
        return "audio/mp4"
    if not base.startswith("audio/"):
        return "audio/webm"
    return base


FALLBACK_AUDIO_MODELS = (
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
)


def transcribe_audio_bytes(
    audio_bytes: bytes,
    *,
    api_key: str,
    model: str = "gemini-3.1-flash-lite",
    mime_type: str = "audio/webm",
) -> str:
    """Send raw audio bytes (from browser MediaRecorder or WhatsApp) to Gemini Flash Audio."""
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is required to transcribe voice notes.")
    if not audio_bytes:
        raise ValueError("Empty audio recording received.")

    from google import genai
    from google.genai import types

    clean_mime = normalize_audio_mime_type(mime_type)
    safety_settings = [
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
            threshold=types.HarmBlockThreshold.BLOCK_NONE,
        ),
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_HARASSMENT,
            threshold=types.HarmBlockThreshold.BLOCK_NONE,
        ),
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
            threshold=types.HarmBlockThreshold.BLOCK_NONE,
        ),
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
            threshold=types.HarmBlockThreshold.BLOCK_NONE,
        ),
    ]
    client = genai.Client(api_key=api_key, http_options={"timeout": 20000})
    candidates = [model] + [m for m in FALLBACK_AUDIO_MODELS if m != model]
    last_err = None
    for candidate in candidates:
        try:
            response = client.models.generate_content(
                model=candidate,
                contents=[
                    HINGLISH_TRANSCRIPTION_PROMPT,
                    types.Part.from_bytes(data=audio_bytes, mime_type=clean_mime),
                ],
                config=types.GenerateContentConfig(safety_settings=safety_settings),
            )
            return (response.text or "").strip()
        except Exception as exc:
            err_str = str(exc)
            if any(
                code in err_str
                for code in (
                    "429",
                    "RESOURCE_EXHAUSTED",
                    "404",
                    "503",
                    "UNAVAILABLE",
                    "504",
                    "DEADLINE_EXCEEDED",
                )
            ):
                last_err = exc
                continue
            raise
    raise last_err if last_err is not None else RuntimeError("Audio transcription failed.")


def transcribe_audio_file(
    audio_path: Path,
    *,
    api_key: str,
    model: str = "gemini-3.5-flash-lite",
    mime_type: str = "audio/ogg",
) -> str:
    """Send an audio file to Gemini Flash Audio and return the clean Hinglish transcript."""
    return transcribe_audio_bytes(
        audio_path.read_bytes(),
        api_key=api_key,
        model=model,
        mime_type=mime_type,
    )


def download_and_transcribe_voice_note(
    media_url: str,
    *,
    account_sid: str,
    auth_token: str,
    gemini_api_key: str,
    gemini_model: str = "gemini-3.5-flash-lite",
    mime_type: str = "audio/ogg",
) -> str:
    """Download a Twilio .ogg voice note, transcribe it with Gemini, and delete the temp file."""
    audio_path = download_twilio_audio(
        media_url,
        account_sid=account_sid,
        auth_token=auth_token,
    )
    try:
        return transcribe_audio_file(
            audio_path,
            api_key=gemini_api_key,
            model=gemini_model,
            mime_type=mime_type,
        )
    finally:
        try:
            audio_path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Failed to delete temporary audio file %s", audio_path)
