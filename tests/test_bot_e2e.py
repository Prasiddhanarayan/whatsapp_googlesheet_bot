"""End-to-end automated tests for all core modules and 15 Charter Royale scenarios."""

from __future__ import annotations

import py_compile
import time
import unittest
from pathlib import Path
from typing import Dict, Optional

from tests._pydantic_compat import ensure_pydantic_available

ensure_pydantic_available()

from src.digest import build_weekly_digest
from src.handlers import BotOrchestrator, ClarificationStore
from src.models import IntentType, SheetAction
from src.query_engine import compute_money_snapshot, format_inr
from src.router import (
    UNDO_PATTERNS,
    build_router_prompt,
    extract_json_object,
    resolve_action_dict,
)
from src.security import (
    compute_twilio_signature,
    is_sender_allowed,
    normalize_phone,
    verify_twilio_signature,
)
from src.sheets_client import (
    BOT_LOG_TAB,
    BaseSheetsClient,
    FormulaProtectedError,
    create_charter_royale_fixture,
    parse_service_account_json,
)


class ScriptedRouter:
    """Deterministic stub router for testing orchestration without external Gemini calls."""

    def __init__(self, mapping: Dict[str, SheetAction]) -> None:
        self.mapping = mapping
        self.last_pending_context: Optional[str] = None

    def route(
        self,
        user_message: str,
        sheets: BaseSheetsClient,
        *,
        pending_context: Optional[str] = None,
    ) -> SheetAction:
        self.last_pending_context = pending_context
        if not pending_context and UNDO_PATTERNS.match(user_message):
            return SheetAction(intent=IntentType.UNDO_LAST)
        key = user_message.strip().lower()
        if key in self.mapping:
            return self.mapping[key]
        raise AssertionError(f"Unexpected message in ScriptedRouter: {user_message!r}")


class TestSyntaxAndSchema(unittest.TestCase):
    """Verify every file in src/ compiles cleanly and live schema introspection works."""

    def test_all_source_files_compile(self) -> None:
        src_dir = Path(__file__).resolve().parent.parent / "src"
        py_files = sorted(src_dir.glob("*.py"))
        self.assertGreaterEqual(len(py_files), 8)
        for path in py_files:
            py_compile.compile(str(path), doraise=True)

    def test_schema_prompt_includes_all_tabs_and_marks_formulas(self) -> None:
        sheets = create_charter_royale_fixture()
        schema = sheets.build_workbook_schema_prompt()
        self.assertIn("### TAB: Task Layout", schema)
        self.assertIn("### TAB: Money Mgmg + Audit", schema)
        self.assertIn("### TAB: Therapy", schema)
        self.assertIn("### TAB: Goa Plan", schema)
        self.assertNotIn("### TAB: _Bot_Log", schema)
        self.assertIn("Wealth Maxx", schema)
        self.assertIn("Look Maxx (not related to health)", schema)
        self.assertIn("[READ-ONLY FORMULA]", schema)

        prompt = build_router_prompt(
            user_message="Book dentist under Look Maxx irregular tasks",
            workbook_schema=schema,
            today_iso="2026-12-17",
        )
        self.assertIn("2026-12-17", prompt)
        self.assertIn("Book dentist under Look Maxx irregular tasks", prompt)


