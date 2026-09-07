from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from v3.agents.investment.market_narrative_rules import build_narrative

TRACKED_ETFS = (
    "SPY", "QQQ", "IWM",
    "XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLRE", "XLU", "XLB", "XLC",
    "TLT", "GLD",
    "SMH", "SOXX", "IGV", "WCLD",
    "QQEW", "RSP",
)
TRACKED_STOCKS = ("NVDA", "AMD", "MRVL", "AVGO", "MSFT", "GOOGL", "META")
MACRO_PROXIES = ("^TNX", "UUP", "^VIX")
ALL_SYMBOLS = (*TRACKED_ETFS, *TRACKED_STOCKS, *MACRO_PROXIES)
FORBIDDEN_FIELDS = {
    "buy_signal",
    "sell_signal",
    "ranking_score_adjustment",
    "position_sizing_adjustment",
    "portfolio_construction_command",
    "risk_layer_command",
}


_DEFENSIVE_BASKET = ("XLU", "XLP", "TLT", "GLD")
_AGGRESSIVE_BASKET = ("XLK", "SMH")
_CYCLICAL_BASKET = ("XLF", "XLI", "XLE")
_TECH_LEADERS_BASKET = ("SMH", "SOXX")
_TECH_LAGGARDS_BASKET = ("IGV", "WCLD")
_BROAD_SELLOFF_SECTORS = (
    "XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLRE", "XLU", "XLB", "XLC",
)


class PriceRangeProvider(Protocol):
    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        ...


class YFinanceRangeProvider:
    def __init__(self) -> None:
        try:
            import yfinance as yf  # type: ignore[import-untyped]
        except ImportError as exc:
            raise RuntimeError("Market Positioning Analyzer requires yfinance") from exc
        self.yf = yf

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        hist = self.yf.Ticker(ticker).history(
            start=start_date,
            end=(datetime.fromisoformat(end_date) + timedelta(days=1)).date().isoformat(),
            interval="1d",
            auto_adjust=True,
            timeout=10,
        )
        if hist is None or getattr(hist, "empty", True):
            return []
        rows: list[dict[str, Any]] = []
        for idx, row in hist.iterrows():
            rows.append(
                {
                    "date": idx.date().isoformat(),
                    "open": float(row["Open"]),
                    "high": float(row["High"]),
                    "low": float(row["Low"]),
                    "close": float(row["Close"]),
                    "volume": int(row.get("Volume") or 0),
                }
            )
        return rows


