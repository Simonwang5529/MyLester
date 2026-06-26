from __future__ import annotations

from mypeice.agents.investment.portfolio_sleeves import (
    CORE_BOOK,
    PROBE_LAB,
    sleeve_for,
)


def test_core_tickers_resolve_to_core_book() -> None:
    for t in ["QQQ", "NVDA", "META", "MSFT", "GOOGL"]:
        assert sleeve_for(t).name == "core_book", t


def test_probe_tickers_resolve_to_probe_lab() -> None:
    for t in ["AMPG", "ASTS", "RKLB", "LASE"]:
        assert sleeve_for(t).name == "probe_lab", t


def test_active_tickers_resolve_to_active_book() -> None:
    for t in ["VRT", "CRWD", "PLTR", "AVGO"]:
        assert sleeve_for(t).name == "active_book", t


def test_unknown_ticker_defaults_to_active_book() -> None:
    assert sleeve_for("UNKN").name == "active_book"


def test_lookup_is_case_insensitive() -> None:
    assert sleeve_for("nvda").name == "core_book"


def test_probe_lab_max_position_is_two_pct() -> None:
    assert PROBE_LAB.max_single_position_pct == 0.02


def test_core_book_target_is_sixty_pct() -> None:
    assert CORE_BOOK.target_pct == 0.60


def test_sleeve_tickers_are_frozenset() -> None:
    assert isinstance(CORE_BOOK.tickers, frozenset)


# ─── New: SleeveRule / SleeveAssignment / assign_sleeve() ────────────────────

from mypeice.agents.investment.portfolio_sleeves import (
    SleeveRule,
    SleeveAssignment,
    CORE_RULE,
    ACTIVE_RULE,
    PROBE_RULE,
    assign_sleeve,
)


def test_sleeve_rule_has_required_fields() -> None:
    from dataclasses import fields as dc_fields
    names = {f.name for f in dc_fields(SleeveRule)}
    assert {"name", "target_pct", "max_single_position_pct", "default_grade_cap"} <= names


def test_sleeve_assignment_has_required_fields() -> None:
    from dataclasses import fields as dc_fields
    names = {f.name for f in dc_fields(SleeveAssignment)}
    assert {"sleeve", "reason", "max_single_position_pct"} <= names


def test_assign_sleeve_currently_held_core_returns_core() -> None:
    result = assign_sleeve("NVDA", portfolio_role="core_holding")
    assert result.sleeve == "core_book"
    assert "core_holding" in result.reason


def test_assign_sleeve_override_wins_over_evidence() -> None:
    result = assign_sleeve(
        "AMPG",
        portfolio_role="new_candidate",
        override="probe_lab",
    )
    assert result.sleeve == "probe_lab"
    assert "override" in result.reason


def test_assign_sleeve_low_liquidity_defaults_to_probe() -> None:
    result = assign_sleeve(
        "SMLL",
        portfolio_role="new_candidate",
        avg_dollar_volume=5_000_000,  # < 10M threshold
    )
    assert result.sleeve == "probe_lab"


def test_assign_sleeve_liquid_unknown_defaults_to_active() -> None:
    result = assign_sleeve(
        "SMLL",
        portfolio_role="new_candidate",
        avg_dollar_volume=500_000_000,
    )
    assert result.sleeve == "active_book"


def test_assign_sleeve_active_holding_returns_active() -> None:
    result = assign_sleeve("CRWD", portfolio_role="active_holding")
    assert result.sleeve == "active_book"


def test_probe_rule_max_position_is_two_pct() -> None:
    assert PROBE_RULE.max_single_position_pct == 0.02