class TestModelsValidation(unittest.TestCase):
    """Verify Pydantic schema validation rejects incomplete actions."""

    def test_append_to_cell_requires_target_and_content(self) -> None:
        with self.assertRaises(ValueError):
            SheetAction(intent=IntentType.APPEND_TO_CELL, target_tab="Task Layout")

    def test_update_cell_requires_content_or_delta(self) -> None:
        with self.assertRaises(ValueError):
            SheetAction(intent=IntentType.UPDATE_CELL, target_tab="Money Mgmg + Audit", cell_ref="B6")

    def test_clarify_defaults_question(self) -> None:
        act = SheetAction(intent=IntentType.CLARIFY)
        self.assertTrue(act.clarify_question)

    def test_resolve_action_dict_fills_missing_cell_ref(self) -> None:
        sheets = create_charter_royale_fixture()
        raw = {
            "intent": "APPEND_TO_CELL",
            "target_tab": "Task Layout",
            "row_label": "Ubermensch",
            "col_header": "Live Tasks - Irregular",
            "content": "Visit Humayun's tomb tomorrow",
        }
        resolved = resolve_action_dict(raw, sheets, "add visit humayun's tomb tomorrow")
        act = SheetAction.model_validate(resolved)
        self.assertEqual(act.cell_ref, "F6")

        money_raw = {
            "intent": "UPDATE_CELL",
            "target_tab": "Money Mgmg + Audit",
            "row_label": "HDFC",
            "numeric_delta": -1500,
        }
        money_resolved = resolve_action_dict(money_raw, sheets, "spent 1500 from hdfc")
        money_act = SheetAction.model_validate(money_resolved)
        self.assertEqual(money_act.cell_ref, "B6")

    def test_tolerant_json_parsers(self) -> None:
        # Missing leading '{' (exact "Extra data: line 1 column 7" failure mode)
        clipped = '"type": "service_account", "project_id": "demo"}'
        parsed = parse_service_account_json(clipped)
        self.assertEqual(parsed["type"], "service_account")

        # Markdown-fenced + trailing text from LLM
        fenced = '```json\n{"intent": "UNDO_LAST"}\n``` extra note'
        self.assertEqual(extract_json_object(fenced)["intent"], "UNDO_LAST")


