from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from io import StringIO
from statistics import mean
from typing import Any

import httpx


@dataclass(frozen=True)
class RegionInfo:
    display_name: str
    country_iso3: str
    us_state_code: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class DataChatService:
    """Natural-language dataset finder with merge preview."""

    def __init__(self, timeout_seconds: float = 8.0) -> None:
        self.timeout_seconds = timeout_seconds
        self._region_aliases: dict[str, RegionInfo] = {
            "california": RegionInfo("California, United States", "USA", "CA", 36.7783, -119.4179),
            "加州": RegionInfo("California, United States", "USA", "CA", 36.7783, -119.4179),
            "new york": RegionInfo("New York, United States", "USA", "NY", 42.9134, -75.5963),
            "纽约": RegionInfo("New York, United States", "USA", "NY", 42.9134, -75.5963),
            "texas": RegionInfo("Texas, United States", "USA", "TX", 31.0, -99.0),
            "德州": RegionInfo("Texas, United States", "USA", "TX", 31.0, -99.0),
            "washington": RegionInfo("Washington, United States", "USA", "WA", 47.4009, -121.4905),
            "华盛顿州": RegionInfo("Washington, United States", "USA", "WA", 47.4009, -121.4905),
            "florida": RegionInfo("Florida, United States", "USA", "FL", 27.9944, -81.7603),
            "佛罗里达": RegionInfo("Florida, United States", "USA", "FL", 27.9944, -81.7603),
            "usa": RegionInfo("United States", "USA", None, 39.8283, -98.5795),
            "united states": RegionInfo("United States", "USA", None, 39.8283, -98.5795),
            "美国": RegionInfo("United States", "USA", None, 39.8283, -98.5795),
            "china": RegionInfo("China", "CHN", None, 35.8617, 104.1954),
            "中国": RegionInfo("China", "CHN", None, 35.8617, 104.1954),
            "canada": RegionInfo("Canada", "CAN", None, 56.1304, -106.3468),
            "加拿大": RegionInfo("Canada", "CAN", None, 56.1304, -106.3468),
            "united kingdom": RegionInfo("United Kingdom", "GBR", None, 55.3781, -3.4360),
            "uk": RegionInfo("United Kingdom", "GBR", None, 55.3781, -3.4360),
            "英国": RegionInfo("United Kingdom", "GBR", None, 55.3781, -3.4360),
        }
        self._topic_keywords: dict[str, tuple[str, ...]] = {
            "air_quality_pm25": (
                "air quality",
                "pm2.5",
                "pm25",
                "空气质量",
                "空气污染",
                "环境空气",
                "环境质量",
            ),
            "house_price_hpi": (
                "house price",
                "home price",
                "housing price",
                "房价",
                "房地产",
                "房屋价格",
                "hpi",
            ),
        }

    def handle_query(self, message: str) -> dict[str, Any]:
        intent = self.parse_intent(message)
        datasets: list[dict[str, Any]] = []
        series_map: dict[str, dict[int, float]] = {}
        warnings: list[str] = list(intent["assumptions"])

        topics = intent["topics"]
        if "air_quality_pm25" in topics:
            air_card, air_series, air_warning = self._fetch_air_quality(
                country_iso3=intent["country_iso3"],
                start_year=intent["start_year"],
                end_year=intent["end_year"],
                region_label=intent["region"],
                latitude=intent["latitude"],
                longitude=intent["longitude"],
            )
            if air_card is not None:
                datasets.append(air_card)
            if air_series:
                series_map["air_quality_pm25"] = air_series
            if air_warning:
                warnings.append(air_warning)
            datasets.extend(
                self._search_data_gov(
                    query=f"{intent['region']} air quality pm2.5",
                    topic="air_quality_pm25",
                    limit=3,
                )
            )

        if "house_price_hpi" in topics:
            house_card, house_series, house_warning = self._fetch_house_price(
                country_iso3=intent["country_iso3"],
                us_state_code=intent["us_state_code"],
                start_year=intent["start_year"],
                end_year=intent["end_year"],
                region_label=intent["region"],
            )
            if house_card is not None:
                datasets.append(house_card)
            if house_series:
                series_map["house_price_hpi"] = house_series
            if house_warning:
                warnings.append(house_warning)
            datasets.extend(
                self._search_data_gov(
                    query=f"{intent['region']} house price housing",
                    topic="house_price_hpi",
                    limit=3,
                )
            )

        merged_preview = self._merge_series(
            series_map=series_map,
            start_year=intent["start_year"],
            end_year=intent["end_year"],
        )
        merge_ready = self._can_merge_all_topics(
            topics=topics,
            series_map=series_map,
            merged_preview=merged_preview,
        )
        assistant_message = self._build_summary(
            region=intent["region"],
            start_year=intent["start_year"],
            end_year=intent["end_year"],
            topics=topics,
            dataset_count=len(datasets),
            merge_ready=merge_ready,
            warnings=warnings,
        )
        return {
            "query": message,
            "parsed_intent": intent,
            "datasets": datasets,
            "merged_preview": merged_preview,
            "merge_ready": merge_ready,
            "assistant_message": assistant_message,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    def parse_intent(self, message: str) -> dict[str, Any]:
        text = str(message or "").strip()
        lowered = text.lower()
        start_year, end_year = self._extract_year_range(lowered)
        region, assumptions = self._extract_region(lowered)
        topics: list[str] = []
        for topic, keys in self._topic_keywords.items():
            if any(key in lowered for key in keys):
                topics.append(topic)
        if not topics:
            topics = ["air_quality_pm25", "house_price_hpi"]
            assumptions.append("未明确指标，默认检索空气质量(PM2.5)和房价指数(HPI)。")

        return {
            "topics": topics,
            "start_year": start_year,
            "end_year": end_year,
            "region": region.display_name,
            "country_iso3": region.country_iso3,
            "us_state_code": region.us_state_code,
            "latitude": region.latitude,
            "longitude": region.longitude,
            "assumptions": assumptions,
        }

    def _extract_year_range(self, text: str) -> tuple[int, int]:
        current_year = datetime.now(timezone.utc).year
        range_match = re.search(r"(19\d{2}|20\d{2})\s*(?:-|到|至|~|—|–)\s*(19\d{2}|20\d{2})", text)
        if range_match:
            start = int(range_match.group(1))
            end = int(range_match.group(2))
            if start > end:
                start, end = end, start
            start = max(1960, min(current_year, start))
            end = max(1960, min(current_year, end))
            if start > end:
                start = end
            return start, end

        years = [int(x) for x in re.findall(r"(19\d{2}|20\d{2})", text)]
        if len(years) >= 2:
            return max(1960, min(years)), min(current_year, max(years))
        if len(years) == 1:
            yr = min(current_year, max(1960, years[0]))
            return yr, yr
        return current_year - 3, current_year

    def _extract_region(self, text: str) -> tuple[RegionInfo, list[str]]:
        assumptions: list[str] = []
        aliases = sorted(self._region_aliases.items(), key=lambda x: len(x[0]), reverse=True)
        for alias, info in aliases:
            if alias in text:
                return info, assumptions
        assumptions.append("未识别地区，默认按 United States 检索。")
        return RegionInfo("United States", "USA", None, 39.8283, -98.5795), assumptions

    def _fetch_air_quality(
        self,
        *,
        country_iso3: str,
        start_year: int,
        end_year: int,
        region_label: str,
        latitude: float | None,
        longitude: float | None,
    ) -> tuple[dict[str, Any] | None, dict[int, float], str | None]:
        warnings: list[str] = []
        if latitude is not None and longitude is not None:
            card, series, warning = self._fetch_air_quality_open_meteo(
                latitude=latitude,
                longitude=longitude,
                start_year=start_year,
                end_year=end_year,
                region_label=region_label,
            )
            if series:
                return card, series, warning
            if warning:
                warnings.append(warning)

        card, series, warning = self._fetch_air_quality_world_bank(
            country_iso3=country_iso3,
            start_year=start_year,
            end_year=end_year,
            region_label=region_label,
        )
        if warning:
            warnings.append(warning)
        if warnings:
            warning = " ".join(dict.fromkeys(warnings))
        return card, series, warning

    def _fetch_air_quality_open_meteo(
        self,
        *,
        latitude: float,
        longitude: float,
        start_year: int,
        end_year: int,
        region_label: str,
    ) -> tuple[dict[str, Any] | None, dict[int, float], str | None]:
        url = "https://air-quality-api.open-meteo.com/v1/air-quality"
        params: dict[str, str | int | float] = {
            "latitude": latitude,
            "longitude": longitude,
            "hourly": "pm2_5",
            "start_date": f"{start_year}-01-01",
            "end_date": f"{end_year}-12-31",
        }
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.get(url, params=params)
                resp.raise_for_status()
                payload = resp.json()
        except Exception:
            return None, {}, "空气质量主数据源(Open-Meteo)请求失败。"

        hourly = payload.get("hourly") or {}
        times = hourly.get("time") or []
        values = hourly.get("pm2_5") or []
        by_year: dict[int, list[float]] = {}
        for ts, val in zip(times, values, strict=False):
            if val is None:
                continue
            try:
                year = int(str(ts)[:4])
                by_year.setdefault(year, []).append(float(val))
            except (TypeError, ValueError):
                continue

        series = {year: round(mean(vals), 4) for year, vals in by_year.items() if vals}
        coverage_years = sorted(series.keys())
        card = {
            "topic": "air_quality_pm25",
            "title": "PM2.5 Air Quality (Hourly -> Annual Mean)",
            "source": "Open-Meteo",
            "region": region_label,
            "description": "PM2.5 hourly observations aggregated to annual average.",
            "license": "Open-Meteo terms",
            "dataset_url": "https://open-meteo.com/en/docs/air-quality-api",
            "download_url": str(resp.url),
            "coverage_years": coverage_years,
            "rows": len(series),
        }
        if not series:
            return card, {}, "空气质量主数据源(Open-Meteo)未返回可用数值。"
        return card, series, None

    def _fetch_air_quality_world_bank(
        self,
        *,
        country_iso3: str,
        start_year: int,
        end_year: int,
        region_label: str,
    ) -> tuple[dict[str, Any] | None, dict[int, float], str | None]:
        url = f"https://api.worldbank.org/v2/country/{country_iso3}/indicator/EN.ATM.PM25.MC.M3"
        params: dict[str, str | int] = {
            "format": "json",
            "date": f"{start_year}:{end_year}",
            "per_page": 200,
        }
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.get(url, params=params)
                resp.raise_for_status()
                payload = resp.json()
        except Exception:
            return None, {}, "空气质量主数据源(World Bank)请求失败。"

        rows_raw = payload[1] if isinstance(payload, list) and len(payload) >= 2 else []
        series: dict[int, float] = {}
        for row in rows_raw:
            date_raw = str(row.get("date", "")).strip()
            value = row.get("value")
            if not date_raw or value is None:
                continue
            try:
                year = int(date_raw)
                series[year] = float(value)
            except (TypeError, ValueError):
                continue
        coverage_years = sorted(series.keys())
        card = {
            "topic": "air_quality_pm25",
            "title": "PM2.5 Air Pollution Exposure",
            "source": "World Bank",
            "region": region_label,
            "description": "Population-weighted PM2.5 exposure (μg/m3).",
            "license": "World Bank Open Data Terms",
            "dataset_url": "https://data.worldbank.org/indicator/EN.ATM.PM25.MC.M3",
            "download_url": str(resp.url),
            "coverage_years": coverage_years,
            "rows": len(series),
        }
        warning: str | None = None
        if not series:
            warning = "空气质量主数据源未返回可用数值，可能存在发布滞后。"
        return card, series, warning

    def _fetch_house_price(
        self,
        *,
        country_iso3: str,
        us_state_code: str | None,
        start_year: int,
        end_year: int,
        region_label: str,
    ) -> tuple[dict[str, Any] | None, dict[int, float], str | None]:
        if country_iso3 != "USA":
            return None, {}, "当前房价主数据源(FRED HPI)仅接入美国/州级，已跳过数值下载。"

        series_id = f"{us_state_code}STHPI" if us_state_code else "USSTHPI"
        csv_url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.get(csv_url)
                resp.raise_for_status()
                csv_text = resp.text
        except Exception:
            return None, {}, "房价主数据源(FRED)请求失败。"

        by_year: dict[int, list[float]] = {}
        reader = csv.DictReader(StringIO(csv_text))
        fieldnames = reader.fieldnames or []
        if len(fieldnames) < 2:
            return None, {}, "房价主数据源(FRED)返回格式异常。"

        date_key = fieldnames[0]
        value_key = fieldnames[1]
        for row in reader:
            date_raw = str(row.get(date_key, "")).strip()
            val_raw = str(row.get(value_key, "")).strip()
            if not date_raw or not val_raw or val_raw == ".":
                continue
            try:
                year = int(date_raw[:4])
                value = float(val_raw)
            except ValueError:
                continue
            if start_year <= year <= end_year:
                by_year.setdefault(year, []).append(value)

        series: dict[int, float] = {
            yr: round(mean(vals), 4) for yr, vals in by_year.items() if len(vals) > 0
        }
        coverage_years = sorted(series.keys())
        card = {
            "topic": "house_price_hpi",
            "title": f"All-Transactions House Price Index ({series_id})",
            "source": "FRED",
            "region": region_label,
            "description": "Quarterly HPI series aggregated to annual average.",
            "license": "FRED terms (source dependent)",
            "dataset_url": f"https://fred.stlouisfed.org/series/{series_id}",
            "download_url": csv_url,
            "coverage_years": coverage_years,
            "rows": len(series),
        }
        warning: str | None = None
        if not series:
            warning = "房价主数据源未在指定年份范围返回可用数值。"
        return card, series, warning

    def _search_data_gov(self, *, query: str, topic: str, limit: int) -> list[dict[str, Any]]:
        url = "https://catalog.data.gov/api/3/action/package_search"
        params: dict[str, str | int] = {"q": query, "rows": max(1, min(limit, 10))}
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.get(url, params=params)
                resp.raise_for_status()
                payload = resp.json()
        except Exception:
            return []

        result = payload.get("result", {})
        rows = result.get("results", [])
        out: list[dict[str, Any]] = []
        for rec in rows:
            resources = rec.get("resources") or []
            download_url = None
            if resources and isinstance(resources, list):
                candidate = resources[0]
                if isinstance(candidate, dict):
                    download_url = candidate.get("url")
            slug = str(rec.get("name") or "").strip()
            out.append(
                {
                    "topic": topic,
                    "title": str(rec.get("title") or "Untitled dataset"),
                    "source": "data.gov",
                    "region": "",
                    "description": str(rec.get("notes") or "")[:220],
                    "license": str(rec.get("license_title") or "Not specified"),
                    "dataset_url": (
                        f"https://catalog.data.gov/dataset/{slug}" if slug else "https://catalog.data.gov/"
                    ),
                    "download_url": download_url,
                    "coverage_years": [],
                    "rows": None,
                }
            )
        return out

    def _merge_series(
        self,
        *,
        series_map: dict[str, dict[int, float]],
        start_year: int,
        end_year: int,
    ) -> list[dict[str, Any]]:
        if not series_map:
            return []
        out: list[dict[str, Any]] = []
        for year in range(start_year, end_year + 1):
            row: dict[str, Any] = {"year": year}
            has_value = False
            for topic in sorted(series_map.keys()):
                val = series_map.get(topic, {}).get(year)
                row[topic] = round(float(val), 4) if val is not None else None
                has_value = has_value or (val is not None)
            if has_value:
                out.append(row)
        return out

    def _can_merge_all_topics(
        self,
        *,
        topics: list[str],
        series_map: dict[str, dict[int, float]],
        merged_preview: list[dict[str, Any]],
    ) -> bool:
        if not topics:
            return False
        if any(topic not in series_map for topic in topics):
            return False
        for row in merged_preview:
            if all(row.get(topic) is not None for topic in topics):
                return True
        return False

    def _build_summary(
        self,
        *,
        region: str,
        start_year: int,
        end_year: int,
        topics: list[str],
        dataset_count: int,
        merge_ready: bool,
        warnings: list[str],
    ) -> str:
        topic_labels = {
            "air_quality_pm25": "空气质量(PM2.5)",
            "house_price_hpi": "房价指数(HPI)",
        }
        topics_cn = "、".join(topic_labels.get(topic, topic) for topic in topics)
        lines = [
            f"已按 {region}、{start_year}-{end_year} 检索 {topics_cn} 数据。",
            f"共找到 {dataset_count} 个候选数据集。",
            "可直接按年份 merge。"
            if merge_ready
            else "当前还不能完整 merge，建议调整地区或年份后重试。",
        ]
        if warnings:
            lines.append("注意: " + " ".join(dict.fromkeys(warnings)))
        return "\n".join(lines)
