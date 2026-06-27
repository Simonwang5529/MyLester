from __future__ import annotations

import csv
import json
import math
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from mypeice.agents.investment.relative_strength import RelativeStrengthEngine
from mypeice.agents.investment.sentiment_regime import MarketRegimeAgent
from mypeice.agents.investment.shadow_live.opportunity_state_snapshot import (
    build_opportunity_state_snapshot,
)

REPO_ROOT = Path(__file__).resolve().parents[5]
DEFAULT_LIVE_SELECTOR_ARTIFACT = (
    REPO_ROOT / "runtime" / "shadow_live" / "phase13" / "latest_daily_selector_artifact.json"
)
DEFAULT_SELECTOR_DIR = (
    REPO_ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "20260505_around10_to_20260616_30m_vwap_only_richinputs"
    / "daily_selector_artifacts"
)
DEFAULT_UNIVERSE = REPO_ROOT / "runtime" / "universe" / "current_universe.json"
DEFAULT_THEME_METADATA = REPO_ROOT / "runtime" / "pool_intelligence" / "ai_infra_theme_metadata.json"
DEFAULT_SETUP_MATURITY = REPO_ROOT / "runtime" / "pool_intelligence" / "setup_maturity_shadow.json"
DEFAULT_POOL_DAILY_PRICES = REPO_ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
DEFAULT_REGIME_REPORT = (
    REPO_ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "price_only_pullback_regime_check_v0"
    / "price_only_pullback_regime_check.json"
)
DEFAULT_OUTPUT_DIR = REPO_ROOT / "runtime" / "lester_engine_backtests" / "opportunity_state_snapshot_v0"
_STOP_DISTANCE_ATR_MULTIPLIER = 1.25


def resolve_selector_artifact_path(
    *,
    selector_artifact: str | Path | None = None,
    selector_dir: str | Path | None = None,
) -> Path:
    if selector_artifact:
        return Path(selector_artifact).expanduser().resolve()
    if DEFAULT_LIVE_SELECTOR_ARTIFACT.exists():
        return DEFAULT_LIVE_SELECTOR_ARTIFACT

    selector_root = Path(selector_dir or DEFAULT_SELECTOR_DIR).expanduser().resolve()
    if selector_root.is_file():
        return selector_root
    candidates = sorted(selector_root.glob("daily_selector_*.json"))
    if not candidates:
        raise FileNotFoundError(f"No daily selector artifact found under {selector_root}")
    return candidates[-1]


