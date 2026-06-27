from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol


class PriceRangeProvider(Protocol):
    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        ...


@dataclass(frozen=True)
class StructuralStageThresholds:
    sma_slope_pct_per_week: float = 0.0015
    flat_price_distance_pct: float = 0.06
    rs_slope_pct_per_week: float = 0.003
    tight_base_range_pct: float = 0.08
    wide_base_range_pct: float = 0.15
    rs_new_high_weeks: int = 26


def compute_structural_stage(
    ticker: str,
    ticker_rows: list[dict[str, Any]],
    benchmark_rows: list[dict[str, Any]],
    *,
    benchmark: str = "QQQ",
    thresholds: StructuralStageThresholds | None = None,
) -> dict[str, Any]:
    thresholds = thresholds or StructuralStageThresholds()
    weekly = _weekly_bars(ticker_rows)
    benchmark_weekly = _weekly_bars(benchmark_rows)
    if len(weekly) < 35 or len(benchmark_weekly) < 35:
        return _insufficient_payload(ticker, benchmark, len(weekly), len(benchmark_weekly))

    sma_series = _sma_series([row["close"] for row in weekly], 30)
    sma30w = sma_series[-1]
    prior_sma = sma_series[-6] if len(sma_series) >= 6 else sma_series[0]
    sma_slope = _pct_change(prior_sma, sma30w) / 5
    sma_slope_state = _slope_state(sma_slope, thresholds.sma_slope_pct_per_week)

    last_close = weekly[-1]["close"]
    price_distance = _pct_change(sma30w, last_close)
    price_vs_sma = "ABOVE" if last_close >= sma30w else "BELOW"

    rs_values = _relative_strength_series(weekly, benchmark_weekly)
    rs_slope = 0.0
    rs_new_high = False
    if len(rs_values) >= 6:
        rs_slope = _pct_change(rs_values[-6], rs_values[-1]) / 5
        window = rs_values[-thresholds.rs_new_high_weeks :]
        rs_new_high = bool(window and rs_values[-1] >= max(window))
    rs_state = _rs_state(rs_slope, rs_new_high, thresholds.rs_slope_pct_per_week)

    base_compression_pct = _average_range_pct(weekly[-8:])
    base_compression = _base_compression_label(base_compression_pct, thresholds)
    structure = _structure_label(weekly)
    stage = _classify_stage(
        price_vs_sma=price_vs_sma,
        price_distance=price_distance,
        sma_slope_state=sma_slope_state,
        rs_state=rs_state,
        base_compression=base_compression,
        structure=structure,
        thresholds=thresholds,
    )

    return {
        "ticker": ticker.upper(),
        "stage": stage,
        "benchmark": benchmark.upper(),
        "weekly_bar_count": len(weekly),
        "sma30w": round(sma30w, 4),
        "sma30w_slope_5w_pct_per_week": round(sma_slope, 6),
        "sma30w_slope_state": sma_slope_state,
        "price_vs_sma30w": price_vs_sma,
        "price_distance_to_sma30w_pct": round(price_distance, 6),
        "rs_state": rs_state,
        "rs_slope_5w_pct_per_week": round(rs_slope, 6),
        "rs_new_high_26w": rs_new_high,
        "base_compression": base_compression,
        "base_compression_pct": round(base_compression_pct, 6),
        "structure": structure,
        "confidence_only": True,
        "selector_gate_enabled": False,
    }


