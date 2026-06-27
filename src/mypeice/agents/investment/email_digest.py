"""Daily email digest service.

Sends a concise daily summary via Gmail SMTP (or any SMTP server).
Configure via environment variables:

    DIGEST_EMAIL_TO=xw5529@gmail.com
    DIGEST_SMTP_HOST=smtp.gmail.com
    DIGEST_SMTP_PORT=587
    DIGEST_SMTP_USER=your.sender@gmail.com
    DIGEST_SMTP_PASS=your-app-password   # Gmail App Password, not account password

Call send_daily_digest() from your scheduler at 9:30 AM ET.
"""
from __future__ import annotations

import os
import smtplib
import ssl
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any


class EmailDigestService:
    def __init__(self) -> None:
        self.to_addr = os.getenv("DIGEST_EMAIL_TO", "")
        self.smtp_host = os.getenv("DIGEST_SMTP_HOST", "smtp.gmail.com")
        self.smtp_port = int(os.getenv("DIGEST_SMTP_PORT", "587"))
        self.smtp_user = os.getenv("DIGEST_SMTP_USER", "")
        self.smtp_pass = os.getenv("DIGEST_SMTP_PASS", "")

    def is_configured(self) -> bool:
        return bool(self.to_addr and self.smtp_user and self.smtp_pass)

    def send_daily_digest(
        self,
        portfolio_summary: dict[str, Any],
        alerts_fired: list[dict[str, Any]] | None = None,
        goal_tracker: dict[str, Any] | None = None,
        action_plan: dict[str, Any] | None = None,
        daily_brief: dict[str, Any] | None = None,
        broker_snapshot: dict[str, Any] | None = None,
        gem_candidates: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self.is_configured():
            return {
                "sent": False,
                "reason": (
                    "Email not configured. Set DIGEST_EMAIL_TO, DIGEST_SMTP_USER, "
                    "DIGEST_SMTP_PASS in your .env file."
                ),
            }

        subject, html_body = self._build_email(
            portfolio_summary,
            alerts_fired or [],
            goal_tracker,
            action_plan,
            daily_brief,
            broker_snapshot,
            gem_candidates,
        )
        try:
            self._send(subject, html_body)
            return {"sent": True, "to": self.to_addr, "subject": subject}
        except Exception as exc:
            return {"sent": False, "error": str(exc)}

    def _build_email(
        self,
        summary: dict[str, Any],
        alerts: list[dict[str, Any]],
        goal: dict[str, Any] | None,
        action_plan: dict[str, Any] | None,
        daily_brief: dict[str, Any] | None,
        broker_snapshot: dict[str, Any] | None,
        gem_candidates: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        total_value = summary.get("total_value", 0)
        total_pnl = summary.get("total_pnl", 0)
        pnl_pct = summary.get("total_pnl_pct", 0)
        top = summary.get("top_performer", "—")
        worst = summary.get("worst_performer", "—")

        pnl_color = "#22c55e" if total_pnl >= 0 else "#ef4444"
        pnl_sign = "+" if total_pnl >= 0 else ""

        subject = f"[MYPEICE] ${total_value:,.0f} | {pnl_sign}{pnl_pct:.2f}% | {today}"

        rows_html = ""
        for pos in summary.get("positions", []):
            ticker = pos.get("ticker", "")
            val = pos.get("current_value", 0)
            pnl = pos.get("unrealized_pnl", 0)
            pct = pos.get("pnl_pct", 0)
            color = "#22c55e" if pnl >= 0 else "#ef4444"
            sign = "+" if pnl >= 0 else ""
            rows_html += (
                f"<tr><td style='padding:6px 12px'><b>{ticker}</b></td>"
                f"<td style='padding:6px 12px'>${val:,.0f}</td>"
                f"<td style='padding:6px 12px; color:{color}'>"
                f"{sign}${pnl:,.0f} ({sign}{pct:.2f}%)</td></tr>"
            )

        alerts_html = ""
        if alerts:
            for a in alerts:
                alerts_html += (
                    f"<p style='color:#f59e0b'>⚠️ <b>{a['ticker']}</b> hit "
                    f"${a.get('target_price', '?')} "
                    f"({a.get('condition', '')}). Current: ${a.get('current_price', '?')}</p>"
                )
        else:
            alerts_html = "<p style='color:#8b92b8'>No alerts triggered today.</p>"

        goal_html = ""
        if goal:
            status = "✅ On track" if goal.get("on_track") else "⚠️ Behind target"
            goal_html = (
                f"<p><b>Goal tracker:</b> {status} — "
                f"Projected ${goal.get('projected_final_value', 0):,.0f} "
                f"vs target ${goal.get('target_value', 200000):,.0f}</p>"
            )

        goal_section = (
            f'<div style="background:#1a1d27; border-radius:12px; padding:20px">'
            f"{goal_html}</div>"
            if goal_html
            else ""
        )
        action_section = self._build_action_section(action_plan)
        events_section = self._build_market_events_section(daily_brief)
        broker_section = self._build_broker_section(broker_snapshot)
        gem_section = self._build_gem_section(gem_candidates)

        html_body = f"""
<html><body style="font-family:sans-serif; background:#0f1117; color:#e8eaf6; padding:24px">
<h2 style="color:#4f8ef7">MYPEICE Daily Action Brief — {today}</h2>

<div style="background:#1a1d27; border-radius:12px; padding:20px; margin-bottom:16px">
  <h3 style="margin:0 0 12px">Portfolio Summary</h3>
  <p style="font-size:28px; font-weight:700; margin:0">
    ${total_value:,.2f}
    <span style="font-size:18px; color:{pnl_color}">
      {pnl_sign}${total_pnl:,.2f} ({pnl_sign}{pnl_pct:.2f}%)
    </span>
  </p>
  <p style="color:#8b92b8">Top: {top} | Weakest: {worst}</p>
</div>

<div style="background:#1a1d27; border-radius:12px; padding:20px; margin-bottom:16px">
  <h3 style="margin:0 0 12px">Positions</h3>
  <table style="width:100%; border-collapse:collapse">
    <tr style="color:#8b92b8; font-size:12px">
      <th style="text-align:left; padding:4px 12px">Ticker</th>
      <th style="text-align:left; padding:4px 12px">Value</th>
      <th style="text-align:left; padding:4px 12px">Unrealized P&L</th>
    </tr>
    {rows_html}
  </table>
</div>

<div style="background:#1a1d27; border-radius:12px; padding:20px; margin-bottom:16px">
  <h3 style="margin:0 0 12px">Alerts</h3>
  {alerts_html}
</div>

{action_section}

{broker_section}

{events_section}

{gem_section}

{goal_section}

<p style="color:#8b92b8; font-size:11px; margin-top:24px">
  MYPEICE · Not financial advice · NRA tax status (F-1 visa)
</p>
</body></html>
"""
        return subject, html_body

    @staticmethod
    def _build_gem_section(gem_candidates: dict[str, Any] | None) -> str:
        """Render the monthly gem picks section (only present on 1st of month)."""
        if not gem_candidates or not gem_candidates.get("candidates"):
            return ""
        as_of = gem_candidates.get("as_of", "")
        rows_html = ""
        for c in gem_candidates["candidates"]:
            score = c.get("score", 0)
            ticker = c.get("ticker", "")
            feats = c.get("features", {})
            mom_63 = feats.get("momentum_63d_pct", 0)
            vol_63 = feats.get("volatility_63d_pct", 0)
            dd_63 = feats.get("max_drawdown_63d_pct", 0)
            score_color = "#22c55e" if score >= 60 else "#f59e0b" if score >= 45 else "#ef4444"
            rows_html += (
                f"<tr>"
                f"<td style='padding:6px 12px'><b>{ticker}</b></td>"
                f"<td style='padding:6px 12px; color:{score_color}'>{score:.1f}</td>"
                f"<td style='padding:6px 12px'>{mom_63:+.1f}%</td>"
                f"<td style='padding:6px 12px'>{vol_63:.1f}%</td>"
                f"<td style='padding:6px 12px; color:#ef4444'>{dd_63:.1f}%</td>"
                f"</tr>"
            )
        return f"""
<div style="background:#1a1d27; border-radius:12px; padding:20px; margin-bottom:16px">
  <h3 style="margin:0 0 8px">
    🔭 This Month's Gem Candidates
    <span style="font-size:12px; color:#8b92b8">(as of {as_of})</span>
  </h3>
  <p style="color:#8b92b8; font-size:12px; margin:0 0 12px">
    Backtest-validated signal (full_controls: stop 15%, inverse-vol sizing).
    Momentum-only — verify with research before acting.
  </p>
  <table style="width:100%; border-collapse:collapse">
    <tr style="color:#8b92b8; font-size:12px">
      <th style="text-align:left; padding:4px 12px">Ticker</th>
      <th style="text-align:left; padding:4px 12px">Score</th>
      <th style="text-align:left; padding:4px 12px">63d Mom</th>
      <th style="text-align:left; padding:4px 12px">63d Vol</th>
      <th style="text-align:left; padding:4px 12px">63d MaxDD</th>
    </tr>
    {rows_html}
  </table>
</div>"""

    @staticmethod
    def _build_broker_section(broker_snapshot: dict[str, Any] | None) -> str:
        if not broker_snapshot:
            return ""
        status = broker_snapshot.get("status") or {}
        balance = broker_snapshot.get("balance") or {}
        sync = broker_snapshot.get("sync") or {}
        failed = sync.get("status") == "failed" or broker_snapshot.get("error")
        cash_available = balance.get("cash_available") or status.get("cash_available") or 0
        buying_power = balance.get("buying_power") or status.get("buying_power") or 0
        last_synced = status.get("last_synced_at") or "not synced"
        warning = (
            "Broker sync failed. Portfolio report used last available local data."
            if failed
            else status.get("warning", "Read-only mode enabled. Trading disabled.")
        )
        return f"""
<div style="background:#1a1d27; border-radius:12px; padding:20px; margin-bottom:16px">
  <h3 style="margin:0 0 12px">Broker Account Snapshot</h3>
  <p style="color:#8b92b8; margin-top:0">{warning}</p>
  <table style="width:100%; border-collapse:collapse">
    <tr><td style="padding:5px 10px">Broker</td><td>{status.get('broker', 'schwab')}</td></tr>
    <tr><td style="padding:5px 10px">Connected</td><td>{bool(status.get('connected'))}</td></tr>
    <tr><td style="padding:5px 10px">Cash available</td><td>${cash_available:,.2f}</td></tr>
    <tr><td style="padding:5px 10px">Buying power</td><td>${buying_power:,.2f}</td></tr>
    <tr><td style="padding:5px 10px">Positions</td><td>{status.get('positions_count', 0)}</td></tr>
    <tr><td style="padding:5px 10px">Last synced</td><td>{last_synced}</td></tr>
  </table>
</div>
"""

    @staticmethod
    def _build_market_events_section(daily_brief: dict[str, Any] | None) -> str:
        if not daily_brief:
            return ""
        default_action = str(daily_brief.get("default_action", "hold")).upper()
        events = daily_brief.get("top_events", [])
        suggested_alerts = daily_brief.get("suggested_alerts", [])
        event_rows = ""
        for index, event in enumerate(events, 1):
            impacts = event.get("ticker_impacts", [])
            best_impact = impacts[0] if impacts else {}
            affected = ", ".join(event.get("affected_tickers") or []) or "N/A"
            url = event.get("url", "#")
            title = event.get("title", "")
            title_html = (
                f"<a href='{url}' style='color:#4f8ef7'>{title}</a>"
                if url and url != "#"
                else title
            )
            container_style = (
                "border-left:3px solid #4f8ef7; padding:10px 14px; "
                "margin-bottom:12px; background:#14172a"
            )
            event_rows += f"""
<div style="{container_style}">
  <p style="margin:0 0 4px; color:#8b92b8; font-size:12px">
    #{index} · {event.get('event_type', 'general_news').replace('_', ' ')}
    · {event.get('direction', 'neutral').upper()}
    · Score {event.get('impact_score', 0)}
    · Affects {affected}
  </p>
  <p style="margin:0 0 6px; font-weight:600">{title_html}</p>
  <p style="margin:0; color:#a8b0d0; font-size:13px">
    <b>Action:</b> {best_impact.get('recommended_action', 'monitor').upper()}
    — {best_impact.get('reason', 'No specific action.')}
  </p>
</div>"""
        if not event_rows:
            event_rows = "<p style='color:#8b92b8'>No important portfolio events found.</p>"

        alert_rows = ""
        for alert in suggested_alerts:
            alert_rows += (
                f"<li><b>{alert.get('ticker', '')}</b>: "
                f"{alert.get('condition', 'below')} "
                f"${alert.get('suggested_alert_price', '?')} — "
                f"{alert.get('reason', '')}</li>"
            )
        if not alert_rows:
            alert_rows = "<li>No event-driven alerts suggested.</li>"

        return f"""
<div style="background:#1a1d27; border-radius:12px; padding:20px; margin-bottom:16px">
  <h3 style="margin:0 0 12px">Market Events → Portfolio Impact</h3>
  <p><b>Today's default action:</b> {default_action}</p>
  {event_rows}
  <p style="margin:12px 0 4px"><b>Suggested alerts</b></p>
  <ul style="color:#f59e0b; margin-top:4px">{alert_rows}</ul>
</div>
"""

    @staticmethod
    def _build_action_section(action_plan: dict[str, Any] | None) -> str:
        if not action_plan:
            return ""
        buy_rows = ""
        for row in action_plan.get("buy_plan", []):
            buy_rows += (
                f"<tr><td style='padding:6px 12px'><b>{row.get('ticker', '')}</b></td>"
                f"<td style='padding:6px 12px'>${row.get('amount', 0):,.2f}</td>"
                f"<td style='padding:6px 12px'>{row.get('estimated_shares') or '—'}</td></tr>"
            )
        risk_rows = "".join(
            f"<li>{risk}</li>" for risk in action_plan.get("risk_flags", [])
        )
        if not buy_rows:
            buy_rows = (
                "<tr><td colspan='3' style='padding:6px 12px; color:#8b92b8'>"
                "No new buy plan today.</td></tr>"
            )
        if not risk_rows:
            risk_rows = "<li>No major risk flags from the allocation engine.</li>"
        return f"""
<div style="background:#1a1d27; border-radius:12px; padding:20px; margin-bottom:16px">
  <h3 style="margin:0 0 12px">Daily Action Plan</h3>
  <p style="color:#e8eaf6">{action_plan.get('recommendation', 'No action generated.')}</p>
  <table style="width:100%; border-collapse:collapse">
    <tr style="color:#8b92b8; font-size:12px">
      <th style="text-align:left; padding:4px 12px">Ticker</th>
      <th style="text-align:left; padding:4px 12px">Amount</th>
      <th style="text-align:left; padding:4px 12px">Shares</th>
    </tr>
    {buy_rows}
  </table>
  <ul style="color:#f59e0b; margin-top:12px">{risk_rows}</ul>
</div>
"""

    # ── Monthly report ─────────────────────────────────────────────────────────

    def send_monthly_report(
        self,
        portfolio_summary: dict[str, Any],
        goal_tracker: dict[str, Any] | None = None,
        realized_pnl: dict[str, Any] | None = None,
        dividend_summary: dict[str, Any] | None = None,
        performance: dict[str, Any] | None = None,
        benchmark: dict[str, Any] | None = None,
        month: str | None = None,
    ) -> dict[str, Any]:
        """Send a richer monthly summary on the 1st of each month."""
        if not self.is_configured():
            return {
                "sent": False,
                "reason": (
                    "Email not configured. Set DIGEST_EMAIL_TO, DIGEST_SMTP_USER, "
                    "DIGEST_SMTP_PASS in your .env file."
                ),
            }
        month_label = month or datetime.now(timezone.utc).strftime("%Y-%m")
        subject, html_body = self._build_monthly_email(
            portfolio_summary, goal_tracker, realized_pnl,
            dividend_summary, performance, benchmark, month_label,
        )
        try:
            self._send(subject, html_body)
            return {"sent": True, "to": self.to_addr, "subject": subject}
        except Exception as exc:
            return {"sent": False, "error": str(exc)}

    def _build_monthly_email(
        self,
        summary: dict[str, Any],
        goal: dict[str, Any] | None,
        realized: dict[str, Any] | None,
        dividends: dict[str, Any] | None,
        performance: dict[str, Any] | None,
        benchmark: dict[str, Any] | None,
        month: str,
    ) -> tuple[str, str]:
        total_value = summary.get("total_value", 0)
        total_pnl = summary.get("total_pnl", 0)
        pnl_pct = summary.get("total_pnl_pct", 0)
        pnl_color = "#22c55e" if total_pnl >= 0 else "#ef4444"
        pnl_sign = "+" if total_pnl >= 0 else ""

        subject = f"[MYPEICE] Monthly Report {month} — ${total_value:,.0f}"

        # Positions table
        rows_html = ""
        for pos in summary.get("positions", []):
            t = pos.get("ticker", "")
            val = pos.get("current_value", 0)
            pnl = pos.get("unrealized_pnl", 0)
            pct = pos.get("pnl_pct", 0)
            c = "#22c55e" if pnl >= 0 else "#ef4444"
            s = "+" if pnl >= 0 else ""
            rows_html += (
                f"<tr><td style='padding:6px 12px'><b>{t}</b></td>"
                f"<td style='padding:6px 12px'>${val:,.0f}</td>"
                f"<td style='padding:6px 12px; color:{c}'>{s}${pnl:,.0f} ({s}{pct:.2f}%)</td></tr>"
            )

        # Performance vs snapshots
        perf_html = ""
        if performance:
            one_m = performance.get("1_month_return_pct")
            three_m = performance.get("3_month_return_pct")
            inception = performance.get("inception_return_pct")
            perf_html = (
                "<p>"
                + (f"1-month: <b>{one_m:+.2f}%</b> &nbsp;" if one_m is not None else "")
                + (f"3-month: <b>{three_m:+.2f}%</b> &nbsp;" if three_m is not None else "")
                + (f"Since inception: <b>{inception:+.2f}%</b>" if inception is not None else "")
                + "</p>"
            )

        # Realized P&L
        realized_html = "<p style='color:#8b92b8'>No realized trades this year.</p>"
        if realized and realized.get("realized_trades"):
            net = realized.get("net_realized_pnl", 0)
            c = "#22c55e" if net >= 0 else "#ef4444"
            realized_html = (
                f"<p>Year-to-date realized P&L: "
                f"<b style='color:{c}'>${net:,.2f}</b></p>"
                f"<p style='color:#8b92b8'>{realized.get('note', '')}</p>"
            )

        # Dividends
        div_html = ""
        if dividends and dividends.get("gross_dividends", 0) > 0:
            div_html = (
                f"<p>YTD dividends: <b>${dividends['gross_dividends']:,.2f}</b> gross · "
                f"<b>${dividends['estimated_withheld']:,.2f}</b> withheld (10% China treaty) · "
                f"<b>${dividends['net_dividends']:,.2f}</b> net</p>"
            )

        # Goal tracker
        goal_html = ""
        if goal:
            status = "✅ On track" if goal.get("on_track") else "⚠️ Behind target"
            req_ret = goal.get("required_annual_return_pct", 0)
            goal_html = (
                f"<p>{status} — Projected "
                f"<b>${goal.get('projected_final_value', 0):,.0f}</b> "
                f"vs target <b>${goal.get('target_value', 200000):,.0f}</b> in "
                f"{goal.get('years_remaining', 10)} years.</p>"
                f"<p>Required annual return: <b>{req_ret:.2f}%</b></p>"
            )

        # Benchmark section
        bm_rows_html = ""
        bm_verdict = ""
        bm_ticker = "QQQ"
        if benchmark and not benchmark.get("error"):
            bm_ticker = benchmark.get("benchmark", "QQQ")
            bm_verdict = benchmark.get("verdict", "")
            for p in benchmark.get("periods", []):
                port_r = p.get("portfolio_return_pct")
                bm_r = p.get("benchmark_return_pct")
                alpha = p.get("alpha_pct")
                alpha_color = "#22c55e" if (alpha or 0) >= 0 else "#ef4444"
                alpha_str = f"{alpha:+.2f}%" if alpha is not None else "—"
                bm_rows_html += (
                    f"<tr>"
                    f"<td style='padding:5px 10px'>{p['period']}</td>"
                    f"<td style='padding:5px 10px'>"
                    f"{'—' if port_r is None else f'{port_r:+.2f}%'}</td>"
                    f"<td style='padding:5px 10px'>"
                    f"{'—' if bm_r is None else f'{bm_r:+.2f}%'}</td>"
                    f"<td style='padding:5px 10px; color:{alpha_color}'>{alpha_str}</td>"
                    f"</tr>"
                )

        bm_section = ""
        if bm_rows_html:
            bm_section = f"""
<div style="background:#1a1d27; border-radius:12px; padding:20px; margin-bottom:16px">
  <h3 style="margin:0 0 8px">vs {bm_ticker} Benchmark</h3>
  <p style="color:#8b92b8; margin:0 0 12px">{bm_verdict}</p>
  <table style="width:100%; border-collapse:collapse">
    <tr style="color:#8b92b8; font-size:12px">
      <th style="text-align:left; padding:4px 10px">Period</th>
      <th style="text-align:left; padding:4px 10px">Portfolio</th>
      <th style="text-align:left; padding:4px 10px">{bm_ticker}</th>
      <th style="text-align:left; padding:4px 10px">Alpha</th>
    </tr>
    {bm_rows_html}
  </table>
</div>"""

        html_body = f"""
<html><body style="font-family:sans-serif; background:#0f1117; color:#e8eaf6; padding:24px">
<h2 style="color:#4f8ef7">📊 MYPEICE Monthly Report — {month}</h2>

<div style="background:#1a1d27; border-radius:12px; padding:20px; margin-bottom:16px">
  <h3 style="margin:0 0 8px">Portfolio Value</h3>
  <p style="font-size:28px; font-weight:700; margin:0">
    ${total_value:,.2f}
    <span style="font-size:18px; color:{pnl_color}">
      {pnl_sign}${total_pnl:,.2f} ({pnl_sign}{pnl_pct:.2f}%) all-time unrealized
    </span>
  </p>
  {perf_html}
</div>

<div style="background:#1a1d27; border-radius:12px; padding:20px; margin-bottom:16px">
  <h3 style="margin:0 0 12px">Positions</h3>
  <table style="width:100%; border-collapse:collapse">
    <tr style="color:#8b92b8; font-size:12px">
      <th style="text-align:left; padding:4px 12px">Ticker</th>
      <th style="text-align:left; padding:4px 12px">Value</th>
      <th style="text-align:left; padding:4px 12px">Unrealized P&L</th>
    </tr>
    {rows_html}
  </table>
</div>

{bm_section}

<div style="background:#1a1d27; border-radius:12px; padding:20px; margin-bottom:16px">
  <h3 style="margin:0 0 12px">Realized P&L (YTD)</h3>
  {realized_html}
  {div_html}
</div>

<div style="background:#1a1d27; border-radius:12px; padding:20px; margin-bottom:16px">
  <h3 style="margin:0 0 12px">Goal Tracker — $200,000 in 10 years</h3>
  {goal_html}
</div>

<p style="color:#8b92b8; font-size:11px; margin-top:24px">
  MYPEICE · Not financial advice · NRA tax status (F-1 visa)
</p>
</body></html>
"""
        return subject, html_body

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
