from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import date, datetime, timezone

from mypeice.satellite.insider.models import (
    ClusterConfig,
    InsiderClusterEvent,
    InsiderPurchase,
    UniverseSnapshot,
)

DEFAULT_CLUSTER_CONFIG = ClusterConfig()


def apply_universe_filter(
    records: list[InsiderPurchase],
    metadata: Mapping[str, UniverseSnapshot],
    config: ClusterConfig | None = None,
) -> list[InsiderPurchase]:
    config = config or DEFAULT_CLUSTER_CONFIG
    result: list[InsiderPurchase] = []
    for purchase in records:
        snapshot = metadata.get(purchase.ticker.upper())
        if snapshot is None:
            continue
        if snapshot.market_cap < config.min_market_cap:
            continue
        if snapshot.adv_dollar < config.min_adv_dollar:
            continue
        if purchase.transaction_code != "P":
            continue
        if not purchase.is_officer_or_director:
            continue
        if purchase.is_ten_percent_owner:
            continue
        result.append(purchase)
    return result


def detect_clusters(
    purchases: list[InsiderPurchase],
    asof: date,
    metadata: Mapping[str, UniverseSnapshot] | None = None,
    config: ClusterConfig | None = None,
) -> list[InsiderClusterEvent]:
    config = config or DEFAULT_CLUSTER_CONFIG
    metadata = metadata or {}
    filtered = apply_universe_filter(purchases, metadata, config)
    by_ticker: dict[str, list[InsiderPurchase]] = {}
    for purchase in filtered:
        if purchase.accepted_at.date() > asof:
            continue
        if (asof - purchase.accepted_at.date()).days > config.window_days:
            continue
        by_ticker.setdefault(purchase.ticker.upper(), []).append(purchase)

    events: list[InsiderClusterEvent] = []
    for ticker, rows in sorted(by_ticker.items()):
        insiders = sorted({row.insider_name for row in rows})
        total = sum(row.value_usd for row in rows)
        if len(insiders) < config.min_distinct_insiders or total < config.min_cluster_value_usd:
            continue
        third_acceptance = _third_distinct_insider_acceptance(
            rows,
            min_distinct_insiders=config.min_distinct_insiders,
        )
        if third_acceptance is None or third_acceptance.date() != asof:
            continue
        cluster_asof_date = third_acceptance.date()
        accessions = sorted({row.accession for row in rows})
        accession_hash = hashlib.sha1("|".join(accessions).encode("utf-8")).hexdigest()[:12]
        snapshot = metadata.get(ticker)
        market_cap = snapshot.market_cap if snapshot else None
        sector_etf = snapshot.sector_etf if snapshot else "SPY"
        sector_source = snapshot.sector_source if snapshot else "fallback_spy"
        sector_unknown = snapshot.sector_unknown if snapshot else True
        events.append(
            InsiderClusterEvent(
                event_id=f"{ticker}|{cluster_asof_date.isoformat()}|{accession_hash}",
                ticker=ticker,
                cik=rows[0].cik,
                cluster_asof_date=cluster_asof_date,
                latest_purchase_date=max(row.transaction_date for row in rows),
                n_insiders=len(insiders),
                insiders=insiders,
                roles=sorted({row.role for row in rows}),
                total_value_usd=total,
                cluster_value_bps_mcap=(total / market_cap * 10_000.0) if market_cap else None,
                sector_etf=sector_etf,
                sector_source=sector_source,
                sector_unknown=sector_unknown,
                entry_ref_price=None,
                source_accession=accessions,
                source_timestamp=third_acceptance.isoformat(),
                capture_timestamp=datetime.now(timezone.utc).isoformat(),
            )
        )
    return events


def _third_distinct_insider_acceptance(
    rows: list[InsiderPurchase],
    *,
    min_distinct_insiders: int,
) -> datetime | None:
    earliest_by_insider: dict[str, datetime] = {}
    for row in rows:
        current = earliest_by_insider.get(row.insider_name)
        if current is None or row.accepted_at < current:
            earliest_by_insider[row.insider_name] = row.accepted_at

    if len(earliest_by_insider) < min_distinct_insiders:
        return None

    distinct_acceptances = sorted(earliest_by_insider.values())
    return distinct_acceptances[min_distinct_insiders - 1]
