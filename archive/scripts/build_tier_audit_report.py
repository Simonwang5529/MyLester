from __future__ import annotations

import argparse
import json
from pathlib import Path

from mypeice.agents.investment.layered_opportunity_shadow import (
    DEFAULT_SHADOW_OUTPUT_PATH,
    LEGACY_SHADOW_OUTPUT_PATH,
)
from mypeice.agents.investment.tier_audit_report import write_tier_audit_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Build opportunity tier audit report from a shadow payload.")
    parser.add_argument("--shadow-input")
    parser.add_argument("--json-out", default="tier_audit_report.json")
    args = parser.parse_args()

    shadow_payload = json.loads(_resolve_shadow_input_path(args.shadow_input).read_text())
    write_tier_audit_report(shadow_payload=shadow_payload, output_path=args.json_out)


def _resolve_shadow_input_path(path_arg: str | None) -> Path:
    if path_arg:
        return Path(path_arg).expanduser().resolve()
    default_path = DEFAULT_SHADOW_OUTPUT_PATH.expanduser().resolve()
    if default_path.exists():
        return default_path
    return LEGACY_SHADOW_OUTPUT_PATH.expanduser().resolve()


if __name__ == "__main__":
    main()
