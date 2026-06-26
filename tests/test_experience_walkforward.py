from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from mypeice.agents.investment.storage import InvestmentStore


def _row(
    as_of: str,
    ticker: str,
    decision: str,
    entry_score: float,
    future_20d_alpha: float | None,
    context_key: str = "RiskOn|RotationAlignment|Low|Medium|Mixed",
) -> dict[str, Any]:
    return {
        "as_of": as_of,
        "ticker": ticker,
        "decision": decision,
        "entry_score": entry_score,
        "future_20d_alpha": future_20d_alpha,
        "context_key": context_key,
    }


def _create_table(store: InvestmentStore) -> None:
    with store.connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS experience_replay (
                id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, as_of TEXT NOT NULL,
                generated_at TEXT NOT NULL, ticker TEXT NOT NULL, source TEXT NOT NULL,
                benchmark TEXT NOT NULL, context_key TEXT NOT NULL, regime TEXT NOT NULL,
                rotation_alignment INTEGER NOT NULL, extension_score REAL, sector_flow REAL,
                relative_strength REAL, entry_rank INTEGER, entry_score REAL,
                decision TEXT NOT NULL, return_pct REAL, alpha_pct REAL,
                future_5d_alpha REAL, future_10d_alpha REAL, future_20d_alpha REAL
            )
            """
        )


def test_train_patterns_returns_avg_alpha_per_context() -> None:
    from mypeice.agents.investment.experience_walkforward import train_patterns

    rows = [
        _row("2024-01-01", "NVDA", "buy", 80.0, 0.05, "ctx_A"),
        _row("2024-01-02", "NVDA", "buy", 75.0, 0.03, "ctx_A"),
        _row("2024-01-03", "MSFT", "buy", 70.0, -0.02, "ctx_B"),
    ]
    patterns = train_patterns(rows)
    assert abs(patterns["ctx_A"] - 0.04) < 1e-6
    assert abs(patterns["ctx_B"] - (-0.02)) < 1e-6


def test_train_patterns_ignores_rows_without_alpha() -> None:
    from mypeice.agents.investment.experience_walkforward import train_patterns

    rows = [
        _row("2024-01-01", "NVDA", "buy", 80.0, 0.05, "ctx_A"),
        _row("2024-01-02", "NVDA", "buy", 75.0, None, "ctx_A"),
    ]
    patterns = train_patterns(rows)
    assert abs(patterns["ctx_A"] - 0.05) < 1e-6


def test_train_patterns_empty_returns_empty() -> None:
    from mypeice.agents.investment.experience_walkforward import train_patterns

    assert train_patterns([]) == {}


def test_score_row_legacy_uses_entry_score_only() -> None:
    from mypeice.agents.investment.experience_walkforward import score_row

    row = _row("2024-01-01", "NVDA", "buy", 80.0, 0.05, "ctx_A")
    patterns = {"ctx_A": 0.10}
    assert score_row(row, "LEGACY", patterns) == 80.0


def test_score_row_hybrid_blends_60_40() -> None:
    from mypeice.agents.investment.experience_walkforward import score_row

    row = _row("2024-01-01", "NVDA", "buy", 80.0, 0.05, "ctx_A")
    patterns = {"ctx_A": 0.10}
    result = score_row(row, "HYBRID", patterns)
    expected = 80.0 * 0.60 + 100.0 * 0.40
    assert abs(result - expected) < 0.01


def test_score_row_nextgen_blends_40_60() -> None:
    from mypeice.agents.investment.experience_walkforward import score_row

    row = _row("2024-01-01", "NVDA", "buy", 80.0, 0.05, "ctx_A")
    patterns = {"ctx_A": 0.10}
    result = score_row(row, "NEXTGEN", patterns)
    expected = 80.0 * 0.40 + 100.0 * 0.60
    assert abs(result - expected) < 0.01


def test_score_row_uses_neutral_50_when_context_key_missing() -> None:
    from mypeice.agents.investment.experience_walkforward import score_row

    row = _row("2024-01-01", "NVDA", "buy", 80.0, 0.05, "unknown_context")
    patterns = {"ctx_A": 0.10}
    result = score_row(row, "HYBRID", patterns)
    expected = 80.0 * 0.60 + 50.0 * 0.40
    assert abs(result - expected) < 0.01


def test_top1_alpha_selects_highest_scored_buy() -> None:
    from mypeice.agents.investment.experience_walkforward import top_n_alpha

    rows = [
        _row("2024-01-01", "NVDA", "buy", 90.0, 0.08),
        _row("2024-01-01", "MSFT", "buy", 70.0, -0.02),
        _row("2024-01-01", "AAPL", "avoid", 95.0, 0.10),
    ]
    result = top_n_alpha(rows, n=1, mode="LEGACY", patterns={})
    assert result is not None
    assert abs(result - 0.08) < 1e-6


def test_top3_alpha_averages_top_3() -> None:
    from mypeice.agents.investment.experience_walkforward import top_n_alpha

    rows = [
        _row("2024-01-01", "A", "buy", 90.0, 0.10),
        _row("2024-01-01", "B", "buy", 80.0, 0.05),
        _row("2024-01-01", "C", "buy", 70.0, 0.02),
        _row("2024-01-01", "D", "buy", 60.0, -0.03),
    ]
    result = top_n_alpha(rows, n=3, mode="LEGACY", patterns={})
    assert result is not None
    assert abs(result - (0.10 + 0.05 + 0.02) / 3) < 1e-6


def test_top_n_alpha_returns_none_when_no_buy_rows() -> None:
    from mypeice.agents.investment.experience_walkforward import top_n_alpha

    rows = [_row("2024-01-01", "NVDA", "observe", 90.0, 0.05)]
    assert top_n_alpha(rows, n=1, mode="LEGACY", patterns={}) is None


def test_generate_windows_train_end_before_test_start() -> None:
    from mypeice.agents.investment.experience_walkforward import generate_windows

    windows = generate_windows(
        data_start=date(2024, 1, 1),
        data_end=date(2025, 12, 31),
        train_months=3,
        test_months=1,
        step_months=1,
    )
    assert windows
    for window in windows:
        assert window["train_end"] < window["test_start"]
        assert window["test_start"] <= window["test_end"]


def test_generate_windows_no_overlap() -> None:
    from mypeice.agents.investment.experience_walkforward import generate_windows

    windows = generate_windows(
        data_start=date(2024, 1, 1),
        data_end=date(2025, 12, 31),
        train_months=3,
        test_months=1,
        step_months=1,
    )
    for window in windows:
        assert window["train_start"] <= window["train_end"]
        assert window["test_start"] <= window["test_end"]


def test_evaluate_window_hybrid_beats_legacy_when_patterns_predict() -> None:
    from mypeice.agents.investment.experience_walkforward import evaluate_window

    ctx_good = "ctx_A"
    ctx_bad = "ctx_B"
    train_rows = [
        _row("2024-01-01", "NVDA", "buy", 80.0, 0.10, ctx_good),
        _row("2024-01-02", "NVDA", "buy", 75.0, 0.08, ctx_good),
        _row("2024-01-03", "MSFT", "buy", 70.0, -0.05, ctx_bad),
        _row("2024-01-04", "MSFT", "buy", 65.0, -0.04, ctx_bad),
    ]
    test_rows = [
        _row("2024-02-01", "NVDA", "buy", 70.0, 0.09, ctx_good),
        _row("2024-02-01", "MSFT", "buy", 80.0, -0.06, ctx_bad),
    ]
    result = evaluate_window(train_rows, test_rows)

    assert result["LEGACY"]["top1_alpha"] < result["HYBRID"]["top1_alpha"]


def test_run_walkforward_produces_output_for_all_modes(tmp_path: Path) -> None:
    from mypeice.agents.investment.experience_walkforward import run_walkforward

    store = InvestmentStore(tmp_path / "wf_orch.sqlite3")
    _create_table(store)
    base = date(2024, 1, 1)
    with store.connect() as conn:
        for i in range(120):
            d = base + timedelta(days=i)
            conn.execute(
                "INSERT INTO experience_replay VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    f"id{i}",
                    "ts",
                    d.isoformat(),
                    "ts",
                    "NVDA",
                    "test",
                    "QQQ",
                    "ctx|RotationAlignment|Low|Medium|Mixed",
                    "RiskOn",
                    1,
                    50.0,
                    50.0,
                    50.0,
                    1,
                    float(50 + i % 40),
                    "buy",
                    0.01,
                    0.01,
                    None,
                    None,
                    float(0.005 + (i % 10) * 0.002),
                ),
            )

    result = run_walkforward(store=store, window_name="3M")
    assert result["windows"]
    assert result["summary"]
    for window in result["windows"]:
        assert "LEGACY" in window["metrics"]
        assert "HYBRID" in window["metrics"]
        assert "NEXTGEN" in window["metrics"]
    for mode in ("LEGACY", "HYBRID", "NEXTGEN"):
        assert mode in result["summary"]
        assert "mean_top1_alpha" in result["summary"][mode]


def test_run_walkforward_train_rows_never_include_test_period(tmp_path: Path) -> None:
    from mypeice.agents.investment.experience_walkforward import run_walkforward

    store = InvestmentStore(tmp_path / "noleak.sqlite3")
    _create_table(store)
    base = date(2024, 1, 1)
    with store.connect() as conn:
        for i in range(180):
            d = base + timedelta(days=i)
            conn.execute(
                "INSERT INTO experience_replay VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    f"id{i}",
                    "ts",
                    d.isoformat(),
                    "ts",
                    "NVDA",
                    "test",
                    "QQQ",
                    "ctx_A",
                    "RiskOn",
                    1,
                    50.0,
                    50.0,
                    50.0,
                    1,
                    70.0,
                    "buy",
                    0.01,
                    0.01,
                    None,
                    None,
                    0.02,
                ),
            )

    result = run_walkforward(store=store, window_name="3M")
    for window in result["windows"]:
        assert window["train_end"] < window["test_start"]
