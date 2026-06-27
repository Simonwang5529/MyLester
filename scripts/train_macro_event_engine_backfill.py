from __future__ import annotations

import argparse
import json
from pathlib import Path

from mypeice.agents.investment.macro_event_backfill import (
    MacroBackfillTrainer,
    YFinanceReactionProvider,
    load_macro_backfill_csv,
)
from mypeice.agents.investment.macro_event_engine import MacroEventEngine, MacroEventStore


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill Macro Event Engine V1 reactions.")
    parser.add_argument(
        "--input",
        default="data/macro_event_backfill_seed.csv",
        help="CSV with event_type,released_at,actual_value,consensus_value,previous_value,source.",
    )
    parser.add_argument(
        "--output",
        default="data/macro_event_backfill_result.json",
        help="Where to write the training summary JSON.",
    )
    args = parser.parse_args()

    releases = load_macro_backfill_csv(args.input)
    trainer = MacroBackfillTrainer(
        engine=MacroEventEngine(store=MacroEventStore()),
        reaction_provider=YFinanceReactionProvider(),
    )
    result = trainer.train(releases)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
