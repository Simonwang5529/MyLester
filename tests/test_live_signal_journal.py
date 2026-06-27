from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from mypeice.agents.investment.live_signal_journal import LiveSignalJournalService
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.api import main


class StubGemService:
    def get_current_candidates(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "as_of": date.today().isoformat(),
            "candidates": [
                {
                    "ticker": "NVDA",
                    "score": 91.5,
                    "features": {
                        "momentum_21d_pct": 15.2,
                        "momentum_63d_pct": 42.0,
                    },
                }
            ],
        }


class StubCollector:
    coverage_report = {"sources_ok": 1, "warning_sources": []}

    def collect_all(self) -> list[dict[str, Any]]:
        return [
            {
                "title": "Nvidia rallies on new chip demand",
                "source": "Example News",
                "url": "https://example.com/nvda",
                "published_at": "2026-06-01T12:00:00+00:00",
                "summary": "Demand looks strong.",
                "sentiment": "bullish",
                "primary_ticker": "NVDA",
                "collection_source": "ticker_rss",
            },
            {
                "title": "NVDA 4 filing",
                "source": "SEC EDGAR",
                "url": "https://www.sec.gov/example",
                "published_at": "2026-06-01T00:00:00+00:00",
                "summary": "Recent Form 4.",
                "sentiment": "neutral",
                "primary_ticker": "NVDA",
                "collection_source": "edgar_form4",
                "event_type": "insider_trade",
                "filing_date": "2026-06-01",
                "sec_form": "4",
            },
        ]


class JournalPriceProvider:
    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        start = date.fromisoformat(start_date)
        step = 2.0 if ticker.upper() == "NVDA" else 0.5
        return [
            {
                "ticker": ticker.upper(),
                "date": (start + timedelta(days=i)).isoformat(),
                "close": round(100 + step * i, 2),
            }
            for i in range(75)
        ]


def test_live_signal_journal_captures_signal_with_context(tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "journal.sqlite3")
    service = LiveSignalJournalService(
        store=store,
        price_provider=JournalPriceProvider(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        collector=StubCollector(),  # type: ignore[arg-type]
    )

    result = service.capture(top_n=1, exclude_owned=False)
    latest = service.latest()

    assert result["signals_captured"] == 1
    assert latest[0]["ticker"] == "NVDA"
    assert latest[0]["score"] == 91.5
    assert latest[0]["news_event_count"] == 1
    assert latest[0]["sec_event_count"] == 1
    assert len(latest[0]["context_json"]) == 2


def test_live_signal_journal_updates_forward_outcomes(tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "journal-outcomes.sqlite3")
    service = LiveSignalJournalService(
        store=store,
        price_provider=JournalPriceProvider(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        collector=StubCollector(),  # type: ignore[arg-type]
    )
    service.capture(top_n=1, exclude_owned=False)

    result = service.update_outcomes(benchmark="QQQ")
    latest = service.latest()

    assert result["signals_updated"] == 1
    assert latest[0]["alpha_20d"] is not None
    assert latest[0]["alpha_20d"] > 0


def test_live_signal_journal_api_endpoints(monkeypatch, tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "journal-api.sqlite3")
    service = LiveSignalJournalService(
        store=store,
        price_provider=JournalPriceProvider(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        collector=StubCollector(),  # type: ignore[arg-type]
    )
    monkeypatch.setattr(main, "live_signal_journal_service", service)
    client = TestClient(main.app)

    capture = client.post("/investment/live-signals/capture", json={"top_n": 1})
    latest = client.get("/investment/live-signals/latest")
    outcomes = client.post("/investment/live-signals/outcomes", json={"benchmark": "QQQ"})

    assert capture.status_code == 200
    assert capture.json()["signals_captured"] == 1
    assert latest.status_code == 200
    assert latest.json()[0]["ticker"] == "NVDA"
    assert outcomes.status_code == 200
    assert outcomes.json()["signals_updated"] == 1
