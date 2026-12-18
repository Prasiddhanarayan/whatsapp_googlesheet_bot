"""Strict Pydantic schemas for full-control routing of voice/text to Google Sheets actions."""

from __future__ import annotations

from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, model_validator


class IntentType(str, Enum):
    """Supported spreadsheet operations (content + full structural control)."""

    APPEND_TO_CELL = "APPEND_TO_CELL"
    UPDATE_CELL = "UPDATE_CELL"
    CLEAR_CELL = "CLEAR_CELL"
    APPEND_ROW = "APPEND_ROW"
    INSERT_ROW = "INSERT_ROW"
    DELETE_ROW = "DELETE_ROW"
    MOVE_ROW = "MOVE_ROW"
    REMOVE_ITEM = "REMOVE_ITEM"
    CREATE_TAB = "CREATE_TAB"
    RENAME_TAB = "RENAME_TAB"
    DELETE_TAB = "DELETE_TAB"
    ADD_COLUMN = "ADD_COLUMN"
    DELETE_COLUMN = "DELETE_COLUMN"
    QUERY = "QUERY"
    UNDO_LAST = "UNDO_LAST"
    CLARIFY = "CLARIFY"


class SheetAction(BaseModel):
    """Typed action produced by the LLM router and executed by handlers."""

    intent: IntentType = Field(
        description=(
            "Exact spreadsheet operation: APPEND_TO_CELL, UPDATE_CELL, CLEAR_CELL, "
            "APPEND_ROW, INSERT_ROW (insert a new row at a specific position/above/below a row), "
            "DELETE_ROW (delete a row by index or label), MOVE_ROW (reorder an existing row "
            "above/below another row), REMOVE_ITEM (remove one bullet line inside a cell), "
            "CREATE_TAB, RENAME_TAB, ADD_COLUMN, QUERY, UNDO_LAST, or CLARIFY."
        )
    )
    target_tab: Optional[str] = Field(
        default=None,
        description="Exact tab title from the live workbook schema (e.g. 'Task Layout', 'Money Mgmg + Audit', 'Therapy').",
    )
    new_tab_name: Optional[str] = Field(
        default=None,
        description="New worksheet title when intent is CREATE_TAB or RENAME_TAB.",
    )
    cell_ref: Optional[str] = Field(
        default=None,
        description="A1-notation cell reference inside target_tab (e.g. 'F4', 'B6').",
    )
    row_label: Optional[str] = Field(
        default=None,
        description="Human-readable row label / segment name (e.g. 'Ubermensch', 'HDFC Account').",
    )
    col_header: Optional[str] = Field(
        default=None,
        description="Human-readable column header (e.g. 'Live Tasks - Irregular', or new header for ADD_COLUMN).",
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
        description="Row label to insert/move directly ABOVE (e.g. 'Ubermensch').",
    )
    insert_after_label: Optional[str] = Field(
        default=None,
        description="Row label to insert/move directly BELOW (e.g. 'Health Maxx').",
    )
    content: Optional[str] = Field(
        default=None,
        description="Text item to append/remove, or absolute value to write for UPDATE_CELL.",
    )
    row_values: Optional[List[str]] = Field(
        default=None,
        description="Ordered column values for APPEND_ROW, INSERT_ROW, or header row for CREATE_TAB.",
    )
    numeric_delta: Optional[float] = Field(
        default=None,
        description="Relative numeric adjustment for UPDATE_CELL (e.g. -2500, +5000).",
    )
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
    confidence: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description="Router confidence score between 0.0 and 1.0.",
    )
    reasoning: Optional[str] = Field(
        default=None,
        description="Brief 1-sentence explanation of why this tab/cell/operation was chosen.",
    )

    @model_validator(mode="after")
    def validate_required_fields_for_intent(self) -> "SheetAction":
        """Enforce that every intent carries the minimum fields required to run safely."""
        if self.intent == IntentType.APPEND_TO_CELL:
            if not self.target_tab or not self.cell_ref or not self.content:
                raise ValueError(
                    "APPEND_TO_CELL requires target_tab, cell_ref, and content."
                )
        elif self.intent == IntentType.UPDATE_CELL:
            if not self.target_tab or not self.cell_ref:
                raise ValueError("UPDATE_CELL requires target_tab and cell_ref.")
            if self.content is None and self.numeric_delta is None:
                raise ValueError(
                    "UPDATE_CELL requires either content (absolute value) or numeric_delta."
                )
        elif self.intent == IntentType.CLEAR_CELL:
            if not self.target_tab or not self.cell_ref:
                raise ValueError("CLEAR_CELL requires target_tab and cell_ref.")
        elif self.intent == IntentType.APPEND_ROW:
            if not self.target_tab or not self.row_values:
                raise ValueError("APPEND_ROW requires target_tab and row_values.")
        elif self.intent == IntentType.INSERT_ROW:
            if not self.target_tab or not self.row_index or not self.row_values:
                raise ValueError(
                    "INSERT_ROW requires target_tab, row_index, and row_values."
                )
        elif self.intent == IntentType.DELETE_ROW:
            if not self.target_tab or not self.row_index:
                raise ValueError("DELETE_ROW requires target_tab and row_index.")
        elif self.intent == IntentType.MOVE_ROW:
            if not self.target_tab or not self.source_row_index or not self.row_index:
                raise ValueError(
                    "MOVE_ROW requires target_tab, source_row_index, and destination row_index."
                )
        elif self.intent == IntentType.REMOVE_ITEM:
            if not self.target_tab or not self.cell_ref or not self.content:
                raise ValueError(
                    "REMOVE_ITEM requires target_tab, cell_ref, and content to match."
                )
        elif self.intent == IntentType.CREATE_TAB:
            if not self.new_tab_name:
                raise ValueError("CREATE_TAB requires new_tab_name.")
        elif self.intent == IntentType.RENAME_TAB:
            if not self.target_tab or not self.new_tab_name:
                raise ValueError("RENAME_TAB requires target_tab and new_tab_name.")
        elif self.intent == IntentType.DELETE_TAB:
            if not self.target_tab:
                raise ValueError("DELETE_TAB requires target_tab.")
        elif self.intent == IntentType.ADD_COLUMN:
            if not self.target_tab or not self.col_header:
                raise ValueError("ADD_COLUMN requires target_tab and col_header.")
        elif self.intent == IntentType.DELETE_COLUMN:
            if not self.target_tab or not self.col_header:
                raise ValueError("DELETE_COLUMN requires target_tab and col_header.")
        elif self.intent == IntentType.CLARIFY:
            if not self.clarify_question:
                self.clarify_question = (
                    "Could you clarify which tab or update you meant?"
                )
        return self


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
