"""long_horizon_selector_v2 — candidate rules, offline until a before/after says otherwise.

Two changes to v1, both measurement defects rather than alpha ideas, and
neither promoted: `scripts/long_horizon_selector_v2_compare.py` runs them
beside v1 and reports what moves. Nothing here is imported by the live lane.

1. PEER COHORT LADDER. v1 ranks a name's forward P/E against the WHOLE
   screened universe — 2,342 names, banks beside biotech beside semis — and
   that ranking is a hard gate (>0.90 fails the name absent a growth override)
   as well as the input to `valuation_state`, which sizes the entry band. A
   cross-sector P/E ranking is not a valuation statement.

   Ladder (owner decision 2026-08-08): industry cohort with n>=15, else sector
   with n>=30, else UNKNOWN. Whole-market percentile is still computed and
   recorded, but only as description — it may never drive the hard gate again.
   UNKNOWN is the honest answer for a name with no comparable cohort, and the
   caller must treat it as "no valuation opinion", not as "cheap".

2. NET DEBT / EV. v1 passes `net_debt=None` unconditionally, so EV/Sales and
   EV/EBITDA have never once been computed and L4 is forward P/E and PEG.

   The naive fix — sum `debt_lt` and `debt_st`, subtract `cash` — is wrong on
   this cache, and measuring first is what caught it: in a 300-name sample,
   38% of usable names carry `debt_lt` with NO `debt_st`. Summing what is
   present understates total debt, which understates EV, which makes the name
   look CHEAPER — an error in the dangerous direction, and silent. Absence is
   ambiguous (genuinely no short-term debt, or an uncaptured tag), and this
   module refuses to guess: EV is computed only when both legs resolve, and
   `basis` records why when it does not.

   Net cash is a real state, not an error — 36 of 147 usable names in the same
   sample — so a negative net debt is passed through, never clamped.

PIT: every fact row carries `filed`, verified present on 147/147 usable rows,
so the availability date the lane already uses for L1/L3 is available here too.
"""

from __future__ import annotations

from statistics import median
from typing import Any, Iterable

#: Cohort floors, frozen by owner decision 2026-08-08.
MIN_INDUSTRY_COHORT = 15
MIN_SECTOR_COHORT = 30

UNKNOWN = "UNKNOWN"

BOTH_LEGS = "both_legs"
LONG_TERM_ONLY = "long_term_only"
NO_DEBT_DATA = "no_debt_data"
NO_CASH_DATA = "no_cash_data"
MIXED_PERIOD = "mixed_period"


#: Live v1 requires this many peers before it will produce a percentile at all
#: (`long_horizon_lane_run`: `len(pes) >= 5`). Reproduced so the comparison
#: differs from v1 in the peer POPULATION and in nothing else.
MIN_PERCENTILE_POPULATION = 5

#: v1 counts peers STRICTLY below: `sum(1 for p in pes if p < pe) / len(pes)`.
#: v2's first draft used `<=`, and that one character moved 31 hard-gate
#: results on its own — the 43/38 flip counts it produced were not a cohort
#: effect at all. Convention is recorded in the artifact, not just here.
PERCENTILE_TIE_CONVENTION = "strictly_less_than"


def percentile_of(value: float, population: Iterable[float]) -> float | None:
    """v1's percentile, character for character: fraction STRICTLY below.

    None below `MIN_PERCENTILE_POPULATION`, because that is where v1 stops
    having an opinion too.
    """
    pop = [p for p in population if p is not None]
    if len(pop) < MIN_PERCENTILE_POPULATION:
        return None
    return sum(1 for p in pop if p < value) / len(pop)


