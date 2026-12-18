"""Complete Pydantic schemas for full Google Sheets control (22 tools + multi-step ActionPlan)."""

from __future__ import annotations

from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, model_validator


class IntentType(str, Enum):
    """Complete Google Sheets operation toolkit."""

    # Cell & range data operations
    APPEND_TO_CELL = "APPEND_TO_CELL"
    UPDATE_CELL = "UPDATE_CELL"
    CLEAR_CELL = "CLEAR_CELL"
    WRITE_RANGE = "WRITE_RANGE"
    CLEAR_RANGE = "CLEAR_RANGE"
    REMOVE_ITEM = "REMOVE_ITEM"
    FIND_REPLACE = "FIND_REPLACE"

    # Row operations
    APPEND_ROW = "APPEND_ROW"
    INSERT_ROW = "INSERT_ROW"
    DELETE_ROW = "DELETE_ROW"
    MOVE_ROW = "MOVE_ROW"
    SORT_TAB = "SORT_TAB"

    # Column operations
    ADD_COLUMN = "ADD_COLUMN"
    DELETE_COLUMN = "DELETE_COLUMN"

    # Tab / worksheet operations
    CREATE_TAB = "CREATE_TAB"
    RENAME_TAB = "RENAME_TAB"
    DUPLICATE_TAB = "DUPLICATE_TAB"
    DELETE_TAB = "DELETE_TAB"

    # Formatting & layout operations
    FORMAT_RANGE = "FORMAT_RANGE"
    RESIZE_DIMENSION = "RESIZE_DIMENSION"
    ADD_DROPDOWN = "ADD_DROPDOWN"
    SET_TAB_COLOR = "SET_TAB_COLOR"
    FREEZE_PANES = "FREEZE_PANES"
    MERGE_CELLS = "MERGE_CELLS"
    UNMERGE_CELLS = "UNMERGE_CELLS"
    RAW_BATCH_UPDATE = "RAW_BATCH_UPDATE"

    # System / read operations
    QUERY = "QUERY"
    UNDO_LAST = "UNDO_LAST"
    CLARIFY = "CLARIFY"


