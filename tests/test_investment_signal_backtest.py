from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from mypeice.agents.investment.signal_backtest import SignalBacktestService
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.api import main


class SignalPriceProvider:
    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        symbol = ticker.upper()
        start = 100.0
        step = {
            "NVDA": 2.0,
            "MSFT": 1.0,
            "QQQ": 0.5,
        }.get(symbol, 0.2)
        return [
            {
                "ticker": symbol,
                "date": f"2026-01-{day:02d}",
                "close": round(start + step * (day - 1), 2),
            }
            for day in range(1, 32)
        ]


def _seed_event(store: InvestmentStore, ticker: str = "NVDA") -> None:
    with store.connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS market_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_date TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT '',
                source_url TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                event_type TEXT NOT NULL DEFAULT 'general_news',
                affected_tickers_json TEXT NOT NULL DEFAULT '[]',
                direction TEXT NOT NULL DEFAULT 'neutral',
                impact_score INTEGER NOT NULL DEFAULT 0,
                confidence TEXT NOT NULL DEFAULT 'low',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS event_impacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER NOT NULL,
                ticker TEXT NOT NULL,
                direction TEXT NOT NULL DEFAULT 'neutral',
                impact_score INTEGER NOT NULL DEFAULT 0,
                recommended_action TEXT NOT NULL DEFAULT 'monitor',
                reason TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(event_id) REFERENCES market_events(id)
            )
            """
        )
        cursor = conn.execute(
            """
            INSERT INTO market_events
                (event_date, source, title, event_type, affected_tickers_json,
                 direction, impact_score, confidence, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "2026-01-01",
                "Reuters",
                "Nvidia analyst raises target",
                "analyst_price_target",
                f'["{ticker}"]',
                "bullish",
                70,
                "medium",
                "2026-01-01T12:00:00+00:00",
            ),
        )
        conn.execute(
            """
            INSERT INTO event_impacts
                (event_id, ticker, direction, impact_score, recommended_action, reason)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (cursor.lastrowid, ticker, "bullish", 70, "watch", "Test event."),
        )


def test_signal_backtest_calculates_forward_alpha(tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "signals.sqlite3")
    _seed_event(store)
    service = SignalBacktestService(store=store, price_provider=SignalPriceProvider())  # type: ignore[arg-type]

    result = service.run_backtest(benchmark="QQQ")
    ranking = service.ranking(horizon="5d")

    assert result["signals_created"] == 1
    assert ranking[0]["ticker"] == "NVDA"
    assert ranking[0]["event_type"] == "analyst_price_target"
    assert ranking[0]["avg_alpha"] > 0
    assert ranking[0]["alpha_win_rate"] == 1.0
    assert ranking[0]["warning"] == "Small sample size"


def test_signal_backtest_skips_missing_price_data(tmp_path: Path) -> None:
    class EmptyPriceProvider:
        def get_price_range(
            self,
            ticker: str,
            start_date: str,
            end_date: str,
        ) -> list[dict[str, Any]]:
            return []

    store = InvestmentStore(tmp_path / "signals-empty.sqlite3")
    _seed_event(store)
    service = SignalBacktestService(store=store, price_provider=EmptyPriceProvider())  # type: ignore[arg-type]

    result = service.run_backtest()

    assert result["signals_created"] == 0
    assert result["signals_skipped"] == 1


def test_signal_backtest_api_endpoint(monkeypatch, tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "signals-api.sqlite3")
    _seed_event(store)
    service = SignalBacktestService(store=store, price_provider=SignalPriceProvider())  # type: ignore[arg-type]
    monkeypatch.setattr(main, "signal_backtest_service", service)
    client = TestClient(main.app)

    response = client.post("/investment/signals/backtest", json={"benchmark": "QQQ"})
    ranking = client.get("/investment/signals/ranking?horizon=5d")

    assert response.status_code == 200
    assert response.json()["signals_created"] == 1
    assert ranking.status_code == 200
    assert ranking.json()[0]["ticker"] == "NVDA"
