from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from mypeice.satellite.insider.models import ClusterConfig, UniverseSnapshot
from scripts.replay_insider_satellite_historical import (
    CachedJsonProvider,
    CachedPriceRangeSource,
    CachedRateLimitedSecClient,
    run_insider_satellite_replay,
)
from tests.test_insider_satellite_clusters import _purchase


class FakePriceProvider:
    def open_on_or_after(self, ticker: str, day: date) -> tuple[date, float] | None:
        return (day, {"ABCD": 100.0, "XLK": 200.0, "SPY": 500.0}[ticker])

    def close_after_trading_days(
        self,
        ticker: str,
        start_day: date,
        trading_days: int,
    ) -> tuple[date, float] | None:
        prices = {
            ("ABCD", 1): 110.0,
            ("XLK", 1): 204.0,
            ("SPY", 1): 505.0,
        }
        value = prices.get((ticker, trading_days))
        return None if value is None else (date(2026, 6, 15), value)


def _fetcher(
    asof: date,
    *,
    user_agent: str | None,
    max_filings: int | None = None,
    client: object | None = None,
) -> list[object]:
    assert user_agent == "test@example.com"
    assert max_filings is None
    assert client is not None
    if asof == date(2026, 6, 11):
        return [
            _purchase(
                insider="A",
                transaction_date="2026-06-01",
                accepted_at="2026-06-10T20:01:00+00:00",
                accession="a1",
            ),
            _purchase(
                insider="B",
                transaction_date="2026-06-02",
                accepted_at="2026-06-11T20:01:00+00:00",
                accession="b1",
            ),
        ]
    if asof == date(2026, 6, 12):
        return [
            _purchase(
                insider="C",
                transaction_date="2026-06-03",
                accepted_at="2026-06-12T20:01:00+00:00",
                accession="c1",
            )
        ]
    return []


