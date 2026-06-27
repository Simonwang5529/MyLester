from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.sentiment_catalyst import CatalystScanner
from mypeice.agents.investment.sentiment_divergence import SentimentDivergenceAgent
from mypeice.agents.investment.sentiment_entry import EntryEngine
from mypeice.agents.investment.sentiment_models import SentimentHarvestRun
from mypeice.agents.investment.sentiment_ranker import PremarketRanker
from mypeice.agents.investment.sentiment_regime import MarketRegimeAgent
from mypeice.agents.investment.sentiment_universe import FULL_TRADABLE_UNIVERSE

_SPY = "SPY"


class SentimentHarvester:
    """Orchestrates all 5 sentiment layers in sequence.

    All sub-components are constructor-injected so they can be mocked in tests
    or swapped at runtime. Defaults to real implementations.
    """

    def __init__(
        self,
        regime_agent: MarketRegimeAgent | None = None,
        catalyst_scanner: CatalystScanner | None = None,
        divergence_agent: SentimentDivergenceAgent | None = None,
        ranker: PremarketRanker | None = None,
        entry_engine: EntryEngine | None = None,
        price_service: PriceService | None = None,
        universe: list[str] | None = None,
    ) -> None:
        self.price_service = price_service or PriceService()
        self.regime_agent = regime_agent or MarketRegimeAgent(
            price_service=self.price_service,
        )
        self.catalyst_scanner = catalyst_scanner or CatalystScanner()
        self.divergence_agent = divergence_agent or SentimentDivergenceAgent()
        self.ranker = ranker or PremarketRanker()
        self.entry_engine = entry_engine or EntryEngine(
            price_service=self.price_service,
        )
        self.universe = universe or FULL_TRADABLE_UNIVERSE

    def run(self, as_of: str | None = None) -> SentimentHarvestRun:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        generated_at = datetime.now(timezone.utc).isoformat()

        regime = self.regime_agent.run(as_of=today)
        if not regime.trade_allowed:
            return SentimentHarvestRun(
                as_of=today,
                generated_at=generated_at,
                regime=regime,
            )

        catalysts = self.catalyst_scanner.scan(universe=self.universe, as_of=today)

        divergences = []
        for cat in catalysts:
            stats = self._fetch_premarket_stats(cat.ticker)
            div = self.divergence_agent.analyze(cat, **stats)
            divergences.append(div)

        ranked = self.ranker.rank(divergences, catalysts, top_n=5)

        entry_signals = []
        for rank in ranked:
            signal = self.entry_engine.evaluate(rank.ticker, regime, rank, as_of=today)
            entry_signals.append(signal)

        return SentimentHarvestRun(
            as_of=today,
            generated_at=generated_at,
            regime=regime,
            catalysts=catalysts,
            divergences=divergences,
            ranked=ranked,
            entry_signals=entry_signals,
        )

    def _fetch_premarket_stats(self, ticker: str) -> dict[str, Any]:
        change_pct, curr_volume = 0.0, 0
        try:
            quote = self.price_service.get_current_price(ticker)
            change_pct = float(quote.get("change_pct") or 0.0) / 100
            curr_volume = int(quote.get("volume") or 0)
        except Exception:
            pass

        rel_vol = 1.0
        try:
            today = date.today().isoformat()
            start = (date.today() - timedelta(days=30)).isoformat()
            rows = self.price_service.get_price_range(ticker, start, today)
            if rows:
                avg_vol = sum(r["volume"] for r in rows) / len(rows)
                rel_vol = curr_volume / avg_vol if avg_vol > 0 else 1.0
        except Exception:
            pass

        sector_return_pct = 0.0
        try:
            spy = self.price_service.get_current_price(_SPY)
            sector_return_pct = float(spy.get("change_pct") or 0.0) / 100
        except Exception:
            pass

        return {
            "premarket_return_pct": change_pct,
            "relative_volume": rel_vol,
            "gap_size_pct": abs(change_pct),
            "sector_return_pct": sector_return_pct,
        }
