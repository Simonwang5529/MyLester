#!/usr/bin/env python3
"""
Generate synthetic scorecard_rows that exercise the fixed factor code paths.
This validates that the 6 fixed factors produce non-constant distributions.
The output factor_validation_dataset.json is picked up by factor_activation_report.py.
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mypeice.agents.investment.factor_registry import (
    replay_active_factor_values,
    canonical_active_factor_values,
)
from mypeice.agents.investment.weekly_plan import (
    _active_evidence_profile,
    _upside_quality_score,
)

# Tickers at different AI-directness levels
DIRECT_AI_TICKERS = ["NVDA", "MSFT", "GOOGL", "AMD", "AVGO", "META", "AMZN", "ORCL", "CRM"]
ADJACENT_AI_TICKERS = ["VRT", "ALAB", "CRDO", "SMCI", "MRVL"]
INDIRECT_AI_TICKERS = ["OKLO", "RKLB", "GEV", "VST"]
UNRELATED_TICKERS = ["JPM", "GS", "BAC", "WFC", "XOM", "CVX", "PFE", "UNH", "WMT", "HD"]

ALL_TICKERS = DIRECT_AI_TICKERS + ADJACENT_AI_TICKERS + INDIRECT_AI_TICKERS + UNRELATED_TICKERS

ENTRY_STATES = ["CONFIRMED", "SCALE", "CONSTRUCTIVE", "PROBE", "INVALID_PROBE", "INVALID"]
REGIMES = ["Risk On", "Risk Off", "Neutral", "Trending Up", "Trending Down"]

# Confirmation signal combinations (has_price, has_flow, has_options, has_consensus)
CONFIRMATION_COMBOS = [
    (False, False, False, False),
    (True, False, False, False),
    (False, True, False, False),
    (True, True, False, False),
    (True, False, True, False),
    (True, True, True, False),
    (True, True, True, True),
    (False, False, True, True),
]


def make_evidence_profile(
    ticker: str,
    catalyst_score: float,
    why_this_week: str,
    has_price_reaction: bool = False,
    has_flow: bool = False,
    has_options: bool = False,
    has_consensus: bool = False,
    trend_state: str = "mixed",
) -> dict:
    """Call _active_evidence_profile with varied inputs."""
    return _active_evidence_profile(
        ticker=ticker,
        catalyst_score=catalyst_score,
        why_this_week=why_this_week,
        memory={},
        trend={"state": trend_state, "ret_10d": 0.02},
        source="buy_plan",
        market_interpretation={
            "inputs_used": {
                "has_price_reaction": has_price_reaction,
                "has_flow": has_flow,
                "has_options": has_options,
                "has_consensus": has_consensus,
            }
        },
    )


def build_row_via_replay(
    ticker: str,
    i: int,
    evidence: dict,
    entry_state: str,
    regime: str,
) -> dict:
    """Build a synthetic scorecard_row and compute factors via replay_active_factor_values."""
    ret_21d = (i % 30 - 15) / 100.0          # -0.15 to +0.15
    rotation_score = 40.0 + (i % 50)          # 40 to 90
    profit_quality = 30.0 + (i % 60)          # 30 to 90
    catalyst_quality = 25.0 + (i % 65)        # 25 to 90
    failure_score = float((i % 7) * 8)        # 0, 8, 16, 24, 32, 40, 48 — varies
    survivor_score = max(0.0, failure_score - float((i % 5) * 5))

    upside = _upside_quality_score(
        return_21d=ret_21d,
        entry_state=entry_state,
        rotation_score=rotation_score,
    )

    row = {
        "ticker": ticker,
        "date": f"2026-01-{(i % 28) + 1:02d}",
        "entry_state": entry_state,
        "profit_quality_score": profit_quality,
        "upside_quality": upside,
        "catalyst_quality": float(catalyst_quality),
        "failure_score": failure_score,
        "survivor_score": survivor_score,
        "rotation_alignment_score": rotation_score,
        "price_features": {"return_21d": ret_21d},
        "capital_flow": {
            "score": 50.0 + (i % 40),
            "components": {
                "relative_strength": 45.0 + (i % 45),
                "volume_confirmation": 35.0 + (i % 55),
                "theme_rotation": 40.0 + (i % 50),
            },
            "factors": {"sector_rotation": {"score": 45.0 + (i % 45)}},
        },
        "evidence_profile": {
            "thesis_directness_score": evidence.get("thesis_directness_score", 0.0),
            "confirmation_score": evidence.get("confirmation_score", 0.0),
            "predictive_signal_score": evidence.get("predictive_signal_score", 40.0),
            "thesis_score": 20.0 + (i % 70),
        },
        # Start with empty active_factor_values so replay_active_factor_values computes fresh
        "active_factor_values": {},
    }

    world_snapshot = {"market_regime": regime}
    context_profile = {"sample_count": (i % 20)}
    router_shadow = {"router_score": 40.0 + (i % 50)}

    computed = replay_active_factor_values(
        row,
        world_snapshot=world_snapshot,
        context_profile=context_profile,
        router_shadow=router_shadow,
    )
    row["active_factor_values"] = computed
    return row


def main() -> None:
    rows = []
    i = 0
    skipped = 0

    for ticker in ALL_TICKERS:
        catalyst_score = 30.0 + (hash(ticker) % 50)
        why_texts = [
            f"{ticker} direct AI infrastructure capex spend",
            f"{ticker} earnings beat expectations",
            f"{ticker} no thesis available",
            f"{ticker} momentum setup tailwind",
        ]

        for combo_idx, (has_price, has_flow, has_options, has_consensus) in enumerate(CONFIRMATION_COMBOS):
            for trend_state in ["tailwind", "mixed", "headwind"]:
                why_this_week = why_texts[combo_idx % len(why_texts)]
                entry_state = ENTRY_STATES[i % len(ENTRY_STATES)]
                regime = REGIMES[i % len(REGIMES)]

                try:
                    evidence = make_evidence_profile(
                        ticker=ticker,
                        catalyst_score=catalyst_score + (combo_idx * 3),
                        why_this_week=why_this_week,
                        has_price_reaction=has_price,
                        has_flow=has_flow,
                        has_options=has_options,
                        has_consensus=has_consensus,
                        trend_state=trend_state,
                    )
                    row = build_row_via_replay(ticker, i, evidence, entry_state, regime)
                    rows.append(row)
                    i += 1
                except Exception as e:
                    print(f"  skipped {ticker} combo={combo_idx} trend={trend_state}: {e}")
                    skipped += 1

    out = ROOT / "factor_validation_dataset.json"
    with open(out, "w") as f:
        json.dump({"scorecard_rows": rows, "_note": "synthetic validation dataset"}, f, indent=2)
    print(f"Generated {len(rows)} synthetic rows ({skipped} skipped) → {out}")

    # Sanity check distributions
    import numpy as np
    factors = [
        "thesis_directness_score",
        "confirmation_score",
        "profit_quality_score",
        "upside_quality",
        "catalyst_quality",
        "failure_memory_score",
    ]
    print("\nFactor distribution sanity check:")
    all_ok = True
    for factor in factors:
        vals = [
            r["active_factor_values"].get(factor)
            for r in rows
            if isinstance(r.get("active_factor_values"), dict)
            and r["active_factor_values"].get(factor) is not None
        ]
        if vals:
            arr = np.array(vals, dtype=float)
            std = np.std(arr)
            status = "OK" if std > 0.01 else "CONSTANT"
            if std <= 0.01:
                all_ok = False
            print(
                f"  {status:8} {factor:<30}  n={len(arr)}  std={std:.2f}"
                f"  min={np.min(arr):.1f}  max={np.max(arr):.1f}"
            )
        else:
            print(f"  NO_DATA  {factor:<30}")
            all_ok = False

    print()
    if all_ok:
        print("All 6 target factors show variation (std > 0)")
    else:
        print("WARNING: some factors still appear constant — check code paths")


if __name__ == "__main__":
    main()