def test_replay_audit_writes_replay_artifacts_without_touching_live_runtime(tmp_path) -> None:
    replay_dir = tmp_path / "runtime" / "insider_satellite_replay"
    live_dir = tmp_path / "runtime" / "insider_satellite"
    metadata = {
        "ABCD": UniverseSnapshot("ABCD", 300_000_000.0, 1_000_000.0, "XLK", "gics", False)
    }

    status = run_insider_satellite_replay(
        start=date(2026, 6, 11),
        end=date(2026, 6, 15),
        runtime_dir=replay_dir,
        fetcher=_fetcher,
        metadata=metadata,
        price_provider=FakePriceProvider(),
        sec_user_agent="test@example.com",
    )

    assert status["mode"] == "historical_replay_audit"
    assert status["promotion_eligible"] is False
    assert status["events_detected"] == 1
    assert not live_dir.exists()
    assert (replay_dir / "event_ledger.jsonl").exists()
    assert (replay_dir / "purchase_ledger.jsonl").exists()
    assert (replay_dir / "base_rate_report.json").exists()
    assert (replay_dir / "base_rate_report.md").exists()
    assert (replay_dir / "data_quality_report.json").exists()
    assert (replay_dir / "run_status.json").exists()

    event_rows = [
        json.loads(line)
        for line in (replay_dir / "event_ledger.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    quality = json.loads((replay_dir / "data_quality_report.json").read_text(encoding="utf-8"))
    report = json.loads((replay_dir / "base_rate_report.json").read_text(encoding="utf-8"))
    markdown = (replay_dir / "base_rate_report.md").read_text(encoding="utf-8")

    assert len(event_rows) == 1
    assert event_rows[0]["cluster_asof_date"] == "2026-06-12"
    assert event_rows[0]["fwd_1d"] == pytest.approx(0.1)
    assert quality["writes_live_runtime"] is False
    assert quality["evidence_type"] == "historical_replay_audit"
    assert quality["promotion_eligible"] is False
    assert "not same-pipeline promotion evidence" in quality["limitations"]
    assert report["evidence_grade"] == "NON_PIT_SMOKE_TEST"
    assert report["promotion_eligible"] is False
    assert report["primary_blocking_reason"] == (
        "SURVIVORSHIP_BIAS_METADATA_NOT_POINT_IN_TIME"
    )
    assert report["upgrade_verdict"] == "NOT_ELIGIBLE_NON_PIT_SMOKE_TEST"
    assert markdown.startswith("# Insider Cluster Satellite Base Rate\n\n")
    assert "This report is not upgrade evidence." in markdown
    assert "survivorship bias" in markdown


def test_replay_audit_rejects_inverted_window(tmp_path) -> None:
    with pytest.raises(ValueError, match="start.*end"):
        run_insider_satellite_replay(
            start=date(2026, 6, 15),
            end=date(2026, 6, 11),
            runtime_dir=Path(tmp_path / "runtime" / "insider_satellite_replay"),
            fetcher=_fetcher,
            metadata={},
            price_provider=FakePriceProvider(),
            sec_user_agent="test@example.com",
        )


def test_replay_audit_calls_fetcher_with_keyword_user_agent(tmp_path) -> None:
    calls: list[tuple[date, str | None]] = []

    def keyword_only_fetcher(
        asof: date,
        *,
        user_agent: str | None,
        max_filings: int | None,
        client: object | None,
    ) -> list[object]:
        calls.append((asof, user_agent))
        assert max_filings is None
        assert client is not None
        return []

    run_insider_satellite_replay(
        start=date(2026, 6, 11),
        end=date(2026, 6, 11),
        runtime_dir=tmp_path / "runtime" / "insider_satellite_replay",
        fetcher=keyword_only_fetcher,
        metadata={},
        price_provider=FakePriceProvider(),
        sec_user_agent="test@example.com",
    )

    assert calls == [(date(2026, 6, 11), "test@example.com")]


def test_replay_audit_passes_max_filings_limit_to_fetcher(tmp_path) -> None:
    calls: list[tuple[date, str | None, int | None, bool]] = []

    def fetcher(
        asof: date,
        *,
        user_agent: str | None,
        max_filings: int | None,
        client: object | None,
    ) -> list[object]:
        calls.append((asof, user_agent, max_filings, client is not None))
        return []

    run_insider_satellite_replay(
        start=date(2026, 6, 11),
        end=date(2026, 6, 11),
        runtime_dir=tmp_path / "runtime" / "insider_satellite_replay",
        fetcher=fetcher,
        metadata={},
        price_provider=FakePriceProvider(),
        sec_user_agent="test@example.com",
        max_filings_per_day=25,
    )

    assert calls == [(date(2026, 6, 11), "test@example.com", 25, True)]


def test_replay_audit_accepts_custom_cluster_config(tmp_path) -> None:
    runtime_dir = tmp_path / "runtime" / "insider_satellite_replay"
    metadata = {
        "ABCD": UniverseSnapshot("ABCD", 300_000_000.0, 1_000_000.0, "XLK", "gics", False)
    }

    def fetcher(
        asof: date,
        *,
        user_agent: str | None,
        max_filings: int | None,
        client: object | None,
    ) -> list[object]:
        if asof != date(2026, 6, 12):
            return []
        return [
            _purchase(
                insider="A",
                value=50_000.0,
                transaction_date="2026-06-01",
                accepted_at="2026-06-10T20:01:00+00:00",
                accession="a1",
            ),
            _purchase(
                insider="B",
                value=50_000.0,
                transaction_date="2026-06-02",
                accepted_at="2026-06-11T20:01:00+00:00",
                accession="b1",
            ),
            _purchase(
                insider="C",
                value=50_000.0,
                transaction_date="2026-06-03",
                accepted_at="2026-06-12T20:01:00+00:00",
                accession="c1",
            ),
        ]

    status = run_insider_satellite_replay(
        start=date(2026, 6, 12),
        end=date(2026, 6, 12),
        runtime_dir=runtime_dir,
        fetcher=fetcher,
        metadata=metadata,
        price_provider=FakePriceProvider(),
        sec_user_agent="test@example.com",
        cluster_config=ClusterConfig(min_cluster_value_usd=100_000.0),
    )

    assert status["events_detected"] == 1
    assert status["cluster_config"]["min_cluster_value_usd"] == 100_000.0


class FakeResponse:
    def __init__(self, text: str, status_code: int = 200) -> None:
        self.text = text
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise AssertionError(f"status {self.status_code}")


class FakeHttpClient:
    def __init__(self) -> None:
        self.requests: list[str] = []

    def get(self, url: str) -> FakeResponse:
        self.requests.append(url)
        return FakeResponse(f"payload:{url}")

    def close(self) -> None:
        pass


def test_cached_sec_client_reuses_cached_response_without_network(tmp_path) -> None:
    http = FakeHttpClient()
    client = CachedRateLimitedSecClient(
        cache_dir=tmp_path / "cache",
        user_agent="test@example.com",
        http_client=http,
        now=lambda: 0.0,
        sleep=lambda seconds: None,
    )

    first = client.get("https://www.sec.gov/Archives/example.txt")
    second = client.get("https://www.sec.gov/Archives/example.txt")

    assert first.text == "payload:https://www.sec.gov/Archives/example.txt"
    assert second.text == first.text
    assert http.requests == ["https://www.sec.gov/Archives/example.txt"]
    assert client.stats()["cache_hits"] == 1
    assert client.stats()["network_requests"] == 1


def test_cached_sec_client_does_not_cache_failed_response(tmp_path) -> None:
    class FailingThenOkClient:
        def __init__(self) -> None:
            self.requests: list[str] = []

        def get(self, url: str) -> FakeResponse:
            self.requests.append(url)
            if len(self.requests) == 1:
                return FakeResponse("temporary failure", status_code=503)
            return FakeResponse("ok")

    http = FailingThenOkClient()
    client = CachedRateLimitedSecClient(
        cache_dir=tmp_path / "cache",
        user_agent="test@example.com",
        http_client=http,
        now=lambda: 0.0,
        sleep=lambda seconds: None,
    )

    first = client.get("https://www.sec.gov/Archives/example.txt")
    second = client.get("https://www.sec.gov/Archives/example.txt")

    assert first.status_code == 503
    assert second.text == "ok"
    assert http.requests == [
        "https://www.sec.gov/Archives/example.txt",
        "https://www.sec.gov/Archives/example.txt",
    ]


def test_cached_sec_client_rate_limits_network_misses(tmp_path) -> None:
    http = FakeHttpClient()
    sleeps: list[float] = []
    now_values = iter([0.0, 0.0, 0.0, 0.0])
    client = CachedRateLimitedSecClient(
        cache_dir=tmp_path / "cache",
        user_agent="test@example.com",
        http_client=http,
        requests_per_second=10.0,
        now=lambda: next(now_values),
        sleep=sleeps.append,
    )

    client.get("https://www.sec.gov/Archives/a.txt")
    client.get("https://www.sec.gov/Archives/b.txt")

    assert sleeps == [pytest.approx(0.1)]
    assert http.requests == [
        "https://www.sec.gov/Archives/a.txt",
        "https://www.sec.gov/Archives/b.txt",
    ]


def test_cached_json_provider_reuses_quote_and_profile_payloads(tmp_path) -> None:
    calls: list[str] = []

    def provider(ticker: str) -> dict[str, object] | None:
        calls.append(ticker)
        return {"ticker": ticker, "value": 17}

    cached = CachedJsonProvider(tmp_path / "json-cache", provider, namespace="quote")

    assert cached("ASIC") == {"ticker": "ASIC", "value": 17}
    assert cached("ASIC") == {"ticker": "ASIC", "value": 17}
    assert calls == ["ASIC"]
    assert cached.stats()["cache_hits"] == 1
    assert cached.stats()["provider_calls"] == 1


def test_cached_price_range_source_reuses_rows(tmp_path) -> None:
    class Source:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str, str]] = []

        def get_price_range(
            self,
            ticker: str,
            start_date: str,
            end_date: str,
        ) -> list[dict[str, object]]:
            self.calls.append((ticker, start_date, end_date))
            return [{"date": start_date, "open": 10.0, "close": 11.0}]

    source = Source()
    cached = CachedPriceRangeSource(tmp_path / "price-cache", source)

    first = cached.get_price_range("ASIC", "2025-06-16", "2025-09-22")
    second = cached.get_price_range("ASIC", "2025-06-16", "2025-09-22")

    assert first == second
    assert source.calls == [("ASIC", "2025-06-16", "2025-09-22")]
    assert cached.stats()["cache_hits"] == 1
    assert cached.stats()["provider_calls"] == 1


