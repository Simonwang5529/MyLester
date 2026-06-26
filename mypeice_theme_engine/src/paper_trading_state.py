from __future__ import annotations
import csv
import typing
from dataclasses import dataclass, fields, asdict
from pathlib import Path
from typing import Any, Type, TypeVar

T = TypeVar("T")


@dataclass
class DailyPaperStateRow:
    date: str
    trading_day_index: int
    target_exposure: float
    cash_weight: float
    risk_state: str
    trigger_reason: str
    paper_nav: float
    paper_peak_nav: float
    paper_drawdown_pct: float
    drawdown_level: str
    orders_blocked: bool
    block_reason: str
    manual_review_required: bool
    exposure_jump_pp: float
    shadow_verdict: str


@dataclass
class DailyPaperOrderRow:
    date: str
    strategy_name: str
    ticker: str
    target_weight: float
    shadow_action: str  # BUY | SELL | HOLD | BLOCKED
    blocked: bool
    block_reason: str


@dataclass
class DailyPaperPnLRow:
    date: str
    trading_day_index: int
    paper_nav: float
    paper_daily_return_pct: float
    paper_total_return_pct: float
    paper_ann_return_pct: float
    realized_max_dd_pct: float
    static_basket_nav: float
    qqq_nav: float
    spy_nav: float
    smh_nav: float
    xlk_nav: float
    daily_hit: bool
    tracking_vs_qqq_pct: float
    tracking_vs_spy_pct: float
    tracking_vs_smh_pct: float
    tracking_vs_xlk_pct: float
    estimated_tc_drag_bps: float


@dataclass
class RiskEventRow:
    date: str
    event_type: str
    severity: str  # INFO | WARNING | BLOCK | STOP
    description: str
    blocked: bool


def write_csv(rows: list[Any], path: Path) -> None:
    """Append rows to CSV. Creates file with header if it does not exist."""
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [f.name for f in fields(rows[0])]
    write_header = not path.exists()
    with path.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        if write_header:
            writer.writeheader()
        for row in rows:
            writer.writerow(asdict(row))


def read_csv_rows(path: Path, row_class: Type[T]) -> list[T]:
    """Read all rows from a CSV into dataclass instances. Returns [] if file missing."""
    if not path.exists():
        return []
    hints = typing.get_type_hints(row_class)
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        result: list[T] = []
        for raw in reader:
            kwargs: dict[str, Any] = {}
            for field_name, field_type in hints.items():
                val = raw.get(field_name, "")
                if field_type is float:
                    kwargs[field_name] = float(val) if val else 0.0
                elif field_type is int:
                    kwargs[field_name] = int(val) if val else 0
                elif field_type is bool:
                    kwargs[field_name] = val.lower() in ("true", "1", "yes")
                else:
                    kwargs[field_name] = val
            result.append(row_class(**kwargs))  # type: ignore[call-arg]
    return result