class TestCharterRoyaleScenarios(unittest.TestCase):
    """Test multi-tab routing, writes, formula guard, undo, clarify, queries, and digest."""

    def setUp(self) -> None:
        self.sheets = create_charter_royale_fixture()

    def test_append_task_dedup_and_undo(self) -> None:
        router = ScriptedRouter(
            {
                "add book dentist appointment to look maxx irregular tasks": SheetAction(
                    intent=IntentType.APPEND_TO_CELL,
                    target_tab="Task Layout",
                    cell_ref="F4",
                    row_label="Look Maxx",
                    col_header="Live Tasks - Irregular",
                    content="Book dentist appointment",
                )
            }
        )
        bot = BotOrchestrator(sheets=self.sheets, router=router)

        reply1 = bot.handle_message("+919999999999", "Add book dentist appointment to Look Maxx irregular tasks")
        self.assertIn("Task Layout!F4", reply1)
        self.assertIn("LOG-0001", reply1)
        self.assertIn("Book dentist appointment", self.sheets.get_cell_value("Task Layout", "F4"))

        # Duplicate guard should not append a second copy
        reply_dup = bot.handle_message("+919999999999", "Add book dentist appointment to Look Maxx irregular tasks")
        self.assertIn("Already up to date", reply_dup)

        # UNDO should cleanly restore previous cell value
        reply_undo = bot.handle_message("+919999999999", "undo")
        self.assertIn("Undid LOG-0001", reply_undo)
        self.assertNotIn("Book dentist appointment", self.sheets.get_cell_value("Task Layout", "F4"))
        # Original items remain intact
        self.assertIn("Dental Checkup & clean", self.sheets.get_cell_value("Task Layout", "F4"))

    def test_remove_completed_task_and_undo_restore(self) -> None:
        router = ScriptedRouter(
            {
                "done with dental checkup in look maxx": SheetAction(
                    intent=IntentType.REMOVE_ITEM,
                    target_tab="Task Layout",
                    cell_ref="F4",
                    content="Dental Checkup",
                )
            }
        )
        bot = BotOrchestrator(sheets=self.sheets, router=router)
        reply = bot.handle_message("+91", "Done with dental checkup in Look Maxx")
        self.assertIn("Removed", reply)
        self.assertNotIn("Dental Checkup", self.sheets.get_cell_value("Task Layout", "F4"))
        self.assertIn("Setup the room back", self.sheets.get_cell_value("Task Layout", "F4"))

        # Undo brings it back
        bot.handle_message("+91", "undo")
        self.assertIn("Dental Checkup & clean", self.sheets.get_cell_value("Task Layout", "F4"))

    def test_money_absolute_and_delta_updates(self) -> None:
        router = ScriptedRouter(
            {
                "hdfc balance is now 3.5 lakh": SheetAction(
                    intent=IntentType.UPDATE_CELL,
                    target_tab="Money Mgmg + Audit",
                    cell_ref="B6",
                    row_label="HDFC Account",
                    content="350000",
                ),
                "spent 2500 from hdfc": SheetAction(
                    intent=IntentType.UPDATE_CELL,
                    target_tab="Money Mgmg + Audit",
                    cell_ref="B6",
                    row_label="HDFC Account",
                    numeric_delta=-2500,
                ),
            }
        )
        bot = BotOrchestrator(sheets=self.sheets, router=router)

        r1 = bot.handle_message("+91", "HDFC balance is now 3.5 lakh")
        self.assertIn("Money Mgmg + Audit!B6", r1)
        self.assertNotIn("328687", r1)  # Never leak existing sheet balance in chat
        self.assertEqual(self.sheets.get_cell_value("Money Mgmg + Audit", "B6"), "350000")

        r2 = bot.handle_message("+91", "Spent 2500 from HDFC")
        self.assertIn("Money Mgmg + Audit!B6", r2)
        self.assertNotIn("3,47,500", r2)  # Privacy mode hides balances in chat
        self.assertEqual(self.sheets.get_cell_value("Money Mgmg + Audit", "B6"), "347500")

        # Two sequential undos should step back 347500 -> 350000 -> 328687
        bot.handle_message("+91", "undo")
        self.assertEqual(self.sheets.get_cell_value("Money Mgmg + Audit", "B6"), "350000")
        bot.handle_message("+91", "undo")
        self.assertEqual(self.sheets.get_cell_value("Money Mgmg + Audit", "B6"), "328687")

    def test_formula_guard_blocks_overwriting_totals(self) -> None:
        # Direct client check
        with self.assertRaises(FormulaProtectedError):
            self.sheets.set_cell_value("Money Mgmg + Audit", "B18", "999999")

        # Through orchestrator (returns safe user-facing block message)
        router = ScriptedRouter(
            {
                "set net worth to 10 lakh": SheetAction(
                    intent=IntentType.UPDATE_CELL,
                    target_tab="Money Mgmg + Audit",
                    cell_ref="B26",
                    content="1000000",
                )
            }
        )
        bot = BotOrchestrator(sheets=self.sheets, router=router)
        reply = bot.handle_message("+91", "Set net worth to 10 lakh")
        self.assertIn("Blocked for safety", reply)
        self.assertEqual(self.sheets.get_cell_raw("Money Mgmg + Audit", "B26"), "=B24+B23+B22+B18")

    def test_append_row_and_undo_deletes_row(self) -> None:
        initial_rows = len(self.sheets.get_all_values("Therapy"))
        router = ScriptedRouter(
            {
                "add affirmation: stay calm under pressure": SheetAction(
                    intent=IntentType.APPEND_ROW,
                    target_tab="Therapy",
                    row_values=["Stay calm under pressure"],
                )
            }
        )
        bot = BotOrchestrator(sheets=self.sheets, router=router)
        r = bot.handle_message("+91", "Add affirmation: stay calm under pressure")
        self.assertIn("Added row", r)
        self.assertEqual(len(self.sheets.get_all_values("Therapy")), initial_rows + 1)

        undo_reply = bot.handle_message("+91", "undo")
        self.assertIn("deleted row", undo_reply)
        self.assertEqual(len(self.sheets.get_all_values("Therapy")), initial_rows)

    def test_multi_turn_clarification_slot_filling(self) -> None:
        router = ScriptedRouter(
            {
                "add dentist appointment": SheetAction(
                    intent=IntentType.CLARIFY,
                    clarify_question="Should I add 'dentist appointment' to Look Maxx Regular or Irregular tasks?",
                ),
                "irregular": SheetAction(
                    intent=IntentType.APPEND_TO_CELL,
                    target_tab="Task Layout",
                    cell_ref="F4",
                    row_label="Look Maxx",
                    col_header="Live Tasks - Irregular",
                    content="Dentist appointment",
                ),
            }
        )
        store = ClarificationStore(ttl_seconds=300)
        bot = BotOrchestrator(sheets=self.sheets, router=router, clarifications=store)

        q = bot.handle_message("+91", "Add dentist appointment")
        self.assertIn("Regular or Irregular", q)
        self.assertIsNotNone(store.peek_active("+91"))

        done = bot.handle_message("+91", "Irregular")
        self.assertIn("Task Layout!F4", done)
        self.assertIn("Dentist appointment", self.sheets.get_cell_value("Task Layout", "F4"))
        self.assertIsNotNone(router.last_pending_context)
        self.assertIn("Add dentist appointment", router.last_pending_context or "")
        self.assertIsNone(store.peek_active("+91"))

    def test_clarification_ttl_expiration(self) -> None:
        store = ClarificationStore(ttl_seconds=0)
        store.set("+91", "msg", "question?")
        time.sleep(0.01)
        self.assertIsNone(store.pop_active("+91"))

    def test_deterministic_money_math_and_queries(self) -> None:
        snap = compute_money_snapshot(self.sheets)
        # Exact Python sum of rows 4..16:
        # 47169 + 430 + 328687 + 6210 - 25000 - 40000 - 73100 - 67429 - 9477 + 0 + 0 + 0 + 67000 = 234490
        self.assertEqual(int(snap.total_liquid_and_cards), 234490)
        # Investments: 220000 + 30000 + 493165 = 743165
        self.assertEqual(int(snap.total_investments), 743165)
        # Net Worth: 234490 + 743165 = 977655
        self.assertEqual(int(snap.net_worth), 977655)
        # Available credit limit: 1900 + 531571 + 190523 + 60000 = 783994
        self.assertEqual(int(snap.total_available_credit_limit), 783994)
        self.assertEqual(format_inr(977655), "Rs 9,77,655")

        router = ScriptedRouter(
            {
                "what is my net worth?": SheetAction(
                    intent=IntentType.QUERY,
                    target_tab="Money Mgmg + Audit",
                    query_scope="money",
                ),
                "show my wealth maxx tasks": SheetAction(
                    intent=IntentType.QUERY,
                    target_tab="Task Layout",
                    query_scope="tasks",
                    query_filter="Wealth Maxx",
                ),
            }
        )
        bot = BotOrchestrator(sheets=self.sheets, router=router)
        money_reply = bot.handle_message("+91", "What is my net worth?")
        self.assertIn("Privacy mode", money_reply)
        self.assertNotIn("9,77,655", money_reply)

        task_reply = bot.handle_message("+91", "Show my Wealth Maxx tasks")
        self.assertIn("Privacy mode", task_reply)
        self.assertNotIn("spicejet", task_reply.lower())

    def test_weekly_digest_content(self) -> None:
        digest = build_weekly_digest(self.sheets)
        self.assertIn("Charter Royale Weekly Digest", digest)
        self.assertIn("Active Tasks:", digest)
        self.assertIn("Wealth Maxx", digest)
        self.assertIn("Rs 9,77,655", digest)
        self.assertIn("credit utilization", digest)

    def test_structural_insert_move_delete_and_undo(self) -> None:
        # 1. Voice phonetic match: "Upar-minch" -> Row 6 (Ubermensch), inserting Intimacy & Romance above it
        raw_insert = {
            "intent": "MOVE_ROW",  # Even if LLM says MOVE_ROW for a non-existent row, resolver converts to INSERT_ROW!
            "target_tab": "Task Layout",
            "row_label": "Good relationships- Intimacy & Romance",
            "insert_before_label": "Upar-minch",
        }
        resolved = resolve_action_dict(
            raw_insert, self.sheets, "Put the intimacy and romance row above Upar-minch row."
        )
        act_insert = SheetAction.model_validate(resolved)
        self.assertEqual(act_insert.intent, IntentType.INSERT_ROW)
        self.assertEqual(act_insert.row_index, 6)

        bot = BotOrchestrator(sheets=self.sheets, router=ScriptedRouter({}))
        r_ins = bot.execute_action(
            sender="+91", action=act_insert, original_message="Put intimacy above Upar-minch"
        )
        self.assertIn("Inserted row 6", r_ins)
        self.assertEqual(
            self.sheets.get_cell_value("Task Layout", "A6"),
            "Good relationships- Intimacy & Romance",
        )
        self.assertEqual(self.sheets.get_cell_value("Task Layout", "A7"), "Ubermensch")

        # 2. MOVE_ROW: move Ubermensch (now Row 7) above Health Maxx (Row 3) -> Row 3
        raw_move = {
            "intent": "MOVE_ROW",
            "target_tab": "Task Layout",
            "row_label": "Ubermensch",
            "insert_before_label": "Health Maxx",
        }
        act_move = SheetAction.model_validate(
            resolve_action_dict(raw_move, self.sheets, "Move Ubermensch above Health Maxx")
        )
        self.assertEqual(act_move.source_row_index, 7)
        self.assertEqual(act_move.row_index, 3)
        bot.execute_action(sender="+91", action=act_move, original_message="Move Ubermensch")
        self.assertEqual(self.sheets.get_cell_value("Task Layout", "A3"), "Ubermensch")

        # Undo MOVE_ROW moves Ubermensch right back to Row 7
        bot.handle_message("+91", "undo")
        self.assertEqual(self.sheets.get_cell_value("Task Layout", "A7"), "Ubermensch")

        # 3. DELETE_ROW + Undo restores the exact deleted row
        act_del = SheetAction.model_validate(
            resolve_action_dict(
                {"intent": "DELETE_ROW", "target_tab": "Task Layout", "row_label": "Intimacy & Romance"},
                self.sheets,
                "Delete Intimacy & Romance",
            )
        )
        bot.execute_action(sender="+91", action=act_del, original_message="Delete row")
        self.assertEqual(self.sheets.get_cell_value("Task Layout", "A6"), "Ubermensch")
        bot.handle_message("+91", "undo")
        self.assertEqual(
            self.sheets.get_cell_value("Task Layout", "A6"),
            "Good relationships- Intimacy & Romance",
        )

    def test_structural_tab_and_column_control_with_undo(self) -> None:
        bot = BotOrchestrator(sheets=self.sheets, router=ScriptedRouter({}))

        # CREATE_TAB -> RENAME_TAB -> ADD_COLUMN -> Undo all 3 cleanly!
        act_create = SheetAction(
            intent=IntentType.CREATE_TAB,
            new_tab_name="Books",
            row_values=["Title", "Author"],
        )
        bot.execute_action(sender="+91", action=act_create, original_message="Create Books tab")
        self.assertIn("Books", self.sheets.list_tabs())

        act_col = SheetAction(
            intent=IntentType.ADD_COLUMN, target_tab="Books", col_header="Status"
        )
        bot.execute_action(sender="+91", action=act_col, original_message="Add Status col")
        self.assertEqual(self.sheets.get_cell_value("Books", "C1"), "Status")

        act_rename = SheetAction(
            intent=IntentType.RENAME_TAB, target_tab="Books", new_tab_name="Reading List"
        )
        bot.execute_action(sender="+91", action=act_rename, original_message="Rename Books")
        self.assertIn("Reading List", self.sheets.list_tabs())

        # Undo rename -> Undo add col -> Undo create tab
        bot.handle_message("+91", "undo")
        self.assertIn("Books", self.sheets.list_tabs())
        bot.handle_message("+91", "undo")
        self.assertEqual(self.sheets.get_cell_value("Books", "C1"), "")
        bot.handle_message("+91", "undo")
        self.assertNotIn("Books", self.sheets.list_tabs())

        # DELETE_TAB ("remove sheet 206") + space-tolerant matching + Undo restore
        self.sheets.create_tab("Sheet206", headers=["Exercise", "Reps"])
        self.sheets.append_row("Sheet206", ["Burpee", "12"])
        raw_del = {"intent": "DELETE_ROW", "target_tab": "sheet 206"}
        resolved_del = resolve_action_dict(raw_del, self.sheets, "remove sheet 206")
        act_del_tab = SheetAction.model_validate(resolved_del)
        self.assertEqual(act_del_tab.intent, IntentType.DELETE_TAB)
        self.assertEqual(act_del_tab.target_tab, "Sheet206")
        r_del = bot.execute_action(sender="+91", action=act_del_tab, original_message="remove sheet 206")
        self.assertIn("Deleted tab", r_del)
        self.assertNotIn("Sheet206", self.sheets.list_tabs())

        # Undo restores Sheet206 and its rows!
        bot.handle_message("+91", "undo")
        self.assertIn("Sheet206", self.sheets.list_tabs())
        self.assertEqual(self.sheets.get_cell_value("Sheet206", "A2"), "Burpee")

    def test_full_toolkit_range_duplicate_sort_format_find_replace_and_multi_step(self) -> None:
        bot = BotOrchestrator(sheets=self.sheets, router=ScriptedRouter({}))

        # 1. DUPLICATE_TAB + Undo
        bot.execute_action(
            sender="+91",
            action=SheetAction(
                intent=IntentType.DUPLICATE_TAB,
                target_tab="Goa Plan",
                new_tab_name="Manali Plan",
            ),
            original_message="Clone Goa Plan to Manali Plan",
        )
        self.assertIn("Manali Plan", self.sheets.list_tabs())
        bot.handle_message("+91", "undo")
        self.assertNotIn("Manali Plan", self.sheets.list_tabs())

        # 2. WRITE_RANGE + FIND_REPLACE + SORT_TAB + FORMAT_RANGE + FREEZE + MERGE + CLEAR_RANGE
        bot.execute_action(
            sender="+91",
            action=SheetAction(intent=IntentType.CREATE_TAB, new_tab_name="Gym"),
            original_message="Create Gym tab",
        )
        bot.execute_action(
            sender="+91",
            action=SheetAction(
                intent=IntentType.WRITE_RANGE,
                target_tab="Gym",
                range_ref="A1:B3",
                grid_values=[["Exercise", "Reps"], ["Squats", "20"], ["Bench", "12"]],
            ),
            original_message="Populate Gym table",
        )
        self.assertEqual(self.sheets.get_cell_value("Gym", "A2"), "Squats")

        r_fr = bot.execute_action(
            sender="+91",
            action=SheetAction(
                intent=IntentType.FIND_REPLACE,
                target_tab="Gym",
                content="Bench",
                replace_with="Bench Press",
            ),
            original_message="Replace Bench with Bench Press",
        )
        self.assertIn("1 occurrences", r_fr)
        self.assertEqual(self.sheets.get_cell_value("Gym", "A3"), "Bench Press")

        bot.execute_action(
            sender="+91",
            action=SheetAction(
                intent=IntentType.SORT_TAB,
                target_tab="Gym",
                col_header="Exercise",
                sort_ascending=True,
            ),
            original_message="Sort Gym alphabetically",
        )
        self.assertEqual(self.sheets.get_cell_value("Gym", "A2"), "Bench Press")

        bot.execute_action(
            sender="+91",
            action=SheetAction(
                intent=IntentType.FORMAT_RANGE,
                target_tab="Gym",
                range_ref="A1:B1",
                bold=True,
                underline=True,
                bg_color="green",
                borders=True,
                number_format="CURRENCY_INR",
                align="CENTER",
                valign="MIDDLE",
                wrap=True,
            ),
            original_message="Bold Gym header in green with borders",
        )
        bot.execute_action(
            sender="+91",
            action=SheetAction(
                intent=IntentType.RESIZE_DIMENSION,
                target_tab="Gym",
                dimension="COLUMNS",
                start_index=1,
                end_index=3,
            ),
            original_message="Auto-fit columns A to C",
        )
        bot.execute_action(
            sender="+91",
            action=SheetAction(
                intent=IntentType.ADD_DROPDOWN,
                target_tab="Gym",
                range_ref="C2:C20",
                dropdown_values=["Todo", "Done"],
            ),
            original_message="Add Todo/Done dropdown",
        )
        bot.execute_action(
            sender="+91",
            action=SheetAction(
                intent=IntentType.SET_TAB_COLOR,
                target_tab="Gym",
                bg_color="blue",
            ),
            original_message="Color Gym tab blue",
        )
        r_raw = bot.execute_action(
            sender="+91",
            action=SheetAction(
                intent=IntentType.RAW_BATCH_UPDATE,
                target_tab="Gym",
                raw_requests_json='[{"addBanding": {"bandedRange": {"range": {"sheetId": "__SHEET_ID__"}}}}]',
            ),
            original_message="Add alternating row banding",
        )
        self.assertIn("Applied 1 custom Google Sheets API update", r_raw)
        bot.execute_action(
            sender="+91",
            action=SheetAction(
                intent=IntentType.FREEZE_PANES,
                target_tab="Gym",
                freeze_rows=1,
            ),
            original_message="Freeze top row",
        )
        bot.execute_action(
            sender="+91",
            action=SheetAction(
                intent=IntentType.MERGE_CELLS,
                target_tab="Gym",
                range_ref="A5:B5",
            ),
            original_message="Merge A5:B5",
        )
        bot.execute_action(
            sender="+91",
            action=SheetAction(
                intent=IntentType.CLEAR_RANGE,
                target_tab="Gym",
                range_ref="A3:B3",
            ),
            original_message="Clear row 3",
        )
        self.assertEqual(self.sheets.get_cell_value("Gym", "A3"), "")

        # 3. Multi-step ActionPlan execution via route_plan
        class MultiStepStubRouter:
            def route_plan(self, user_message, sheets, *, pending_context=None):
                return [
                    SheetAction(
                        intent=IntentType.REMOVE_ITEM,
                        target_tab="Task Layout",
                        cell_ref="F4",
                        content="Dental Checkup",
                    ),
                    SheetAction(
                        intent=IntentType.APPEND_TO_CELL,
                        target_tab="Task Layout",
                        cell_ref="F3",
                        row_label="Health Maxx",
                        col_header="Live Tasks - Irregular",
                        content="Dental Checkup & clean",
                    ),
                ]

            def route(self, user_message, sheets, *, pending_context=None):
                return self.route_plan(user_message, sheets)[0]

        multi_bot = BotOrchestrator(sheets=self.sheets, router=MultiStepStubRouter())
        reply = multi_bot.handle_message("+91", "Move Dental Checkup from Look Maxx to Health Maxx")
        self.assertIn("Removed", reply)
        self.assertIn("Added", reply)
        self.assertNotIn("Dental Checkup", self.sheets.get_cell_value("Task Layout", "F4"))
        self.assertIn("Dental Checkup", self.sheets.get_cell_value("Task Layout", "F3"))


class TestSecurity(unittest.TestCase):
    """Verify phone whitelist normalization and Twilio HMAC-SHA1 signature validation."""

    def test_phone_normalization_and_whitelist(self) -> None:
        self.assertEqual(normalize_phone("whatsapp:+91 98765-43210"), "+919876543210")
        self.assertTrue(is_sender_allowed("whatsapp:+919876543210", "+919876543210"))
        self.assertFalse(is_sender_allowed("whatsapp:+910000000000", "+919876543210"))
        self.assertFalse(is_sender_allowed("whatsapp:+919876543210", ""))

    def test_twilio_signature_verification(self) -> None:
        url = "https://whatsapp-sheets-bot.onrender.com/webhook"
        params = {"From": "whatsapp:+919876543210", "Body": "hello", "NumMedia": "0"}
        token = "super_secret_twilio_token"
        sig = compute_twilio_signature(url, params, token)
        self.assertTrue(verify_twilio_signature(url, params, sig, token))
        self.assertFalse(verify_twilio_signature(url, params, "bad-signature", token))
        self.assertFalse(verify_twilio_signature(url, {**params, "Body": "tampered"}, sig, token))


if __name__ == "__main__":
    unittest.main()
