"""Layout-aware & full structural action handlers, _Bot_Log undo rollback, and clarification store."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Dict, Optional, Protocol

from src.models import IntentType, SheetAction
from src.query_engine import execute_query, format_inr, parse_number
from src.sheets_client import BaseSheetsClient, FormulaProtectedError, index_to_col_letter


@dataclass
class PendingClarification:
    """Short-lived session context when the bot asks a clarifying question."""

    original_message: str
    clarify_question: str
    created_at: float

    def to_prompt_context(self) -> str:
        return (
            f"Previous user message: {self.original_message!r}\n"
            f"Bot asked: {self.clarify_question!r}"
        )


class ClarificationStore:
    """In-memory per-sender pending clarification store with automatic TTL expiration."""

    def __init__(self, ttl_seconds: int = 300) -> None:
        self.ttl_seconds = ttl_seconds
        self._store: Dict[str, PendingClarification] = {}

    def set(self, sender: str, original_message: str, clarify_question: str) -> None:
        self._store[sender] = PendingClarification(
            original_message=original_message,
            clarify_question=clarify_question,
            created_at=time.time(),
        )

    def pop_active(self, sender: str) -> Optional[PendingClarification]:
        item = self._store.pop(sender, None)
        if item is None:
            return None
        if (time.time() - item.created_at) > self.ttl_seconds:
            return None
        return item

    def peek_active(self, sender: str) -> Optional[PendingClarification]:
        item = self._store.get(sender)
        if item is None:
            return None
        if (time.time() - item.created_at) > self.ttl_seconds:
            self._store.pop(sender, None)
            return None
        return item


class RouterProtocol(Protocol):
    """Protocol for any router (GeminiRouter or a test stub)."""

    def route(
        self,
        user_message: str,
        sheets: BaseSheetsClient,
        *,
        pending_context: Optional[str] = None,
    ) -> SheetAction:
        ...


def _format_number_for_sheet(val: float) -> str:
    """Format whole numbers without trailing .0 so Google Sheets stores clean integers."""
    if float(val).is_integer():
        return str(int(val))
    return f"{val:.2f}"


def _why_line(action: SheetAction) -> str:
    return f"\nWhy: {action.reasoning}" if action.reasoning else ""


def handle_append_to_cell(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Append a newline-separated item into a multi-line cell (e.g. Task Layout!F4)."""
    tab = action.target_tab or ""
    cell_ref = (action.cell_ref or "").upper()
    item = (action.content or "").strip()

    prev = sheets.get_cell_value(tab, cell_ref)
    existing_lines = [line.strip() for line in prev.splitlines() if line.strip()]
    if any(line.lower() == item.lower() for line in existing_lines):
        return f"Already present in {tab}!{cell_ref}: '{item}'."

    new_val = f"{prev.rstrip()}\n{item}" if prev.strip() else item
    sheets.set_cell_value(
        tab,
        cell_ref,
        new_val,
        allow_formula_overwrite=bool(action.allow_formula_overwrite),
    )

    log = sheets.log_action(
        action=IntentType.APPEND_TO_CELL.value,
        tab=tab,
        cell_or_row=cell_ref,
        previous_value=prev,
        new_value=new_val,
        original_message=original_message,
    )
    where = (
        f"{action.row_label} -> {action.col_header}"
        if (action.row_label and action.col_header)
        else f"{tab}!{cell_ref}"
    )
    return (
        f"Added to *{where}* ({tab}!{cell_ref}):\n• {item}"
        f"{_why_line(action)}\n[{log.log_id} · Reply UNDO to revert]"
    )


