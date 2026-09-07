from __future__ import annotations

from pathlib import Path


def load_universe(path: str | Path) -> list[str]:
    """Load a static, user-maintained ticker list: plain text, one ticker per
    line, '#'-prefixed lines and blank lines skipped, tickers upper-cased and
    de-duplicated preserving first-seen order. Raises FileNotFoundError if the
    file doesn't exist and ValueError if it contains no tickers after
    filtering."""
    text = Path(path).read_text()
    seen: dict[str, None] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        seen[line.upper()] = None
    tickers = list(seen.keys())
    if not tickers:
        raise ValueError(f"universe file {path} contains no tickers")
    return tickers
