"""Generate the AI Infra Opportunity Monitor command-center (static HTML).

Additive observation dashboard. Reads the opportunity-state snapshot + decision
journal artifacts and renders a self-contained HTML page organized by
router_queue + theme. NO ranked top-picks, NO buy/sell, NO sizing, NO broker.

This touches NOTHING in the API / shadow-live / paper-trade / email path. The
old dashboard and scheduler keep running unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mypeice.agents.investment.shadow_live.command_center_view import (
    build_command_center_view,
)

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SNAPSHOT = (
    _ROOT / "runtime" / "lester_engine_backtests" / "opportunity_state_snapshot_v0"
    / "opportunity_state_snapshot_latest.json"
)
DEFAULT_JOURNAL = (
    _ROOT / "runtime" / "lester_engine_backtests" / "decision_journal" / "decision_journal.json"
)
DEFAULT_OUTPUT = (
    _ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "ai_infra_command_center"
    / "ai_infra_command_center.html"
)
DEFAULT_SETUP_FAMILY_SUMMARY = (
    _ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "phase13_selection_attribution"
    / "setup_family_summary.json"
)

_QUEUE_LABEL = {
    "actionable_now": ("Actionable Now", "#2f81f7"),
    "entry_ready_pullback": ("Entry-Ready Pullback", "#2ea043"),
    "structural_pullback_watch": ("Structural Pullback Watch", "#d29922"),
    "extended_do_not_chase": ("Extended Momentum Risk", "#f85149"),
    "no_current_edge": ("No Current Edge", "#6e7681"),
}


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _signature(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:12]


def _format_dict(payload: dict[str, Any]) -> str:
    if not payload:
        return "-"
    return ", ".join(f"{_esc(k)}={_esc(v)}" for k, v in payload.items())


def _ticker_card_html(card: dict[str, Any]) -> str:
    rank = card.get("source_rank")
    rank_ctx = f"<span class='ctx'>Lester #{_esc(rank)}</span>" if rank is not None else ""
    reasons = " · ".join(_esc(r) for r in (card.get("reasons") or [])[:4])
    return (
        "<div class='card'>"
        f"<div class='tk'>{_esc(card['ticker'])} "
        f"<span class='theme'>{_esc(card['theme_family'])}</span> {rank_ctx}</div>"
        f"<div class='meta'>{_esc(card['stage_state'])} · {_esc(card['setup_state'])} · "
        f"entry:{_esc(card['entry_quality'])} · ext:{_esc(card['extension_risk'])} · "
        f"risk:{_esc(card['risk_quality'])}</div>"
        f"<div class='reasons'>{reasons}</div>"
        "</div>"
    )


def _queue_html(queue: dict[str, Any]) -> str:
    label, color = _QUEUE_LABEL.get(queue["queue"], (queue["queue"], "#6e7681"))
    cards = "".join(_ticker_card_html(c) for c in queue["tickers"]) or "<div class='empty'>-- empty --</div>"
    return (
        f"<section class='queue-col'><h2 style='border-color:{color}'>"
        f"<span class='dot' style='background:{color}'></span>{_esc(label)} "
        f"<span class='cnt'>{queue['count']}</span></h2>"
        f"<div class='queue-body'>{cards}</div></section>"
    )


def _theme_html(themes: list[dict[str, Any]]) -> str:
    rows = []
    for t in themes:
        cls = "crowded" if t["crowded"] else ""
        flag = " (crowded)" if t["crowded"] else ""
        rows.append(
            f"<tr class='{cls}'><td>{_esc(t['theme_family'])}{flag}</td>"
            f"<td>{t['total']}</td><td>{int(round(t['extended_share']*100))}%</td>"
            f"<td>{_format_dict(dict(t['by_queue']))}</td></tr>"
        )
    return "<table><tr><th>theme</th><th>n</th><th>extended</th><th>by queue</th></tr>" + "".join(rows) + "</table>"


def _playbook_html(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "<div class='empty'>No setup-first playbook rows.</div>"
    body = []
    for row in rows[:12]:
        plan = row.get("trade_plan") or {}
        body.append(
            "<tr>"
            f"<td><b>{_esc(row.get('ticker'))}</b><br><span class='muted'>{_esc(row.get('theme_family'))}</span></td>"
            f"<td>{_esc(row.get('router_queue'))}<br><span class='muted'>{_esc(plan.get('posture'))}</span></td>"
            f"<td>{_esc(plan.get('setup_family'))}<br><span class='muted'>{_esc(row.get('setup_subtype'))}</span></td>"
            f"<td>{_esc(plan.get('trigger'))}</td>"
            f"<td>{_esc(plan.get('invalidation'))}</td>"
            "</tr>"
        )
    return (
        "<table><tr><th>ticker</th><th>queue</th><th>setup</th><th>trigger discipline</th>"
        "<th>invalidation</th></tr>"
        + "".join(body)
        + "</table>"
    )


def _setup_research_html(research: dict[str, Any]) -> str:
    rows = research.get("families") if isinstance(research.get("families"), list) else []
    body = []
    for row in rows:
        body.append(
            "<tr>"
            f"<td>{_esc(row.get('setup_family'))}</td>"
            f"<td>{_esc(row.get('day_count'))}</td>"
            f"<td>{_esc(row.get('candidate_count'))}</td>"
            f"<td>{_esc(row.get('selected_count'))}</td>"
            f"<td>{_esc(row.get('rejected_winner_count'))}</td>"
            f"<td>{_esc(row.get('avg_fwd_5d_alpha_vs_qqq'))}</td>"
            f"<td>{_esc(row.get('avg_fwd_10d_alpha_vs_qqq'))}</td>"
            "</tr>"
        )
    return (
        f"<div class='banner'>{_esc(research.get('promotion_gate'))}</div>"
        "<table><tr><th>setup</th><th>days</th><th>candidates</th><th>selected</th>"
        "<th>rejected winners</th><th>5d alpha</th><th>10d alpha</th></tr>"
        + ("".join(body) or "<tr><td colspan='7'>No setup-family attribution artifact.</td></tr>")
        + "</table>"
    )


def _snapshot_meta_html(snapshot: dict[str, Any]) -> str:
    coverage = snapshot.get("coverage") or {}
    sources = snapshot.get("sources") or {}
    return (
        "<div class='kv'><span>coverage</span>"
        f"<b>ticker:{_esc(coverage.get('ticker_count'))}, "
        f"theme_cov:{_esc(coverage.get('theme_family_coverage_rate'))}, "
        f"review_required:{_esc(coverage.get('review_required_theme_metadata_count'))}</b></div>"
        "<div class='kv'><span>contract</span>"
        f"<b>{_esc(snapshot.get('source_contract'))}</b></div>"
        "<div class='kv'><span>input_coverage</span>"
        f"<b>{_format_dict((snapshot.get('input_coverage') or {}))}</b></div>"
        + (
            "<details class='meta-details'><summary>snapshot sources</summary><ul>"
            + "".join(f"<li>{_esc(name)}: {_esc(src)}</li>" for name, src in sources.items())
            + "</ul></details>"
        )
    )


def _journal_html(j: dict[str, Any]) -> str:
    decision = j.get("human_decision") or {}
    status = "decision pending"
    status_class = "pending"
    if not j.get("pending"):
        status = "decision recorded"
        status_class = "ok"
    erp = ", ".join(_esc(t) for t in (j.get("entry_ready_pullback") or [])) or "-"
    action = _esc((decision.get("action") or "_(fill me)_"))
    rationale = _esc((decision.get("rationale") or "_(fill me)_"))
    engine_influenced = _esc((decision.get("engine_influenced") or "_(fill me)_"))
    notes = _esc((decision.get("notes") or ""))
    captured_at = _esc(j.get("captured_at") or "unknown")
    return (
        "<section class='command-card'>"
        "<div class='command-title'>Today Command</div>"
        f"<div class='kpi'>as_of <b>{_esc(j.get('as_of'))}</b> · captured <b>{captured_at}</b> · regime <b>{_esc(j.get('regime'))}</b> · <span class='{status_class}'>{status}</span></div>"
        f"<div class='kpi-line'><span>Action</span> <b>{action}</b></div>"
        f"<div class='kpi-line'><span>Rationale</span> {rationale}</div>"
        f"<div class='kpi-line'><span>Engine influenced</span> {engine_influenced}</div>"
        f"<div class='kpi-line'><span>Entry-ready pullback</span> {erp}</div>"
        f"<div class='kpi-line'><span>Notes</span> {notes or '-'}</div>"
        "</section>"
    )


def _render_html(
    view: dict[str, Any],
    run_signature: str,
    queue_signature: str,
    journal_signature: str,
    snapshot: dict[str, Any],
) -> str:
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    queues_html = "".join(_queue_html(q) for q in view["queues"])
    queue_counts = "".join(
        f"<div class='pill'>{_esc(q['queue'])}: {_esc(q['count'])}</div>" for q in view["queues"]
    )
    crowded = ", ".join(t["theme_family"] for t in view["themes"] if t["crowded"]) or "none"
    return f"""<!doctype html><html><head><meta charset='utf-8'>
