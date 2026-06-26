from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.thesis_engine.models import FundamentalsLayer, SourceRef

_SEC_TICKER_URL = "https://www.sec.gov/files/company_tickers.json"
_SEC_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
_DEFAULT_SEC_USER_AGENT = "mypeice-agent/1.0 investment-research contact@example.com"

_REVENUE_TAGS = (
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "Revenues",
    "SalesRevenueNet",
)
_GROSS_PROFIT_TAGS = ("GrossProfit",)
_EPS_TAGS = ("EarningsPerShareDiluted",)
_OPERATING_CASH_FLOW_TAGS = ("NetCashProvidedByUsedInOperatingActivities",)
_CAPEX_TAGS = (
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "CapitalExpenditures",
)
_ASSETS_TAGS = ("Assets",)
_DEBT_TAGS = (
    "LongTermDebtCurrent",
    "LongTermDebtNoncurrent",
    "LongTermDebt",
    "DebtCurrent",
)


@dataclass(frozen=True)
class SecFundamentalsResult:
    ticker: str
    cik: str | None
    fundamentals: FundamentalsLayer
    source_refs: list[SourceRef] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)
    stale_fields: list[str] = field(default_factory=list)
    source_confidence: float = 0.0
    freshness_score: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict)


class SecFundamentalsAdapter:
    """Fetch and normalize fundamentals from SEC companyfacts.

    SEC has no API key requirement, but automated clients must send a useful
    User-Agent and should cache responses. This adapter persists both ticker
    CIK mappings and companyfacts payloads in the local investment SQLite DB.
    """

    def __init__(
        self,
        store: InvestmentStore | None = None,
        *,
        user_agent: str | None = None,
        timeout_seconds: float = 8.0,
        cache_days: int = 7,
    ) -> None:
        self._store = store or InvestmentStore()
        self.user_agent = (
            user_agent
            or os.getenv("MYPEICE_SEC_USER_AGENT")
            or _DEFAULT_SEC_USER_AGENT
        )
        self.timeout_seconds = timeout_seconds
        self.cache_days = cache_days
        self._ensure_schema()

    def fetch(self, ticker: str, *, as_of: str | None = None) -> SecFundamentalsResult:
        symbol = str(ticker or "").upper().strip()
        if not symbol:
            return _empty_result("", None, reason="ticker_missing")
        try:
            cik = self._cik_for_ticker(symbol)
            if cik is None:
                return _empty_result(symbol, None, reason="cik_missing")
            facts = self._companyfacts(cik)
            return _result_from_companyfacts(symbol, cik, facts, as_of=as_of)
        except Exception as exc:
            return _empty_result(symbol, None, reason=str(exc))

    def _cik_for_ticker(self, ticker: str) -> str | None:
        cached = self._cached_cik(ticker)
        if cached:
            return cached
        with httpx.Client(timeout=self.timeout_seconds, headers={"User-Agent": self.user_agent}) as client:
            resp = client.get(_SEC_TICKER_URL)
            resp.raise_for_status()
            mapping = _parse_sec_ticker_cik_map(resp.json())
        now = _utc_now().isoformat()
        with self._store.connect() as conn:
            for symbol, cik in mapping.items():
                conn.execute(
                    """
                    INSERT OR REPLACE INTO sec_ticker_cik_cache
                    (ticker, cik, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (symbol, cik, now),
                )
        return mapping.get(ticker)

    def _companyfacts(self, cik: str) -> dict[str, Any]:
        cached = self._cached_companyfacts(cik)
        if cached is not None:
            return cached
        with httpx.Client(timeout=self.timeout_seconds, headers={"User-Agent": self.user_agent}) as client:
            resp = client.get(_SEC_FACTS_URL.format(cik=cik))
            resp.raise_for_status()
            payload = resp.json()
        with self._store.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO sec_companyfacts_cache
                (cik, payload_json, updated_at)
                VALUES (?, ?, ?)
                """,
                (cik, json.dumps(payload), _utc_now().isoformat()),
            )
        return payload

    def _cached_cik(self, ticker: str) -> str | None:
        cutoff = _utc_now() - timedelta(days=max(1, self.cache_days))
        with self._store.connect() as conn:
            row = conn.execute(
                """
                SELECT cik, updated_at FROM sec_ticker_cik_cache
                WHERE ticker=?
                """,
                (ticker,),
            ).fetchone()
        if row is None:
            return None
        try:
            updated = datetime.fromisoformat(row["updated_at"])
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=timezone.utc)
        except Exception:
            return None
        return str(row["cik"]) if updated >= cutoff else None

    def _cached_companyfacts(self, cik: str) -> dict[str, Any] | None:
        cutoff = _utc_now() - timedelta(days=max(1, self.cache_days))
        with self._store.connect() as conn:
            row = conn.execute(
                """
                SELECT payload_json, updated_at FROM sec_companyfacts_cache
                WHERE cik=?
                """,
                (cik,),
            ).fetchone()
        if row is None:
            return None
        try:
            updated = datetime.fromisoformat(row["updated_at"])
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=timezone.utc)
        except Exception:
            return None
        if updated < cutoff:
            return None
        try:
            payload = json.loads(row["payload_json"])
            return payload if isinstance(payload, dict) else None
        except Exception:
            return None

    def _ensure_schema(self) -> None:
        with self._store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sec_ticker_cik_cache (
                    ticker      TEXT PRIMARY KEY,
                    cik         TEXT NOT NULL,
                    updated_at  TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sec_companyfacts_cache (
                    cik           TEXT PRIMARY KEY,
                    payload_json  TEXT NOT NULL,
                    updated_at    TEXT NOT NULL
                )
                """
            )


def _result_from_companyfacts(
    ticker: str,
    cik: str,
    payload: dict[str, Any],
    *,
    as_of: str | None = None,
) -> SecFundamentalsResult:
    revenue_facts = _annual_facts(payload, _REVENUE_TAGS, units=("USD",))
    gross_profit_facts = _annual_facts(payload, _GROSS_PROFIT_TAGS, units=("USD",))
    eps_facts = _annual_facts(payload, _EPS_TAGS, units=("USD/shares", "USD/shares"))
    operating_cash_flow_facts = _annual_facts(payload, _OPERATING_CASH_FLOW_TAGS, units=("USD",))
    capex_facts = _annual_facts(payload, _CAPEX_TAGS, units=("USD",))
    asset_facts = _instant_facts(payload, _ASSETS_TAGS, units=("USD",))
    debt_facts = _instant_facts(payload, _DEBT_TAGS, units=("USD",))

    latest_revenue = _latest(revenue_facts)
    prior_revenue = _prior_year(latest_revenue, revenue_facts)
    latest_gross_profit = _latest(gross_profit_facts)
    latest_eps = _latest(eps_facts)
    prior_eps = _prior_year(latest_eps, eps_facts)
    latest_cfo = _latest(operating_cash_flow_facts)
    latest_capex = _latest(capex_facts)
    latest_assets = _latest(asset_facts)
    latest_debt = _debt_value(debt_facts)

    revenue = _fact_value(latest_revenue)
    fundamentals = FundamentalsLayer(
        revenue_growth_ttm=_growth_pct(_fact_value(latest_revenue), _fact_value(prior_revenue)),
        eps_growth_ttm=_growth_pct(_fact_value(latest_eps), _fact_value(prior_eps)),
        fcf_growth_ttm=None,
        gross_margin=_ratio_pct(_fact_value(latest_gross_profit), revenue),
        fcf_margin=_fcf_margin(_fact_value(latest_cfo), _fact_value(latest_capex), revenue),
        debt_ratio=_ratio(latest_debt, _fact_value(latest_assets)),
    )
    missing = _missing_fields(fundamentals)
    stale = _stale_fields([latest_revenue, latest_gross_profit, latest_eps], as_of=as_of)
    source_confidence = 0.86 if len(missing) <= 3 else 0.68 if len(missing) <= 5 else 0.45
    freshness_score = 0.82 if not stale else 0.55
    refs = [
        SourceRef(
            source_type="sec.companyfacts",
            source_id=f"CIK{cik}",
            url=_SEC_FACTS_URL.format(cik=cik),
            confidence=source_confidence,
            observed_at=_utc_now().isoformat(),
        )
    ]
    return SecFundamentalsResult(
        ticker=ticker,
        cik=cik,
        fundamentals=fundamentals,
        source_refs=refs,
        missing_fields=missing,
        stale_fields=stale,
        source_confidence=source_confidence,
        freshness_score=freshness_score,
        raw={
            "latest_revenue": latest_revenue,
            "latest_gross_profit": latest_gross_profit,
            "latest_eps": latest_eps,
            "latest_cfo": latest_cfo,
            "latest_capex": latest_capex,
            "latest_assets": latest_assets,
            "debt_facts": debt_facts,
        },
    )


def _annual_facts(
    payload: dict[str, Any],
    tags: tuple[str, ...],
    *,
    units: tuple[str, ...],
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for tag in tags:
        for row in _rows_for_tag(payload, tag, units=units):
            if str(row.get("form") or "").upper() not in {"10-K", "10-K/A"}:
                continue
            if str(row.get("fp") or "").upper() != "FY":
                continue
            if _fact_value(row) is None:
                continue
            out.append({**row, "_tag": tag})
    return _dedupe_facts(out)


def _instant_facts(
    payload: dict[str, Any],
    tags: tuple[str, ...],
    *,
    units: tuple[str, ...],
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for tag in tags:
        for row in _rows_for_tag(payload, tag, units=units):
            if str(row.get("form") or "").upper() not in {"10-K", "10-K/A", "10-Q", "10-Q/A"}:
                continue
            if _fact_value(row) is None:
                continue
            out.append({**row, "_tag": tag})
    return _dedupe_facts(out)


def _rows_for_tag(
    payload: dict[str, Any],
    tag: str,
    *,
    units: tuple[str, ...],
) -> list[dict[str, Any]]:
    concept = ((payload.get("facts") or {}).get("us-gaap") or {}).get(tag) or {}
    by_unit = concept.get("units") or {}
    rows: list[dict[str, Any]] = []
    for unit in units:
        unit_rows = by_unit.get(unit)
        if isinstance(unit_rows, list):
            rows.extend(row for row in unit_rows if isinstance(row, dict))
    if rows:
        return rows
    for unit_rows in by_unit.values():
        if isinstance(unit_rows, list):
            rows.extend(row for row in unit_rows if isinstance(row, dict))
    return rows


def _dedupe_facts(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in rows:
        key = (str(row.get("_tag") or ""), str(row.get("fy") or ""), str(row.get("end") or ""))
        existing = by_key.get(key)
        if existing is None or str(row.get("filed") or "") > str(existing.get("filed") or ""):
            by_key[key] = row
    return sorted(by_key.values(), key=lambda r: (str(r.get("end") or ""), str(r.get("filed") or "")), reverse=True)


def _latest(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    return rows[0] if rows else None


def _prior_year(latest: dict[str, Any] | None, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if latest is None:
        return None
    try:
        target_fy = int(latest.get("fy")) - 1
    except Exception:
        target_fy = None
    if target_fy is not None:
        for row in rows:
            try:
                if int(row.get("fy")) == target_fy:
                    return row
            except Exception:
                continue
    return rows[1] if len(rows) > 1 else None


def _latest_by_tag(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_tag: dict[str, dict[str, Any]] = {}
    for row in rows:
        tag = str(row.get("_tag") or "")
        if tag and tag not in by_tag:
            by_tag[tag] = row
    return by_tag


def _debt_value(rows: list[dict[str, Any]]) -> float | None:
    by_tag = _latest_by_tag(rows)
    split_values = [
        _fact_value(by_tag.get("LongTermDebtCurrent")),
        _fact_value(by_tag.get("LongTermDebtNoncurrent")),
    ]
    split_values = [value for value in split_values if value is not None]
    if split_values:
        return sum(split_values)

    total_values = [
        _fact_value(by_tag.get("LongTermDebt")),
        _fact_value(by_tag.get("DebtCurrent")),
    ]
    values = [value for value in total_values if value is not None]
    values = [value for value in values if value is not None]
    return sum(values) if values else None


def _fact_value(row: dict[str, Any] | None) -> float | None:
    if not row:
        return None
    try:
        return float(row.get("val"))
    except Exception:
        return None


def _growth_pct(current: float | None, prior: float | None) -> float | None:
    if current is None or prior is None or prior == 0:
        return None
    return round((current - prior) / abs(prior) * 100.0, 2)


def _ratio_pct(numerator: float | None, denominator: float | None) -> float | None:
    ratio = _ratio(numerator, denominator)
    return None if ratio is None else round(ratio * 100.0, 2)


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None or denominator == 0:
        return None
    return round(numerator / denominator, 4)


def _fcf_margin(cfo: float | None, capex: float | None, revenue: float | None) -> float | None:
    if cfo is None or capex is None or revenue is None or revenue == 0:
        return None
    return round((cfo - abs(capex)) / revenue * 100.0, 2)


def _missing_fields(fundamentals: FundamentalsLayer) -> list[str]:
    return [
        f"fundamentals.{name}"
        for name, value in fundamentals.model_dump().items()
        if value is None
    ]


def _stale_fields(facts: list[dict[str, Any] | None], *, as_of: str | None) -> list[str]:
    if not as_of:
        return []
    try:
        as_of_date = datetime.fromisoformat(str(as_of)[:10]).date()
    except Exception:
        return []
    stale: list[str] = []
    for row in facts:
        if not row:
            continue
        try:
            filed = datetime.fromisoformat(str(row.get("filed") or "")[:10]).date()
        except Exception:
            continue
        if as_of_date - filed > timedelta(days=460):
            stale.append(f"sec.{row.get('_tag')}")
    return list(dict.fromkeys(stale))


def _parse_sec_ticker_cik_map(data: Any) -> dict[str, str]:
    if not isinstance(data, dict):
        return {}
    out: dict[str, str] = {}
    for row in data.values():
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").upper()
        cik = row.get("cik_str")
        if ticker and cik is not None:
            out[ticker] = str(cik).zfill(10)
    return out


def _empty_result(ticker: str, cik: str | None, *, reason: str) -> SecFundamentalsResult:
    return SecFundamentalsResult(
        ticker=ticker,
        cik=cik,
        fundamentals=FundamentalsLayer(),
        missing_fields=[
            "fundamentals.revenue_growth_ttm",
            "fundamentals.eps_growth_ttm",
            "fundamentals.fcf_growth_ttm",
            "fundamentals.gross_margin",
            "fundamentals.fcf_margin",
            "fundamentals.pe",
            "fundamentals.peg",
            "fundamentals.debt_ratio",
        ],
        source_confidence=0.0,
        freshness_score=0.0,
        raw={"error": reason},
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)
