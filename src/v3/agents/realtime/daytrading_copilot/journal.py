from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

# Stamped on every ledger row, and printed by the runner at startup.
#
# WHY IT IS HERE AND NOT A NOTE IN A DOC. As of 2026-09-01 the deployed
# selection layer measures REVERSE-harmful -- the setups it picks realise
# -0.142R against -0.065R for the ones it rejects -- and the detector's entry
# timing beats a random minute of the same session by +0.000R. The P&L this
# process produces is therefore evidence about the plumbing (streamer, broker,
# OTO stop, trail, fill capture) and about nothing else. A row that carries the
# status cannot later be read as strategy evidence by someone who did not
# read the docs, including a future session of this assistant.
#
# Changing this string is a research decision, not a code change: it may only
# move to VALIDATED when a preregistered out-of-sample test says so.
STRATEGY_STATUS = "RESEARCH / NOT VALIDATED"


@dataclass(frozen=True)
class PlannedTrade:
    ts: str            # ISO 8601, when the checklist was confirmed
    ticker: str
    setup_label: str
    entry: float
    stop: float
    target: float
    shares: int
    risk_reward: float
    # NBBO at the moment of confirmation -- the reference every fill is judged
    # against. None on rows written before this existed, or when the quote
    # fetch failed; a missing quote must never block logging the trade.
    bid: float | None = None
    ask: float | None = None
    last: float | None = None
    quote_ts: str | None = None
    # Defaulted so every row written from here on carries it and every row
    # written before it existed still loads.
    strategy_status: str = STRATEGY_STATUS


def append_trade(path: str | Path, trade: PlannedTrade) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as f:
        f.write(json.dumps(asdict(trade), sort_keys=True) + "\n")


def load_trades(path: str | Path) -> list[PlannedTrade]:
    p = Path(path)
    if not p.exists():
        return []
    trades = []
    for line in p.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        # Rows predating the field, and any future field, must not break a read
        # of the ledger -- losing the history is a worse failure than ignoring
        # a key.
        trades.append(PlannedTrade(**{k: v for k, v in row.items()
                                      if k in PlannedTrade.__dataclass_fields__}))
    return trades


def match_trade_to_transactions(
    trade: PlannedTrade, transactions: list[Any], *, window_minutes: int = 30
) -> list[Any]:
    """Best-effort display-only match: same ticker, transaction_time within
    window_minutes after the planned trade's timestamp. A failed match never
    affects guardrail numbers -- those always read the transaction feed
    directly (see guardrails.py)."""
    trade_time = datetime.fromisoformat(trade.ts.replace("Z", "+00:00"))
    window_end = trade_time + timedelta(minutes=window_minutes)
    matches = []
    for t in transactions:
        if t.ticker != trade.ticker:
            continue
        t_time = datetime.fromisoformat(t.transaction_time.replace("Z", "+00:00"))
        if trade_time <= t_time <= window_end:
            matches.append(t)
    return matches
