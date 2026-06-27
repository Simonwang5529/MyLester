from __future__ import annotations

from fastapi.testclient import TestClient

from mypeice.api import main


class StubExperienceReplayService:
    def patterns(self, *, min_sample_size: int = 1, limit: int = 200):
        return [{"pattern_key": "riskoff_rotationmismatch_medium_high_strong", "sample_count": 22}]

    def best_patterns(self, *, min_sample_size: int = 1, limit: int = 50, eligible_only: bool = False):
        return [{"pattern_key": "best_pattern", "eligible_for_ranking": int(eligible_only)}]

    def worst_patterns(self, *, min_sample_size: int = 1, limit: int = 50, eligible_only: bool = False):
        return [{"pattern_key": "worst_pattern", "eligible_for_ranking": int(eligible_only)}]

    def pattern(self, pattern_key: str):
        if pattern_key == "missing":
            return None
        return {"pattern_key": pattern_key, "sample_count": 30}

    def patterns_for_context(self, context_key: str):
        return [{"context_key": context_key}]

    def replay_probe(self, context, *, min_sample_size: int = 5):
        return {"decision": {"context_key": "RiskOff|RotationMismatch|Medium|High|Strong"}}


class StubRegimeRouterService:
    def latest(self, *, limit: int = 20):
        return [{"active_pipeline": "defense_pipeline", "market_regime": "RiskOff"}]


def test_experience_pattern_and_router_routes(monkeypatch) -> None:
    monkeypatch.setattr(main, "experience_replay_service", StubExperienceReplayService())
    monkeypatch.setattr(main, "regime_router_service", StubRegimeRouterService())
    client = TestClient(main.app)

    patterns = client.get("/investment/experience/patterns?min_sample_size=5&limit=10")
    best = client.get("/investment/experience/patterns/best?eligible_only=true")
    worst = client.get("/investment/experience/patterns/worst?eligible_only=true")
    detail = client.get("/investment/experience/patterns/best_pattern")
    latest = client.get("/investment/regime-router/latest?limit=1")

    assert patterns.status_code == 200
    assert patterns.json()[0]["sample_count"] == 22
    assert best.status_code == 200
    assert best.json()[0]["pattern_key"] == "best_pattern"
    assert worst.json()[0]["pattern_key"] == "worst_pattern"
    assert detail.status_code == 200
    assert detail.json()["sample_count"] == 30
    assert latest.status_code == 200
    assert latest.json()[0]["active_pipeline"] == "defense_pipeline"


def test_experience_pattern_detail_404(monkeypatch) -> None:
    monkeypatch.setattr(main, "experience_replay_service", StubExperienceReplayService())
    client = TestClient(main.app)

    missing = client.get("/investment/experience/patterns/missing")
    assert missing.status_code == 404