def load_universe_rows(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return list(payload.get("universe") or [])


def load_theme_metadata(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("tickers") if isinstance(payload, dict) else payload
    if isinstance(rows, dict):
        return {
            str(ticker).upper(): dict(meta)
            for ticker, meta in rows.items()
            if isinstance(meta, dict)
        }
    out: dict[str, dict[str, Any]] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").upper()
        if ticker:
            out[ticker] = row
    return out


def load_setup_maturity(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    setups = payload.get("setups") if isinstance(payload, dict) else None
    out: dict[str, dict[str, Any]] = {}
    for row in setups or []:
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").upper()
        if ticker:
            out[ticker] = row
    return out


def load_market_regime_with_as_of(path: Path, as_of: str) -> tuple[str | None, str | None]:
    """Resolve the market regime for ``as_of``, degrading gracefully: if the
    regime report lags the snapshot date, return the most recent regime on or
    before ``as_of`` (last known) together with the date it came from, so the
    caller can flag staleness instead of showing 'unknown'."""
    if not path.exists():
        return None, None
    payload = json.loads(path.read_text(encoding="utf-8"))
    target = str(as_of)[:10]
    best: tuple[str, str] | None = None
    for row in payload.get("daily_counts") or []:
        if not isinstance(row, dict):
            continue
        day = str(row.get("as_of") or "")[:10]
        regime = row.get("regime")
        if not day or not regime or day > target:
            continue
        if best is None or day > best[1]:
            best = (str(regime), day)
    return best if best is not None else (None, None)


def load_market_regime_for_as_of(path: Path, as_of: str) -> str | None:
    return load_market_regime_with_as_of(path, as_of)[0]


def _current_et_date() -> str:
    return datetime.now(ZoneInfo("America/New_York")).date().isoformat()


def resolve_market_regime_for_snapshot(path: Path, as_of: str) -> dict[str, Any]:
    target = str(as_of)[:10]
    regime, regime_as_of = load_market_regime_with_as_of(path, target)
    stale = bool(regime_as_of and regime_as_of[:10] != target)

    if target == _current_et_date() and (not regime or stale):
        try:
            live = MarketRegimeAgent().run(as_of=target)
            live_regime = str(live.market_regime or "").strip()
            if live_regime and live_regime.lower() != "unknown":
                return {
                    "regime": live_regime,
                    "regime_as_of": str(live.as_of or target)[:10],
                    "regime_is_stale": False,
                    "regime_source": "MarketRegimeAgent.live_today",
                    "regime_is_live_fallback": True,
                }
        except Exception:
            pass

    return {
        "regime": regime,
        "regime_as_of": regime_as_of,
        "regime_is_stale": stale,
        "regime_source": "price_only_pullback_regime_report" if regime else None,
        "regime_is_live_fallback": False,
    }


def load_pool_extension_features(
    path: Path,
    *,
    universe_rows: list[dict[str, Any]],
    as_of: str,
) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    tickers = {
        str(row.get("ticker") or "").upper()
        for row in universe_rows
        if row.get("ticker")
    }
    panel_rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            ticker = str(row.get("ticker") or "").upper()
            day = str(row.get("date") or "")
            if ticker not in tickers | {"QQQ"} or not day or day > as_of[:10]:
                continue
            panel_rows.append(row)
    panel = _build_panel(panel_rows)
    benchmark_as_of = _latest_available_as_of(panel.get("QQQ") or [], as_of)
    rs_by_ticker = _relative_strength_rows(panel, tickers=tickers, as_of=benchmark_as_of)
    out: dict[str, dict[str, Any]] = {}
    for ticker in sorted(tickers):
        history = panel.get(ticker) or []
        features = _panel_formula_features(
            history,
            rs_row=rs_by_ticker.get(ticker),
        )
        if features:
            out[ticker] = {
                **features,
                "extension_feature_source": "panel_fallback",
            }
    return out


def relative_to_repo(path: Path) -> str:
    resolved = path.expanduser().resolve()
    return str(resolved.relative_to(REPO_ROOT) if resolved.is_relative_to(REPO_ROOT) else resolved)


def build_snapshot_report(
    *,
    selector_artifact: str | Path | None = None,
    selector_dir: str | Path | None = None,
    universe: str | Path | None = None,
    theme_metadata: str | Path | None = None,
    setup_maturity: str | Path | None = None,
    pool_daily_prices: str | Path | None = None,
    regime_report: str | Path | None = None,
) -> dict[str, Any]:
    selector_path = resolve_selector_artifact_path(
        selector_artifact=selector_artifact,
        selector_dir=selector_dir,
    )
    universe_path = Path(universe or DEFAULT_UNIVERSE).expanduser().resolve()
    theme_path = Path(theme_metadata or DEFAULT_THEME_METADATA).expanduser().resolve()
    setup_maturity_path = Path(setup_maturity or DEFAULT_SETUP_MATURITY).expanduser().resolve()
    pool_daily_prices_path = Path(pool_daily_prices or DEFAULT_POOL_DAILY_PRICES).expanduser().resolve()
    regime_report_path = Path(regime_report or DEFAULT_REGIME_REPORT).expanduser().resolve()

    selector_payload = json.loads(selector_path.read_text(encoding="utf-8"))
    as_of = str(selector_payload.get("as_of") or selector_path.stem[-10:])
    regime_resolution = resolve_market_regime_for_snapshot(regime_report_path, as_of)
    regime = regime_resolution["regime"]
    universe_rows = load_universe_rows(universe_path)
    report = build_opportunity_state_snapshot(
        as_of=as_of,
        selector_rows=list(selector_payload.get("rows") or []),
        universe_rows=universe_rows,
        theme_metadata_by_ticker=load_theme_metadata(theme_path),
        setup_maturity_by_ticker=load_setup_maturity(setup_maturity_path),
        market_regime=regime,
        extension_features_by_ticker=load_pool_extension_features(
            pool_daily_prices_path,
            universe_rows=universe_rows,
            as_of=as_of,
        ),
    )
    report["regime_as_of"] = regime_resolution["regime_as_of"]
    report["regime_is_stale"] = regime_resolution["regime_is_stale"]
    report["regime_source"] = regime_resolution["regime_source"]
    report["regime_is_live_fallback"] = regime_resolution["regime_is_live_fallback"]
    report["generated_at"] = datetime.now(timezone.utc).isoformat()
    report["sources"] = {
        "selector_artifact": relative_to_repo(selector_path),
        "universe": relative_to_repo(universe_path),
        "theme_metadata": relative_to_repo(theme_path) if theme_path.exists() else None,
        "setup_maturity": relative_to_repo(setup_maturity_path) if setup_maturity_path.exists() else None,
        "pool_daily_prices": relative_to_repo(pool_daily_prices_path) if pool_daily_prices_path.exists() else None,
        "regime_report": relative_to_repo(regime_report_path) if regime_report_path.exists() else None,
    }
    return report


def write_snapshot_report(
    report: dict[str, Any],
    *,
    output_dir: str | Path = DEFAULT_OUTPUT_DIR,
) -> dict[str, Path]:
    out_dir = Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    as_of = str(report.get("as_of") or "unknown")
    payload = json.dumps(report, indent=1)
    json_path = out_dir / f"opportunity_state_snapshot_{as_of}.json"
    latest_json = out_dir / "opportunity_state_snapshot_latest.json"
    md_path = out_dir / f"opportunity_state_snapshot_{as_of}.md"
    latest_md = out_dir / "opportunity_state_snapshot_latest.md"

    json_path.write_text(payload, encoding="utf-8")
    latest_json.write_text(payload, encoding="utf-8")

    from mypeice.agents.investment.shadow_live.opportunity_state_snapshot import (
        render_opportunity_state_snapshot_markdown,
    )

    markdown = render_opportunity_state_snapshot_markdown(report)
    md_path.write_text(markdown, encoding="utf-8")
    latest_md.write_text(markdown, encoding="utf-8")
    return {
        "json_path": json_path,
        "latest_json": latest_json,
        "markdown_path": md_path,
        "latest_markdown": latest_md,
    }


def _panel_formula_features(
    history: list[dict[str, Any]],
    *,
    rs_row: dict[str, Any] | None,
) -> dict[str, Any]:
    ordered = sorted(history, key=lambda row: str(row.get("date") or ""))
    clean_history = [
        row for row in ordered
        if _float_or_none(row.get("close")) is not None
    ]
    closes = [_float_or_none(row.get("close")) for row in clean_history]
    if len(clean_history) < 5 or not closes or closes[-1] is None or closes[-1] <= 0:
        return {}
    last_close = closes[-1]
    trend_window = 50 if len(clean_history) >= 50 else len(clean_history)
    sma50 = _rolling_mean(closes, trend_window)
    if sma50 is None or sma50 <= 0:
        return {}
    stretch_50dma = (last_close / sma50) - 1.0
    return_window = 20 if len(clean_history) > 20 else len(clean_history) - 1
    return_20d = _lookback_return(closes, return_window)
    atr_window = 14 if len(clean_history) > 14 else len(clean_history) - 1
    atr_pct_14d = _atr_pct(clean_history, atr_window)
    adv20 = _avg_dollar_volume(clean_history, 20)
    liquidity_score = _liquidity_score(adv20)
    near_high = _rolling_max(clean_history, "high", 252)
    event_quality = 50.0
    rotation_alignment = 50.0
    extension_score = _clamp_0_100(_scale_0_100(stretch_50dma, low=0.05, high=0.30))
    runup_penalty = 18.0 if (return_20d or 0.0) >= 0.30 else 12.0 if (return_20d or 0.0) >= 0.20 else 0.0
    stop_distance_pct = round((atr_pct_14d or 0.0) * _STOP_DISTANCE_ATR_MULTIPLIER, 6) if atr_pct_14d is not None else None
    fallback_stop = round(last_close * (1.0 - stop_distance_pct), 6) if stop_distance_pct is not None else None
    momentum = (
        round(_clamp_0_100(50.0 + (return_20d or 0.0) * 120.0), 2)
        if return_20d is not None else None
    )
    rs_score = _float_or_none((rs_row or {}).get("rs_score"))
    above_20dma = last_close > sma20 if (sma20 := _rolling_mean(closes, min(20, len(clean_history)))) else None
    above_50dma = last_close > sma50 if sma50 else None
    return {
        "rs_score": rs_score,
        "momentum": momentum,
        "liquidity_score": liquidity_score,
        "liquidity": liquidity_score,
        "event_quality": event_quality,
        "rotation_alignment": rotation_alignment,
        "extension_score": round(extension_score, 4),
        "extension_penalty": runup_penalty,
        "chasing_penalty_bucket": "none",
        "stop_distance_pct": stop_distance_pct,
        "entry_price_fallback": round(last_close, 6),
        "stop_price_fallback": fallback_stop,
        "price_vs_52w_high": round(last_close / near_high, 6) if near_high and near_high > 0 else None,
        "above_20dma": above_20dma,
        "above_50dma": above_50dma,
        "extension_feature_window_days": trend_window,
    }


def _relative_strength_rows(
    panel: dict[str, list[dict[str, Any]]],
    *,
    tickers: set[str],
    as_of: str | None,
) -> dict[str, dict[str, Any]]:
    if not as_of or "QQQ" not in panel:
        return {}
    price_service = _PanelPriceService(panel, as_of=as_of)
    engine = RelativeStrengthEngine(price_service, benchmark="QQQ")
    result = engine.analyze(sorted(tickers), include_5d=False, include_21d=True, as_of=as_of)
    return {
        str(row.get("ticker") or "").upper(): row
        for row in result.get("tickers", [])
        if row.get("ticker")
    }


class _PanelPriceService:
    def __init__(self, panel: dict[str, list[dict[str, Any]]], *, as_of: str) -> None:
        self.panel = panel
        self.as_of = as_of

    def get_current_prices(self, tickers: list[str]) -> dict[str, dict[str, Any]]:
        return {
            ticker.upper(): self.get_current_price(ticker)
            for ticker in tickers
        }

    def get_current_price(self, ticker: str) -> dict[str, Any]:
        series = self.panel.get(str(ticker).upper()) or []
        idx = _date_index_on_or_before(series, self.as_of)
        if idx is None:
            return {}
        row = series[idx]
        close = _float_or_none(row.get("close"))
        if close is None or close <= 0:
            return {}
        prev_close = None
        for prev_idx in range(idx - 1, -1, -1):
            prev_close = _float_or_none(series[prev_idx].get("close"))
            if prev_close is not None and prev_close > 0:
                break
        change_pct = (
            (close - prev_close) / prev_close * 100.0
            if prev_close is not None and prev_close > 0 else 0.0
        )
        return {
            "ticker": str(ticker).upper(),
            "price": close,
            "change_pct": round(change_pct, 4),
            "high": row.get("high"),
            "low": row.get("low"),
            "volume": row.get("volume"),
        }

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        return [
            row for row in (self.panel.get(str(ticker).upper()) or [])
            if start_date <= str(row.get("date") or "") <= end_date
        ]


def _build_panel(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    panel: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        day = str(row.get("date") or "")
        if not ticker or not day:
            continue
        panel.setdefault(ticker, []).append(
            {
                "ticker": ticker,
                "date": day,
                "open": _float_or_none(row.get("open")),
                "high": _float_or_none(row.get("high")),
                "low": _float_or_none(row.get("low")),
                "close": _float_or_none(row.get("close")),
                "volume": _float_or_none(row.get("volume")),
            }
        )
    for series in panel.values():
        series.sort(key=lambda item: str(item.get("date") or ""))
    return panel


def _latest_available_as_of(series: list[dict[str, Any]], requested_as_of: str) -> str | None:
    eligible = [
        str(row.get("date") or "")
        for row in series
        if str(row.get("date") or "") <= requested_as_of[:10]
        and _float_or_none(row.get("close")) is not None
    ]
    return eligible[-1] if eligible else None


def _date_index_on_or_before(series: list[dict[str, Any]], as_of: str) -> int | None:
    best_idx = None
    for idx, row in enumerate(series):
        day = str(row.get("date") or "")
        if day and day <= as_of:
            best_idx = idx
        elif day > as_of:
            break
    return best_idx


def _rolling_mean(values: list[float | None], window: int) -> float | None:
    if len(values) < window:
        return None
    window_values = values[-window:]
    if any(value is None for value in window_values):
        return None
    clean = [value for value in window_values if value is not None]
    return sum(clean) / len(clean) if clean else None


def _lookback_return(closes: list[float | None], periods: int) -> float | None:
    if len(closes) <= periods:
        return None
    start = closes[-(periods + 1)]
    end = closes[-1]
    if start is None or end is None or start <= 0:
        return None
    return (end / start) - 1.0


def _rolling_max(history: list[dict[str, Any]], field: str, days: int) -> float | None:
    values = [_float_or_none(row.get(field)) for row in history[-days:]]
    clean = [value for value in values if value is not None]
    return max(clean) if clean else None


def _avg_dollar_volume(history: list[dict[str, Any]], days: int) -> float | None:
    values = []
    for row in history[-days:]:
        close = _float_or_none(row.get("close"))
        volume = _float_or_none(row.get("volume"))
        if close is not None and volume is not None:
            values.append(close * volume)
    if len(values) < min(days, len(history)):
        return None
    return statistics.fmean(values) if values else None


def _atr_pct(history: list[dict[str, Any]], days: int) -> float | None:
    if days <= 0 or len(history) < days + 1:
        return None
    recent = history[-(days + 1):]
    true_ranges: list[float] = []
    prev_close = _float_or_none(recent[0].get("close"))
    for row in recent[1:]:
        high = _float_or_none(row.get("high"))
        low = _float_or_none(row.get("low"))
        close = _float_or_none(row.get("close"))
        if high is None or low is None or close is None or close <= 0:
            continue
        candidates = [high - low]
        if prev_close is not None:
            candidates.extend([abs(high - prev_close), abs(low - prev_close)])
        true_ranges.append(max(candidates))
        prev_close = close
    if len(true_ranges) < days or prev_close is None or prev_close <= 0:
        return None
    return statistics.fmean(true_ranges) / prev_close


def _liquidity_score(avg_dollar_volume: float | None) -> float | None:
    if avg_dollar_volume is None:
        return None
    if avg_dollar_volume >= 100_000_000:
        return 90.0
    if avg_dollar_volume >= 25_000_000:
        return 75.0
    if avg_dollar_volume >= 5_000_000:
        return 55.0
    return 25.0


def _scale_0_100(value: float | None, *, low: float, high: float) -> float:
    if value is None or high <= low:
        return 0.0
    return ((value - low) / (high - low)) * 100.0


def _clamp_0_100(value: float) -> float:
    return max(0.0, min(100.0, value))


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed
