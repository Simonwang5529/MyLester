from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from mypeice.agents.investment.storage import InvestmentStore


def test_backup_sqlite_database_copies_main_db_and_sidecars(tmp_path: Path) -> None:
    from mypeice.agents.investment.experience_workflow import backup_sqlite_database

    db_path = tmp_path / "investment_agent.sqlite3"
    db_path.write_bytes(b"main-db")
    wal_path = Path(f"{db_path}-wal")
    shm_path = Path(f"{db_path}-shm")
    journal_path = Path(f"{db_path}-journal")
    wal_path.write_bytes(b"wal")
    shm_path.write_bytes(b"shm")
    journal_path.write_bytes(b"journal")

    backup = backup_sqlite_database(db_path, backup_dir=tmp_path / "backups", timestamp="20260607T180000Z")

    backup_base = Path(backup["backup_base"])
    assert backup_base.read_bytes() == b"main-db"
    assert Path(f"{backup_base}-wal").read_bytes() == b"wal"
    assert Path(f"{backup_base}-shm").read_bytes() == b"shm"
    assert Path(f"{backup_base}-journal").read_bytes() == b"journal"
    assert backup["copied_files"]


def test_run_experience_backfill_and_walkforward_combines_reports(tmp_path: Path, monkeypatch) -> None:
    import mypeice.agents.investment.experience_workflow as workflow

    store = InvestmentStore(tmp_path / "workflow.sqlite3")
    fake_price_service = SimpleNamespace(get_price_range=lambda *args, **kwargs: [])

    monkeypatch.setattr(
        workflow,
        "run_backfill",
        lambda **kwargs: {
            "agent": "experience_backfill",
            "status": "completed",
            "dry_run": False,
            "labeled": 2,
            "skipped": 0,
            "tickers_processed": 1,
            "benchmark": "QQQ",
            "cutoff_date": "2026-06-01",
        },
    )
    monkeypatch.setattr(
        workflow,
        "compute_labeling_quality",
        lambda store: {
            "agent": "experience_backfill",
            "coverage_pct": 100.0,
            "gate_open": True,
        },
    )

    class FakeReplayService:
        def __init__(self, store, min_labeling_coverage):
            self.store = store
            self.min_labeling_coverage = min_labeling_coverage

        def rebuild_patterns(self):
            return {"rebuilt": True}

        def ranking_status(self):
            return {
                "can_influence_ranking": True,
                "labeling_coverage_pct": 100.0,
            }

    monkeypatch.setattr(workflow, "ExperienceReplayService", FakeReplayService)

    def fake_run_walkforward(*, store, window_name):
        return {
            "summary": {
                "LEGACY": {"mean_top1_alpha": 0.10},
                "HYBRID": {"mean_top1_alpha": 0.11},
                "NEXTGEN": {"mean_top1_alpha": 0.12},
            }
        }

    monkeypatch.setattr(workflow, "run_walkforward", fake_run_walkforward)

    report = workflow.run_experience_backfill_and_walkforward(
        store=store,
        price_provider=fake_price_service,
        dry_run=False,
    )

    assert report["backfill"]["status"] == "completed"
    assert report["pattern_rebuild"]["status"] == "rebuilt"
    assert report["aggregate_summary"]["HYBRID"]["mean_top1_alpha"] == 0.11
    assert report["decision_rule_output"]["recommendation"] == "ENABLE_HYBRID"
