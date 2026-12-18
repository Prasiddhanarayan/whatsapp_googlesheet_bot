"""Deterministic Python query & math engine (NEVER uses LLM arithmetic)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from src.models import SheetAction
from src.sheets_client import BaseSheetsClient

NUM_CLEAN_RE = re.compile(r"[^\d.\-]")


def parse_number(raw: str) -> Optional[float]:
    """Parse a spreadsheet numeric string like '3,28,687' or '-73100' safely."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.startswith("="):
        return None
    cleaned = NUM_CLEAN_RE.sub("", text)
    if cleaned in ("", "-", ".", "-."):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def format_inr(amount: float) -> str:
    """Format an INR amount cleanly with Indian comma grouping (e.g. Rs 3,28,687)."""
    negative = amount < 0
    val = abs(amount)
    whole = int(round(val))
    s = str(whole)
    if len(s) > 3:
        last3 = s[-3:]
        rest = s[:-3]
        parts = []
        while len(rest) > 2:
            parts.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            parts.append(rest)
        formatted = ",".join(reversed(parts)) + "," + last3
    else:
        formatted = s
    prefix = "-Rs " if negative else "Rs "
    return f"{prefix}{formatted}"


@dataclass
class MoneySnapshot:
    """Exact financial metrics computed deterministically from 'Money Mgmg + Audit'."""

    accounts: List[Tuple[str, float]]
    credit_cards: List[Tuple[str, float, Optional[float]]]
    investments: List[Tuple[str, float]]
    total_liquid_and_cards: float
    total_bank_cash_positive: float
    total_card_dues: float
    total_available_credit_limit: float
    total_investments: float
    net_worth: float


def compute_money_snapshot(sheets: BaseSheetsClient, tab: str = "Money Mgmg + Audit") -> MoneySnapshot:
    """Read 'Money Mgmg + Audit' and compute exact sums in Python."""
    rows = sheets.get_all_values(tab, include_formulas=False)

    accounts: List[Tuple[str, float]] = []
    credit_cards: List[Tuple[str, float, Optional[float]]] = []
    investments: List[Tuple[str, float]] = []

    in_investments = False
    for row in rows:
        label = row[0].strip() if len(row) > 0 else ""
        if not label:
            continue
        low = label.lower()
        if low.startswith("investment"):
            in_investments = True
            continue
        if low in ("credit - debit", "invested to", "total", "net worth"):
            continue

        val_b = parse_number(row[1]) if len(row) > 1 else None
        val_c = parse_number(row[2]) if len(row) > 2 else None
        if val_b is None:
            continue

        if in_investments:
            investments.append((label, val_b))
        else:
            accounts.append((label, val_b))
            if val_c is not None or low in ("aurum", "mariott", "sapphiro", "amazon pay", "amex"):
                credit_cards.append((label, val_b, val_c))

    total_liquid_and_cards = sum(v for _, v in accounts)
    total_bank_cash_positive = sum(v for _, v in accounts if v > 0)
    total_card_dues = sum(abs(v) for _, v, _ in credit_cards if v < 0)
    total_available_credit_limit = sum(c for _, _, c in credit_cards if c is not None)
    total_investments = sum(v for _, v in investments)
    net_worth = total_liquid_and_cards + total_investments

    return MoneySnapshot(
        accounts=accounts,
        credit_cards=credit_cards,
        investments=investments,
        total_liquid_and_cards=total_liquid_and_cards,
        total_bank_cash_positive=total_bank_cash_positive,
        total_card_dues=total_card_dues,
        total_available_credit_limit=total_available_credit_limit,
        total_investments=total_investments,
        net_worth=net_worth,
    )


def query_tasks(
    sheets: BaseSheetsClient,
    *,
    segment_filter: Optional[str] = None,
    tab: str = "Task Layout",
) -> str:
    """Return exact task items from 'Task Layout', optionally filtered by segment or keyword."""
    rows = sheets.get_all_values(tab)
    if len(rows) < 2:
        return "Task Layout is currently empty."

    headers = rows[0]
    filt = (segment_filter or "").strip().lower()
    matched_blocks: List[str] = []

    for row in rows[1:]:
        if not row or not row[0].strip():
            continue
        segment = row[0].strip()
        if filt and filt not in segment.lower() and not any(
            filt in (cell or "").lower() for cell in row[1:]
        ):
            continue

        reg = row[4].strip() if len(row) > 4 else ""
        irreg = row[5].strip() if len(row) > 5 else ""
        dec_goal = row[3].strip() if len(row) > 3 else ""

        lines = [f"*{segment}*"]
        if reg:
            items = [f"  - {line.strip()}" for line in reg.splitlines() if line.strip()]
            lines.append(f"Regular ({len(items)}):\n" + "\n".join(items))
        if irreg:
            items = [f"  - {line.strip()}" for line in irreg.splitlines() if line.strip()]
            lines.append(f"Irregular ({len(items)}):\n" + "\n".join(items))
        if not reg and not irreg and dec_goal:
            lines.append(f"{headers[3] if len(headers) > 3 else 'Goal'}: {dec_goal}")
        matched_blocks.append("\n".join(lines))

    if not matched_blocks:
        return f"No tasks found matching '{segment_filter}' in {tab}."
    return "\n\n".join(matched_blocks)


