from __future__ import annotations

from mypeice.agents.investment.opportunity_evidence import CandidateSeed, CandidateSource

_SOURCE_CONFIDENCE = {
    "holdings": 1.0,
    "watchlist": 0.8,
    "dynamic_universe": 0.7,
    "dynamic_core": 0.75,
    "alpha_radar": 0.7,
    "world_model": 0.6,
    "sympathy": 0.5,
    "theme_event": 0.55,
    "market_mover": 0.65,
    "obscure_breakout": 0.7,
    "manual": 0.8,
}


class CandidateUniverseBuilder:
    """Assembles a deduplicated list of CandidateSeeds from multiple market sources.

    Pure orchestration: callers pass pre-fetched data. No I/O here.
    """

    def build(
        self,
        *,
        holdings: list[str],
        watchlist: list[str],
        radar_tickers: list[str],
        world_model_tickers: list[str],
        sympathy_tickers: list[str],
        dynamic_universe_tickers: list[str] | None = None,
        dynamic_core_tickers: list[str] | None = None,
        theme_event_tickers: list[str] | None = None,
        market_mover_tickers: list[str] | None = None,
        obscure_breakout_tickers: list[str] | None = None,
        manual_tickers: list[str] | None = None,
    ) -> list[CandidateSeed]:
        """Return deduplicated CandidateSeeds with source metadata.

        If the same ticker appears in multiple sources, sources are merged into
        a single CandidateSeed so the grader sees the full provenance.
        """
        sources_by_ticker: dict[str, list[CandidateSource]] = {}

        def _add(ticker: str, source: str, reason: str) -> None:
            t = ticker.upper().strip()
            if not t:
                return
            sources_by_ticker.setdefault(t, []).append(
                CandidateSource(
                    source=source,
                    reason=reason,
                    confidence=_SOURCE_CONFIDENCE.get(source, 0.5),
                )
            )

        for t in holdings:
            _add(t, "holdings", "currently held in portfolio")

        for t in watchlist:
            _add(t, "watchlist", "user watchlist priority")

        for t in dynamic_universe_tickers or []:
            _add(t, "dynamic_universe", "emotion dynamic universe bridge")

        for t in dynamic_core_tickers or []:
            _add(t, "dynamic_core", "dynamic core leadership candidate")

        for t in radar_tickers:
            _add(t, "alpha_radar", "alpha radar explosive candidate")

        for t in world_model_tickers:
            _add(t, "world_model", "world model interpreted event")

        for t in sympathy_tickers:
            _add(t, "sympathy", "sympathy / sector read-through")

        for t in theme_event_tickers or []:
            _add(t, "theme_event", "theme-level event affected ticker")

        for t in market_mover_tickers or []:
            _add(t, "market_mover", "new market mover / relative-volume leader")

        for t in obscure_breakout_tickers or []:
            _add(t, "obscure_breakout", "small-name breakout probe")

        for t in manual_tickers or []:
            _add(t, "manual", "manual candidate override")

        return [
            CandidateSeed(ticker=ticker, sources=sources)
            for ticker, sources in sources_by_ticker.items()
        ]