def build_structural_stage_snapshot(
    *,
    tickers: list[str],
    price_provider: PriceRangeProvider,
    as_of: str | date | None = None,
    benchmark: str = "QQQ",
    lookback_days: int = 420,
    thresholds: StructuralStageThresholds | None = None,
) -> dict[str, Any]:
    as_of_date = _parse_date(as_of) if as_of is not None else datetime.now(timezone.utc).date()
    start_date = as_of_date - timedelta(days=lookback_days)
    start = start_date.isoformat()
    end = as_of_date.isoformat()
    # Fail-open per fetch: one ticker (or the benchmark) raising must never abort
    # the whole observation-only snapshot. Matches the risk_off_signal contract.
    try:
        benchmark_rows = price_provider.get_price_range(benchmark.upper(), start, end) or []
    except Exception:  # noqa: BLE001 — fail-open; missing benchmark just drops RS
        benchmark_rows = []
    stages: list[dict[str, Any]] = []
    for ticker in _ordered_upper(tickers):
        try:
            rows = price_provider.get_price_range(ticker, start, end) or []
            stages.append(
                compute_structural_stage(
                    ticker,
                    rows,
                    benchmark_rows,
                    benchmark=benchmark,
                    thresholds=thresholds,
                )
            )
        except Exception as exc:  # noqa: BLE001 — fail-open per ticker
            stages.append(_error_payload(ticker, benchmark, exc))

    return {
        "artifact_name": "structural_stage_monitor_shadow",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "as_of": as_of_date.isoformat(),
        "lookback_days": int(lookback_days),
        "benchmark": benchmark.upper(),
        "observation_only": True,
        "selector_gate_enabled": False,
        "stage_namespace": "STRUCTURAL_STAGE_1_TO_4_NOT_WORLD_MODEL_TICKER_STAGE",
        "stages": stages,
    }


