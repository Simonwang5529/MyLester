#!/usr/bin/env python3
"""Review AI Infra theme metadata with LLM-assisted proposals.

Input: runtime/pool_intelligence/ai_infra_theme_metadata.json
Output: suggested theme-taxonomy review artifacts (JSON + Markdown).

This script is analysis-only and does not mutate the live theme metadata unless
you explicitly run with `--apply`, but default is dry-run proposal only.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.config_env import load_dotenv_if_present  # noqa: E402


load_dotenv_if_present(_ROOT / ".env")

DEFAULT_THEME_METADATA = _ROOT / "runtime" / "pool_intelligence" / "ai_infra_theme_metadata.json"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "lester_engine_backtests" / "theme_taxonomy_review"
DEFAULT_BATCH_SIZE = 18
OPENAI_MODEL = os.getenv("OPENAI_BACKGROUND_MODEL", "gpt-4.1-mini")
LLM_TIMEOUT_SECONDS = float(os.getenv("OPENAI_TIMEOUT_SECONDS", "20"))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="LLM-assisted theme-taxonomy draft review for AI Infra metadata.",
    )
    parser.add_argument("--theme-metadata", default=str(DEFAULT_THEME_METADATA))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--apply", action="store_true", help="apply approved theme family suggestions")
    return parser.parse_args()


def _load_metadata(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise SystemExit(f"theme metadata file not found: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    tickers = payload.get("tickers")
    if not isinstance(tickers, dict):
        raise SystemExit("invalid theme metadata: expected top-level `tickers` object")
    return payload


def _load_review_rows(theme_metadata: dict[str, Any]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for ticker, item in sorted((theme_metadata.get("tickers") or {}).items()):
        if not isinstance(item, dict):
            continue
        if (item.get("taxonomy_review_status") or item.get("theme_review_status")) != "review_required":
            continue
        entry = {
            "ticker": ticker,
            "theme_family": item.get("theme_family"),
            "risk_cluster": item.get("risk_cluster"),
            "inclusion_status": item.get("inclusion_status"),
            "thesis_reason": item.get("thesis_reason"),
            "taxonomy_review_status": item.get("taxonomy_review_status") or item.get("theme_review_status"),
        }
        output.append(entry)
    if not output:
        print("no review_required rows found; nothing to draft", flush=True)
    return output


def _call_llm(system: str, user: str, *, max_tokens: int = 1200) -> str | None:
    openai_key = os.getenv("OPENAI_API_KEY")
    if openai_key:
        try:
            from openai import OpenAI  # noqa: PLC0415
            client = OpenAI(api_key=openai_key, timeout=LLM_TIMEOUT_SECONDS, max_retries=0)
            response = client.chat.completions.create(
                model=OPENAI_MODEL,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                max_tokens=max_tokens,
            )
            return (response.choices[0].message.content or "").strip()
        except Exception:
            pass

    anthropic_key = os.getenv("ANTHROPIC_API_KEY")
    if anthropic_key:
        try:
            import anthropic  # noqa: PLC0415

            client = anthropic.Anthropic(api_key=anthropic_key)
            msg = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
            return str(msg.content[0].text).strip()
        except Exception:
            return None
    return None


def _build_prompt(rows: list[dict[str, Any]]) -> tuple[str, str]:
    system = (
        "你是一个客观的 AI 基建题材审查员。对每只标记为 review_required 的股票给出可执行、低风险的分类草稿。"
        "你只能做 taxonomy 建议，不做交易建议。"
        "输出只要 JSON，不要自然语言说明。"
        "每项返回: ticker, recommended_theme_family, recommended_inclusion_status, "
        "recommended_taxonomy_review_status, rationale, confidence."
        "推荐值规则："
        "- recommended_theme_family: 从已有主题中优先复用，只有明确不匹配时才给新主题（不能引入极端生造词）。"
        "- recommended_inclusion_status: active/watch/probation 中选择一个。"
        "- recommended_taxonomy_review_status: reviewed, draft_review_required, review_required, or skip. "
        "如果你不确定，填 draft_review_required。"
        "rationale: 一句话，解释主题归属或不确定原因。"
        "confidence: 0.0-1.0。"
    )
    user = (
        "Candidates JSON:\n"
        f"{json.dumps(rows, ensure_ascii=False)}\n\n"
        "Return JSON object with key `rows` (array). Example:"
        '{"rows":[{"ticker":"XYZ","recommended_theme_family":"compute",'
        '"recommended_inclusion_status":"active","recommended_taxonomy_review_status":"reviewed",'
        '"rationale":"...", "confidence":0.72}] }'
    )
    return system, user


def _fallback_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output = []
    for row in rows:
        output.append(
            {
                "ticker": row["ticker"],
                "recommended_theme_family": row.get("theme_family"),
                "recommended_inclusion_status": row.get("inclusion_status"),
                "recommended_taxonomy_review_status": row.get("taxonomy_review_status") or "draft_review_required",
                "rationale": "LLM unavailable. Keep as provisional for manual review.",
                "confidence": 0.0,
                "action": "manual_review_only",
            }
        )
    return output


def _chunks(rows: list[dict[str, Any]], batch_size: int) -> list[list[dict[str, Any]]]:
    if batch_size <= 0:
        return [rows]
    return [rows[i : i + batch_size] for i in range(0, len(rows), batch_size)]


def _analyze_rows(rows: list[dict[str, Any]], batch_size: int) -> list[dict[str, Any]]:
    recommendations: list[dict[str, Any]] = []
    for idx, chunk in enumerate(_chunks(rows, batch_size), 1):
        if not chunk:
            continue
        system, user = _build_prompt(chunk)
        raw = _call_llm(system, user)
        parsed: dict[str, Any] | None = None
        if raw:
            try:
                parsed_payload = json.loads(raw)
                parsed = parsed_payload if isinstance(parsed_payload, dict) else None
                if parsed and isinstance(parsed.get("rows"), list):
                    pass
                else:
                    parsed = None
            except Exception:
                parsed = None
        if parsed is None:
            recommendations.extend(_fallback_rows(chunk))
            continue
        for proposed in parsed["rows"]:
            if not isinstance(proposed, dict):
                continue
            rec = dict(proposed)
            ticker = str(rec.get("ticker") or "").upper().strip()
            if not ticker:
                continue
            rec["ticker"] = ticker
            rec["batch"] = idx
            rec["action"] = (
                "keep"
                if (
                    rec.get("recommended_theme_family") == row_get_theme(rows, ticker)
                    and rec.get("recommended_inclusion_status") == row_get_inclusion(rows, ticker)
                    and str(rec.get("recommended_taxonomy_review_status") or "").lower() in {"reviewed", "manual", ""}
                )
                else "review"
            )
            recommendations.append(rec)
    return recommendations


def row_get_theme(rows: list[dict[str, Any]], ticker: str) -> str | None:
    for row in rows:
        if str(row.get("ticker")).upper() == ticker:
            return row.get("theme_family")
    return None


def row_get_inclusion(rows: list[dict[str, Any]], ticker: str) -> str | None:
    for row in rows:
        if str(row.get("ticker")).upper() == ticker:
            return row.get("inclusion_status")
    return None


def _evaluate_actions(recommendations: list[dict[str, Any]]) -> dict[str, int]:
    counter: dict[str, int] = {"total": len(recommendations), "manual_review_only": 0, "keep": 0, "review": 0}
    for row in recommendations:
        action = str(row.get("action") or "review")
        if action == "keep":
            counter["keep"] += 1
        elif action == "manual_review_only":
            counter["manual_review_only"] += 1
        else:
            counter["review"] += 1
    return counter


def _apply_if_requested(
    theme_metadata: dict[str, Any],
    review_rows: list[dict[str, Any]],
    recommendations: list[dict[str, Any]],
) -> tuple[int, int]:
    if not recommendations:
        return 0, 0
    by_ticker = {row["ticker"]: row for row in recommendations if isinstance(row, dict) and row.get("ticker")}
    updated = 0
    skipped = 0
    for row in review_rows:
        ticker = row["ticker"]
        candidate = by_ticker.get(ticker)
        if not isinstance(candidate, dict):
            skipped += 1
            continue
        status = str(candidate.get("recommended_taxonomy_review_status") or "").lower()
        if status not in {"reviewed", "draft_review_required", "review_required", "skip"}:
            skipped += 1
            continue
        target_status = row_get_existing_status(candidate.get("recommended_taxonomy_review_status"))
        target_theme = candidate.get("recommended_theme_family")
        target_inclusion = candidate.get("recommended_inclusion_status")
        if not target_theme or not target_inclusion:
            skipped += 1
            continue
        theme_node = theme_metadata.get("tickers", {}).get(ticker)
        if not isinstance(theme_node, dict):
            skipped += 1
            continue
        theme_node["theme_family"] = target_theme
        theme_node["inclusion_status"] = target_inclusion
        theme_node["taxonomy_review_status"] = target_status
        updated += 1
    return updated, skipped


def row_get_existing_status(raw_status: Any) -> str:
    status = str(raw_status or "").lower()
    if status in {"reviewed", "skip"}:
        return status
    if status == "review_required":
        return "review_required"
    if status == "draft_review_required":
        return "draft_review_required"
    return "review_required"


def _render_markdown(payload: dict[str, Any]) -> str:
    counts = payload["counts"]
    out = [
        "# AI Infra Theme Taxonomy Review Draft",
        "",
        f"- generated_at: `{payload['generated_at']}`",
        f"- source_contract: `{payload['source_contract']}`",
        f"- source_file: `{payload['source_file']}`",
        "",
        "## Coverage",
        f"- total_review_required: `{counts['total']}`",
        f"- keep: `{counts['keep']}`",
        f"- manual_review_only: `{counts['manual_review_only']}`",
        f"- review: `{counts['review']}`",
        "",
        "## Draft recommendations",
        "",
        "| ticker | current_theme/inclusion | proposed_theme/inclusion | status | confidence | action | rationale |",
        "|---|---|---|---|---:|---|---|",
    ]
    for row in payload["recommendations"]:
        out.append(
            f"| {row.get('ticker')} | "
            f"{_md(_esc(row.get('current_theme_family')))} / {_md(_esc(row.get('current_inclusion_status')))} | "
            f"{_md(_esc(row.get('recommended_theme_family')))} / {_md(_esc(row.get('recommended_inclusion_status')))} | "
            f"{_md(row.get('recommended_taxonomy_review_status'))} | {float(row.get('confidence') or 0.0):.2f} "
            f"| {row.get('action')} | {_md(row.get('rationale') or '')} |"
        )
    return "\n".join(out) + "\n"


def _md(text: Any) -> str:
    return str(text if text is not None else "").replace("|", "\\|")


def _esc(text: Any) -> str:
    return str(text if text is not None else "")


def _write_outputs(output_dir: Path, recommendations: list[dict[str, Any]], source_metadata: dict[str, Any], args: argparse.Namespace) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    json_path = output_dir / f"theme_taxonomy_review_{ts}.json"
    md_path = output_dir / f"theme_taxonomy_review_{ts}.md"
    original_rows = source_metadata.get("tickers") or {}
    merged_rows: list[dict[str, Any]] = []
    for rec in sorted(recommendations, key=lambda item: item.get("ticker") or ""):
        current = original_rows.get(rec.get("ticker")) or {}
        merged_rows.append(
            {
                **rec,
                "current_theme_family": current.get("theme_family"),
                "current_risk_cluster": current.get("risk_cluster"),
                "current_inclusion_status": current.get("inclusion_status"),
                "thesis_reason": current.get("thesis_reason"),
            }
        )
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_contract": "theme_taxonomy_review_v0",
        "source_file": str(Path(args.theme_metadata).resolve()),
        "batch_size": args.batch_size,
        "model": OPENAI_MODEL,
        "counts": _evaluate_actions(merged_rows),
        "recommendations": merged_rows,
    }
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(_render_markdown(payload), encoding="utf-8")
    print(
        json.dumps(
            {
                "status": "dry_run" if not args.apply else "applied",
                "output_json": str(json_path),
                "output_markdown": str(md_path),
                "recommendation_count": len(recommendations),
                "counts": payload["counts"],
            },
            indent=1,
        )
    )


def main() -> None:
    args = _parse_args()
    theme_metadata_path = Path(args.theme_metadata)
    output_dir = Path(args.output_dir)
    metadata = _load_metadata(theme_metadata_path)
    review_rows = _load_review_rows(metadata)
    recommendations = _analyze_rows(review_rows, args.batch_size)

    for rec in recommendations:
        ticker = str(rec.get("ticker") or "")
        current = {row["ticker"]: row for row in review_rows}.get(ticker, {})
        if current:
            rec["current_theme_family"] = current.get("theme_family")
            rec["current_inclusion_status"] = current.get("inclusion_status")

    if args.apply:
        updated, skipped = _apply_if_requested(metadata, review_rows, recommendations)
        if updated:
            metadata_path = theme_metadata_path
            metadata_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"applied {updated} updates, skipped {skipped}")
        else:
            print(f"applied none (skipped {skipped})")

    _write_outputs(output_dir, recommendations, metadata, args)


if __name__ == "__main__":
    main()
