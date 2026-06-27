from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol


ELIGIBLE_STAGES = {"STAGE_1_BASE", "STAGE_2_ADVANCE"}
DEFAULT_STAGE_ARTIFACT = Path("runtime/pool_intelligence/structural_stage_shadow.json")


class PriceRangeProvider(Protocol):
    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        ...


@dataclass(frozen=True)
class SetupMaturityThresholds:
    box_lookback_days: int = 40
    box_hold_days: int = 5
    tight_box_max: float = 0.15
    recent_contraction_days: int = 15
    volume_dryup_ratio: float = 0.85
    near_box_high_low: float = -0.03
    near_box_high_up: float = 0.02
    break_buffer: float = 0.01
    ext_20dma_max: float = 0.12
    ext_50dma_max: float = 0.20
    vcp_window_days: int = 20
    vcp_windows: int = 3
    rs_lookback_days: int = 252
    rs_near_high_ratio: float = 0.95
    rs_improving_range_min: float = 0.50
    rs_improving_slope_min: float = 0.0
    min_daily_bars: int = 60


def compute_setup_maturity(
    ticker: str,
    stage: str,
    rows: list[dict[str, Any]],
    benchmark_rows: list[dict[str, Any]],
    *,
    structure: str | None = None,
    thresholds: SetupMaturityThresholds | None = None,
) -> dict[str, Any]:
    thresholds = thresholds or SetupMaturityThresholds()
    symbol = ticker.upper()
    stage = str(stage or "UNKNOWN")
    clean_rows = _daily_rows(rows)
    clean_benchmark = _daily_rows(benchmark_rows)
    base = {
        "ticker": symbol,
        "stage": stage,
        "observation_only": True,
        "selector_gate_enabled": False,
    }
    if stage not in ELIGIBLE_STAGES or len(clean_rows) < thresholds.min_daily_bars:
        return {
            **base,
            "setup_label": "NOT_SCORED",
            "reasons": ["stage_not_eligible" if stage not in ELIGIBLE_STAGES else "insufficient_daily_bars"],
        }

    darvas = _darvas_box(clean_rows, thresholds)
    extension = _extension(clean_rows, thresholds)
    vcp = _vcp(clean_rows, thresholds)
    rs = _rs(clean_rows, clean_benchmark, thresholds)

    close = clean_rows[-1]["close"]
    below_50dma_and_weak = (
        extension["sma50"] is not None
        and close < float(extension["sma50"])
        and structure != "HH_HL"
    )
    if darvas["box_low_broken"] or below_50dma_and_weak:
        return {
            **base,
            "setup_label": "BROKEN",
            "darvas_box": darvas,
            "extension": extension,
            "vcp": vcp,
            "rs": rs,
            "reasons": ["box_low_broken" if darvas["box_low_broken"] else "below_50dma_structure_weak"],
        }
    if extension["extended"]:
        return {
            **base,
            "setup_label": "EXTENDED",
            "darvas_box": darvas,
            "extension": extension,
            "vcp": vcp,
            "rs": rs,
            "reasons": ["extended_from_20dma_or_50dma"],
        }

    near_box = (
        darvas["box_high_held"]
        and darvas["dist_to_box_high_pct"] is not None
        and thresholds.near_box_high_low <= float(darvas["dist_to_box_high_pct"]) <= thresholds.near_box_high_up
    )
    ready = (
        near_box
        and float(darvas["recent_contraction_range_pct"] or 1.0) <= thresholds.tight_box_max
        and int(vcp["contraction_count"]) >= 2
        and bool(vcp["depth_sequence_ok"])
        and bool(vcp["volume_dryup"])
        and (bool(rs["rs_new_high_52w"]) or bool(rs["rs_near_high"]) or bool(rs["rs_improving_qualified"]))
    )
    if ready:
        return {
            **base,
            "setup_label": "SETUP_READY",
            "darvas_box": darvas,
            "extension": extension,
            "vcp": vcp,
            "rs": rs,
            "reasons": [
                "box_high_held",
                "near_box_high",
                "recent_contraction_tight",
                "vcp_2plus_contractions",
                "volume_dryup",
                "rs_near_or_improving",
                "not_extended",
            ],
        }

    return {
        **base,
        "setup_label": "EARLY",
        "darvas_box": darvas,
        "extension": extension,
        "vcp": vcp,
        "rs": rs,
        "reasons": ["eligible_stage_but_setup_incomplete"],
    }


