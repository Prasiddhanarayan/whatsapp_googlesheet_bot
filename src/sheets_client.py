"""Google Sheets client with live multi-tab schema introspection, formula guard, and _Bot_Log audit trail."""

from __future__ import annotations

import base64
import json
import re
import time
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.models import AuditLogEntry

BOT_LOG_TAB = "_Bot_Log"
BOT_LOG_HEADERS = [
    "Log_ID",
    "Timestamp",
    "Action",
    "Tab",
    "Cell_Or_Row",
    "Previous_Value",
    "New_Value",
    "Original_Message",
    "Reverted",
]

A1_RE = re.compile(r"^([A-Za-z]+)(\d+)$")


class FormulaProtectedError(Exception):
    """Raised when an edit tries to overwrite a live Google Sheets formula cell."""


def col_letter_to_index(col_letters: str) -> int:
    """Convert 1-based Excel/Sheets column letters ('A' -> 1, 'Z' -> 26, 'AA' -> 27)."""
    result = 0
    for ch in col_letters.upper():
        result = result * 26 + (ord(ch) - ord("A") + 1)
    return result


def index_to_col_letter(col_idx: int) -> str:
    """Convert 1-based column index (1 -> 'A', 27 -> 'AA') to letters."""
    letters: List[str] = []
    n = col_idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(ord("A") + rem))
    return "".join(reversed(letters))


NAMED_COLORS = {
    "red": "#FCA5A5",
    "green": "#BBF7D0",
    "blue": "#BFDBFE",
    "yellow": "#FEF08A",
    "orange": "#FED7AA",
    "purple": "#E9D5FF",
    "gray": "#E2E8F0",
    "grey": "#E2E8F0",
    "white": "#FFFFFF",
    "black": "#0F172A",
    "dark": "#1E293B",
}


def hex_to_sheets_rgb(color_str: str) -> Dict[str, float]:
    """Convert '#RRGGBB' or common color names into Google Sheets 0..1 RGB dict."""
    s = (color_str or "").strip().lower()
    if s in NAMED_COLORS:
        s = NAMED_COLORS[s]
    s = s.lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        raise ValueError(f"Invalid color: {color_str!r}")
    return {
        "red": int(s[0:2], 16) / 255.0,
        "green": int(s[2:4], 16) / 255.0,
        "blue": int(s[4:6], 16) / 255.0,
    }


def parse_a1(cell_ref: str) -> Tuple[int, int]:
    """Parse an A1 reference like 'F4' into 1-based (row, col)."""
    m = A1_RE.match(cell_ref.strip())
    if not m:
        raise ValueError(f"Invalid A1 cell reference: {cell_ref!r}")
    col_str, row_str = m.groups()
    return int(row_str), col_letter_to_index(col_str)


