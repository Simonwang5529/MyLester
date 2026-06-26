from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any


@dataclass(frozen=True)
class StyleGroup:
    name: str
    tickers: tuple[str, ...]
    members: tuple[str, ...]


STYLE_GROUPS: tuple[StyleGroup, ...] = (
    StyleGroup(
        name="AI Growth",
        tickers=("XLK",),
        members=("NVDA", "AVGO", "AMD", "MRVL", "ARM", "ALAB", "CRDO", "ANET"),
    ),
    StyleGroup(
        name="Semis",
        tickers=("SMH", "SOXX"),
        members=("SMCI", "QCOM", "MU", "INTC", "TXN", "ON", "MCHP"),
    ),
    StyleGroup(
        name="Software",
        tickers=("IGV", "WCLD"),
        members=("MSFT", "ORCL", "PLTR", "DDOG", "SNOW", "CRWD", "PANW", "NET"),
    ),
    StyleGroup(
        name="Hardware",
        tickers=("XLK",),
        members=("HPE", "DELL", "HPQ", "IBM", "NTAP", "STX", "WDC", "ANET"),
    ),
    StyleGroup(
        name="Financial",
        tickers=("XLF",),
        members=("JPM", "BAC", "GS", "MS", "C", "WFC", "HOOD", "SOFI", "AFRM"),
    ),
    StyleGroup(
        name="Healthcare",
        tickers=("XLV", "IBB"),
        members=("LLY", "UNH", "JNJ", "PFE", "MRNA", "VRTX", "HIMS", "VKTX", "INVA"),
    ),
    StyleGroup(
        name="Defense",
        tickers=("ITA", "XAR"),
        members=("RTX", "LMT", "NOC", "GD", "LHX", "HII", "BA", "TXT", "TDG", "HEI"),
    ),
    StyleGroup(
        name="Consumer",
        tickers=("XLY", "XLP"),
        members=("AMZN", "CELH", "COST", "WMT", "MCD", "SBUX", "NKE", "TGT"),
    ),
    StyleGroup(
        name="Small Cap",
        tickers=("IWM", "IWO"),
        members=("RKLB", "IONQ", "RGTI", "QBTS", "OKLO", "SMR", "WULF", "CRDO", "ALAB"),
    ),
    StyleGroup(
        name="Cash",
        tickers=(),
        members=(),
    ),
)

SECTOR_OVERRIDES: dict[str, str] = {
    "RTX": "Defense",
    "LMT": "Defense",
    "NOC": "Defense",
    "GD": "Defense",
    "LHX": "Defense",
    "HII": "Defense",
    "BA": "Defense",
    "GOOGL": "Software",
    "GOOG": "Software",
    "AMZN": "Consumer",
    "CELH": "Consumer",
    "INVA": "Healthcare",
    "HPE": "Hardware",
    "TSEM": "Semis",
    "GTLB": "Software",
    "NEE": "Utilities",
    "APP": "AdTech",
    "NU": "Fintech",
    "CEG": "Utilities",
    "VRT": "Hardware",
    "QQQ": "AI Growth",
}

_STATUS_BASE = {"strong": 70, "neutral": 50, "weak": 25, "valid": 50, "unknown": 50}


