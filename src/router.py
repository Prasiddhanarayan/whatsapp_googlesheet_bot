"""Dynamic Schema-Aware NLU Router with full structural Google Sheets control."""

from __future__ import annotations

import difflib
import json
import re
from datetime import datetime
from typing import List, Optional
from zoneinfo import ZoneInfo

from src.models import IntentType, SheetAction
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

    # Pass 1: exact or substring match
    for r_idx, row in enumerate(rows, start=1):
        cell = (row[0] if row else "").strip().lower()
        if not cell:
            continue
        if needle == cell or needle in cell or cell in needle:
            return r_idx

    # Pass 2: phonetic fuzzy match (handles voice ASR like 'Upar-minch' -> 'Ubermensch'
    # without falsely colliding 'Good relationships- Intimacy & Romance' with '...Friends & Family')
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
        # Allow token-level phonetic match only for short 1-2 word queries (e.g. 'Upar-minch')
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
    """Construct the system+user prompt injecting the live multi-tab sheet schema."""
    clarification_block = ""
    if pending_context:
        clarification_block = (
            f"\nACTIVE CLARIFICATION CONTEXT (the user is answering your previous question):\n"
            f"{pending_context}\n"
            f"Combine this context with the user's new reply to produce the final concrete SheetAction.\n"
        )

    return f"""You are an autonomous, full-control Google Sheets chief-of-staff for the user's personal life-OS spreadsheet ('Charter Royale').
The user will speak or type raw, unstructured commands in English, Hindi, or Hinglish — including BOTH content updates AND full structural edits (inserting rows above/below others, moving/reordering rows, deleting rows, creating/renaming tabs, adding columns, clearing cells).
NEVER say you cannot reorder, insert, delete, or restructure the sheet — you HAVE full structural tools below!

TODAY'S DATE: {today_iso}

LIVE WORKBOOK SCHEMA:
{workbook_schema}
{clarification_block}
AUTONOMOUS ROUTING RULES (BE DECISIVE — FULL WORKING CONTROL):
1. Handle phonetic voice-transcription quirks gracefully (e.g. 'Upar-minch'/'Uber mench' -> 'Ubermensch', 'Look Max' -> 'Look Maxx', 'Wealth Max' -> 'Wealth Maxx').

2. CONTENT ROUTING (when adding tasks/goals/notes/updates without naming a tab):
   - Career, job, BCG, salary, startup, AI portfolio, work, refunds -> 'Task Layout' Row 2 (Wealth Maxx)
   - Fitness, gym, running, workouts, diet, sleep, health, doctor -> 'Task Layout' Row 3 (Health Maxx)
   - Grooming, haircut, skin, hair, teeth, dentist, clothes, wardrobe, room vibe -> 'Task Layout' Row 4 (Look Maxx (not related to health))
   - Friends, family, parents, gifts, calling/meeting loved ones -> 'Task Layout' Row 5 (Good relationships- Friends & Family)
   - Travel plans (non-Goa), sightseeing, books, courses, poker, driving, skills -> 'Task Layout' Row 6 (Ubermensch)
   - Insurance, emergency fund, bills, errands, deliveries, home maintenance -> 'Task Layout' Row 7 (General Maintainence)
   - Mindset cues, self-talk affirmations, quotes, behavioral/career lessons -> 'Therapy' (APPEND_TO_CELL on A3..E3, or APPEND_ROW for 'Say to yourself')
   - Goa trip plans, beaches, restaurants, hotels, Goa flights/costs -> 'Goa Plan'
   - Bank accounts, cash, credit cards, investments, money owed -> 'Money Mgmg + Audit' (UPDATE_CELL on B4:B16, B22:B23)
   - Automatically infer Task Layout columns: recurring habit -> Col E (Regular); one-off task/errand/visit -> Col F (Irregular); month goal -> Col D; 1-yr goal -> Col C; 2030 vision -> Col B.

3. STRUCTURAL SHEET CONTROL (you can reshape the spreadsheet directly!):
   - INSERT_ROW: Insert a new row at an exact position! E.g. "Put the Intimacy and Romance row above Ubermensch" (when that row does NOT currently exist in Task Layout) -> intent='INSERT_ROW', target_tab='Task Layout', insert_before_label='Ubermensch', row_values=['Good relationships- Intimacy & Romance']. Always check the live schema: if the row does NOT exist yet, use INSERT_ROW (NOT MOVE_ROW).
   - MOVE_ROW: Reorder an EXISTING row up or down! E.g. "Move Health Maxx above Wealth Maxx" -> intent='MOVE_ROW', target_tab='Task Layout', row_label='Health Maxx', insert_before_label='Wealth Maxx'.
   - DELETE_ROW: Delete a whole row by name or number! E.g. "Delete the Intimacy and Romance row" -> intent='DELETE_ROW', target_tab='Task Layout', row_label='Intimacy & Romance'.
   - CREATE_TAB: Create a brand-new tab! E.g. "Create a tab called Book Tracker with columns Title, Author, Status" -> intent='CREATE_TAB', new_tab_name='Book Tracker', row_values=['Title', 'Author', 'Status'].
   - RENAME_TAB: Rename an existing tab -> intent='RENAME_TAB', target_tab='Sheet206', new_tab_name='Workout'.
   - DELETE_TAB: Delete an entire worksheet tab! E.g. "Remove sheet 206" or "Delete the Goa Plan tab" -> intent='DELETE_TAB', target_tab='Sheet206'. (NEVER delete '_Bot_Log'.)
   - ADD_COLUMN: Add a new column header to a tab -> intent='ADD_COLUMN', target_tab='Task Layout', col_header='Priority'.
   - DELETE_COLUMN: Delete a column by header name -> intent='DELETE_COLUMN', target_tab='Task Layout', col_header='Priority'.
   - CLEAR_CELL: Empty a specific cell -> intent='CLEAR_CELL', target_tab=..., cell_ref=...

4. CELL & DATA INTENTS:
   - APPEND_TO_CELL: Add a bullet item to a multi-line cell (always set target_tab, cell_ref, row_label, col_header, content).
   - UPDATE_CELL: Absolute value (content='350000') or relative delta (numeric_delta=-2500). NEVER target [READ-ONLY FORMULA] cells.
   - APPEND_ROW: Append a new row to the bottom of a tab.
   - REMOVE_ITEM: Remove a completed bullet line from a multi-line cell.
   - QUERY: Read, list, or calculate data (never edits the sheet).
   - UNDO_LAST: Revert the last edit.
   - CLARIFY: ONLY use when a required fact is genuinely impossible to infer (e.g. "spent 500" with zero mention of which account/card). NEVER ask CLARIFY for structural requests or normal tasks — execute directly because the user has 1-tap Undo!

5. Convert Indian number phrasing: 'dhaai sau'=250, '1.5k'=1500, '3.5 lakh'/'3.5L'=350000.
6. Always include a concise 1-sentence `reasoning` explaining your decision.
7. Output ONLY valid JSON matching the SheetAction schema.

USER MESSAGE:
\"\"\"{user_message}\"\"\"
"""