class MarketPositioningAnalyzer:
    def __init__(
        self,
        *,
        price_provider: PriceRangeProvider | None = None,
        lookback_days: int = 45,
    ) -> None:
        self.price_provider = price_provider or YFinanceRangeProvider()
        self.lookback_days = max(25, int(lookback_days))

    def analyze(self, *, as_of: str | None = None) -> dict[str, Any]:
        end = _parse_as_of(as_of)
        start = end - timedelta(days=self.lookback_days)
        prices = {
            symbol: _clean_rows(
                self.price_provider.get_price_range(
                    symbol,
                    start.date().isoformat(),
                    end.date().isoformat(),
                )
            )
            for symbol in ALL_SYMBOLS
        }
        returns = {symbol: _return_bundle(rows) for symbol, rows in prices.items()}
        breadth = _breadth_proxy(prices)
        relative_strength = _relative_strength(returns)
        defensive_score = _spread(
            [_ret(returns, "XLU", 5), _ret(returns, "XLV", 5)],
            [_ret(returns, "XLK", 5), _ret(returns, "QQQ", 5), _ret(returns, "SMH", 5)],
        )
        ai_score = _spread(
            [
                _ret(returns, "NVDA", 5),
                _ret(returns, "AMD", 5),
                _ret(returns, "MRVL", 5),
                _ret(returns, "AVGO", 5),
            ],
            [_ret(returns, "SMH", 5)],
        )
        rate_score = _rate_sensitivity(returns)
        rotation_states_raw = _rotation_states(returns)
        breadth_confirms_defensive = breadth["above_5d_ma_pct"] <= 50.0
        rotation_states = []
        for state in rotation_states_raw:
            from_symbols = state["from"]
            to_symbols = state["to"]
            from_ratios = [_volume_ratio(prices[s]) for s in from_symbols if s in prices]
            to_ratios = [_volume_ratio(prices[s]) for s in to_symbols if s in prices]
            from_ratio = _avg_or_none(from_ratios)
            to_ratio = _avg_or_none(to_ratios)
            from_rows = {s: prices[s] for s in from_symbols if s in prices}
            to_rows = {s: prices[s] for s in to_symbols if s in prices}
            # _basket_persistence(lead_rows, lag_rows): pass "to" as the expected
            # leader, since persistence should confirm the rotation *destination*
            # is the one consistently outperforming over the last 3 days.
            persistence = _basket_persistence(to_rows, from_rows) if from_rows and to_rows else 0
            rel_magnitude = max(
                (abs(_ret(returns, s, 1) - _ret(returns, "SPY", 1)) for s in (*from_symbols, *to_symbols)),
                default=0.0,
            )
            confidence = _rotation_confidence(
                rel_magnitude=rel_magnitude,
                volume_ratio_a=from_ratio,
                volume_ratio_b=to_ratio,
                breadth_consistent=(
                    breadth_confirms_defensive if state["state"] == "risk_off" else not breadth_confirms_defensive
                ),
                persistence=persistence,
            )
            rotation_states.append({
                **state,
                "confidence": confidence,
                "evidence": _evidence_for_state(state, returns),
            })
        event_sensitivity = _event_sensitivity(returns)
        all_evidence = [row for state in rotation_states for row in state["evidence"]]
        as_of_date = end.date()
        is_month_end = (as_of_date + timedelta(days=3)).month != as_of_date.month or as_of_date.day <= 3
        narrative = build_narrative(all_evidence, is_month_end=is_month_end)
        payload = {
            "module": "market_positioning_analyzer_v0",
            "analysis_only": True,
            "trade_permission": False,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "as_of": end.date().isoformat(),
            "positioning_state": _positioning_state(event_sensitivity, breadth),
            "tech_positioning": _tech_positioning(relative_strength),
            "ai_positioning": _ai_positioning(ai_score),
            "defensive_positioning": _defensive_positioning(defensive_score),
            "rate_pressure": rate_score["label"],
            "event_sensitivity": event_sensitivity,
            "reaction_asymmetry": _reaction_asymmetry(event_sensitivity, defensive_score, ai_score),
            "returns": returns,
            "relative_strength": relative_strength,
            "breadth_proxy": breadth,
            "defensive_rotation_score": defensive_score,
            "ai_selective_strength_score": ai_score,
            "rate_sensitivity_score": rate_score,
            "key_evidence": _key_evidence(
                returns=returns,
                relative_strength=relative_strength,
                breadth=breadth,
                defensive_score=defensive_score,
                ai_score=ai_score,
                rate_score=rate_score,
                event_sensitivity=event_sensitivity,
            ),
            "rotation_states": rotation_states,
            "narrative": narrative,
            "decision_boundary": {
                "allowed_use": "public-market positioning analysis before macro/event risk",
                "not_allowed": sorted(FORBIDDEN_FIELDS),
                "participates_in_ranking": False,
                "participates_in_sizing": False,
                "participates_in_risk_layer": False,
            },
        }
        _assert_no_forbidden_fields(payload)
        return payload


def _return_bundle(rows: list[dict[str, Any]]) -> dict[str, float | None]:
    return {
        "1D": _period_return(rows, 1),
        "5D": _period_return(rows, 5),
        "20D": _period_return(rows, 20),
    }


def _relative_strength(returns: dict[str, dict[str, float | None]]) -> dict[str, float | None]:
    pairs = {
        "QQQ_minus_SPY": ("QQQ", "SPY"),
        "SMH_minus_QQQ": ("SMH", "QQQ"),
        "NVDA_minus_QQQ": ("NVDA", "QQQ"),
        "AMD_minus_SMH": ("AMD", "SMH"),
        "MRVL_minus_SMH": ("MRVL", "SMH"),
        "XLK_minus_SPY": ("XLK", "SPY"),
        "XLU_minus_SPY": ("XLU", "SPY"),
        "XLF_minus_SPY": ("XLF", "SPY"),
        "XLE_minus_SPY": ("XLE", "SPY"),
        "TLT_minus_SPY": ("TLT", "SPY"),
    }
    return {
        name: _round(_ret(returns, left, 5) - _ret(returns, right, 5))
        for name, (left, right) in pairs.items()
    }


def _basket_rel_1d(returns: dict[str, dict[str, float | None]], basket: tuple[str, ...]) -> float:
    """Mean 1D return of a basket, relative to SPY's 1D return."""
    spy_1d = _ret(returns, "SPY", 1)
    values = [_ret(returns, symbol, 1) - spy_1d for symbol in basket]
    return sum(values) / len(values) if values else 0.0


