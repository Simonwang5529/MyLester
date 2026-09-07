"""L1 fundamental inflection and L3 quality, computed point-in-time.

Spec: the long-horizon selector lane. Every value is derived from EDGAR facts
filtered to `filed <= as_of`, so a feature can never see a filing that had not
happened yet.

Two rules that shape the whole module:

- **Missing is missing.** A feature with no data returns value=None and a
  reason. Substituting zero would make a company with no reported buybacks look
  identical to one with no dilution, and would silently pass gates.
- **Year-over-year, not sequential.** Retailers earn most of their profit in one
  quarter; comparing Q4 to Q3 measures the calendar, not the business. Every
  delta compares a quarter to the same quarter a year earlier.

L3 is a risk gate, not an alpha score. Nothing here is meant to be maximised.
"""

from __future__ import annotations

import statistics
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[5] / "scripts"))

from edgar_pit_adapter import quarterly, quarterly_flow  # noqa: E402

# Flow items are filed year-to-date and must be differenced; stock items are
# instants. Getting this wrong compares a nine-month total to a quarter.
FLOW_FIELDS = {"revenue", "gross_profit", "operating_income", "net_income",
               "cfo", "capex", "sbc", "interest_expense", "dep_amort"}

NO_SOURCE = {
    "guidance_delta": "no PIT guidance source",
    "backlog_growth": "backlog/RPO is not an XBRL concept",
    "customer_concentration": "only in 10-K text, no parser",
}


@dataclass(frozen=True)
class Feature:
    """A value plus everything needed to audit when it became knowable."""

    value: float | None
    source_date: str | None = None      # fiscal period end
    available_at: str | None = None     # SEC filing date
    fiscal_period: str | None = None
    missing_reason: str | None = None

    @classmethod
    def missing(cls, reason: str) -> Feature:
        return cls(value=None, missing_reason=reason)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# A concept a filer has stopped tagging keeps returning its last value forever.
# CBRL dropped the GrossProfit tag in 2015 and the margin delta was still being
# computed from 2015 numbers in 2026 — not look-ahead, but silent contamination
# that looks entirely plausible. Two quarters plus filing lag is the cutoff.
MAX_STALENESS_DAYS = 200


def _ordinal(iso: str | None) -> int | None:
    if not iso:
        return None
    from datetime import date as _date

    try:
        y, m, d = (int(part) for part in iso.split("-"))
        return _date(y, m, d).toordinal()
    except (ValueError, TypeError):
        return None


def _series(facts: dict, field: str, as_of: str, periods: int = 12) -> list[dict[str, Any]]:
    fn = quarterly_flow if field in FLOW_FIELDS else quarterly
    rows = fn(facts, field, as_of, periods=periods)
    cutoff = _ordinal(as_of)
    if cutoff is None or not rows:
        return rows
    newest = _ordinal(rows[0].get("end"))
    if newest is None or cutoff - newest > MAX_STALENESS_DAYS:
        return []
    return rows


def _at(rows: list[dict[str, Any]], index: int) -> dict[str, Any] | None:
    return rows[index] if len(rows) > index else None


def _feature(row: dict[str, Any] | None, value: float | None, reason: str) -> Feature:
    if row is None or value is None:
        return Feature.missing(reason)
    return Feature(
        value=value,
        source_date=row.get("end"),
        available_at=row.get("filed"),
        fiscal_period=f"{row.get('fy') or ''}{row.get('fp') or ''}" or None,
    )


def _ttm(rows: list[dict[str, Any]], offset: int = 0) -> tuple[float | None, dict | None]:
    """Trailing four quarters ending `offset` quarters back."""
    window = rows[offset: offset + 4]
    if len(window) < 4 or any(r.get("val") is None for r in window):
        return None, None
    return float(sum(r["val"] for r in window)), window[0]


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None or denominator == 0:
        return None
    return numerator / denominator