class StyleRotationEngine:
    """Classify broad style leadership from same-day ETF price reactions."""

    def __init__(self, price_service: Any, *, benchmark: str = "SPY") -> None:
        self.price_service = price_service
        self.benchmark = benchmark.upper()

    def analyze(self, *, today: str | None = None) -> dict[str, Any]:
        as_of = today or date.today().isoformat()
        quote_tickers = [self.benchmark]
        for group in STYLE_GROUPS:
            quote_tickers.extend(group.tickers)
        quote_map = _safe_quotes(self.price_service, quote_tickers)
        benchmark_quote = quote_map.get(self.benchmark) or _safe_quote(
            self.price_service,
            self.benchmark,
        )
        benchmark_change = benchmark_quote.get("change_pct")
        persistence_cache = _persistence_scores(self.price_service, STYLE_GROUPS, as_of)
        groups: dict[str, Any] = {}
        for group in STYLE_GROUPS:
            if group.name == "Cash":
                groups["Cash"] = {
                    "style": "Cash",
                    "tickers": [],
                    "change_pct": None,
                    "relative_to_benchmark_pct": None,
                    "status": "valid",
                    "position_size_multiplier": 1.0,
                    "rotation_score": 50,
                    "volume_ratio": None,
                    "reason": "Cash is always a valid allocation when setups are scarce.",
                }
                continue
            quotes = [
                quote_map.get(ticker) or _safe_quote(self.price_service, ticker)
                for ticker in group.tickers
            ]
            quotes = [q for q in quotes if q.get("change_pct") is not None]
            avg_change = (
                None if not quotes
                else sum(q["change_pct"] for q in quotes) / len(quotes)
            )
            avg_volume_ratio = _avg_volume_ratio(quotes)
            persistence = persistence_cache.get(group.name, 0)
            groups[group.name] = _style_row(
                group,
                avg_change,
                benchmark_change,
                avg_volume_ratio,
                persistence,
            )
        market_regime = _derive_market_regime(groups)
        return {
            "as_of": as_of,
            "benchmark": self.benchmark,
            "benchmark_change_pct": benchmark_change,
            "market_regime": market_regime,
            "groups": groups,
        }


def style_for_ticker(ticker: str, narrative: str | None = None) -> str | None:
    symbol = str(ticker or "").upper()
    narrative_text = str(narrative or "").lower()
    if "ai" in narrative_text or "semiconductor" in narrative_text:
        return "AI Growth"
    if symbol in SECTOR_OVERRIDES:
        return SECTOR_OVERRIDES[symbol]
    for group in STYLE_GROUPS:
        if symbol in group.members:
            return group.name
    return None


def _safe_quote(price_service: Any, ticker: str) -> dict[str, Any]:
    try:
        return price_service.get_current_price(ticker) or {}
    except Exception:
        return {}


def _safe_quotes(price_service: Any, tickers: list[str]) -> dict[str, dict[str, Any]]:
    symbols = list(dict.fromkeys(str(ticker).upper() for ticker in tickers if ticker))
    if not symbols:
        return {}
    if hasattr(price_service, "get_current_prices"):
        try:
            return price_service.get_current_prices(symbols) or {}
        except Exception:
            return {}
    return {}


def _persistence_scores(
    price_service: Any,
    groups: tuple[StyleGroup, ...],
    as_of: str,
) -> dict[str, int]:
    scores: dict[str, int] = {}
    if not hasattr(price_service, "get_price_range"):
        return scores
    start = (date.fromisoformat(as_of) - timedelta(days=7)).isoformat()
    for group in groups:
        if not group.tickers:
            continue
        ticker = group.tickers[0]
        try:
            rows = price_service.get_price_range(ticker, start, as_of)
        except Exception:
            scores[group.name] = 0
            continue
        closes = [float(r["close"]) for r in rows if r.get("close") is not None]
        if len(closes) < 4:
            scores[group.name] = 0
            continue
        last4 = closes[-4:]
        changes = [last4[i + 1] - last4[i] for i in range(3)]
        if all(c < 0 for c in changes):
            scores[group.name] = -1
        elif all(c > 0 for c in changes):
            scores[group.name] = 1
        else:
            scores[group.name] = 0
    return scores


def _avg_volume_ratio(quotes: list[dict[str, Any]]) -> float | None:
    ratios = []
    for q in quotes:
        vol = q.get("volume")
        avg = q.get("avg_volume_20d")
        if vol is not None and avg and avg > 0:
            ratios.append(vol / avg)
    return round(sum(ratios) / len(ratios), 3) if ratios else None