def build_setup_maturity_snapshot(
    *,
    tickers: list[str],
    price_provider: PriceRangeProvider,
    stage_artifact_path: str | Path = DEFAULT_STAGE_ARTIFACT,
    as_of: str | date | None = None,
    benchmark: str = "QQQ",
    lookback_days: int = 420,
    thresholds: SetupMaturityThresholds | None = None,
) -> dict[str, Any]:
    thresholds = thresholds or SetupMaturityThresholds()
    as_of_date = _parse_date(as_of) if as_of is not None else datetime.now(timezone.utc).date()
    start_date = as_of_date - timedelta(days=lookback_days)
    start = start_date.isoformat()
    end = as_of_date.isoformat()
    stage_payload = _load_stage_payload(stage_artifact_path)
    stage_by_ticker = _stage_by_ticker(stage_payload)
    try:
        benchmark_rows = price_provider.get_price_range(benchmark.upper(), start, end) or []
    except Exception:
        benchmark_rows = []

    setups: list[dict[str, Any]] = []
    for ticker in _ordered_upper(tickers):
        stage_row = stage_by_ticker.get(ticker, {})
        stage = str(stage_row.get("stage") or "UNKNOWN")
        structure = stage_row.get("structure")
        if stage not in ELIGIBLE_STAGES:
            setups.append(
                compute_setup_maturity(
                    ticker,
                    stage,
                    [],
                    benchmark_rows,
                    structure=str(structure) if structure is not None else None,
                    thresholds=thresholds,
                )
            )
            continue
        try:
            rows = price_provider.get_price_range(ticker, start, end) or []
            setups.append(
                compute_setup_maturity(
                    ticker,
                    stage,
                    rows,
                    benchmark_rows,
                    structure=str(structure) if structure is not None else None,
                    thresholds=thresholds,
                )
            )
        except Exception as exc:
            setups.append(_error_payload(ticker, stage, exc))

    return {
        "artifact_name": "setup_maturity_score_shadow",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "as_of": as_of_date.isoformat(),
        "benchmark": benchmark.upper(),
        "stage_artifact_source": str(stage_artifact_path),
        "observation_only": True,
        "selector_gate_enabled": False,
        "participates_in_recommendation": False,
        "setups": setups,
    }


