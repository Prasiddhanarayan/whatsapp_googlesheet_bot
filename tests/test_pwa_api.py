"""FastAPI TestClient integration tests for the Mobile Voice Web App (PWA) and /api/* endpoints."""

from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from src.config import Settings
from src.handlers import BotOrchestrator
from src.main import create_app
from src.models import IntentType, SheetAction
from src.sheets_client import create_charter_royale_fixture
from src.transcribe import normalize_audio_mime_type
from tests.test_bot_e2e import ScriptedRouter


class TestMobileVoicePWA(unittest.TestCase):
    """End-to-end HTTP tests for PWA static assets, PIN auth, voice upload, and 1-tap undo."""

    def setUp(self) -> None:
        self.sheets = create_charter_royale_fixture()
        self.router = ScriptedRouter(
            {
                "health maxx regular tasks mein 5km run add kar do": SheetAction(
                    intent=IntentType.APPEND_TO_CELL,
                    target_tab="Task Layout",
                    cell_ref="E3",
                    row_label="Health Maxx",
                    col_header="Live Tasks - Regular",
                    content="5km run",
                ),
                "what is my net worth?": SheetAction(
                    intent=IntentType.QUERY,
                    target_tab="Money Mgmg + Audit",
                    query_scope="money",
                ),
            }
        )
        self.bot = BotOrchestrator(sheets=self.sheets, router=self.router)
        self.app = create_app(
            settings=Settings(app_access_pin="4321"),
            sheets_client=self.sheets,
            orchestrator=self.bot,
            voice_transcriber=lambda audio_bytes, mime: "Health Maxx regular tasks mein 5km run add kar do",
        )
        self.client = TestClient(self.app)

    def test_pwa_static_assets_served(self) -> None:
        r_html = self.client.get("/")
        self.assertEqual(r_html.status_code, 200)
        self.assertIn("Charter Royale Voice", r_html.text)
        self.assertIn("manifest.webmanifest", r_html.text)

        r_manifest = self.client.get("/manifest.webmanifest")
        self.assertEqual(r_manifest.status_code, 200)
        self.assertEqual(r_manifest.json()["display"], "standalone")

        r_icon = self.client.get("/icon.svg")
        self.assertEqual(r_icon.status_code, 200)
        self.assertIn("<svg", r_icon.text)

    def test_pin_auth_enforced(self) -> None:
        r_unauth = self.client.get("/api/auth-check")
        self.assertEqual(r_unauth.status_code, 200)
        self.assertTrue(r_unauth.json()["pin_required"])
        self.assertFalse(r_unauth.json()["authorized"])

        r_blocked = self.client.post("/api/message", json={"message": "What is my net worth?"})
        self.assertEqual(r_blocked.status_code, 401)

        r_wrong = self.client.post(
            "/api/message",
            headers={"X-Access-Pin": "9999"},
            json={"message": "What is my net worth?"},
        )
        self.assertEqual(r_wrong.status_code, 401)

        r_ok = self.client.post(
            "/api/message",
            headers={"X-Access-Pin": "4321"},
            json={"message": "What is my net worth?"},
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertIn("Rs 9,77,655", r_ok.json()["reply"])
        self.assertFalse(r_ok.json()["can_undo"])

    def test_voice_upload_updates_sheet_and_one_tap_undo_reverts(self) -> None:
        r_voice = self.client.post(
            "/api/voice",
            headers={"X-Access-Pin": "4321"},
            files={"audio": ("voice.webm", b"fake-audio-bytes-1234567890", "audio/webm;codecs=opus")},
        )
        self.assertEqual(r_voice.status_code, 200)
        body = r_voice.json()
        self.assertEqual(body["transcript"], "Health Maxx regular tasks mein 5km run add kar do")
        self.assertTrue(body["can_undo"])
        self.assertIn("5km run", self.sheets.get_cell_value("Task Layout", "E3"))

        # 1-tap Undo button
        r_undo = self.client.post("/api/undo", headers={"X-Access-Pin": "4321"})
        self.assertEqual(r_undo.status_code, 200)
        self.assertIn("Undid LOG-0001", r_undo.json()["reply"])
        self.assertNotIn("5km run", self.sheets.get_cell_value("Task Layout", "E3"))

    def test_digest_endpoint(self) -> None:
        r = self.client.get("/api/digest", headers={"X-Access-Pin": "4321"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Charter Royale Weekly Digest", r.json()["digest"])

    def test_audio_mime_normalization(self) -> None:
        self.assertEqual(normalize_audio_mime_type("audio/webm;codecs=opus"), "audio/webm")
        self.assertEqual(normalize_audio_mime_type("audio/mp4"), "audio/mp4")
        self.assertEqual(normalize_audio_mime_type("audio/x-m4a"), "audio/mp4")
        self.assertEqual(normalize_audio_mime_type("audio/ogg;codecs=opus"), "audio/ogg")


if __name__ == "__main__":
    unittest.main()