def _persistence_score(price_service: Any, group: StyleGroup, as_of: str) -> int:
    """Return -1 (3-day weak), 0 (mixed/unknown), or +1 (3-day strong)."""
    if not group.tickers or not hasattr(price_service, "get_price_range"):
        return 0
    ticker = group.tickers[0]
    try:
        start = (date.fromisoformat(as_of) - timedelta(days=7)).isoformat()
        rows = price_service.get_price_range(ticker, start, as_of)
    except Exception:
        return 0
    closes = [float(r["close"]) for r in rows if r.get("close") is not None]
    if len(closes) < 4:
        return 0
    last4 = closes[-4:]
    changes = [last4[i + 1] - last4[i] for i in range(3)]
    if all(c < 0 for c in changes):
        return -1
    if all(c > 0 for c in changes):
        return 1
    return 0


def _style_row(
    group: StyleGroup,
    change_pct: float | None,
    benchmark_change_pct: float | None,
    volume_ratio: float | None,
    persistence: int,
) -> dict[str, Any]:
    relative = (
        None
        if change_pct is None or benchmark_change_pct is None
        else change_pct - benchmark_change_pct
    )
    status = _status(change_pct, relative)
    multiplier = {"strong": 1.3, "neutral": 1.0, "weak": 0.7, "unknown": 1.0}[status]
    rotation_score = _rotation_score(status, volume_ratio, persistence)
    return {
        "style": group.name,
        "tickers": list(group.tickers),
        "change_pct": None if change_pct is None else round(change_pct, 2),
        "relative_to_benchmark_pct": None if relative is None else round(relative, 2),
        "status": status,
        "position_size_multiplier": multiplier,
        "rotation_score": rotation_score,
        "volume_ratio": volume_ratio,
        "reason": _reason(group.name, change_pct, relative, status, volume_ratio, persistence),
    }


def _rotation_score(status: str, volume_ratio: float | None, persistence: int) -> int:
    base = _STATUS_BASE.get(status, 50)
    volume_boost = 0
    if volume_ratio is not None:
        if volume_ratio >= 1.5:
            volume_boost = 10
        elif volume_ratio >= 1.2:
            volume_boost = 5
        elif volume_ratio < 0.7:
            volume_boost = -5
    persistence_boost = persistence * 8
    return max(0, min(100, base + volume_boost + persistence_boost))


def _status(change_pct: float | None, relative_pct: float | None) -> str:
    if change_pct is None or relative_pct is None:
        return "unknown"
    if change_pct <= -1.0 and relative_pct <= -1.0:
        return "weak"
    if change_pct >= 1.0 and relative_pct >= 0.5:
        return "strong"
    return "neutral"


def _reason(
    name: str,
    change_pct: float | None,
    relative_pct: float | None,
    status: str,
    volume_ratio: float | None,
    persistence: int,
) -> str:
    if change_pct is None or relative_pct is None:
        return f"{name} style unavailable; keep neutral sizing."
    vol_note = ""
    if volume_ratio is not None:
        if volume_ratio >= 1.2:
            vol_note = f" Volume {volume_ratio:.1f}x confirms move."
        elif volume_ratio < 0.8:
            vol_note = f" Volume {volume_ratio:.1f}x — below-average conviction."
    persist_note = ""
    if persistence == 1:
        persist_note = " 3-day strength confirmed."
    elif persistence == -1:
        persist_note = " 3-day weakness confirmed."
    return (
        f"{name} style is {status}: group {change_pct:+.1f}% vs benchmark "
        f"{relative_pct:+.1f}% relative.{vol_note}{persist_note}"
    )


def _derive_market_regime(groups: dict[str, Any]) -> str:
    ai = groups.get("AI Growth") or {}
    semis = groups.get("Semis") or {}
    strong = [
        name for name, row in groups.items()
        if isinstance(row, dict) and row.get("status") == "strong"
    ]
    if ai.get("status") == "weak" and semis.get("status") == "weak":
        if strong:
            return f"AI/Semis Pullback / Rotation to {', '.join(strong[:2])}"
        return "AI/Semis Pullback"
    if ai.get("status") == "weak":
        if strong:
            return f"AI Pullback / Rotation to {', '.join(strong[:2])}"
        return "AI Pullback"
    if strong:
        return f"Risk On — {', '.join(strong[:3])} Leading"
    return "Neutral"
