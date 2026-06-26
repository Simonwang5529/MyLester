from __future__ import annotations

import os
import smtplib
import ssl
from datetime import datetime, timezone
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
        if not self.enabled:
            return {"sent": False, "ticker": ticker, "side": side, "reason": "trade_email_disabled"}
        if ticker in self.blocked_tickers:
            return {
                "sent": False,
                "ticker": ticker,
                "side": side,
                "to": self.to_addr,
                "reason": "placeholder_ticker_blocked",
            }
        if not self.is_configured():
            return {
                "sent": False,
                "ticker": ticker,
                "side": side,
                "to": self.to_addr,
                "reason": "smtp_not_configured",
            }
        subject, html_body = self._build_trade_email(trade, run_timestamp=run_timestamp, daily_report=daily_report)
        try:
            self._send(subject, html_body)
        except Exception as exc:
            return {"sent": False, "ticker": ticker, "side": side, "to": self.to_addr, "error": str(exc)}
        return {"sent": True, "ticker": ticker, "side": side, "to": self.to_addr, "subject": subject}

    def _build_trade_email(
        self,
        trade: dict[str, Any],
        *,
        run_timestamp: datetime,
        daily_report: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        side = str(trade.get("side") or "TRADE").upper()
        ticker = str(trade.get("ticker") or "--").upper()
        fill = _fmt_money(trade.get("simulated_fill_price"))
        quantity = _fmt_value(trade.get("quantity"))
        trigger = trade.get("exit_trigger") or trade.get("protocol_name") or trade.get("execution_tier") or "--"
        account_label = str(trade.get("paper_account_label") or trade.get("paper_account_lane") or "").strip()
        prefix = f"{account_label} " if account_label else ""
        subject = f"[MYPEICE Shadow] {prefix}{side} {ticker} · {quantity} sh @ {fill}"
        rows = [
            ("Paper account", account_label or trade.get("paper_account_lane")),
            ("Account start", trade.get("paper_account_start_at") or trade.get("paper_account_start_date")),
            ("Selector", trade.get("paper_account_selector")),
            ("Side", side),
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
            ("Exit reason", trade.get("exit_reason")),
            ("Realized P&L", _fmt_money(trade.get("realized_pnl")) if trade.get("realized_pnl") is not None else None),
            ("Realized return", _fmt_pct(trade.get("realized_return")) if trade.get("realized_return") is not None else None),
            ("Decision bucket", trade.get("trade_judgment_bucket")),
            ("Timestamp", trade.get("timestamp") or run_timestamp.isoformat()),
        ]
        report_rows = []
        if daily_report:
            report_rows = [
                ("Daily verdict", daily_report.get("daily_verdict")),
                ("Open shadow positions", daily_report.get("open_positions")),
                ("Paper opened today", daily_report.get("paper_trades_opened")),
                ("Paper closed today", daily_report.get("paper_trades_closed")),
            ]
        html = f"""
<html><body style="font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;background:#0f1117;color:#f8f5df;padding:24px">
  <div style="max-width:680px;margin:auto;background:#171914;border:1px solid #5b4f2a;padding:20px">
    <h2 style="margin:0 0 8px">{side} {ticker}</h2>
    <p style="color:#b9ad7a;margin:0 0 18px">Shadow-live paper execution alert. This is not a live broker order.</p>
    {_table(rows)}
    {_section("Run Summary", report_rows) if report_rows else ""}
    <p style="font-size:12px;color:#8f855f;margin-top:20px">MYPEICE shadow-live · Trading/order endpoints remain disabled unless separately enabled.</p>
  </div>
</body></html>
"""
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


def _table(rows: list[tuple[str, Any]]) -> str:
    body = "".join(
        f"<tr><td style='padding:7px 12px;color:#b9ad7a'>{_esc(label)}</td>"
        f"<td style='padding:7px 12px'><b>{_esc(_fmt_value(value))}</b></td></tr>"
        for label, value in rows
        if value not in (None, "")
    )
    return f"<table style='border-collapse:collapse;width:100%'>{body}</table>"


def _section(title: str, rows: list[tuple[str, Any]]) -> str:
    return f"<h3 style='margin:20px 0 8px'>{_esc(title)}</h3>{_table(rows)}"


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
