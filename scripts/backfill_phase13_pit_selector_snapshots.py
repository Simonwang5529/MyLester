from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _archive_script_loader import export_archived_script

export_archived_script(globals(), "backfill_phase13_pit_selector_snapshots.py")

if __name__ == "__main__":
    raise SystemExit(main())