def write_structural_stage_snapshot(payload: dict[str, Any], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return out


def _weekly_bars(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[date, list[dict[str, Any]]] = {}
    for row in sorted(rows, key=lambda item: str(item.get("date") or item.get("datetime") or "")):
        parsed = _row_date(row)
        close = _safe_float(row.get("close") or row.get("price"))
        if parsed is None or close is None or close <= 0:
            continue
        week_end = parsed + timedelta(days=(4 - parsed.weekday()))
        enriched = dict(row)
        enriched["close"] = close
        grouped.setdefault(week_end, []).append(enriched)

    weekly: list[dict[str, Any]] = []
    for week_end, week_rows in sorted(grouped.items()):
        closes = [_safe_float(row.get("close")) for row in week_rows]
        highs = [_safe_float(row.get("high")) or _safe_float(row.get("close")) for row in week_rows]
        lows = [_safe_float(row.get("low")) or _safe_float(row.get("close")) for row in week_rows]
        volumes = [_safe_float(row.get("volume")) or 0.0 for row in week_rows]
        clean_closes = [value for value in closes if value is not None]
        clean_highs = [value for value in highs if value is not None]
        clean_lows = [value for value in lows if value is not None]
        if not clean_closes or not clean_highs or not clean_lows:
            continue
        weekly.append(
            {
                "date": week_end,
                "close": clean_closes[-1],
                "high": max(clean_highs),
                "low": min(clean_lows),
                "volume": sum(volumes),
            }
        )
    return weekly


def _sma_series(values: list[float], window: int) -> list[float]:
    return [sum(values[idx - window : idx]) / window for idx in range(window, len(values) + 1)]


def _relative_strength_series(
    weekly: list[dict[str, Any]],
    benchmark_weekly: list[dict[str, Any]],
) -> list[float]:
    benchmark_by_week = {row["date"]: row["close"] for row in benchmark_weekly}
    values: list[float] = []
    for row in weekly:
        benchmark_close = benchmark_by_week.get(row["date"])
        if benchmark_close:
            values.append(row["close"] / benchmark_close)
    return values


def _classify_stage(
    *,
    price_vs_sma: str,
    price_distance: float,
    sma_slope_state: str,
    rs_state: str,
    base_compression: str,
    structure: str,
    thresholds: StructuralStageThresholds,
) -> str:
    rs_positive = rs_state in {"RISING", "RISING_NEW_HIGH"}
    rs_negative = rs_state == "FALLING"
    near_sma = abs(price_distance) <= thresholds.flat_price_distance_pct
    distribution_evidence = (
        structure == "LH_LL"
        or sma_slope_state == "FALLING"
        or (sma_slope_state == "FLAT" and base_compression == "WIDE")
        or (rs_negative and structure != "HH_HL")
    )

    if (
        price_vs_sma == "ABOVE"
        and sma_slope_state == "RISING"
        and structure == "HH_HL"
    ):
        return "STAGE_2_ADVANCE"
    if (
        price_vs_sma == "BELOW"
        and sma_slope_state == "FALLING"
        and rs_negative
        and structure == "LH_LL"
    ):
        return "STAGE_4_DECLINE"
    if price_vs_sma == "ABOVE" and distribution_evidence:
        return "STAGE_3_TOP"
    if (
        sma_slope_state == "FLAT"
        and near_sma
        and base_compression != "WIDE"
        and structure != "LH_LL"
    ):
        return "STAGE_1_BASE"
    if price_vs_sma == "ABOVE" and sma_slope_state == "RISING":
        return "STAGE_2_ADVANCE"
    if price_vs_sma == "BELOW":
        return "STAGE_4_DECLINE"
    return "STAGE_1_BASE"


def _structure_label(weekly: list[dict[str, Any]]) -> str:
    if len(weekly) < 12:
        return "MIXED"
    previous = weekly[-12:-6]
    recent = weekly[-6:]
    recent_high = max(row["high"] for row in recent)
    previous_high = max(row["high"] for row in previous)
    recent_low = min(row["low"] for row in recent)
    previous_low = min(row["low"] for row in previous)
    if recent_high > previous_high and recent_low > previous_low:
        return "HH_HL"
    if recent_high < previous_high and recent_low < previous_low:
        return "LH_LL"
    return "MIXED"


def _average_range_pct(weekly: list[dict[str, Any]]) -> float:
    values = []
    for row in weekly:
        close = row["close"]
        if close:
            values.append((row["high"] - row["low"]) / close)
    return sum(values) / len(values) if values else 0.0


def _base_compression_label(value: float, thresholds: StructuralStageThresholds) -> str:
    if value <= thresholds.tight_base_range_pct:
        return "TIGHT"
    if value >= thresholds.wide_base_range_pct:
        return "WIDE"
    return "NORMAL"


def _rs_state(value: float, new_high: bool, threshold: float) -> str:
    if value >= threshold:
        return "RISING_NEW_HIGH" if new_high else "RISING"
    if value <= -threshold:
        return "FALLING"
    return "FLAT"


def _slope_state(value: float, threshold: float) -> str:
    if value >= threshold:
        return "RISING"
    if value <= -threshold:
        return "FALLING"
    return "FLAT"


def _pct_change(start: float, end: float) -> float:
    if start == 0:
        return 0.0
    return end / start - 1.0


def _insufficient_payload(
    ticker: str,
    benchmark: str,
    weekly_count: int,
    benchmark_weekly_count: int,
) -> dict[str, Any]:
    return {
        "ticker": ticker.upper(),
        "stage": "INSUFFICIENT_DATA",
        "benchmark": benchmark.upper(),
        "weekly_bar_count": weekly_count,
        "benchmark_weekly_bar_count": benchmark_weekly_count,
        "confidence_only": True,
        "selector_gate_enabled": False,
    }


def _error_payload(ticker: str, benchmark: str, exc: Exception) -> dict[str, Any]:
    return {
        "ticker": ticker.upper(),
        "stage": "ERROR",
        "benchmark": benchmark.upper(),
        "error": f"structural_stage_error: {exc}",
        "confidence_only": True,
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
    text = value.replace("Z", "+00:00")
    return datetime.fromisoformat(text).date()


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _ordered_upper(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        ticker = str(value or "").upper().strip()
        if ticker and ticker not in seen:
            seen.add(ticker)
            result.append(ticker)
    return result