def _yoy_delta_ratio(
    facts: dict, as_of: str, num_field: str, den_field: str
) -> tuple[float | None, dict | None]:
    """Change in num/den between the latest quarter and the same quarter a year
    earlier. Both quarters must exist; a partial comparison is not a delta."""
    num = _series(facts, num_field, as_of)
    den = _series(facts, den_field, as_of)
    if len(num) < 5 or len(den) < 5:
        return None, None
    now = _ratio(num[0].get("val"), den[0].get("val"))
    prior = _ratio(num[4].get("val"), den[4].get("val"))
    if now is None or prior is None:
        return None, None
    return now - prior, num[0]


def l1_fundamental_inflection(facts: dict, as_of: str) -> dict[str, Feature]:
    """Is the business improving — not, is the company good."""
    out: dict[str, Feature] = {}
    revenue = _series(facts, "revenue", as_of)

    # growth and its second derivative: the market is likelier to misprice a
    # change in direction than a level it has watched for years
    growths: list[float | None] = []
    for i in (0, 1):
        now, prior = _at(revenue, i), _at(revenue, i + 4)
        if now and prior and prior.get("val"):
            growths.append(now["val"] / prior["val"] - 1)
        else:
            growths.append(None)
    out["revenue_growth_yoy"] = _feature(
        _at(revenue, 0), growths[0], "need 5 quarters of revenue"
    )
    accel = (
        growths[0] - growths[1] if growths[0] is not None and growths[1] is not None else None
    )
    out["revenue_growth_acceleration"] = _feature(
        _at(revenue, 0), accel, "need 6 quarters of revenue"
    )

    eps = _series(facts, "eps_diluted", as_of)
    eps_growths: list[float | None] = []
    for i in (0, 1):
        now, prior = _at(eps, i), _at(eps, i + 4)
        if now and prior and prior.get("val"):
            eps_growths.append(now["val"] / abs(prior["val"]) - 1)
        else:
            eps_growths.append(None)
    out["eps_growth_acceleration"] = _feature(
        _at(eps, 0),
        eps_growths[0] - eps_growths[1]
        if eps_growths[0] is not None and eps_growths[1] is not None
        else None,
        "need 6 quarters of diluted EPS",
    )

    for name, num in (
        ("gross_margin_delta", "gross_profit"),
        ("operating_margin_delta", "operating_income"),
    ):
        value, row = _yoy_delta_ratio(facts, as_of, num, "revenue")
        out[name] = _feature(row, value, f"need 5 quarters of {num} and revenue")

    # free cash flow is derived, so it gets its own margin path
    cfo = _series(facts, "cfo", as_of)
    capex = _series(facts, "capex", as_of)
    fcf_margins: list[float | None] = []
    for i in (0, 4):
        c, x, r = _at(cfo, i), _at(capex, i), _at(revenue, i)
        if c and x and r and r.get("val"):
            fcf_margins.append((c["val"] - x["val"]) / r["val"])
        else:
            fcf_margins.append(None)
    out["fcf_margin_delta"] = _feature(
        _at(cfo, 0),
        fcf_margins[0] - fcf_margins[1]
        if fcf_margins[0] is not None and fcf_margins[1] is not None
        else None,
        "need 5 quarters of cash flow, capex and revenue",
    )

    # working-capital warnings: revenue that arrives as inventory or as an
    # unpaid invoice is weaker than revenue that arrives as cash
    for name, num in (
        ("inventory_vs_revenue_delta", "inventory"),
        ("receivables_vs_revenue_delta", "receivables"),
    ):
        value, row = _yoy_delta_ratio(facts, as_of, num, "revenue")
        out[name] = _feature(row, value, f"need 5 quarters of {num} and revenue")

    for name, reason in NO_SOURCE.items():
        if name in ("guidance_delta", "backlog_growth"):
            out[name] = Feature.missing(reason)
    return out


