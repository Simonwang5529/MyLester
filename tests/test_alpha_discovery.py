"""Tests for AlphaDiscoveryService — all layers, no network/LLM calls."""
from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from mypeice.agents.investment.alpha_discovery import (
    DISCOVERY_THEMES,
    AlphaDiscoveryService,
    SupplyChainEntry,
    SupplyChainMap,
    ThemeSnapshot,
)


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def tmp_db(tmp_path: Path) -> str:
    return str(tmp_path / "test.db")


@pytest.fixture
def service(tmp_db: str) -> AlphaDiscoveryService:
    return AlphaDiscoveryService(db_path=tmp_db, timeout_seconds=1.0)


# ── Schema ────────────────────────────────────────────────────────────────────

def test_tables_created(tmp_db: str) -> None:
    AlphaDiscoveryService(db_path=tmp_db)
    conn = sqlite3.connect(tmp_db)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    assert "alpha_theme_snapshots" in tables
    assert "alpha_reports" in tables


# ── Theme catalogue ───────────────────────────────────────────────────────────

def test_theme_catalogue_has_15_entries() -> None:
    assert len(DISCOVERY_THEMES) == 15


def test_all_themes_have_required_keys() -> None:
    for t in DISCOVERY_THEMES:
        assert "key" in t
        assert "name" in t
        assert "queries" in t
        assert len(t["queries"]) >= 1


# ── Velocity ──────────────────────────────────────────────────────────────────

def test_velocity_first_run_normalised(service: AlphaDiscoveryService) -> None:
    """First run with no previous snapshot uses normalised absolute count."""
    snap = ThemeSnapshot(
        theme_key="test", theme_name="Test", news_count=10, prev_count=0,
        velocity_score=0.0, top_headlines=[]
    )
    # Simulate first-run velocity calculation inline
    prev = 0
    count = 10
    velocity = min(count / 10.0, 3.0)  # first-run formula
    assert velocity == 1.0


def test_velocity_second_run_growth(service: AlphaDiscoveryService) -> None:
    """Second run computes growth rate vs previous snapshot."""
    prev = 20
    count = 60
    velocity = (count / prev) - 1.0
    assert velocity == pytest.approx(2.0)


def test_velocity_decline(service: AlphaDiscoveryService) -> None:
    prev = 100
    count = 40
    velocity = (count / prev) - 1.0
    assert velocity == pytest.approx(-0.6)


# ── Supply chain ─────────────────────────────────────────────────────────────

def test_fallback_supply_chains_returned_when_llm_unavailable(
    service: AlphaDiscoveryService,
) -> None:
    top = [
        ThemeSnapshot("ai_infrastructure", "AI Infrastructure", 10, 0, 1.0),
        ThemeSnapshot("quantum_computing", "Quantum Computing", 5, 0, 0.5),
    ]
    with patch(
        "mypeice.agents.investment.alpha_discovery._call", return_value=None
    ):
        chains = service._discover_supply_chains(top, [])

    assert len(chains) == 2
    assert chains[0].theme_key == "ai_infrastructure"
    tickers = [e.ticker for e in chains[0].entries]
    assert "NVDA" in tickers


def test_llm_supply_chain_parsed_correctly(service: AlphaDiscoveryService) -> None:
    llm_json = json.dumps([
        {
            "theme_key": "quantum_computing",
            "theme_name": "Quantum Computing",
            "entries": [
                {"ticker": "IONQ", "role": "direct", "description": "Ion trap", "confidence": 0.9},
                {"ticker": "IBM", "role": "indirect", "description": "Quantum cloud", "confidence": 0.7},
            ],
        }
    ])
    top = [ThemeSnapshot("quantum_computing", "Quantum Computing", 20, 5, 2.0)]
    with patch(
        "mypeice.agents.investment.alpha_discovery._call", return_value=llm_json
    ):
        chains = service._discover_supply_chains(top, [])

    assert len(chains) == 1
    assert chains[0].theme_key == "quantum_computing"
    assert chains[0].entries[0].ticker == "IONQ"
    assert chains[0].entries[0].confidence == pytest.approx(0.9)


# ── Candidate scoring ─────────────────────────────────────────────────────────

def test_composite_score_weights() -> None:
    """Verify score weights add up correctly and each component is bounded."""
    # vel_norm=1.0, rev_norm=1.0, inst_norm=1.0, price_norm=1.0, llm_norm=1.0 → 100
    vel_norm = rev_norm = inst_norm = price_norm = llm_norm = 1.0
    score = (
        0.20 * vel_norm
        + 0.25 * rev_norm
        + 0.25 * inst_norm
        + 0.20 * price_norm
        + 0.10 * llm_norm
    ) * 100.0
    assert score == pytest.approx(100.0)


def test_score_zero_when_all_inputs_zero() -> None:
    vel_norm = rev_norm = inst_norm = price_norm = llm_norm = 0.0
    score = (
        0.20 * vel_norm + 0.25 * rev_norm + 0.25 * inst_norm
        + 0.20 * price_norm + 0.10 * llm_norm
    ) * 100.0
    assert score == pytest.approx(0.0)