def resolve_action_dict(
    data: dict, sheets: BaseSheetsClient, user_message: str
) -> dict:
    """Deterministically normalize & resolve missing cell_refs and row indices from live sheet labels."""
    resolved = dict(data)
    intent = str(resolved.get("intent") or "").upper()

    # 1. Split "Tab!F6" if cell_ref includes a tab prefix
    raw_ref = str(resolved.get("cell_ref") or "").strip()
    if "!" in raw_ref:
        tab_part, cell_part = raw_ref.split("!", 1)
        if not resolved.get("target_tab"):
            resolved["target_tab"] = tab_part.strip().strip("'\"")
        resolved["cell_ref"] = cell_part.strip().upper()
    elif raw_ref:
        resolved["cell_ref"] = raw_ref.upper()

    target_tab = str(resolved.get("target_tab") or "").strip()
    row_label = str(resolved.get("row_label") or "").strip()
    col_header = str(resolved.get("col_header") or "").strip()
    before_label = str(resolved.get("insert_before_label") or "").strip()
    after_label = str(resolved.get("insert_after_label") or "").strip()

    # 2. Match target_tab case- and space-insensitively against live tabs (e.g. 'sheet 206' -> 'Sheet206')
    live_tabs = sheets.list_tabs()
    if target_tab:
        norm_target = re.sub(r"\s+", "", target_tab.lower())
        for t in live_tabs:
            if t.lower() == target_tab.lower() or re.sub(r"\s+", "", t.lower()) == norm_target:
                target_tab = t
                resolved["target_tab"] = t
                break

    # 2b. If model picked DELETE_ROW without a row_index on a "remove/delete sheet/tab ..." prompt, convert to DELETE_TAB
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
    if not target_tab and anchor_probe and intent not in ("CREATE_TAB", "UNDO_LAST", "CLARIFY"):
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
                    # Row doesn't exist yet -> seamlessly convert MOVE_ROW to INSERT_ROW!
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

    # 6. Fallback content if APPEND_TO_CELL / REMOVE_ITEM omitted content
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
    """Routes arbitrary WhatsApp/voice text into validated SheetAction objects via Gemini."""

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

    def route(
        self,
        user_message: str,
        sheets: BaseSheetsClient,
        *,
        pending_context: Optional[str] = None,
    ) -> SheetAction:
        """Fast-path deterministic undo; otherwise call Gemini with live sheet schema."""
        if not pending_context and UNDO_PATTERNS.match(user_message):
            return SheetAction(
                intent=IntentType.UNDO_LAST,
                confidence=1.0,
                reasoning="Fast-path deterministic UNDO command match.",
            )

        schema_text = sheets.build_workbook_schema_prompt()
        today_iso = datetime.now(ZoneInfo(self.timezone_name)).strftime("%Y-%m-%d")
        prompt = build_router_prompt(
            user_message=user_message,
            workbook_schema=schema_text,
            today_iso=today_iso,
            pending_context=pending_context,
        )

        from google.genai import types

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
                        response_schema=SheetAction,
                        temperature=0.1,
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
            return SheetAction(
                intent=IntentType.CLARIFY,
                clarify_question="I couldn't parse that clearly. Which tab and update did you mean?",
                confidence=0.0,
            )

        data = extract_json_object(raw_text)
        normalized = resolve_action_dict(data, sheets, user_message)
        try:
            return SheetAction.model_validate(normalized)
        except Exception:
            # Never leak raw Pydantic validation tracebacks to the user
            reasoning = str(normalized.get("reasoning") or "").strip()
            hint = f" ({reasoning})" if reasoning else ""
            return SheetAction(
                intent=IntentType.CLARIFY,
                clarify_question=(
                    f"I wasn't sure of the exact target for that{hint}. "
                    "Could you rephrase with the tab or row name?"
                ),
                confidence=0.2,
            )
