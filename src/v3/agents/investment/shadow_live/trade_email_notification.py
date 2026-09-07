from __future__ import annotations

import os
import smtplib
import ssl
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

DEFAULT_TRADE_EMAIL_TO = "xw5529@gmail.com"
DEFAULT_BLOCKED_TRADE_EMAIL_TICKERS = {
    "AAA",
    "BBB",
    "CCC",
    "DDD",
    "EEE",
    "FFF",
    "AAABBBCC",
    "MOCK",
    "TEST",
}


class ShadowTradeEmailNotifier:
    def __init__(self) -> None:
        self.enabled = os.getenv("SHADOW_TRADE_EMAIL_ENABLED", "0").strip().lower() in {"1", "true", "yes"}
        self.to_addr = (
            os.getenv("SHADOW_TRADE_EMAIL_TO")
            or os.getenv("DIGEST_EMAIL_TO")
            or DEFAULT_TRADE_EMAIL_TO
        ).strip()
        self.smtp_host = os.getenv("DIGEST_SMTP_HOST", "smtp.gmail.com")
        self.smtp_port = int(os.getenv("DIGEST_SMTP_PORT", "587"))
        self.smtp_user = os.getenv("DIGEST_SMTP_USER", "")
        self.smtp_pass = os.getenv("DIGEST_SMTP_PASS", "")
        blocked = os.getenv("SHADOW_TRADE_EMAIL_BLOCKED_TICKERS", "")
        blocked_tickers = {item.strip().upper() for item in blocked.split(",") if item.strip()}
        self.blocked_tickers = set(DEFAULT_BLOCKED_TRADE_EMAIL_TICKERS) | blocked_tickers

    def is_configured(self) -> bool:
        return bool(self.enabled and self.to_addr and self.smtp_user and self.smtp_pass)

    def send_trade_notifications(
        self,
        trades: list[dict[str, Any]],
        *,
        run_timestamp: datetime,
        daily_report: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for trade in trades:
            if str(trade.get("side") or "").upper() not in {"BUY", "SELL"}:
                continue
            results.append(self.send_trade_notification(trade, run_timestamp=run_timestamp, daily_report=daily_report))
        return results

    def send_trade_notification(
        self,
        trade: dict[str, Any],
        *,
        run_timestamp: datetime,
        daily_report: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        side = str(trade.get("side") or "TRADE").upper()
        ticker = str(trade.get("ticker") or "--").upper()
        meta = _trade_provenance_meta(trade)
        subject, html_body = self._build_trade_email(trade, run_timestamp=run_timestamp, daily_report=daily_report)
        if not self.enabled:
            return {"sent": False, "ticker": ticker, "side": side, "subject": subject, "reason": "trade_email_disabled", **meta}
        if ticker in self.blocked_tickers:
            return {
                "sent": False,
                "ticker": ticker,
                "side": side,
                "to": self.to_addr,
                "subject": subject,
                "reason": "placeholder_ticker_blocked",
                **meta,
            }
        if not self.is_configured():
            return {
                "sent": False,
                "ticker": ticker,
                "side": side,
                "to": self.to_addr,
                "subject": subject,
                "reason": "smtp_not_configured",
                **meta,
            }
        try:
            self._send(subject, html_body)
        except Exception as exc:
            return {"sent": False, "ticker": ticker, "side": side, "to": self.to_addr, "subject": subject, "error": str(exc), **meta}
        return {"sent": True, "ticker": ticker, "side": side, "to": self.to_addr, "subject": subject, **meta}

    def send_v3_no_decision_watchdog_alert(
        self,
        *,
        run_timestamp: datetime,
        trading_date: str,
        streak_days: int,
        evaluated_count: int,
        no_decision_count: int,
        decision_counts: dict[str, Any] | None = None,
        state_path: str | None = None,
    ) -> dict[str, Any]:
        subject = f"[V3-TradingAgents Watchdog] all no_decision for {streak_days} observed days"
        rows = [
            ("Trading date", trading_date),
            ("Observed streak", f"{streak_days} days"),
            ("Evaluated tickers", evaluated_count),
            ("no_decision count", no_decision_count),
            ("Decision counts", decision_counts or {}),
            ("State file", state_path),
            ("Timestamp", run_timestamp.isoformat()),
        ]
        html_body = _shell(
            eyebrow="V3 TradingAgents · Watchdog",
            title="Silent failure — every ticker returned no_decision",
            headline=f"{streak_days} observed days",
            notice=(
                "Paper-lane alert only. No broker order, account mutation, or "
                "live-trade instruction was generated."
            ),
            body=_table(rows),
        )
        if not self.enabled:
            return {"sent": False, "subject": subject, "reason": "trade_email_disabled"}
        if not self.is_configured():
            return {
                "sent": False,
                "to": self.to_addr,
                "subject": subject,
                "reason": "smtp_not_configured",
            }
        try:
            self._send(subject, html_body)
        except Exception as exc:
            return {"sent": False, "to": self.to_addr, "subject": subject, "error": str(exc)}
        return {"sent": True, "to": self.to_addr, "subject": subject}

    def send_swing_zone_exit_alert(
        self,
        *,
        ticker: str,
        reason: str,
        entry_price: float,
        exit_price: float,
        pnl_pct: float,
        opened_at: str = "",
        closed_at: str = "",
        stop: Any = None,
        target: Any = None,
    ) -> dict[str, Any]:
        """A zone paper position was closed.

        Exits used to borrow the entry alert, which announced that price "entered
        the committee's entry zone" and stated no order was placed — for an exit
        both are false, and the only real content (that it was an exit, why, and
        for how much) was appended to the timestamp field because that was the
        one string the entry template would carry.
        """
        why = {
            "committee_exit": "the committee's verdict turned to sell",
            "stop": "price crossed the plan's stop",
            "target": "price reached the plan's target",
        }.get(reason, reason)
        direction = "+" if pnl_pct >= 0 else ""
        subject = (
            f"[V3 Swing Zone] {ticker} closed {direction}{pnl_pct:.2%} — {why}"
        )
        rows = [
            ("Ticker", ticker),
            ("Closed because", why),
            ("Entry", f"{entry_price:.2f}"),
            ("Exit", f"{exit_price:.2f}"),
            ("Result", f"{direction}{pnl_pct:.2%}"),
            ("Plan stop", stop),
            ("Plan target", target),
            ("Opened (ET)", opened_at),
            ("Closed (ET)", closed_at),
        ]
        html_body = _shell(
            eyebrow="Swing zone book · Closed",
            title=f"{ticker} — {why}",
            headline=f"{direction}{pnl_pct:.2%}",
            headline_color=_POS if pnl_pct >= 0 else _NEG,
            notice=(
                "Paper only. The zone book was updated; no order was placed and "
                "no broker was touched."
            ),
            body=_table(rows),
        )
        if not self.enabled:
            return {"sent": False, "subject": subject, "reason": "trade_email_disabled"}
        if not self.is_configured():
            return {"sent": False, "to": self.to_addr, "subject": subject,
                    "reason": "smtp_not_configured"}
        try:
            self._send(subject, html_body)
        except Exception as exc:
            return {"sent": False, "to": self.to_addr, "subject": subject, "error": str(exc)}
        return {"sent": True, "to": self.to_addr, "subject": subject}

    def send_long_horizon_book_alert(
        self,
        *,
        event: str,
        ticker: str,
        price: float,
        shares: float,
        amount: float,
        pnl: Any = None,
        reason: str = "",
        fill_date: str = "",
        held_days: Any = None,
    ) -> dict[str, Any]:
        """A long-horizon paper position was opened or closed.

        Its own template rather than the swing one: a long-horizon opening has
        no entry zone, no stop and no holding-period plan, so the swing trade
        email would have announced five empty fields and one real number.
        """
        opened = event == "open"
        why = {
            "EXIT_INVALIDATED": "the thesis was invalidated",
            "EXIT_KILL_CONDITION": "a kill condition fired",
            "EXIT_COMMITTEE": "the committee voted to exit",
        }.get(reason, reason.replace("_", " ").lower() if reason else "")
        if opened:
            subject = f"[V3 Long-Horizon] {ticker} opened — ${amount:,.0f} at {price:.2f}"
            headline = f"${amount:,.0f}"
            colour = None
        else:
            result = float(pnl or 0.0)
            sign = "+" if result >= 0 else "-"
            subject = (f"[V3 Long-Horizon] {ticker} closed {sign}${abs(result):,.2f}"
                       + (f" — {why}" if why else ""))
            headline = f"{sign}${abs(result):,.2f}"
            colour = _POS if result >= 0 else _NEG
        rows = [
            ("Ticker", ticker),
            ("Action", "Opened" if opened else "Closed"),
            ("Price", f"{price:.2f}"),
            ("Shares", f"{shares:,.4f}"),
            ("Spent" if opened else "Proceeds", f"${amount:,.2f}"),
        ]
        if not opened:
            rows += [("Result", headline), ("Closed because", why or "--"),
                     ("Held (days)", held_days if held_days is not None else "--")]
        rows.append(("Filled (ET)", fill_date or "--"))
        html_body = _shell(
            eyebrow="Long-horizon book · " + ("Opened" if opened else "Closed"),
            title=f"{ticker} — " + ("opened" if opened else (why or "closed")),
            headline=headline,
            headline_color=colour,
            notice=(
                "Paper only. The long-horizon book was updated; no order was "
                "placed and no broker was touched."
            ),
            body=_table(rows),
        )
        if not self.enabled:
            return {"sent": False, "subject": subject, "reason": "trade_email_disabled"}
        if not self.is_configured():
            return {"sent": False, "to": self.to_addr, "subject": subject,
                    "reason": "smtp_not_configured"}
        try:
            self._send(subject, html_body)
        except Exception as exc:
            return {"sent": False, "to": self.to_addr, "subject": subject, "error": str(exc)}
        return {"sent": True, "to": self.to_addr, "subject": subject}

    def send_v3_premarket_committee_digest(
        self,
        *,
        artifact: dict[str, Any],
        run_timestamp: datetime,
    ) -> dict[str, Any]:
        trading_date = str(artifact.get("trading_date") or run_timestamp.date().isoformat())
        subject = f"[V3-TradingAgents Premarket] {trading_date} research committee"
        rows = [
            ("Trading date", trading_date),
            ("Generated at", artifact.get("generated_at")),
            ("Observation only", artifact.get("observation_only")),
            ("Decision cache", artifact.get("decision_cache_policy")),
            ("Summary", artifact.get("summary")),
            ("Reviewed tickers", ", ".join(artifact.get("evaluation_set") or [])),
        ]
        ticker_rows: list[tuple[str, Any]] = []
        for row in artifact.get("rows") or []:
            if not isinstance(row, dict):
                continue
            ticker = str(row.get("ticker") or "--")
            stance = f"{row.get('committee_stance') or '--'} / {row.get('tradingagents_decision') or '--'}"
            warning = row.get("not_actionable_reason") or row.get("error")
            value = f"{stance} | {row.get('opening_bias') or ''}"
            if warning:
                value = f"{value} | {warning}"
            ticker_rows.append((ticker, value))
        html_body = _shell(
            eyebrow="V3 TradingAgents · Premarket",
            title="Research committee",
            headline=trading_date,
            notice=(
                "Observation-only. This creates no trades, sizing, blockers or broker "
                "actions. Opening execution still requires Lester gate / ORB / "
                "liquidity / risk-off checks. Stances are single-sample reads; do not "
                "interpret individual flips (noise floor: "
                "research_evidence/v3_decision_stability_20260704)."
            ),
            body=_table(rows) + _section("Committee Rows", ticker_rows),
            width=720,
        )
        enabled = os.getenv("MYPEICE_V3_TA_PREMARKET_EMAIL_ENABLED", "off").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        if not enabled:
            return {"sent": False, "subject": subject, "reason": "premarket_email_disabled"}
        if not self.is_configured():
            return {
                "sent": False,
                "to": self.to_addr,
                "subject": subject,
                "reason": "smtp_not_configured",
            }
        try:
            self._send(subject, html_body)
        except Exception as exc:
            return {"sent": False, "to": self.to_addr, "subject": subject, "error": str(exc)}
        return {"sent": True, "to": self.to_addr, "subject": subject}

    def _build_trade_email(
        self,
        trade: dict[str, Any],
        *,
        run_timestamp: datetime,
        daily_report: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        side = str(trade.get("side") or "TRADE").upper()
        ticker = str(trade.get("ticker") or "--").upper()
        display_action = "PAPER CLOSE" if side == "SELL" else side
        fill = _fmt_money(trade.get("simulated_fill_price"))
        quantity = _fmt_value(trade.get("quantity"))
        trigger = trade.get("exit_trigger") or trade.get("protocol_name") or trade.get("execution_tier") or "--"
        lane = str(trade.get("paper_account_lane") or "").strip()
        if lane == "sip_h1_b2":
            # Provisional, unvalidated execution policy — the subject says so,
            # so a fill in the inbox can never read as a validated signal.
            subject_prefix = "[V3 SIP-H1 Paper · UNVALIDATED]"
        elif lane == "v3_tradingagents":
            # Independent V3 TradingAgents lane (post-M0); distinct from the
            # retired bridge label lester_v3_tradingagents below.
            if (daily_report or {}).get("activation_rung") == "shadow_positions":
                # Pre-Gate-B evidence, same reasoning as the SIP label above: a
                # fill in the inbox must never read as a validated recommendation.
                subject_prefix = "[V3-AV Paper · SHADOW-POSITIONS · NOT ADVICE]"
            else:
                subject_prefix = "[V3-TradingAgents Paper]"
        elif lane == "lester_v3_tradingagents":
            subject_prefix = "[V3 TradingAgents Paper]"
        elif lane == "lester_v2_finrobot":
            subject_prefix = "[V3 · V2 FinRobot Paper]"
        else:
            subject_prefix = "[V3 Shadow]"
        subject = f"{subject_prefix} {display_action} {ticker} · {quantity} sh @ {fill}"
        rows = [
            ("Paper action", display_action),
            ("Raw shadow side", side),
            ("Ticker", ticker),
            ("Quantity", quantity),
            ("Simulated fill", fill),
            ("Fill source", trade.get("fill_price_source")),
            ("Target notional", _fmt_money(trade.get("target_notional"))),
            ("Position cap", _fmt_pct(trade.get("position_cap_pct"))),
            ("Rank", trade.get("rank_bucket") or trade.get("rank")),
            ("Deployment", trade.get("deployment_class")),
            ("Execution tier", trade.get("execution_tier")),
            ("Trigger / protocol", trigger),
            ("Event", trade.get("event_id")),
            ("Event family", trade.get("primary_trigger_family")),
            ("Exit reason", trade.get("exit_reason")),
            ("Realized P&L", _fmt_money(trade.get("realized_pnl")) if trade.get("realized_pnl") is not None else None),
            ("Realized return", _fmt_pct(trade.get("realized_return")) if trade.get("realized_return") is not None else None),
            ("Decision bucket", trade.get("trade_judgment_bucket")),
            ("Timestamp", trade.get("timestamp") or run_timestamp.isoformat()),
        ]
        provenance_rows = [
            ("Paper lane", trade.get("paper_account_lane")),
            ("Selector policy", trade.get("selector_policy")),
            ("V2 layer", trade.get("v2_decision_layer")),
            ("V2 FinRobot decision", trade.get("v2_finrobot_decision")),
            ("V2 FinRobot reason", trade.get("v2_finrobot_decision_reason")),
            ("V2 valuation tier", trade.get("v2_finrobot_valuation_tier")),
            ("V2 research brief", trade.get("v2_finrobot_research_brief_path")),
            ("V3 TradingAgents status", trade.get("v3_tradingagents_status")),
            ("V3 decision", trade.get("v3_tradingagents_decision")),
            ("V3 decision source", trade.get("v3_tradingagents_decision_source")),
            ("V3 judge verdict", trade.get("v3_tradingagents_judge_verdict")),
            ("V3 judge reason", trade.get("v3_tradingagents_judge_reason")),
        ]
        report_rows = []
        if daily_report:
            report_rows = [
                ("Daily verdict", daily_report.get("daily_verdict")),
                ("Open shadow positions", daily_report.get("open_positions")),
                ("Paper opened today", daily_report.get("paper_trades_opened")),
                ("Paper closed today", daily_report.get("paper_trades_closed")),
            ]
        realized = trade.get("realized_return")
        headline_color = _TEXT
        if side == "SELL" and realized is not None:
            try:
                headline_color = _POS if float(realized) >= 0 else _NEG
            except (TypeError, ValueError):
                headline_color = _TEXT
        html = _shell(
            eyebrow=subject_prefix.strip("[]"),
            title=f"{display_action} {ticker}",
            headline=f"{quantity} sh @ {fill}",
            headline_color=headline_color,
            notice=(
                "PAPER / SHADOW ONLY — no broker order, no account action, no "
                "real-trade instruction. This is not a live broker order."
            ),
            body=(
                _table(rows)
                + _section("Decision Provenance", provenance_rows)
                + (_section("Run Summary", report_rows) if report_rows else "")
            ),
            footer=(
                "V3 shadow-live · Trading/order endpoints remain disabled "
                "unless separately enabled."
            ),
        )
        return subject, html

    def _send(self, subject: str, html_body: str) -> None:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = self.smtp_user
        msg["To"] = self.to_addr
        msg.attach(MIMEText(html_body, "html"))

        ctx = ssl.create_default_context()
        with smtplib.SMTP(self.smtp_host, self.smtp_port) as server:
            server.ehlo()
            server.starttls(context=ctx)
            server.login(self.smtp_user, self.smtp_pass)
            server.sendmail(self.smtp_user, self.to_addr, msg.as_string())


# Square, greyscale, hairline-ruled. Every rule is inline: Gmail drops <style>
# blocks and external sheets, so a stylesheet here would render as unstyled
# text in the one client this actually gets read in.
_BG = "#0b0b0c"
_CARD = "#121214"
_LINE = "#26262b"
_TEXT = "#f2f2f3"
_MUTED = "#8b8b93"
_POS = "#5ad18a"
_NEG = "#f2756b"
_FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
_MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,'Courier New',monospace"


def _shell(
    *,
    eyebrow: str,
    title: str,
    headline: str | None = None,
    headline_color: str = _TEXT,
    notice: str | None = None,
    body: str,
    footer: str | None = None,
    width: int = 640,
) -> str:
    """One frame for every alert this module sends.

    Centred with a table rather than `margin:auto`, which Outlook ignores.
    """
    head = (
        f"<div style='font:600 11px/1.4 {_FONT};letter-spacing:.14em;"
        f"text-transform:uppercase;color:{_MUTED};padding:0 0 10px'>{_esc(eyebrow)}</div>"
        f"<div style='font:600 22px/1.25 {_FONT};color:{_TEXT};padding:0 0 "
        f"{'6px' if headline else '14px'}'>{_esc(title)}</div>"
    )
    if headline:
        head += (
            f"<div style='font:500 30px/1.15 {_MONO};color:{headline_color};"
            f"padding:0 0 14px'>{_esc(headline)}</div>"
        )
    if notice:
        head += (
            f"<div style='font:400 12px/1.55 {_FONT};color:{_MUTED};"
            f"border-left:2px solid {_LINE};padding:2px 0 2px 12px;margin:0 0 18px'>"
            f"{_esc(notice)}</div>"
        )
    foot = (
        f"<div style='font:400 11px/1.6 {_FONT};color:{_MUTED};"
        f"border-top:1px solid {_LINE};margin-top:22px;padding-top:12px'>{_esc(footer)}</div>"
        if footer else ""
    )
    return (
        f"<html><body style='margin:0;padding:0;background:{_BG}'>"
        f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        f"style='background:{_BG};padding:28px 16px'><tr><td align='center'>"
        f"<table role='presentation' width='{width}' cellpadding='0' cellspacing='0' "
        f"style='width:100%;max-width:{width}px;background:{_CARD};"
        f"border:1px solid {_LINE}'><tr><td style='padding:24px'>"
        f"{head}{body}{foot}"
        f"</td></tr></table></td></tr></table></body></html>"
    )


def _table(rows: list[tuple[str, Any]]) -> str:
    body = "".join(
        f"<tr>"
        f"<td style='padding:9px 0;border-top:1px solid {_LINE};"
        f"font:400 11px/1.4 {_FONT};letter-spacing:.06em;text-transform:uppercase;"
        f"color:{_MUTED};white-space:nowrap;vertical-align:top'>{_esc(label)}</td>"
        f"<td style='padding:9px 0 9px 20px;border-top:1px solid {_LINE};"
        f"font:400 13px/1.5 {_MONO};color:{_TEXT};text-align:right;"
        f"word-break:break-word'>{_esc(_fmt_value(value))}</td>"
        f"</tr>"
        for label, value in rows
        if value not in (None, "")
    )
    return f"<table role='presentation' width='100%' style='border-collapse:collapse'>{body}</table>"


def _section(title: str, rows: list[tuple[str, Any]]) -> str:
    return (
        f"<div style='font:600 11px/1.4 {_FONT};letter-spacing:.14em;"
        f"text-transform:uppercase;color:{_MUTED};padding:26px 0 2px'>{_esc(title)}</div>"
        f"{_table(rows)}"
    )


def _trade_provenance_meta(trade: dict[str, Any]) -> dict[str, Any]:
    return {
        "paper_account_lane": trade.get("paper_account_lane"),
        "selector_policy": trade.get("selector_policy"),
        "v2_decision_layer": trade.get("v2_decision_layer"),
        "v2_finrobot_decision": trade.get("v2_finrobot_decision"),
        "v2_finrobot_decision_reason": trade.get("v2_finrobot_decision_reason"),
        "v3_tradingagents_status": trade.get("v3_tradingagents_status"),
        "v3_decision_layer": trade.get("v3_decision_layer"),
        "v3_tradingagents_decision": trade.get("v3_tradingagents_decision"),
        "v3_tradingagents_decision_source": trade.get("v3_tradingagents_decision_source"),
        "v3_tradingagents_judge_verdict": trade.get("v3_tradingagents_judge_verdict"),
        "v3_tradingagents_judge_reason": trade.get("v3_tradingagents_judge_reason"),
    }


def _fmt_money(value: Any) -> str:
    try:
        if value is None:
            return "--"
        return f"${float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


def _fmt_pct(value: Any) -> str:
    try:
        if value is None:
            return "--"
        return f"{float(value) * 100:.2f}%"
    except (TypeError, ValueError):
        return str(value)


def _fmt_value(value: Any) -> str:
    if value is None:
        return "--"
    if isinstance(value, float):
        return f"{value:,.4f}".rstrip("0").rstrip(".")
    return str(value)


def _esc(value: Any) -> str:
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
