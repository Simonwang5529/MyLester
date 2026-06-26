from __future__ import annotations

from fastapi.testclient import TestClient

from mypeice.api import main


class StubWorldModelStore:
    def __init__(self) -> None:
        self.events_for_tickers_args = None
        self.active_events_args = None
        self.sympathy_edges_args = None
        self.observations_args = None

    def get_events_for_date(self, as_of: str) -> list[dict]:
        return [{"id": "evt1", "as_of": as_of, "event_type": "earnings"}]

    def get_events_for_tickers(
        self,
        tickers: list[str],
        *,
        as_of: str,
        days_back: int = 3,
    ) -> list[dict]:
        self.events_for_tickers_args = (tickers, as_of, days_back)
        return [{"id": "evt2", "affected_tickers": tickers, "as_of": as_of}]

    def get_active_events_for_tickers(
        self,
        tickers: list[str],
        *,
        as_of: str,
        days_back: int = 7,
    ) -> list[dict]:
        self.active_events_args = (tickers, as_of, days_back)
        return [{"id": "evt3", "affected_tickers": tickers, "lifecycle_state": "fresh"}]

    def get_observations(
        self,
        ticker: str,
        *,
        source_type: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        self.observations_args = (ticker, source_type, limit)
        return [{"id": "obs1", "ticker": ticker, "source_type": source_type or "news"}]

    def get_sympathy_edges(
        self,
        source_ticker: str,
        *,
        as_of: str,
        days_back: int = 3,
    ) -> list[dict]:
        self.sympathy_edges_args = (source_ticker, as_of, days_back)
        return [{"source_ticker": source_ticker, "affected_ticker": "MRVL"}]


def test_world_model_events_by_date(monkeypatch) -> None:
    store = StubWorldModelStore()
    monkeypatch.setattr(main, "_wm_store", store)
    client = TestClient(main.app)

    resp = client.get("/investment/world-model/events?as_of=2026-06-03")

    assert resp.status_code == 200
    assert resp.json()[0]["as_of"] == "2026-06-03"


def test_world_model_events_by_tickers(monkeypatch) -> None:
    store = StubWorldModelStore()
    monkeypatch.setattr(main, "_wm_store", store)
    client = TestClient(main.app)

    resp = client.get(
        "/investment/world-model/events?as_of=2026-06-03&tickers=nvda, qqq&days_back=5"
    )

    assert resp.status_code == 200
    assert store.events_for_tickers_args == (["NVDA", "QQQ"], "2026-06-03", 5)


def test_world_model_observations(monkeypatch) -> None:
    store = StubWorldModelStore()
    monkeypatch.setattr(main, "_wm_store", store)
    client = TestClient(main.app)

    resp = client.get(
        "/investment/world-model/observations?ticker=nvda&source_type=sec_filing&limit=500"
    )

    assert resp.status_code == 200
    assert store.observations_args == ("NVDA", "sec_filing", 200)


def test_world_model_active_events_by_tickers(monkeypatch) -> None:
    store = StubWorldModelStore()
    monkeypatch.setattr(main, "_wm_store", store)
    client = TestClient(main.app)

    resp = client.get("/investment/world-model/active-events?tickers=avgo,mrvl&days_back=50")

    assert resp.status_code == 200
    assert resp.json()[0]["lifecycle_state"] == "fresh"
    assert store.active_events_args[0] == ["AVGO", "MRVL"]
    assert store.active_events_args[2] == 30


def test_world_model_sympathy_edges(monkeypatch) -> None:
    store = StubWorldModelStore()
    monkeypatch.setattr(main, "_wm_store", store)
    client = TestClient(main.app)

    resp = client.get("/investment/world-model/sympathy-edges?source_ticker=avgo&as_of=2026-06-03")

    assert resp.status_code == 200
    assert resp.json()[0]["affected_ticker"] == "MRVL"
    assert store.sympathy_edges_args == ("AVGO", "2026-06-03", 3)
