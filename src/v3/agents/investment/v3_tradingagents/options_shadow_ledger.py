"""Options shadow observation for the swing lane's BUY fills.

Pure research bookkeeping, zero decision authority: every BUY the swing lane
actually fills (rows in `shadow_paper_trades.jsonl`) gets a parallel "what if
this had been an ATM call" observation, quoted off the real Schwab chain. The
point is evidence — the lane's equity edge is still unproven, and options add
theta + spread on top; before anyone trades a contract this ledger has to show
whether the committee's BUYs even survive that translation.

Honest-accounting rules baked in:
  - entry/exit are mid-to-mid, and the entry bid/ask spread is recorded so the
    mid-to-mid pnl can be discounted by what crossing the spread would cost;
  - the contract is the nearest ATM call expiring >= MIN_DTE_DAYS out, so the
    5d/10d swing hold never rides the 0DTE gamma/theta cliff;
  - the equity side of the same trade is recorded next to it, so every closed
    row is a paired (option_pnl, equity_pnl) sample.

Ledger file (runtime/swing/options_shadow_ledger.json):

    cursor:       last shadow_paper_trades.jsonl timestamp already scanned
    pending_open: ticker -> {equity_fill_price, equity_buy_at}  (chain fetch
                  not yet succeeded; retried daily)
    open:         ticker -> contract snapshot + daily marks
    closed:       [ ...open fields..., exit_mid, exit_reason, closed_at,
                    pnl_pct, equity_pnl_pct ]

`scripts/options_shadow_daily_check.py` is the only writer. It never touches
the lane's own books, queues, or caps.
"""

from __future__ import annotations

import json
import os
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from v3.agents.investment.layer2_data_sources import _flatten_option_map, _option_mid

from .adhoc_shadow_ledger import _read_json, _write_atomic  # noqa: F401  (re-exported for the script)

_REPO_ROOT = Path(__file__).resolve().parents[5]
DEFAULT_LEDGER_PATH = _REPO_ROOT / "runtime" / "swing" / "options_shadow_ledger.json"
DEFAULT_TRADES_LOG = (
    _REPO_ROOT / "runtime" / "shadow_live" / "phase13_v3_tradingagents" / "shadow_paper_trades.jsonl"
)

# The swing eval window is 5d/10d; a contract expiring inside the hold turns the
# observation into a theta-cliff artifact instead of a direction read.
MIN_DTE_DAYS = 21
MAX_DTE_DAYS = 75


def ledger_path() -> Path:
    return Path(os.getenv("MYPEICE_OPTIONS_SHADOW_LEDGER", str(DEFAULT_LEDGER_PATH)))


def trades_log_path() -> Path:
    return Path(os.getenv("MYPEICE_SWING_TRADES_LOG", str(DEFAULT_TRADES_LOG)))


def read_ledger(path: Path | None = None) -> dict[str, Any]:
    payload = _read_json(path or ledger_path())
    if not isinstance(payload, dict):
        return {"cursor": None, "pending_open": {}, "open": {}, "closed": []}
    payload.setdefault("cursor", None)
    payload.setdefault("pending_open", {})
    payload.setdefault("open", {})
    payload.setdefault("closed", [])
    return payload


