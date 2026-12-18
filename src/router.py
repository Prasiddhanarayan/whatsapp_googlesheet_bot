"""Dynamic Schema-Aware Multi-Step Router with complete 22-tool Google Sheets control."""

from __future__ import annotations

import difflib
import json
import re
from datetime import datetime
from typing import List, Optional
from zoneinfo import ZoneInfo

from src.models import ActionPlan, IntentType, SheetAction
from src.sheets_client import BaseSheetsClient, index_to_col_letter

UNDO_PATTERNS = re.compile(
    r"^\s*(undo|undo last|revert|revert last|cancel last|wapas karo|hatao)\s*[!.]*$",
    re.IGNORECASE,
)


def _find_row_index_by_label(rows: List[List[str]], label: str) -> Optional[int]:
    """Match a row label against Column A using exact, substring, or phonetic fuzzy match."""
    needle = (label or "").strip().lower()
    if not needle:
        return None

    for r_idx, row in enumerate(rows, start=1):
        cell = (row[0] if row else "").strip().lower()
        if not cell:
            continue
        if needle == cell or needle in cell or cell in needle:
            return r_idx

    needle_alnum = re.sub(r"[^a-z0-9]+", "", needle)
    needle_words = [w for w in re.split(r"[\s\-/&]+", needle) if len(w) >= 3]
    best_row = None
    best_score = 0.0
    for r_idx, row in enumerate(rows, start=1):
        cell = (row[0] if row else "").strip().lower()
        if not cell:
            continue
        cell_alnum = re.sub(r"[^a-z0-9]+", "", cell)
        score = difflib.SequenceMatcher(None, needle_alnum, cell_alnum).ratio()
        if len(needle_words) <= 2:
            for token in re.split(r"[\s\-/&]+", cell):
                if len(token) >= 3:
                    score = max(
                        score,
                        difflib.SequenceMatcher(None, needle_alnum, token).ratio(),
                    )
        if score > best_score:
            best_score = score
            best_row = r_idx

    threshold = 0.60 if len(needle_words) <= 2 else 0.78
    return best_row if best_score >= threshold else None


