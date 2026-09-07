"""Risk-off regime signal for the shadow-live opportunity engine.

The signal has two layers:

* long-term risk-off = QQQ below 200DMA. This is the slow bear-market circuit
  breaker.
* short-term risk-off = QQQ below 20DMA while the 3-day tape is down hard. This
  is the intraday engine brake for bad-tape entries.

Fail-open contract: any data/compute failure returns ``risk_off=False`` with an
``error`` set. We would rather not block than wrongly lock the engine out of
trading.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from typing import Any, Callable, Sequence

__all__ = ["compute_risk_off_state", "fetch_index_closes"]

ClosesFetcher = Callable[[str], Sequence[float]]


#: A regime read is one daily series. Anything slower is a stalled socket, and
#: the caller already treats a failure as "regime unknown" and fails closed.
_FETCH_TIMEOUT_SECONDS = 30.0


def fetch_index_closes(symbol: str, *, lookback_days: int = 320) -> list[float]:
    """Fetch recent daily closes for ``symbol`` via yfinance (most recent last)."""
    import yfinance as yf  # type: ignore[import-untyped]

    # 2026-08-13: this call hung with two idle sockets open to Yahoo and took
    # the whole premarket committee with it — the run had no backstop but the
    # scheduler's 90-minute HTTP timeout, so the session was already lost by
    # the time anything said so. yfinance passes `timeout` through to the
    # underlying request; without it a stalled connection waits forever.
    raw = yf.download(
        symbol,
        period=f"{lookback_days}d",
        interval="1d",
        auto_adjust=True,
        progress=False,
        timeout=_FETCH_TIMEOUT_SECONDS,
    )
    if raw is None or raw.empty:
        raise ValueError(f"No price data returned for {symbol}.")
    close = raw["Close"]
    # yfinance may return a single-column DataFrame for one symbol.
    if hasattr(close, "columns"):
        close = close.iloc[:, 0]
    return [float(v) for v in close.dropna().tolist()]


def compute_risk_off_state(
    *,
    cfg: Any,
    as_of: datetime,
    closes: Sequence[float] | None = None,
    fetcher: ClosesFetcher | None = None,
    cache_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Compute the risk-off regime state for ``as_of``.

    ``closes`` (most recent last) short-circuits any network call — used by tests
    and by callers that already hold daily closes. Otherwise ``fetcher`` (default
    yfinance) supplies them.
    """
    symbol = getattr(cfg, "risk_off_index_symbol", "QQQ")
    ma_days = int(getattr(cfg, "risk_off_ma_days", 200))
    confirm_days = max(1, int(getattr(cfg, "risk_off_confirm_days", 1)))
    signal = getattr(cfg, "risk_off_signal", "qqq_200dma")
    computed_at = datetime.now(timezone.utc).isoformat()

    state: dict[str, Any] = {
        "date": as_of.date().isoformat(),
        "risk_off": False,
        "long_term_risk_off": False,
        "short_term_risk_off": False,
        "short_term_warning": False,
        "short_term_risk_state": "RISK_ON",
        "short_term_reasons": [],
        "last_close": None,
        "sma200": None,
        "sma20": None,
        "return_3d": None,
        "confirm_days_met": 0,
        "source": f"{signal}+short_term_tape",
        "symbol": symbol,
        "computed_at": computed_at,
        "error": None,
        "action": "NORMAL",
    }

    try:
        series = list(closes) if closes is not None else list((fetcher or fetch_index_closes)(symbol))
        series = [float(v) for v in series]
        if len(series) < ma_days:
            raise ValueError(f"need >= {ma_days} closes for {symbol}, got {len(series)}")
        sma = mean(series[-ma_days:])
        last_close = series[-1]
        recent = series[-confirm_days:]
        confirm_met = sum(1 for px in recent if px < sma)
        # risk_off only when the most recent `confirm_days` closes are ALL below
        # the sma (hysteresis); reclaiming the line on the last close clears it.
        long_term_risk_off = confirm_met == confirm_days
        short_term = _short_term_risk_state(series, cfg=cfg)
        risk_off = bool(long_term_risk_off or short_term["short_term_risk_off"])
        action = (
            "PAUSE_ENTRIES"
            if long_term_risk_off
            else "REDUCE_ENTRIES"
            if short_term["short_term_risk_off"]
            else "NORMAL"
        )
        state.update(
            risk_off=bool(risk_off),
            long_term_risk_off=bool(long_term_risk_off),
            short_term_risk_off=bool(short_term["short_term_risk_off"]),
            short_term_warning=bool(short_term["short_term_warning"]),
            short_term_risk_state=short_term["short_term_risk_state"],
            short_term_reasons=short_term["short_term_reasons"],
            last_close=float(last_close),
            sma200=float(sma),
            sma20=short_term["sma20"],
            return_3d=short_term["return_3d"],
            confirm_days_met=int(confirm_met),
            action=action,
        )
    except Exception as exc:  # noqa: BLE001 — fail-open by contract
        state["risk_off"] = False
        state["error"] = f"risk_off_signal_error: {exc}"

    if cache_dir is not None:
        _write_cache(cache_dir, state)
    return state


def _short_term_risk_state(series: Sequence[float], *, cfg: Any) -> dict[str, Any]:
    enabled = bool(getattr(cfg, "short_term_risk_off_enabled", True))
    ma_days = max(2, int(getattr(cfg, "short_term_risk_ma_days", 20)))
    return_days = max(1, int(getattr(cfg, "short_term_risk_return_days", 3)))
    drawdown_threshold = float(getattr(cfg, "short_term_risk_drawdown_pct", -0.025))
    result: dict[str, Any] = {
        "short_term_risk_off": False,
        "short_term_warning": False,
        "short_term_risk_state": "RISK_ON",
        "short_term_reasons": [],
        "sma20": None,
        "return_3d": None,
    }
    if not enabled:
        return result
    if len(series) < max(ma_days, return_days + 1):
        return result

    last_close = float(series[-1])
    short_sma = mean(series[-ma_days:])
    prior = float(series[-(return_days + 1)])
    ret = last_close / prior - 1.0 if prior > 0 else 0.0
    reasons: list[str] = []
    if last_close < short_sma:
        reasons.append("qqq_below_20dma")
    if ret <= drawdown_threshold:
        reasons.append("qqq_3d_drawdown")

    short_off = {"qqq_below_20dma", "qqq_3d_drawdown"}.issubset(reasons)
    warning = bool(reasons) and not short_off
    result.update(
        short_term_risk_off=short_off,
        short_term_warning=warning,
        short_term_risk_state="RISK_OFF_SHORT" if short_off else "RISK_WARNING_SHORT" if warning else "RISK_ON",
        short_term_reasons=reasons,
        sma20=float(short_sma),
        return_3d=float(ret),
    )
    return result


def _write_cache(cache_dir: str | Path, state: dict[str, Any]) -> None:
    path = Path(cache_dir) / "risk_off_state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