def _rotation_states(returns: dict[str, dict[str, float | None]]) -> list[dict[str, Any]]:
    """Classify today's rotation into zero or more of the spec's four quadrants.

    Thresholds are frozen per spec section 4.2 — do not tune without a new
    predeclared experiment.
    """
    states: list[dict[str, Any]] = []

    defensive_rel = _basket_rel_1d(returns, _DEFENSIVE_BASKET)
    aggressive_rel = _basket_rel_1d(returns, _AGGRESSIVE_BASKET)
    if defensive_rel >= 0.5 and aggressive_rel <= -1.0:
        states.append({"state": "risk_off", "from": list(_AGGRESSIVE_BASKET), "to": list(_DEFENSIVE_BASKET)})

    xlk_rel = _basket_rel_1d(returns, ("XLK",))
    smh_rel = _basket_rel_1d(returns, ("SMH",))
    cyclical_hits = [
        symbol for symbol in _CYCLICAL_BASKET
        if _basket_rel_1d(returns, (symbol,)) >= 1.0
    ]
    if (xlk_rel <= -1.5 or smh_rel <= -1.5) and len(cyclical_hits) >= 2:
        states.append({"state": "sector_rotation", "from": ["XLK", "SMH"], "to": cyclical_hits})

    leaders_rel = _basket_rel_1d(returns, _TECH_LEADERS_BASKET)
    laggards_rel = _basket_rel_1d(returns, _TECH_LAGGARDS_BASKET)
    if abs(leaders_rel - laggards_rel) >= 2.0:
        frm, to = (
            (list(_TECH_LEADERS_BASKET), list(_TECH_LAGGARDS_BASKET))
            if leaders_rel < laggards_rel
            else (list(_TECH_LAGGARDS_BASKET), list(_TECH_LEADERS_BASKET))
        )
        states.append({"state": "inside_tech_rotation", "from": frm, "to": to})

    iwm_vs_qqq = _ret(returns, "IWM", 1) - _ret(returns, "QQQ", 1)
    if iwm_vs_qqq >= 1.5:
        states.append({"state": "small_cap_rotation", "from": ["QQQ"], "to": ["IWM"]})

    selloff_count = sum(
        1 for symbol in _BROAD_SELLOFF_SECTORS if _ret(returns, symbol, 1) < 0
    )
    if selloff_count >= 9 and _ret(returns, "SPY", 1) <= -1.0:
        states.append({"state": "broad_selloff", "from": list(_BROAD_SELLOFF_SECTORS), "to": []})

    if not states:
        states.append({"state": "no_rotation", "from": [], "to": []})

    return states


def _basket_persistence(
    lead_rows: dict[str, list[dict[str, Any]]],
    lag_rows: dict[str, list[dict[str, Any]]],
) -> int:
    """Return +1 if `lead` has beaten `lag` on all of the last 3 daily changes,
    -1 if `lag` has beaten `lead` on all 3, else 0 (mixed or insufficient history).
    """
    lead_closes = _basket_mean_closes(lead_rows)
    lag_closes = _basket_mean_closes(lag_rows)
    if len(lead_closes) < 4 or len(lag_closes) < 4:
        return 0
    lead_changes = [lead_closes[i + 1] - lead_closes[i] for i in range(-4, -1)]
    lag_changes = [lag_closes[i + 1] - lag_closes[i] for i in range(-4, -1)]
    spreads = [lead - lag for lead, lag in zip(lead_changes, lag_changes)]
    if all(s > 0 for s in spreads):
        return 1
    if all(s < 0 for s in spreads):
        return -1
    return 0


def _basket_mean_closes(rows_by_symbol: dict[str, list[dict[str, Any]]]) -> list[float]:
    series = [r for r in rows_by_symbol.values() if len(r) >= 4]
    if not series:
        return []
    length = min(len(r) for r in series)
    trimmed = [r[-length:] for r in series]
    return [
        sum(float(r[i]["close"]) for r in trimmed) / len(trimmed)
        for i in range(length)
    ]


