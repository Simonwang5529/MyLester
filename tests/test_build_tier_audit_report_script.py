from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location(
    "build_tier_audit_report",
    _SCRIPTS / "build_tier_audit_report.py",
)
assert _SPEC and _SPEC.loader
script = importlib.util.module_from_spec(_SPEC)
sys.modules["build_tier_audit_report"] = script
_SPEC.loader.exec_module(script)


def test_resolve_shadow_input_prefers_runtime_default(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    runtime_output = tmp_path / "runtime" / "shadow_live" / "shadow_output.json"
    legacy_output = tmp_path / "shadow_output.json"
    runtime_output.parent.mkdir(parents=True)
    runtime_output.write_text("{}")
    legacy_output.write_text("{}")

    assert script._resolve_shadow_input_path(None) == runtime_output


def test_resolve_shadow_input_falls_back_to_legacy_root_output(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    legacy_output = tmp_path / "shadow_output.json"
    legacy_output.write_text("{}")

    assert script._resolve_shadow_input_path(None) == legacy_output
