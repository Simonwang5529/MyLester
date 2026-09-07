"""Map earnings events into same-industry trading candidates.

The source ticker is a signal probe, not an automatic trade. This module turns
earnings news into a focused sympathy universe that the intraday desk can test
against price action.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SympathyCandidate:
    ticker: str
    relationship: str
    theme_match: tuple[str, ...]
    directness_score: float
    read_through: str


_AVGO_CANDIDATES: tuple[SympathyCandidate, ...] = (
    SympathyCandidate(
        "AVGO",
        "source_event_ticker",
        ("ai_custom_silicon", "networking", "hyperscaler_capex"),
        1.0,
        "Source of the earnings signal; only trade if the open action confirms institutions are still buying.",
    ),
    SympathyCandidate(
        "MRVL",
        "custom_silicon_and_networking_peer",
        ("ai_custom_silicon", "networking", "hyperscaler_capex"),
        0.92,
        "Direct read-through from custom AI silicon and networking demand.",
    ),
    SympathyCandidate(
        "CRDO",
        "ai_connectivity_peer",
        ("networking", "data_center_connectivity"),
        0.86,
        "High-beta AI connectivity peer; can move if AVGO confirms data-center networking strength.",
    ),
    SympathyCandidate(
        "ANET",
        "data_center_networking_peer",
        ("networking", "hyperscaler_capex"),
        0.84,
        "Networking infrastructure read-through from hyperscaler AI buildout.",
    ),
    SympathyCandidate(
        "NVDA",
        "ai_compute_leader",
        ("ai_compute", "hyperscaler_capex"),
        0.76,
        "Large-cap AI compute read-through; less direct but confirms broad AI demand.",
    ),
    SympathyCandidate(
        "AMD",
        "ai_compute_competitor",
        ("ai_compute", "ai_custom_silicon"),
        0.72,
        "Adjacent AI compute read-through; needs its own price confirmation.",
    ),
    SympathyCandidate(
        "ARM",
        "chip_architecture_read_through",
        ("ai_custom_silicon", "semiconductor_ip"),
        0.66,
        "Architecture and custom silicon sentiment read-through.",
    ),
    SympathyCandidate(
        "TSM",
        "foundry_supply_chain",
        ("semiconductor_supply_chain", "ai_custom_silicon"),
        0.64,
        "Supply-chain read-through from custom silicon volume.",
    ),
    SympathyCandidate(
        "VRT",
        "data_center_power_infrastructure",
        ("hyperscaler_capex", "data_center_infrastructure"),
        0.62,
        "Infrastructure read-through if the market emphasizes AI data-center buildout.",
    ),
    SympathyCandidate(
        "SMCI",
        "ai_server_infrastructure",
        ("data_center_infrastructure", "ai_compute"),
        0.58,
        "Higher-risk infrastructure read-through; must prove liquidity and price control intraday.",
    ),
    SympathyCandidate(
        "DELL",
        "ai_server_infrastructure",
        ("data_center_infrastructure", "ai_compute"),
        0.55,
        "Enterprise AI server read-through when the event expands beyond chips.",
    ),
    SympathyCandidate(
        "HPE",
        "enterprise_ai_infrastructure",
        ("data_center_infrastructure", "enterprise_ai"),
        0.50,
        "Lower-directness enterprise AI infrastructure read-through.",
    ),
    SympathyCandidate(
        "ORCL",
        "ai_cloud_capacity",
        ("hyperscaler_capex", "cloud_ai_capacity"),
        0.48,
        "Cloud capacity read-through; useful when the event is about AI demand rather than chip margins.",
    ),
)


_SOURCE_MAP: dict[str, tuple[SympathyCandidate, ...]] = {
    "AVGO": _AVGO_CANDIDATES,
}


class EarningsSympathyMapper:
    """Convert source earnings events into tradeable sympathy watchlists."""

    def map_earnings_event(
        self,
        source_ticker: str,
        *,
        event_text: str | None = None,
        portfolio_tickers: list[str] | None = None,
        wm_store: Any | None = None,
        as_of: str | None = None,
    ) -> dict[str, Any]:
        from datetime import datetime, timezone

        today = as_of or datetime.now(timezone.utc).date().isoformat()
        ticker = self._normalize(source_ticker)
        candidates = _SOURCE_MAP.get(ticker, self._generic_candidates(ticker))
        portfolio = {self._normalize(item) for item in (portfolio_tickers or [])}
        themes = self._infer_themes(ticker, event_text)

        mapped = [
            {
                "ticker": candidate.ticker,
                "portfolio_role": "active_profit",
                "objective": "near_term_profit",
                "relationship": candidate.relationship,
                "theme_match": list(candidate.theme_match),
                "directness_score": candidate.directness_score,
                "read_through": candidate.read_through,
                "existing_exposure": candidate.ticker in portfolio,
                "decision_basis": (
                    "Earnings read-through candidate; only eligible if intraday price/volume confirms "
                    "the market is buying the theme."
                ),
                "invalidators": [
                    "source ticker gives back the opening strength",
                    "candidate fails to hold opening range or VWAP",
                    "volume does not expand versus normal intraday activity",
                    "sector peers reject the same theme",
                ],
                "time_horizon": "intraday_to_1-2d",
            }
            for candidate in candidates
        ]

        if wm_store is not None:
            for candidate in candidates:
                try:
                    wm_store.save_sympathy_edge(
                        source_ticker=ticker,
                        affected_ticker=candidate.ticker,
                        mechanism=candidate.relationship,
                        confidence=candidate.directness_score,
                        as_of=today,
                        directness_score=candidate.directness_score,
                        themes=list(candidate.theme_match),
                        read_through=candidate.read_through,
                        source_event_id=None,
                    )
                except Exception:
                    pass

        mapped.sort(
            key=lambda item: (
                0 if item["ticker"] == ticker else 1,
                -float(item["directness_score"]),
                item["ticker"],
            )
        )

        return {
            "source_ticker": ticker,
            "event_type": "earnings_sympathy",
            "principle": (
                "The earnings ticker is an industry signal source, not an automatic buy. "
                "Trade the best confirmed vehicle, which may be a peer."
            ),
            "industry_signal": {
                "themes": themes,
                "money_type": "institutional",
                "expected_mechanism": "earnings_read_through_sector_rotation",
            },
            "source_trade_warning": (
                f"{ticker} can be traded only after open-price confirmation; a strong report alone is not an entry."
            ),
            "ranking_rules": [
                "directness of read-through",
                "clear intraday price/volume confirmation",
                "not already overextended at the open",
                "risk/reward versus the source ticker",
                "portfolio exposure already carried in the same theme",
            ],
            "sympathy_candidates": mapped,
            "radar_watchlist": self.sympathy_watchlist_for(ticker, event_text=event_text),
        }

    def sympathy_watchlist_for(self, source_ticker: str, *, event_text: str | None = None) -> list[str]:
        ticker = self._normalize(source_ticker)
        candidates = _SOURCE_MAP.get(ticker, self._generic_candidates(ticker))
        ordered = sorted(candidates, key=lambda item: (item.ticker == ticker, -item.directness_score))
        return self._unique([item.ticker for item in ordered])

    def _generic_candidates(self, ticker: str) -> tuple[SympathyCandidate, ...]:
        return (
            SympathyCandidate(
                ticker,
                "source_event_ticker",
                ("earnings",),
                1.0,
                "Source of the earnings signal; requires open-price confirmation.",
            ),
        )

    def _infer_themes(self, ticker: str, event_text: str | None) -> list[str]:
        text = (event_text or "").lower()
        themes: list[str] = []
        if ticker == "AVGO":
            themes.extend(["ai_custom_silicon", "networking", "hyperscaler_capex"])
        keyword_map = {
            "ai": "ai_demand",
            "asic": "ai_custom_silicon",
            "custom silicon": "ai_custom_silicon",
            "network": "networking",
            "ethernet": "networking",
            "hyperscaler": "hyperscaler_capex",
            "data center": "data_center_infrastructure",
            "datacenter": "data_center_infrastructure",
            "margin": "margin_guide",
            "guidance": "guidance_revision",
        }
        for keyword, theme in keyword_map.items():
            if keyword in text:
                themes.append(theme)
        return self._unique_strings(themes or ["earnings_read_through"])

    def _normalize(self, ticker: str) -> str:
        return str(ticker or "").upper().strip()

    def _unique(self, tickers: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for ticker in tickers:
            normalized = self._normalize(ticker)
            if normalized and normalized not in seen:
                seen.add(normalized)
                result.append(normalized)
        return result

    def _unique_strings(self, values: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for value in values:
            normalized = str(value or "").strip()
            if normalized and normalized not in seen:
                seen.add(normalized)
                result.append(normalized)
        return result
