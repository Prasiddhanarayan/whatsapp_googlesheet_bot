"""Weekly Life-OS Digest generator across Task Layout and Money Mgmg + Audit."""

from __future__ import annotations

from datetime import datetime
from typing import List, Tuple
from zoneinfo import ZoneInfo

from src.query_engine import compute_money_snapshot, format_inr
from src.sheets_client import BaseSheetsClient


def build_weekly_digest(
    sheets: BaseSheetsClient,
    *,
    timezone_name: str = "Asia/Kolkata",
) -> str:
    """Compile a crisp WhatsApp weekly summary of open tasks and financial health."""
    today_label = datetime.now(ZoneInfo(timezone_name)).strftime("%d %b %Y")
    lines: List[str] = [f"*Charter Royale Weekly Digest ({today_label})*", ""]

    # 1. Task Layout Summary
    task_rows = sheets.get_all_values("Task Layout")
    total_regular = 0
    total_irregular = 0
    segment_counts: List[Tuple[str, int, int]] = []
    irregular_highlights: List[str] = []

    for row in task_rows[1:]:
        if not row or not row[0].strip():
            continue
        seg = row[0].strip()
        reg_items = [x.strip() for x in (row[4] if len(row) > 4 else "").splitlines() if x.strip()]
        irreg_items = [x.strip() for x in (row[5] if len(row) > 5 else "").splitlines() if x.strip()]
        total_regular += len(reg_items)
        total_irregular += len(irreg_items)
        segment_counts.append((seg, len(reg_items), len(irreg_items)))
        if irreg_items:
            irregular_highlights.append(f"• {seg}: {irreg_items[0]}")

    lines.append(f"*Active Tasks:* {total_regular} regular · {total_irregular} irregular")
    for seg, reg_n, irreg_n in segment_counts:
        short_seg = seg.split("(")[0].strip()
        lines.append(f"  - {short_seg}: {reg_n} reg / {irreg_n} irreg")

    if irregular_highlights:
        lines.append("")
        lines.append("*Top Open Irregular Items:*")
        lines.extend(irregular_highlights[:5])

    # 2. Financial Health Snapshot (deterministic Python math)
    if "Money Mgmg + Audit" in sheets.list_tabs():
        snap = compute_money_snapshot(sheets)
        total_limit = snap.total_card_dues + snap.total_available_credit_limit
        util_pct = (snap.total_card_dues / total_limit * 100.0) if total_limit > 0 else 0.0

        lines.append("")
        lines.append("*Money Snapshot:*")
        lines.append(f"  - Net Worth: *{format_inr(snap.net_worth)}*")
        lines.append(f"  - Liquid + Cards Net: {format_inr(snap.total_liquid_and_cards)}")
        lines.append(f"  - Investments: {format_inr(snap.total_investments)}")
        lines.append(
            f"  - Card Dues: {format_inr(snap.total_card_dues)} "
            f"({util_pct:.1f}% credit utilization)"
        )
        if util_pct >= 30.0:
            lines.append("  - Alert: Credit utilization is above 30% — consider paying down high-usage cards.")

    return "\n".join(lines)