def scan_trade_events(ledger: dict[str, Any], trade_rows: list[dict[str, Any]]) -> bool:
    """Fold new BUY/SELL fills from the lane's trade log into the ledger.

    First ever run only sets the cursor: history can't be observed
    retroactively (there is no yesterday's option chain to quote), so the
    ledger starts collecting from now, forward.

    Returns True if the ledger changed.
    """
    rows = sorted(
        (r for r in trade_rows if r.get("timestamp") and r.get("ticker")),
        key=lambda r: str(r["timestamp"]),
    )
    # A non-int cursor is either the first run or a ledger written under the
    # old timestamp scheme; both mean "no capturable history", so both restart
    # from the current tail rather than needing migration code.
    if not isinstance(ledger["cursor"], int):
        ledger["cursor"] = len(rows)
        return True

    # Consumed-row count, not a timestamp: two fills in the same second are
    # ordinary here (four such groups in the log already, e.g. 2026-07-09's
    # BEAM SELL alongside an AMD BUY) and a timestamp cursor silently drops
    # every one after the first. Same fix as the v0.2 observer.
    changed = False
    for row in rows[int(ledger["cursor"]):]:
        ts = str(row["timestamp"])
        ledger["cursor"] = int(ledger["cursor"]) + 1
        changed = True
        ticker = str(row["ticker"]).upper()
        side = str(row.get("side") or "").upper()
        if side == "BUY":
            # Adds to an already-observed name keep the original observation.
            if ticker not in ledger["open"] and ticker not in ledger["pending_open"]:
                ledger["pending_open"][ticker] = {
                    "equity_fill_price": row.get("simulated_fill_price"),
                    "equity_buy_at": ts,
                }
        elif side == "SELL":
            if ticker in ledger["pending_open"]:
                # Round-tripped before the observation ever opened: nothing to record.
                del ledger["pending_open"][ticker]
            elif ticker in ledger["open"]:
                ledger["open"][ticker]["pending_exit"] = True
                ledger["open"][ticker]["equity_exit_price"] = row.get("simulated_fill_price")
                ledger["open"][ticker]["equity_exit_reason"] = row.get("exit_reason")
    return changed


def pick_atm_call(
    chain: dict[str, Any],
    *,
    today: date,
) -> dict[str, Any] | None:
    """Nearest-expiration-past-MIN_DTE, nearest-strike-to-spot call snapshot."""
    underlying = _float(chain.get("underlyingPrice"))
    if not underlying or underlying <= 0:
        return None
    min_exp = (today + timedelta(days=MIN_DTE_DAYS)).isoformat()
    calls = [
        row for row in _flatten_option_map(chain.get("callExpDateMap") or {})
        if row["expiration"] >= min_exp
    ]
    if not calls:
        return None
    expiration = min(row["expiration"] for row in calls)
    contract_row = min(
        (row for row in calls if row["expiration"] == expiration),
        key=lambda row: abs(row["strike"] - underlying),
    )
    contract = contract_row["option"]
    mid = _option_mid(contract)
    if mid is None or mid <= 0:
        return None
    bid = _float(contract.get("bid"))
    ask = _float(contract.get("ask"))
    return {
        "option_symbol": contract.get("symbol"),
        "expiration": expiration,
        "strike": contract_row["strike"],
        "entry_underlying": round(underlying, 4),
        "entry_mid": round(mid, 4),
        "entry_bid": bid,
        "entry_ask": ask,
        "entry_spread_pct": round((ask - bid) / mid, 4) if bid is not None and ask is not None else None,
        "entry_iv": _float(contract.get("volatility")),
        "entry_delta": _float(contract.get("delta")),
    }


def quote_mid(quote_row: dict[str, Any]) -> float | None:
    """Mid from a Schwab /quotes row (keys differ from chain contracts)."""
    inner = quote_row.get("quote") if isinstance(quote_row.get("quote"), dict) else quote_row
    mark = _float(inner.get("mark"))
    if mark is not None and mark > 0:
        return mark
    bid = _float(inner.get("bidPrice", inner.get("bid")))
    ask = _float(inner.get("askPrice", inner.get("ask")))
    if bid is not None and ask is not None and bid >= 0 and ask > 0:
        return (bid + ask) / 2
    last = _float(inner.get("lastPrice", inner.get("last")))
    return last if last and last > 0 else None


def close_position(
    ledger: dict[str, Any],
    ticker: str,
    *,
    exit_mid: float,
    exit_reason: str,
    closed_at: str,
) -> None:
    pos = ledger["open"].pop(ticker)
    pos["ticker"] = ticker
    pos["exit_mid"] = round(exit_mid, 4)
    pos["exit_reason"] = exit_reason
    pos["closed_at"] = closed_at
    pos["pnl_pct"] = round(exit_mid / pos["entry_mid"] - 1, 6)
    fill = _float(pos.get("equity_fill_price"))
    equity_exit = _float(pos.get("equity_exit_price"))
    if fill and equity_exit:
        pos["equity_pnl_pct"] = round(equity_exit / fill - 1, 6)
    ledger["closed"].append(pos)


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
