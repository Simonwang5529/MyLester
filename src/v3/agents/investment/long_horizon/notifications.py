"""Email for the long-horizon book's two events that change the position set.

This lane recorded 14 book actions between 2026-07-29 and 2026-08-10 and sent
nothing for any of them: there was no notification code in the poller, the
lane runner or this package, so an opening was visible only to whoever
happened to load the dashboard.

Both producers — `long_horizon_lane_run` and `long_horizon_zone_poll` — write
through `book.append_events`, but the notification does not live there:
`append_events` is a pure writer that a replay or a backfill may reuse, and a
function that silently emails is a trap for the next caller. Each script calls
this immediately after persisting instead.
"""

from __future__ import annotations

from typing import Any

#: Trims and adds are deliberately silent. CPRI alone was trimmed on 08-03,
#: 08-04, 08-06 and 08-07 — an alert stream that mostly says "slightly less
#: CPRI" is one nobody reads, and the events stay in the book either way.
NOTIFIED_EVENTS = {"open", "exit"}


def notify_book_events(
    events: list[dict[str, Any]], *, notifier: Any = None
) -> list[dict[str, Any]]:
    """Send one alert per position-changing event. Returns the send results.

    The events are already on disk by the time this runs, so a notifier that
    throws costs an alert and nothing else — it must not take the remaining
    alerts, or the caller's own work, down with it.
    """
    rows = [e for e in events if str(e.get("event") or "") in NOTIFIED_EVENTS]
    if not rows:
        return []
    if notifier is None:
        from v3.agents.investment.shadow_live.trade_email_notification import (
            ShadowTradeEmailNotifier,
        )

        notifier = ShadowTradeEmailNotifier()

    results = []
    for event in rows:
        ticker = str(event.get("ticker") or "--").upper()
        try:
            result = notifier.send_long_horizon_book_alert(
                event=str(event["event"]),
                ticker=ticker,
                price=float(event.get("price") or 0.0),
                shares=float(event.get("shares") or 0.0),
                # An opening spends; an exit brings back proceeds.
                amount=float(event.get("spend") or event.get("proceeds") or 0.0),
                pnl=event.get("pnl"),
                reason=str(event.get("reason") or ""),
                fill_date=str(event.get("fill_date") or event.get("as_of_date") or ""),
                held_days=event.get("held_days"),
            )
        except Exception as exc:  # noqa: BLE001 — an alert is not worth the run
            result = {"sent": False, "ticker": ticker, "error": str(exc)}
        results.append({"ticker": ticker, **result})
    return results
