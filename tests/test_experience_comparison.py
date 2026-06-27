from __future__ import annotations


def test_compare_legacy_vs_experience_prefers_higher_top1_when_improved() -> None:
    from mypeice.agents.investment.experience_comparison import compare_legacy_vs_experience

    report = compare_legacy_vs_experience(
        {
            "3M": {
                "summary": {
                    "LEGACY": {
                        "mean_top1_alpha": 0.10,
                        "mean_top3_alpha": 0.11,
                        "positive_window_rate": 0.50,
                        "window_count": 2,
                    },
                    "HYBRID": {
                        "mean_top1_alpha": 0.12,
                        "mean_top3_alpha": 0.13,
                        "positive_window_rate": 0.75,
                        "window_count": 2,
                    },
                }
            },
            "6M": {
                "summary": {
                    "LEGACY": {
                        "mean_top1_alpha": 0.20,
                        "mean_top3_alpha": 0.22,
                        "positive_window_rate": 0.50,
                        "window_count": 2,
                    },
                    "HYBRID": {
                        "mean_top1_alpha": 0.21,
                        "mean_top3_alpha": 0.20,
                        "positive_window_rate": 0.50,
                        "window_count": 2,
                    },
                }
            },
        }
    )

    assert report["aggregate"]["delta"]["experience_wins"] == 2
    assert report["conclusion"]["recommendation"] == "LEGACY + EXPERIENCE"


def test_compare_legacy_vs_experience_handles_no_advantage() -> None:
    from mypeice.agents.investment.experience_comparison import compare_legacy_vs_experience

    report = compare_legacy_vs_experience(
        {
            "3M": {
                "summary": {
                    "LEGACY": {
                        "mean_top1_alpha": 0.10,
                        "mean_top3_alpha": 0.11,
                        "positive_window_rate": 0.50,
                        "window_count": 2,
                    },
                    "HYBRID": {
                        "mean_top1_alpha": 0.09,
                        "mean_top3_alpha": 0.10,
                        "positive_window_rate": 0.25,
                        "window_count": 2,
                    },
                }
            }
        }
    )

    assert report["conclusion"]["recommendation"] == "LEGACY"