def test_cached_price_range_source_caps_future_end_date(tmp_path) -> None:
    class Source:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str, str]] = []

        def get_price_range(
            self,
            ticker: str,
            start_date: str,
            end_date: str,
        ) -> list[dict[str, object]]:
            self.calls.append((ticker, start_date, end_date))
            return [{"date": end_date, "open": 10.0, "close": 11.0}]

    source = Source()
    cached = CachedPriceRangeSource(
        tmp_path / "price-cache",
        source,
        max_end_date=date(2026, 6, 23),
    )

    rows = cached.get_price_range("ASIC", "2026-06-01", "2026-09-01")
    cached.get_price_range("ASIC", "2026-06-01", "2026-09-01")

    assert rows == [{"date": "2026-06-23", "open": 10.0, "close": 11.0}]
    assert source.calls == [("ASIC", "2026-06-01", "2026-06-23")]
    assert cached.stats()["cache_hits"] == 1
    assert cached.stats()["provider_calls"] == 1


def test_replay_audit_writes_daily_progress_and_cache_stats(tmp_path) -> None:
    runtime_dir = tmp_path / "runtime" / "insider_satellite_replay"
    calls: list[date] = []

    def fetcher(
        asof: date,
        *,
        user_agent: str | None,
        max_filings: int | None,
        client: CachedRateLimitedSecClient,
    ) -> list[object]:
        calls.append(asof)
        client.get(f"https://www.sec.gov/Archives/{asof.isoformat()}.txt")
        return []

    status = run_insider_satellite_replay(
        start=date(2026, 6, 11),
        end=date(2026, 6, 12),
        runtime_dir=runtime_dir,
        fetcher=fetcher,
        metadata={},
        price_provider=FakePriceProvider(),
        sec_user_agent="test@example.com",
        max_filings_per_day=5,
        cache_dir=tmp_path / "sec-cache",
        sec_http_client=FakeHttpClient(),
    )

    progress_rows = [
        json.loads(line)
        for line in (runtime_dir / "progress.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert calls == [date(2026, 6, 11), date(2026, 6, 12)]
    assert len(progress_rows) == 2
    assert progress_rows[0]["asof"] == "2026-06-11"
    assert progress_rows[0]["purchases_fetched"] == 0
    assert progress_rows[0]["max_filings_per_day"] == 5
    assert status["sec_cache"]["network_requests"] == 2
    assert status["progress_path"] == str(runtime_dir / "progress.jsonl")
