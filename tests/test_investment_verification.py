from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from mypeice.agents.investment.verification import VerificationService
from mypeice.api import main

NOW = datetime(2026, 5, 31, tzinfo=timezone.utc)


def test_verification_confirms_fresh_independent_high_quality_sources() -> None:
    service = VerificationService()

    result = service.verify_claim(
        claim="NVDA raised guidance after earnings.",
        ticker="NVDA",
        now=NOW,
        sources=[
            {
                "title": "Nvidia raises guidance after earnings beat",
                "source": "Reuters",
                "url": "https://www.reuters.com/markets/nvidia-guidance",
                "published_at": "2026-05-30T12:00:00+00:00",
                "sentiment": "bullish",
            },
            {
                "title": "Nvidia investor relations posts latest quarterly results",
                "source": "NVIDIA Investor Relations",
                "url": "https://investor.nvidia.com/news/results",
                "published_at": "2026-05-30T13:00:00+00:00",
                "sentiment": "bullish",
            },
        ],
    )

    assert result["verification_status"] == "confirmed"
    assert result["confidence"] == "high"
    assert result["independent_source_count"] == 2
    assert "consider_buy_if_underweight" in result["allowed_actions"]
    assert "buy" not in result["blocked_actions"]


def test_verification_blocks_trade_on_stale_single_low_quality_source() -> None:
    service = VerificationService()

    result = service.verify_claim(
        claim="A small blog says QQQ is about to surge.",
        ticker="QQQ",
        now=NOW,
        sources=[
            {
                "title": "QQQ will surge soon",
                "source": "Personal Stock Blog",
                "url": "https://example-blog.test/qqq-surge",
                "published_at": "2026-04-01T12:00:00+00:00",
                "sentiment": "bullish",
            }
        ],
    )

    assert result["verification_status"] == "weak"
    assert result["confidence"] == "low"
    assert result["stale_source_count"] == 1
    assert "buy" in result["blocked_actions"]
    assert "sell" in result["blocked_actions"]


def test_verification_detects_conflicting_market_evidence() -> None:
    service = VerificationService()

    result = service.verify_claim(
        claim="MSFT has a clean positive catalyst.",
        ticker="MSFT",
        now=NOW,
        sources=[
            {
                "title": "Microsoft shares rally after cloud beat",
                "source": "CNBC",
                "url": "https://www.cnbc.com/msft-cloud-beat",
                "published_at": "2026-05-30T15:00:00+00:00",
                "sentiment": "bullish",
            },
            {
                "title": "Microsoft falls as guidance misses expectations",
                "source": "MarketWatch",
                "url": "https://www.marketwatch.com/msft-guidance-miss",
                "published_at": "2026-05-30T16:00:00+00:00",
                "sentiment": "bearish",
            },
        ],
    )

    assert result["verification_status"] == "mixed"
    assert result["confidence"] == "medium"
    assert result["conflicts"][0]["type"] == "sentiment_conflict"
    assert "increase_position_based_on_this_signal" in result["blocked_actions"]


def test_verify_event_api_endpoint() -> None:
    client = TestClient(main.app)

    response = client.post(
        "/investment/verify-event",
        json={
            "claim": "GOOGL analyst upgrade is actionable.",
            "ticker": "GOOGL",
            "sources": [
                {
                    "title": "Alphabet upgraded after ad growth improves",
                    "source": "Reuters",
                    "url": "https://www.reuters.com/markets/alphabet-upgrade",
                    "published_at": "2026-05-30T12:00:00+00:00",
                    "sentiment": "bullish",
                }
            ],
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["agent"] == "verification"
    assert payload["ticker"] == "GOOGL"
    assert payload["confidence"] in {"medium", "low"}