class SheetAction(BaseModel):
    """A single typed Google Sheets action."""

    intent: IntentType = Field(
        description="Exact Google Sheets tool to execute."
    )
    target_tab: Optional[str] = Field(
        default=None,
        description="Exact tab title from the live workbook schema (e.g. 'Task Layout', 'Money Mgmg + Audit', 'Sheet206').",
    )
    new_tab_name: Optional[str] = Field(
        default=None,
        description="New worksheet title for CREATE_TAB, RENAME_TAB, or DUPLICATE_TAB.",
    )
    cell_ref: Optional[str] = Field(
        default=None,
        description="Single A1 cell reference (e.g. 'F4', 'B6').",
    )
    range_ref: Optional[str] = Field(
        default=None,
        description="A1 range reference (e.g. 'A1:F1', 'B2:D5') for WRITE_RANGE, CLEAR_RANGE, FORMAT_RANGE, MERGE_CELLS, UNMERGE_CELLS.",
    )
    row_label: Optional[str] = Field(
        default=None,
        description="Human-readable row label / segment name (e.g. 'Ubermensch', 'HDFC Account').",
    )
    col_header: Optional[str] = Field(
        default=None,
        description="Column header name (e.g. 'Live Tasks - Irregular', new header for ADD_COLUMN, target for DELETE_COLUMN/SORT_TAB).",
    )
    row_index: Optional[int] = Field(
        default=None,
        ge=1,
        description="1-based row number for INSERT_ROW, DELETE_ROW, or MOVE_ROW destination.",
    )
    source_row_index: Optional[int] = Field(
        default=None,
        ge=1,
        description="1-based source row number for MOVE_ROW.",
    )
    insert_before_label: Optional[str] = Field(
        default=None,
        description="Row label to insert/move directly ABOVE.",
    )
    insert_after_label: Optional[str] = Field(
        default=None,
        description="Row label to insert/move directly BELOW.",
    )
    content: Optional[str] = Field(
        default=None,
        description="Text item to append/remove, absolute value or formula (e.g. '=SUM(B2:B10)') for UPDATE_CELL, or search string for FIND_REPLACE.",
    )
    replace_with: Optional[str] = Field(
        default=None,
        description="Replacement string for FIND_REPLACE.",
    )
    row_values: Optional[List[str]] = Field(
        default=None,
        description="1D list of values for APPEND_ROW, INSERT_ROW, or header row for CREATE_TAB.",
    )
    grid_values: Optional[List[List[str]]] = Field(
        default=None,
        description="2D list of rows for WRITE_RANGE.",
    )
    numeric_delta: Optional[float] = Field(
        default=None,
        description="Relative numeric adjustment for UPDATE_CELL (e.g. -2500, +5000).",
    )
    allow_formula_overwrite: bool = Field(
        default=False,
        description="Set true ONLY if the user explicitly asks to write or replace a formula.",
    )
    # Formatting & layout fields
    bold: Optional[bool] = Field(default=None, description="Bold text for FORMAT_RANGE.")
    italic: Optional[bool] = Field(default=None, description="Italic text for FORMAT_RANGE.")
    underline: Optional[bool] = Field(default=None, description="Underline text for FORMAT_RANGE.")
    strikethrough: Optional[bool] = Field(default=None, description="Strikethrough text for FORMAT_RANGE.")
    bg_color: Optional[str] = Field(
        default=None,
        description="Hex or named background/tab color like '#1E293B', 'green', 'yellow' for FORMAT_RANGE or SET_TAB_COLOR.",
    )
    fg_color: Optional[str] = Field(
        default=None,
        description="Hex or named text color like '#FFFFFF', 'red' for FORMAT_RANGE.",
    )
    font_size: Optional[int] = Field(default=None, ge=6, le=72, description="Font size for FORMAT_RANGE.")
    font_family: Optional[str] = Field(default=None, description="Font family (e.g. 'Inter', 'Arial', 'Roboto') for FORMAT_RANGE.")
    align: Optional[str] = Field(
        default=None,
        description="Horizontal alignment: 'LEFT', 'CENTER', or 'RIGHT' for FORMAT_RANGE.",
    )
    valign: Optional[str] = Field(
        default=None,
        description="Vertical alignment: 'TOP', 'MIDDLE', or 'BOTTOM' for FORMAT_RANGE.",
    )
    wrap: Optional[bool] = Field(default=None, description="Enable text wrap for FORMAT_RANGE.")
    borders: Optional[bool] = Field(default=None, description="Add solid grid borders around cells in FORMAT_RANGE.")
    border_color: Optional[str] = Field(default=None, description="Border color hex or name for FORMAT_RANGE.")
    number_format: Optional[str] = Field(
        default=None,
        description="Number format pattern or preset: 'CURRENCY_INR', 'PERCENT', 'NUMBER', 'DATE', or custom pattern like '₹#,##0'.",
    )
    dimension: Optional[str] = Field(
        default=None,
        description="'COLUMNS' or 'ROWS' for RESIZE_DIMENSION.",
    )
    start_index: Optional[int] = Field(default=None, ge=1, description="1-based start row/column index for RESIZE_DIMENSION.")
    end_index: Optional[int] = Field(default=None, ge=1, description="1-based inclusive end row/column index for RESIZE_DIMENSION.")
    pixel_size: Optional[int] = Field(default=None, ge=10, le=2000, description="Pixel width/height for RESIZE_DIMENSION (omit for auto-fit).")
    dropdown_values: Optional[List[str]] = Field(
        default=None,
        description="Allowed dropdown options for ADD_DROPDOWN (e.g. ['Not Started', 'In Progress', 'Done']).",
    )
    raw_requests_json: Optional[str] = Field(
        default=None,
        description="JSON string of a list of native Google Sheets API v4 batchUpdate request objects for RAW_BATCH_UPDATE.",
    )
    freeze_rows: Optional[int] = Field(default=None, ge=0, description="Rows to freeze for FREEZE_PANES.")
    freeze_cols: Optional[int] = Field(default=None, ge=0, description="Columns to freeze for FREEZE_PANES.")
    sort_ascending: bool = Field(default=True, description="True for A-Z / low-high, False for descending in SORT_TAB.")
    # Query & clarify fields
    query_scope: Optional[str] = Field(
        default=None,
        description="Deterministic query type: 'tasks', 'money', 'therapy', 'goa', or 'tab_dump'.",
    )
    query_filter: Optional[str] = Field(
        default=None,
        description="Optional segment, account name, keyword, or column filter for QUERY.",
    )
    clarify_question: Optional[str] = Field(
        default=None,
        description="Short 1-sentence clarification question when intent is CLARIFY.",
    )
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    reasoning: Optional[str] = Field(
        default=None,
        description="Brief 1-sentence explanation of why this action was chosen.",
    )

    @model_validator(mode="after")
    def validate_required_fields_for_intent(self) -> "SheetAction":
        """Enforce minimum required parameters per tool."""
        if self.intent == IntentType.APPEND_TO_CELL:
            if not self.target_tab or not self.cell_ref or not self.content:
                raise ValueError("APPEND_TO_CELL requires target_tab, cell_ref, and content.")
        elif self.intent == IntentType.UPDATE_CELL:
            if not self.target_tab or not self.cell_ref:
                raise ValueError("UPDATE_CELL requires target_tab and cell_ref.")
            if self.content is None and self.numeric_delta is None:
                raise ValueError("UPDATE_CELL requires content or numeric_delta.")
        elif self.intent == IntentType.CLEAR_CELL:
            if not self.target_tab or not self.cell_ref:
                raise ValueError("CLEAR_CELL requires target_tab and cell_ref.")
        elif self.intent == IntentType.WRITE_RANGE:
            if not self.target_tab or not (self.range_ref or self.cell_ref) or not self.grid_values:
                raise ValueError("WRITE_RANGE requires target_tab, range_ref/cell_ref, and grid_values.")
        elif self.intent == IntentType.CLEAR_RANGE:
            if not self.target_tab or not (self.range_ref or self.cell_ref):
                raise ValueError("CLEAR_RANGE requires target_tab and range_ref.")
        elif self.intent == IntentType.FIND_REPLACE:
            if not self.content or self.replace_with is None:
                raise ValueError("FIND_REPLACE requires content (find) and replace_with.")
        elif self.intent == IntentType.APPEND_ROW:
            if not self.target_tab or not self.row_values:
                raise ValueError("APPEND_ROW requires target_tab and row_values.")
        elif self.intent == IntentType.INSERT_ROW:
            if not self.target_tab or not self.row_index or not self.row_values:
                raise ValueError("INSERT_ROW requires target_tab, row_index, and row_values.")
        elif self.intent == IntentType.DELETE_ROW:
            if not self.target_tab or not self.row_index:
                raise ValueError("DELETE_ROW requires target_tab and row_index.")
        elif self.intent == IntentType.MOVE_ROW:
            if not self.target_tab or not self.source_row_index or not self.row_index:
                raise ValueError("MOVE_ROW requires target_tab, source_row_index, and row_index.")
        elif self.intent == IntentType.SORT_TAB:
            if not self.target_tab:
                raise ValueError("SORT_TAB requires target_tab.")
        elif self.intent == IntentType.REMOVE_ITEM:
            if not self.target_tab or not self.cell_ref or not self.content:
                raise ValueError("REMOVE_ITEM requires target_tab, cell_ref, and content.")
        elif self.intent == IntentType.CREATE_TAB:
            if not self.new_tab_name:
                raise ValueError("CREATE_TAB requires new_tab_name.")
        elif self.intent == IntentType.RENAME_TAB:
            if not self.target_tab or not self.new_tab_name:
                raise ValueError("RENAME_TAB requires target_tab and new_tab_name.")
        elif self.intent == IntentType.DUPLICATE_TAB:
            if not self.target_tab or not self.new_tab_name:
                raise ValueError("DUPLICATE_TAB requires target_tab and new_tab_name.")
        elif self.intent == IntentType.DELETE_TAB:
            if not self.target_tab:
                raise ValueError("DELETE_TAB requires target_tab.")
        elif self.intent == IntentType.ADD_COLUMN:
            if not self.target_tab or not self.col_header:
                raise ValueError("ADD_COLUMN requires target_tab and col_header.")
        elif self.intent == IntentType.DELETE_COLUMN:
            if not self.target_tab or not self.col_header:
                raise ValueError("DELETE_COLUMN requires target_tab and col_header.")
        elif self.intent == IntentType.FORMAT_RANGE:
            if not self.target_tab or not (self.range_ref or self.cell_ref):
                raise ValueError("FORMAT_RANGE requires target_tab and range_ref/cell_ref.")
        elif self.intent == IntentType.RESIZE_DIMENSION:
            if not self.target_tab:
                raise ValueError("RESIZE_DIMENSION requires target_tab.")
        elif self.intent == IntentType.ADD_DROPDOWN:
            if not self.target_tab or not (self.range_ref or self.cell_ref) or not self.dropdown_values:
                raise ValueError("ADD_DROPDOWN requires target_tab, range_ref, and dropdown_values.")
        elif self.intent == IntentType.SET_TAB_COLOR:
            if not self.target_tab or not self.bg_color:
                raise ValueError("SET_TAB_COLOR requires target_tab and bg_color.")
        elif self.intent == IntentType.RAW_BATCH_UPDATE:
            if not self.raw_requests_json:
                raise ValueError("RAW_BATCH_UPDATE requires raw_requests_json.")
        elif self.intent == IntentType.FREEZE_PANES:
            if not self.target_tab:
                raise ValueError("FREEZE_PANES requires target_tab.")
        elif self.intent in (IntentType.MERGE_CELLS, IntentType.UNMERGE_CELLS):
            if not self.target_tab or not self.range_ref:
                raise ValueError(f"{self.intent.value} requires target_tab and range_ref.")
        elif self.intent == IntentType.CLARIFY:
            if not self.clarify_question:
                self.clarify_question = "Could you clarify what change you'd like to make?"
        return self


class ActionPlan(BaseModel):
    """One or more sequential SheetActions generated from a single user message."""

    actions: List[SheetAction] = Field(
        min_length=1,
        description="Ordered list of 1 or more SheetActions to execute in sequence.",
    )


class AuditLogEntry(BaseModel):
    """A single audit record stored in the '_Bot_Log' tab for rollback & history."""

    log_id: str
    timestamp: str
    action: str
    tab: str
    cell_or_row: str
    previous_value: str
    new_value: str
    original_message: str
    reverted: bool = False
    log_row_number: Optional[int] = None