def _rotation_confidence(
    *,
    rel_magnitude: float,
    volume_ratio_a: float | None,
    volume_ratio_b: float | None,
    breadth_consistent: bool,
    persistence: int,
) -> dict[str, float]:
    """Additive confidence decomposition: price/volume/breadth/persistence, each 0-25.

    Every component must be independently attributable so replay can answer
    'did persistence actually contribute' without re-deriving the score.

    Only forward-confirming persistence (+1) earns credit; persistence == -1
    (a real, meaningful contradicting signal per `_basket_persistence`'s
    three-way contract) intentionally scores identically to persistence == 0
    (no/insufficient signal) — this is an additive-only decomposition with no
    negative components.

    Constants (8.0 price scaling, 0.8/1.5 volume thresholds, 25.0/100.0 caps)
    are frozen per spec section 4.3 — do not tune without a new predeclared
    experiment.
    """
    price = max(0.0, min(25.0, abs(rel_magnitude) * 8.0))

    volumes = [v for v in (volume_ratio_a, volume_ratio_b) if v is not None]
    avg_volume_ratio = sum(volumes) / len(volumes) if volumes else 1.0
    if avg_volume_ratio >= 1.5:
        volume = 25.0
    elif avg_volume_ratio <= 0.8:
        volume = 0.0
    else:
        volume = round((avg_volume_ratio - 0.8) / (1.5 - 0.8) * 25.0, 2)

    breadth = 25.0 if breadth_consistent else 0.0
    persistence_score = 25.0 if persistence == 1 else 0.0

    total = round(price + volume + breadth + persistence_score, 2)
    return {
        "price": round(price, 2),
        "volume": round(volume, 2),
        "breadth": breadth,
        "persistence": persistence_score,
        "total": total,
    }


def _evidence_for_state(state: dict[str, Any], returns: dict[str, dict[str, float | None]]) -> list[dict[str, Any]]:
    """Real 1D-return evidence rows for every series named in a rotation state.

    This is the only input the Narrative Layer is allowed to read from —
    Narrative must never cite a fact that isn't in this list.
    """
    series_names = list(dict.fromkeys([*state.get("from", []), *state.get("to", [])]))
    evidence = []
    for symbol in series_names:
        value = (returns.get(symbol) or {}).get("1D")
        if value is not None:
            evidence.append({"series": symbol, "metric": "return_1d", "value": round(float(value), 4)})
    return evidence


def _breadth_proxy(prices: dict[str, list[dict[str, Any]]]) -> dict[str, float]:
    symbols = [symbol for symbol in (*TRACKED_ETFS, *TRACKED_STOCKS) if prices.get(symbol)]
    above_5 = sum(1 for symbol in symbols if _above_ma(prices[symbol], 5))
    above_20 = sum(1 for symbol in symbols if _above_ma(prices[symbol], 20))
    total = len(symbols) or 1
    return {
        "tracked_symbol_count": len(symbols),
        "above_5d_ma_pct": _round(above_5 / total * 100),
        "above_20d_ma_pct": _round(above_20 / total * 100),
    }


def _rate_sensitivity(returns: dict[str, dict[str, float | None]]) -> dict[str, Any]:
    qqq_5d = _ret(returns, "QQQ", 5)
    tlt_5d = _ret(returns, "TLT", 5)
    tnx_5d = _ret(returns, "^TNX", 5)
    qqq_vs_tlt = _round(qqq_5d - tlt_5d)
    label = "mixed"
    if qqq_5d < 0 and tnx_5d > 0 and qqq_vs_tlt < 0:
        label = "rate_pressure"
    elif qqq_5d > 0 and tnx_5d <= 0:
        label = "rate_relief"
    return {
        "label": label,
        "qqq_5d": _round(qqq_5d),
        "tlt_5d": _round(tlt_5d),
        "tnx_5d": _round(tnx_5d),
        "qqq_minus_tlt_5d": qqq_vs_tlt,
    }


def _event_sensitivity(returns: dict[str, dict[str, float | None]]) -> str:
    qqq_weak = _ret(returns, "QQQ", 5) < _ret(returns, "SPY", 5)
    smh_weak = _ret(returns, "SMH", 5) < _ret(returns, "QQQ", 5)
    vix_rising = _ret(returns, "^VIX", 5) > 0
    tnx_rising = _ret(returns, "^TNX", 5) > 0
    dxy_rising = _ret(returns, "UUP", 5) > 0
    pressure_count = sum([qqq_weak, smh_weak, vix_rising, tnx_rising, dxy_rising])
    if pressure_count >= 4:
        return "high"
    if pressure_count <= 1 and not qqq_weak and not smh_weak:
        return "low"
    return "medium"


def _positioning_state(event_sensitivity: str, breadth: dict[str, float]) -> str:
    if event_sensitivity == "high":
        return "fragile_pre_event"
    if breadth["above_5d_ma_pct"] >= 70:
        return "broad_risk_on"
    return "mixed_pre_event"