def l3_quality_compounder(facts: dict, as_of: str) -> dict[str, Feature]:
    """Can this company keep a thesis alive for two quarters — a gate, not a score."""
    out: dict[str, Feature] = {}
    revenue = _series(facts, "revenue", as_of)
    cfo = _series(facts, "cfo", as_of)
    capex = _series(facts, "capex", as_of)

    ttm_cfo, cfo_row = _ttm(cfo)
    ttm_capex, _ = _ttm(capex)
    ttm_fcf = (
        ttm_cfo - ttm_capex if ttm_cfo is not None and ttm_capex is not None else None
    )
    out["ttm_fcf"] = _feature(cfo_row, ttm_fcf, "need 4 quarters of cash flow and capex")
    out["ttm_fcf_positive"] = _feature(
        cfo_row,
        float(ttm_fcf > 0) if ttm_fcf is not None else None,
        "need 4 quarters of cash flow and capex",
    )

    ttm_ni, _ = _ttm(_series(facts, "net_income", as_of))
    out["fcf_conversion"] = _feature(
        cfo_row, _ratio(ttm_fcf, ttm_ni), "need TTM free cash flow and net income"
    )

    # stability, not level: a 30% margin that swings 8 points is not a moat
    margins = []
    gross = _series(facts, "gross_profit", as_of)
    for i in range(min(len(gross), len(revenue), 8)):
        m = _ratio(gross[i].get("val"), revenue[i].get("val"))
        if m is not None:
            margins.append(m)
    out["gross_margin_stability"] = _feature(
        _at(gross, 0),
        statistics.pstdev(margins) if len(margins) >= 4 else None,
        "need 4 quarters of gross profit and revenue",
    )

    ttm_op, op_row = _ttm(_series(facts, "operating_income", as_of))
    equity = _at(_series(facts, "equity", as_of), 0)
    cash = _at(_series(facts, "cash", as_of), 0)
    debt_lt = _at(_series(facts, "debt_lt", as_of), 0)
    debt_st = _at(_series(facts, "debt_st", as_of), 0)
    total_debt = sum(
        r["val"] for r in (debt_lt, debt_st) if r and r.get("val") is not None
    ) if (debt_lt or debt_st) else None
    net_debt = (
        total_debt - cash["val"]
        if total_debt is not None and cash and cash.get("val") is not None
        else None
    )
    invested = (
        equity["val"] + total_debt
        if equity and equity.get("val") is not None and total_debt is not None
        else None
    )
    # pre-tax: the effective tax rate is not reliably available point-in-time,
    # and inventing one would be worse than naming the omission
    out["roic_pretax"] = _feature(
        op_row, _ratio(ttm_op, invested), "need TTM operating income, equity and debt"
    )

    ttm_da, _ = _ttm(_series(facts, "dep_amort", as_of))
    ttm_ebitda = ttm_op + ttm_da if ttm_op is not None and ttm_da is not None else None
    out["net_debt_to_ebitda"] = _feature(
        op_row, _ratio(net_debt, ttm_ebitda), "need net debt and TTM EBITDA"
    )

    ttm_interest, _ = _ttm(_series(facts, "interest_expense", as_of))
    out["interest_coverage"] = _feature(
        op_row, _ratio(ttm_op, ttm_interest), "need TTM operating income and interest"
    )

    shares = _series(facts, "shares_diluted", as_of)
    now, prior = _at(shares, 0), _at(shares, 4)
    out["share_count_growth_yoy"] = _feature(
        now,
        now["val"] / prior["val"] - 1 if now and prior and prior.get("val") else None,
        "need 5 quarters of diluted share count",
    )

    ttm_sbc, sbc_row = _ttm(_series(facts, "sbc", as_of))
    ttm_rev, _ = _ttm(revenue)
    out["sbc_pct_revenue"] = _feature(
        sbc_row, _ratio(ttm_sbc, ttm_rev), "need TTM stock compensation and revenue"
    )

    # Sloan accruals: earnings the cash flow statement does not corroborate
    assets = _at(_series(facts, "assets", as_of), 0)
    out["accrual_ratio"] = _feature(
        assets,
        _ratio(ttm_ni - ttm_cfo, assets["val"])
        if ttm_ni is not None and ttm_cfo is not None and assets and assets.get("val")
        else None,
        "need TTM net income, cash flow and total assets",
    )

    out["customer_concentration"] = Feature.missing(NO_SOURCE["customer_concentration"])
    return out


def coverage(features: dict[str, Feature]) -> tuple[int, int]:
    present = sum(1 for f in features.values() if f.value is not None)
    return present, len(features)