def query_money(
    sheets: BaseSheetsClient,
    *,
    account_filter: Optional[str] = None,
    tab: str = "Money Mgmg + Audit",
) -> str:
    """Answer financial queries with 100% deterministic Python math."""
    snap = compute_money_snapshot(sheets, tab=tab)
    filt = (account_filter or "").strip().lower()

    if filt and filt not in ("all", "summary", "net worth", "balance", "total"):
        matched_lines: List[str] = []
        for name, val in snap.accounts:
            if filt in name.lower():
                matched_lines.append(f"- {name}: {format_inr(val)}")
        for name, val in snap.investments:
            if filt in name.lower():
                matched_lines.append(f"- {name} (Investment): {format_inr(val)}")
        if "credit" in filt or "card" in filt or "limit" in filt:
            for name, bal, lim in snap.credit_cards:
                lim_str = f" | Avail limit: {format_inr(lim)}" if lim is not None else ""
                matched_lines.append(f"- {name}: {format_inr(bal)}{lim_str}")
            matched_lines.append(
                f"Total Card Dues: {format_inr(snap.total_card_dues)} | "
                f"Total Available Limit: {format_inr(snap.total_available_credit_limit)}"
            )
        if matched_lines:
            return "*Money Mgmg + Audit*\n" + "\n".join(matched_lines)

    return (
        "*Money Mgmg + Audit (Exact Python Math)*\n"
        f"- Liquid & Cards Net Total: {format_inr(snap.total_liquid_and_cards)}\n"
        f"- Positive Accounts/Cash: {format_inr(snap.total_bank_cash_positive)}\n"
        f"- Credit Card Dues: {format_inr(snap.total_card_dues)}\n"
        f"- Available Credit Limit: {format_inr(snap.total_available_credit_limit)}\n"
        f"- Total Investments: {format_inr(snap.total_investments)}\n"
        f"- *Net Worth:* {format_inr(snap.net_worth)}"
    )


def query_generic_tab(
    sheets: BaseSheetsClient,
    *,
    tab: str,
    keyword: Optional[str] = None,
    max_lines: int = 12,
) -> str:
    """Search or summarize any general tab (e.g. Therapy, Goa Plan, or future tabs)."""
    rows = sheets.get_all_values(tab)
    filt = (keyword or "").strip().lower()
    results: List[str] = []

    for r_idx, row in enumerate(rows, start=1):
        non_empty = [c.strip() for c in row if str(c).strip()]
        if not non_empty:
            continue
        joined = " | ".join(non_empty)
        if filt and filt not in joined.lower():
            continue
        results.append(f"Row {r_idx}: {joined[:160]}")
        if len(results) >= max_lines:
            break

    if not results:
        return f"No matching entries found in '{tab}'" + (f" for '{keyword}'." if keyword else ".")
    return f"*{tab}*\n" + "\n".join(results)


def execute_query(action: SheetAction, sheets: BaseSheetsClient) -> str:
    """Dispatch a QUERY SheetAction to the right deterministic reader."""
    scope = (action.query_scope or "").strip().lower()
    tab = (action.target_tab or "").strip()
    filt = action.query_filter

    if scope == "money" or "money" in tab.lower():
        return query_money(sheets, account_filter=filt)
    if scope == "tasks" or tab.lower() == "task layout":
        return query_tasks(sheets, segment_filter=filt)
    if tab and tab in sheets.list_tabs():
        return query_generic_tab(sheets, tab=tab, keyword=filt)
    if scope == "therapy" and "Therapy" in sheets.list_tabs():
        return query_generic_tab(sheets, tab="Therapy", keyword=filt)
    if scope == "goa" and "Goa Plan" in sheets.list_tabs():
        return query_generic_tab(sheets, tab="Goa Plan", keyword=filt)

    # Default helpful combined overview
    return query_tasks(sheets, segment_filter=filt)
