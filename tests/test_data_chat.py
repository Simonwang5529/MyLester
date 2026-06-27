from __future__ import annotations

from fastapi.testclient import TestClient

from mypeice.agents.data.chat import DataChatService
from mypeice.api import main


class StubDataChatService(DataChatService):
    def _fetch_air_quality(
        self,
        *,
        country_iso3: str,
        start_year: int,
        end_year: int,
        region_label: str,
        latitude: float | None,
        longitude: float | None,
    ):
        card = {
            "topic": "air_quality_pm25",
            "title": "Stub Air",
            "source": "stub",
            "region": region_label,
            "description": "",
            "license": "",
            "dataset_url": "https://example.com/air",
            "download_url": "https://example.com/air.csv",
            "coverage_years": [2021, 2022, 2023, 2024],
            "rows": 4,
        }
        series = {2021: 12.1, 2022: 11.8, 2023: 11.0, 2024: 10.7}
        return card, series, None

    def _fetch_house_price(
        self,
        *,
        country_iso3: str,
        us_state_code: str | None,
        start_year: int,
        end_year: int,
        region_label: str,
    ):
        card = {
            "topic": "house_price_hpi",
            "title": "Stub House",
            "source": "stub",
            "region": region_label,
            "description": "",
            "license": "",
            "dataset_url": "https://example.com/house",
            "download_url": "https://example.com/house.csv",
            "coverage_years": [2021, 2022, 2023, 2024],
            "rows": 4,
        }
        series = {2021: 300.0, 2022: 323.0, 2023: 340.0, 2024: 355.0}
        return card, series, None

    def _search_data_gov(self, *, query: str, topic: str, limit: int):
        return []


def test_parse_intent_cn_range_and_region() -> None:
    service = DataChatService()
    parsed = service.parse_intent("我想要2021到2024年加州环境空气质量和房价数据")
    assert parsed["start_year"] == 2021
    assert parsed["end_year"] == 2024
    assert parsed["country_iso3"] == "USA"
    assert parsed["us_state_code"] == "CA"
    assert "air_quality_pm25" in parsed["topics"]
    assert "house_price_hpi" in parsed["topics"]


def test_handle_query_returns_merge_preview() -> None:
    service = StubDataChatService()
    resp = service.handle_query("2021-2024 California air quality and house price")
    assert resp["merge_ready"] is True
    assert len(resp["merged_preview"]) == 4
    first = resp["merged_preview"][0]
    assert first["year"] == 2021
    assert first["air_quality_pm25"] == 12.1
    assert first["house_price_hpi"] == 300.0


def test_data_chat_endpoint_accepts_message(monkeypatch) -> None:
    stub = StubDataChatService()
    monkeypatch.setattr(main, "data_chat_service", stub)
    client = TestClient(main.app)

    resp = client.post(
        "/data/chat",
        json={"message": "2021到2024年加州空气质量和房价"},
    )

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["merge_ready"] is True
    assert payload["parsed_intent"]["us_state_code"] == "CA"