class BaseSheetsClient(ABC):
    """Abstract interface shared by the live gspread client and the in-memory test client."""

    @abstractmethod
    def list_tabs(self) -> List[str]:
        """Return all worksheet titles in the spreadsheet."""

    @abstractmethod
    def get_all_values(self, tab: str, *, include_formulas: bool = False) -> List[List[str]]:
        """Return a 2D list of evaluated values (or raw formulas when include_formulas=True)."""

    @abstractmethod
    def get_cell_value(self, tab: str, cell_ref: str) -> str:
        """Return the evaluated display value of a single cell."""

    @abstractmethod
    def get_cell_raw(self, tab: str, cell_ref: str) -> str:
        """Return the raw user-entered string (including leading '=' for formulas)."""

    @abstractmethod
    def set_cell_value(
        self,
        tab: str,
        cell_ref: str,
        value: Any,
        *,
        allow_formula_overwrite: bool = False,
    ) -> None:
        """Write a single cell after checking the formula guard."""

    @abstractmethod
    def append_row(self, tab: str, values: Sequence[Any]) -> int:
        """Append a row to the bottom of a tab and return its 1-based row number."""

    @abstractmethod
    def insert_row(self, tab: str, row_num: int, values: Sequence[Any]) -> None:
        """Insert a new row at the 1-based row_num, shifting existing rows down."""

    @abstractmethod
    def delete_row(self, tab: str, row_num: int) -> None:
        """Delete a 1-based row from a tab."""

    @abstractmethod
    def get_row_values(self, tab: str, row_num: int) -> List[str]:
        """Return all cell values for a 1-based row."""

    @abstractmethod
    def move_row(self, tab: str, source_row: int, dest_row: int) -> None:
        """Move a 1-based row from source_row to dest_row (final 1-based position)."""

    @abstractmethod
    def create_tab(self, title: str, headers: Optional[Sequence[str]] = None) -> None:
        """Create a new worksheet tab with optional header row."""

    @abstractmethod
    def rename_tab(self, old_title: str, new_title: str) -> None:
        """Rename an existing worksheet tab."""

    @abstractmethod
    def delete_tab(self, title: str) -> None:
        """Delete a worksheet tab (used for undoing CREATE_TAB)."""

    @abstractmethod
    def add_column(self, tab: str, header: str) -> int:
        """Append a new column header on row 1 and return its 1-based column index."""

    @abstractmethod
    def delete_column(self, tab: str, col_idx: int) -> None:
        """Delete a 1-based column (used for undoing ADD_COLUMN)."""

    @abstractmethod
    def write_range(self, tab: str, start_range: str, grid_values: Sequence[Sequence[Any]]) -> None:
        """Write a 2D block of values starting at start_range (e.g. 'A1' or 'A1:C3')."""

    @abstractmethod
    def clear_range(self, tab: str, range_a1: str) -> None:
        """Clear all values inside an A1 range (e.g. 'A5:F5')."""

    @abstractmethod
    def duplicate_tab(self, source_tab: str, new_title: str) -> None:
        """Clone an existing worksheet tab into a new tab."""

    @abstractmethod
    def find_and_replace(
        self, tab: Optional[str], find_text: str, replace_text: str
    ) -> int:
        """Replace occurrences of find_text with replace_text in a tab (or all non-log tabs). Returns count."""

    @abstractmethod
    def sort_tab(
        self, tab: str, col_idx: int, *, ascending: bool = True, has_header: bool = True
    ) -> None:
        """Sort rows of a tab by 1-based column index."""

    @abstractmethod
    def format_range(
        self,
        tab: str,
        range_a1: str,
        *,
        bold: Optional[bool] = None,
        italic: Optional[bool] = None,
        underline: Optional[bool] = None,
        strikethrough: Optional[bool] = None,
        bg_color: Optional[str] = None,
        fg_color: Optional[str] = None,
        font_size: Optional[int] = None,
        font_family: Optional[str] = None,
        align: Optional[str] = None,
        valign: Optional[str] = None,
        wrap: Optional[bool] = None,
        borders: Optional[bool] = None,
        border_color: Optional[str] = None,
        number_format: Optional[str] = None,
    ) -> None:
        """Apply visual formatting to an A1 range."""

    @abstractmethod
    def resize_dimension(
        self,
        tab: str,
        *,
        dimension: str = "COLUMNS",
        start_index: int = 1,
        end_index: int = 10,
        pixel_size: Optional[int] = None,
    ) -> None:
        """Auto-fit or set explicit pixel size on columns or rows."""

    @abstractmethod
    def add_dropdown(self, tab: str, range_a1: str, options: Sequence[str]) -> None:
        """Attach a dropdown data validation list to an A1 range."""

    @abstractmethod
    def set_tab_color(self, tab: str, color_str: str) -> None:
        """Set the color strip of a worksheet tab."""

    @abstractmethod
    def raw_batch_update(
        self, requests: List[Dict[str, Any]], *, target_tab: Optional[str] = None
    ) -> int:
        """Execute arbitrary Google Sheets API v4 batchUpdate requests."""

    def get_tab_id(self, tab: str) -> int:
        """Return numeric Google Sheets sheetId for a tab (overridden in GSpreadSheetsClient)."""
        return 0

    @abstractmethod
    def freeze_panes(
        self, tab: str, *, rows: Optional[int] = None, cols: Optional[int] = None
    ) -> None:
        """Freeze header rows and/or columns on a tab."""

    @abstractmethod
    def merge_cells(self, tab: str, range_a1: str) -> None:
        """Merge an A1 cell range."""

    @abstractmethod
    def unmerge_cells(self, tab: str, range_a1: str) -> None:
        """Unmerge an A1 cell range."""

    def _guard_formula(
        self, tab: str, cell_ref: str, *, allow_formula_overwrite: bool = False
    ) -> None:
        """Prevent accidental overwriting of formula cells like SUM or Net Worth."""
        if allow_formula_overwrite:
            return
        raw = self.get_cell_raw(tab, cell_ref)
        if isinstance(raw, str) and raw.strip().startswith("="):
            raise FormulaProtectedError(
                f"Refused to overwrite formula cell {tab}!{cell_ref} ({raw}). "
                "Update the underlying input cell instead so formulas stay intact."
            )

    def log_action(
        self,
        *,
        action: str,
        tab: str,
        cell_or_row: str,
        previous_value: str,
        new_value: str,
        original_message: str,
    ) -> AuditLogEntry:
        """Append an edit record to '_Bot_Log' and return the AuditLogEntry."""
        existing = self.get_all_values(BOT_LOG_TAB)
        next_num = max(len(existing), 1)
        log_id = f"LOG-{next_num:04d}"
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        row_values = [
            log_id,
            ts,
            action,
            tab,
            cell_or_row,
            previous_value,
            new_value,
            original_message,
            "FALSE",
        ]
        row_num = self.append_row(BOT_LOG_TAB, row_values)
        return AuditLogEntry(
            log_id=log_id,
            timestamp=ts,
            action=action,
            tab=tab,
            cell_or_row=cell_or_row,
            previous_value=previous_value,
            new_value=new_value,
            original_message=original_message,
            reverted=False,
            log_row_number=row_num,
        )

    def get_last_active_log(self) -> Optional[AuditLogEntry]:
        """Return the most recent non-reverted entry from '_Bot_Log', or None."""
        rows = self.get_all_values(BOT_LOG_TAB)
        for idx in range(len(rows) - 1, 0, -1):
            row = rows[idx]
            if not row or not row[0].strip():
                continue
            padded = list(row) + [""] * (len(BOT_LOG_HEADERS) - len(row))
            reverted = padded[8].strip().upper() == "TRUE"
            if not reverted:
                return AuditLogEntry(
                    log_id=padded[0],
                    timestamp=padded[1],
                    action=padded[2],
                    tab=padded[3],
                    cell_or_row=padded[4],
                    previous_value=padded[5],
                    new_value=padded[6],
                    original_message=padded[7],
                    reverted=False,
                    log_row_number=idx + 1,
                )
        return None

    def mark_log_reverted(self, log_row_number: int) -> None:
        """Mark a '_Bot_Log' row as reverted so subsequent UNDOs step back further."""
        self.set_cell_value(
            BOT_LOG_TAB, f"I{log_row_number}", "TRUE", allow_formula_overwrite=True
        )

    def build_workbook_schema_prompt(self, exclude_tabs: Sequence[str] = (BOT_LOG_TAB,)) -> str:
        """Inspect all live tabs and produce a compact schema map for the LLM router."""
        sections: List[str] = []
        for tab in self.list_tabs():
            if tab in exclude_tabs:
                continue
            values = self.get_all_values(tab, include_formulas=False)
            formulas = self.get_all_values(tab, include_formulas=True)
            sections.append(self._summarize_tab_schema(tab, values, formulas))
        return "\n\n".join(sections)

    def _summarize_tab_schema(
        self, tab: str, values: List[List[str]], formulas: List[List[str]]
    ) -> str:
        """Build a concise, exact coordinate map of a single tab for schema-aware routing."""
        tab_id = self.get_tab_id(tab)
        lines = [f"### TAB: {tab} (sheetId={tab_id})"]
        if not values:
            lines.append("  (empty tab)")
            return "\n".join(lines)

        # Detect matrix-style Task Layout (Row 1 headers + Column A row labels)
        if tab.lower() == "task layout":
            headers = values[0]
            col_map = ", ".join(
                f"{index_to_col_letter(i + 1)}={h.strip()}"
                for i, h in enumerate(headers)
                if h.strip()
            )
            lines.append("  Layout: 2D Matrix (Rows=Life Segments, Columns=Goal/Task Buckets; newline-separated bullets inside each cell)")
            lines.append(f"  Columns: {col_map}")
            lines.append("  Rows (use APPEND_TO_CELL to add a task/goal or REMOVE_ITEM to cross one off):")
            for r_idx, row in enumerate(values[1:], start=2):
                label = row[0].strip() if row else ""
                if label:
                    reg_preview = " / ".join(
                        x.strip() for x in (row[4] if len(row) > 4 else "").splitlines() if x.strip()
                    )[:90]
                    irreg_preview = " / ".join(
                        x.strip() for x in (row[5] if len(row) > 5 else "").splitlines() if x.strip()
                    )[:90]
                    goal_preview = " / ".join(
                        x.strip() for x in (row[3] if len(row) > 3 else "").splitlines() if x.strip()
                    )[:80]
                    lines.append(
                        f"    Row {r_idx}: {label} | Cells: B{r_idx}(2030), C{r_idx}(1yr), D{r_idx}(DecGoal), E{r_idx}(Regular), F{r_idx}(Irregular)"
                    )
                    lines.append(
                        f"      Current examples -> DecGoal: [{goal_preview}] | Regular: [{reg_preview}] | Irregular: [{irreg_preview}]"
                    )
            return "\n".join(lines)

        # Detect financial ledger layout (Money Mgmg + Audit)
        if "money" in tab.lower():
            lines.append("  Layout: Financial Ledger (Column A=Account/Asset/Card Name, Column B=Amount in INR, Column C=Available Limit)")
            lines.append("  Rules: Credit card balances in B10:B13 are stored as NEGATIVE numbers (e.g. -73100). NEVER edit [FORMULA] cells.")
            for r_idx, row in enumerate(values[:35], start=1):
                if not any(str(c).strip() for c in row):
                    continue
                label = row[0].strip() if len(row) > 0 else ""
                val_b = row[1].strip() if len(row) > 1 else ""
                raw_b = (
                    formulas[r_idx - 1][1].strip()
                    if r_idx - 1 < len(formulas) and len(formulas[r_idx - 1]) > 1
                    else ""
                )
                is_formula_b = raw_b.startswith("=")
                if label and (val_b or raw_b):
                    tag = " [READ-ONLY FORMULA]" if is_formula_b else " (editable)"
                    lines.append(f"    Row {r_idx}: {label} -> B{r_idx}={val_b}{tag}")
            return "\n".join(lines)

        # Detect Therapy notes layout
        if tab.lower() == "therapy":
            lines.append("  Layout: Personal Mindset & Behavioural Cues")
            if len(values) >= 2:
                headers = ", ".join(
                    f"{index_to_col_letter(i + 1)}3={h.strip()}"
                    for i, h in enumerate(values[1])
                    if h.strip()
                )
                lines.append(f"  Multi-line Cue Cells (APPEND_TO_CELL): {headers}")
            lines.append("  Lists (APPEND_ROW): Col A rows 7-20 = 'Say to yourself' affirmations; rows 24+ Col A = 'Feel good stuff', Col B = 'Feel bad stuff'")
            return "\n".join(lines)

        # Generic fallback summary for any other tab (e.g. Goa Plan, Sheet206, or future tabs!)
        lines.append("  Layout: General Table / Notes")
        shown = 0
        for r_idx, row in enumerate(values[:25], start=1):
            non_empty = [
                f"{index_to_col_letter(c_idx)}{r_idx}={str(val).strip()[:45]}"
                for c_idx, val in enumerate(row[:7], start=1)
                if str(val).strip()
            ]
            if non_empty:
                lines.append(f"    Row {r_idx}: " + " | ".join(non_empty))
                shown += 1
                if shown >= 12:
                    break
        return "\n".join(lines)


