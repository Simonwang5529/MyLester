from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_JS = ROOT / "src" / "mypeice" / "web" / "static" / "dashboard.js"
COMMAND_CENTER_SCRIPT = ROOT / "scripts" / "build_ai_infra_command_center.py"


def test_ai_infra_extended_label_is_risk_copy_not_bearish_instruction() -> None:
    dashboard = DASHBOARD_JS.read_text(encoding="utf-8")
    command_center = COMMAND_CENTER_SCRIPT.read_text(encoding="utf-8")

    assert "extended_do_not_chase: [\"Extended Momentum Risk\"" in dashboard
    assert "\"extended_do_not_chase\": (\"Extended Momentum Risk\"" in command_center
    assert "Extended — Do Not Chase" not in dashboard
    assert "Extended - Do Not Chase" not in command_center
    assert "Do not chase" not in dashboard
    assert "not a bearish forecast" in dashboard


def test_dashboard_decision_support_defaults_to_hold_primary_defensive() -> None:
    dashboard = DASHBOARD_JS.read_text(encoding="utf-8")

    assert "const DECISION_SUPPORT_ROLE = \"hold_primary_defensive\";" in dashboard
    assert "Decision surface" in dashboard
    assert "Hold Primary Defensive" in dashboard
    assert "shadow runtime remains" in dashboard


def test_dashboard_positions_setup_first_as_product_layer_not_execution_rule() -> None:
    dashboard = DASHBOARD_JS.read_text(encoding="utf-8")

    assert "AI-infra / setup-first is the product interface and research unit" in dashboard
    assert "Phase13 remains the execution base" in dashboard
    assert "Score/rank is auxiliary context only" in dashboard
    assert "Setup-First Swing Playbook" in dashboard
    assert "Setup-Family Forward Evidence" in dashboard
