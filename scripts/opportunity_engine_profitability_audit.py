#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

DEFAULT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPORTS_DIR = DEFAULT_ROOT / "outputs" / "reports"
DEFAULT_OUT_JSON = DEFAULT_REPORTS_DIR / "opportunity_engine_profitability_audit.json"
DEFAULT_OUT_MD = DEFAULT_ROOT / "docs" / "research" / "conclusions" / "2026-06-opportunity-engine-profitability-audit.md"

PHASE_FILES = {
    "phase8": "phase8_short_horizon_replay_report.json",
    "phase10": "phase10_risk_policy_report.json",
    "phase11": "phase11_protocol_integration_report.json",
    "phase12e": "phase12e_percent_sizing_report.json",
    "phase75": "phase75_ranking_causality_audit.json",
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Opportunity Engine profitability audit.")
    parser.add_argument("--reports-dir", default=str(DEFAULT_REPORTS_DIR))
    parser.add_argument("--out-json", default=str(DEFAULT_OUT_JSON))
    parser.add_argument("--out-md", default=str(DEFAULT_OUT_MD))
    args = parser.parse_args()

    report = build_opportunity_engine_profitability_audit(
        reports_dir=Path(args.reports_dir).expanduser().resolve(),
    )
    out_json = Path(args.out_json).expanduser().resolve()
    out_md = Path(args.out_md).expanduser().resolve()
    out_json.write_text(json.dumps(report, indent=2, sort_keys=True))
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(_markdown(report))
    print(f"Wrote {out_json}")
    print(f"Wrote {out_md}")


def build_opportunity_engine_profitability_audit(*, reports_dir: str | Path) -> dict[str, Any]:
    reports_dir = Path(reports_dir)
    phase8 = _read_report(reports_dir, PHASE_FILES["phase8"])
    phase10 = _read_report(reports_dir, PHASE_FILES["phase10"])
    phase11 = _read_report(reports_dir, PHASE_FILES["phase11"])
    phase12e = _read_report(reports_dir, PHASE_FILES["phase12e"])
    phase75 = _read_report(reports_dir, PHASE_FILES["phase75"])

    selection = _selection_readout(phase8)
    protocol = _protocol_readout(phase10, phase11)
    sizing = _sizing_readout(phase12e)
    rank = _rank_readout(phase75)
    verdict = _final_verdict(rank, selection, protocol, sizing)

    return {
        "generated_from": "opportunity_engine_profitability_audit",
        "reports_dir": str(reports_dir),
        "verdict": verdict,
        "engine_structure": {
            "universe_layer": "extended_universe + core_universe split",
            "discovery_layers": ["flow", "recovery", "catalyst", "macro", "event"],
            "aggregation_layer": "opportunity_grader / opportunity_tier",
            "risk_layer": "risk_qualification",
            "execution_layer": "execution_qualification",
            "validation_layers": ["shadow_live", "paper_trading", "forward_outcome_tracking"],
        },
        "selection_evidence": selection,
        "protocol_evidence": protocol,
        "sizing_evidence": sizing,
        "rank_causality_evidence": rank,
    }


def _read_report(reports_dir: Path, filename: str) -> dict[str, Any]:
    path = reports_dir / filename
    with path.open() as fh:
        return json.load(fh)


def _selection_readout(phase8: dict[str, Any]) -> dict[str, Any]:
    topn = phase8.get("topn_results") or {}
    return {
        "top1": _pick(topn.get("top1")),
        "top3": _pick(topn.get("top3")),
        "top5": _pick(topn.get("top5")),
        "interpretation": "Top1/Top3/Top5 all show positive 3D alpha; top3 is the strongest of the three in the current report set.",
    }


def _protocol_readout(phase10: dict[str, Any], phase11: dict[str, Any]) -> dict[str, Any]:
    baseline = _pick((phase10.get("policy_comparison") or {}).get("baseline"))
    followthrough = _pick((phase10.get("policy_comparison") or {}).get("followthrough_only_add"))
    risky = _pick((phase10.get("policy_comparison") or {}).get("risky_bucket_followthrough_protocol"))
    phase11_baseline = _pick((phase11.get("risk_improvement") or {}).get("baseline"))
    protocol_adjusted = _pick((phase11.get("risk_improvement") or {}).get("protocol_adjusted"))

    return {
        "phase10": {
            "baseline": baseline,
            "followthrough_only_add": followthrough,
            "risky_bucket_followthrough_protocol": risky,
        },
        "phase11": {
            "baseline": phase11_baseline,
            "protocol_adjusted": protocol_adjusted,
            "bucket_results": phase11.get("bucket_results") or [],
        },
        "interpretation": (
            "Protocol layers materially improve tail loss and MAE. They do not prove alpha by themselves, but they clearly improve the risk-adjusted shape of the strategy."
        ),
    }


def _sizing_readout(phase12e: dict[str, Any]) -> dict[str, Any]:
    comparison = phase12e.get("percent_model_comparison") or {}
    keys = ["top3_1pct", "top3_2pct", "top3_3pct", "top3_5pct", "top3_15pct", "top3_20pct", "top3_25pct"]
    models = {key: _pick(comparison.get(key)) for key in keys}
    return {
        "models": models,
        "interpretation": (
            "The top3 ladder compounds strongly as base_position_pct rises, but returns above 15% enter leverage-like territory and should not be read as cash-account deployability."
        ),
    }


def _rank_readout(phase75: dict[str, Any]) -> dict[str, Any]:
    verdict = phase75.get("ranking_causality_verdict") or {}
    topk = phase75.get("topk_sensitivity_report") or {}
    selected_vs_nonselected = phase75.get("selected_vs_nonselected_report") or {}
    rank_ic = phase75.get("rank_ic_summary") or {}
    shuffle = phase75.get("ranking_shuffle_benchmark") or {}
    return {
        "verdict": verdict,
        "topk_sensitivity": topk,
        "selected_vs_nonselected": selected_vs_nonselected,
        "rank_ic_summary": rank_ic,
        "shuffle_benchmark": shuffle,
        "interpretation": (
            "Selected-vs-nonselected is positive, but the ranking causality audit still fails and rank IC remains negative; the ranking layer is not yet deployable as standalone cross-sectional alpha."
        ),
    }


def _final_verdict(
    rank: dict[str, Any],
    selection: dict[str, Any],
    protocol: dict[str, Any],
    sizing: dict[str, Any],
) -> dict[str, Any]:
    ranking_verdict = rank.get("verdict") or {}
    ranking_status = str(ranking_verdict.get("status") or "").upper()
    rank_alpha = str((ranking_verdict.get("final_answers") or {}).get("ranking_alpha_is_deployable") or "").upper()
    selected_sample = int(((rank.get("selected_vs_nonselected") or {}).get("sample_size") or {}).get("selected_candidates") or 0)
    trade_count = int((selection.get("top3") or {}).get("count") or 0)
    protocol_gain = _float(((protocol.get("phase11") or {}).get("protocol_adjusted") or {}).get("alpha_retention"))
    top3_2pct_return = _float(((sizing.get("models") or {}).get("top3_2pct") or {}).get("total_return"))

    if ranking_status == "FAIL" or rank_alpha == "NO":
        status = "NO_GO"
        reason = "Ranking causality still fails, so the full engine is not yet deployable as proven alpha."
    elif protocol_gain is not None and protocol_gain < 1.0:
        status = "NO_GO"
        reason = "Protocol layers are not retaining enough alpha."
    else:
        status = "POTENTIALLY_GO"
        reason = "Current evidence is positive, but deployability still depends on live paper validation."

    return {
        "status": status,
        "reason": reason,
        "sample_note": {
            "selected_candidates": selected_sample,
            "phase8_top3_count": trade_count,
            "top3_2pct_total_return": top3_2pct_return,
        },
    }


def _markdown(report: dict[str, Any]) -> str:
    selection = report["selection_evidence"]
    protocol = report["protocol_evidence"]
    sizing = report["sizing_evidence"]
    rank = report["rank_causality_evidence"]
    verdict = report["verdict"]

    return "\n".join(
        [
            "# Opportunity Engine Profitability Audit",
            "",
            "## Verdict",
            f"- Status: `{verdict['status']}`",
            f"- Reason: {verdict['reason']}",
            "",
            "## What The Current Engine Looks Like",
            "- Universe is split into Core and Extended coverage.",
            "- Discovery remains broad; execution remains narrow.",
            "- The full chain is still discovery -> aggregation -> risk -> execution -> shadow/paper -> forward validation.",
            "",
            "## Evidence",
            f"- Phase 8 top1 3D alpha: `{selection['top1']['forward_3d_alpha']}` on `{selection['top1']['count']}` samples",
            f"- Phase 8 top3 3D alpha: `{selection['top3']['forward_3d_alpha']}` on `{selection['top3']['count']}` samples",
            f"- Phase 10 baseline 3D alpha: `{protocol['phase10']['baseline']['weighted_3d_alpha']}`",
            f"- Phase 10 followthrough-only-add 3D alpha: `{protocol['phase10']['followthrough_only_add']['weighted_3d_alpha']}`",
            f"- Phase 11 protocol-adjusted 3D alpha: `{protocol['phase11']['protocol_adjusted']['weighted_3d_alpha']}`",
            f"- Phase 12E top3_2pct total return: `{sizing['models']['top3_2pct']['total_return']}`",
            f"- Phase 75 ranking verdict: `{rank['verdict']['status']}`",
            f"- Phase 75 selected-vs-nonselected 20D spread: `{rank['selected_vs_nonselected']['spread']['future_20d_alpha']}`",
            f"- Phase 75 selected sample size: `{rank['selected_vs_nonselected']['sample_size']['selected_candidates']}`",
            f"- Phase 75 mean rank IC 20D: `{rank['rank_ic_summary']['mean_rank_ic_20d']}`",
            "",
            "## Interpretation",
            "- Discovery/selection layers show positive evidence.",
            "- Protocol layers improve the loss profile and alpha retention.",
            "- The ranking layer is still not cleanly deployable because rank IC is negative and the ranking causality audit fails.",
            "- That means the current engine is promising, but not yet a proven production alpha system.",
        ]
    )


def _pick(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


if __name__ == "__main__":
    main()