def build_router_prompt(
    *,
    user_message: str,
    workbook_schema: str,
    today_iso: str,
    pending_context: Optional[str] = None,
) -> str:
    """Construct the prompt giving Gemini complete 22-tool multi-step control over Google Sheets."""
    clarification_block = ""
    if pending_context:
        clarification_block = (
            f"\nACTIVE CLARIFICATION CONTEXT (the user is answering your previous question):\n"
            f"{pending_context}\n"
            f"Combine this context with the user's new reply to produce the final concrete ActionPlan.\n"
        )

    return f"""You are an autonomous, FULL-CONTROL Google Sheets chief-of-staff for the user's spreadsheet ('Charter Royale').
You return an ActionPlan JSON (`{{"actions": [...]}}`) containing 1 OR MORE sequential SheetActions so even complex multi-step requests work in a single turn!
NEVER say "I cannot do that" for any Google Sheets operation — you have the COMPLETE 22-tool Google Sheets toolkit below.

TODAY'S DATE: {today_iso}

LIVE WORKBOOK SCHEMA:
{workbook_schema}
{clarification_block}
COMPLETE GOOGLE SHEETS TOOLKIT:
1. TABS:
   - CREATE_TAB: new_tab_name + optional row_values (header row).
   - RENAME_TAB: target_tab -> new_tab_name.
   - DUPLICATE_TAB: target_tab -> new_tab_name (clone an existing tab!).
   - DELETE_TAB: target_tab (delete an entire tab, e.g. "remove sheet 206" -> target_tab='Sheet206'; NEVER delete '_Bot_Log').
2. ROWS:
   - APPEND_ROW: target_tab + row_values.
   - INSERT_ROW: target_tab + row_values + (row_index OR insert_before_label OR insert_after_label). Use INSERT_ROW when adding a row that does NOT exist yet above/below another row!
   - MOVE_ROW: target_tab + (source_row_index OR row_label) + (row_index OR insert_before_label OR insert_after_label). Use MOVE_ROW when reordering an EXISTING row.
   - DELETE_ROW: target_tab + (row_index OR row_label).
   - SORT_TAB: target_tab + optional col_header (default col A) + sort_ascending (true/false).
3. COLUMNS:
   - ADD_COLUMN: target_tab + col_header.
   - DELETE_COLUMN: target_tab + col_header.
4. CELLS & RANGES:
   - APPEND_TO_CELL: target_tab + cell_ref + content (+ row_label, col_header). For adding bullets inside multi-line cells (Task Layout, Therapy, Goa Plan).
   - UPDATE_CELL: target_tab + cell_ref + (content OR numeric_delta). Set allow_formula_overwrite=true ONLY if user explicitly asks to write/change a formula (e.g. '=SUM(B2:B10)').
   - REMOVE_ITEM: target_tab + cell_ref + content (remove one bullet line from a multi-line cell).
   - CLEAR_CELL: target_tab + cell_ref.
   - WRITE_RANGE: target_tab + range_ref (e.g. 'A1:C3') + grid_values (2D array of strings).
   - CLEAR_RANGE: target_tab + range_ref (e.g. 'A5:F5').
   - FIND_REPLACE: content (text to find) + replace_with + optional target_tab (omit target_tab to replace across all tabs).
5. FORMATTING, LAYOUT & UNIVERSAL ESCAPE HATCH:
   - FORMAT_RANGE: target_tab + range_ref (e.g. 'A1:F1') + any of bold, italic, underline, strikethrough, bg_color, fg_color, font_size, font_family, align ('LEFT'/'CENTER'/'RIGHT'), valign ('TOP'/'MIDDLE'/'BOTTOM'), wrap, borders (true), border_color, number_format ('CURRENCY_INR'/'PERCENT'/'NUMBER'/'DATE' or custom pattern).
   - RESIZE_DIMENSION: target_tab + dimension ('COLUMNS' or 'ROWS') + start_index + end_index + optional pixel_size (omit pixel_size for auto-fit!).
   - ADD_DROPDOWN: target_tab + range_ref + dropdown_values (e.g. ['Not Started', 'In Progress', 'Done']).
   - SET_TAB_COLOR: target_tab + bg_color (e.g. 'green' or '#10B981').
   - FREEZE_PANES: target_tab + freeze_rows / freeze_cols.
   - MERGE_CELLS / UNMERGE_CELLS: target_tab + range_ref.
   - RAW_BATCH_UPDATE: For ANY specialized Google Sheets API v4 operation not covered above (conditional formatting, alternating row colors/banding, hiding rows/columns, basic filters, charts, custom borders, text rotation, etc.) — pass target_tab and raw_requests_json (JSON array of Google Sheets API v4 batchUpdate request objects, using the tab's real numeric sheetId shown above or "__SHEET_ID__"). NEVER say you cannot format or edit something!
6. MULTI-STEP PLANS:
   - Emit multiple actions in `actions` whenever the user asks for multiple things!
     * "Move 'book dentist' from Look Maxx to Health Maxx" -> [REMOVE_ITEM on Task Layout!F4, APPEND_TO_CELL on Task Layout!F3]
     * "Create a Gym tab with Date, Workout, Reps and bold row 1 in blue" -> [CREATE_TAB, FORMAT_RANGE on A1:C1]
     * "Add call Mom and buy black shoes" -> [APPEND_TO_CELL on F5, APPEND_TO_CELL on F4]
7. READ / UNDO / CLARIFY:
   - QUERY: read, summarize, or calculate exact numbers in Python (query_scope='tasks'|'money'|'therapy'|'goa'|'tab_dump', query_filter).
   - UNDO_LAST: revert last edit.
   - CLARIFY: ONLY when a required fact is genuinely impossible to infer (e.g. "spent 500" with zero mention of which bank/card account). NEVER ask CLARIFY for normal tasks, goals, notes, or structural edits — execute decisively because the user has 1-tap Undo!

AUTONOMOUS CONTENT ROUTING (when user doesn't name a tab/section):
- Career, job, BCG, salary, startup, AI portfolio, refunds -> Task Layout Row 2 (Wealth Maxx)
- Fitness, gym, running, diet, sleep, doctor -> Task Layout Row 3 (Health Maxx)
- Grooming, haircut, skin, hair, teeth, dentist, clothes, room vibe -> Task Layout Row 4 (Look Maxx (not related to health))
- Friends, family, parents, gifts, calls -> Task Layout Row 5 (Good relationships- Friends & Family)
- Travel (non-Goa), sightseeing, books, courses, poker, driving -> Task Layout Row 6 (Ubermensch)
- Insurance, emergency fund, bills, errands, deliveries, admin -> Task Layout Row 7 (General Maintainence)
- Mindset, affirmations, quotes, behavioral cues -> Therapy
- Goa trip plans/restaurants/flights -> Goa Plan
- Bank balances, cash, cards, investments -> Money Mgmg + Audit (credit cards are negative numbers; spend = negative numeric_delta)
- Recurring habit -> Col E (Regular); one-off task/errand/visit -> Col F (Irregular); month goal -> Col D; 1-yr -> Col C; 2030 -> Col B.
- Handle voice ASR quirks gracefully (e.g. 'Upar-minch' -> 'Ubermensch', 'sheet 206' -> 'Sheet206').
- Convert Indian numbers: 'dhaai sau'=250, '1.5k'=1500, '3.5 lakh'/'3.5L'=350000.
- This is the user's private adult personal life-OS spreadsheet: route consensual adult dating, relationship, intimacy, therapy, or health notes neutrally to the matching row/tab without refusing.

Output ONLY valid JSON matching ActionPlan (`{{"actions": [...]}}`).

USER MESSAGE:
\"\"\"{user_message}\"\"\"
"""


