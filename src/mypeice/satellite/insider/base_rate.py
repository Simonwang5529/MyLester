from __future__ import annotations

import random
from statistics import mean, median

WINDOWS = ("1d", "5d", "21d", "63d")


def _dedup_by_cluster_identity(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    """Collapse rows sharing a cluster identity (ticker, cluster_asof_date),
    keeping the latest occurrence. Rows missing either key are never collapsed,
    so callers passing bare metric rows are unaffected. Defense-in-depth so a
    duplicated ledger row can never inflate the gate's effective_n."""
    result: list[dict[str, object]] = []
    index_by_key: dict[tuple[str, str], int] = {}
    for row in rows:
        ticker = row.get("ticker")
        day = row.get("cluster_asof_date")
        if ticker is None or day is None:
            result.append(row)
            continue
        key = (str(ticker), str(day))
        if key in index_by_key:
            result[index_by_key[key]] = row
        else:
            index_by_key[key] = len(result)
            result.append(row)
    return result


def compute_base_rate(
    rows: list[dict[str, object]],
    *,
    min_powered_n: int = 40,
    promising_n: int = 30,
) -> dict[str, object]:
    rows = _dedup_by_cluster_identity(rows)
    windows: dict[str, object] = {}
    for window in WINDOWS:
        field = f"excess_vs_sector_{window}"
        spy_field = f"excess_vs_spy_{window}"
        values = []
        spy_values = []
        for row in rows:
            sector_unknown = row.get("sector_unknown") is True
            raw = row.get(field)
            spy = row.get(spy_field)
            if raw is None and sector_unknown and spy is not None:
                values.append(float(spy))
            elif raw is not None:
                values.append(float(raw))

            # SPY metrics are reported independently of sector fallback logic.
            # They should summarize the complete SPY-excess view when present.
            if spy is not None:
                spy_values.append(float(spy))

        sector_summary = _summarize_values(
            values,
            min_powered_n=min_powered_n,
            promising_n=promising_n,
            include_verdict=True,
            field_prefix="sector",
        )
        spy_summary = _summarize_values(
            spy_values,
            min_powered_n=min_powered_n,
            promising_n=promising_n,
            include_verdict=False,
            field_prefix="spy",
        )
        spy_summary["spy_hit_rate"] = spy_summary.pop("hit_rate")
        spy_summary["spy_effective_n"] = spy_summary.pop("effective_n")
        windows[window] = {
            **sector_summary,
            **spy_summary,
        }

    return {
        "event_count": len(rows),
        "fallback_spy_sector_unknown_events": sum(
            1 for row in rows if row.get("sector_unknown") is True
        ),
        "windows": windows,
    }


NON_PIT_SMOKE_TEST = "NON_PIT_SMOKE_TEST"


def provenance_fields(evidence_grade: str | None) -> dict[str, object]:
    """Provenance stamp for a base-rate report. A NON_PIT_SMOKE_TEST grade marks
    the report as non-upgrade evidence: the universe metadata is not point-in-time,
    so any POSITIVE_POWERED verdict is survivorship-biased and must never be read
    as a promotion-gate pass."""
    if evidence_grade == NON_PIT_SMOKE_TEST:
        return {
            "evidence_grade": NON_PIT_SMOKE_TEST,
            "promotion_eligible": False,
            "primary_blocking_reason": "SURVIVORSHIP_BIAS_METADATA_NOT_POINT_IN_TIME",
            "upgrade_verdict": "NOT_ELIGIBLE_NON_PIT_SMOKE_TEST",
        }
    if evidence_grade is not None:
        return {"evidence_grade": evidence_grade}
    return {}


def render_markdown_report(report: dict[str, object]) -> str:
    windows = report["windows"]
    lines = [
        "# Insider Cluster Satellite Base Rate",
        "",
    ]
    if report.get("evidence_grade") == NON_PIT_SMOKE_TEST:
        lines += [
            "> **This report is not upgrade evidence.** evidence_grade="
            f"{NON_PIT_SMOKE_TEST}: universe metadata is not point-in-time, so the "
            "verdicts below carry survivorship bias and cannot pass the promotion gate.",
            "",
        ]
    lines += [
        f"event_count: {report['event_count']}",
        f"fallback_spy_sector_unknown_events: {report['fallback_spy_sector_unknown_events']}",
        "",
        "| window | effective_n | median_sector_excess | sector_ci_low | sector_ci_high | "
        "median_spy_excess | spy_ci_low | spy_ci_high | verdict |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for window, payload in windows.items():
        row = payload
        lines.append(
            f"| {window} | {row['effective_n']} | "
            f"{row['median_excess_vs_sector']:.6f} | "
            f"{row['median_excess_vs_sector_ci_low']:.6f} | "
            f"{row['median_excess_vs_sector_ci_high']:.6f} | "
            f"{row['median_excess_vs_spy']:.6f} | "
            f"{row['median_excess_vs_spy_ci_low']:.6f} | "
            f"{row['median_excess_vs_spy_ci_high']:.6f} | "
            f"{row['verdict']} |"
        )
    return "\n".join(lines) + "\n"


def _summarize_values(
    values: list[float],
    min_powered_n: int,
    promising_n: int,
    include_verdict: bool = False,
    field_prefix: str = "sector",
) -> dict[str, object]:
    n = len(values)
    if not values:
        return {
            "effective_n": 0,
            f"mean_excess_vs_{field_prefix}": 0.0,
            f"median_excess_vs_{field_prefix}": 0.0,
            f"median_excess_vs_{field_prefix}_ci_low": 0.0,
            f"median_excess_vs_{field_prefix}_ci_high": 0.0,
            "hit_rate": 0.0,
            **({"verdict": "INSUFFICIENT_POWER"} if include_verdict else {}),
        }

    ci_low, ci_high = _bootstrap_median_ci(values)
    med = median(values)
    if include_verdict and n >= min_powered_n and ci_low > 0:
        verdict = "POSITIVE_POWERED"
    elif include_verdict and n >= min_powered_n and ci_high < 0:
        verdict = "NEGATIVE_POWERED"
    elif include_verdict and n >= min_powered_n:
        # Adequate power, CI straddles 0: a powered null (basis to kill), NOT
        # "insufficient power" (basis to keep collecting).
        verdict = "POWERED_NULL"
    elif include_verdict and n >= promising_n and ci_low > 0:
        verdict = "PROMISING_UNDERPOWERED"
    else:
        verdict = "INSUFFICIENT_POWER"

    return {
        "effective_n": n,
        f"mean_excess_vs_{field_prefix}": mean(values),
        f"median_excess_vs_{field_prefix}": med,
        f"median_excess_vs_{field_prefix}_ci_low": ci_low,
        f"median_excess_vs_{field_prefix}_ci_high": ci_high,
        "hit_rate": sum(1 for value in values if value > 0) / n,
        **({"verdict": verdict} if include_verdict else {}),
    }


def _bootstrap_median_ci(values: list[float], *, samples: int = 1000) -> tuple[float, float]:
    rng = random.Random(17)
    medians: list[float] = []
    for _ in range(samples):
        draw = [values[rng.randrange(len(values))] for _ in values]
        medians.append(median(draw))
    medians.sort()
    return medians[int(samples * 0.025)], medians[int(samples * 0.975)]
