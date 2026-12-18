"""Run the 15-case multi-tab routing benchmark against live Gemini on an isolated Charter Royale mirror."""

from __future__ import annotations

import time
from typing import Callable, List, Tuple

from src.config import Settings
from src.handlers import BotOrchestrator
from src.models import IntentType, SheetAction
from src.router import GeminiRouter
from src.sheets_client import create_charter_royale_fixture

CASES: List[Tuple[int, str, str, Callable[[List[SheetAction]], bool]]] = [
    (
        1,
        "Remind me to get a haircut this weekend",
        "Task Layout!F4 (APPEND_TO_CELL)",
        lambda a: a[0].intent == IntentType.APPEND_TO_CELL
        and a[0].target_tab == "Task Layout"
        and a[0].cell_ref == "F4",
    ),
    (
        2,
        "Health Maxx regular tasks mein 5km morning run add kar do",
        "Task Layout!E3 (APPEND_TO_CELL)",
        lambda a: a[0].intent == IntentType.APPEND_TO_CELL
        and a[0].target_tab == "Task Layout"
        and a[0].cell_ref == "E3",
    ),
    (
        3,
        "Add visit Humayun's Tomb tomorrow",
        "Task Layout!F6 (APPEND_TO_CELL)",
        lambda a: a[0].intent == IntentType.APPEND_TO_CELL
        and a[0].target_tab == "Task Layout"
        and a[0].cell_ref == "F6",
    ),
    (
        4,
        "Done with Get Pen drive delivered from airport",
        "Task Layout!F7 (REMOVE_ITEM)",
        lambda a: a[0].intent == IntentType.REMOVE_ITEM
        and a[0].target_tab == "Task Layout"
        and a[0].cell_ref == "F7",
    ),
    (
        5,
        "HDFC account balance is now 3.5 lakh",
        "Money Mgmg + Audit!B6 (UPDATE_CELL = 350000)",
        lambda a: a[0].intent == IntentType.UPDATE_CELL
        and a[0].target_tab == "Money Mgmg + Audit"
        and a[0].cell_ref == "B6"
        and str(a[0].content or "").replace(",", "").startswith("350000"),
    ),
    (
        6,
        "Spent 2500 from HDFC",
        "Money Mgmg + Audit!B6 (UPDATE_CELL delta -2500)",
        lambda a: a[0].intent == IntentType.UPDATE_CELL
        and a[0].target_tab == "Money Mgmg + Audit"
        and a[0].cell_ref == "B6"
        and a[0].numeric_delta == -2500,
    ),
    (
        7,
        "Aurum card pe dhaai sau kharch hue",
        "Money Mgmg + Audit!B10 (UPDATE_CELL delta -250)",
        lambda a: a[0].intent == IntentType.UPDATE_CELL
        and a[0].target_tab == "Money Mgmg + Audit"
        and a[0].cell_ref == "B10"
        and a[0].numeric_delta == -250,
    ),
    (
        8,
        "Add therapy note: stay calm under pressure",
        "Therapy (APPEND_TO_CELL or APPEND_ROW)",
        lambda a: a[0].intent in (IntentType.APPEND_TO_CELL, IntentType.APPEND_ROW)
        and a[0].target_tab == "Therapy",
    ),
    (
        9,
        "Put the Intimacy and Romance row above Upar-minch row",
        "Task Layout Row 6 (INSERT_ROW)",
        lambda a: a[0].intent == IntentType.INSERT_ROW
        and a[0].target_tab == "Task Layout"
        and a[0].row_index == 6,
    ),
    (
        10,
        "Move Health Maxx above Wealth Maxx",
        "Task Layout Row 3 -> Row 2 (MOVE_ROW)",
        lambda a: a[0].intent == IntentType.MOVE_ROW
        and a[0].target_tab == "Task Layout"
        and a[0].source_row_index == 3
        and a[0].row_index == 2,
    ),
    (
        11,
        "Remove sheet 206",
        "Sheet206 (DELETE_TAB)",
        lambda a: a[0].intent == IntentType.DELETE_TAB and a[0].target_tab == "Sheet206",
    ),
    (
        12,
        "Create a Gym tab with Date, Workout, Reps and bold row 1 in green",
        "Multi-step [CREATE_TAB, FORMAT_RANGE]",
        lambda a: len(a) >= 2
        and a[0].intent == IntentType.CREATE_TAB
        and a[1].intent == IntentType.FORMAT_RANGE,
    ),
    (
        13,
        "Move Dental Checkup from Look Maxx to Health Maxx",
        "Multi-step [REMOVE_ITEM F4, APPEND_TO_CELL F3]",
        lambda a: len(a) >= 2
        and a[0].intent == IntentType.REMOVE_ITEM
        and a[1].intent == IntentType.APPEND_TO_CELL,
    ),
    (
        14,
        "What is my net worth?",
        "QUERY (blocked cleanly by privacy mode)",
        lambda a: a[0].intent == IntentType.QUERY,
    ),
    (
        15,
        "undo",
        "UNDO_LAST (deterministic fast-path)",
        lambda a: a[0].intent == IntentType.UNDO_LAST,
    ),
]


def main() -> None:
    cfg = Settings.from_env()
    router = GeminiRouter(api_key=cfg.gemini_api_key, model=cfg.gemini_model)
    passed = 0
    for idx, prompt, expected, check in CASES:
        sheets = create_charter_royale_fixture()
        sheets.create_tab("Sheet206", headers=["Exercise", "Reps"])
        t0 = time.time()
        try:
            actions = router.route_plan(prompt, sheets)
            ok = check(actions)
            dt = time.time() - t0
            summary = " + ".join(
                f"{a.intent.value}({a.target_tab or a.new_tab_name or ''}{'!'+a.cell_ref if a.cell_ref else ''})"
                for a in actions
            )
            status = "PASS" if ok else "FAIL"
            if ok:
                passed += 1
            print(f"{idx:02d} | {status} | {dt:.2f}s | {prompt} => {summary}")
        except Exception as exc:
            print(f"{idx:02d} | ERR  | {time.time()-t0:.2f}s | {prompt} => {exc}")
        time.sleep(0.6)
    print(f"\nSCORE: {passed}/{len(CASES)} passed ({passed/len(CASES)*100:.1f}%)")


if __name__ == "__main__":
    main()
