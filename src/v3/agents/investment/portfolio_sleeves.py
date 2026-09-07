from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Sleeve:
    name: str
    target_pct: float
    tickers: frozenset[str]
    max_single_position_pct: float


CORE_BOOK = Sleeve(
    name="core_book",
    target_pct=0.60,
    tickers=frozenset({"QQQ", "NVDA", "META", "MSFT", "GOOGL"}),
    max_single_position_pct=0.20,
)

ACTIVE_BOOK = Sleeve(
    name="active_book",
    target_pct=0.30,
    tickers=frozenset({"VRT", "CRWD", "PLTR", "AVGO"}),
    max_single_position_pct=0.10,
)

PROBE_LAB = Sleeve(
    name="probe_lab",
    target_pct=0.10,
    tickers=frozenset({"AMPG", "ASTS", "RKLB", "LASE"}),
    max_single_position_pct=0.02,
)

_ALL_SLEEVES = [CORE_BOOK, ACTIVE_BOOK, PROBE_LAB]


def sleeve_for(ticker: str) -> Sleeve:
    """Return the sleeve for ticker; defaults to ACTIVE_BOOK if not matched."""
    upper = ticker.upper()
    for sleeve in _ALL_SLEEVES:
        if upper in sleeve.tickers:
            return sleeve
    return ACTIVE_BOOK


# ── New: SleeveRule / SleeveAssignment / assign_sleeve() ─────────────────────

@dataclass(frozen=True)
class SleeveRule:
    name: str
    target_pct: float
    max_single_position_pct: float
    default_grade_cap: str | None   # None = no cap


@dataclass(frozen=True)
class SleeveAssignment:
    sleeve: str
    reason: str
    max_single_position_pct: float


CORE_RULE = SleeveRule(
    name="core_book",
    target_pct=0.60,
    max_single_position_pct=0.20,
    default_grade_cap=None,
)
ACTIVE_RULE = SleeveRule(
    name="active_book",
    target_pct=0.30,
    max_single_position_pct=0.10,
    default_grade_cap=None,
)
PROBE_RULE = SleeveRule(
    name="probe_lab",
    target_pct=0.10,
    max_single_position_pct=0.02,
    default_grade_cap="B",
)

_RULES_BY_NAME: dict[str, SleeveRule] = {
    r.name: r for r in [CORE_RULE, ACTIVE_RULE, PROBE_RULE]
}

# Avg dollar volume threshold: below this = probe-lab risk sizing
_PROBE_LIQUIDITY_THRESHOLD = 10_000_000  # $10M avg daily dollar volume


def assign_sleeve(
    ticker: str,
    *,
    portfolio_role: str = "new_candidate",
    override: str | None = None,
    avg_dollar_volume: float | None = None,
) -> SleeveAssignment:
    """Classify a ticker into a sleeve using evidence-first logic.

    Classification order:
    1. Currently held core -> core_book
    2. Currently held active -> active_book
    3. Explicit override -> override sleeve
    4. Low liquidity -> probe_lab
    5. Default -> active_book
    """
    if portfolio_role == "core_holding":
        rule = CORE_RULE
        return SleeveAssignment(rule.name, "core_holding", rule.max_single_position_pct)

    if portfolio_role == "active_holding":
        rule = ACTIVE_RULE
        return SleeveAssignment(rule.name, "active_holding", rule.max_single_position_pct)

    if override is not None:
        rule = _RULES_BY_NAME.get(override, ACTIVE_RULE)
        return SleeveAssignment(rule.name, f"override:{override}", rule.max_single_position_pct)

    if avg_dollar_volume is not None and avg_dollar_volume < _PROBE_LIQUIDITY_THRESHOLD:
        return SleeveAssignment(
            PROBE_RULE.name, "low_liquidity", PROBE_RULE.max_single_position_pct
        )

    return SleeveAssignment(
        ACTIVE_RULE.name, "default_active", ACTIVE_RULE.max_single_position_pct
    )
