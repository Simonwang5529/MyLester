from __future__ import annotations

from pathlib import Path


def test_insider_satellite_imports_no_shadow_live_broker_or_order_modules() -> None:
    root = Path("src/mypeice/satellite/insider")
    forbidden = (
        "mypeice.agents.investment.shadow_live",
        "mypeice.agents.investment.brokers",
        "order",
    )
    offenders: list[str] = []
    for path in root.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        for needle in forbidden:
            if needle in text:
                offenders.append(f"{path}:{needle}")
    assert offenders == []
