from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Callable, Mapping
from datetime import date, timedelta
from pathlib import Path
from time import monotonic, perf_counter, sleep
from typing import Any

import httpx

from mypeice.agents.investment.prices import PriceService
from mypeice.satellite.insider.adapters import (
    AdapterConfig,
    RangePriceProvider,
    _default_profile_provider,
    _default_quote_provider,
    build_universe_metadata,
)
from mypeice.satellite.insider.clusters import DEFAULT_CLUSTER_CONFIG
from mypeice.satellite.insider.edgar import fetch_form4
from mypeice.satellite.insider.models import (
    ClusterConfig,
    InsiderPurchase,
    PriceProvider,
    UniverseSnapshot,
)
from scripts.run_insider_satellite import _cluster_config_payload, run_insider_satellite

FetchForm4 = Callable[..., list[InsiderPurchase]]


class CachedSecResponse:
    def __init__(self, text: str, status_code: int = 200) -> None:
        self.text = text
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if not (200 <= self.status_code < 300):
            raise httpx.HTTPStatusError(
                f"HTTP status {self.status_code}",
                request=None,
                response=None,
            )


class CachedRateLimitedSecClient:
    def __init__(
        self,
        *,
        cache_dir: Path,
        user_agent: str,
        requests_per_second: float = 10.0,
        http_client: object | None = None,
        now: Callable[[], float] = monotonic,
        sleep: Callable[[float], None] = sleep,
    ) -> None:
        if requests_per_second <= 0:
            raise ValueError("requests_per_second must be positive")
        cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir = cache_dir
        self._http = http_client or httpx.Client(headers={"User-Agent": user_agent}, timeout=20.0)
        self._owns_http = http_client is None
        self._min_interval = 1.0 / requests_per_second
        self._now = now
        self._sleep = sleep
        self._last_request_at: float | None = None
        self._stats = {
            "cache_hits": 0,
            "network_requests": 0,
            "requests_per_second": requests_per_second,
        }

    def get(self, url: str) -> CachedSecResponse:
        cache_path = self._cache_path(url)
        if cache_path.exists():
            self._stats["cache_hits"] += 1
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            return CachedSecResponse(
                text=str(payload["text"]),
                status_code=int(payload["status_code"]),
            )

        self._rate_limit()
        response = self._http.get(url)
        text = str(response.text)
        status_code = int(getattr(response, "status_code", 200))
        if 200 <= status_code < 300:
            cache_path.write_text(
                json.dumps(
                    {
                        "url": url,
                        "status_code": status_code,
                        "text": text,
                    },
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
        self._stats["network_requests"] += 1
        return CachedSecResponse(text=text, status_code=status_code)

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def stats(self) -> dict[str, object]:
        return dict(self._stats)

    def _rate_limit(self) -> None:
        now = self._now()
        if self._last_request_at is not None:
            elapsed = now - self._last_request_at
            wait = self._min_interval - elapsed
            if wait > 0:
                self._sleep(wait)
        self._last_request_at = self._now()

    def _cache_path(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"


class CachedJsonProvider:
    def __init__(
        self,
        cache_dir: Path,
        provider: Callable[[str], dict[str, Any] | None],
        *,
        namespace: str,
    ) -> None:
        self.cache_dir = cache_dir / namespace
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._provider = provider
        self._stats = {"cache_hits": 0, "provider_calls": 0}

    def __call__(self, ticker: str) -> dict[str, Any] | None:
        symbol = ticker.upper()
        path = self.cache_dir / f"{symbol}.json"
        if path.exists():
            self._stats["cache_hits"] += 1
            payload = json.loads(path.read_text(encoding="utf-8"))
            return payload["value"]

        value = self._provider(symbol)
        path.write_text(
            json.dumps({"ticker": symbol, "value": value}, sort_keys=True),
            encoding="utf-8",
        )
        self._stats["provider_calls"] += 1
        return value

    def stats(self) -> dict[str, object]:
        return dict(self._stats)


class CachedPriceRangeSource:
    def __init__(
        self,
        cache_dir: Path,
        source: Any,
        *,
        max_end_date: date | None = None,
    ) -> None:
        self.cache_dir = cache_dir / "price_ranges"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._source = source
        self._max_end_date = max_end_date or date.today()
        self._stats = {"cache_hits": 0, "provider_calls": 0}

    def get_price_range(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
    ) -> list[dict[str, Any]]:
        symbol = ticker.upper()
        capped_end_date = min(date.fromisoformat(end_date), self._max_end_date)
        if date.fromisoformat(start_date) > capped_end_date:
            return []
        capped_end = capped_end_date.isoformat()
        path = self.cache_dir / f"{symbol}_{start_date}_{capped_end}.json"
        if path.exists():
            self._stats["cache_hits"] += 1
            return list(json.loads(path.read_text(encoding="utf-8"))["rows"])

        rows = self._source.get_price_range(symbol, start_date, capped_end)
        path.write_text(
            json.dumps({"ticker": symbol, "rows": rows}, sort_keys=True),
            encoding="utf-8",
        )
        self._stats["provider_calls"] += 1
        return rows

    def stats(self) -> dict[str, object]:
        return dict(self._stats)


def run_insider_satellite_replay(
    *,
    start: date,
    end: date,
    runtime_dir: Path = Path("runtime/insider_satellite_replay"),
    fetcher: FetchForm4 = fetch_form4,
    metadata: Mapping[str, UniverseSnapshot] | None = None,
    price_provider: PriceProvider | None = None,
    sec_user_agent: str | None = None,
    max_filings_per_day: int | None = None,
    cache_dir: Path | None = None,
    sec_requests_per_second: float = 10.0,
    sec_http_client: object | None = None,
    market_cache_dir: Path | None = None,
    cluster_config: ClusterConfig | None = None,
) -> dict[str, object]:
    if start > end:
        raise ValueError("start must be on or before end")

    runtime_dir.mkdir(parents=True, exist_ok=True)
    progress_path = runtime_dir / "progress.jsonl"
    progress_path.write_text("", encoding="utf-8")
    sec_client = CachedRateLimitedSecClient(
        cache_dir=cache_dir or runtime_dir / "sec_cache",
        user_agent=sec_user_agent or "mypeice-insider-satellite-replay",
        requests_per_second=sec_requests_per_second,
        http_client=sec_http_client,
    )
    active_market_cache_dir = market_cache_dir or runtime_dir / "market_cache"
    active_cluster_config = cluster_config or DEFAULT_CLUSTER_CONFIG
    quote_provider = CachedJsonProvider(
        active_market_cache_dir,
        _default_quote_provider,
        namespace="quotes",
    )
    profile_provider = CachedJsonProvider(
        active_market_cache_dir,
        _default_profile_provider,
        namespace="profiles",
    )
    cached_price_source = CachedPriceRangeSource(active_market_cache_dir, PriceService())
    active_price_provider = price_provider or RangePriceProvider(cached_price_source)

    daily_statuses: list[dict[str, object]] = []
    try:
        current = start
        while current <= end:
            day_started_at = perf_counter()
            stats_before = sec_client.stats()
            purchases = fetcher(
                current,
                user_agent=sec_user_agent,
                max_filings=max_filings_per_day,
                client=sec_client,
            )
            active_metadata = (
                dict(metadata)
                if metadata is not None
                else build_universe_metadata(
                    purchases,
                    config=AdapterConfig(
                        min_market_cap=active_cluster_config.min_market_cap,
                        min_adv_dollar=active_cluster_config.min_adv_dollar,
                    ),
                    quote_provider=quote_provider,
                    profile_provider=profile_provider,
                )
            )
            status = run_insider_satellite(
                asof=current,
                runtime_dir=runtime_dir,
                purchases=purchases,
                metadata=active_metadata,
                price_provider=active_price_provider,
                go_live_date=start,
                cluster_config=active_cluster_config,
                evidence_grade="NON_PIT_SMOKE_TEST",
            )
            daily_statuses.append(status)
            progress = _build_progress_row(
                asof=current,
                purchases=purchases,
                status=status,
                max_filings_per_day=max_filings_per_day,
                stats_before=stats_before,
                stats_after=sec_client.stats(),
                market_stats=_market_cache_stats(
                    quote_provider,
                    profile_provider,
                    cached_price_source,
                ),
                elapsed_seconds=perf_counter() - day_started_at,
            )
            with progress_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(progress, sort_keys=True) + "\n")
            current += timedelta(days=1)
    finally:
        sec_client.close()

    final_status = _build_status(
        start=start,
        end=end,
        runtime_dir=runtime_dir,
        daily_statuses=daily_statuses,
        max_filings_per_day=max_filings_per_day,
        progress_path=progress_path,
        sec_cache=sec_client.stats(),
        market_cache=_market_cache_stats(quote_provider, profile_provider, cached_price_source),
        cluster_config=active_cluster_config,
    )
    quality = _build_data_quality_report(
        start=start,
        end=end,
        runtime_dir=runtime_dir,
        max_filings_per_day=max_filings_per_day,
        cache_dir=cache_dir or runtime_dir / "sec_cache",
        market_cache_dir=active_market_cache_dir,
        sec_requests_per_second=sec_requests_per_second,
        cluster_config=active_cluster_config,
    )

    (runtime_dir / "data_quality_report.json").write_text(
        json.dumps(quality, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (runtime_dir / "run_status.json").write_text(
        json.dumps(final_status, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return final_status


def _build_status(
    *,
    start: date,
    end: date,
    runtime_dir: Path,
    daily_statuses: list[dict[str, object]],
    max_filings_per_day: int | None,
    progress_path: Path,
    sec_cache: dict[str, object],
    market_cache: dict[str, object],
    cluster_config: ClusterConfig,
) -> dict[str, object]:
    return {
        "mode": "historical_replay_audit",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "promotion_eligible": False,
        "runtime_dir": str(runtime_dir),
        "days_replayed": len(daily_statuses),
        "max_filings_per_day": max_filings_per_day,
        "progress_path": str(progress_path),
        "sec_cache": sec_cache,
        "market_cache": market_cache,
        "cluster_config": _cluster_config_payload(cluster_config),
        "events_detected": sum(int(row["events_detected"]) for row in daily_statuses),
        "events_appended": sum(int(row["events_appended"]) for row in daily_statuses),
        "events_skipped": sum(int(row["events_skipped"]) for row in daily_statuses),
        "same_day_cluster_collisions": [
            collision
            for row in daily_statuses
            for collision in row.get("same_day_cluster_collisions", [])
        ],
        "ledger_path": str(runtime_dir / "event_ledger.jsonl"),
        "purchase_ledger_path": str(runtime_dir / "purchase_ledger.jsonl"),
        "base_rate_report_path": str(runtime_dir / "base_rate_report.json"),
        "data_quality_report_path": str(runtime_dir / "data_quality_report.json"),
    }


def _build_data_quality_report(
    *,
    start: date,
    end: date,
    runtime_dir: Path,
    max_filings_per_day: int | None,
    cache_dir: Path,
    market_cache_dir: Path,
    sec_requests_per_second: float,
    cluster_config: ClusterConfig,
) -> dict[str, object]:
    return {
        "mode": "historical_replay_audit",
        "evidence_type": "historical_replay_audit",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "runtime_dir": str(runtime_dir),
        "cache_dir": str(cache_dir),
        "market_cache_dir": str(market_cache_dir),
        "max_filings_per_day": max_filings_per_day,
        "sec_requests_per_second": sec_requests_per_second,
        "cluster_config": _cluster_config_payload(cluster_config),
        "writes_live_runtime": False,
        "promotion_eligible": False,
        "limitations": [
            "not same-pipeline promotion evidence",
            "observation-only satellite audit",
            "historical metadata may not be point-in-time unless injected",
            "EDGAR availability and corrected filings can differ from original capture time",
            "max_filings_per_day makes the audit partial when set",
        ],
    }


def _build_progress_row(
    *,
    asof: date,
    purchases: list[InsiderPurchase],
    status: dict[str, object],
    max_filings_per_day: int | None,
    stats_before: dict[str, object],
    stats_after: dict[str, object],
    market_stats: dict[str, object],
    elapsed_seconds: float,
) -> dict[str, object]:
    return {
        "asof": asof.isoformat(),
        "elapsed_seconds": round(elapsed_seconds, 3),
        "max_filings_per_day": max_filings_per_day,
        "purchases_fetched": len(purchases),
        "events_detected": status["events_detected"],
        "events_appended": status["events_appended"],
        "cache_hits": int(stats_after["cache_hits"]) - int(stats_before["cache_hits"]),
        "network_requests": int(stats_after["network_requests"])
        - int(stats_before["network_requests"]),
        "market_cache": market_stats,
    }


def _market_cache_stats(
    quote_provider: CachedJsonProvider,
    profile_provider: CachedJsonProvider,
    price_source: CachedPriceRangeSource,
) -> dict[str, object]:
    return {
        "quotes": quote_provider.stats(),
        "profiles": profile_provider.stats(),
        "price_ranges": price_source.stats(),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--runtime-dir", default="runtime/insider_satellite_replay")
    parser.add_argument("--sec-user-agent", default=None)
    parser.add_argument("--max-filings-per-day", type=int, default=None)
    parser.add_argument("--cache-dir", default=None)
    parser.add_argument("--market-cache-dir", default=None)
    parser.add_argument("--sec-requests-per-second", type=float, default=10.0)
    parser.add_argument("--window-days", type=int, default=DEFAULT_CLUSTER_CONFIG.window_days)
    parser.add_argument(
        "--min-distinct-insiders",
        type=int,
        default=DEFAULT_CLUSTER_CONFIG.min_distinct_insiders,
    )
    parser.add_argument(
        "--min-cluster-value-usd",
        type=float,
        default=DEFAULT_CLUSTER_CONFIG.min_cluster_value_usd,
    )
    parser.add_argument(
        "--min-market-cap",
        type=float,
        default=DEFAULT_CLUSTER_CONFIG.min_market_cap,
    )
    parser.add_argument(
        "--min-adv-dollar",
        type=float,
        default=DEFAULT_CLUSTER_CONFIG.min_adv_dollar,
    )
    args = parser.parse_args()

    status = run_insider_satellite_replay(
        start=date.fromisoformat(args.start),
        end=date.fromisoformat(args.end),
        runtime_dir=Path(args.runtime_dir),
        sec_user_agent=args.sec_user_agent,
        max_filings_per_day=args.max_filings_per_day,
        cache_dir=None if args.cache_dir is None else Path(args.cache_dir),
        market_cache_dir=None if args.market_cache_dir is None else Path(args.market_cache_dir),
        sec_requests_per_second=args.sec_requests_per_second,
        cluster_config=ClusterConfig(
            window_days=args.window_days,
            min_distinct_insiders=args.min_distinct_insiders,
            min_cluster_value_usd=args.min_cluster_value_usd,
            min_market_cap=args.min_market_cap,
            min_adv_dollar=args.min_adv_dollar,
        ),
    )
    print(json.dumps(status, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
