from __future__ import annotations

import pathlib
import tempfile

from mypeice.agents.investment.macro_event_backfill import (
    MacroBackfillRelease,
    MacroBackfillTrainer,
)
from mypeice.agents.investment.macro_event_engine import MacroEventEngine, MacroEventStore
from mypeice.agents.investment.storage import InvestmentStore


class FakeReactionProvider:
    def reactions_for_release(
        self,
        *,
        released_at: str,
        tickers: list[str],
    ) -> dict[str, dict[str, float]]:
        return {
            ticker: {
                "5m": 0.1,
                "30m": 0.2,
                "1d": 0.3,
                "5d": 0.4,
            }
            for ticker in tickers
        }


def test_macro_backfill_trainer_records_events_and_all_horizons() -> None:
    tmp = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(tmp) / "macro.db")
    store = MacroEventStore(store=base)
    engine = MacroEventEngine(store=store)
    trainer = MacroBackfillTrainer(engine=engine, reaction_provider=FakeReactionProvider())

    result = trainer.train(
        [
            MacroBackfillRelease(
                event_type="CPI",
                released_at="2026-05-12T08:30:00-04:00",
                actual_value=3.8,
                consensus_value=3.7,
                previous_value=3.3,
                source="test",
            )
        ]
    )

    assert result["events_trained"] == 1
    assert result["reaction_rows_saved"] == 20
    assert result["errors"] == []
    assert result["events"][0]["classification"] == "hotter_than_expected"
    assert len(store.market_reactions(event_id=result["events"][0]["event_id"])) == 20
