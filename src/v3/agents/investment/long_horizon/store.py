"""Persistence for company state, transitions and decisions.

State has to survive between runs or the machine is not a state machine — a
company that reached BUILDING yesterday and starts from UNSEEN today is just a
daily scan with extra vocabulary.

Two files, two shapes, on purpose:

- `company_state.json` is current state, rewritten each run.
- `state_transitions.jsonl` and `decisions.jsonl` are append-only. The ledger is
  the audit trail; rewriting it would let a bad run erase the evidence that it
  was bad.

Writes are atomic — a run interrupted midway must not leave a half-written
state file that reads as "every company is UNSEEN".
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .state import POLICY, CompanyState

STATE_FILE = "company_state.json"
TRANSITIONS_FILE = "state_transitions.jsonl"
DECISIONS_FILE = "decisions.jsonl"


def _write_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def load_states(directory: Path) -> dict[str, CompanyState]:
    """A MISSING state file reads as empty. A DAMAGED one raises.

    A half-parsed file would silently drop holdings, and a dropped holding is
    invisible: it simply stops appearing in the review queue. That is the
    argument for never returning a PARTIAL state — it is not an argument for
    returning an empty one when the file is there and broken, because the next
    `save_states` writes that emptiness back over 2,344 real records, taking
    every kill-condition breach counter with it.
    """
    path = Path(directory) / STATE_FILE
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"long-horizon company state at {path} exists but is unreadable ({exc}); "
            f"refusing to continue with empty state that would overwrite it."
        ) from exc
    if not isinstance(payload, dict):
        return {}
    out: dict[str, CompanyState] = {}
    for ticker, row in (payload.get("states") or {}).items():
        if not isinstance(row, dict):
            continue
        out[str(ticker).upper()] = CompanyState(
            ticker=str(ticker).upper(),
            state=str(row.get("state") or "UNSEEN"),
            since=row.get("since"),
            thesis_id=row.get("thesis_id"),
            cooldown_until_event=row.get("cooldown_until_event"),
            evidence={k: bool(v) for k, v in (row.get("evidence") or {}).items()},
            kill_breaches={
                str(k): [str(p) for p in v]
                for k, v in (row.get("kill_breaches") or {}).items()
                if isinstance(v, list)
            },
        )
    return out


def save_states(
    directory: Path, states: dict[str, CompanyState], *, as_of: str, policy: str
) -> None:
    _write_atomic(
        Path(directory) / STATE_FILE,
        {
            "as_of": as_of,
            "policy_version": policy,
            "states": {t: s.to_dict() for t, s in sorted(states.items())},
        },
    )


def append_jsonl(directory: Path, filename: str, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    path = Path(directory) / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, default=str) + "\n")


def append_transitions(directory: Path, rows: list[dict[str, Any]]) -> None:
    """Only real moves are recorded. A run where nothing changed should leave
    no trace, so the ledger reads as a history of decisions rather than a log
    of executions."""
    moved = [r for r in rows if r.get("prior_state") != r.get("new_state")]
    append_jsonl(directory, TRANSITIONS_FILE, moved)


def append_decisions(directory: Path, rows: list[dict[str, Any]]) -> None:
    append_jsonl(directory, DECISIONS_FILE, rows)


TRANSCRIPTS_FILE = "committee_transcripts.jsonl"


def append_transcripts(directory: Path, rows: list[dict[str, Any]]) -> None:
    """The committee's full multi-agent state, kept out of decisions.jsonl.

    That file already carries a row per screened company per run and is read
    in full on every dashboard request; transcripts are large and wanted only
    when someone opens a single decision, so they get their own file.
    """
    append_jsonl(directory, TRANSCRIPTS_FILE, rows)


def read_transcript(directory: Path, ticker: str, as_of: str) -> dict[str, Any] | None:
    """Newest transcript for one name on one date, or None.

    Scanned in reverse so a re-run supersedes the run it replaced without the
    append-only ledger having to forget the earlier attempt.
    """
    symbol = str(ticker).upper()
    for row in reversed(read_jsonl(directory, TRANSCRIPTS_FILE)):
        if str(row.get("ticker") or "").upper() == symbol and str(row.get("as_of_date")) == as_of:
            return row
    return None


def read_jsonl(directory: Path, filename: str) -> list[dict[str, Any]]:
    path = Path(directory) / filename
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, OSError):
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue  # one bad line must not hide the rest of the history
        if isinstance(row, dict):
            out.append(row)
    return out


def merge_states(
    prior: dict[str, CompanyState], updates: dict[str, CompanyState]
) -> dict[str, CompanyState]:
    """Companies absent from this run keep their state.

    The universe is re-screened every day and a holding can drop out of the
    screen for reasons that have nothing to do with its thesis. Dropping it
    from the book because it was not scanned would be eviction by omission.
    """
    merged = dict(prior)
    merged.update(updates)
    return merged


REVIEW_FILE = "committee_reviews.json"
HELD_REVIEW_DAYS = 7          # a holding gets a light re-read weekly
CANDIDATE_REVIEW_DAYS = 30    # an unchanged candidate is not news


def load_reviews(directory: Path) -> dict[str, str]:
    """ticker -> date the committee last looked at it."""
    try:
        payload = json.loads((Path(directory) / REVIEW_FILE).read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {}
    return {str(k).upper(): str(v) for k, v in (payload or {}).items() if v}


def save_reviews(directory: Path, reviews: dict[str, str]) -> None:
    _write_atomic(Path(directory) / REVIEW_FILE, dict(sorted(reviews.items())))


def _days_between(later: str, earlier: str) -> int:
    from datetime import date

    try:
        a = date(*(int(p) for p in later.split("-")))
        b = date(*(int(p) for p in earlier.split("-")))
    except (TypeError, ValueError):
        return 10_000
    return (a - b).days


def needs_review(
    ticker: str,
    *,
    state: str,
    as_of: str,
    reviews: dict[str, str],
    changed_state: bool,
    latest_filing: str | None = None,
    news_signal: str | None = None,
) -> tuple[bool, str]:
    """Should the committee spend a seat on this name today?

    A months-horizon thesis does not change because a day passed. Re-deciding
    the same name every morning is precisely the daily-scanner behaviour this
    lane exists to avoid — and since L1 and L3 only move when a filing lands
    (about 1.6% of the universe on any given day), the top of the priority
    ranking is nearly identical from one day to the next.

    So a seat is spent on change, not on rank: new information, a new state, a
    holding's weekly re-read, or a candidate that has gone a month without one.
    """
    last = reviews.get(ticker.upper())
    if last is None:
        return True, "never reviewed"
    if changed_state:
        return True, "state changed"
    # New information beats every timer. A filing landing or a headline that
    # weakens the thesis is exactly the moment a stale review is worth least,
    # and waiting out a seven- or thirty-day clock would look at it last.
    if latest_filing and latest_filing > last:
        return True, f"new filing {latest_filing}"
    if news_signal in ("thesis_invalidating", "thesis_weakening"):
        return True, f"news: {news_signal}"
    age = _days_between(as_of, last)
    if state in ("HELD", "WEAKENING") and age >= HELD_REVIEW_DAYS:
        return True, f"holding unreviewed for {age}d"
    if age >= CANDIDATE_REVIEW_DAYS:
        return True, f"unreviewed for {age}d"
    return False, f"reviewed {age}d ago; nothing changed"


def _acted_on(row: dict[str, Any]) -> bool:
    """A committee row the validator rejected is evidence, not a decision.

    validate() already catches an INITIATE/ADD with no invalidation condition —
    the thesis-less buy the policy exists to forbid. Recording the problem and
    then treating the row as the decision anyway makes the check decoration.
    """
    return row.get("source") == "committee" and row.get("admissible") is not False


def _actionable_against(row: dict[str, Any], held: set[str]) -> bool:
    """Could this row actually be executed against the book as it stands?

    ADD, TRIM and EXIT need a position; INITIATE needs the absence of one.
    Anything else is not an instruction and cannot be stale.
    """
    action = str(row.get("action") or "")
    if action not in {"INITIATE", "ADD", "TRIM_VALUATION", "TRIM_THESIS",
                      "EXIT_INVALIDATED"}:
        return True
    ticker = str(row.get("ticker") or "").upper()
    return (ticker not in held) if action == "INITIATE" else (ticker in held)


def decisions_of_record(
    decisions: list[dict[str, Any]],
    *,
    held: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Which decision counts, per ticker.

    One rule, one place. The page and the paper book each had their own answer
    and they disagreed: the book opened MU on a mechanical INITIATE while the
    page showed the committee's WATCH for the same name on the same day.

    An acted-on committee row wins outright; otherwise the newest row, and a
    mechanical row beats a rejected committee row of the same day. Append order
    breaks every remaining tie — the ledger is append-only, so a name re-run
    later the same day is the verdict that stands.

    `held` makes that preference aware of the one external fact it needs. A
    committee row wins "outright" only while its instruction can still be
    carried out: on 2026-07-29 the committee ran against a book that wrongly
    claimed AVGO and TSM were held, returned ADD for both, and those rows then
    beat the later mechanical INITIATE from the corrected book — so neither name
    could ever enter, because you cannot add to a position that does not exist.
    With `held` supplied, an unactionable row steps aside for the next-best row
    of the same day. If every row is unactionable the top one still stands: the
    page must show what the committee said, even when nothing can be done.
    """
    def preference(row: dict[str, Any], order: int) -> tuple[int, str, int, int]:
        return (
            1 if _acted_on(row) else 0,
            str(row.get("as_of_date") or ""),
            0 if row.get("source") == "committee" else 1,
            order,
        )

    ranked: dict[str, list[tuple[tuple[int, str, int, int], dict[str, Any]]]] = {}
    for order, row in enumerate(decisions):
        ticker = str(row.get("ticker") or "")
        if not ticker:
            continue
        ranked.setdefault(ticker, []).append((preference(row, order), row))

    out: dict[str, dict[str, Any]] = {}
    for ticker, rows in ranked.items():
        rows.sort(key=lambda pair: pair[0], reverse=True)
        if held is None:
            out[ticker] = rows[0][1]
            continue
        out[ticker] = next(
            (row for _, row in rows if _actionable_against(row, held)),
            rows[0][1],
        )
    return out