<meta http-equiv='Cache-Control' content='no-store, no-cache, must-revalidate'>
<meta http-equiv='Pragma' content='no-cache'>
<meta http-equiv='Expires' content='0'>
<title>AI Infra Opportunity Monitor</title><style>
:root{{--bg:#0d1117;--panel:#161b22;--line:#30363d;--text:#c9d1d9;--muted:#8b949e;--ok:#7ee787;--danger:#f85149;--amber:#e3b341;}}
*{{box-sizing:border-box}}
body{{background:var(--bg);color:var(--text);font:13px/1.45 Inter,Segoe UI,Roboto,sans-serif;margin:0}}
.wrap{{max-width:1280px;margin:0 auto;padding:16px}}
h1{{font-size:21px;margin:0 0 4px 0}}
.sub{{color:var(--muted);font-size:12px;margin-bottom:10px}}
.meta-line{{color:var(--muted);font-size:12px;margin:4px 0}}
.banner{{background:#1f2937;border:1px solid var(--line);border-radius:10px;padding:9px 12px;color:var(--muted);margin:10px 0}}
.metric-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:10px;margin:12px 0}}
.panel{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px}}
.kv{{display:flex;justify-content:space-between;gap:10px;padding:4px 0}}
.kv span{{color:var(--muted);min-width:120px}}
.kv b{{color:#f0f6fc}}
.ok{{color:var(--ok)}} .pending{{color:var(--amber)}} .bad{{color:var(--danger)}}
.command{{margin:12px 0 10px 0}}
.command-card{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px}}
.command-title{{font-weight:700;margin-bottom:6px}}
.kpi{{color:var(--muted);margin-bottom:8px}}
.kpi-line{{margin:3px 0;display:flex;gap:8px;align-items:flex-start}}
.kpi-line span{{display:inline-block;min-width:145px;color:var(--muted)}}
.board{{display:grid;grid-template-columns:repeat(5,minmax(190px,1fr));gap:10px}}
.queue-col{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:8px;min-width:0}}
.queue-col h2{{font-size:12px;text-transform:uppercase;letter-spacing:.35px;margin:0 0 8px 0;padding-bottom:6px;border-bottom:2px solid #30363d;display:flex;justify-content:space-between}}
.dot{{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}}
.cnt{{float:right;color:var(--muted)}}
.queue-body{{max-height:420px;overflow:auto;padding-right:4px}}
.card{{background:#0d1117;border:1px solid #21262d;border-radius:6px;padding:6px 8px;margin-bottom:6px}}
.tk{{font-weight:700;font-size:12px}}
.theme{{font-weight:400;color:#58a6ff;font-size:11px}}
.ctx{{float:right;color:#6e7681;font-size:10px}}
.meta{{color:var(--muted);font-size:11px;margin-top:2px}}
.reasons{{color:#6e7681;font-size:10px;margin-top:2px}}
.empty{{color:#30363d;text-align:center;padding:8px}}
.panel h2{{margin:0 0 6px 0}}
table{{border-collapse:collapse;width:100%;margin-top:6px;font-size:12px}}
td,th{{border-bottom:1px solid #21262d;padding:6px 8px;text-align:left;vertical-align:top}}
tr.crowded td{{color:#f85149}}
.meta-details{{margin-top:8px;color:var(--muted)}}
.meta-details ul{{margin:6px 0 0 16px;padding:0}}
.pills{{display:flex;gap:8px;flex-wrap:wrap}}
.pill{{background:#0d1117;border:1px solid #30363d;padding:4px 8px;border-radius:999px;color:#9ca3af;font-size:11px}}
.muted{{color:var(--muted);font-size:11px}}
</style></head><body>
<div class='wrap'>
<h1>AI Infra Opportunity Monitor</h1>
<div class='sub'>Lester command center · as_of <b>{_esc(view['as_of'])}</b> · <b>{_esc(view['market_regime'])}</b></div>
<div class='meta-line'>dashboard generated_at: <b>{_esc(generated_at)}</b></div>
<div class='meta-line'>run signature: <b>{_esc(run_signature)}</b></div>
<div class='meta-line'>queue signature: <b>{_esc(queue_signature)}</b> · journal signature: <b>{_esc(journal_signature)}</b></div>
<div class='banner'>Observation only. No trade instruction, no broker, no sizing. This is decision-support telemetry.</div>
<div class='banner'>AI-infra / setup-first is the product interface and research unit. Phase13 remains the execution base. Score/rank is auxiliary context only.</div>

<div class='metric-grid'>
  <div class='panel'>
    <h2 class='command-title'>System snapshot</h2>
    <div class='kv'><span>contract</span><b>{_esc(snapshot.get('source_contract'))}</b></div>
    <div class='kv'><span>regime</span><b>{_esc(snapshot.get('market_regime'))}</b></div>
    <div class='kv'><span>coverage rows</span><b>{_esc((snapshot.get('coverage') or {}).get('ticker_count'))}</b></div>
    <div class='kv'><span>theme coverage</span><b>{_esc((snapshot.get('coverage') or {}).get('theme_family_coverage_rate'))}</b></div>
  </div>
  <div class='panel'>
    <h2 class='command-title'>Queue overview</h2>
    <div class='pills'>{queue_counts}</div>
    <div class='kv'><span>crowded themes</span><b>{_esc(crowded)}</b></div>
    <div class='kv'><span>journal pending</span><b>{_esc('Yes' if view['journal'].get('pending') else 'No')}</b></div>
  </div>
  <div class='panel'>{_snapshot_meta_html(snapshot)}</div>
</div>

{_journal_html(view['journal'])}

<div class='panel' style='margin-top:10px;'>
  <h2 class='command-title'>Setup-first swing playbook</h2>
  {_playbook_html((view.get('swing_trader') or {}).get('playbook') or [])}
</div>

<div class='panel' style='margin-top:10px;'>
  <h2 class='command-title'>Setup-family forward evidence</h2>
  {_setup_research_html(view.get('setup_research') or {})}
</div>

<div class='panel' style='margin-top:10px;'>
  <h2 class='command-title'>Today command board by queue</h2>
  <div class='board'>{queues_html}</div>
</div>

<div class='panel' style='margin-top:10px;'>
  <h2 class='command-title'>Theme confluence</h2>
  {_theme_html(view['themes'])}
</div>
</div>
</body></html>"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", default=str(DEFAULT_SNAPSHOT))
    parser.add_argument("--journal", default=str(DEFAULT_JOURNAL))
    parser.add_argument("--setup-family-summary", default=str(DEFAULT_SETUP_FAMILY_SUMMARY))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args()

    snapshot_path = Path(args.snapshot)
    snapshot = json.loads(snapshot_path.read_text())
    journal_path = Path(args.journal)
    journal = json.loads(journal_path.read_text()) if journal_path.exists() else {}
    setup_summary_path = Path(args.setup_family_summary)
    setup_family_summary = json.loads(setup_summary_path.read_text()) if setup_summary_path.exists() else {}
    view = build_command_center_view(
        snapshot=snapshot,
        journal=journal,
        setup_family_summary=setup_family_summary,
    )

    queue_signature = _signature(
        [
            {
                "queue": queue["queue"],
                "count": queue["count"],
                "tickers": [c["ticker"] for c in queue["tickers"][:10]],
            }
            for queue in view["queues"]
        ]
    )
    journal_signature = _signature(journal)
    run_signature = _signature(
        {
            "snapshot_as_of": snapshot.get("as_of"),
            "snapshot_file": str(snapshot_path),
            "view_as_of": view["as_of"],
            "queue_signature": queue_signature,
            "journal_signature": journal_signature,
            "run_ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
    )

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        _render_html(view, run_signature, queue_signature, journal_signature, snapshot),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "output": str(out),
                "as_of": view["as_of"],
                "queue_counts": {q["queue"]: q["count"] for q in view["queues"]},
                "crowded_themes": [t["theme_family"] for t in view["themes"] if t["crowded"]],
                "journal_pending": view["journal"]["pending"],
                "run_signature": run_signature,
                "queue_signature": queue_signature,
                "journal_signature": journal_signature,
                "snapshot_file": str(snapshot_path),
            },
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
