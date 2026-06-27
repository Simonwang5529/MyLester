from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from mypeice.satellite.insider.adapters import (
    AdapterConfig,
    build_price_provider,
    build_universe_metadata,
)
from mypeice.satellite.insider.base_rate import (
    compute_base_rate,
    provenance_fields,
    render_markdown_report,
)
from mypeice.satellite.insider.clusters import DEFAULT_CLUSTER_CONFIG, detect_clusters
from mypeice.satellite.insider.edgar import fetch_form4
from mypeice.satellite.insider.forward import backfill_forward
from mypeice.satellite.insider.ledger import append_ledger, read_ledger
from mypeice.satellite.insider.models import (
    ClusterConfig,
    InsiderPurchase,
    PriceProvider,
    UniverseSnapshot,
)


def run_insider_satellite(
    *,
    asof: date,
    runtime_dir: Path,
    purchases: list[InsiderPurchase] | None = None,
    metadata: dict[str, UniverseSnapshot] | None = None,
    price_provider: PriceProvider | None = None,
    sec_user_agent: str | None = None,
    go_live_date: date | None = None,
    cluster_config: ClusterConfig | None = None,
    evidence_grade: str | None = None,
) -> dict[str, object]:
    active_config = cluster_config or DEFAULT_CLUSTER_CONFIG
    runtime_dir.mkdir(parents=True, exist_ok=True)
    capture_state_path = runtime_dir / "capture_state.json"
    active_go_live_date = _load_go_live_date(capture_state_path, go_live_date=go_live_date)
    if asof < active_go_live_date:
        raise ValueError(
            f"asof {asof.isoformat()} is before go_live_date {active_go_live_date.isoformat()}"
        )

    ledger_path = runtime_dir / "event_ledger.jsonl"
    purchase_ledger_path = runtime_dir / "purchase_ledger.jsonl"

    if purchases is None:
        purchases = fetch_form4(asof, user_agent=sec_user_agent)

    if metadata is None:
        metadata = build_universe_metadata(
            purchases,
            config=AdapterConfig(
                min_market_cap=active_config.min_market_cap,
                min_adv_dollar=active_config.min_adv_dollar,
            ),
        )
    if price_provider is None:
        price_provider = build_price_provider()

    rolling_purchases = _merge_purchase_ledger(
        purchase_ledger_path,
        purchases,
        asof=asof,
        window_days=active_config.window_days,
    )
    events = detect_clusters(
        rolling_purchases,
        asof=asof,
        metadata=metadata,
        config=active_config,
    )
    append_result = append_ledger(ledger_path, events)

    rows = read_ledger(ledger_path)
    if price_provider is not None:
        rows = backfill_forward(rows, price_provider, asof=asof)
        _write_jsonl(ledger_path, rows)

    report = compute_base_rate(rows)
    # Provenance stamp: keeps a non-PIT replay's POSITIVE_POWERED verdict from
    # being misread as a promotion-gate pass. Set by the caller that knows the
    # data provenance (the replay harness), not by metric computation.
    report.update(provenance_fields(evidence_grade))
    (runtime_dir / "base_rate_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (runtime_dir / "base_rate_report.md").write_text(
        render_markdown_report(report),
        encoding="utf-8",
    )

    status = {
        "asof": asof.isoformat(),
        "events_detected": len(events),
        "events_appended": append_result.appended,
        "events_skipped": append_result.skipped,
        "go_live_date": active_go_live_date.isoformat(),
        "purchase_ledger_path": str(purchase_ledger_path),
        "rolling_purchase_count": len(rolling_purchases),
        "same_day_cluster_collisions": append_result.collisions,
        "ledger_path": str(ledger_path),
        "cluster_config": _cluster_config_payload(active_config),
    }
    (runtime_dir / "run_status.json").write_text(
        json.dumps(status, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return status


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
    )


def _read_purchase_ledger(path: Path) -> list[InsiderPurchase]:
    if not path.exists():
        return []

    rows: list[InsiderPurchase] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(InsiderPurchase.from_json_dict(json.loads(line)))
    return rows


def _write_purchase_ledger(path: Path, rows: list[InsiderPurchase]) -> None:
    path.write_text(
        "".join(json.dumps(row.to_json_dict(), sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
    )


def _merge_purchase_ledger(
    path: Path,
    purchases: list[InsiderPurchase],
    *,
    asof: date,
    window_days: int,
) -> list[InsiderPurchase]:
    merged: dict[str, InsiderPurchase] = {
        _purchase_key(row): row for row in _read_purchase_ledger(path)
    }
    for row in purchases:
        merged[_purchase_key(row)] = row

    rolling_rows = [
        row
        for row in merged.values()
        if row.accepted_at.date() <= asof and (asof - row.accepted_at.date()).days <= window_days
    ]
    rolling_rows.sort(key=lambda row: (row.accepted_at, row.accession, row.insider_name))
    _write_purchase_ledger(path, rolling_rows)
    return rolling_rows


def _purchase_key(row: InsiderPurchase) -> str:
    return json.dumps(
        {
            "ticker": row.ticker,
            "cik": row.cik,
            "insider_name": row.insider_name,
            "transaction_code": row.transaction_code,
            "transaction_date": row.transaction_date.isoformat(),
            "shares": row.shares,
            "price": row.price,
            "accession": row.accession,
        },
        sort_keys=True,
    )


def _cluster_config_payload(config: ClusterConfig) -> dict[str, object]:
    return {
        "window_days": config.window_days,
        "min_distinct_insiders": config.min_distinct_insiders,
        "min_cluster_value_usd": config.min_cluster_value_usd,
        "min_market_cap": config.min_market_cap,
        "min_adv_dollar": config.min_adv_dollar,
    }


def _load_go_live_date(path: Path, *, go_live_date: date | None) -> date:
    if path.exists():
        payload = json.loads(path.read_text(encoding="utf-8"))
        return date.fromisoformat(str(payload["go_live_date"]))

    effective_go_live_date = go_live_date or date.today()
    path.write_text(
        json.dumps({"go_live_date": effective_go_live_date.isoformat()}, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return effective_go_live_date


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--asof", required=True)
    parser.add_argument("--runtime-dir", default="runtime/insider_satellite")
    parser.add_argument("--sec-user-agent", default=None)
    parser.add_argument("--go-live-date", default=None)
    args = parser.parse_args()

    status = run_insider_satellite(
        asof=date.fromisoformat(args.asof),
        runtime_dir=Path(args.runtime_dir),
        sec_user_agent=args.sec_user_agent,
        go_live_date=None if args.go_live_date is None else date.fromisoformat(args.go_live_date),
    )
    print(json.dumps(status, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