def read_dashboard(directory: Path, *, limit: int = 40) -> dict[str, Any]:
    """Everything the page needs for one screen, assembled read-only.

    Decisions are keyed by ticker keeping the newest row, because the ledger is
    append-only and a name re-decided today would otherwise appear twice.
    Committee rows win over mechanical ones for the same name and date: both
    are recorded, but the committee's is the one that was acted on.

    The book is passed to `decisions_of_record` for the same reason the book
    itself passes it: a committee row whose instruction cannot be carried out is
    not the decision of record. AVGO and TSM were shown as ADD/HELD from a
    committee run against a book that wrongly claimed to hold them, while the
    corrected book held nothing — the page and the ledger disagreed, which is
    the exact split this function exists to prevent.
    """
    states = load_states(directory)
    decisions = read_jsonl(directory, DECISIONS_FILE)
    transitions = read_jsonl(directory, TRANSITIONS_FILE)
    if not states and not decisions:
        return {
            "available": False,
            "status": "missing",
            "message": "Long-horizon lane has not produced a run yet.",
            "states": {}, "decisions": [], "committee": [], "transitions": [],
            "summary": {},
        }

    from .book import load_book

    picked = decisions_of_record(decisions, held=set(load_book(directory).positions))


    counts: dict[str, int] = {}
    for company in states.values():
        counts[company.state] = counts.get(company.state, 0) + 1

    def _rank(row: dict[str, Any]) -> tuple[int, int, float]:
        # The book comes before the pipeline. A holding scores on the same
        # scale as candidates, so an ordinary position sits behind every
        # 5.00-priority name and drops off the page — the one row a reader
        # always needs is the one they own.
        return (
            0 if row.get("state") in ("HELD", "WEAKENING") else 1,
            0 if _acted_on(row) else 1,
            -(row.get("priority_score") or 0.0),
        )

    ranked = sorted(picked.values(), key=_rank)
    as_of = max((str(r.get("as_of_date") or "") for r in decisions), default=None)

    # Every seat spent in the latest session, admissible or not. The ranked
    # list above drops rejected rows because they were not acted on; this one
    # keeps them, so the page can report four seats spent and say what
    # happened to the fourth instead of losing it.
    seats_today = [
        r for r in decisions
        if r.get("source") == "committee" and str(r.get("as_of_date") or "") == as_of
    ]
    committee: dict[str, dict[str, Any]] = {}
    for row in seats_today:
        committee[str(row.get("ticker") or "")] = row

    return {
        "available": True,
        "status": "ready",
        "as_of": as_of,
        "policy": POLICY,
        "state_counts": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
        "summary": {
            "universe": len(states),
            "eligible": counts.get("ELIGIBLE", 0),
            "held": counts.get("HELD", 0),
            "weakening": counts.get("WEAKENING", 0),
            "committee_reviewed": sum(1 for r in picked.values() if _acted_on(r)),
            "transitions_recorded": len(transitions),
        },
        "decisions": ranked[:limit],
        "committee": list(committee.values()),
        "transitions": transitions[-limit:][::-1],
    }