def _tech_positioning(relative_strength: dict[str, float | None]) -> str:
    qqq_vs_spy = relative_strength["QQQ_minus_SPY"] or 0
    smh_vs_qqq = relative_strength["SMH_minus_QQQ"] or 0
    if qqq_vs_spy > 0 and smh_vs_qqq > 0:
        return "tech_leadership"
    if qqq_vs_spy < 0 and smh_vs_qqq < 0:
        return "tech_lagging"
    return "mixed"


def _ai_positioning(ai_score: float) -> str:
    if ai_score > 1:
        return "ai_leaders_selectively_strong"
    if ai_score < -1:
        return "ai_leaders_weak"
    return "mixed"


def _defensive_positioning(defensive_score: float) -> str:
    if defensive_score > 1:
        return "defensive_rotation_visible"
    if defensive_score < -1:
        return "cyclical_growth_leadership"
    return "mixed"


def _reaction_asymmetry(event_sensitivity: str, defensive_score: float, ai_score: float) -> str:
    if event_sensitivity == "high" and defensive_score > 0:
        return "downside_reaction_risk_elevated"
    if event_sensitivity == "low" and ai_score > 0:
        return "upside_follow_through_possible"
    return "two_way_reaction_risk"


def _key_evidence(
    *,
    returns: dict[str, dict[str, float | None]],
    relative_strength: dict[str, float | None],
    breadth: dict[str, float],
    defensive_score: float,
    ai_score: float,
    rate_score: dict[str, Any],
    event_sensitivity: str,
) -> list[str]:
    return [
        f"QQQ 5D return {_ret(returns, 'QQQ', 5):.2f}% vs SPY {_ret(returns, 'SPY', 5):.2f}%.",
        f"SMH minus QQQ 5D relative strength {relative_strength['SMH_minus_QQQ']:.2f}%.",
        (
            f"Breadth: {breadth['above_5d_ma_pct']:.1f}% above 5D MA, "
            f"{breadth['above_20d_ma_pct']:.1f}% above 20D MA."
        ),
        (
            f"Defensive rotation score {defensive_score:.2f}; "
            f"AI selective strength score {ai_score:.2f}."
        ),
        f"Rate sensitivity label {rate_score['label']} with TNX 5D {rate_score['tnx_5d']:.2f}%.",
        f"Event sensitivity classified as {event_sensitivity}.",
    ]


def _period_return(rows: list[dict[str, Any]], days: int) -> float | None:
    if len(rows) <= days:
        return None
    end = float(rows[-1]["close"])
    start = float(rows[-1 - days]["close"])
    if start <= 0:
        return None
    return _round((end - start) / start * 100.0)


def _volume_ratio(rows: list[dict[str, Any]]) -> float | None:
    """Today's volume vs the trailing 20-day average volume, or None if unavailable."""
    if len(rows) < 21:
        return None
    today_volume = float(rows[-1].get("volume") or 0)
    prior_volumes = [float(r.get("volume") or 0) for r in rows[-21:-1]]
    avg_volume = sum(prior_volumes) / len(prior_volumes) if prior_volumes else 0.0
    if avg_volume <= 0:
        return None
    return _round(today_volume / avg_volume)


def _above_ma(rows: list[dict[str, Any]], window: int) -> bool:
    if len(rows) < window:
        return False
    close = float(rows[-1]["close"])
    ma = sum(float(row["close"]) for row in rows[-window:]) / window
    return close > ma


def _ret(returns: dict[str, dict[str, float | None]], symbol: str, days: int) -> float:
    key = f"{days}D"
    value = (returns.get(symbol) or {}).get(key)
    return float(value) if value is not None else 0.0


def _spread(left: list[float], right: list[float]) -> float:
    return _round((sum(left) / len(left)) - (sum(right) / len(right)))


def _avg_or_none(values: list[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return sum(present) / len(present) if present else None


def _clean_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        [row for row in rows if row.get("close") is not None],
        key=lambda row: str(row.get("date") or ""),
    )


def _parse_as_of(value: str | None) -> datetime:
    if value:
        return datetime.fromisoformat(value)
    return datetime.now(timezone.utc)


def _round(value: float) -> float:
    return round(float(value), 6)


def _assert_no_forbidden_fields(payload: dict[str, Any]) -> None:
    present = FORBIDDEN_FIELDS & set(payload)
    if present:
        raise AssertionError(f"forbidden signal fields present: {sorted(present)}")