def handle_update_cell(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Set or adjust a single cell (with Formula Guard and deterministic delta math)."""
    tab = action.target_tab or ""
    cell_ref = (action.cell_ref or "").upper()

    prev = sheets.get_cell_value(tab, cell_ref)
    if action.numeric_delta is not None:
        current_num = parse_number(prev)
        if current_num is None:
            current_num = 0.0
        updated_num = current_num + action.numeric_delta
        new_val = _format_number_for_sheet(updated_num)
        summary_change = f"{format_inr(current_num)} -> {format_inr(updated_num)}"
    else:
        new_val = str(action.content or "").strip()
        summary_change = f"{prev or '(empty)'} -> {new_val}"

    sheets.set_cell_value(
        tab,
        cell_ref,
        new_val,
        allow_formula_overwrite=bool(action.allow_formula_overwrite),
    )
    log = sheets.log_action(
        action=IntentType.UPDATE_CELL.value,
        tab=tab,
        cell_or_row=cell_ref,
        previous_value=prev,
        new_value=new_val,
        original_message=original_message,
    )
    label = action.row_label or f"{tab}!{cell_ref}"
    return (
        f"Updated *{label}* ({tab}!{cell_ref}): {summary_change}"
        f"{_why_line(action)}\n[{log.log_id} · Reply UNDO to revert]"
    )


def handle_clear_cell(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Clear a cell cleanly while recording its previous value for Undo."""
    tab = action.target_tab or ""
    cell_ref = (action.cell_ref or "").upper()
    prev = sheets.get_cell_value(tab, cell_ref)
    sheets.set_cell_value(tab, cell_ref, "")
    log = sheets.log_action(
        action=IntentType.CLEAR_CELL.value,
        tab=tab,
        cell_or_row=cell_ref,
        previous_value=prev,
        new_value="",
        original_message=original_message,
    )
    return (
        f"Cleared *{tab}!{cell_ref}*"
        f"{_why_line(action)}\n[{log.log_id} · Reply UNDO to restore]"
    )


def handle_append_row(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Append a new row to a list/table tab and record row index for rollback."""
    tab = action.target_tab or ""
    values = action.row_values or []
    row_num = sheets.append_row(tab, values)
    joined = " | ".join(str(v) for v in values if str(v).strip())

    log = sheets.log_action(
        action=IntentType.APPEND_ROW.value,
        tab=tab,
        cell_or_row=f"ROW:{row_num}",
        previous_value="",
        new_value=joined,
        original_message=original_message,
    )
    return (
        f"Added row {row_num} in *{tab}*: {joined}"
        f"{_why_line(action)}\n[{log.log_id} · Reply UNDO to revert]"
    )


def handle_insert_row(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Insert a brand-new row at an exact 1-based position (shifting existing rows down)."""
    tab = action.target_tab or ""
    row_idx = int(action.row_index or 1)
    values = action.row_values or []
    sheets.insert_row(tab, row_idx, values)
    joined = " | ".join(str(v) for v in values if str(v).strip())

    log = sheets.log_action(
        action=IntentType.INSERT_ROW.value,
        tab=tab,
        cell_or_row=f"ROW:{row_idx}",
        previous_value="",
        new_value=joined,
        original_message=original_message,
    )
    return (
        f"Inserted row {row_idx} in *{tab}*: {joined}"
        f"{_why_line(action)}\n[{log.log_id} · Reply UNDO to revert]"
    )


def handle_delete_row(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Delete an entire row while saving its full JSON snapshot so Undo restores it cleanly."""
    tab = action.target_tab or ""
    row_idx = int(action.row_index or 1)
    if row_idx == 1 and tab.lower() == "task layout":
        return "Blocked for safety: refused to delete the header row (Row 1) of Task Layout."

    prev_values = sheets.get_row_values(tab, row_idx)
    preview = " | ".join(v for v in prev_values[:3] if v.strip()) or f"Row {row_idx}"
    sheets.delete_row(tab, row_idx)

    log = sheets.log_action(
        action=IntentType.DELETE_ROW.value,
        tab=tab,
        cell_or_row=f"ROW:{row_idx}",
        previous_value=json.dumps(prev_values),
        new_value="",
        original_message=original_message,
    )
    return (
        f"Deleted row {row_idx} from *{tab}* ({preview})"
        f"{_why_line(action)}\n[{log.log_id} · Reply UNDO to restore]"
    )


def handle_move_row(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Reorder an existing row from source_row_index to row_index."""
    tab = action.target_tab or ""
    src = int(action.source_row_index or 1)
    dest = int(action.row_index or 1)
    if src == dest:
        return f"Row {src} in *{tab}* is already in that position."

    row_vals = sheets.get_row_values(tab, src)
    label = (row_vals[0].strip() if row_vals else "") or action.row_label or f"Row {src}"
    sheets.move_row(tab, src, dest)

    log = sheets.log_action(
        action=IntentType.MOVE_ROW.value,
        tab=tab,
        cell_or_row=f"MOVE:{src}->{dest}",
        previous_value=str(src),
        new_value=str(dest),
        original_message=original_message,
    )
    return (
        f"Moved *{label}* in *{tab}* from Row {src} to Row {dest}"
        f"{_why_line(action)}\n[{log.log_id} · Reply UNDO to revert]"
    )


def handle_create_tab(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Create a new worksheet tab (optionally with header row)."""
    title = (action.new_tab_name or "").strip()
    headers = action.row_values or None
    sheets.create_tab(title, headers=headers)
    header_desc = f" with columns: {', '.join(headers)}" if headers else ""

    log = sheets.log_action(
        action=IntentType.CREATE_TAB.value,
        tab=title,
        cell_or_row=f"TAB:{title}",
        previous_value="",
        new_value=", ".join(headers) if headers else "",
        original_message=original_message,
    )
    return (
        f"Created new tab *{title}*{header_desc}"
        f"{_why_line(action)}\n[{log.log_id} · Reply UNDO to revert]"
    )


def handle_rename_tab(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Rename an existing tab."""
    old_title = (action.target_tab or "").strip()
    new_title = (action.new_tab_name or "").strip()
    sheets.rename_tab(old_title, new_title)

    log = sheets.log_action(
        action=IntentType.RENAME_TAB.value,
        tab=new_title,
        cell_or_row=f"TAB:{new_title}",
        previous_value=old_title,
        new_value=new_title,
        original_message=original_message,
    )
    return (
        f"Renamed tab *{old_title}* -> *{new_title}*"
        f"{_why_line(action)}\n[{log.log_id} · Reply UNDO to revert]"
    )


def handle_delete_tab(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Delete a worksheet tab while snapshotting its contents to _Bot_Log for Undo."""
    title = (action.target_tab or "").strip()
    if title == "_Bot_Log":
        return "Blocked for safety: cannot delete the internal _Bot_Log audit tab."

    existing_rows = sheets.get_all_values(title)
    # Trim trailing empty rows to keep _Bot_Log snapshot compact
    non_empty_rows = [r for r in existing_rows if any(str(c).strip() for c in r)]
    snapshot = json.dumps(non_empty_rows[:100])
    sheets.delete_tab(title)

    log = sheets.log_action(
        action=IntentType.DELETE_TAB.value,
        tab=title,
        cell_or_row=f"TAB:{title}",
        previous_value=snapshot,
        new_value="",
        original_message=original_message,
    )
    return (
        f"Deleted tab *{title}*"
        f"{_why_line(action)}\n[{log.log_id} · Reply UNDO to restore]"
    )


def handle_add_column(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Add a new column header to Row 1 of a tab."""
    tab = (action.target_tab or "").strip()
    header = (action.col_header or "").strip()
    col_idx = sheets.add_column(tab, header)
    col_letter = index_to_col_letter(col_idx)

    log = sheets.log_action(
        action=IntentType.ADD_COLUMN.value,
        tab=tab,
        cell_or_row=f"COL:{col_idx}",
        previous_value="",
        new_value=header,
        original_message=original_message,
    )
    return (
        f"Added column *{header}* ({tab}!{col_letter}1)"
        f"{_why_line(action)}\n[{log.log_id} · Reply UNDO to revert]"
    )


def handle_delete_column(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Delete a column matched by its Row 1 header."""
    tab = (action.target_tab or "").strip()
    target_header = (action.col_header or "").strip().lower()
    rows = sheets.get_all_values(tab)
    if not rows:
        return f"Tab '{tab}' is empty."
    col_idx = None
    actual_header = ""
    for idx, h in enumerate(rows[0], start=1):
        if h.strip().lower() == target_header or target_header in h.strip().lower():
            col_idx = idx
            actual_header = h.strip()
            break
    if col_idx is None:
        return f"Couldn't find column '{action.col_header}' in *{tab}*."

    col_letter = index_to_col_letter(col_idx)
    sheets.delete_column(tab, col_idx)
    log = sheets.log_action(
        action=IntentType.DELETE_COLUMN.value,
        tab=tab,
        cell_or_row=f"COL:{col_idx}",
        previous_value=actual_header,
        new_value="",
        original_message=original_message,
    )
    return (
        f"Deleted column *{actual_header}* ({tab}!{col_letter})"
        f"{_why_line(action)}\n[{log.log_id}]"
    )


def handle_write_range(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Write a 2D table/grid of values starting at range_ref or cell_ref."""
    tab = (action.target_tab or "").strip()
    target_range = (action.range_ref or action.cell_ref or "A1").upper()
    grid = action.grid_values or []
    sheets.write_range(tab, target_range, grid)
    log = sheets.log_action(
        action=IntentType.WRITE_RANGE.value,
        tab=tab,
        cell_or_row=target_range,
        previous_value="",
        new_value=f"{len(grid)} rows",
        original_message=original_message,
    )
    return (
        f"Wrote {len(grid)} rows to *{tab}!{target_range}*"
        f"{_why_line(action)}\n[{log.log_id}]"
    )


def handle_clear_range(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Clear all values inside an A1 range."""
    tab = (action.target_tab or "").strip()
    target_range = (action.range_ref or action.cell_ref or "").upper()
    sheets.clear_range(tab, target_range)
    log = sheets.log_action(
        action=IntentType.CLEAR_RANGE.value,
        tab=tab,
        cell_or_row=target_range,
        previous_value="",
        new_value="(cleared)",
        original_message=original_message,
    )
    return (
        f"Cleared range *{tab}!{target_range}*"
        f"{_why_line(action)}\n[{log.log_id}]"
    )


def handle_find_replace(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Find and replace text across a tab or the entire workbook."""
    tab = (action.target_tab or "").strip() or None
    find_text = action.content or ""
    replace_text = action.replace_with or ""
    count = sheets.find_and_replace(tab, find_text, replace_text)
    scope = f"*{tab}*" if tab else "all tabs"
    log = sheets.log_action(
        action=IntentType.FIND_REPLACE.value,
        tab=tab or "ALL",
        cell_or_row="FIND_REPLACE",
        previous_value=find_text,
        new_value=replace_text,
        original_message=original_message,
    )
    return (
        f"Replaced '{find_text}' -> '{replace_text}' in {scope} ({count} occurrences)"
        f"{_why_line(action)}\n[{log.log_id}]"
    )


def handle_duplicate_tab(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Clone an existing worksheet tab into a new tab."""
    src_tab = (action.target_tab or "").strip()
    new_title = (action.new_tab_name or "").strip()
    sheets.duplicate_tab(src_tab, new_title)
    log = sheets.log_action(
        action=IntentType.DUPLICATE_TAB.value,
        tab=new_title,
        cell_or_row=f"TAB:{new_title}",
        previous_value=src_tab,
        new_value=new_title,
        original_message=original_message,
    )
    return (
        f"Duplicated tab *{src_tab}* -> *{new_title}*"
        f"{_why_line(action)}\n[{log.log_id} · Reply UNDO to revert]"
    )


def handle_sort_tab(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Sort a tab by column header or Column A."""
    tab = (action.target_tab or "").strip()
    rows = sheets.get_all_values(tab)
    col_idx = 1
    col_name = "Column A"
    if rows and action.col_header:
        needle = action.col_header.strip().lower()
        for idx, h in enumerate(rows[0], start=1):
            if h.strip() and (needle == h.strip().lower() or needle in h.strip().lower()):
                col_idx = idx
                col_name = h.strip()
                break
    sheets.sort_tab(tab, col_idx, ascending=action.sort_ascending, has_header=True)
    direction = "A->Z" if action.sort_ascending else "Z->A"
    return f"Sorted *{tab}* by *{col_name}* ({direction}).{_why_line(action)}"


def handle_format_range(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Apply rich formatting (bold, italic, underline, strikethrough, colors, borders, number format, etc.)."""
    tab = (action.target_tab or "").strip()
    target_range = (action.range_ref or action.cell_ref or "A1").upper()
    sheets.format_range(
        tab,
        target_range,
        bold=action.bold,
        italic=action.italic,
        underline=action.underline,
        strikethrough=action.strikethrough,
        bg_color=action.bg_color,
        fg_color=action.fg_color,
        font_size=action.font_size,
        font_family=action.font_family,
        align=action.align,
        valign=action.valign,
        wrap=action.wrap,
        borders=action.borders,
        border_color=action.border_color,
        number_format=action.number_format,
    )
    return f"Formatted *{tab}!{target_range}*.{_why_line(action)}"


def handle_resize_dimension(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Auto-fit or set explicit width/height on columns or rows."""
    tab = (action.target_tab or "").strip()
    dim = (action.dimension or "COLUMNS").upper()
    start = action.start_index or 1
    end = action.end_index or max(start, 10)
    sheets.resize_dimension(
        tab,
        dimension=dim,
        start_index=start,
        end_index=end,
        pixel_size=action.pixel_size,
    )
    mode = f"{action.pixel_size}px" if action.pixel_size else "auto-fit"
    return f"Resized {dim.lower()} {start}..{end} on *{tab}* ({mode}).{_why_line(action)}"


def handle_add_dropdown(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Add a dropdown data validation rule to an A1 range."""
    tab = (action.target_tab or "").strip()
    target_range = (action.range_ref or action.cell_ref or "A2:A50").upper()
    opts = action.dropdown_values or []
    sheets.add_dropdown(tab, target_range, opts)
    return (
        f"Added dropdown ({', '.join(opts)}) on *{tab}!{target_range}*.{_why_line(action)}"
    )


def handle_set_tab_color(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Set the color strip of a worksheet tab."""
    tab = (action.target_tab or "").strip()
    color = action.bg_color or "green"
    sheets.set_tab_color(tab, color)
    return f"Updated tab color of *{tab}* to {color}.{_why_line(action)}"


def handle_raw_batch_update(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Execute arbitrary Google Sheets API v4 batchUpdate requests."""
    raw_text = (action.raw_requests_json or "").strip()
    parsed = json.loads(raw_text)
    if isinstance(parsed, dict):
        requests = parsed.get("requests", [parsed])
    elif isinstance(parsed, list):
        requests = parsed
    else:
        raise ValueError("raw_requests_json must be a JSON list of batchUpdate request dicts.")
    count = sheets.raw_batch_update(requests, target_tab=action.target_tab)
    return f"Applied {count} custom Google Sheets API update(s).{_why_line(action)}"


def handle_freeze_panes(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Freeze rows and/or columns on a tab."""
    tab = (action.target_tab or "").strip()
    sheets.freeze_panes(tab, rows=action.freeze_rows, cols=action.freeze_cols)
    return (
        f"Updated freeze panes on *{tab}* "
        f"(rows={action.freeze_rows if action.freeze_rows is not None else 'unchanged'}, "
        f"cols={action.freeze_cols if action.freeze_cols is not None else 'unchanged'}).{_why_line(action)}"
    )


def handle_merge_unmerge(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Merge or unmerge an A1 range."""
    tab = (action.target_tab or "").strip()
    target_range = (action.range_ref or "").upper()
    if action.intent == IntentType.MERGE_CELLS:
        sheets.merge_cells(tab, target_range)
        return f"Merged *{tab}!{target_range}*.{_why_line(action)}"
    sheets.unmerge_cells(tab, target_range)
    return f"Unmerged *{tab}!{target_range}*.{_why_line(action)}"


def handle_remove_item(
    action: SheetAction, sheets: BaseSheetsClient, original_message: str
) -> str:
    """Remove a matching bullet line from a multi-line cell while preserving other lines."""
    tab = action.target_tab or ""
    cell_ref = (action.cell_ref or "").upper()
    needle = (action.content or "").strip().lower()

    prev = sheets.get_cell_value(tab, cell_ref)
    lines = [line for line in prev.splitlines() if line.strip()]
    kept = []
    removed = []
    for line in lines:
        if needle in line.lower() and not removed:
            removed.append(line.strip())
        else:
            kept.append(line)

    if not removed:
        return f"Couldn't find '{action.content}' in {tab}!{cell_ref}."

    new_val = "\n".join(kept)
    sheets.set_cell_value(
        tab,
        cell_ref,
        new_val,
        allow_formula_overwrite=bool(action.allow_formula_overwrite),
    )
    log = sheets.log_action(
        action=IntentType.REMOVE_ITEM.value,
        tab=tab,
        cell_or_row=cell_ref,
        previous_value=prev,
        new_value=new_val,
        original_message=original_message,
    )
    return (
        f"Removed from *{tab}!{cell_ref}*: '{removed[0]}'"
        f"{_why_line(action)}\n[{log.log_id} · Reply UNDO to restore]"
    )


def handle_undo_last(sheets: BaseSheetsClient) -> str:
    """Revert the most recent non-reverted edit (cell OR structural) recorded in '_Bot_Log'."""
    entry = sheets.get_last_active_log()
    if entry is None:
        return "Nothing to undo — no active bot edits found in _Bot_Log."

    if entry.action in (IntentType.APPEND_ROW.value, IntentType.INSERT_ROW.value) and entry.cell_or_row.startswith("ROW:"):
        row_num = int(entry.cell_or_row.split(":", 1)[1])
        sheets.delete_row(entry.tab, row_num)
        reverted_desc = f"deleted row {row_num} in {entry.tab} ({entry.new_value})"
    elif entry.action == IntentType.DELETE_ROW.value and entry.cell_or_row.startswith("ROW:"):
        row_num = int(entry.cell_or_row.split(":", 1)[1])
        restored_vals = json.loads(entry.previous_value) if entry.previous_value else [""]
        sheets.insert_row(entry.tab, row_num, restored_vals)
        reverted_desc = f"restored deleted row {row_num} in {entry.tab}"
    elif entry.action == IntentType.MOVE_ROW.value and entry.cell_or_row.startswith("MOVE:"):
        parts = entry.cell_or_row.split(":", 1)[1].split("->")
        orig_src, moved_dest = int(parts[0]), int(parts[1])
        sheets.move_row(entry.tab, moved_dest, orig_src)
        reverted_desc = f"moved row back from Row {moved_dest} to Row {orig_src} in {entry.tab}"
    elif entry.action in (IntentType.CREATE_TAB.value, IntentType.DUPLICATE_TAB.value):
        sheets.delete_tab(entry.tab)
        reverted_desc = f"deleted newly created tab '{entry.tab}'"
    elif entry.action == IntentType.RENAME_TAB.value:
        sheets.rename_tab(entry.tab, entry.previous_value)
        reverted_desc = f"renamed tab '{entry.tab}' back to '{entry.previous_value}'"
    elif entry.action == IntentType.DELETE_TAB.value:
        saved_rows = json.loads(entry.previous_value) if entry.previous_value else []
        headers = saved_rows[0] if saved_rows else None
        sheets.create_tab(entry.tab, headers=headers)
        for row in saved_rows[1:]:
            sheets.append_row(entry.tab, row)
        reverted_desc = f"restored deleted tab '{entry.tab}' ({len(saved_rows)} rows)"
    elif entry.action == IntentType.ADD_COLUMN.value and entry.cell_or_row.startswith("COL:"):
        col_idx = int(entry.cell_or_row.split(":", 1)[1])
        sheets.delete_column(entry.tab, col_idx)
        reverted_desc = f"removed column {index_to_col_letter(col_idx)} from {entry.tab}"
    else:
        sheets.set_cell_value(
            entry.tab,
            entry.cell_or_row,
            entry.previous_value,
            allow_formula_overwrite=False,
        )
        reverted_desc = f"restored {entry.tab}!{entry.cell_or_row}"

    if entry.log_row_number is not None:
        sheets.mark_log_reverted(entry.log_row_number)

    return f"Undid {entry.log_id}: {reverted_desc}."


class BotOrchestrator:
    """End-to-end message processor tying together clarification memory, router, and handlers."""

    def __init__(
        self,
        *,
        sheets: BaseSheetsClient,
        router: RouterProtocol,
        clarifications: Optional[ClarificationStore] = None,
    ) -> None:
        self.sheets = sheets
        self.router = router
        self.clarifications = clarifications or ClarificationStore()

    def handle_message(self, sender: str, message_text: str) -> str:
        """Process a single incoming text/transcript and return the reply."""
        text = (message_text or "").strip()
        if not text:
            return "I received an empty message. Speak or type what you'd like to update or ask!"

        pending = self.clarifications.pop_active(sender)
        pending_ctx = pending.to_prompt_context() if pending else None
        effective_original = (
            f"{pending.original_message} -> {text}" if pending else text
        )

        if hasattr(self.router, "route_plan"):
            actions = self.router.route_plan(text, self.sheets, pending_context=pending_ctx)
        else:
            actions = [self.router.route(text, self.sheets, pending_context=pending_ctx)]

        replies = []
        for action in actions:
            replies.append(
                self.execute_action(
                    sender=sender,
                    action=action,
                    original_message=effective_original,
                )
            )
        return "\n\n".join(replies)

    def execute_action(
        self, *, sender: str, action: SheetAction, original_message: str
    ) -> str:
        """Execute a validated SheetAction safely against Google Sheets."""
        try:
            if action.intent == IntentType.APPEND_TO_CELL:
                return handle_append_to_cell(action, self.sheets, original_message)
            if action.intent == IntentType.UPDATE_CELL:
                return handle_update_cell(action, self.sheets, original_message)
            if action.intent == IntentType.CLEAR_CELL:
                return handle_clear_cell(action, self.sheets, original_message)
            if action.intent == IntentType.WRITE_RANGE:
                return handle_write_range(action, self.sheets, original_message)
            if action.intent == IntentType.CLEAR_RANGE:
                return handle_clear_range(action, self.sheets, original_message)
            if action.intent == IntentType.FIND_REPLACE:
                return handle_find_replace(action, self.sheets, original_message)
            if action.intent == IntentType.APPEND_ROW:
                return handle_append_row(action, self.sheets, original_message)
            if action.intent == IntentType.INSERT_ROW:
                return handle_insert_row(action, self.sheets, original_message)
            if action.intent == IntentType.DELETE_ROW:
                return handle_delete_row(action, self.sheets, original_message)
            if action.intent == IntentType.MOVE_ROW:
                return handle_move_row(action, self.sheets, original_message)
            if action.intent == IntentType.SORT_TAB:
                return handle_sort_tab(action, self.sheets, original_message)
            if action.intent == IntentType.CREATE_TAB:
                return handle_create_tab(action, self.sheets, original_message)
            if action.intent == IntentType.RENAME_TAB:
                return handle_rename_tab(action, self.sheets, original_message)
            if action.intent == IntentType.DUPLICATE_TAB:
                return handle_duplicate_tab(action, self.sheets, original_message)
            if action.intent == IntentType.DELETE_TAB:
                return handle_delete_tab(action, self.sheets, original_message)
            if action.intent == IntentType.ADD_COLUMN:
                return handle_add_column(action, self.sheets, original_message)
            if action.intent == IntentType.DELETE_COLUMN:
                return handle_delete_column(action, self.sheets, original_message)
            if action.intent == IntentType.FORMAT_RANGE:
                return handle_format_range(action, self.sheets, original_message)
            if action.intent == IntentType.RESIZE_DIMENSION:
                return handle_resize_dimension(action, self.sheets, original_message)
            if action.intent == IntentType.ADD_DROPDOWN:
                return handle_add_dropdown(action, self.sheets, original_message)
            if action.intent == IntentType.SET_TAB_COLOR:
                return handle_set_tab_color(action, self.sheets, original_message)
            if action.intent == IntentType.RAW_BATCH_UPDATE:
                return handle_raw_batch_update(action, self.sheets, original_message)
            if action.intent == IntentType.FREEZE_PANES:
                return handle_freeze_panes(action, self.sheets, original_message)
            if action.intent in (IntentType.MERGE_CELLS, IntentType.UNMERGE_CELLS):
                return handle_merge_unmerge(action, self.sheets, original_message)
            if action.intent == IntentType.REMOVE_ITEM:
                return handle_remove_item(action, self.sheets, original_message)
            if action.intent == IntentType.UNDO_LAST:
                return handle_undo_last(self.sheets)
            if action.intent == IntentType.QUERY:
                return execute_query(action, self.sheets)
            if action.intent == IntentType.CLARIFY:
                question = (
                    action.clarify_question
                    or "Could you clarify what change you'd like me to make?"
                )
                self.clarifications.set(sender, original_message, question)
                return question
        except FormulaProtectedError as exc:
            return f"Blocked for safety: {exc}"
        except (KeyError, ValueError, IndexError) as exc:
            return f"Sheet operation could not be completed: {exc}"

        return "Unsupported action requested."
