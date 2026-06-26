import json

from mypeice.agents.investment.shadow_live.opportunity_state_snapshot_artifacts import (
    load_market_regime_for_as_of,
    load_market_regime_with_as_of,
    resolve_selector_artifact_path,
    resolve_market_regime_for_snapshot,
)

def test_load_market_regime_for_as_of_from_pullback_regime_report(tmp_path):
    report_path = tmp_path / "regime.json"
    report_path.write_text(json.dumps({
        "daily_counts": [
            {"as_of": "2026-06-15", "regime": "risk_on"},
            {"as_of": "2026-06-16", "regime": "risk_off"},
        ]
    }))

    assert load_market_regime_for_as_of(report_path, "2026-06-16") == "risk_off"


def test_load_market_regime_returns_none_when_report_missing(tmp_path):
    assert load_market_regime_for_as_of(tmp_path / "missing.json", "2026-06-16") is None


def _regime_report(tmp_path):
    report_path = tmp_path / "regime.json"
    report_path.write_text(json.dumps({
        "daily_counts": [
            {"as_of": "2026-06-15", "regime": "risk_on"},
            {"as_of": "2026-06-16", "regime": "risk_off"},
        ]
    }))
    return report_path


def test_regime_falls_back_to_latest_on_or_before_as_of_when_stale(tmp_path):
    """When the regime report lags the snapshot date, degrade to the last known
    regime (<= as_of) instead of returning None/unknown."""
    report_path = _regime_report(tmp_path)
    regime, regime_as_of = load_market_regime_with_as_of(report_path, "2026-06-23")
    assert regime == "risk_off"
    assert regime_as_of == "2026-06-16"
    # backward-compatible scalar accessor degrades too
    assert load_market_regime_for_as_of(report_path, "2026-06-23") == "risk_off"


def test_regime_exact_match_is_not_flagged_stale(tmp_path):
    report_path = _regime_report(tmp_path)
    regime, regime_as_of = load_market_regime_with_as_of(report_path, "2026-06-16")
    assert (regime, regime_as_of) == ("risk_off", "2026-06-16")


def test_regime_none_when_as_of_before_any_row(tmp_path):
    report_path = _regime_report(tmp_path)
    assert load_market_regime_with_as_of(report_path, "2026-06-01") == (None, None)


def test_snapshot_regime_uses_live_fallback_for_current_stale_report(monkeypatch, tmp_path):
    report_path = _regime_report(tmp_path)
    monkeypatch.setattr(
        "mypeice.agents.investment.shadow_live.opportunity_state_snapshot_artifacts._current_et_date",
        lambda: "2026-06-24",
    )

    class _LiveAgent:
        def run(self, *, as_of):
            return type("Result", (), {"as_of": as_of, "market_regime": "neutral"})()

    monkeypatch.setattr(
        "mypeice.agents.investment.shadow_live.opportunity_state_snapshot_artifacts.MarketRegimeAgent",
        _LiveAgent,
    )

    resolved = resolve_market_regime_for_snapshot(report_path, "2026-06-24")
    assert resolved["regime"] == "neutral"
    assert resolved["regime_as_of"] == "2026-06-24"
    assert resolved["regime_is_stale"] is False
    assert resolved["regime_source"] == "MarketRegimeAgent.live_today"
    assert resolved["regime_is_live_fallback"] is True


def test_snapshot_regime_keeps_historical_stale_report_without_live_fallback(monkeypatch, tmp_path):
    report_path = _regime_report(tmp_path)
    monkeypatch.setattr(
        "mypeice.agents.investment.shadow_live.opportunity_state_snapshot_artifacts._current_et_date",
        lambda: "2026-06-24",
    )

    resolved = resolve_market_regime_for_snapshot(report_path, "2026-06-23")
    assert resolved["regime"] == "risk_off"
    assert resolved["regime_as_of"] == "2026-06-16"
    assert resolved["regime_is_stale"] is True
    assert resolved["regime_source"] == "price_only_pullback_regime_report"
    assert resolved["regime_is_live_fallback"] is False


def test_resolve_selector_artifact_prefers_explicit_live_artifact(monkeypatch, tmp_path):
    live_artifact = tmp_path / "latest_daily_selector_artifact.json"
    live_artifact.write_text("{}")
    legacy_dir = tmp_path / "legacy"
    legacy_dir.mkdir()
    (legacy_dir / "daily_selector_2026-06-16.json").write_text("{}")

    monkeypatch.setattr(
        "mypeice.agents.investment.shadow_live.opportunity_state_snapshot_artifacts.DEFAULT_LIVE_SELECTOR_ARTIFACT",
        live_artifact,
    )

    resolved = resolve_selector_artifact_path(selector_dir=legacy_dir)
    assert resolved == live_artifact
