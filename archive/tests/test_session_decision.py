from __future__ import annotations

import pytest

from mypeice.agents.investment.session_decision import (
    PLAN_ONLY,
    VALIDATE_ONLY,
    DEPLOY,
    apply_session_gate,
    setup_action_from_decision,
)


def _opp(decision: str) -> dict:
    return {"ticker": "ALAB", "decision": decision}


def _ctx(mode: str) -> dict:
    return {"session_mode": mode}


class TestSetupActionFromDecision:
    @pytest.mark.parametrize(
        "decision,expected",
        [
            ("consider_buy", DEPLOY),
            ("validate_first", VALIDATE_ONLY),
            ("observe_only", VALIDATE_ONLY),
            ("wait", VALIDATE_ONLY),
            ("anything_unknown", VALIDATE_ONLY),
            ("", VALIDATE_ONLY),
        ],
    )
    def test_mapping(self, decision: str, expected: str) -> None:
        assert setup_action_from_decision(decision) == expected


class TestApplySessionGate:
    def test_regular_intraday_with_consider_buy_allows_deploy(self) -> None:
        gated = apply_session_gate(_opp("consider_buy"), _ctx("regular_intraday"))
        assert gated["session_mode"] == "regular_intraday"
        assert gated["allowed_action_now"] == DEPLOY
        assert gated["session_verdict"] == "executable_if_setup_qualified"
        assert gated["next_execution_window"] == "now"

    def test_regular_intraday_above_vwap_confirmation_allows_deploy(self) -> None:
        opp = {
            **_opp("consider_buy"),
            "intraday_flow": {"verdict": "accumulation_confirmed"},
        }
        gated = apply_session_gate(opp, _ctx("regular_intraday"))
        assert gated["allowed_action_now"] == DEPLOY
        assert gated["session_verdict"] == "accumulation_confirmed"

    def test_regular_intraday_below_vwap_downgrades_to_validate(self) -> None:
        opp = {
            **_opp("consider_buy"),
            "intraday_flow": {"verdict": "below_vwap_wait"},
        }
        gated = apply_session_gate(opp, _ctx("regular_intraday"))
        assert gated["allowed_action_now"] == VALIDATE_ONLY
        assert gated["session_verdict"] == "below_vwap_wait"
        assert gated["next_execution_window"] == "wait_for_intraday_confirmation"

    def test_pre_market_collapses_consider_buy_to_validate(self) -> None:
        gated = apply_session_gate(_opp("consider_buy"), _ctx("pre_market"))
        assert gated["allowed_action_now"] == VALIDATE_ONLY
        assert gated["session_verdict"] == "wait_for_open_confirmation"
        assert gated["next_execution_window"] == "regular_intraday"

    def test_opening_window_collapses_to_validate(self) -> None:
        gated = apply_session_gate(_opp("consider_buy"), _ctx("opening_window"))
        assert gated["allowed_action_now"] == VALIDATE_ONLY
        assert gated["session_verdict"] == "wait_first_30min"
        assert gated["next_execution_window"] == "regular_intraday"

    def test_power_hour_collapses_to_validate_in_v0(self) -> None:
        # v0 has no day-structure check, so power_hour stays validate_only.
        gated = apply_session_gate(_opp("consider_buy"), _ctx("power_hour"))
        assert gated["allowed_action_now"] == VALIDATE_ONLY
        assert gated["session_verdict"] == "defer_to_next_open"
        assert gated["next_execution_window"] == "regular_intraday"

    def test_after_hours_collapses_to_validate(self) -> None:
        gated = apply_session_gate(_opp("consider_buy"), _ctx("after_hours"))
        assert gated["allowed_action_now"] == VALIDATE_ONLY
        assert gated["session_verdict"] == "defer_to_next_open"

    def test_overnight_collapses_to_plan_only(self) -> None:
        gated = apply_session_gate(_opp("consider_buy"), _ctx("overnight"))
        assert gated["allowed_action_now"] == PLAN_ONLY
        assert gated["session_verdict"] == "prepare_next_open_plan"
        assert gated["next_execution_window"] == "regular_intraday"

    def test_setup_validate_first_caps_intraday_to_validate(self) -> None:
        # Setup says only validate; intraday session would allow deploy.
        # Floor wins: validate_only.
        gated = apply_session_gate(_opp("validate_first"), _ctx("regular_intraday"))
        assert gated["allowed_action_now"] == VALIDATE_ONLY

    def test_setup_wait_intraday_still_validate(self) -> None:
        gated = apply_session_gate(_opp("wait"), _ctx("regular_intraday"))
        assert gated["allowed_action_now"] == VALIDATE_ONLY

    def test_overnight_with_validate_first_stays_plan_only(self) -> None:
        # Overnight is the most restrictive — even validate-only setup downgrades.
        gated = apply_session_gate(_opp("validate_first"), _ctx("overnight"))
        assert gated["allowed_action_now"] == PLAN_ONLY

    def test_returns_new_dict_does_not_mutate(self) -> None:
        opp = _opp("consider_buy")
        before = dict(opp)
        gated = apply_session_gate(opp, _ctx("pre_market"))
        assert opp == before
        # Returned dict carries the original fields plus session fields.
        assert gated["ticker"] == "ALAB"
        assert gated["decision"] == "consider_buy"

    def test_unknown_session_mode_falls_back_to_validate_only(self) -> None:
        gated = apply_session_gate(_opp("consider_buy"), _ctx("bogus"))
        assert gated["allowed_action_now"] == VALIDATE_ONLY
        assert gated["session_mode"] == "bogus"
