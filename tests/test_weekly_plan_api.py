from __future__ import annotations

from fastapi.testclient import TestClient

from mypeice.api import main


class StubWeeklyPlanService:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "as_of": "2026-06-06",
            "generated_at": "2026-06-06T12:00:00+00:00",
            "actions": {"action_items": []},
            "opportunities": [],
        }


class StubBrokerAgent:
    def sync_all(self):
        return {"status": "ok"}

    def reconcile_to_portfolio(self):
        return {"status": "ok"}

    def get_balance(self):
        return {"cash_available": 2500}

    def get_status(self):
        return {"connected": True, "read_only": True}


class StubEntryTimingService:
    def refresh(self, **kwargs):
        return {"recommendations": [], "summary": "ok"}


class StubRecorder:
    def record_weekly_plan(self, plan, *, source: str, entry_timing=None):
        return {"status": "recorded", "source": source}


class StubLedger:
    def record_weekly_plan(self, plan, *, source: str, relative_strength=None, entry_timing=None):
        return {"status": "recorded", "source": source}


def test_weekly_plan_refresh_prices_forces_full_live_mode(monkeypatch) -> None:
    svc = StubWeeklyPlanService()
    monkeypatch.setattr(main, "weekly_plan_service", svc)
    monkeypatch.setattr(main, "_wm_analysis_recorder", StubRecorder())
    monkeypatch.setattr(main, "agent_advice_ledger", StubLedger())

    client = TestClient(main.app)
    response = client.post(
        "/investment/weekly-plan",
        json={"refresh_prices": True, "fast_mode": True},
    )

    assert response.status_code == 200
    assert svc.calls[0]["refresh_prices"] is True
    assert svc.calls[0]["fast_mode"] is False


def test_weekly_plan_default_stays_fast_for_light_dashboard_refresh(monkeypatch) -> None:
    svc = StubWeeklyPlanService()
    monkeypatch.setattr(main, "weekly_plan_service", svc)
    monkeypatch.setattr(main, "_wm_analysis_recorder", StubRecorder())
    monkeypatch.setattr(main, "agent_advice_ledger", StubLedger())

    client = TestClient(main.app)
    response = client.post("/investment/weekly-plan", json={})

    assert response.status_code == 200
    assert svc.calls[0]["refresh_prices"] is False
    assert svc.calls[0]["fast_mode"] is True


def test_weekly_plan_alias_preserves_weekly_plan_source(monkeypatch) -> None:
    svc = StubWeeklyPlanService()
    monkeypatch.setattr(main, "weekly_plan_service", svc)
    monkeypatch.setattr(main, "_wm_analysis_recorder", StubRecorder())
    monkeypatch.setattr(main, "agent_advice_ledger", StubLedger())

    client = TestClient(main.app)
    response = client.post("/investment/weekly-plan", json={})

    assert response.status_code == 200
    assert svc.calls[0]["plan_source"] == "weekly_plan"
    payload = response.json()
    assert payload["world_model_record"]["source"] == "weekly_plan"
    assert payload["agent_advice_record"]["source"] == "weekly_plan"


def test_daily_plan_passes_ranking_mode_to_service(monkeypatch) -> None:
    svc = StubWeeklyPlanService()
    monkeypatch.setattr(main, "weekly_plan_service", svc)
    monkeypatch.setattr(main, "_wm_analysis_recorder", StubRecorder())
    monkeypatch.setattr(main, "agent_advice_ledger", StubLedger())

    client = TestClient(main.app)
    response = client.post("/investment/daily-plan", json={"ranking_mode": "NEXTGEN"})

    assert response.status_code == 200
    assert svc.calls[0]["ranking_mode"] == "NEXTGEN"


def test_daily_plan_defaults_to_nextgen_ranking_mode(monkeypatch) -> None:
    svc = StubWeeklyPlanService()
    monkeypatch.setattr(main, "weekly_plan_service", svc)
    monkeypatch.setattr(main, "_wm_analysis_recorder", StubRecorder())
    monkeypatch.setattr(main, "agent_advice_ledger", StubLedger())

    client = TestClient(main.app)
    response = client.post("/investment/daily-plan", json={})

    assert response.status_code == 200
    assert svc.calls[0]["ranking_mode"] == "NEXTGEN"


def test_sync_analysis_passes_broker_sync_analysis_source_to_plan(monkeypatch) -> None:
    svc = StubWeeklyPlanService()
    monkeypatch.setattr(main, "weekly_plan_service", svc)
    monkeypatch.setattr(main, "broker_agent", StubBrokerAgent())
    monkeypatch.setattr(main, "entry_timing_service", StubEntryTimingService())
    monkeypatch.setattr(main, "_wm_analysis_recorder", StubRecorder())
    monkeypatch.setattr(main, "agent_advice_ledger", StubLedger())

    result = main._run_broker_sync_analysis(
        main.BrokerSyncAnalyzeRequest(
            refresh_prices=False,
            reconcile_broker=False,
            gem_top_n=3,
            lookback_days=90,
            ranking_mode="HYBRID",
        )
    )

    assert svc.calls[0]["plan_source"] == "broker_sync_analysis"
    assert svc.calls[0]["ranking_mode"] == "HYBRID"
    assert result["world_model_record"]["source"] == "broker_sync_analysis"
    assert result["agent_advice_record"]["source"] == "broker_sync_analysis"


def test_sync_analysis_defaults_to_nextgen_ranking_mode(monkeypatch) -> None:
    svc = StubWeeklyPlanService()
    monkeypatch.setattr(main, "weekly_plan_service", svc)
    monkeypatch.setattr(main, "broker_agent", StubBrokerAgent())
    monkeypatch.setattr(main, "entry_timing_service", StubEntryTimingService())
    monkeypatch.setattr(main, "_wm_analysis_recorder", StubRecorder())
    monkeypatch.setattr(main, "agent_advice_ledger", StubLedger())

    result = main._run_broker_sync_analysis(
        main.BrokerSyncAnalyzeRequest(
            refresh_prices=False,
            reconcile_broker=False,
            gem_top_n=3,
            lookback_days=90,
        )
    )

    assert svc.calls[0]["ranking_mode"] == "NEXTGEN"
    assert result["world_model_record"]["source"] == "broker_sync_analysis"
