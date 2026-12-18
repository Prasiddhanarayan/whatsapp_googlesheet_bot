"""Live end-to-end smoke test against Gemini 2.5 Flash and cloned Charter Royale Google Sheet."""

from __future__ import annotations

from src.config import Settings
from src.handlers import BotOrchestrator
from src.router import GeminiRouter
from src.sheets_client import BOT_LOG_TAB, GSpreadSheetsClient


def main() -> None:
    cfg = Settings.from_env()
    sheets = GSpreadSheetsClient(
        cfg.google_sheet_id,
        service_account_file=cfg.google_service_account_file,
    )
    router = GeminiRouter(
        api_key=cfg.gemini_api_key,
        model=cfg.gemini_model,
        timezone_name=cfg.bot_timezone,
    )
    bot = BotOrchestrator(sheets=sheets, router=router)

    print("=== 1. LIVE QUERY (Deterministic Python Math) ===")
    r1 = bot.handle_message("live-test", "What is my net worth?")
    print(r1)
    assert "9,77,655" in r1, f"Expected exact Net Worth in reply, got: {r1}"

    print("\n=== 2. LIVE HINGLISH WRITE -> Task Layout ===")
    before_f4 = sheets.get_cell_value("Task Layout", "F4")
    r2 = bot.handle_message(
        "live-test",
        "Look Maxx irregular tasks mein 'Test Live Bot Smoke Check' add kar do",
    )
    print(r2)
    after_f4 = sheets.get_cell_value("Task Layout", "F4")
    assert "Test Live Bot Smoke Check" in after_f4, f"Expected item in F4, got: {after_f4}"

    print("\n=== 3. LIVE UNDO ROLLBACK ===")
    log_rows_before_cleanup = len(sheets.get_all_values(BOT_LOG_TAB))
    r3 = bot.handle_message("live-test", "undo")
    print(r3)
    restored_f4 = sheets.get_cell_value("Task Layout", "F4")
    assert restored_f4 == before_f4, f"Expected F4 restored cleanly, got: {restored_f4}"

    # Remove the smoke-test log row so _Bot_Log stays clean for real usage
    if log_rows_before_cleanup >= 2:
        sheets.delete_row(BOT_LOG_TAB, log_rows_before_cleanup)
    print("\nALL LIVE E2E CHECKS PASSED & SHEET CLEANLY RESTORED!")


if __name__ == "__main__":
    main()