def cohort_percentile(
    ticker: str,
    *,
    pe_by_ticker: dict[str, float],
    industry_by_ticker: dict[str, str],
    sector_by_ticker: dict[str, str],
) -> dict[str, Any]:
    """Forward-P/E percentile against the tightest cohort that qualifies.

    Returns {percentile, cohort, cohort_size, gateable}. `gateable` is False
    for UNKNOWN: the hard gate must not fire on a name whose cohort could not
    be formed, and must not read UNKNOWN as cheap either.
    """
    own = pe_by_ticker.get(ticker)
    if own is None:
        return {"percentile": None, "cohort": UNKNOWN, "cohort_size": 0,
                "gateable": False, "reason": "no forward P/E for this name"}

    for label, mapping, floor in (
        ("industry", industry_by_ticker, MIN_INDUSTRY_COHORT),
        ("sector", sector_by_ticker, MIN_SECTOR_COHORT),
    ):
        key = str(mapping.get(ticker) or "").strip().upper()
        if not key:
            continue
        peers = [pe_by_ticker[t] for t, k in mapping.items()
                 if str(k or "").strip().upper() == key and t in pe_by_ticker]
        if len(peers) >= floor:
            return {
                "percentile": percentile_of(own, peers),
                "cohort": f"{label}:{key}",
                "cohort_size": len(peers),
                "gateable": True,
                "reason": "",
            }

    return {"percentile": None, "cohort": UNKNOWN, "cohort_size": 0, "gateable": False,
            "reason": f"no industry cohort >= {MIN_INDUSTRY_COHORT} "
                      f"and no sector cohort >= {MIN_SECTOR_COHORT}"}


def net_debt_components(facts: dict[str, Any], as_of: str) -> dict[str, Any]:
    """{net_debt, basis, filed, ...} from the same PIT EDGAR facts L1/L3 read.

    `net_debt` is None unless BOTH debt legs and cash resolve. Summing only the
    long leg is not a conservative approximation — it makes EV smaller and the
    name cheaper — so it is reported as `long_term_only` and left unusable.
    Negative net debt (net cash) is a real balance sheet, passed through.
    """
    from v3.agents.investment.long_horizon.features import _at, _series

    cash = _at(_series(facts, "cash", as_of), 0)
    debt_lt = _at(_series(facts, "debt_lt", as_of), 0)
    debt_st = _at(_series(facts, "debt_st", as_of), 0)

    def _val(row):
        return row.get("val") if row and row.get("val") is not None else None

    cash_v, lt_v, st_v = _val(cash), _val(debt_lt), _val(debt_st)
    if cash_v is None:
        return {"net_debt": None, "basis": NO_CASH_DATA, "filed": None}
    if lt_v is None and st_v is None:
        return {"net_debt": None, "basis": NO_DEBT_DATA, "filed": cash.get("filed")}
    if lt_v is None or st_v is None:
        return {
            "net_debt": None,
            "basis": LONG_TERM_ONLY if st_v is None else "short_term_only",
            "filed": cash.get("filed"),
            "partial_total_debt": (lt_v or 0.0) + (st_v or 0.0),
        }
    # All three legs must describe the SAME balance sheet. 16 of 622 otherwise
    # usable names mix fiscal periods — a cash figure from one quarter netted
    # against debt from another is not a net debt, it is two balance sheets
    # subtracted. Refused rather than reported, and counted separately so the
    # honest EV coverage number is the same-period one.
    ends = {str(r.get("end")) for r in (cash, debt_lt, debt_st)}
    if len(ends) > 1:
        return {
            "net_debt": None,
            "basis": MIXED_PERIOD,
            "filed": cash.get("filed"),
            "periods": sorted(ends),
        }
    # `filed` is the availability date of the newest input, so the caller
    # inherits the same PIT stamp L1/L3 features carry.
    filed = max(
        (r.get("filed") for r in (cash, debt_lt, debt_st) if r and r.get("filed")),
        default=None,
    )
    return {
        "net_debt": lt_v + st_v - cash_v,
        "basis": BOTH_LEGS,
        "period_end": cash.get("end"),
        "filed": filed,
        "total_debt": lt_v + st_v,
        "cash": cash_v,
    }


def cohort_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate of `cohort_percentile` outputs, for the before/after report."""
    by_cohort: dict[str, int] = {}
    sizes = []
    for row in rows:
        label = str(row.get("cohort") or UNKNOWN).split(":", 1)[0]
        by_cohort[label] = by_cohort.get(label, 0) + 1
        if row.get("cohort_size"):
            sizes.append(row["cohort_size"])
    return {
        "by_cohort_kind": by_cohort,
        "median_cohort_size": median(sizes) if sizes else None,
        "gateable": sum(1 for r in rows if r.get("gateable")),
        "total": len(rows),
    }
