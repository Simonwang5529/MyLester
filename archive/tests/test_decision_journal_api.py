from __future__ import annotations

from fastapi.testclient import TestClient

from mypeice.api import main


class StubDecisionJournalLedger:
    def decision_journal_latest(self, *, limit: int = 100):
        return [{"ticker": "ALAB", "rank": 1, "top_factors": ["sector_flow"]}]

    def decision_journal_for_ticker(self, ticker: str, *, limit: int = 100):
        return [{"ticker": ticker.upper(), "selection_status": "selected"}]

    def decision_journal_outcomes(
        self,
        *,
        kind: str,
        horizon: str = "20d",
        limit: int = 50,
        rank_max: int = 1,
    ):
        return {
            "kind": kind,
            "horizon": horizon,
            "limit": limit,
            "rank_max": rank_max,
            "rows": [{"ticker": "ALAB"}],
        }

    def decision_journal_attribution(
        self,
        *,
        horizon: str = "20d",
        limit: int = 200,
        rank_max: int = 1,
    ):
        return {
            "horizon": horizon,
            "limit": limit,
            "rank_max": rank_max,
            "top1_failure_reasons": [{"reason": "rotation_leader_mismatch", "count": 1}],
        }


def test_decision_journal_api_routes_delegate_to_ledger(monkeypatch) -> None:
    monkeypatch.setattr(main, "agent_advice_ledger", StubDecisionJournalLedger())
    client = TestClient(main.app)

    latest = client.get("/investment/decision-journal/latest?limit=5")
    ticker = client.get("/investment/decision-journal/ALAB?limit=3")
    failures = client.get("/investment/decision-journal/failures?horizon=5d&limit=7&rank_max=2")
    winners = client.get("/investment/decision-journal/winners?horizon=20d&limit=9&rank_max=1")
    attribution = client.get("/investment/decision-journal/attribution?horizon=20d&limit=11&rank_max=2")

    assert latest.status_code == 200
    assert latest.json()[0]["ticker"] == "ALAB"
    assert ticker.status_code == 200
    assert ticker.json()[0]["ticker"] == "ALAB"
    assert failures.status_code == 200
    assert failures.json()["kind"] == "failures"
    assert failures.json()["horizon"] == "5d"
    assert failures.json()["rank_max"] == 2
    assert winners.status_code == 200
    assert winners.json()["kind"] == "winners"
    assert winners.json()["limit"] == 9
    assert attribution.status_code == 200
    assert attribution.json()["top1_failure_reasons"][0]["reason"] == "rotation_leader_mismatch"
    assert attribution.json()["rank_max"] == 2
