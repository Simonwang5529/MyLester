from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Protocol


@dataclass(frozen=True)
class ClusterConfig:
    window_days: int = 30
    min_distinct_insiders: int = 3
    min_cluster_value_usd: float = 200_000.0
    min_market_cap: float = 300_000_000.0
    min_adv_dollar: float = 1_000_000.0


@dataclass(frozen=True)
class UniverseSnapshot:
    ticker: str
    market_cap: float
    adv_dollar: float
    sector_etf: str
    sector_source: str
    sector_unknown: bool


@dataclass(frozen=True)
class InsiderPurchase:
    ticker: str
    cik: str
    insider_name: str
    role: str
    transaction_code: str
    transaction_date: date
    accepted_at: datetime
    shares: float
    price: float
    value_usd: float
    accession: str
    filing_url: str
    is_officer_or_director: bool
    is_ten_percent_owner: bool

    def to_json_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["transaction_date"] = self.transaction_date.isoformat()
        payload["accepted_at"] = self.accepted_at.isoformat()
        return payload

    @classmethod
    def from_json_dict(cls, payload: Mapping[str, object]) -> InsiderPurchase:
        return cls(
            ticker=str(payload["ticker"]),
            cik=str(payload["cik"]),
            insider_name=str(payload["insider_name"]),
            role=str(payload["role"]),
            transaction_code=str(payload["transaction_code"]),
            transaction_date=date.fromisoformat(str(payload["transaction_date"])),
            accepted_at=datetime.fromisoformat(str(payload["accepted_at"])),
            shares=float(payload["shares"]),
            price=float(payload["price"]),
            value_usd=float(payload["value_usd"]),
            accession=str(payload["accession"]),
            filing_url=str(payload["filing_url"]),
            is_officer_or_director=bool(payload["is_officer_or_director"]),
            is_ten_percent_owner=bool(payload["is_ten_percent_owner"]),
        )


@dataclass(frozen=True)
class InsiderClusterEvent:
    event_id: str
    ticker: str
    cik: str
    cluster_asof_date: date
    latest_purchase_date: date
    n_insiders: int
    insiders: list[str]
    roles: list[str]
    total_value_usd: float
    cluster_value_bps_mcap: float | None
    sector_etf: str
    sector_source: str
    sector_unknown: bool
    entry_ref_price: float | None
    source_accession: list[str]
    source_timestamp: str
    capture_timestamp: str
    fwd_1d: float | None = None
    fwd_5d: float | None = None
    fwd_21d: float | None = None
    fwd_63d: float | None = None
    excess_vs_sector_1d: float | None = None
    excess_vs_sector_5d: float | None = None
    excess_vs_sector_21d: float | None = None
    excess_vs_sector_63d: float | None = None
    excess_vs_spy_1d: float | None = None
    excess_vs_spy_5d: float | None = None
    excess_vs_spy_21d: float | None = None
    excess_vs_spy_63d: float | None = None

    def to_json_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["cluster_asof_date"] = self.cluster_asof_date.isoformat()
        payload["latest_purchase_date"] = self.latest_purchase_date.isoformat()
        return payload


class PriceProvider(Protocol):
    def open_on_or_after(self, ticker: str, day: date) -> tuple[date, float] | None: ...

    def close_after_trading_days(
        self, ticker: str, start_day: date, trading_days: int
    ) -> tuple[date, float] | None: ...
