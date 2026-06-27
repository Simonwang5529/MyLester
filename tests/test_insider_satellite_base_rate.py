from __future__ import annotations

from mypeice.satellite.insider.base_rate import compute_base_rate, render_markdown_report


def _rows(values: list[float]) -> list[dict[str, object]]:
    return [
        {
            "event_id": f"e{i}",
            "excess_vs_sector_21d": value,
            "excess_vs_spy_21d": value - 0.01,
        }
        for i, value in enumerate(values)
    ]


def test_compute_base_rate_requires_40_for_positive_powered() -> None:
    report = compute_base_rate(_rows([0.05] * 39))
    assert report["windows"]["21d"]["effective_n"] == 39
    assert report["windows"]["21d"]["verdict"] == "PROMISING_UNDERPOWERED"

    powered = compute_base_rate(_rows([0.05] * 40))
    assert powered["windows"]["21d"]["verdict"] == "POSITIVE_POWERED"
    assert powered["windows"]["21d"]["median_excess_vs_sector_ci_low"] > 0


def test_render_markdown_report_discloses_sector_fallback_count() -> None:
    report = compute_base_rate(
        [
            {"event_id": "a", "excess_vs_sector_21d": 0.05, "sector_unknown": True},
            {"event_id": "b", "excess_vs_sector_21d": -0.01, "sector_unknown": False},
        ]
    )
    md = render_markdown_report(report)
    assert "fallback_spy_sector_unknown_events: 1" in md
    assert "INSUFFICIENT_POWER" in md


def test_compute_base_rate_reports_spy_summary_independently() -> None:
    report = compute_base_rate(
        [
            {
                "event_id": "a",
                "excess_vs_sector_21d": 0.03,
                "excess_vs_spy_21d": 0.12,
                "sector_unknown": False,
            },
            {
                "event_id": "b",
                "excess_vs_sector_21d": None,
                "excess_vs_spy_21d": 0.20,
                "sector_unknown": False,
            },
            {
                "event_id": "c",
                "excess_vs_sector_21d": -0.05,
                "excess_vs_spy_21d": -0.01,
                "sector_unknown": True,
            },
            {
                "event_id": "d",
                "excess_vs_sector_21d": None,
                "excess_vs_spy_21d": 0.04,
                "sector_unknown": True,
            },
        ]
    )
    row = report["windows"]["21d"]
    assert row["effective_n"] == 3
    assert row["spy_effective_n"] == 4
    assert abs(row["median_excess_vs_sector"] - 0.03) < 1e-9
    assert abs(row["median_excess_vs_spy"] - 0.08) < 1e-9
    assert abs(row["mean_excess_vs_spy"] - 0.0875) < 1e-9


def test_compute_base_rate_preserves_sector_hit_rate_when_merging_spy_summary() -> None:
    report = compute_base_rate(
        [
            {
                "event_id": "a",
                "excess_vs_sector_21d": 0.12,
                "excess_vs_spy_21d": 0.12,
                "sector_unknown": False,
            },
            {
                "event_id": "b",
                "excess_vs_sector_21d": -0.10,
                "excess_vs_spy_21d": 0.45,
                "sector_unknown": False,
            },
            {
                "event_id": "c",
                "excess_vs_sector_21d": None,
                "excess_vs_spy_21d": 0.20,
                "sector_unknown": True,
            },
            {
                "event_id": "d",
                "excess_vs_sector_21d": None,
                "excess_vs_spy_21d": -0.80,
                "sector_unknown": True,
            },
        ]
    )
    row = report["windows"]["21d"]
    assert row["effective_n"] == 4
    assert row["spy_effective_n"] == 4
    assert row["hit_rate"] == 0.5
    assert row["spy_hit_rate"] == 0.75


def test_compute_base_rate_prefers_sector_excess_when_known_and_falls_back_to_spy() -> None:
    report = compute_base_rate(
        [
            {
                "event_id": "a",
                "excess_vs_sector_21d": 0.03,
                "excess_vs_spy_21d": 0.01,
                "sector_unknown": False,
            },
            {
                "event_id": "b",
                "excess_vs_sector_21d": None,
                "excess_vs_spy_21d": 0.04,
                "sector_unknown": True,
            },
            {
                "event_id": "c",
                "excess_vs_sector_21d": None,
                "excess_vs_spy_21d": 0.05,
                "sector_unknown": False,
            },
        ]
    )
    assert report["fallback_spy_sector_unknown_events"] == 1
    assert report["windows"]["21d"]["effective_n"] == 2
    assert abs(report["windows"]["21d"]["median_excess_vs_sector"] - 0.035) < 1e-9


def test_compute_base_rate_negative_powered_for_40_negative_events() -> None:
    report = compute_base_rate(_rows([-0.05] * 40))
    assert report["windows"]["21d"]["verdict"] == "NEGATIVE_POWERED"
    assert report["windows"]["21d"]["median_excess_vs_sector_ci_high"] < 0


def test_compute_base_rate_powered_null_when_n_high_but_ci_straddles_zero() -> None:
    # n >= min_powered_n but the median CI straddles 0: this is a *powered* null
    # (adequate power, no edge found), a basis to kill the satellite — it must
    # NOT be conflated with INSUFFICIENT_POWER ("keep collecting").
    report = compute_base_rate(_rows([0.05] * 20 + [-0.05] * 20))
    window = report["windows"]["21d"]
    assert window["effective_n"] == 40
    ci_low = window["median_excess_vs_sector_ci_low"]
    ci_high = window["median_excess_vs_sector_ci_high"]
    assert ci_low <= 0 <= ci_high
    assert window["verdict"] == "POWERED_NULL"


def test_compute_base_rate_dedups_same_cluster_rows() -> None:
    # Defense-in-depth: even if the ledger contains two rows for the same
    # underlying cluster (ticker, cluster_asof_date), the gate must count it
    # once and use the latest (refined) row.
    rows = [
        {
            "event_id": "ABCD|2026-06-12|abc",
            "ticker": "ABCD",
            "cluster_asof_date": "2026-06-12",
            "excess_vs_sector_21d": 0.05,
            "sector_unknown": False,
        },
        {
            "event_id": "ABCD|2026-06-12|def",
            "ticker": "ABCD",
            "cluster_asof_date": "2026-06-12",
            "excess_vs_sector_21d": 0.99,
            "sector_unknown": False,
        },
    ]
    report = compute_base_rate(rows)
    assert report["event_count"] == 1
    assert report["windows"]["21d"]["effective_n"] == 1
    assert abs(report["windows"]["21d"]["median_excess_vs_sector"] - 0.99) < 1e-9
