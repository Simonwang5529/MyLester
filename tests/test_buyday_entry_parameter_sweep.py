from __future__ import annotations

from scripts.run_buyday_entry_parameter_sweep import _stable_policy


def _comparison(
    policy: str,
    ret: float,
    confirmed_delta: int,
    challenger_only: int = 0,
    challenger_only_pnls: list[float] | None = None,
) -> dict:
    challenger_rows = [
        {"ticker": f"X{i}", "episode_total_pnl": pnl}
        for i, pnl in enumerate(challenger_only_pnls or [])
    ]
    challenger_rows.extend(
        {"ticker": f"X{i + len(challenger_rows)}"}
        for i in range(max(0, challenger_only - len(challenger_rows)))
    )
    return {
        "policy": policy,
        "return_pp_vs_current": ret,
        "confirmed_delta_vs_current": confirmed_delta,
        "opened_delta_vs_current": 0,
        "trade_delta": {
            "current_only": [],
            "challenger_only": challenger_rows,
            "challenger_only_loss_count": sum(1 for pnl in (challenger_only_pnls or []) if pnl < 0),
            "challenger_only_episode_pnl": sum(challenger_only_pnls or []),
            "worst_challenger_only_episode_pnl": min(challenger_only_pnls or [0.0]),
        },
    }


def test_stable_policy_prefers_fewer_confirmations_and_no_chase_when_return_ties() -> None:
    result = _stable_policy(
        [
            _comparison("green_rank2", 2.0, 20),
            _comparison("green_rank2", 2.0, 20),
            _comparison("green_rank2_no_chase", 2.0, 20),
            _comparison("green_rank2_no_chase", 2.0, 20),
            _comparison("green_rank3", 2.0, 40),
            _comparison("green_rank3", 2.0, 40),
        ]
    )

    assert result["policy"] == "green_rank2_no_chase"
    assert result["avg_confirmed_delta_vs_current"] == 20.0
    assert result["avg_challenger_only_trade_count"] == 0.0


def test_stable_policy_penalizes_trade_substitution_before_extra_confirmations() -> None:
    result = _stable_policy(
        [
            _comparison("green_rank2_no_chase", 1.5, 30, challenger_only=0),
            _comparison("green_rank2_no_chase", 1.5, 30, challenger_only=0),
            _comparison("green_broad", 1.5, 10, challenger_only=2),
            _comparison("green_broad", 1.5, 10, challenger_only=2),
        ]
    )

    assert result["policy"] == "green_rank2_no_chase"
    assert result["avg_challenger_only_trade_count"] == 0.0


def test_stable_policy_penalizes_added_losing_episodes_when_return_ties() -> None:
    result = _stable_policy(
        [
            _comparison("green_rank2_no_chase", 1.5, 20, challenger_only_pnls=[-50.0, 20.0]),
            _comparison("green_rank2_no_chase", 1.5, 20, challenger_only_pnls=[10.0]),
            _comparison("green_rank3_no_chase", 1.5, 20, challenger_only_pnls=[5.0, 15.0]),
            _comparison("green_rank3_no_chase", 1.5, 20, challenger_only_pnls=[0.0]),
        ]
    )

    assert result["policy"] == "green_rank3_no_chase"
    assert result["avg_challenger_only_loss_count"] == 0.0
    assert result["worst_challenger_only_episode_pnl"] == 0.0


def test_stable_policy_prefers_better_worst_window_before_average_return() -> None:
    result = _stable_policy(
        [
            _comparison("high_average_fragile", 5.0, 10),
            _comparison("high_average_fragile", 0.1, 10),
            _comparison("steady", 2.0, 10),
            _comparison("steady", 2.0, 10),
        ]
    )

    assert result["policy"] == "steady"
    assert result["min_return_pp_vs_current"] == 2.0
    assert result["avg_return_pp_vs_current"] == 2.0
    assert result["negative_windows"] == 0
