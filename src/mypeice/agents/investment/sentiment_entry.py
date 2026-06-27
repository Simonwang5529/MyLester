from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.sentiment_models import EntrySignal, PremarketRank, RegimeResult

_OR_BARS = 3          # first 3 bars of 5m data = 15-minute opening range
_VOL_CONFIRM_RATIO = 1.5


class EntryEngine:
    """Layer 5 — Opening Range Breakout + VWAP filter.

    Run 09:30–10:00 ET. Uses first 15 min (3 bars of 5m data) to establish
    the Opening Range. Fires orb_long / orb_short when price breaks out with
    VWAP and volume confirmation. Always signal_only (executed=False).

    _bars_provider is injected in tests to avoid live market calls.
    """

    def __init__(
        self,
        price_service: PriceService | None = None,
        _bars_provider: Callable[[str], list[dict[str, Any]]] | None = None,
    ) -> None:
        self.price_service = price_service or PriceService()
        self._bars_provider = _bars_provider

    def evaluate(
        self,
        ticker: str,
        regime: RegimeResult,
        rank: PremarketRank,
        as_of: str | None = None,
    ) -> EntrySignal:
        today = as_of or datetime.now(timezone.utc).date().isoformat()

        if not regime.trade_allowed:
            return _no_signal(ticker, today, regime.position_size_multiplier)

        bars = self._get_intraday_bars(ticker)
        if len(bars) < _OR_BARS + 1:
            return _no_signal(ticker, today, regime.position_size_multiplier)

        or_high, or_low = _compute_or(bars)
        vwap = _compute_vwap(bars)
        current_bar = bars[-1]
        current_close = float(current_bar["close"])
        vol_ok = _volume_confirms(bars)

        if (current_close > or_high and current_close > vwap
                and rank.direction == "long_setup" and vol_ok):
            signal_type = "orb_long"
        elif (current_close < or_low and current_close < vwap
              and rank.direction == "fade_setup" and vol_ok):
            signal_type = "orb_short"
        else:
            signal_type = "no_signal"

        return EntrySignal(
            ticker=ticker,
            as_of=today,
            signal_type=signal_type,
            entry_price=round(current_close, 4) if signal_type != "no_signal" else None,
            or_high=round(or_high, 4),
            or_low=round(or_low, 4),
            vwap=round(vwap, 4),
            vwap_confirms=(current_close < vwap if signal_type == "orb_short" else current_close > vwap),
            volume_confirms=vol_ok,
            position_size_multiplier=regime.position_size_multiplier,
        )

    def _get_intraday_bars(self, ticker: str) -> list[dict[str, Any]]:
        if self._bars_provider is not None:
            return self._bars_provider(ticker)
        return self._fetch_live_bars(ticker)

    def _fetch_live_bars(self, ticker: str) -> list[dict[str, Any]]:
        try:
            yf = self.price_service._load_yfinance()
            hist = yf.download(
                ticker, period="1d", interval="5m",
                auto_adjust=True, progress=False,
            )
            if hist.empty:
                return []
            rows = []
            for idx, row in hist.iterrows():
                rows.append({
                    "time": idx.strftime("%H:%M"),
                    "open": round(float(row["Open"]), 4),
                    "high": round(float(row["High"]), 4),
                    "low": round(float(row["Low"]), 4),
                    "close": round(float(row["Close"]), 4),
                    "volume": int(row["Volume"]),
                })
            return rows
        except Exception:
            return []


def _compute_or(bars: list[dict[str, Any]]) -> tuple[float, float]:
    or_bars = bars[:_OR_BARS]
    or_high = max(float(b["high"]) for b in or_bars)
    or_low = min(float(b["low"]) for b in or_bars)
    return or_high, or_low


def _compute_vwap(bars: list[dict[str, Any]]) -> float:
    total_pv = sum((b["high"] + b["low"] + b["close"]) / 3 * b["volume"] for b in bars)
    total_v = sum(b["volume"] for b in bars)
    return round(total_pv / total_v, 4) if total_v > 0 else 0.0


def _volume_confirms(bars: list[dict[str, Any]]) -> bool:
    if len(bars) < 2:
        return False
    prior_vols = [int(b["volume"]) for b in bars[:-1]]
    avg_prior = sum(prior_vols) / len(prior_vols)
    last_vol = int(bars[-1]["volume"])
    return last_vol > avg_prior * _VOL_CONFIRM_RATIO


def _no_signal(ticker: str, as_of: str, size_mult: float) -> EntrySignal:
    return EntrySignal(
        ticker=ticker, as_of=as_of, signal_type="no_signal",
        entry_price=None, or_high=None, or_low=None, vwap=None,
        vwap_confirms=False, volume_confirms=False,
        position_size_multiplier=size_mult,
    )
