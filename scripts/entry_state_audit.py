#!/usr/bin/env python3
"""
Entry State Audit
=================
Question: Are the 7353 INVALID + 7331 watch/avoid entries actually bad signals?

For each scorecard_row in the replay report, compute:
  - forward 20D ticker return
  - forward 20D QQQ return (benchmark)
  - forward 20D alpha = ticker - QQQ

Then group by entry_state / rejection sub-reason and report:
  - count
  - mean_alpha_20d
  - win_rate (alpha > 0)
  - mean_score

Output: entry_state_audit.json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from statistics import mean
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
_SCRIPTS = _ROOT / "scripts"
for _p in (str(_SRC), str(_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mypeice.agents.investment.prices import PriceService  # noqa: E402

FORWARD_DAYS = 20   # trading days
_CALENDAR_BUFFER = 40  # calendar days to look ahead for 20 trading days


# ── helpers ────────────────────────────────────────────────────────────────────

def _build_price_table(
    ps: PriceService,
    tickers: list[str],
    start: str,
    end: str,
) -> dict[str, dict[str, float]]:
    """Return {ticker: {date_str: close}}."""
    table: dict[str, dict[str, float]] = {}
    for ticker in tickers:
        try:
            rows = ps.get_price_range(ticker, start, end)
        except Exception as exc:
            print(f"  [WARN] {ticker}: {exc}", file=sys.stderr)
            rows = []
        table[ticker] = {r["date"]: float(r["close"]) for r in rows if r.get("close")}
    return table


def _sorted_dates(price_map: dict[str, float]) -> list[str]:
    return sorted(price_map.keys())


def _forward_close(
    dates: list[str],
    price_map: dict[str, float],
    as_of: str,
    n_trading: int,
) -> float | None:
    """Return close price n_trading trading days after as_of."""
    try:
        idx = dates.index(as_of)
    except ValueError:
        # as_of not in dates — find next available date
        future = [d for d in dates if d >= as_of]
        if not future:
            return None
        idx = dates.index(future[0])

    target_idx = idx + n_trading
    if target_idx >= len(dates):
        return None
    return price_map[dates[target_idx]]


def _forward_alpha(
    ticker: str,
    as_of: str,
    price_table: dict[str, dict[str, float]],
    qqq_dates: list[str],
    n: int,
) -> tuple[float | None, float | None]:
    """Return (ticker_fwd_return, qqq_fwd_return) or (None, None)."""
    ticker_map = price_table.get(ticker)
    qqq_map = price_table.get("QQQ")
    if not ticker_map or not qqq_map:
        return None, None

    ticker_dates = _sorted_dates(ticker_map)
    t0 = price_table[ticker].get(as_of) or next(
        (ticker_map[d] for d in ticker_dates if d >= as_of), None
    )
    t1 = _forward_close(ticker_dates, ticker_map, as_of, n)

    q0 = qqq_map.get(as_of) or next((qqq_map[d] for d in qqq_dates if d >= as_of), None)
    q1 = _forward_close(qqq_dates, qqq_map, as_of, n)

    if t0 and t1 and q0 and q1:
        ticker_ret = t1 / t0 - 1
        qqq_ret = q1 / q0 - 1
        return ticker_ret, qqq_ret
    return None, None


# ── aggregation ────────────────────────────────────────────────────────────────

def _make_bucket() -> dict[str, Any]:
    return {
        "count": 0,
        "alpha_sum": 0.0,
        "ticker_ret_sum": 0.0,
        "qqq_ret_sum": 0.0,
        "win_count": 0,
        "score_sum": 0.0,
        "no_data_count": 0,
    }


def _add(bucket: dict[str, Any], ticker_ret: float, qqq_ret: float, score: float) -> None:
    alpha = ticker_ret - qqq_ret
    bucket["count"] += 1
    bucket["alpha_sum"] += alpha
    bucket["ticker_ret_sum"] += ticker_ret
    bucket["qqq_ret_sum"] += qqq_ret
    bucket["win_count"] += 1 if alpha > 0 else 0
    bucket["score_sum"] += score


def _summarise(bucket: dict[str, Any], label: str) -> dict[str, Any]:
    n = bucket["count"]
    nd = bucket["no_data_count"]
    if n == 0:
        return {"label": label, "count": 0, "no_data": nd}
    return {
        "label": label,
        "count": n,
        "no_data": nd,
        "mean_alpha_20d": round(bucket["alpha_sum"] / n * 100, 2),
        "mean_ticker_ret_20d": round(bucket["ticker_ret_sum"] / n * 100, 2),
        "mean_qqq_ret_20d": round(bucket["qqq_ret_sum"] / n * 100, 2),
        "win_rate": round(bucket["win_count"] / n * 100, 1),
        "mean_score": round(bucket["score_sum"] / n, 1),
    }


# ── main audit ─────────────────────────────────────────────────────────────────

def run_audit(report_path: Path, out_path: Path, forward_days: int = FORWARD_DAYS) -> None:
    print(f"Loading {report_path.name} …")
    report = json.loads(report_path.read_text())
    rows = report.get("scorecard_rows", [])
    cfg = report.get("config", {})
    start_date = cfg.get("start_date", "")
    end_date = cfg.get("end_date", "")

    # Cap forward end at yesterday (PriceService rejects future dates)
    today = date.today()
    fwd_end_raw = date.fromisoformat(end_date) + timedelta(days=_CALENDAR_BUFFER)
    fwd_end = min(fwd_end_raw, today - timedelta(days=1)).isoformat()
    tickers = sorted({r["ticker"] for r in rows} | {"QQQ"})

    print(f"  Rows: {len(rows):,} | Tickers: {len(tickers)} | Forward window: {forward_days}d")
    print(f"  Fetching prices {start_date} → {fwd_end} …")
    ps = PriceService(cache_ttl_seconds=86_400)
    price_table = _build_price_table(ps, tickers, start_date, fwd_end)
    qqq_dates = _sorted_dates(price_table.get("QQQ", {}))
    print("  Price fetch complete.")

    # Buckets -------------------------------------------------------------------
    # Top-level: by entry_state
    by_entry_state: dict[str, dict] = defaultdict(_make_bucket)
    # INVALID sub-breakdown: by flow_gate
    by_flow_gate: dict[str, dict] = defaultdict(_make_bucket)
    # INVALID sub-breakdown: by rs_status
    by_rs_status: dict[str, dict] = defaultdict(_make_bucket)
    # CONSTRUCTIVE + CONFIRMED: by decision (watch vs buy_probe)
    by_confirmed_decision: dict[str, dict] = defaultdict(_make_bucket)
    # avoid (validate_first / event_gate): by event_gate value
    by_avoid_reason: dict[str, dict] = defaultdict(_make_bucket)
    # Combined rejection map: tag → bucket
    by_rejection_tag: dict[str, dict] = defaultdict(_make_bucket)

    skipped = 0
    for row in rows:
        as_of = row.get("date", "")
        ticker = row.get("ticker", "")
        entry_state = str(row.get("entry_state") or "UNKNOWN")
        decision = str(row.get("decision") or "unknown")
        event_gate = str(row.get("event_gate") or "none")
        score = float(row.get("score") or row.get("raw_score") or 0.0)
        flow_gate = str(row.get("flow_gate") or "unknown")
        rs_raw = row.get("rs_status")
        rs_state = str(rs_raw.get("state") if isinstance(rs_raw, dict) else rs_raw or "unknown")

        ticker_ret, qqq_ret = _forward_alpha(ticker, as_of, price_table, qqq_dates, forward_days)

        if ticker_ret is None:
            by_entry_state[entry_state]["no_data_count"] += 1
            skipped += 1
            continue

        _add(by_entry_state[entry_state], ticker_ret, qqq_ret, score)

        if entry_state == "INVALID":
            _add(by_flow_gate[flow_gate], ticker_ret, qqq_ret, score)
            _add(by_rs_status[rs_state], ticker_ret, qqq_ret, score)
            _add(by_rejection_tag[f"INVALID|flow:{flow_gate}"], ticker_ret, qqq_ret, score)

        if entry_state in ("CONSTRUCTIVE", "CONFIRMED", "SCALE", "PROBE"):
            _add(by_confirmed_decision[f"{entry_state}|{decision}"], ticker_ret, qqq_ret, score)

        if decision == "avoid":
            _add(by_avoid_reason[event_gate], ticker_ret, qqq_ret, score)
            _add(by_rejection_tag[f"avoid|gate:{event_gate}"], ticker_ret, qqq_ret, score)

        if decision == "watch" and entry_state in ("CONSTRUCTIVE", "CONFIRMED"):
            _add(by_rejection_tag["CONSTRUCTIVE_watch"], ticker_ret, qqq_ret, score)

    print(f"  Skipped (no fwd price): {skipped:,}")

    # Build output --------------------------------------------------------------
    def _sorted_summaries(d: dict[str, dict], prefix: str = "") -> list[dict]:
        results = [_summarise(v, f"{prefix}{k}") for k, v in d.items()]
        return sorted(results, key=lambda x: -(x.get("count") or 0))

    output = {
        "meta": {
            "report": str(report_path.name),
            "start_date": start_date,
            "end_date": end_date,
            "forward_days": forward_days,
            "total_rows": len(rows),
            "skipped_no_fwd_price": skipped,
        },
        "by_entry_state": _sorted_summaries(by_entry_state),
        "invalid_by_flow_gate": _sorted_summaries(by_flow_gate),
        "invalid_by_rs_status": _sorted_summaries(by_rs_status),
        "avoid_by_reason": _sorted_summaries(by_avoid_reason),
        "constructive_confirmed_by_decision": _sorted_summaries(by_confirmed_decision),
        "rejection_tag_breakdown": _sorted_summaries(by_rejection_tag),
        "verdict": _build_verdict(
            by_entry_state=by_entry_state,
            by_flow_gate=by_flow_gate,
            by_rs_status=by_rs_status,
        ),
    }
    out_path.write_text(json.dumps(output, indent=2))
    print(f"\n✓ Audit written → {out_path}")
    _print_summary(output)


def _build_verdict(
    by_entry_state: dict,
    by_flow_gate: dict,
    by_rs_status: dict,
) -> dict[str, Any]:
    """High-level interpretation: is the Entry State Machine correct?"""
    inv = by_entry_state.get("INVALID") or {}
    conf = by_entry_state.get("CONFIRMED") or {}
    constr = by_entry_state.get("CONSTRUCTIVE") or {}

    def _alpha(b: dict) -> float | None:
        n = b.get("count") or 0
        if not n:
            return None
        return round(b["alpha_sum"] / n * 100, 2)

    invalid_alpha = _alpha(inv)
    confirmed_alpha = _alpha(conf)
    constructive_alpha = _alpha(constr)

    if invalid_alpha is None or confirmed_alpha is None:
        gate_verdict = "insufficient_data"
    elif invalid_alpha < -2.0:
        gate_verdict = "gate_is_correct_invalid_truly_underperform"
    elif invalid_alpha < 0.0:
        gate_verdict = "gate_mostly_correct_mild_underperformance"
    elif invalid_alpha < confirmed_alpha:
        gate_verdict = "gate_partially_correct_invalid_still_weaker_than_confirmed"
    else:
        gate_verdict = "GATE_WRONG_invalid_entries_would_have_outperformed"

    return {
        "invalid_mean_alpha_20d": invalid_alpha,
        "constructive_mean_alpha_20d": constructive_alpha,
        "confirmed_mean_alpha_20d": confirmed_alpha,
        "gate_verdict": gate_verdict,
        "interpretation": (
            "If invalid_mean_alpha is negative → gate correctly blocks losers. "
            "If positive and close to confirmed → gate is mis-calibrated and we are leaving alpha on the table."
        ),
    }


def _print_summary(output: dict) -> None:
    print("\n─── Entry State Alpha Summary ───")
    for row in output["by_entry_state"]:
        alpha = row.get("mean_alpha_20d")
        wr = row.get("win_rate")
        n = row.get("count", 0)
        alpha_str = f"{alpha:+.1f}%" if alpha is not None else "n/a"
        wr_str = f"{wr:.0f}%" if wr is not None else "n/a"
        print(f"  {row['label']:20s}  n={n:5d}  alpha={alpha_str:8s}  win_rate={wr_str}")

    print("\n─── INVALID: flow_gate breakdown ───")
    for row in output["invalid_by_flow_gate"]:
        alpha = row.get("mean_alpha_20d")
        n = row.get("count", 0)
        alpha_str = f"{alpha:+.1f}%" if alpha is not None else "n/a"
        print(f"  {row['label']:30s}  n={n:5d}  alpha={alpha_str}")

    print("\n─── INVALID: rs_status breakdown ───")
    for row in output["invalid_by_rs_status"]:
        alpha = row.get("mean_alpha_20d")
        n = row.get("count", 0)
        alpha_str = f"{alpha:+.1f}%" if alpha is not None else "n/a"
        print(f"  {row['label']:20s}  n={n:5d}  alpha={alpha_str}")

    print("\n─── avoid / validate_first ───")
    for row in output["avoid_by_reason"]:
        alpha = row.get("mean_alpha_20d")
        n = row.get("count", 0)
        alpha_str = f"{alpha:+.1f}%" if alpha is not None else "n/a"
        print(f"  {row['label']:30s}  n={n:5d}  alpha={alpha_str}")

    v = output["verdict"]
    print(f"\n─── VERDICT: {v['gate_verdict']} ───")
    print(f"  INVALID  mean alpha 20d: {v['invalid_mean_alpha_20d']}%")
    print(f"  CONSTRUCTIVE:            {v['constructive_mean_alpha_20d']}%")
    print(f"  CONFIRMED:               {v['confirmed_mean_alpha_20d']}%")


def main() -> None:
    parser = argparse.ArgumentParser(description="Entry State Audit: compute forward alpha per rejection bucket.")
    parser.add_argument(
        "--report",
        default=str(_ROOT / "full_agent_replay_24m.json"),
        help="Path to replay report JSON.",
    )
    parser.add_argument(
        "--out",
        default=str(_ROOT / "entry_state_audit.json"),
        help="Output path for audit JSON.",
    )
    parser.add_argument(
        "--forward-days",
        type=int,
        default=FORWARD_DAYS,
        help=f"Forward trading days for return computation (default {FORWARD_DAYS}).",
    )
    args = parser.parse_args()

    run_audit(Path(args.report), Path(args.out), forward_days=args.forward_days)


if __name__ == "__main__":
    main()
