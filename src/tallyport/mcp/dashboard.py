# SPDX-License-Identifier: Apache-2.0
"""The localhost dashboard: a read-only JSON summary and the page that renders it.

Everything comes from the same guarded views the MCP tools use, so hidden account
groups stay hidden here too, and nothing on this surface can write."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Final

from tallyport import __version__
from tallyport.branding import Identity
from tallyport.mcp import data

log = logging.getLogger(__name__)

HTML_DIR: Final = Path(__file__).resolve().parents[3] / "html"


class DashboardError(Exception):
    """The summary can't be built right now (the data needs attention, or is busy).
    The message is plain and safe to show."""


def dashboard_html() -> str:
    """The single-file page; it fetches /api/summary and renders."""
    return (HTML_DIR / "dashboard.html").read_text(encoding="utf-8")


def summary(opener: data.ReaderOpener, *, ident: Identity) -> dict[str, Any]:
    """Accounts, latest balances, recent transactions and connection health."""
    try:
        with data.session(opener, ident=ident) as s:
            accounts = s.query(
                "SELECT account_key, account_nickname, bank, type, subtype,"
                " account_group, included, closed_at"
                " FROM v_accounts ORDER BY account_group, account_nickname"
            )
            balances = s.query(
                "SELECT b.account_key, b.current, b.available, b.currency, b.as_of_date"
                " FROM v_balances_history b"
                " WHERE b.as_of_date = ("
                " SELECT MAX(x.as_of_date) FROM v_balances_history x"
                " WHERE x.account_key = b.account_key)"
            )
            recent = s.query(
                "SELECT date, account_nickname, bank, name, amount, currency,"
                " category_name, pending_transaction_id IS NOT NULL AS pending"
                " FROM v_transactions ORDER BY date DESC, transaction_id DESC LIMIT 25"
            )
            connections = s.query(
                "SELECT connection_id, bank, connection_name, health, error_code,"
                " data_as_of, bank_updated_at, needs_action"
                " FROM v_status WHERE scope = 'bank' ORDER BY connection_name"
            )
            overall = s.query("SELECT health FROM v_status WHERE scope = 'overall'")
            settings = s.settings
            as_of = s.data_as_of
    except data.NeedsAttention as ex:
        raise DashboardError(str(ex)) from None
    latest = {row["account_key"]: row for row in balances}
    return {
        "app": {"name": ident.display_name, "version": __version__},
        "as_of": as_of.isoformat() if as_of else None,
        "ai": {"enabled": settings.enabled, "allow_sql": settings.allow_sql},
        "overall_health": overall[0]["health"] if overall else "unknown",
        "accounts": [
            {
                "key": a["account_key"],
                "nickname": a["account_nickname"],
                "bank": a["bank"],
                "type": a["type"],
                "subtype": a["subtype"],
                "group": a["account_group"],
                "included": bool(a["included"]),
                "closed": a["closed_at"] is not None,
                "balance": latest.get(a["account_key"], {}).get("current"),
                "available": latest.get(a["account_key"], {}).get("available"),
                "currency": latest.get(a["account_key"], {}).get("currency"),
                "balance_as_of": latest.get(a["account_key"], {}).get("as_of_date"),
            }
            for a in accounts
        ],
        "recent": [
            {
                "date": t["date"],
                "account": t["account_nickname"],
                "bank": t["bank"],
                "name": t["name"],
                "amount": t["amount"],
                "currency": t["currency"],
                "category": t["category_name"],
                "pending": bool(t["pending"]),
            }
            for t in recent
        ],
        "connections": [
            {
                "connection_id": c["connection_id"],
                "bank": c["bank"],
                "name": c["connection_name"],
                "health": c["health"],
                "error_code": c["error_code"],
                "data_as_of": c["data_as_of"],
                "bank_updated_at": c["bank_updated_at"],
                "needs_action": bool(c["needs_action"]),
            }
            for c in connections
        ],
    }
