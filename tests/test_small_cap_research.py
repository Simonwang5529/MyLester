# tests/test_small_cap_research.py
from __future__ import annotations

from dataclasses import fields

from mypeice.agents.investment.small_cap_research import SmallCapCandidate, SmallCapResearchService


def test_small_cap_candidate_has_required_fields() -> None:
    field_names = {f.name for f in fields(SmallCapCandidate)}
    assert field_names == {"ticker", "market_cap", "momentum_score", "quick_take", "thesis", "cached_at"}


def test_small_cap_research_service_is_instantiable() -> None:
    from unittest.mock import MagicMock
    gem_service = MagicMock()
    svc = SmallCapResearchService(gem_service=gem_service, db_path=":memory:")
    assert svc is not None


def test_discover_filters_by_market_cap(monkeypatch) -> None:
    from unittest.mock import MagicMock
    gem_service = MagicMock()
    svc = SmallCapResearchService(gem_service=gem_service, db_path=":memory:")

    monkeypatch.setattr(svc, "_fetch_screener_tickers", lambda: ["SMLX", "BIGX"])

    def fake_market_cap(ticker: str) -> float | None:
        return 2_000_000_000 if ticker == "SMLX" else 20_000_000_000
    monkeypatch.setattr(svc, "_get_market_cap", fake_market_cap)

    result = svc.discover()
    assert result == ["SMLX"]


def test_discover_skips_ticker_when_market_cap_unavailable(monkeypatch) -> None:
    from unittest.mock import MagicMock
    gem_service = MagicMock()
    svc = SmallCapResearchService(gem_service=gem_service, db_path=":memory:")

    monkeypatch.setattr(svc, "_fetch_screener_tickers", lambda: ["UNKN"])
    monkeypatch.setattr(svc, "_get_market_cap", lambda t: None)

    result = svc.discover()
    assert result == []


def test_get_candidates_returns_cached_when_fresh(monkeypatch) -> None:
    from unittest.mock import MagicMock
    import json
    import tempfile
    from datetime import datetime, timezone

    gem_service = MagicMock()
    with tempfile.NamedTemporaryFile(delete=False, suffix=".db") as f:
        db_path = f.name

    try:
        svc = SmallCapResearchService(gem_service=gem_service, db_path=db_path)

        now = datetime.now(timezone.utc).isoformat()
        with svc._connect() as conn:
            conn.execute(
                "INSERT INTO small_cap_candidates VALUES (?,?,?,?,?,?)",
                ("SMLX", 1_000_000_000, 0.75, "Strong mover", json.dumps({"catalyst": "x"}), now),
            )

        results = svc.get_candidates(top_n=5)
        assert len(results) == 1
        assert results[0].ticker == "SMLX"
        assert results[0].momentum_score == 0.75
        gem_service.get_current_candidates.assert_not_called()
    finally:
        import os
        if os.path.exists(db_path):
            os.unlink(db_path)


def test_get_candidates_refreshes_when_cache_stale(monkeypatch) -> None:
    from unittest.mock import MagicMock, patch
    import json
    import tempfile
    from datetime import datetime, timezone, timedelta

    gem_service = MagicMock()
    gem_service.get_current_candidates.return_value = {
        "candidates": [{"ticker": "SMLX", "score": 0.8, "features": {}}]
    }
    with tempfile.NamedTemporaryFile(delete=False, suffix=".db") as f:
        db_path = f.name

    try:
        svc = SmallCapResearchService(gem_service=gem_service, db_path=db_path)

        stale = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
        with svc._connect() as conn:
            conn.execute(
                "INSERT INTO small_cap_candidates VALUES (?,?,?,?,?,?)",
                ("SMLX", 1_000_000_000, 0.75, "old", json.dumps({}), stale),
            )

        monkeypatch.setattr(svc, "discover", lambda: ["SMLX"])
        monkeypatch.setattr(svc, "_get_market_cap", lambda t: 1_000_000_000)

        # Monkeypatch the function inside the module before it's imported
        mock_thesis_func = lambda ticker, score, market_cap: {"quick_take": "ok", "catalyst": "", "risks": [], "entry_zone": "", "why_now": ""}
        monkeypatch.setattr(
            "mypeice.agents.investment.ai_synthesis.synthesize_gem_thesis",
            mock_thesis_func,
            raising=False,
        )

        results = svc.get_candidates(top_n=5)
        gem_service.get_current_candidates.assert_called_once()
        assert results[0].ticker == "SMLX"
    finally:
        import os
        if os.path.exists(db_path):
            os.unlink(db_path)


def test_get_candidates_returns_empty_on_failure(monkeypatch) -> None:
    from unittest.mock import MagicMock
    import tempfile

    gem_service = MagicMock()
    with tempfile.NamedTemporaryFile(delete=False, suffix=".db") as f:
        db_path = f.name

    try:
        svc = SmallCapResearchService(gem_service=gem_service, db_path=db_path)
        monkeypatch.setattr(svc, "discover", lambda: [])

        results = svc.get_candidates(top_n=5)
        assert results == []
    finally:
        import os
        if os.path.exists(db_path):
            os.unlink(db_path)


def test_synthesize_gem_thesis_returns_fallback_when_llm_unavailable(monkeypatch) -> None:
    import mypeice.agents.investment.ai_synthesis as synth
    monkeypatch.setattr(synth, "_call", lambda system, user, max_tokens=512: None)

    result = synth.synthesize_gem_thesis(ticker="SMLX", score=0.8, market_cap=1_500_000_000)

    assert result["quick_take"] == "No thesis available"
    assert result["catalyst"] == ""
    assert isinstance(result["risks"], list)
    assert result["entry_zone"] == ""
    assert result["why_now"] == ""


def test_synthesize_gem_thesis_parses_llm_json(monkeypatch) -> None:
    import json
    import mypeice.agents.investment.ai_synthesis as synth

    fake_response = json.dumps({
        "quick_take": "Accelerating revenue",
        "catalyst": "New product launch",
        "risks": ["Competition", "Debt"],
        "entry_zone": "$12-$15",
        "why_now": "Breakout above 52w high",
    })
    monkeypatch.setattr(synth, "_call", lambda system, user, max_tokens=512: fake_response)

    result = synth.synthesize_gem_thesis(ticker="SMLX", score=0.8, market_cap=1_500_000_000)

    assert result["quick_take"] == "Accelerating revenue"
    assert result["catalyst"] == "New product launch"
    assert result["risks"] == ["Competition", "Debt"]
    assert result["entry_zone"] == "$12-$15"
    assert result["why_now"] == "Breakout above 52w high"