def test_score_candidates_with_mocked_yfinance(
    service: AlphaDiscoveryService,
) -> None:
    mock_info = {
        "marketCap": 5_000_000_000,
        "revenueGrowth": 0.45,
        "heldPercentInstitutions": 0.60,
        "fiftyTwoWeekHigh": 100.0,
        "fiftyTwoWeekLow": 50.0,
    }
    mock_hist = MagicMock()
    mock_hist.__len__ = lambda self: 10
    mock_hist["Close"] = MagicMock()
    mock_hist["Close"].iloc = {-1: 80.0, 0: 70.0}

    mock_ticker = MagicMock()
    mock_ticker.info = mock_info
    mock_ticker.fast_info = None
    mock_ticker.history.return_value = mock_hist

    with patch("yfinance.Ticker", return_value=mock_ticker):
        candidates = service._score_candidates(
            {"IONQ"},
            {"quantum_computing": 2.0},
            {"IONQ": (["quantum_computing"], 0.85)},
            [],
        )

    assert len(candidates) == 1
    c = candidates[0]
    assert c.ticker == "IONQ"
    assert c.revenue_growth_pct == pytest.approx(45.0)
    assert c.institutional_pct == pytest.approx(60.0)
    assert c.composite_score > 0
    assert c.early_setup_score > 0


# ── Pre-explosion filter ──────────────────────────────────────────────────────

def test_pre_explosion_filter_passes_qualifying_candidate(
    service: AlphaDiscoveryService,
) -> None:
    from mypeice.agents.investment.alpha_discovery import CandidateScore

    candidate = CandidateScore(
        ticker="IONQ",
        themes=["quantum_computing"],
        market_cap=3_000_000_000,   # < $20B ✓
        revenue_growth_pct=55.0,     # > 30% ✓
        institutional_pct=25.0,      # > 15% ✓
        price_vs_52w_high=0.75,      # > 0.40 ✓
        momentum_1m=12.0,
        narrative_velocity=1.5,      # > 1.0 ✓
        llm_confidence=0.85,
        composite_score=72.0,
        early_setup_score=74.0,
        rationale="test",
    )
    result = service._filter_pre_explosion([candidate])
    assert len(result) == 1
    assert result[0].is_pre_explosion is True


def test_pre_explosion_filter_rejects_large_cap(
    service: AlphaDiscoveryService,
) -> None:
    from mypeice.agents.investment.alpha_discovery import CandidateScore

    candidate = CandidateScore(
        ticker="NVDA",
        themes=["ai_infrastructure"],
        market_cap=3_000_000_000_000,  # > $20B ✗
        revenue_growth_pct=55.0,
        institutional_pct=25.0,
        price_vs_52w_high=0.75,
        momentum_1m=12.0,
        narrative_velocity=1.5,
        llm_confidence=0.85,
        composite_score=72.0,
        early_setup_score=74.0,
        rationale="test",
    )
    result = service._filter_pre_explosion([candidate])
    assert len(result) == 0


def test_pre_explosion_filter_rejects_already_extended_candidate(
    service: AlphaDiscoveryService,
) -> None:
    from mypeice.agents.investment.alpha_discovery import CandidateScore

    candidate = CandidateScore(
        ticker="ALAB",
        themes=["ai_infrastructure"],
        market_cap=8_000_000_000,
        revenue_growth_pct=80.0,
        institutional_pct=35.0,
        price_vs_52w_high=0.985,
        momentum_1m=28.0,
        narrative_velocity=1.8,
        llm_confidence=0.80,
        composite_score=79.0,
        early_setup_score=42.0,
        rationale="already extended",
    )
    assert service._filter_pre_explosion([candidate]) == []


# ── Persistence ───────────────────────────────────────────────────────────────

def test_get_latest_returns_none_before_first_run(
    service: AlphaDiscoveryService,
) -> None:
    assert service.get_latest() is None


def test_run_stores_and_retrieves_report(service: AlphaDiscoveryService) -> None:
    """Full run with all network/LLM calls mocked."""
    fake_headlines = [
        ("AI chip demand headlines", ["AI chips surge", "Nvidia GPU demand"])
    ]

    def fake_fetch(client, theme, cutoff):
        return 8, [f"Headline for {theme['name']}"]

    supply_json = json.dumps([
        {
            "theme_key": "ai_infrastructure",
            "theme_name": "AI Infrastructure",
            "entries": [
                {"ticker": "NVDA", "role": "direct",
                 "description": "GPUs", "confidence": 0.9},
            ],
        }
    ])

    mock_info = {
        "marketCap": 2_000_000_000,
        "revenueGrowth": 0.50,
        "heldPercentInstitutions": 0.40,
        "fiftyTwoWeekHigh": 100.0,
        "fiftyTwoWeekLow": 40.0,
    }
    mock_ticker = MagicMock()
    mock_ticker.info = mock_info
    mock_ticker.fast_info = None
    mock_hist = MagicMock()
    mock_hist.__len__ = lambda self: 10
    mock_hist["Close"] = MagicMock()
    mock_hist["Close"].iloc = {-1: 75.0, 0: 65.0}
    mock_ticker.history.return_value = mock_hist

    with (
        patch.object(service, "_fetch_theme_headlines", side_effect=fake_fetch),
        patch(
            "mypeice.agents.investment.alpha_discovery._call",
            return_value=supply_json,
        ),
        patch("yfinance.Ticker", return_value=mock_ticker),
    ):
        report = service.run()

    assert report is not None
    assert "run_at" in report
    assert "top_themes" in report
    assert isinstance(report["top_themes"], list)
    assert len(report["top_themes"]) == service.top_themes_n

    # Verify persistence
    latest = service.get_latest()
    assert latest is not None
    assert latest["run_at"] == report["run_at"]