def parse_service_account_json(raw: str) -> dict:
    """Parse GOOGLE_SERVICE_ACCOUNT_JSON tolerantly (handles missing braces, quotes, or base64)."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("GOOGLE_SERVICE_ACCOUNT_JSON is empty.")

    # Strip accidental wrapping single/double quotes from env var editors
    if (text.startswith("'") and text.endswith("'")) or (
        text.startswith('"') and text.endswith('"') and '"type"' in text
    ):
        text = text[1:-1].strip()

    candidates = [text]
    if not text.startswith("{") and '"type"' in text:
        candidates.append("{" + text)
        candidates.append("{" + text + "}")
    if text.startswith("{") and not text.endswith("}"):
        candidates.append(text + "}")

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue

    # Optional base64-encoded service account JSON
    try:
        decoded = base64.b64decode(text).decode("utf-8")
        parsed = json.loads(decoded)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    raise ValueError(
        "GOOGLE_SERVICE_ACCOUNT_JSON in Render is invalid JSON. "
        "Please re-paste the complete credentials/service_account.json file (from opening '{' to closing '}')."
    )


class GSpreadSheetsClient(BaseSheetsClient):
    """Production Google Sheets client backed by gspread + Service Account credentials."""

    def __init__(
        self,
        spreadsheet_id: str,
        *,
        service_account_file: str = "",
        service_account_json: str = "",
    ) -> None:
        if not spreadsheet_id:
            raise ValueError("GOOGLE_SHEET_ID is required.")
        if not service_account_json and not service_account_file:
            raise ValueError(
                "Provide either GOOGLE_SERVICE_ACCOUNT_FILE or GOOGLE_SERVICE_ACCOUNT_JSON."
            )
        self._spreadsheet_id = spreadsheet_id
        self._service_account_file = service_account_file
        self._service_account_json = service_account_json
        self._gc = None
        self._spreadsheet_obj = None
        self._schema_cache: Optional[Tuple[float, str]] = None

    def build_workbook_schema_prompt(self, exclude_tabs: Sequence[str] = (BOT_LOG_TAB,)) -> str:
        """Cache live workbook schema for 60 seconds so consecutive messages reply in ~2s."""
        now = time.time()
        if self._schema_cache and (now - self._schema_cache[0]) < 60.0:
            return self._schema_cache[1]
        schema = super().build_workbook_schema_prompt(exclude_tabs=exclude_tabs)
        self._schema_cache = (now, schema)
        return schema

    @property
    def _spreadsheet(self):
        if self._spreadsheet_obj is None:
            import gspread

            if self._service_account_json:
                creds_dict = parse_service_account_json(self._service_account_json)
                self._gc = gspread.service_account_from_dict(creds_dict)
            else:
                self._gc = gspread.service_account(filename=self._service_account_file)
            self._spreadsheet_obj = self._gc.open_by_key(self._spreadsheet_id)
        return self._spreadsheet_obj

    def _ws(self, tab: str):
        return self._spreadsheet.worksheet(tab)

    def list_tabs(self) -> List[str]:
        return [ws.title for ws in self._spreadsheet.worksheets()]

    def get_all_values(self, tab: str, *, include_formulas: bool = False) -> List[List[str]]:
        ws = self._ws(tab)
        if include_formulas:
            raw = ws.get_all_values(value_render_option="FORMULA")
        else:
            raw = ws.get_all_values()
        return [["" if c is None else str(c) for c in row] for row in raw]

    def get_cell_value(self, tab: str, cell_ref: str) -> str:
        ws = self._ws(tab)
        val = ws.acell(cell_ref).value
        return "" if val is None else str(val)

    def get_cell_raw(self, tab: str, cell_ref: str) -> str:
        ws = self._ws(tab)
        val = ws.acell(cell_ref, value_render_option="FORMULA").value
        return "" if val is None else str(val)

    def set_cell_value(
        self,
        tab: str,
        cell_ref: str,
        value: Any,
        *,
        allow_formula_overwrite: bool = False,
    ) -> None:
        self._guard_formula(tab, cell_ref, allow_formula_overwrite=allow_formula_overwrite)
        ws = self._ws(tab)
        ws.update(range_name=cell_ref, values=[[value]], value_input_option="USER_ENTERED")
        self._schema_cache = None

    def append_row(self, tab: str, values: Sequence[Any]) -> int:
        ws = self._ws(tab)
        resp = ws.append_row(list(values), value_input_option="USER_ENTERED")
        self._schema_cache = None
        updated_range = resp.get("updates", {}).get("updatedRange", "")
        match = re.search(r"![A-Za-z]+(\d+)", updated_range)
        if match:
            return int(match.group(1))
        return len(ws.get_all_values())

    def insert_row(self, tab: str, row_num: int, values: Sequence[Any]) -> None:
        ws = self._ws(tab)
        ws.insert_row(list(values), index=row_num, value_input_option="USER_ENTERED")
        self._schema_cache = None

    def delete_row(self, tab: str, row_num: int) -> None:
        ws = self._ws(tab)
        ws.delete_rows(row_num)
        self._schema_cache = None

    def get_row_values(self, tab: str, row_num: int) -> List[str]:
        ws = self._ws(tab)
        return ["" if v is None else str(v) for v in ws.row_values(row_num)]

    def move_row(self, tab: str, source_row: int, dest_row: int) -> None:
        if source_row == dest_row:
            return
        ws = self._ws(tab)
        # Google Sheets MoveDimensionRequest uses 0-based start/end indices;
        # when moving downward, destinationIndex is evaluated BEFORE removing the source row.
        src_0 = source_row - 1
        dest_0 = dest_row if dest_row > source_row else dest_row - 1
        body = {
            "requests": [
                {
                    "moveDimension": {
                        "source": {
                            "sheetId": ws.id,
                            "dimension": "ROWS",
                            "startIndex": src_0,
                            "endIndex": src_0 + 1,
                        },
                        "destinationIndex": dest_0,
                    }
                }
            ]
        }
        self._spreadsheet.batch_update(body)
        self._schema_cache = None

    def create_tab(self, title: str, headers: Optional[Sequence[str]] = None) -> None:
        ws = self._spreadsheet.add_worksheet(title=title, rows=200, cols=15)
        if headers:
            ws.update(range_name="A1", values=[list(headers)], value_input_option="USER_ENTERED")
        self._schema_cache = None

    def rename_tab(self, old_title: str, new_title: str) -> None:
        ws = self._ws(old_title)
        ws.update_title(new_title)
        self._schema_cache = None

    def delete_tab(self, title: str) -> None:
        ws = self._ws(title)
        self._spreadsheet.del_worksheet(ws)
        self._schema_cache = None

    def add_column(self, tab: str, header: str) -> int:
        ws = self._ws(tab)
        row1 = ws.row_values(1)
        col_idx = len(row1) + 1
        if col_idx > ws.col_count:
            ws.add_cols(col_idx - ws.col_count)
        cell_ref = f"{index_to_col_letter(col_idx)}1"
        ws.update(range_name=cell_ref, values=[[header]], value_input_option="USER_ENTERED")
        self._schema_cache = None
        return col_idx

    def delete_column(self, tab: str, col_idx: int) -> None:
        ws = self._ws(tab)
        ws.delete_columns(col_idx)
        self._schema_cache = None

    def write_range(self, tab: str, start_range: str, grid_values: Sequence[Sequence[Any]]) -> None:
        ws = self._ws(tab)
        ws.update(
            range_name=start_range,
            values=[list(row) for row in grid_values],
            value_input_option="USER_ENTERED",
        )
        self._schema_cache = None

    def clear_range(self, tab: str, range_a1: str) -> None:
        ws = self._ws(tab)
        ws.batch_clear([range_a1])
        self._schema_cache = None

    def duplicate_tab(self, source_tab: str, new_title: str) -> None:
        ws = self._ws(source_tab)
        self._spreadsheet.duplicate_sheet(source_sheet_id=ws.id, new_sheet_name=new_title)
        self._schema_cache = None

    def find_and_replace(
        self, tab: Optional[str], find_text: str, replace_text: str
    ) -> int:
        req: Dict[str, Any] = {
            "find": find_text,
            "replacement": replace_text,
            "matchCase": False,
        }
        if tab:
            ws = self._ws(tab)
            req["sheetId"] = ws.id
        else:
            req["allSheets"] = True
        resp = self._spreadsheet.batch_update({"requests": [{"findReplace": req}]})
        self._schema_cache = None
        replies = resp.get("replies", [])
        if replies and "findReplace" in replies[0]:
            return int(replies[0]["findReplace"].get("occurrencesChanged", 0))
        return 0

    def sort_tab(
        self, tab: str, col_idx: int, *, ascending: bool = True, has_header: bool = True
    ) -> None:
        ws = self._ws(tab)
        order = "asc" if ascending else "des"
        start_row = 2 if has_header else 1
        end_row = max(len(ws.get_all_values()), start_row)
        end_col = index_to_col_letter(max(ws.col_count, col_idx))
        ws.sort((col_idx, order), range=f"A{start_row}:{end_col}{end_row}")
        self._schema_cache = None

    def get_tab_id(self, tab: str) -> int:
        return int(self._ws(tab).id)

    def format_range(
        self,
        tab: str,
        range_a1: str,
        *,
        bold: Optional[bool] = None,
        italic: Optional[bool] = None,
        underline: Optional[bool] = None,
        strikethrough: Optional[bool] = None,
        bg_color: Optional[str] = None,
        fg_color: Optional[str] = None,
        font_size: Optional[int] = None,
        font_family: Optional[str] = None,
        align: Optional[str] = None,
        valign: Optional[str] = None,
        wrap: Optional[bool] = None,
        borders: Optional[bool] = None,
        border_color: Optional[str] = None,
        number_format: Optional[str] = None,
    ) -> None:
        ws = self._ws(tab)
        fmt: Dict[str, Any] = {}
        text_fmt: Dict[str, Any] = {}
        if bold is not None:
            text_fmt["bold"] = bold
        if italic is not None:
            text_fmt["italic"] = italic
        if underline is not None:
            text_fmt["underline"] = underline
        if strikethrough is not None:
            text_fmt["strikethrough"] = strikethrough
        if font_size is not None:
            text_fmt["fontSize"] = font_size
        if font_family:
            text_fmt["fontFamily"] = font_family
        if fg_color:
            text_fmt["foregroundColor"] = hex_to_sheets_rgb(fg_color)
        if text_fmt:
            fmt["textFormat"] = text_fmt
        if bg_color:
            fmt["backgroundColor"] = hex_to_sheets_rgb(bg_color)
        if align:
            fmt["horizontalAlignment"] = align.upper()
        if valign:
            fmt["verticalAlignment"] = valign.upper()
        if wrap is not None:
            fmt["wrapStrategy"] = "WRAP" if wrap else "OVERFLOW_CELL"
        if borders:
            b_rgb = hex_to_sheets_rgb(border_color or "#94A3B8")
            edge = {"style": "SOLID", "color": b_rgb}
            fmt["borders"] = {"top": edge, "bottom": edge, "left": edge, "right": edge}
        if number_format:
            presets = {
                "CURRENCY_INR": ("CURRENCY", "₹#,##0"),
                "PERCENT": ("PERCENT", "0.0%"),
                "NUMBER": ("NUMBER", "#,##0"),
                "DATE": ("DATE", "dd-mmm-yyyy"),
            }
            key = number_format.strip().upper()
            if key in presets:
                nf_type, pattern = presets[key]
                fmt["numberFormat"] = {"type": nf_type, "pattern": pattern}
            else:
                fmt["numberFormat"] = {"type": "NUMBER", "pattern": number_format}
        if fmt:
            ws.format(range_a1, fmt)

    def resize_dimension(
        self,
        tab: str,
        *,
        dimension: str = "COLUMNS",
        start_index: int = 1,
        end_index: int = 10,
        pixel_size: Optional[int] = None,
    ) -> None:
        ws = self._ws(tab)
        dim = "ROWS" if (dimension or "").upper().startswith("ROW") else "COLUMNS"
        dim_range = {
            "sheetId": ws.id,
            "dimension": dim,
            "startIndex": max(0, start_index - 1),
            "endIndex": max(start_index, end_index),
        }
        if pixel_size is not None:
            req = {
                "updateDimensionProperties": {
                    "range": dim_range,
                    "properties": {"pixelSize": int(pixel_size)},
                    "fields": "pixelSize",
                }
            }
        else:
            req = {"autoResizeDimensions": {"dimensions": dim_range}}
        self._spreadsheet.batch_update({"requests": [req]})

    def add_dropdown(self, tab: str, range_a1: str, options: Sequence[str]) -> None:
        ws = self._ws(tab)
        parts = range_a1.split(":")
        r1, c1 = parse_a1(parts[0])
        r2, c2 = parse_a1(parts[1]) if len(parts) > 1 else (r1, c1)
        req = {
            "setDataValidation": {
                "range": {
                    "sheetId": ws.id,
                    "startRowIndex": r1 - 1,
                    "endRowIndex": r2,
                    "startColumnIndex": c1 - 1,
                    "endColumnIndex": c2,
                },
                "rule": {
                    "condition": {
                        "type": "ONE_OF_LIST",
                        "values": [{"userEnteredValue": str(opt)} for opt in options],
                    },
                    "showCustomUi": True,
                    "strict": False,
                },
            }
        }
        self._spreadsheet.batch_update({"requests": [req]})

    def set_tab_color(self, tab: str, color_str: str) -> None:
        ws = self._ws(tab)
        rgb = hex_to_sheets_rgb(color_str)
        req = {
            "updateSheetProperties": {
                "properties": {"sheetId": ws.id, "tabColor": rgb},
                "fields": "tabColor",
            }
        }
        self._spreadsheet.batch_update({"requests": [req]})

    def raw_batch_update(
        self, requests: List[Dict[str, Any]], *, target_tab: Optional[str] = None
    ) -> int:
        resolved_requests = requests
        if target_tab:
            sid = self.get_tab_id(target_tab)
            serialized = json.dumps(requests).replace('"__SHEET_ID__"', str(sid)).replace('"{SHEET_ID}"', str(sid))
            resolved_requests = json.loads(serialized)
        self._spreadsheet.batch_update({"requests": resolved_requests})
        self._schema_cache = None
        return len(resolved_requests)

    def freeze_panes(
        self, tab: str, *, rows: Optional[int] = None, cols: Optional[int] = None
    ) -> None:
        ws = self._ws(tab)
        ws.freeze(rows=rows, cols=cols)

    def merge_cells(self, tab: str, range_a1: str) -> None:
        ws = self._ws(tab)
        ws.merge_cells(range_a1)

    def unmerge_cells(self, tab: str, range_a1: str) -> None:
        ws = self._ws(tab)
        ws.unmerge_cells(range_a1)


class InMemorySheetsClient(BaseSheetsClient):
    """In-memory spreadsheet backend used for offline testing and local dry-run simulation."""

    def __init__(
        self,
        tabs: Optional[Dict[str, List[List[str]]]] = None,
        formulas: Optional[Dict[str, Dict[str, str]]] = None,
    ) -> None:
        self._tabs: Dict[str, List[List[str]]] = {}
        for name, grid in (tabs or {}).items():
            self._tabs[name] = [[str(cell) for cell in row] for row in grid]
        if BOT_LOG_TAB not in self._tabs:
            self._tabs[BOT_LOG_TAB] = [list(BOT_LOG_HEADERS)]
        # Map of tab -> { "B18": "=sum(B4:B16)" }
        self._formulas: Dict[str, Dict[str, str]] = {
            k: dict(v) for k, v in (formulas or {}).items()
        }

    def _ensure_tab(self, tab: str) -> List[List[str]]:
        if tab not in self._tabs:
            raise KeyError(f"Worksheet not found: {tab!r}")
        return self._tabs[tab]

    def list_tabs(self) -> List[str]:
        return list(self._tabs.keys())

    def get_all_values(self, tab: str, *, include_formulas: bool = False) -> List[List[str]]:
        grid = self._ensure_tab(tab)
        copied = [list(row) for row in grid]
        if include_formulas and tab in self._formulas:
            for ref, formula in self._formulas[tab].items():
                r, c = parse_a1(ref)
                while len(copied) < r:
                    copied.append([])
                while len(copied[r - 1]) < c:
                    copied[r - 1].append("")
                copied[r - 1][c - 1] = formula
        return copied

    def get_cell_value(self, tab: str, cell_ref: str) -> str:
        grid = self._ensure_tab(tab)
        r, c = parse_a1(cell_ref)
        if r - 1 < len(grid) and c - 1 < len(grid[r - 1]):
            return str(grid[r - 1][c - 1])
        return ""

    def get_cell_raw(self, tab: str, cell_ref: str) -> str:
        self._ensure_tab(tab)
        norm = cell_ref.strip().upper()
        if tab in self._formulas and norm in self._formulas[tab]:
            return self._formulas[tab][norm]
        return self.get_cell_value(tab, cell_ref)

    def set_cell_value(
        self,
        tab: str,
        cell_ref: str,
        value: Any,
        *,
        allow_formula_overwrite: bool = False,
    ) -> None:
        self._guard_formula(tab, cell_ref, allow_formula_overwrite=allow_formula_overwrite)
        grid = self._ensure_tab(tab)
        r, c = parse_a1(cell_ref)
        while len(grid) < r:
            grid.append([])
        while len(grid[r - 1]) < c:
            grid[r - 1].append("")
        grid[r - 1][c - 1] = str(value)

    def append_row(self, tab: str, values: Sequence[Any]) -> int:
        grid = self._ensure_tab(tab)
        grid.append([str(v) for v in values])
        return len(grid)

    def insert_row(self, tab: str, row_num: int, values: Sequence[Any]) -> None:
        grid = self._ensure_tab(tab)
        idx = max(0, min(row_num - 1, len(grid)))
        grid.insert(idx, [str(v) for v in values])

    def delete_row(self, tab: str, row_num: int) -> None:
        grid = self._ensure_tab(tab)
        if row_num < 1 or row_num > len(grid):
            raise IndexError(f"Row {row_num} out of bounds for tab {tab!r}")
        grid.pop(row_num - 1)

    def get_row_values(self, tab: str, row_num: int) -> List[str]:
        grid = self._ensure_tab(tab)
        if row_num < 1 or row_num > len(grid):
            return []
        return list(grid[row_num - 1])

    def move_row(self, tab: str, source_row: int, dest_row: int) -> None:
        grid = self._ensure_tab(tab)
        if source_row < 1 or source_row > len(grid):
            raise IndexError(f"Source row {source_row} out of bounds for tab {tab!r}")
        if source_row == dest_row:
            return
        row_data = grid.pop(source_row - 1)
        insert_idx = max(0, min(dest_row - 1, len(grid)))
        grid.insert(insert_idx, row_data)

    def create_tab(self, title: str, headers: Optional[Sequence[str]] = None) -> None:
        if title in self._tabs:
            raise ValueError(f"Tab already exists: {title!r}")
        self._tabs[title] = [[str(h) for h in headers]] if headers else []

    def rename_tab(self, old_title: str, new_title: str) -> None:
        if old_title not in self._tabs:
            raise KeyError(f"Worksheet not found: {old_title!r}")
        self._tabs[new_title] = self._tabs.pop(old_title)
        if old_title in self._formulas:
            self._formulas[new_title] = self._formulas.pop(old_title)

    def delete_tab(self, title: str) -> None:
        if title not in self._tabs:
            raise KeyError(f"Worksheet not found: {title!r}")
        del self._tabs[title]
        self._formulas.pop(title, None)

    def add_column(self, tab: str, header: str) -> int:
        grid = self._ensure_tab(tab)
        if not grid:
            grid.append([])
        grid[0].append(str(header))
        return len(grid[0])

    def delete_column(self, tab: str, col_idx: int) -> None:
        grid = self._ensure_tab(tab)
        for row in grid:
            if col_idx - 1 < len(row):
                row.pop(col_idx - 1)

    def write_range(self, tab: str, start_range: str, grid_values: Sequence[Sequence[Any]]) -> None:
        start_cell = start_range.split(":", 1)[0]
        r0, c0 = parse_a1(start_cell)
        grid = self._ensure_tab(tab)
        for r_off, row_vals in enumerate(grid_values):
            r = r0 + r_off
            while len(grid) < r:
                grid.append([])
            for c_off, val in enumerate(row_vals):
                c = c0 + c_off
                while len(grid[r - 1]) < c:
                    grid[r - 1].append("")
                grid[r - 1][c - 1] = str(val)

    def clear_range(self, tab: str, range_a1: str) -> None:
        parts = range_a1.split(":")
        r1, c1 = parse_a1(parts[0])
        r2, c2 = parse_a1(parts[1]) if len(parts) > 1 else (r1, c1)
        grid = self._ensure_tab(tab)
        for r in range(r1, r2 + 1):
            if r - 1 < len(grid):
                for c in range(c1, c2 + 1):
                    if c - 1 < len(grid[r - 1]):
                        grid[r - 1][c - 1] = ""

    def duplicate_tab(self, source_tab: str, new_title: str) -> None:
        src = self._ensure_tab(source_tab)
        if new_title in self._tabs:
            raise ValueError(f"Tab already exists: {new_title!r}")
        self._tabs[new_title] = [list(r) for r in src]
        if source_tab in self._formulas:
            self._formulas[new_title] = dict(self._formulas[source_tab])

    def find_and_replace(
        self, tab: Optional[str], find_text: str, replace_text: str
    ) -> int:
        targets = [tab] if tab else [t for t in self._tabs if t != BOT_LOG_TAB]
        count = 0
        pattern = re.compile(re.escape(find_text), re.IGNORECASE)
        for t in targets:
            grid = self._ensure_tab(t)
            for r_i, row in enumerate(grid):
                for c_i, val in enumerate(row):
                    new_val, n = pattern.subn(replace_text, val)
                    if n:
                        grid[r_i][c_i] = new_val
                        count += n
        return count

    def sort_tab(
        self, tab: str, col_idx: int, *, ascending: bool = True, has_header: bool = True
    ) -> None:
        grid = self._ensure_tab(tab)
        if len(grid) <= (1 if has_header else 0):
            return
        header = [grid[0]] if has_header else []
        body = grid[1:] if has_header else list(grid)
        body.sort(
            key=lambda row: (row[col_idx - 1].lower() if col_idx - 1 < len(row) else ""),
            reverse=not ascending,
        )
        self._tabs[tab] = header + body

    def format_range(
        self,
        tab: str,
        range_a1: str,
        *,
        bold: Optional[bool] = None,
        italic: Optional[bool] = None,
        underline: Optional[bool] = None,
        strikethrough: Optional[bool] = None,
        bg_color: Optional[str] = None,
        fg_color: Optional[str] = None,
        font_size: Optional[int] = None,
        font_family: Optional[str] = None,
        align: Optional[str] = None,
        valign: Optional[str] = None,
        wrap: Optional[bool] = None,
        borders: Optional[bool] = None,
        border_color: Optional[str] = None,
        number_format: Optional[str] = None,
    ) -> None:
        self._ensure_tab(tab)
        if bg_color:
            hex_to_sheets_rgb(bg_color)
        if fg_color:
            hex_to_sheets_rgb(fg_color)
        if border_color:
            hex_to_sheets_rgb(border_color)

    def resize_dimension(
        self,
        tab: str,
        *,
        dimension: str = "COLUMNS",
        start_index: int = 1,
        end_index: int = 10,
        pixel_size: Optional[int] = None,
    ) -> None:
        self._ensure_tab(tab)

    def add_dropdown(self, tab: str, range_a1: str, options: Sequence[str]) -> None:
        self._ensure_tab(tab)

    def set_tab_color(self, tab: str, color_str: str) -> None:
        self._ensure_tab(tab)
        hex_to_sheets_rgb(color_str)

    def raw_batch_update(
        self, requests: List[Dict[str, Any]], *, target_tab: Optional[str] = None
    ) -> int:
        if target_tab:
            self._ensure_tab(target_tab)
        return len(requests)

    def freeze_panes(
        self, tab: str, *, rows: Optional[int] = None, cols: Optional[int] = None
    ) -> None:
        self._ensure_tab(tab)

    def merge_cells(self, tab: str, range_a1: str) -> None:
        self._ensure_tab(tab)

    def unmerge_cells(self, tab: str, range_a1: str) -> None:
        self._ensure_tab(tab)


def create_charter_royale_fixture() -> InMemorySheetsClient:
    """Create a realistic in-memory mirror of the cleaned cloned Charter Royale workbook."""
    tabs = {
        "Task Layout": [
            [
                "Segments",
                "Dec 2030 Goals",
                "1 year Goal (Dec 2027)",
                "December End Goal",
                "Live Tasks - Regular",
                "Live Tasks - Irregular",
            ],
            [
                "Wealth Maxx",
                "Great Job (CXO/ Partner level/ Business Head in Startup stints)",
                "Great Job trajectory (become Q2 in BCG/ Switch at 50 LPA min)",
                "BCG: Gris RE handover\nBCG: Project change- confirm",
                "BCG: Gris RE handover- wait for Nikhil to revert",
                "Track: Get spicejet refund",
            ],
            [
                "Health Maxx",
                "Great Muscle Mass\n<15% body fat\nNo long term ailment",
                "Great Muscle Mass\n<15% body fat",
                "Cardio & running regular- 5 kms\nStrength training & back stretches",
                "Cardio & running regular\nStrength training & back stretches",
                "Meet Gastroenterologist",
            ],
            [
                "Look Maxx (not related to health)",
                "Great Skin\nHealthy Hair\nGood teeths\nGreat Wardrobe",
                "Great Skin\nHealthy Hair\nGood teeths",
                "Regular Skincare\nRegular Minoxidil & Shampoo",
                "Skincare\nMinoxidil\nBathe\nGet Black Trousers",
                "Decide between toothsi & Clove\nDental Checkup & clean\nSetup the room back",
            ],
            [
                "Good relationships- Friends & Family",
                "6-8 Close friends\nHave great Industry/Peer Prestige",
                "6-8 Close friends\nHave regular contact with family",
                "Call/ interact with Friends & family with Intent regularly",
                "Talk to Chandan bhaiya\nTalk to Shashank and gift him",
                "Plan weekend catchup",
            ],
            [
                "Ubermensch",
                "Travel well - Trips & Treks\nRead a lot- know a lot",
                "Travel well - Trips & Treks (5 trips in 2027)",
                "Make December/January/feb travel plan- include mini trips",
                "Complete Design Course\nPoker",
                "Goa Plan: make minute plans\nBike + Car learning: In Delhi",
            ],
            [
                "General Maintainence",
                "Risk Management: 6 month emergency fund- 30 lakh cash",
                "Risk Management: 6 month emergency fund- 10 lakh cash",
                "Risk Management: 6 month emergency fund- 5 lakh cash by Dec End",
                "Familiarize with medical insurance\nfinalize term insurance",
                "Get Pen drive delivered from airport",
            ],
        ],
        "Money Mgmg + Audit": [
            [],
            ["Credit - Debit"],
            ["", "", "Available Limit"],
            ["IOB account", "47169"],
            ["Available in SBI Account", "430"],
            ["Available in HDFC Account ", "328687"],
            ["Cash", "6210"],
            ["Shrestha", "-25000"],
            ["Home", "-40000"],
            ["Aurum", "-73100", "1900"],
            ["Mariott", "-67429", "531571"],
            ["Sapphiro", "-9477", "190523"],
            ["Amazon Pay", "0", "60000"],
            ["Amex", "0"],
            ["To Reimburse", "0", "", "Apply for Reimbursement "],
            ["House thingy", "67000"],
            [],
            ["Total", "234490", "783994"],
            [],
            ["Investment "],
            ["Invested to", "Amount"],
            ["Mutual Fund", "220000"],
            ["Bond", "30000"],
            ["EPFO", "493165"],
            [],
            ["Net Worth", "977655"],
        ],
        "Therapy": [
            ["No nervousness || Take the leap || Have Master Morality"],
            [
                "Behavioural Tips",
                "Lifestyle Ques",
                "Character Cues",
                "Career Cues",
                "Motivating Lines",
            ],
            [
                "Always Smile; Have a resting happy face",
                "Develop a wide array of knowledge about a lot of things",
                "1. Radical Responsibility: You're responsible for everything",
                "Look for Product/ Startup roles",
                "Action cures anxiety",
            ],
            [],
            [],
            ["Say to yourself"],
            ["waise bhi to maza nahi aa raha hai"],
            ["never quit trying / just give it a try"],
        ],
        "Goa Plan": [
            ["GOA · 31 Dec – 3 Jan · Base: Chalston Beach Resort, Calangute"],
            ["", "DEC 31 · THU", "JAN 1 · FRI", "JAN 2 · SAT", "JAN 3 · SUN"],
            [
                "VIBE",
                "Arrival + New Year's Eve",
                "Lazy beach day up north",
                "Heritage, art + Saturday night",
                "Yacht + goodbye",
            ],
        ],
    }
    formulas = {
        "Money Mgmg + Audit": {
            "C10": "=75000+B10",
            "C11": "=599000+B11",
            "C12": "=200000+B12",
            "C13": "=60000+B13",
            "B18": "=sum(B4:B16)",
            "C18": "=sum(C10:C13)",
            "B24": "=366000+127165",
            "B26": "=B24+B23+B22+B18",
        }
    }
    return InMemorySheetsClient(tabs=tabs, formulas=formulas)
