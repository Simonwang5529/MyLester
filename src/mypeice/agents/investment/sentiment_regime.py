from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.sentiment_models import RegimeResult

_QQQ = "QQQ"
_SPY = "SPY"
_VIX_TICKER = "^VIX"


class MarketRegimeAgent:
    """Layer 1 — determines whether intraday trading is allowed.

    Run at 08:00 ET. Fetches QQQ (200d history for 50/200DMA), SPY
    (change_pct), and VIX. Pure scoring logic lives in _score_regime().
    """

    def __init__(self, price_service: PriceService | None = None) -> None:
        self.price_service = price_service or PriceService()

    def run(self, as_of: str | None = None) -> RegimeResult:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        macro = self._fetch_macro_data()
        score, regime, reason = _score_regime(macro)
        vix = macro.get("vix")
        size_mult = 0.5 if (vix is not None and vix > 28) else 1.0
        return RegimeResult(
            as_of=today,
            market_regime=regime,
            trade_allowed=(score >= 40),
            regime_score=score,
            vix=vix,
            qqq_vs_50dma_pct=macro.get("qqq_vs_50dma_pct"),
            qqq_vs_200dma_pct=macro.get("qqq_vs_200dma_pct"),
            position_size_multiplier=size_mult,
            reason=reason,
        )

    def _fetch_macro_data(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        result["vix"] = self._fetch_vix()

        today_str = date.today().isoformat()
        start_str = (date.today() - timedelta(days=310)).isoformat()
        try:
            rows = self.price_service.get_price_range(_QQQ, start_str, today_str)
            if rows and len(rows) >= 2:
                closes = [float(r["close"]) for r in rows]
                last = closes[-1]
                if len(closes) >= 50:
                    ma50 = sum(closes[-50:]) / 50
                    result["qqq_above_50dma"] = last > ma50
                    result["qqq_vs_50dma_pct"] = round(last / ma50 - 1, 4)
                if len(closes) >= 200:
                    ma200 = sum(closes[-200:]) / 200
                    result["qqq_above_200dma"] = last > ma200
                    result["qqq_vs_200dma_pct"] = round(last / ma200 - 1, 4)
        except Exception:
            pass

        try:
            spy = self.price_service.get_current_price(_SPY)
            result["spy_change_pct"] = spy.get("change_pct") or 0.0
        except Exception:
            result["spy_change_pct"] = 0.0

        return result

    def _fetch_vix(self) -> float | None:
        try:
            yf = self.price_service._load_yfinance()
            hist = yf.download(
                _VIX_TICKER, period="3d", interval="1d",
                auto_adjust=True, progress=False,
            )
            if not hist.empty:
                closes = hist["Close"].dropna()
                if not closes.empty:
                    return round(float(closes.iloc[-1]), 2)
        except Exception:
            pass
        return None


def _score_regime(data: dict[str, Any]) -> tuple[int, str, str]:
    """Pure scoring function. Returns (score 0-100, regime label, reason string)."""
    score = 50
    reasons: list[str] = []

    vix = data.get("vix")
    if vix is not None:
        if vix < 18:
            score += 15
            reasons.append(f"VIX {vix:.1f} (low)")
        elif vix < 22:
            score += 8
            reasons.append(f"VIX {vix:.1f} (benign)")
        elif vix > 30:
            score -= 22
            reasons.append(f"VIX {vix:.1f} (very high)")
        elif vix > 25:
            score -= 12
            reasons.append(f"VIX {vix:.1f} (elevated)")
        elif vix > 22:
            score -= 5
            reasons.append(f"VIX {vix:.1f} (mildly elevated)")
        else:
            reasons.append(f"VIX {vix:.1f}")

    above_50 = data.get("qqq_above_50dma")
    above_200 = data.get("qqq_above_200dma")

    if above_50 is True:
        score += 10
        reasons.append("QQQ above 50DMA")
    elif above_50 is False:
        score -= 10
        reasons.append("QQQ below 50DMA")

    if above_200 is True:
        score += 8
        reasons.append("QQQ above 200DMA")
    elif above_200 is False:
        score -= 8
        reasons.append("QQQ below 200DMA")

    spy_chg = float(data.get("spy_change_pct") or 0.0)
    if spy_chg > 0.5:
        score += 8
        reasons.append(f"SPY +{spy_chg:.1f}%")
    elif spy_chg > 0:
        score += 4
        reasons.append(f"SPY +{spy_chg:.1f}%")
    elif spy_chg < -0.5:
        score -= 8
        reasons.append(f"SPY {spy_chg:.1f}%")
    elif spy_chg < 0:
        score -= 4

    score = max(0, min(100, score))

    defensive = (above_50 is False and above_200 is False)
    if score < 40:
        regime = "risk_off"
    elif score >= 65:
        regime = "risk_on"
    elif defensive:
        regime = "defensive"
    else:
        regime = "neutral"

    return score, regime, "; ".join(reasons) if reasons else "no macro signals"