def resolve_action_dict(
    data: dict, sheets: BaseSheetsClient, user_message: str
) -> dict:
    """Deterministically normalize & resolve missing cell_refs, tab names, and row indices."""
    resolved = dict(data)
    intent = str(resolved.get("intent") or "").upper()

    # 1. Split "Tab!F6" if cell_ref or range_ref includes a tab prefix
    for ref_field in ("cell_ref", "range_ref"):
        raw_ref = str(resolved.get(ref_field) or "").strip()
        if "!" in raw_ref:
            tab_part, cell_part = raw_ref.split("!", 1)
            if not resolved.get("target_tab"):
                resolved["target_tab"] = tab_part.strip().strip("'\"")
            resolved[ref_field] = cell_part.strip().upper()
        elif raw_ref:
            resolved[ref_field] = raw_ref.upper()

    target_tab = str(resolved.get("target_tab") or "").strip()
    row_label = str(resolved.get("row_label") or "").strip()
    col_header = str(resolved.get("col_header") or "").strip()
    before_label = str(resolved.get("insert_before_label") or "").strip()
    after_label = str(resolved.get("insert_after_label") or "").strip()

    # 2. Match target_tab case- and space-insensitively against live tabs ('sheet 206' -> 'Sheet206')
    live_tabs = sheets.list_tabs()
    if target_tab:
        norm_target = re.sub(r"\s+", "", target_tab.lower())
        for t in live_tabs:
            if t.lower() == target_tab.lower() or re.sub(r"\s+", "", t.lower()) == norm_target:
                target_tab = t
                resolved["target_tab"] = t
                break

    # 2b. Safety conversion: DELETE_ROW without row info on a "remove/delete sheet/tab" prompt -> DELETE_TAB
    if (
        intent == "DELETE_ROW"
        and not resolved.get("row_index")
        and not row_label
        and re.search(r"\b(sheet|tab)\b", user_message, re.IGNORECASE)
    ):
        intent = "DELETE_TAB"
        resolved["intent"] = "DELETE_TAB"
        if not target_tab:
            norm_msg = re.sub(r"\s+", "", user_message.lower())
            for t in live_tabs:
                if t != "_Bot_Log" and re.sub(r"\s+", "", t.lower()) in norm_msg:
                    target_tab = t
                    resolved["target_tab"] = t
                    break

    # 3. Infer target_tab from row_label or anchor label if omitted
    anchor_probe = row_label or before_label or after_label
    if not target_tab and anchor_probe and intent not in (
        "CREATE_TAB",
        "UNDO_LAST",
        "CLARIFY",
        "FIND_REPLACE",
    ):
        for candidate_tab in ("Task Layout", "Money Mgmg + Audit", "Therapy", "Goa Plan"):
            if candidate_tab not in live_tabs:
                continue
            rows = sheets.get_all_values(candidate_tab)
            if _find_row_index_by_label(rows, anchor_probe) is not None:
                target_tab = candidate_tab
                resolved["target_tab"] = candidate_tab
                break

    # 4. Resolve structural row indices (INSERT_ROW, DELETE_ROW, MOVE_ROW)
    if intent in ("INSERT_ROW", "DELETE_ROW", "MOVE_ROW") and target_tab in live_tabs:
        rows = sheets.get_all_values(target_tab)

        if intent == "MOVE_ROW":
            if not resolved.get("source_row_index") and row_label:
                src_idx = _find_row_index_by_label(rows, row_label)
                if src_idx is not None:
                    resolved["source_row_index"] = src_idx
                else:
                    intent = "INSERT_ROW"
                    resolved["intent"] = "INSERT_ROW"
                    if not resolved.get("row_values"):
                        resolved["row_values"] = [row_label]

        if intent == "INSERT_ROW":
            if not resolved.get("row_index"):
                if before_label:
                    b_idx = _find_row_index_by_label(rows, before_label)
                    if b_idx is not None:
                        resolved["row_index"] = b_idx
                elif after_label:
                    a_idx = _find_row_index_by_label(rows, after_label)
                    if a_idx is not None:
                        resolved["row_index"] = a_idx + 1
                if not resolved.get("row_index"):
                    resolved["row_index"] = len(rows) + 1
            if not resolved.get("row_values"):
                val = row_label or str(resolved.get("content") or "").strip() or user_message.strip()
                resolved["row_values"] = [val]

        elif intent == "DELETE_ROW":
            if not resolved.get("row_index") and row_label:
                idx = _find_row_index_by_label(rows, row_label)
                if idx is not None:
                    resolved["row_index"] = idx

        elif intent == "MOVE_ROW":
            src = resolved.get("source_row_index")
            if src and not resolved.get("row_index"):
                if before_label:
                    b_idx = _find_row_index_by_label(rows, before_label)
                    if b_idx is not None:
                        resolved["row_index"] = b_idx - 1 if src < b_idx else b_idx
                elif after_label:
                    a_idx = _find_row_index_by_label(rows, after_label)
                    if a_idx is not None:
                        resolved["row_index"] = a_idx if src < a_idx else a_idx + 1

    # 5. Resolve missing cell_ref deterministically from live sheet coordinates
    if intent in ("APPEND_TO_CELL", "UPDATE_CELL", "REMOVE_ITEM", "CLEAR_CELL") and not resolved.get("cell_ref"):
        if target_tab == "Task Layout" and target_tab in live_tabs:
            rows = sheets.get_all_values(target_tab)
            if rows:
                headers = rows[0]
                matched_row = _find_row_index_by_label(rows, row_label) if row_label else None
                matched_col = None
                if col_header:
                    for c_idx, h in enumerate(headers, start=1):
                        h_clean = h.strip().lower()
                        if h_clean and (
                            col_header.lower() in h_clean or h_clean in col_header.lower()
                        ):
                            matched_col = c_idx
                            break
                if matched_row is not None and matched_row >= 2:
                    col_num = matched_col or 6
                    resolved["cell_ref"] = f"{index_to_col_letter(col_num)}{matched_row}"
        elif target_tab and "money" in target_tab.lower() and target_tab in live_tabs:
            rows = sheets.get_all_values(target_tab)
            matched_row = _find_row_index_by_label(rows, row_label) if row_label else None
            if matched_row is not None:
                resolved["cell_ref"] = f"B{matched_row}"
        elif target_tab == "Therapy" and target_tab in live_tabs:
            rows = sheets.get_all_values(target_tab)
            if len(rows) >= 2 and col_header:
                for c_idx, h in enumerate(rows[1], start=1):
                    h_clean = h.strip().lower()
                    if h_clean and (
                        col_header.lower() in h_clean or h_clean in col_header.lower()
                    ):
                        resolved["cell_ref"] = f"{index_to_col_letter(c_idx)}3"
                        break

    # 6. Allow range_ref <-> cell_ref interchangeability for range tools
    if intent in ("FORMAT_RANGE", "CLEAR_RANGE", "WRITE_RANGE", "ADD_DROPDOWN") and not resolved.get("range_ref") and resolved.get("cell_ref"):
        resolved["range_ref"] = resolved["cell_ref"]

    # 7. Fallback content if APPEND_TO_CELL / REMOVE_ITEM omitted content
    if intent in ("APPEND_TO_CELL", "REMOVE_ITEM") and not resolved.get("content"):
        resolved["content"] = user_message.strip()

    return resolved


