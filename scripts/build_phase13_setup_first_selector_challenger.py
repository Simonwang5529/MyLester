from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _archive_script_loader import export_archived_script

export_archived_script(globals(), "build_phase13_setup_first_selector_challenger.py")

if __name__ == "__main__":
    raise SystemExit(main())
