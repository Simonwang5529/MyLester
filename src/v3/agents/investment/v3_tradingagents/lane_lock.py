"""One swing committee run at a time, across processes.

`v3_app._lane_run_lock` is a `threading.Lock`: it makes the lane pass and the
premarket pass exclude each other correctly *inside v3-app*, and it is blind to
anything else. The premarket script is also a command-line entry point — that
is what `--force` is for — and a run started that way is a different
interpreter that never touches it.

2026-08-13 both ran at once over the same ten tickers. They disagreed about SE:
the hourly's verdict authorised a quarter-size starter, the watcher queued it,
the lane filled it at 124.89, and the manual run then overwrote the decision of
record with `gate=BLOCK research_judge_no_trade`. The paper book now holds a
position whose own record says it was never authorised.

A file lock rather than a lock inside either process, for the same reason
`long_horizon.book_lock` is one: the two writers are not in the same program.
"""

from __future__ import annotations

import fcntl
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

#: Beside the lane's own directory, never a file the run rewrites: flock
#: identity is the inode, and an `os.replace` inside the section would swap it
#: out from under the holder (the trap `book_lock` documents).
LOCK_FILE = "lane_run.lock"


class LaneBusy(RuntimeError):
    """Another committee run holds the lane."""

    def __init__(self, held_seconds: float) -> None:
        super().__init__(
            f"another V3 committee run has held the lane for {held_seconds:.0f}s"
        )
        self.held_seconds = held_seconds


@contextmanager
def lane_run_lock(path: str | Path) -> Iterator[None]:
    """Exclusive, non-blocking, cross-process. Raises `LaneBusy` if taken.

    Non-blocking on purpose: a committee pass runs 40+ minutes, so a waiter
    would still be waiting when the next hourly fires and the queue would grow
    instead of the run being skipped. Skipping is the correct answer — the
    caller has a decision cache and the next pass reuses it.
    """
    lock_path = Path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LaneBusy(_held_seconds(handle)) from None
        # Written after acquiring, so the age a blocked caller reports is the
        # holder's, not a stale value from a run that has already finished.
        os.ftruncate(handle, 0)
        os.write(handle, f"{os.getpid()} {time.time():.0f}\n".encode())
        os.fsync(handle)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    finally:
        os.close(handle)


def _held_seconds(handle: int) -> float:
    """How long the current holder has been in. 0.0 when it cannot be read —
    an unreadable stamp is not a reason to refuse to report the contention."""
    try:
        os.lseek(handle, 0, os.SEEK_SET)
        parts = os.read(handle, 64).decode().split()
        return max(0.0, time.time() - float(parts[1]))
    except (OSError, ValueError, IndexError):
        return 0.0