def extract_json_object(raw_text: str) -> dict:
    """Safely parse a JSON object from Gemini output, stripping fences or trailing text."""
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = text.find("{")
    if start != -1:
        decoder = json.JSONDecoder()
        obj, _ = decoder.raw_decode(text, start)
        if isinstance(obj, dict):
            return obj
    raise ValueError(f"Could not extract valid JSON action from model output: {text[:120]!r}")


FALLBACK_GEMINI_MODELS = (
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
)


class GeminiRouter:
    """Routes arbitrary voice/text into a validated multi-step ActionPlan via Gemini."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-3.1-flash-lite",
        timezone_name: str = "Asia/Kolkata",
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.timezone_name = timezone_name
        self._client = None

    def _get_client(self):
        if self._client is None:
            if not self.api_key:
                raise RuntimeError("GEMINI_API_KEY is not configured in .env.")
            from google import genai

            self._client = genai.Client(
                api_key=self.api_key, http_options={"timeout": 15000}
            )
        return self._client

    def _candidate_models(self):
        return [self.model] + [m for m in FALLBACK_GEMINI_MODELS if m != self.model]

    def route_plan(
        self,
        user_message: str,
        sheets: BaseSheetsClient,
        *,
        pending_context: Optional[str] = None,
    ) -> List[SheetAction]:
        """Return 1 or more validated SheetActions to execute in sequence."""
        if not pending_context and UNDO_PATTERNS.match(user_message):
            return [
                SheetAction(
                    intent=IntentType.UNDO_LAST,
                    confidence=1.0,
                    reasoning="Fast-path deterministic UNDO command match.",
                )
            ]

        schema_text = sheets.build_workbook_schema_prompt()
        today_iso = datetime.now(ZoneInfo(self.timezone_name)).strftime("%Y-%m-%d")
        prompt = build_router_prompt(
            user_message=user_message,
            workbook_schema=schema_text,
            today_iso=today_iso,
            pending_context=pending_context,
        )

        from google.genai import types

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

        client = self._get_client()
        response = None
        last_err: Optional[Exception] = None
        for candidate in self._candidate_models():
            try:
                response = client.models.generate_content(
                    model=candidate,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=ActionPlan,
                        temperature=0.1,
                        safety_settings=safety_settings,
                    ),
                )
                break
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

        if response is None and last_err is not None:
            raise last_err
        raw_text = (response.text or "").strip() if response is not None else ""
        if not raw_text:
            return [
                SheetAction(
                    intent=IntentType.CLARIFY,
                    clarify_question="I couldn't parse that clearly. Could you say that again?",
                    confidence=0.0,
                )
            ]

        parsed = extract_json_object(raw_text)
        raw_actions = parsed.get("actions") if isinstance(parsed.get("actions"), list) else [parsed]

        validated: List[SheetAction] = []
        for raw_item in raw_actions:
            if not isinstance(raw_item, dict):
                continue
            normalized = resolve_action_dict(raw_item, sheets, user_message)
            try:
                validated.append(SheetAction.model_validate(normalized))
            except Exception:
                reasoning = str(normalized.get("reasoning") or "").strip()
                hint = f" ({reasoning})" if reasoning else ""
                return [
                    SheetAction(
                        intent=IntentType.CLARIFY,
                        clarify_question=(
                            f"I wasn't sure of the exact sheet target for that{hint}. "
                            "Could you mention the tab or row name?"
                        ),
                        confidence=0.2,
                    )
                ]

        return validated or [
            SheetAction(
                intent=IntentType.CLARIFY,
                clarify_question="Could you rephrase what change you'd like me to make?",
                confidence=0.0,
            )
        ]

    def route(
        self,
        user_message: str,
        sheets: BaseSheetsClient,
        *,
        pending_context: Optional[str] = None,
    ) -> SheetAction:
        """Single-action convenience wrapper returning the first planned action."""
        return self.route_plan(user_message, sheets, pending_context=pending_context)[0]