def write_setup_maturity_snapshot(payload: dict[str, Any], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return out


def _darvas_box(rows: list[dict[str, Any]], thresholds: SetupMaturityThresholds) -> dict[str, Any]:
    window = rows[-thresholds.box_lookback_days :]
    close = rows[-1]["close"]
    eligible = window[:-thresholds.box_hold_days] if len(window) > thresholds.box_hold_days else []
    box_high_held = False
    box_high = None
    high_day = None
    if eligible:
        high_row = max(eligible, key=lambda row: row["high"])
        box_high = high_row["high"]
        high_day = high_row["date"].isoformat()
        high_index = rows.index(high_row)
        after_high = rows[high_index + 1 :]
        high_day_close = high_row["close"]
        box_high_held = all(row["close"] <= high_day_close * 1.01 for row in after_high)
    if box_high is None:
        high_row = max(window, key=lambda row: row["high"])
        box_high = high_row["high"]
        high_day = high_row["date"].isoformat()
    box_low = min(row["low"] for row in window)
    recent = rows[-thresholds.recent_contraction_days :]
    recent_high = max(row["high"] for row in recent)
    recent_low = min(row["low"] for row in recent)
    dist = (close / box_high - 1.0) if box_high else None
    width = ((box_high - box_low) / box_high) if box_high else None
    recent_range = ((recent_high - recent_low) / close) if close else None
    return {
        "box_high": round(box_high, 4) if box_high is not None else None,
        "box_low": round(box_low, 4),
        "box_high_date": high_day,
        "box_width_pct": None if width is None else round(width, 6),
        "recent_contraction_range_pct": None if recent_range is None else round(recent_range, 6),
        "dist_to_box_high_pct": None if dist is None else round(dist, 6),
        "box_high_held": box_high_held,
        "box_low_broken": close < box_low * (1 - thresholds.break_buffer),
    }


def _extension(rows: list[dict[str, Any]], thresholds: SetupMaturityThresholds) -> dict[str, Any]:
    close = rows[-1]["close"]
    sma20 = _sma([row["close"] for row in rows[-20:]]) if len(rows) >= 20 else None
    sma50 = _sma([row["close"] for row in rows[-50:]]) if len(rows) >= 50 else None
    dist20 = (close / sma20 - 1.0) if sma20 else None
    dist50 = (close / sma50 - 1.0) if sma50 else None
    extended = (dist20 is not None and dist20 > thresholds.ext_20dma_max) or (
        dist50 is not None and dist50 > thresholds.ext_50dma_max
    )
    return {
        "sma20": None if sma20 is None else round(sma20, 4),
        "sma50": None if sma50 is None else round(sma50, 4),
        "dist_to_20dma_pct": None if dist20 is None else round(dist20, 6),
        "dist_to_50dma_pct": None if dist50 is None else round(dist50, 6),
        "extended": extended,
    }


def _vcp(rows: list[dict[str, Any]], thresholds: SetupMaturityThresholds) -> dict[str, Any]:
    size = thresholds.vcp_window_days
    count = thresholds.vcp_windows
    window = rows[-(size * count) :]
    chunks = [window[idx * size : (idx + 1) * size] for idx in range(count)]
    depths = [_drawdown_depth(chunk) for chunk in chunks if chunk]
    volumes = [_sma([row["volume"] for row in chunk]) for chunk in chunks if chunk]
    contraction_count = sum(1 for prev, curr in zip(depths, depths[1:]) if curr < prev)
    depth_ok = len(depths) == count and all(curr < prev for prev, curr in zip(depths, depths[1:]))
    volume_sequence_dryup = len(volumes) == count and (
        all(curr < prev for prev, curr in zip(volumes, volumes[1:])) or volumes[-1] <= volumes[0] * 0.75
    )
    recent = rows[-thresholds.recent_contraction_days :]
    prior_base = rows[-(size * count) : -thresholds.recent_contraction_days]
    recent_volume = _sma([row["volume"] for row in recent])
    prior_base_volume = _sma([row["volume"] for row in prior_base])
    recent_volume_dryup = prior_base_volume > 0 and recent_volume <= prior_base_volume * thresholds.volume_dryup_ratio
    volume_dryup = recent_volume_dryup
    return {
        "contraction_count": contraction_count,
        "depth_sequence_ok": depth_ok,
        "volume_dryup": volume_dryup,
        "volume_sequence_dryup": volume_sequence_dryup,
        "recent_volume_dryup": recent_volume_dryup,
        "recent_avg_volume": round(recent_volume, 2),
        "prior_base_avg_volume": round(prior_base_volume, 2),
        "depth_sequence_pct": [round(value, 6) for value in depths],
        "recent_contraction_depth_pct": None if not depths else round(depths[-1], 6),
    }


def _rs(
    rows: list[dict[str, Any]],
    benchmark_rows: list[dict[str, Any]],
    thresholds: SetupMaturityThresholds,
) -> dict[str, Any]:
    benchmark_by_date = {row["date"]: row["close"] for row in benchmark_rows}
    values = [
        row["close"] / benchmark_by_date[row["date"]]
        for row in rows
        if row["date"] in benchmark_by_date and benchmark_by_date[row["date"]] > 0
    ]
    if not values:
        return {
            "rs_new_high_52w": False,
            "rs_near_high": False,
            "rs_slope_20d": None,
            "rs_range_position_52w": None,
            "rs_improving_qualified": False,
        }
    lookback = values[-thresholds.rs_lookback_days :]
    high = max(lookback)
    low = min(lookback)
    current = values[-1]
    slope = None
    if len(values) >= 21 and values[-21] != 0:
        slope = current / values[-21] - 1.0
    range_position = 1.0 if high == low else (current - low) / (high - low)
    improving_qualified = (
        slope is not None
        and slope > thresholds.rs_improving_slope_min
        and range_position >= thresholds.rs_improving_range_min
    )
    return {
        "rs_new_high_52w": current >= high,
        "rs_near_high": current >= high * thresholds.rs_near_high_ratio,
        "rs_slope_20d": None if slope is None else round(slope, 6),
        "rs_range_position_52w": round(range_position, 6),
        "rs_improving_qualified": improving_qualified,
    }


def _daily_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in sorted(rows, key=lambda item: str(item.get("date") or item.get("datetime") or "")):
        parsed = _row_date(row)
        close = _safe_float(row.get("close") or row.get("price"))
        if parsed is None or close is None or close <= 0:
            continue
        high = _safe_float(row.get("high")) or close
        low = _safe_float(row.get("low")) or close
        volume = _safe_float(row.get("volume")) or 0.0
        result.append({"date": parsed, "close": close, "high": high, "low": low, "volume": volume})
    return result


def _drawdown_depth(rows: list[dict[str, Any]]) -> float:
    high = max(row["high"] for row in rows)
    low_after_high = min(row["low"] for row in rows)
    return 0.0 if high <= 0 else (high - low_after_high) / high


def _stage_by_ticker(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows = payload.get("stages") if isinstance(payload, dict) else []
    if not isinstance(rows, list):
        return {}
    return {
        str(row.get("ticker") or "").upper(): row
        for row in rows
        if isinstance(row, dict) and row.get("ticker")
    }


def _load_stage_payload(path: str | Path) -> dict[str, Any]:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _error_payload(ticker: str, stage: str, exc: Exception) -> dict[str, Any]:
    return {
        "ticker": ticker.upper(),
        "stage": stage,
        "setup_label": "ERROR",
        "error": f"setup_maturity_error: {exc}",
        "observation_only": True,
        "selector_gate_enabled": False,
    }


def _row_date(row: dict[str, Any]) -> date | None:
    value = row.get("date") or row.get("datetime") or row.get("bar_time")
    if value is None:
        return None
    return _parse_date(str(value))


def _parse_date(value: str | date) -> date:
    if isinstance(value, date):
        return value
    return datetime.fromisoformat(value.replace("Z", "+00:00")).date()


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _sma(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _ordered_upper(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        ticker = str(value or "").upper().strip()
        if ticker and ticker not in seen:
            seen.add(ticker)
            result.append(ticker)
    return result
