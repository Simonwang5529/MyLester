const refreshButton = document.getElementById("refresh-button");
const runShadowButton = document.getElementById("run-shadow-button");
const updatedChip = document.getElementById("updated-chip");
const brokerSyncChip = document.getElementById("broker-sync-chip");
const autoRefreshChip = document.getElementById("auto-refresh-chip");
const shadowLedgerToggle = document.getElementById("shadow-ledger-toggle");
const liveViewButtons = document.querySelectorAll("[data-live-view]");
const AUTO_REFRESH_MS = 900000;
const QUOTE_REFRESH_MS = 60000;
const RESEARCH_EVIDENCE_FRESHNESS_DAYS = 7;
const DEFAULT_RESEARCH_EVIDENCE_TICKERS = ["MU", "CRDO", "MRVL", "WDC", "TER", "NVDA", "AMD", "AVGO", "ARM", "SMCI"];
let nextRefreshAt = Date.now() + AUTO_REFRESH_MS;
let nextQuoteRefreshAt = Date.now() + QUOTE_REFRESH_MS;
let shadowRunInFlight = false;
let lastShadowReport = null;
let selectedResearchEvidenceTicker = null;
const DECISION_SUPPORT_ROLE = "hold_primary_defensive";
const DECISION_SUPPORT_ROLE_LABEL = "Hold Primary Defensive";

refreshButton.addEventListener("click", () => loadDashboard(true));
if (runShadowButton) {
  runShadowButton.addEventListener("click", runShadow);
}
if (shadowLedgerToggle) {
  shadowLedgerToggle.addEventListener("click", toggleShadowLedger);
}
liveViewButtons.forEach((button) => {
  if (!button.id) {
    button.setAttribute("tabindex", "-1");
  }
  button.addEventListener("click", () => showLiveView(button.dataset.liveView || "premarket"));
  button.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft" && event.key !== "Home" && event.key !== "End" && event.key !== "Enter" && event.key !== " ") {
      return;
    }
    const buttons = Array.from(liveViewButtons);
    const index = buttons.indexOf(button);
    if (index === -1) return;

    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      showLiveView(button.dataset.liveView || "premarket");
      return;
    }

    event.preventDefault();
    let nextIndex = index;
    if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = buttons.length - 1;
    } else if (event.key === "ArrowRight") {
      nextIndex = (index + 1) % buttons.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (index - 1 + buttons.length) % buttons.length;
    }
    const nextButton = buttons[nextIndex];
    nextButton.focus();
    showLiveView(nextButton.dataset.liveView || "premarket");
  });
});
loadDashboard(false);
setInterval(() => loadDashboard(false), AUTO_REFRESH_MS);
setInterval(refreshQuoteCache, QUOTE_REFRESH_MS);
setInterval(updateAutoRefreshChip, 1000);
// The paper lane's book moves during the session — it fills at the open and
// stops out against live quotes on a 15-minute cadence. A tab left open on it
// must not sit on a frozen morning snapshot. Only polls while it is the
// visible tab; the payload is a local JSON read.
setInterval(() => {
  const page = document.getElementById("page-sip_paper");
  if (page && !page.classList.contains("hidden")) loadSipPaperLane();
}, QUOTE_REFRESH_MS);

function formatDateTimeCompact(value) {
  if (!value) return "--";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value);
  return parsed.toLocaleString([], {
    month: "numeric",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function regimeRead(regime) {
  const value = String(regime || "").trim().toLowerCase().replaceAll("_", " ");
  if (!value || value === "unknown") return "market-regime feed is unavailable; use hold-primary-defensive until refreshed";
  if (value === "risk on") return "market regime is risk-on";
  if (value === "risk off") return "market regime is risk-off";
  return `market regime is ${value}`;
}

function lesterRuntimeRegime(report) {
  const v2 = report?.risk_off_regime_v2_shadow || {};
  const v1 = report?.risk_off_regime || {};
  const state = String(v2.state || "").trim();
  const shortState = String(v2.qqq_short_term_risk_state || v1.short_term_risk_state || "").trim();
  const action = String(v2.action || v1.action || "").trim();
  const reasons = Array.isArray(v2.qqq_short_term_reasons)
    ? v2.qqq_short_term_reasons
    : Array.isArray(v1.short_term_reasons)
      ? v1.short_term_reasons
      : [];
  if (state || shortState || action) {
    return {
      regime: state.replaceAll("_", " ") || (v1.risk_off ? "RISK OFF" : "RISK ON"),
      shortState: shortState.replaceAll("_", " "),
      action: action.replaceAll("_", " "),
      reasons: reasons.map((reason) => String(reason || "").replaceAll("_", " ")).filter(Boolean),
      source: String(v2.primary_signal || v1.source || "").trim(),
    };
  }
  return null;
}

function lesterRegimeRead(report, fallbackRegime) {
  const runtime = lesterRuntimeRegime(report);
  if (!runtime) return regimeRead(fallbackRegime);
  const shortStateLabel = runtime.shortState.toLowerCase() === "risk warning short"
    ? "short-term warning"
    : runtime.shortState.toLowerCase();
  const warning = runtime.shortState && runtime.shortState !== "RISK ON"
    ? ` with ${shortStateLabel}`
    : "";
  const reason = runtime.reasons.length ? ` (${runtime.reasons.slice(0, 2).join(", ")})` : "";
  return `Lester runtime regime is ${runtime.regime.toLowerCase()}${warning}${reason}`;
}

function parallelLaneOpsRead(report) {
  const payload = report?.parallel_selector_accounts || {};
  const accounts = Array.isArray(payload.accounts) ? payload.accounts : [];
  const byLane = payload.selector_accounts && typeof payload.selector_accounts === "object" ? payload.selector_accounts : {};
  const reads = accounts.map((account) => {
    const lane = String(account?.lane || "").trim();
    if (!lane) return null;
    const daily = byLane[lane]?.daily_report || byLane[lane] || {};
    const opened = Number(daily.paper_trades_opened || 0);
    const notifications = Array.isArray(daily.trade_email_notifications) ? daily.trade_email_notifications : [];
    const sent = notifications.filter((row) => row?.sent).length;
    const label = account.label || lane;
    return `${label}: ${opened} paper open${opened === 1 ? "" : "s"}, ${notifications.length} email notice${notifications.length === 1 ? "" : "s"} tracked${notifications.length ? ` (${sent} sent)` : ""}`;
  }).filter(Boolean);
  if (!reads.length) {
    return "Parallel v0/v1 paper lanes have not produced a report yet.";
  }
  return `Parallel paper lanes: ${reads.join("; ")}. Broker mutation is false; this creates paper-trade ledger rows only.`;
}

function renderParallelSelectorAccounts(report) {
  renderParallelSelectorAccountsInto(report, {
    containerId: "parallel-selector-accounts",
    statusId: "selector-accounts-status",
    noteId: "selector-accounts-note",
  });
}

function renderParallelSelectorAccountsInto(report, target) {
  const container = document.getElementById(target.containerId);
  const statusEl = document.getElementById(target.statusId);
  const noteEl = document.getElementById(target.noteId);
  if (!container) return;
  const payload = report?.parallel_selector_accounts || {};
  if (!payload || payload.available === false) {
    if (statusEl) statusEl.textContent = "Not ready";
    if (noteEl) noteEl.textContent = "Parallel selector report is not ready.";
    container.innerHTML = emptyState(payload.message || "Parallel selector report not generated yet.");
    return;
  }

  const lanes = normalizeParallelSelectorLanes(payload);
  const lanePayloads = payload.selector_accounts && typeof payload.selector_accounts === "object" ? payload.selector_accounts : {};
  if (!lanes.length) {
    if (statusEl) statusEl.textContent = "Report empty";
    if (noteEl) noteEl.textContent = "Parallel lane metadata is missing.";
    container.innerHTML = emptyState("No selector-account rows found in the report.");
    return;
  }
  if (statusEl) statusEl.textContent = target.statusLabel || payload.completion_verdict || "Ready";
  if (noteEl) noteEl.textContent = `${payload.contract || "phase13 parallel selector accounts"} · ${payload.output_dir || "no output directory"}`;

  const cards = lanes.map((lane) => renderParallelSelectorAccountCard(
    lane,
    lanePayloads[lane.lane] || {}
  ));
  container.innerHTML = cards.join("");
}

function normalizeParallelSelectorLanes(payload) {
  const defs = Array.isArray(payload.accounts) ? payload.accounts : [];
  const out = defs.map(normalizeParallelLane).filter(Boolean);
  if (out.length) {
    out.sort((left, right) => {
      const order = ["lester_v0", "lester_v1"];
      const leftIndex = order.indexOf(left.lane);
      const rightIndex = order.indexOf(right.lane);
      if (leftIndex >= 0 || rightIndex >= 0) {
        if (leftIndex < 0) return 1;
        if (rightIndex < 0) return -1;
        return leftIndex - rightIndex;
      }
      return left.lane.localeCompare(right.lane);
    });
    return out;
  }

  const fallback = [];
  const payloadByLane = payload.selector_accounts || {};
  if (payloadByLane && typeof payloadByLane === "object") {
    Object.keys(payloadByLane).forEach((lane) => {
      if (!lane || typeof lane !== "string") return;
      fallback.push({
        lane,
        label: lane,
        selector: payloadByLane[lane]?.paper_account_selector || payloadByLane[lane]?.paper_account_selector_name,
      });
    });
  }
  return fallback;
}

function normalizeParallelLane(raw) {
  if (!raw || typeof raw !== "object") return null;
  const lane = String(raw.lane || raw.paper_account_lane || raw.id || "").trim();
  if (!lane) return null;
  return {
    lane,
    label: String(raw.label || raw.paper_account_label || lane || "Account"),
    selector: String(raw.selector || raw.paper_account_selector || "").trim() || "unknown",
    account_start_date: raw.account_start_date || raw.paper_account_start_date || raw.start_date || "",
    account_start_at: raw.account_start_at || raw.paper_account_start_at || "",
    baseline_source: raw.baseline_source || raw.paper_account_baseline_source || raw.source || "",
  };
}

function renderParallelSelectorAccountCard(def, accountPayload) {
  const payload = normalizeParallelSelectorAccountPayload(def, accountPayload || {});
  const tone = selectorAccountTone(payload);
  const accountStartAt = payload.accountStartAt ? formatDateTimeCompact(payload.accountStartAt) : "";
  const blockedReasonHtml = renderParallelSelectorAccountBlockedReasons(payload.blockedReasons);
  const auditHtml = renderParallelSelectorAccountRows("Latest audit decisions", payload.auditRows, formatParallelSelectorAuditRow);
  const positionHtml = renderParallelSelectorAccountRows("Latest shadow positions", payload.latestShadowPositions, formatParallelSelectorPositionRow);
  const tradeHtml = renderParallelSelectorAccountRows("Latest paper trades", payload.latestShadowPaperTrades, formatParallelSelectorPaperTradeRow);
  const notificationHtml = renderParallelSelectorAccountRows("Trade email notifications", payload.tradeEmailNotifications, formatParallelSelectorEmailNotificationRow);

  return `
    <article class="selector-account-card">
      <div class="selector-account-head">
        <div>
          <h4>${escapeHtml(payload.label)} · ${escapeHtml(payload.lane)}</h4>
          <div class="selector-account-subline">
            <span>Selector ${escapeHtml(payload.selector)} · Start ${escapeHtml(payload.accountStartDate || "--")}</span>
            ${accountStartAt ? `<span>Open-at ${escapeHtml(accountStartAt)}</span>` : ""}
            <code>${escapeHtml(payload.baselineSource || "--")}</code>
          </div>
        </div>
        <span class="selector-account-verdict ${tone}">${escapeHtml(payload.dailyVerdict)}</span>
      </div>
      <div class="selector-account-meta">
        <span class="selector-account-primary-metric">Ledger opened: ${escapeHtml(payload.positionEpisodesOpened)}</span>
        <span class="selector-account-primary-metric">Ledger closed: ${escapeHtml(payload.positionEpisodesClosed)}</span>
        <span class="selector-account-primary-metric">Still open: ${escapeHtml(payload.positionEpisodesOpen)}</span>
        <span class="selector-account-primary-metric ${pnlToneClass(payload.paperPnl)}">Ledger P&L: ${escapeHtml(payload.paperPnl)}</span>
      </div>
      <div class="selector-account-meta selector-account-pnl-detail">
        <span>This run events: ${escapeHtml(payload.paperTradesOpenedThisRun)} opened · ${escapeHtml(payload.paperTradesClosedThisRun)} closed</span>
        <span>Ledger fills: ${escapeHtml(payload.cumulativeBuys)} buy · ${escapeHtml(payload.cumulativeClosed)} sell</span>
        <span>Buy notional: ${escapeHtml(payload.cumulativeBuyNotional)}</span>
      </div>
      <div class="selector-account-meta selector-account-pnl-detail">
        <span>Invested: ${escapeHtml(payload.invested)}</span>
        <span class="${pnlToneClass(payload.unrealizedPnl)}">Unreal: ${escapeHtml(payload.unrealizedPnl)}</span>
        <span class="${pnlToneClass(payload.realizedPnl)}">Realized: ${escapeHtml(payload.realizedPnl)}</span>
      </div>
      <div class="selector-account-meta">
        <span>Daily verdict: ${escapeHtml(payload.dailyVerdict)}</span>
        <span>Run id: ${escapeHtml(payload.runId || "--")}</span>
      </div>
      <div class="selector-account-meta selector-account-pnl-detail">
        <span class="${flagToneClass(payload.brokerRoutingAllowed, false)}">Broker route: ${escapeHtml(payload.brokerRoutingAllowed ? "allowed" : "disabled")}</span>
        <span class="${flagToneClass(payload.paperTradesAllowed, true)}">Paper trades: ${escapeHtml(payload.paperTradesAllowed ? "allowed" : "disabled")}</span>
        <span class="${flagToneClass(payload.realMutationAllowed, false)}">Real account mutation: ${escapeHtml(payload.realMutationAllowed ? "allowed" : "disabled")}</span>
      </div>
      <div class="selector-account-section">
        <div class="selector-account-section-title">Primary blocker distribution</div>
        <div class="selector-chip-grid">
          ${blockedReasonHtml}
        </div>
      </div>
      ${auditHtml}
      ${positionHtml}
      ${tradeHtml}
      ${notificationHtml}
    </article>
  `;
}

function normalizeParallelSelectorAccountPayload(def, payload) {
  const normalized = payload?.daily_report && typeof payload.daily_report === "object"
    ? payload.daily_report
    : (payload || {});
  const summary = normalized.paper_trading_summary || {};
  const positions = normalizeParallelSelectorRows(normalized.shadow_positions);
  const paperTrades = normalizeParallelSelectorRows(normalized.shadow_paper_trades)
    .concat(normalizeParallelSelectorRows(normalized.recent_paper_trades));
  const auditRows = normalizeParallelSelectorRows(normalized.audit_rows);
  const blockerSummary = normalized.blocker_summary && typeof normalized.blocker_summary === "object" ? normalized.blocker_summary : {};
  const executionPermissions = normalized.execution_permissions && typeof normalized.execution_permissions === "object" ? normalized.execution_permissions : {};
  const buyPaperTrades = paperTrades.filter((row) => String(row?.side || row?.action || "").toUpperCase() === "BUY").length;
  const sellPaperTrades = paperTrades.filter((row) => String(row?.side || row?.action || "").toUpperCase() === "SELL").length;
  const dailyVerdict = String(normalized.daily_verdict || normalized.daily_verdict_note || "RUNNING");
  const blockedReasons = blockerSummary.primary_blocker_counts || (Array.isArray(normalized.blocked_reasons) ? normalized.blocked_reasons : (normalized.blocked_reasons || {}));
  const notifications = Array.isArray(normalized.trade_email_notifications) ? normalized.trade_email_notifications : (
    Array.isArray(normalized.trade_email_notification_results) ? normalized.trade_email_notification_results : []
  );
  const paperTradesOpenedThisRun = Number(normalized.paper_trades_opened ?? 0);
  const paperTradesClosedThisRun = Number(normalized.paper_trades_closed ?? 0);
  const cumulativeBuys = Number(summary.buy_trade_count ?? summary.paper_trades_opened ?? summary.paper_trades_open_count ?? buyPaperTrades ?? normalized.paper_trades_opened ?? 0);
  const cumulativeClosed = Number(summary.closed_trade_count ?? summary.paper_trades_closed ?? summary.paper_trades_closed_count ?? sellPaperTrades ?? normalized.paper_trades_closed ?? 0);
  const openPositions = Number(
    normalized.open_positions
      ?? summary.open_positions
      ?? positions.length
      ?? 0
  );
  const positionEpisodesOpen = Number(summary.position_episode_open_count ?? openPositions);
  const positionEpisodesOpened = Number(summary.position_episode_opened_count ?? (positionEpisodesOpen + Number(summary.position_episode_closed_count ?? 0)));
  const positionEpisodesClosed = Number(summary.position_episode_closed_count ?? 0);
  const paperPnl = summary.total_pnl ?? normalized.paper_pnl ?? 0;

  return {
    lane: def.lane,
    label: def.label,
    selector: def.selector,
    accountStartDate: def.account_start_date,
    accountStartAt: def.account_start_at,
    baselineSource: def.baseline_source,
    dailyVerdict,
    runId: normalized.run_id || normalized.runId || normalized.daily_report_run_id || "--",
    blockedReasons,
    auditRows,
    latestShadowPositions: positions,
    latestShadowPaperTrades: paperTrades.filter(Boolean),
    tradeEmailNotifications: notifications.filter(Boolean),
    paperTradesOpenedThisRun: formatValue(paperTradesOpenedThisRun),
    paperTradesClosedThisRun: formatValue(paperTradesClosedThisRun),
    cumulativeBuys: formatValue(cumulativeBuys),
    cumulativeClosed: formatValue(cumulativeClosed),
    cumulativeBuyNotional: formatMoney(summary.cumulative_buy_notional ?? 0),
    openPositions: formatValue(openPositions),
    positionEpisodesOpened: formatValue(positionEpisodesOpened),
    positionEpisodesClosed: formatValue(positionEpisodesClosed),
    positionEpisodesOpen: formatValue(positionEpisodesOpen),
    paperPnl: formatSignedMoney(paperPnl),
    invested: formatMoney(summary.open_cost_basis ?? 0),
    unrealizedPnl: formatSignedMoney(summary.unrealized_pnl ?? 0),
    realizedPnl: formatSignedMoney(summary.realized_pnl ?? 0),
    brokerRoutingAllowed: executionPermissions.allow_broker_order_routing === true,
    paperTradesAllowed: executionPermissions.allow_paper_trade_creation !== false,
    realMutationAllowed: executionPermissions.allow_real_account_mutation === true,
  };
}

function normalizeParallelSelectorRows(value) {
  if (!value) return [];
  if (Array.isArray(value)) return value;
  if (typeof value === "object") return Object.values(value);
  return [];
}

function selectorAccountTone(payload) {
  const verdict = String(payload?.dailyVerdict || "").toLowerCase();
  if (verdict.includes("block") || verdict.includes("error") || verdict.includes("waiting") || verdict.includes("warning")) return "warning";
  if (verdict.includes("ready") || verdict.includes("enabled") || verdict.includes("running") || verdict.includes("ok")) return "good";
  return "";
}

function renderParallelSelectorAccountRows(title, rows, formatter) {
  if (!Array.isArray(rows) || !rows.length) {
    return `
      <div class="selector-account-section">
        <div class="selector-account-section-title">${escapeHtml(title)}</div>
        <div class="selector-account-empty">No rows in this slice.</div>
      </div>
    `;
  }
  return `
    <div class="selector-account-section">
      <div class="selector-account-section-title">${escapeHtml(title)}</div>
      <div class="selector-mini-list">
        ${(rows || []).slice(0, 4).map(formatter).join("")}
      </div>
    </div>
  `;
}

function renderParallelSelectorAccountBlockedReasons(reasons) {
  if (!reasons) return `<div class="selector-account-empty">No blocker rows yet.</div>`;
  if (Array.isArray(reasons)) {
    if (!reasons.length) return `<div class="selector-account-empty">No blockers in current snapshot.</div>`;
    return reasons.map((reason) => `<span class="selector-chip">${escapeHtml(String(reason))}</span>`).join("");
  }
  const items = Object.entries(reasons)
    .map(([key, value]) => ({ key, value: Number(value) || 0 }))
    .sort((left, right) => right.value - left.value || right.key.localeCompare(left.key));
  if (!items.length) return `<div class="selector-account-empty">No blockers in current snapshot.</div>`;
  return items.slice(0, 10).map((item) => `<span class="selector-chip">${escapeHtml(item.key)} ${formatValue(item.value)}</span>`).join("");
}

function formatParallelSelectorPositionRow(row) {
  const pnl = row?.pnl_pct != null ? formatSignedPercent(row.pnl_pct) : "--";
  return `
    <div class="row-item">
      <div>
        <div class="ticker">${escapeHtml(row.ticker || "--")}</div>
        <div class="row-meta">${escapeHtml([
          row.entry_price != null ? `entry ${formatValue(row.entry_price)}` : null,
          row.quantity != null ? `${formatValue(row.quantity)} sh` : null,
          row.current_mark != null ? `mark ${formatValue(row.current_mark)}` : null,
          row.days_held != null ? `${row.days_held}d held` : null,
          pnl,
        ].filter(Boolean).join(" · "))}</div>
      </div>
    </div>
  `;
}

function formatParallelSelectorPaperTradeRow(row) {
  return `
    <div class="row-item">
      <div>
        <div class="ticker">${escapeHtml(`${row.side || "BUY"} ${row.ticker || "--"}`)}</div>
        <div class="row-meta">${escapeHtml([
          row.simulated_fill_price != null ? `fill ${formatMoney(row.simulated_fill_price)}` : null,
          row.fill_price_source != null ? `source ${row.fill_price_source}` : null,
          row.timestamp || row.created_at || row.filled_at ? formatTime(row.timestamp || row.created_at || row.filled_at) : null,
          row.execution_tier || row.execution_class || row.blocked_reason,
        ].filter(Boolean).join(" · "))}</div>
      </div>
    </div>
  `;
}

function formatParallelSelectorAuditRow(row) {
  const stack = Array.isArray(row?.blocker_stack) ? row.blocker_stack : [];
  const topStack = stack.slice(0, 2).map((blocker) => {
    const stage = blocker?.stage ? `${blocker.stage}:` : "";
    return `${stage}${blocker?.reason || "unknown"}`;
  }).join(" · ");
  return `
    <div class="row-item">
      <div>
        <div class="ticker">${escapeHtml(`${row?.ticker || "--"} · ${row?.audit_action_type || "--"} → ${row?.audit_final_action || "--"}`)}</div>
        <div class="row-meta">${escapeHtml([
          row?.primary_blocker ? `primary ${row.primary_blocker}` : "no primary blocker",
          row?.paper_trade_created ? "paper trade created" : "no paper trade",
          row?.broker_order_routed ? "broker routed" : "broker not routed",
          row?.start_gate_status ? `start ${row.start_gate_status}` : null,
          topStack || null,
        ].filter(Boolean).join(" · "))}</div>
      </div>
    </div>
  `;
}

function formatParallelSelectorEmailNotificationRow(row) {
  const status = row?.sent ? "sent" : "pending";
  const reason = row?.reason || row?.error;
  return `
    <div class="row-item">
      <div>
        <div class="ticker">${escapeHtml(`${row?.side || "BUY"} ${row?.ticker || "--"}`)}</div>
        <div class="row-meta">${escapeHtml([
          `to ${row?.to || row?.recipient || "--"}`,
          row?.sent ? "notification sent" : `not sent · ${reason || "unknown"}`,
          row?.subject || null,
        ].filter(Boolean).join(" · "))}</div>
      </div>
      <span class="action-tag ${status === "sent" ? "gain-tag" : "warning"}">${escapeHtml(status)}</span>
    </div>
  `;
}

async function loadMarketContext() {
  const root = document.getElementById("market-context-root");
  if (!root) return;
  const pill = document.getElementById("market-context-status");
  try {
    const page = await fetchJson("/dashboard-v2/artifacts/market_context");
    const states = page.rotation_states || [];
    const narrative = page.narrative || { narrative: "no clear narrative", confidence: "none" };
    const breadth = page.breadth || {};
    const topState = states[0] || { state: "no_rotation" };

    if (pill) pill.textContent = `${topState.state} · ${narrative.confidence} confidence`;

    root.innerHTML = `
      <p class="section-note">Market Context Engine is observation-only. It never adjusts score, gate, confidence, or selector behavior.</p>

      <section class="quiet-panel">
        <div class="panel-title-row">
          <h3>Rotation States</h3>
          <span class="section-note">${escapeHtml(page.generated_at || "--")}</span>
        </div>
        <section class="decision-summary-grid">
          ${states.length
            ? states.map(renderMarketContextStateCard).join("")
            : decisionCard("no_rotation", "0", "No quadrant fired today.", "neutral")}
        </section>
        <div class="data-table-wrap">${renderMarketContextEvidenceTable(states)}</div>
      </section>

      <section class="quiet-panel">
        <div class="panel-title-row">
          <h3>Narrative</h3>
          <span class="section-note">confidence: ${escapeHtml(narrative.confidence)}</span>
        </div>
        <p class="section-note">${escapeHtml(narrative.narrative)}</p>
      </section>

      <section class="quiet-panel">
        <div class="panel-title-row">
          <h3>Breadth</h3>
        </div>
        <section class="decision-summary-grid">
          ${decisionCard("Above 5D MA", formatPct(breadth.above_5d_ma_pct), "tracked universe", "neutral")}
          ${decisionCard("Above 20D MA", formatPct(breadth.above_20d_ma_pct), "tracked universe", "neutral")}
        </section>
      </section>`;
  } catch (e) {
    if (pill) pill.textContent = "Unavailable";
    root.innerHTML = "<div style='color:#6f8a78;padding:12px'>Market Context artifact unavailable.</div>";
  }
}
window.loadMarketContext = loadMarketContext;

async function loadResearchAudit() {
  const root = document.getElementById("research-audit-root");
  if (!root) return;
  const pill = document.getElementById("research-audit-status");
  try {
    const [page, health] = await Promise.all([
      fetchJson("/dashboard-v2/artifacts/research_audit"),
      fetchJson("/dashboard-v2/artifacts/system_health"),
    ]);
    const july = page.july_recovery_evidence || {};
    const diag = july.entry_quality_diagnosis || {};
    const cool = july.cooldown_counterfactual || {};
    const dedupe = july.exit_dedupe_data_quality || {};
    const breadth = health.risk_off_v2_pool_breadth || {};

    if (pill) pill.textContent = `diagnosis: ${diag.route || "--"} · cooldown: ${cool.verdict || "--"}`;

    const evidenceCounts = diag.evidence_counts
      ? Object.entries(diag.evidence_counts).map(([k, v]) => `${k}=${v}`).join(" · ")
      : "--";
    const cfRow = (label, m) => m && Object.keys(m).length
      ? `<tr><td>${escapeHtml(label)}</td><td>${escapeHtml(String(m.portfolio_total_return ?? "--"))}</td><td>${escapeHtml(String(m.portfolio_max_drawdown ?? "--"))}</td><td>${escapeHtml(String(m.dollar_profit_factor ?? "--"))}</td></tr>`
      : "";
    const breadth200 = typeof breadth.pool_above_200dma_pct === "number"
      ? formatPct(breadth.pool_above_200dma_pct * 100)
      : "PENDING";
    const breadth50 = typeof breadth.pool_above_50dma_pct === "number"
      ? formatPct(breadth.pool_above_50dma_pct * 100)
      : "PENDING";
    const cov = breadth.pool_breadth_coverage || {};
    const covLabel = cov.ma200 ? `coverage ${cov.ma200.evaluated}/${cov.ma200.total}` : "awaiting next scheduled run";

    root.innerHTML = `
      <p class="section-note">${escapeHtml(july.explanation || "Research audit evidence is observation-only. It never adjusts score, gate, confidence, or selector behavior.")}</p>

      <section class="quiet-panel">
        <div class="panel-title-row">
          <h3>July Entry-Quality Diagnosis (live ledger)</h3>
          <span class="section-note">${escapeHtml(`${(diag.window || {}).start_day || "--"} → ${(diag.window || {}).end_day || "--"}`)}</span>
        </div>
        <section class="decision-summary-grid">
          ${decisionCard("route", diag.route || "--", `pre-registered router; challengers authorized: ${(diag.authorized_challengers || []).join(", ") || "none"}`, diag.route === "inconclusive" ? "neutral" : "warning")}
          ${decisionCard("clean losing entries", String(diag.clean_loss_count ?? "--"), evidenceCounts, "neutral")}
        </section>
        <p class="section-note">source: ${escapeHtml(diag.source || "--")}</p>
      </section>

      <section class="quiet-panel">
        <div class="panel-title-row">
          <h3>Post-Stop Cooldown Counterfactual</h3>
          <span class="action-tag ${String(cool.verdict || "").includes("FAIL") ? "warning" : "gain-tag"}">${escapeHtml(cool.verdict || "--")}</span>
        </div>
        <div class="data-table-wrap">
          <table class="data-table">
            <thead><tr><th>arm</th><th>total return</th><th>max DD</th><th>dollar PF</th></tr></thead>
            <tbody>
              ${cfRow("baseline", cool.baseline)}
              ${cfRow("cooldown_hard_stop_5d", cool.cooldown_hard_stop_5d)}
            </tbody>
          </table>
        </div>
        <p class="section-note">Headline gates passed but the delta failed single-ticker and contaminated-window robustness; do not promote. source: ${escapeHtml(cool.source || "--")}</p>
      </section>

      <section class="quiet-panel">
        <div class="panel-title-row">
          <h3>Exit Dedupe Data Quality (2026-06-18)</h3>
        </div>
        <section class="decision-summary-grid">
          ${decisionCard("June realized (raw)", String(dedupe.june_2026_realized_pnl_raw ?? "--"), "before duplicate-fill correction", "neutral")}
          ${decisionCard("June realized (corrected)", String(dedupe.june_2026_realized_pnl_corrected ?? "--"), "duplicate HIMS partial exit excluded", "neutral")}
        </section>
        <p class="section-note">${escapeHtml(dedupe.cause || "--")}</p>
        <p class="section-note">regression: ${escapeHtml(dedupe.regression_coverage || "--")}</p>
      </section>

      <section class="quiet-panel">
        <div class="panel-title-row">
          <h3>Risk-Off V2 Pool Breadth (shadow-only)</h3>
          <span class="section-note">${escapeHtml(breadth.date || "--")} · ${escapeHtml(covLabel)}</span>
        </div>
        <section class="decision-summary-grid">
          ${decisionCard("above 200DMA", breadth200, "pool tickers above their own 200DMA", breadth200 === "PENDING" ? "warning" : "neutral")}
          ${decisionCard("above 50DMA", breadth50, "pool tickers above their own 50DMA", breadth50 === "PENDING" ? "warning" : "neutral")}
          ${decisionCard("state", breadth.state || "--", "observation-only; acting gate remains QQQ-based", "neutral")}
        </section>
        <p class="section-note">source: ${escapeHtml(breadth.source || "--")}</p>
      </section>`;
  } catch (e) {
    if (pill) pill.textContent = "Unavailable";
    root.innerHTML = "<div style='color:#6f8a78;padding:12px'>Research audit artifact unavailable.</div>";
  }
}
window.loadResearchAudit = loadResearchAudit;

async function loadSwingRadar() {
  const root = document.getElementById("swing-radar-root");
  if (!root) return;
  const pill = document.getElementById("swing-radar-status");
  try {
    const page = await fetchJson("/dashboard-v2/artifacts/swing_radar");
    const scan = page.scan || {};
    const h1 = page.h1_progress || {};
    const rows = page.todays_universe || [];
    const counts = scan.scan_counts || {};
    const verdict = h1.verdict || "UNKNOWN";

    if (pill) pill.textContent = `${rows.length} in play · H1 ${verdict}`;

    const rowHtml = rows.length
      ? rows.map((r) => `
          <tr>
            <td><strong>${escapeHtml(r.ticker)}</strong></td>
            <td>${escapeHtml(typeof r.rvol === "number" ? r.rvol.toFixed(1) + "x" : "--")}</td>
            <td>${escapeHtml(typeof r.atrp === "number" ? (r.atrp * 100).toFixed(1) + "%" : "--")}</td>
            <td>${escapeHtml(typeof r.close === "number" ? r.close.toFixed(2) : "--")}</td>
            <td>${escapeHtml(typeof r.vwap === "number" ? r.vwap.toFixed(2) : "--")}</td>
            <td>${r.close_strong === true ? '<span class="gain-tag">strong</span>' : r.close_strong === false ? '<span class="section-note">weak</span>' : "--"}</td>
          </tr>`).join("")
      : `<tr><td colspan="6" class="section-note">No stocks in play under the frozen screen ${scan.bootstrap ? "(bootstrap seed row)" : "on this session"} — a quiet day, not a broken feed (see scan counts below).</td></tr>`;

    root.innerHTML = `
      <p class="section-note">${escapeHtml(page.explanation || "Swing Radar is observation-only forward-accrual evidence. It never places or suggests a trade.")}</p>

      <section class="quiet-panel">
        <div class="panel-title-row">
          <h3>Today's Stocks-in-Play</h3>
          <span class="section-note">${escapeHtml(scan.date || "--")}${scan.bootstrap ? " · bootstrap" : ""}</span>
        </div>
        <div class="data-table-wrap">
          <table class="data-table">
            <thead><tr><th>ticker</th><th>RVOL</th><th>ATR%</th><th>close</th><th>VWAP</th><th>H1 tag</th></tr></thead>
            <tbody>${rowHtml}</tbody>
          </table>
        </div>
        <p class="section-note">scan counts — fetched ${escapeHtml(String(counts.fetched ?? "--"))} · failed ${escapeHtml(String(counts.fetch_failed ?? "--"))} · stale excluded ${escapeHtml(String(counts.stale_excluded ?? "--"))} · screened out ${escapeHtml(String(counts.screened_out ?? "--"))} · finalists ${escapeHtml(String(counts.finalists ?? "--"))}</p>
      </section>

      <section class="quiet-panel">
        <div class="panel-title-row">
          <h3>H1 Momentum-Continuation — Accrual</h3>
          <span class="action-tag ${verdict === "effective" ? "gain-tag" : "warning"}">${escapeHtml(verdict)}</span>
        </div>
        <section class="decision-summary-grid">
          ${decisionCard("signal events", `${h1.signal_events_deduped ?? 0}/${h1.n_eff_min ?? 30}`, "non-overlapping, toward the power floor", (h1.n_eff ?? 0) >= (h1.n_eff_min ?? 30) ? "neutral" : "warning")}
          ${decisionCard("verdict ETA", h1.verdict_eta || "pending", "no peeking below the floor", "neutral")}
          ${decisionCard("primary horizon", `${h1.primary_horizon ?? 5}d`, "close-to-close, QQQ trading-day axis", "neutral")}
        </section>
        <p class="section-note">A pass here (Rung 1) is only the signal gate; real money is still three gated rungs away (paper lane → after-tax hurdle → manual unlock). source: ${escapeHtml(h1.source || "--")}</p>
      </section>`;
  } catch (e) {
    if (pill) pill.textContent = "Unavailable";
    root.innerHTML = "<div style='color:#6f8a78;padding:12px'>Swing Radar artifact unavailable.</div>";
  }
}
window.loadSwingRadar = loadSwingRadar;

function renderMarketContextStateCard(state) {
  const total = state.confidence?.total ?? 0;
  const tone = state.state === "no_rotation" ? "neutral" : "warning";
  const detail = `from ${(state.from || []).join(", ") || "--"} → to ${(state.to || []).join(", ") || "--"}`;
  return decisionCard(state.state, String(total), detail, tone);
}

function renderMarketContextEvidenceTable(states) {
  const rows = states.flatMap((state) => (state.evidence || []).map((row) => ({ state: state.state, ...row })));
  if (!rows.length) {
    return "<p class='section-note'>No evidence rows — no rotation state fired today.</p>";
  }
  const body = rows
    .map((row) => `<tr><td>${escapeHtml(row.state)}</td><td>${escapeHtml(row.series)}</td><td>${escapeHtml(row.metric)}</td><td>${escapeHtml(row.value)}</td></tr>`)
    .join("");
  return `<table class="data-table"><thead><tr><th>State</th><th>Series</th><th>Metric</th><th>Value</th></tr></thead><tbody>${body}</tbody></table>`;
}

function formatPct(value) {
  return typeof value === "number" ? `${value.toFixed(1)}%` : "--";
}

// ── Old Lester vs new setup-first comparison (observation-only) ──────────────
function swingSummaryStat(label, value) {
  return `
    <div>
      <span>${escapeHtml(label)}</span>
      <strong>${escapeHtml(value)}</strong>
    </div>`;
}

async function loadParallelAccountComparison() {
  const root = document.getElementById("compare-root");
  if (!root) return;
  const pill = document.getElementById("compare-status");
  if (pill) pill.textContent = "Loading";
  root.innerHTML = `
    <div id="v3-compare-anchor"></div>
    <section class="quiet-panel console-loading-panel" id="legacy-compare-loading">
      <div class="panel-title-row">
        <h3>Loading Parallel Paper Accounts</h3>
        <span class="section-note">waiting for phase13 report</span>
      </div>
      <div class="console-loading-grid" aria-hidden="true">
        <span></span><span></span><span></span><span></span>
      </div>
    </section>`;
  const v3Root = document.getElementById("v3-compare-anchor") || root;
  const v3ComparePromise = fetchJsonOrNull("/investment/v3-tradingagents/compare")
    .then((payload) => renderV3TradingAgentsCompare(v3Root, payload));
  const report = await fetchJsonOrNull("/investment/shadow-live/phase13/report");
  const payload = report?.parallel_selector_accounts || {};
  const accounts = Array.isArray(payload.accounts) ? payload.accounts : [];
  const v0 = accounts.find((row) => row?.lane === "lester_v0") || {};
  const v1 = accounts.find((row) => row?.lane === "lester_v1") || {};
  const ready = payload && payload.available !== false && accounts.length > 0;
  if (pill) pill.textContent = ready ? "Parallel paper accounts" : "Not ready";
  const legacy = document.getElementById("legacy-compare-loading") || root;
  legacy.className = "";
  legacy.innerHTML = `
    <section class="parallel-compare-brief">
      <div>
        <strong>Lester v0 vs Lester v1</strong>
        <span>Two isolated paper accounts fed by the same Phase13 candidate snapshot. This page shows live ledger state, not historical backtest performance.</span>
      </div>
      <div class="parallel-compare-dates">
        ${swingSummaryStat("Baseline v0", v0.account_start_date || "2026-06-15")}
        ${swingSummaryStat("Setup-family v1", v1.account_start_at || "2026-06-24T09:30:00-04:00")}
        ${swingSummaryStat("Run id", payload.run_id || report?.run_id || "--")}
        ${swingSummaryStat("Broker mutation", "false")}
      </div>
    </section>
    <div class="selector-account-grid compare-account-grid" id="compare-selector-accounts"></div>`;
  renderParallelSelectorAccountsInto(report || {}, {
    containerId: "compare-selector-accounts",
    statusId: "compare-status",
    noteId: "compare-note",
    statusLabel: "Parallel Ready",
  });

  await v3ComparePromise;
  const v2Compare = await fetchJsonOrNull("/investment/lester-v2/shadow/compare");
  renderLesterV2ShadowCompare(root, v2Compare);
}
window.loadParallelAccountComparison = loadParallelAccountComparison;

async function loadV3TradingAgentsSelector() {
  const root = document.getElementById("tradingagent-v3-root");
  if (!root) return;
  const pill = document.getElementById("tradingagent-v3-status");
  if (pill) pill.textContent = "Loading";
  const [payload, scheduler, premarket] = await Promise.all([
    fetchJsonOrNull("/investment/v3-tradingagents/report"),
    fetchJsonOrNull("/investment/scheduler/status"),
    fetchJsonOrNull("/investment/v3-tradingagents/premarket"),
  ]);
  renderV3TradingAgentsSelector(root, payload || {}, scheduler || {}, premarket || {});
}
window.loadV3TradingAgentsSelector = loadV3TradingAgentsSelector;

async function loadSipPaperLane() {
  const root = document.getElementById("sip-paper-root");
  if (!root) return;
  const [payload, universe] = await Promise.all([
    fetchJsonOrNull("/investment/sip-paper-lane/report"),
    fetchJsonOrNull("/investment/sip-universe/latest"),
  ]);
  renderSipPaperLane(root, payload || {}, universe || {});
}
window.loadSipPaperLane = loadSipPaperLane;

function renderSipPaperLane(root, payload, universe = {}) {
  const pill = document.getElementById("sip-paper-status");
  if (pill) {
    pill.textContent = payload?.available ? "Paper · Unvalidated" : "Waiting";
    pill.dataset.tone = "warning";
  }
  if (!payload?.available) {
    root.innerHTML = `<section class="quiet-panel"><p class="shadow-summary-copy">${escapeHtml(
      payload?.message || "SIP paper lane has not run yet.",
    )}</p></section>`;
    return;
  }

  const summary = payload.summary || {};
  const lastRun = payload.last_run || {};
  const policy = payload.policy || {};
  const open = Object.values(payload.open || {});
  const pending = payload.pending || [];
  const closed = (payload.closed || []).slice(-10).reverse();
  const realized = formatSignedMoney(summary.realized_pnl);
  const unrealized = formatSignedMoney(summary.unrealized_pnl);

  root.innerHTML = `
    <section class="hero-verdict" data-tone="warning">
      <div class="hero-verdict-row">
        <div>
          <span class="hero-verdict-label">Evidence status</span>
          <div class="hero-verdict-value">&gt; <strong>UNVALIDATED</strong>_</div>
        </div>
        <div>
          <span class="hero-verdict-label">What this lane is</span>
          <p class="hero-verdict-note">
            Frozen execution policy <b>${escapeHtml(policy.protocol || "--")}</b>, chosen a priori.
            It exists to exercise the pipeline and record forward execution facts — its P&amp;L must
            never be used to pick an execution strategy or to tune the H1 verdict.
          </p>
        </div>
      </div>
      <div class="hero-verdict-foot">
        <span class="hero-verdict-label">Safety</span>
        <strong>Paper only — no broker order, no account action</strong>
      </div>
    </section>

    <section class="live-now-grid">
      <div class="live-now-box">
        <span>Equity</span>
        <strong>${formatMoney(summary.equity)}</strong>
        <small>of ${formatMoney(summary.notional)} paper notional</small>
      </div>
      <div class="live-now-box">
        <span>Realized</span>
        <strong class="${pnlToneClass(realized)}">${realized}</strong>
        <small>${summary.wins ?? 0}W / ${summary.losses ?? 0}L over ${summary.closed_trades ?? 0} closed</small>
      </div>
      <div class="live-now-box">
        <span>Unrealized</span>
        <strong class="${pnlToneClass(unrealized)}">${unrealized}</strong>
        <small>${summary.open_positions ?? 0} open · ${summary.pending_entries ?? 0} pending</small>
      </div>
      <div class="live-now-box">
        <span>Last run</span>
        <strong>${escapeHtml(lastRun.date || "--")}</strong>
        <small>${(lastRun.signal_cohort || []).length} H1 signals of ${lastRun.sip_finalists ?? 0} SIP finalists</small>
      </div>
    </section>

    ${sipPanel(
      "Open positions",
      `stop = signal-day low − ${policy.stop_atr_mult ?? 0.1}·ATR · exit at the ${policy.hold_trading_days ?? 5}th trading day after the signal`,
      ["Ticker", "Entry", "Shares", "Stop", "Risk", "Signal date"],
      open.map(
        (p) => `<tr>
          <td class="v2-ticker">${escapeHtml(p.ticker)}</td>
          <td>${formatMoney(p.entry_price)}</td>
          <td>${escapeHtml(String(p.shares ?? "--"))}</td>
          <td>${formatMoney(p.stop)}</td>
          <td>${formatMoney(p.risk_dollars)}</td>
          <td>${escapeHtml(p.signal_date || "--")}</td>
        </tr>`,
      ),
      "No open paper positions.",
    )}

    ${sipPanel(
      "Pending entries",
      `fills at tomorrow's open · max ${policy.daily_entry_cap ?? 1}/day, ${policy.max_concurrent ?? 4} concurrent`,
      ["Ticker", "Signal close", "Planned stop", "RVOL", "Signal date"],
      pending.map(
        (p) => `<tr>
          <td class="v2-ticker">${escapeHtml(p.ticker)}</td>
          <td>${formatMoney(p.signal_close)}</td>
          <td>${formatMoney(p.stop)}</td>
          <td>${Number(p.rvol).toFixed(2)}</td>
          <td>${escapeHtml(p.signal_date || "--")}</td>
        </tr>`,
      ),
      "No entry queued for the next open.",
    )}

    ${sipPanel(
      "Closed trades",
      "most recent first · emailed on every fill and every close",
      ["Ticker", "Entry", "Exit", "Why", "Held", "P&L"],
      closed.map((t) => {
        const pnl = formatSignedMoney(t.realized_pnl);
        return `<tr>
          <td class="v2-ticker">${escapeHtml(t.ticker)}</td>
          <td>${formatMoney(t.entry_price)}</td>
          <td>${formatMoney(t.exit_price)}</td>
          <td>${escapeHtml(t.exit_reason || "--")}</td>
          <td>${escapeHtml(String(t.days_since_signal ?? "--"))}d</td>
          <td class="${pnlToneClass(pnl)}">${pnl} <small>${formatPercent(t.realized_return)}</small></td>
        </tr>`;
      }),
      "No closed trades yet.",
    )}

    ${renderSipUniverseSection(universe)}
  `;
}

function renderSipUniverseSection(universe) {
  // Catalyst capture Stage 0 (observational): WHY each finalist is in play.
  // Display only — the scan feeds no gate, score, selector, or the lane.
  if (!universe?.available) {
    return `<section class="quiet-panel"><p class="shadow-summary-copy">${escapeHtml(
      universe?.message || "No SIP universe scan yet.",
    )}</p></section>`;
  }
  const tickers = Array.isArray(universe.tickers) ? universe.tickers : [];
  const counts = universe.scan_counts || {};
  const windowLabel = (w) => (w === true ? "±1d" : w === false ? "no" : "?");
  return sipPanel(
    `SIP universe · ${universe.date || "--"}`,
    `observational — why each name is in play · ${counts.finalists ?? tickers.length} finalists of ${counts.fetched ?? "--"} fetched`,
    ["Ticker", "H1", "Catalyst", "Earnings", "RVOL", "Gap", "Day", "Top headline"],
    tickers.map((t) => {
      const headline = (t.headlines || [])[0];
      return `<tr>
        <td class="v2-ticker">${escapeHtml(t.ticker)}</td>
        <td>${t.h1_signal ? "<strong>signal</strong>" : "—"}</td>
        <td><code>${escapeHtml(t.catalyst_family || "unclassified")}</code></td>
        <td>${escapeHtml(windowLabel(t.earnings_window))}</td>
        <td>${Number(t.rvol).toFixed(2)}</td>
        <td>${formatPercent(t.gap_pct)}</td>
        <td>${formatPercent(t.day_return)}</td>
        <td class="section-note">${escapeHtml(headline?.title || "—")}</td>
      </tr>`;
    }),
    "Scan ran but produced no finalists (quiet day or degraded feed — see scan_counts).",
  );
}

function sipPanel(title, note, headers, rows, emptyText) {
  return `
    <section class="quiet-panel v3-agent-panel">
      <div class="panel-title-row">
        <h3>${escapeHtml(title)}</h3>
        <span class="section-note">${escapeHtml(note)}</span>
      </div>
      <div class="data-table-wrap">
        <table class="v3-agent-table">
          <thead><tr>${headers.map((h) => `<th>${escapeHtml(h)}</th>`).join("")}</tr></thead>
          <tbody>${
            rows.length
              ? rows.join("")
              : `<tr><td colspan="${headers.length}">${escapeHtml(emptyText)}</td></tr>`
          }</tbody>
        </table>
      </div>
    </section>`;
}

function renderV3TradingAgentsSelector(root, payload, scheduler = {}, premarket = {}) {
  const pill = document.getElementById("tradingagent-v3-status");
  const available = payload?.available && payload?.status === "ready";
  if (pill) {
    const counts = payload?.v3_decision_counts || {};
    const summary = Object.entries(counts).map(([key, value]) => `${key}:${value}`).join(" ");
    pill.textContent = available ? (summary || "V3 ready") : "No V3 report";
  }
  if (!available) {
    root.innerHTML = emptyState(payload?.message || "No V3 TradingAgents independent lane report yet.");
    return;
  }

  const laneConfig = payload.lane_config || {};
  const queue = payload.v3_evaluation_queue || {};
  const schedulerJob = (Array.isArray(scheduler.scheduled_jobs) ? scheduler.scheduled_jobs : [])
    .find((job) => job?.name === "v3_tradingagents_hourly") || {};
  const decisions = Array.isArray(payload.recent_v3_decisions) ? payload.recent_v3_decisions : [];
  const trades = Array.isArray(payload.recent_paper_trades) ? payload.recent_paper_trades : [];
  const emailNotifications = Array.isArray(payload.trade_email_notifications) ? payload.trade_email_notifications : [];
  const shadowPositions = payload.shadow_positions && typeof payload.shadow_positions === "object"
    ? Object.values(payload.shadow_positions)
    : [];
  const selectedAnalysts = Array.isArray(laneConfig.selected_analysts)
    ? laneConfig.selected_analysts.join(", ")
    : (laneConfig.selected_analysts || "--");
  const generatedAt = payload.run_id ? formatDateTimeCompact(payload.run_id) : "--";
  const queueSelected = Array.isArray(queue.selected) ? queue.selected : [];
  const queueSkipped = Array.isArray(queue.skipped) ? queue.skipped : [];
  const evaluationSet = Array.isArray(payload.v3_evaluation_set) ? payload.v3_evaluation_set : (Array.isArray(queue.evaluation_set) ? queue.evaluation_set : []);
  const cacheLabel = [
    `cached ${payload.v3_decision_cached_count ?? "--"}`,
    `computed ${payload.v3_decision_computed_count ?? "--"}`,
  ].join(" / ");
  root.innerHTML = `
    <section class="parallel-compare-brief v3-agent-brief">
      <div>
        <strong>TradingAgents V3 independent paper lane</strong>
        <span>Observation-only lane. Uses V1 gates/simulator read-only; Schwab order routing remains disabled.</span>
      </div>
      <div class="parallel-compare-dates">
        ${swingSummaryStat("Run", generatedAt)}
        ${swingSummaryStat("Evaluated", `${evaluationSet.length}/${queue.max_evaluations ?? laneConfig.max_evaluations_per_day ?? "--"}`)}
        ${swingSummaryStat("Decisions", JSON.stringify(payload.v3_decision_counts || {}))}
        ${swingSummaryStat("Paper opened", payload.paper_trades_opened ?? trades.length ?? 0)}
      </div>
    </section>
    <section class="quiet-panel v3-agent-panel">
      <div class="panel-title-row">
        <h3>Runtime</h3>
        <span class="section-note">${escapeHtml(cacheLabel)}</span>
      </div>
      <div class="v3-agent-status-strip">
        ${renderV3StatusCell("Provider", laneConfig.llm_provider || "--", `${laneConfig.quick_model || "--"} / ${laneConfig.deep_model || "--"}`)}
        ${renderV3StatusCell("Analysts", selectedAnalysts, `debate ${laneConfig.max_debate_rounds ?? "--"} · risk ${laneConfig.max_risk_discuss_rounds ?? "--"}`)}
        ${renderV3StatusCell("Hourly", schedulerJob.enabled === true ? "enabled" : "disabled", `${schedulerJob.et_time || "--"} · market hours`)}
        ${renderV3StatusCell("Safety", "paper only", `broker ${payload.account_mutation_enabled === true ? "on" : "off"} · schwab ${payload.schwab_order_endpoints_enabled === true ? "on" : "off"}`)}
      </div>
    </section>
    <section class="quiet-panel v3-agent-panel">
      <div class="panel-title-row">
        <h3>Evaluation Queue</h3>
        <span class="section-note">${escapeHtml(JSON.stringify(queue.source_counts || {}))}</span>
      </div>
      <div class="data-table-wrap">
        <table class="v3-agent-table">
          <thead>
            <tr>
              <th>Ticker</th>
              <th>Queue state</th>
              <th>Source</th>
              <th>Reason</th>
            </tr>
          </thead>
          <tbody>
            ${queueSelected.map((row) => renderV3QueueRow(row, "selected")).join("")}
            ${queueSkipped.map((row) => renderV3QueueRow(row, "skipped")).join("")}
          </tbody>
        </table>
      </div>
    </section>
    ${renderV3PremarketBlock(premarket)}
    <section class="quiet-panel v3-agent-panel">
      <div class="panel-title-row">
        <h3>Recent TradingAgents Decisions</h3>
        <span class="section-note">from v3_decision_log.jsonl · single-sample reads: weak-signal names can flip between runs (noise floor: research_evidence/v3_decision_stability_20260704)</span>
      </div>
      <div class="data-table-wrap">
        <table class="v3-agent-table">
          <thead>
            <tr>
              <th>Ticker</th>
              <th>Decision</th>
              <th>Source</th>
              <th>Elapsed</th>
              <th>Judge summary</th>
            </tr>
          </thead>
          <tbody>${decisions.length ? decisions.map(renderV3DecisionRow).join("") : `<tr><td colspan="5">No decision log rows yet.</td></tr>`}</tbody>
        </table>
      </div>
    </section>
    <section class="quiet-panel v3-agent-panel">
      <div class="panel-title-row">
        <h3>Paper Ledger</h3>
        <span class="section-note">${emailNotifications.length} email notifications · ${shadowPositions.length} open positions</span>
      </div>
      <div class="data-table-wrap">
        <table class="v3-agent-table">
          <thead>
            <tr>
              <th>Ticker</th>
              <th>Side</th>
              <th>Quantity</th>
              <th>Price</th>
              <th>Email / status</th>
            </tr>
          </thead>
          <tbody>${renderV3PaperLedgerRows(trades, emailNotifications, shadowPositions)}</tbody>
        </table>
      </div>
    </section>`;
}

function renderV3StatusCell(label, value, detail) {
  return `<div class="v3-agent-status-cell">
    <span>${escapeHtml(label)}</span>
    <strong>${escapeHtml(value)}</strong>
    <small>${escapeHtml(detail)}</small>
  </div>`;
}

function renderV3QueueRow(row, state) {
  return `<tr class="v3-agent-row v3-agent-row-${state === "selected" ? "selected" : "blocked"}">
    <td class="v2-ticker">${escapeHtml(row?.ticker || "--")}</td>
    <td><span class="verdict-tag verdict-tag-${state === "selected" ? "upgrade_priority_shadow" : "abstain_shadow"}">${escapeHtml(state)}</span></td>
    <td>${escapeHtml(row?.source || "--")}</td>
    <td>${escapeHtml(row?.reason || "--")}</td>
  </tr>`;
}

function renderV3DecisionRow(row) {
  const decision = row?.decision || row?.raw_decision_text || "--";
  const source = row?.decision_source || row?.source || row?.llm_provider || "--";
  const elapsed = row?.elapsed_seconds == null ? "--" : `${Number(row.elapsed_seconds).toFixed(1)}s`;
  return `<tr>
    <td class="v2-ticker">${escapeHtml(row?.ticker || "--")}</td>
    <td><span class="verdict-tag verdict-tag-${v3DecisionTag(decision)}">${escapeHtml(decision)}</span></td>
    <td>${escapeHtml(source)}</td>
    <td>${escapeHtml(elapsed)}</td>
    <td>${escapeHtml(v3DecisionReason(row))}</td>
  </tr>`;
}

function renderV3PremarketRow(row) {
  const stance = row?.committee_stance || "no_decision";
  const decision = row?.tradingagents_decision || row?.raw_decision_text || "--";
  const freshness = row?.data_freshness || {};
  const warning = row?.not_actionable_reason || row?.error || "";
  const mode = row?.decision_log_mode || row?.decision_source || "--";
  const selectorDate = freshness.selector_artifact_date || "--";
  const context = row?.premarket_context_status || "--";
  return `<tr>
    <td class="v2-ticker">${escapeHtml(row?.ticker || "--")}</td>
    <td><span class="verdict-tag verdict-tag-${v3PremarketTag(stance)}">${escapeHtml(stance)}</span></td>
    <td>${escapeHtml(decision)}</td>
    <td>${escapeHtml(`selector ${selectorDate} · ${context} · ${mode}`)}</td>
    <td>${escapeHtml([row?.opening_bias || "--", warning].filter(Boolean).join(" | "))}</td>
  </tr>`;
}

function v3PremarketTag(stance) {
  if (stance === "constructive_watch") return "upgrade_priority_shadow";
  if (stance === "avoid_or_trim_watch") return "downgrade_priority_shadow";
  if (stance === "neutral_watch") return "keep_priority_shadow";
  return "abstain_shadow";
}

function v3DecisionTag(decision) {
  const normalized = String(decision || "").toUpperCase();
  if (normalized.includes("BUY")) return "upgrade_priority_shadow";
  if (normalized.includes("SELL")) return "downgrade_priority_shadow";
  if (normalized.includes("HOLD")) return "keep_priority_shadow";
  return "abstain_shadow";
}

function v3DecisionReason(row) {
  const finalState = row?.final_state || {};
  const text = finalState.final_trade_decision || finalState.trader_investment_plan || row?.reasoning || row?.error || "";
  return String(text || "--").replace(/\s+/g, " ").slice(0, 240);
}

function renderV3PaperLedgerRows(trades, emailNotifications, shadowPositions) {
  const tradeRows = Array.isArray(trades) ? trades : [];
  if (tradeRows.length) {
    return tradeRows.map((trade) => `<tr>
      <td class="v2-ticker">${escapeHtml(trade?.ticker || "--")}</td>
      <td>${escapeHtml(trade?.side || trade?.action || "--")}</td>
      <td>${escapeHtml(trade?.quantity ?? "--")}</td>
      <td>${escapeHtml(trade?.fill_price ?? trade?.price ?? trade?.entry_price ?? "--")}</td>
      <td>${escapeHtml(trade?.broker_order_routed === true ? "broker routed" : "paper only")}</td>
    </tr>`).join("");
  }
  const emails = Array.isArray(emailNotifications) ? emailNotifications : [];
  if (emails.length) {
    return emails.map((note) => `<tr>
      <td class="v2-ticker">${escapeHtml(note?.ticker || "--")}</td>
      <td>${escapeHtml(note?.side || "--")}</td>
      <td>--</td>
      <td>--</td>
      <td>${escapeHtml(note?.sent ? note?.subject || "email sent" : "email not sent")}</td>
    </tr>`).join("");
  }
  const positions = Array.isArray(shadowPositions) ? shadowPositions : [];
  if (positions.length) {
    return positions.map((position) => `<tr>
      <td class="v2-ticker">${escapeHtml(position?.ticker || "--")}</td>
      <td>OPEN</td>
      <td>${escapeHtml(position?.quantity ?? "--")}</td>
      <td>${escapeHtml(position?.entry_price ?? position?.current_mark ?? "--")}</td>
      <td>${escapeHtml(position?.entry_timestamp || "--")}</td>
    </tr>`).join("");
  }
  return `<tr><td colspan="5">No V3 paper ledger rows yet.</td></tr>`;
}

function renderV3TradingAgentsCompare(root, payload) {
  let el = document.getElementById("v3-compare-section");
  if (!el) {
    el = document.createElement("section");
    el.id = "v3-compare-section";
    el.className = "quiet-panel v3-compare-panel";
    root.appendChild(el);
  }
  if (!payload?.available) {
    el.innerHTML = `<div class="panel-title-row"><h3>V1 vs V3 TradingAgents</h3><span class="section-note">not ready</span></div>
      <p class="section-note">No V3 compare payload is available yet.</p>`;
    return;
  }
  const lanes = payload.lanes || {};
  const v1 = lanes.v1 || {};
  const v3 = lanes.v3_tradingagents || {};
  const warnings = Array.isArray(payload.v1_data_quality_warnings) ? payload.v1_data_quality_warnings : [];
  const warningHtml = warnings.map((warning) => {
    const window = warning.window || {};
    return `<div class="compare-warning">
      <strong>V1 data quality</strong>
      <span>${escapeHtml(`${window.start_day || "--"}..${window.end_day || "--"} · ${warning.contaminated_row_count ?? "--"} contaminated rows`)}</span>
      <em>${escapeHtml(warning.interpretation || "Bridge contamination window must be flagged in V1 comparisons.")}</em>
    </div>`;
  }).join("");
  el.innerHTML = `
    <div class="panel-title-row">
      <h3>V1 vs V3 TradingAgents</h3>
      <span class="section-note">${escapeHtml(payload.methodology || "ledger-derived NAV")}</span>
    </div>
    ${warningHtml}
    <div class="v3-compare-metrics">
      ${renderV3CompareMetric("V1 NAV", formatMoney(v1.current_nav), `max DD ${formatPercent(v1.max_drawdown)}`)}
      ${renderV3CompareMetric("V3 NAV", formatMoney(v3.current_nav), `max DD ${formatPercent(v3.max_drawdown)}`)}
      ${renderV3CompareMetric("V1 trades", v1.trade_count ?? 0, `${v1.open_position_count ?? 0} open`)}
      ${renderV3CompareMetric("V3 trades", v3.trade_count ?? 0, `${v3.open_position_count ?? 0} open`)}
    </div>
    <div class="v3-nav-chart-wrap">${renderV3NavChart(v1.nav_series || [], v3.nav_series || [], warnings)}</div>
    <div class="subgrid">
      <section class="v3-compare-subpanel">
        <div class="panel-title-row"><h3>Holdings Compare</h3><span class="section-note">${(payload.holdings_compare || []).length} tickers</span></div>
        ${renderV3HoldingsCompareTable(payload.holdings_compare || [])}
      </section>
      <section class="v3-compare-subpanel">
        <div class="panel-title-row"><h3>Trade-by-Trade</h3><span class="section-note">${(payload.trade_compare || []).length} trades</span></div>
        ${renderV3TradeCompareTable(payload.trade_compare || [])}
      </section>
    </div>`;
}

function renderV3CompareMetric(label, value, detail) {
  return `<div class="v3-agent-status-cell">
    <span>${escapeHtml(label)}</span>
    <strong>${escapeHtml(value)}</strong>
    <small>${escapeHtml(detail)}</small>
  </div>`;
}

function renderV3NavChart(v1Series, v3Series, warnings = []) {
  const allPoints = [...v1Series.map((p) => ({ ...p, lane: "v1" })), ...v3Series.map((p) => ({ ...p, lane: "v3" }))];
  if (!allPoints.length) return emptyState("No NAV points yet.");
  const dates = Array.from(new Set(allPoints.map((p) => p.date))).sort();
  const values = allPoints.map((p) => Number(p.nav)).filter(Number.isFinite);
  const min = Math.min(...values, 10000);
  const max = Math.max(...values, 10000);
  const width = 720;
  const height = 220;
  const pad = 28;
  const xForDate = (date) => {
    const idx = dates.indexOf(date);
    return dates.length <= 1 ? pad : pad + (idx / (dates.length - 1)) * (width - pad * 2);
  };
  const yForNav = (nav) => {
    const span = max - min || 1;
    return height - pad - ((Number(nav) - min) / span) * (height - pad * 2);
  };
  const pathFor = (series) => series
    .filter((p) => Number.isFinite(Number(p.nav)) && dates.includes(p.date))
    .map((p, index) => `${index === 0 ? "M" : "L"} ${xForDate(p.date).toFixed(1)} ${yForNav(p.nav).toFixed(1)}`)
    .join(" ");
  const warningBands = warnings.flatMap((warning) => {
    const window = warning.window || {};
    const start = window.start_day;
    const end = window.end_day;
    if (!start || !end || !dates.length) return [];
    const x1 = xForDate(dates.find((date) => date >= start) || dates[0]);
    const x2 = xForDate([...dates].reverse().find((date) => date <= end) || dates[dates.length - 1]);
    return [`<rect x="${Math.min(x1, x2).toFixed(1)}" y="${pad}" width="${Math.max(4, Math.abs(x2 - x1)).toFixed(1)}" height="${height - pad * 2}" class="v3-nav-warning-band"><title>V1 contamination window</title></rect>`];
  }).join("");
  return `<svg class="v3-nav-chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="V1 versus V3 normalized NAV chart">
    <line x1="${pad}" y1="${yForNav(10000).toFixed(1)}" x2="${width - pad}" y2="${yForNav(10000).toFixed(1)}" class="v3-nav-baseline" />
    ${warningBands}
    <path d="${escapeHtml(pathFor(v1Series))}" class="v3-nav-line v3-nav-line-v1" />
    <path d="${escapeHtml(pathFor(v3Series))}" class="v3-nav-line v3-nav-line-v3" />
    <text x="${pad}" y="18" class="v3-nav-label">V1</text>
    <text x="${pad + 42}" y="18" class="v3-nav-label v3-nav-label-v3">V3</text>
    <text x="${width - pad}" y="${height - 8}" text-anchor="end" class="v3-nav-axis">${escapeHtml(dates[dates.length - 1] || "")}</text>
  </svg>`;
}

function renderV3HoldingsCompareTable(rows) {
  if (!rows.length) return emptyState("No open holdings in either lane.");
  return `<div class="data-table-wrap"><table class="v3-agent-table">
    <thead><tr><th>Ticker</th><th>State</th><th>V1 qty / mark</th><th>V3 qty / mark</th><th>P&L</th></tr></thead>
    <tbody>${rows.map((row) => `<tr>
      <td class="v2-ticker">${escapeHtml(row.ticker || "--")}</td>
      <td>${escapeHtml(row.state || "--")}</td>
      <td>${escapeHtml(holdingCell(row.v1))}</td>
      <td>${escapeHtml(holdingCell(row.v3))}</td>
      <td>${escapeHtml([pnlPctCell(row.v1), pnlPctCell(row.v3)].join(" / "))}</td>
    </tr>`).join("")}</tbody>
  </table></div>`;
}

function holdingCell(row) {
  if (!row) return "--";
  return `${formatValue(row.quantity)} @ ${formatMoney(row.current_mark)} (${formatMoney(row.market_value)})`;
}

function pnlPctCell(row) {
  return row?.pnl_pct == null ? "--" : formatPercent(row.pnl_pct);
}

function renderV3TradeCompareTable(rows) {
  if (!rows.length) return emptyState("No paper trades in either lane.");
  return `<div class="data-table-wrap"><table class="v3-agent-table">
    <thead><tr><th>Date</th><th>Lane</th><th>Ticker</th><th>Side</th><th>Qty</th><th>Price</th><th>Notional</th><th>Trigger</th></tr></thead>
    <tbody>${rows.slice(-24).reverse().map((row) => `<tr>
      <td>${escapeHtml(row.date || "--")}</td>
      <td>${escapeHtml(row.lane || row.paper_account_lane || "--")}</td>
      <td class="v2-ticker">${escapeHtml(row.ticker || "--")}</td>
      <td>${escapeHtml(row.side || "--")}</td>
      <td>${escapeHtml(formatValue(row.quantity))}</td>
      <td>${escapeHtml(formatMoney(row.price))}</td>
      <td>${escapeHtml(formatMoney(row.notional))}</td>
      <td>${escapeHtml(row.exit_trigger || row.selector_policy || row.v3_ta_decision || "--")}</td>
    </tr>`).join("")}</tbody>
  </table></div>`;
}

function renderLesterV2ShadowCompare(root, payload) {
  let el = document.getElementById("v2-shadow-section");
  if (!el) {
    el = document.createElement("section");
    el.id = "v2-shadow-section";
    el.className = "quiet-panel v2-shadow-panel";
    root.appendChild(el);
  }

  if (!payload?.available || payload?.status !== "ready") {
    const presence = payload?.artifact_presence || {};
    const artifactLabel = Object.entries(presence).map(([key, value]) => `${key}:${value ? "yes" : "missing"}`).join(" · ");
    el.innerHTML = `<div class="panel-title-row"><h3>Lester V2 Shadow</h3><span class="section-note">not ready</span></div>
      <p class="section-note">No complete V2 shadow compare artifact. Run run_lester_v2_reasoning_shadow.py first. ${artifactLabel || ""}</p>`;
    return;
  }

  const VERDICT_LABEL = {
    upgrade_priority_shadow: "⬆ upgrade",
    downgrade_priority_shadow: "⬇ downgrade",
    keep_priority_shadow: "— keep",
    abstain_shadow: "· abstain",
    coverage_supported: "✓ covered",
    coverage_gap: "⚠ gap",
  };

  const rows = Array.isArray(payload.rows) ? payload.rows : [];
  const generatedAt = payload.as_of ? String(payload.as_of).slice(0, 16).replace("T", " ") : "--";
  const rowsHtml = rows.length === 0
    ? `<p class="section-note">No V2 compare rows yet. Run run_lester_v2_reasoning_shadow.py after research briefs and debate artifacts exist.</p>`
    : `<table class="v2-shadow-table">
        <thead><tr><th>Ticker</th><th>V1</th><th>V2 selector</th><th>Setup audit</th><th>Agreement</th><th>Replacement</th><th>Why / missing</th></tr></thead>
        <tbody>
        ${rows.slice(0, 12).map((r) => {
          const verdict = r.selector_shadow_verdict || "--";
          const rank = r.v1_rank != null ? `#${r.v1_rank}` : "—";
          const lockRole = r.v1_selector_lock_role ? ` · ${r.v1_selector_lock_role}` : "";
          const selected = `${r.v1_daily_selected ? "selected" : "not selected"}${lockRole}`;
          const why = v2WhyLabel(r);
          const replacement = [r.replacement_verdict || "keep_v1", r.replacement_pair || null, r.replacement_role || null].filter(Boolean).join(" · ");
          return `<tr class="v2-shadow-row verdict-${verdict}">
            <td class="v2-ticker">${r.ticker || "--"}</td>
            <td>${rank} · ${r.v1_final_action || "--"} · ${selected}</td>
            <td><span class="verdict-tag verdict-tag-${verdict}">${VERDICT_LABEL[verdict] || verdict}</span></td>
            <td class="v2-interp">${escapeHtml(v2SetupAuditLabel(r))}</td>
            <td class="v2-interp">${[r.v2_agreement || "--", r.research_support || "--", r.dominant_side || "--"].join(" · ")}</td>
            <td class="v2-interp">${replacement || "keep_v1"}</td>
            <td class="v2-why" title="${why}">${why}</td>
          </tr>`;
        }).join("")}
        </tbody>
      </table>`;

  el.innerHTML = `
    <div class="panel-title-row">
      <h3>Lester V2 Shadow <span class="section-note">observation-only · cannot change V1 selector/gates/sizing/orders</span></h3>
      <span class="section-note">${generatedAt}</span>
    </div>
    <p class="section-note">Replacement proposals are shadow challenges pending same-pipeline replay, not buy commands. Promotion gate: ${payload.promotion_gate?.status || "defined_disabled"}.</p>
    <div class="v2-shadow-counts">
      ${swingSummaryStat("Rows", rows.length)}
      ${swingSummaryStat("Replacement pairs", payload.replacement_pair_count || 0)}
      ${swingSummaryStat("Run id", payload.run_id || "--")}
      ${swingSummaryStat("Shadow only", "true")}
    </div>
    ${rowsHtml}`;
}

function v2WhyLabel(row) {
  const why = Array.isArray(row.why_disagree) ? row.why_disagree : [];
  const missing = Array.isArray(row.missing_evidence) ? row.missing_evidence : [];
  return [
    why.slice(0, 2).join(", "),
    missing.length ? `missing: ${missing.slice(0, 2).join(", ")}` : null,
  ].filter(Boolean).join(" · ") || "no disagreement details";
}

function v2SetupAuditLabel(row) {
  const audit = row?.setupfamily_audit || {};
  const family = row?.setup_family || audit.setup_family || "setup_missing";
  const quality = row?.setup_quality_score ?? audit.setup_quality_score;
  const qualityLabel = quality != null ? `q=${formatValue(quality)}` : "q=--";
  const sourceLabel = audit.setup_source === "lock_time_candidates" ? "via lock-time" : null;
  return [audit.status || "setup_not_audited", family, qualityLabel, sourceLabel].filter(Boolean).join(" · ");
}

async function loadDashboard(force) {
  refreshButton.disabled = true;
  refreshButton.textContent = force ? "Refreshing" : "Loading";
  try {
    const [artifactsPayload, shadowReport, liveBroker, universeReport] = await Promise.all([
      fetchJsonOrNullWithTimeout("/dashboard-v2/artifacts?persist=false", {}, 12000),
      fetchJsonOrNullWithTimeout("/investment/shadow-live/lester/report", {}, 30000),
      fetchJsonOrNullWithTimeout("/investment/broker/live-positions"),
      fetchJsonOrNullWithTimeout("/investment/universe/current"),
    ]);
    const artifacts = artifactsPayload?.artifacts || {};
    lastShadowReport = shadowReport;
    updateSnapshotChip(shadowReport, artifactsPayload);
    updateMarketDataChip(shadowReport);
    renderTodayCommand(artifacts, liveBroker, null);
    void loadLesterTodayReport();
    renderLiveBoard({ shadowReport, universeReport, artifacts });
    nextRefreshAt = Date.now() + AUTO_REFRESH_MS;
    nextQuoteRefreshAt = Date.now() + QUOTE_REFRESH_MS;
    maybeRefreshStaleShadowSnapshot(shadowReport);
  } catch (error) {
    lastShadowReport = null;
    updatedChip.textContent = "Load failed";
    document.getElementById("command-text").textContent = "Dashboard data failed to load";
    document.getElementById("decision-text").textContent = error.message;
    document.getElementById("evaluation-text").textContent = "Do not act until refresh succeeds";
  } finally {
    refreshButton.disabled = false;
    refreshButton.textContent = "Refresh";
  }
}

async function loadLesterTodayReport() {
  const payload = await fetchJsonOrNull("/investment/lester/today-report?use_llm=false");
  renderLesterTodayReport(payload);
}

async function runShadow() {
  if (!runShadowButton) return;
  runShadowButton.disabled = true;
  runShadowButton.textContent = "Running…";
  try {
    const role = encodeURIComponent(String(lastShadowReport?.engine_role || "rotation"));
    await fetchJson(`/investment/shadow-live/phase13/run?engine_role=${role}`, { method: "POST" });
    await loadDashboard(true);
  } catch (error) {
    updatedChip.textContent = `Run Shadow failed: ${error.message}`;
  } finally {
    runShadowButton.disabled = false;
    runShadowButton.textContent = "Run Shadow";
  }
}

async function refreshQuoteCache() {
  const result = await fetchJsonOrNull("/investment/shadow-live/phase13/quotes/refresh", { method: "POST" });
  if (!result) return;
  const shadowReport = await fetchJsonOrNull("/investment/shadow-live/phase13/report");
  updateMarketDataChip(shadowReport || result);
  maybeRefreshStaleShadowSnapshot(shadowReport || result);
  nextQuoteRefreshAt = Date.now() + QUOTE_REFRESH_MS;
}

async function maybeRefreshStaleShadowSnapshot(shadowReport) {
  const freshness = shadowReport?.shadow_snapshot_freshness;
  const stale = shadowReport?.shadow_snapshot_stale || freshness?.status === "stale" || freshness?.status === "missing";
  if (!stale || shadowRunInFlight) return;
  shadowRunInFlight = true;
  if (runShadowButton) {
    runShadowButton.disabled = true;
    runShadowButton.textContent = "Syncing";
  }
  try {
    const role = encodeURIComponent(String(lastShadowReport?.engine_role || "rotation"));
    const result = await fetchJson(`/investment/shadow-live/phase13/run?engine_role=${role}`, { method: "POST" });
    if (result?.completion_verdict !== "SHADOW_RUN_OVERLAP_BLOCKED") {
      await loadDashboard(true);
    }
  } catch (error) {
    updatedChip.textContent = `Shadow stale · ${error.message}`;
  } finally {
    shadowRunInFlight = false;
    if (runShadowButton) {
      runShadowButton.disabled = false;
      runShadowButton.textContent = "Run Shadow";
    }
  }
}

async function fetchJson(url, options = {}) {
  const response = await fetch(`${url}${url.includes("?") ? "&" : "?"}ts=${Date.now()}`, options);
  if (!response.ok) throw new Error(`${url} HTTP ${response.status}`);
  return response.json();
}

async function fetchJsonOrNull(url, options = {}) {
  try {
    return await fetchJson(url, options);
  } catch (_error) {
    return null;
  }
}

async function fetchJsonOrNullWithTimeout(url, options = {}, timeoutMs = 6000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetchJsonOrNull(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

async function promiseOrNullWithTimeout(promise, timeoutMs = 6000) {
  let timer;
  try {
    return await Promise.race([
      promise,
      new Promise((resolve) => {
        timer = setTimeout(() => resolve(null), timeoutMs);
      }),
    ]);
  } catch (_error) {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

function renderTodayCommand(artifacts, liveBroker, lesterTodayReport) {
  const brief = artifacts.daily_action_brief || {};
  const observation = artifacts.daily_observation_report || {};
  const risk = artifacts.portfolio_risk || {};
  const stance = metricValue(brief.metrics?.overall_stance, brief.overall_stance || "WATCH");
  const confidence = metricValue(brief.metrics?.confidence_score, brief.confidence_score || "--");
  const riskScore = metricValue(brief.metrics?.risk_score, "--");

  document.getElementById("command-verdict").textContent = statusOf(brief.metrics?.overall_stance);
  document.getElementById("command-verdict").className = `verdict-pill status-${statusOf(brief.metrics?.overall_stance)}`;
  document.getElementById("command-text").textContent = stance;
  document.getElementById("decision-text").textContent = firstAction(brief);
  document.getElementById("evaluation-text").textContent = `Confidence ${formatValue(confidence)} · Risk ${formatValue(riskScore)}`;

  renderLiveHoldings(liveBroker);

  const observationText = summarizeObservation(observation);
  const benchmark = observation.benchmark_comparison || {};
  // Streamlined: drop the bare Selection Alpha / Market Beta / prediction-row
  // cards. Those imply a validated cross-sectional edge we have not established
  // (score/alpha remain observation-only), so they are misleading on the
  // command surface. Keep only honest stance / benchmark / risk context.
  document.getElementById("evidence-list").innerHTML = [
    evidenceCard("Stance", stance, statusOf(brief.metrics?.overall_stance)),
    evidenceCard("Vs QQQ", benchmark.excess_return_vs_QQQ != null ? formatSignedPercent(Number(benchmark.excess_return_vs_QQQ) / 100) : "--", benchmark.excess_return_vs_QQQ != null && Number(benchmark.excess_return_vs_QQQ) < 0 ? "WARNING" : "GOOD"),
    evidenceCard("Risk level", metricValue(risk.metrics?.risk_level, "--"), statusOf(risk.metrics?.risk_level)),
    evidenceCard("Observation", observationText, "UNKNOWN"),
  ].join("");
  renderLesterTodayReport(lesterTodayReport);
}

function renderLesterTodayReport(payload) {
  const body = document.getElementById("lester-today-report");
  const mode = document.getElementById("lester-today-report-mode");
  if (!body || !mode) return;
  if (!payload?.available) {
    mode.textContent = "Unavailable";
    body.innerHTML = emptyState("No Lester daily report available.");
    return;
  }
  const selected = Array.isArray(payload.selected) ? payload.selected : [];
  const challengers = Array.isArray(payload.challengers) ? payload.challengers : [];
  const blocked = payload.blocked || {};
  const blockerCounts = blocked.primary_blocker_counts || {};
  mode.textContent = `${payload.mode || "summary"} · observation-only`;
  body.innerHTML = `
    <p class="lester-report-summary">${escapeHtml(payload.summary || "No summary generated.")}</p>
    <div class="lester-report-grid">
      <section>
        <h4>Selected / Held</h4>
        ${selected.slice(0, 4).map((row) => lesterReportTickerRow(row, { selected: true })).join("") || emptyState("No selected rows in the current report.")}
      </section>
      <section>
        <h4>Watchlist</h4>
        ${challengers.slice(0, 4).map((row) => lesterReportTickerRow(row)).join("") || emptyState("No watchlist rows.")}
      </section>
      <section>
        <h4>Why No New Buy</h4>
        ${Object.entries(blockerCounts).slice(0, 4).map(([key, value]) => `
          <div class="row-meta">${escapeHtml(key)} · ${escapeHtml(value)}</div>
        `).join("") || emptyState("No blockers recorded.")}
      </section>
    </div>
  `;
}

function renderV3PremarketBlock(payload = {}) {
  const available = payload?.available && payload?.status === "ready";
  if (!available) {
    return `
      <section class="quiet-panel v3-agent-panel">
        <div class="panel-title-row">
          <h3>V3 Premarket Committee</h3>
          <span class="section-note">No premarket artifact</span>
        </div>
        ${emptyState(payload?.message || "No V3 premarket committee artifact yet.")}
      </section>
    `;
  }
  const rows = Array.isArray(payload.rows) ? payload.rows.slice(0, 8) : [];
  const summary = payload.summary || {};
  return `
    <section class="quiet-panel v3-agent-panel">
      <div class="panel-title-row">
        <h3>V3 Premarket Committee</h3>
        <span class="section-note">${escapeHtml(formatDateTimeCompact(payload.generated_at))} · ${escapeHtml(JSON.stringify(summary))}</span>
      </div>
      <div class="v3-agent-status-strip">
        ${renderV3StatusCell("Cache", payload.decision_cache_policy || "--", `producer ${payload.decision_production_time_et || "--"} ET`)}
        ${renderV3StatusCell("Deadline", payload.deadline_et || "--", "fail-closed before open")}
        ${renderV3StatusCell("Permission", "observation only", "no eligibility, blocker, sizing, ledger, or broker changes")}
        ${renderV3StatusCell("Sampling", "single draw / day", "stances can flip on weak-signal names; judge aggregates, not single calls")}
      </div>
      <div class="data-table-wrap">
        <table class="v3-agent-table">
          <thead>
            <tr>
              <th>Ticker</th>
              <th>Stance</th>
              <th>TA decision</th>
              <th>Freshness / mode</th>
              <th>Opening read</th>
            </tr>
          </thead>
          <tbody>${rows.length ? rows.map(renderV3PremarketRow).join("") : `<tr><td colspan="5">No premarket rows.</td></tr>`}</tbody>
        </table>
      </div>
    </section>
  `;
}

function lesterReportTickerRow(row, opts = {}) {
  const evidence = row.finrobot || {};
  const tag = opts.selected
    ? [row.v1_final_action || row.action, row.replacement_verdict].filter(Boolean).join(" · ")
    : [row.dominant_side, row.research_support].filter(Boolean).join(" · ");
  const rank = row.selector_lock_rank != null ? `LOCK${row.selector_lock_rank}` : row.v1_rank != null ? `#${row.v1_rank}` : "--";
  return `
    <div class="lester-report-row">
      <div>
        <strong>${escapeHtml(row.ticker || "--")}</strong>
        <span>${escapeHtml([rank, row.setup_family, row.setup_quality_score != null ? `q=${formatValue(row.setup_quality_score)}` : null].filter(Boolean).join(" · "))}</span>
      </div>
      <em>${escapeHtml(tag || "observation")}</em>
      <p>${escapeHtml(evidence.financial || evidence.news || evidence.valuation || "No FinRobot note.")}</p>
    </div>
  `;
}

function renderLiveHoldings(payload) {
  const statusEl = document.getElementById("live-holdings-status");
  const listEl = document.getElementById("live-holdings-list");
  if (!payload || payload.available === false) {
    statusEl.textContent = "Live Schwab account read unavailable. Dashboard remains shadow-only.";
    const authStartUrl = payload?.auth_start_url || "/investment/broker/schwab/auth/start";
    listEl.innerHTML = `
      <div class="empty-state live-auth-empty live-auth-compact">
        <span>${escapeHtml(payload?.error || "Reconnect when you need real holdings.")}</span>
        <a class="action-tag live-auth-link" href="${escapeHtml(authStartUrl)}" target="_blank" rel="noopener noreferrer">
          Reconnect Schwab
        </a>
      </div>
    `;
    return;
  }

  const positions = Array.isArray(payload.positions) ? payload.positions : [];
  const fetchedAt = payload.fetched_at ? formatTime(payload.fetched_at) : "--";
  const cash = payload.balance?.cash_available;
  statusEl.textContent = `${payload.account?.display_name || "Schwab account"} · fetched ${fetchedAt} · cash ${formatMoney(cash)}`;
  listEl.innerHTML = positions.slice(0, 10).map((row) => `
    <div class="row-item holdings-row">
      <div>
        <div class="ticker">${escapeHtml(row.ticker || "--")}</div>
        <div class="row-meta">${escapeHtml([
          `${formatValue(row.quantity)} sh`,
          `price ${formatMoney(row.current_price)}`,
          `value ${formatMoney(row.market_value)}`,
        ].join(" · "))}</div>
      </div>
      <span class="action-tag ${Number(row.unrealized_pnl || 0) >= 0 ? "gain-tag" : "loss-tag"}">
        ${escapeHtml(formatSignedPercent(row.unrealized_pnl_pct))}
      </span>
    </div>
  `).join("") || emptyState("No live Schwab holdings.");
}

function renderLiveBoard({ shadowReport, universeReport, artifacts }) {
  const report = shadowReport || {};
  const universe = universeReport || report.current_universe || {};
  const verdict = report.daily_verdict || "SHADOW_BLOCKED";
  const shadowPositions = Object.values(report.shadow_positions || {});
  const exitReviews = exitReviewByTicker(report.exit_engine_open_position_reviews);
  const ordersSinceYesterday = Array.isArray(report.orders_since_yesterday) ? report.orders_since_yesterday : [];
  const signals = Array.isArray(report.recent_signals) ? report.recent_signals.slice(0, 8) : [];
  const selectorLockRows = Array.isArray(report.selector_lock_rows) ? report.selector_lock_rows : [];
  const researchEvidenceTickers = researchEvidenceTickerList(selectorLockRows, signals);
  if (!researchEvidenceTickers.includes(selectedResearchEvidenceTicker)) {
    selectedResearchEvidenceTicker = researchEvidenceTickers[0] || null;
  }
  renderParallelSelectorAccounts(report);
  document.getElementById("shadow-verdict").textContent = shadowVerdictLabel(report, verdict);
  document.getElementById("quote-status").textContent = quoteStatus(report);
  document.getElementById("paper-trade-count").textContent = paperLedgerCountLabel(report, shadowPositions);
  updateShadowStatusPill(shadowPositions, ordersSinceYesterday);
  renderShadowLiveSummary(report);
  renderLiveNow(report);
  renderDecisionSummary(report, shadowPositions, ordersSinceYesterday, signals);
  renderPreMarketFocus(report, shadowPositions, selectorLockRows, signals);

  document.getElementById("shadow-ledger").innerHTML = [
    metricRow("Snapshot", shadowSnapshotLabel(report)),
    metricRow("Lester profile", lesterProfileLabel(report.lester_engine_profile)),
    metricRow("Engine role", engineRoleLabel(report)),
    metricRow("Lester replay", lesterReplayLabel(report.lester_engine_profile)),
    metricRow("Lester sizing", lesterSizingLabel(report.lester_engine_profile)),
    metricRow("Signals", report.signals_generated ?? 0),
    metricRow("Blocked", formatBlocked(report.blocked_reasons)),
    metricRow("Bridge", healthLabel(report.daily_bridge_check)),
    metricRow("Ledger", healthLabel(report.signal_ledger_completeness)),
    metricRow("Forward", healthLabel(report.forward_outcome_tracking)),
    metricRow("Entry policy", entryPolicyLabel(report)),
    metricRow("Replay lanes", validationLaneLabel(report.shadow_validation_lanes)),
    metricRow("Replay gap", validationGapLabel(report.shadow_validation_lanes)),
    metricRow("Paper P&L", paperLedgerPnlLabel(report)),
    metricRow("Exposure", paperLedgerExposureLabel(report, shadowPositions)),
  ].join("");
  renderUniversePlumbing(universe);
  renderRecentOrders(report);

  document.getElementById("live-positions").innerHTML = shadowPositions.slice(0, 6).map((row) => {
    const exitReview = exitReviews[row.ticker];
    const pnlTag = row.pnl_pct != null ? `${row.pnl_pct > 0 ? "+" : ""}${row.pnl_pct.toFixed(1)}%` : null;
    const timeTag = row.time_stop_remaining != null ? `${row.time_stop_remaining}d left` : null;
    const trailTag = row.trailing_activated ? `trail stop ${formatValue(row.trailing_stop_level)}` : null;
    return `
      <div class="row-item">
        <div>
          <div class="ticker">${escapeHtml(row.ticker || "--")}</div>
          <div class="row-meta">${escapeHtml([
            shadowShareLabel(row),
            `entry ${formatValue(row.entry_price)}`,
            row.days_held != null ? `${row.days_held}d held` : row.entry_date,
            pnlTag,
            timeTag,
            trailTag,
            exitReviewLabel(exitReview),
          ].filter(Boolean).join(" · "))}</div>
        </div>
        <span class="action-tag ${exitReviewClass(exitReview)}">${escapeHtml(exitReviewAction(exitReview))}</span>
      </div>
    `;
  }).join("") || emptyState("No shadow positions open.");

  document.getElementById("live-radar").innerHTML = `
    <table class="data-table signal-queue-table">
      <thead><tr><th>Ticker</th><th>Rank</th><th>Gate</th><th>Quote</th><th>Why</th></tr></thead>
      <tbody>
        ${selectorLockRows.length ? `
          <tr class="queue-section-row"><td colspan="5">${escapeHtml(selectorLockHeader(report))}</td></tr>
          ${selectorLockRows.map((row) => `
            <tr class="${signalRowClass(row)}">
              <td class="ticker priority-ticker">${escapeHtml(row.ticker || "--")}</td>
              <td class="rank-cell">${escapeHtml(`LOCK${row.selector_lock_rank ?? ""}`)}</td>
              <td>${signalGateMarkup(row, selectorLockGateLabel(row))}</td>
              <td class="quote-cell">${escapeHtml(selectorLockQuoteLabel(row))}</td>
              <td class="reason-cell">${signalWhyMarkup(row)}</td>
            </tr>
          `).join("")}
          <tr class="queue-section-row"><td colspan="5">${escapeHtml(currentRunQueueHeader(report, signals))}</td></tr>
        ` : ""}
        ${signals.map((row) => `
          <tr class="${signalRowClass(row)}">
            <td class="ticker priority-ticker">${escapeHtml(row.ticker || "--")}</td>
            <td class="rank-cell">${escapeHtml(rankLabel(row))}</td>
            <td>${signalGateMarkup(row, signalGateLabel(row))}</td>
            <td class="quote-cell">${escapeHtml([`bid ${formatValue(row.bid)}`, `ask ${formatValue(row.ask)}`, row.market_session, row.freshness_seconds != null ? `${formatValue(row.freshness_seconds)}s` : null].filter(Boolean).join(" · "))}</td>
            <td class="reason-cell">${signalWhyMarkup(row)}</td>
          </tr>
        `).join("") || `<tr><td colspan="5">${emptyState("No shadow signal rows.")}</td></tr>`}
      </tbody>
    </table>
  `;
  renderResearchEvidencePanelShell(researchEvidenceTickers, report.date || currentDateIso());
  if (selectedResearchEvidenceTicker) {
    loadResearchEvidenceForTicker(selectedResearchEvidenceTicker, report.date || currentDateIso());
  }
}

function tradingDeskTopSummary(report) {
  const runtimeLabel = engineRoleLabel(report || {});
  const opened = Number(report?.paper_trades_opened || 0);
  const openPositions = Number(report?.open_positions || Object.keys(report?.shadow_positions || {}).length || 0);
  const paperRead = opened > 0
    ? `${opened} paper trade${opened === 1 ? "" : "s"} opened in this snapshot; email notification is tracked in the paper-trade lane.`
    : "No new paper buys opened in this snapshot.";
  return {
    title: "Trading Desk operations summary",
    mode: decisionSupportRoleLabel(),
    copy: [
      `Trading Desk operations summary: ${lesterRegimeRead(report, null)}.`,
      `${paperRead} ${openPositions} shadow position${openPositions === 1 ? "" : "s"} ${openPositions === 1 ? "remains" : "remain"} open.`,
      parallelLaneOpsRead(report),
      `Shadow runtime remains ${runtimeLabel}.`,
    ].join(" "),
  };
}

function renderShadowLiveSummary(report) {
  const modeEl = document.getElementById("shadowlive-summary-mode");
  const copyEl = document.getElementById("shadowlive-summary-copy");
  if (!modeEl || !copyEl) return;
  const summary = tradingDeskTopSummary(report);
  modeEl.textContent = summary.mode;
  copyEl.textContent = summary.copy;
}

function showLiveView(viewName) {
  document.querySelectorAll(".live-view-panel").forEach((panel) => {
    const isActive = panel.id === `live-view-${viewName}`;
    panel.classList.toggle("hidden", !isActive);
    panel.setAttribute("aria-hidden", isActive ? "false" : "true");
  });
  liveViewButtons.forEach((button) => {
    const active = button.dataset.liveView === viewName;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", active ? "true" : "false");
    button.setAttribute("tabindex", active ? "0" : "-1");
  });
}

function renderPreMarketFocus(report, shadowPositions, selectorLockRows, signals) {
  const target = document.getElementById("premarket-focus");
  const source = document.getElementById("premarket-source");
  if (!target) return;
  if (source) {
    const freshness = report.shadow_snapshot_freshness || {};
    const next = freshness.next_regular_session ? `next ${freshness.next_regular_session}` : "next session unknown";
    const carry = freshness.reason === "no_regular_session_since_report" ? "carry-forward current" : freshness.status || "status unknown";
    source.textContent = `${report.date || "--"} · ${carry} · ${next}`;
  }
  const rows = preMarketFocusRows(report, shadowPositions, selectorLockRows, signals).slice(0, 12);
  target.innerHTML = `
    <table class="data-table premarket-table">
      <thead><tr><th>Priority</th><th>Ticker</th><th>State</th><th>Why ranked here</th><th>Next check</th></tr></thead>
      <tbody>
        ${rows.map((row, index) => `
          <tr class="${escapeHtml(row.rowClass || "")}">
            <td>${escapeHtml(String(index + 1))}</td>
            <td class="ticker">${escapeHtml(row.ticker)}</td>
            <td>${escapeHtml(row.state)}</td>
            <td>${escapeHtml(row.reason)}</td>
            <td>${escapeHtml(row.next)}</td>
          </tr>
        `).join("") || `<tr><td colspan="5">${emptyState("No pre-market focus rows.")}</td></tr>`}
      </tbody>
    </table>
  `;
}

function preMarketFocusRows(report, shadowPositions, selectorLockRows, signals) {
  const held = new Map(shadowPositions.map((row) => [String(row.ticker || "").toUpperCase(), row]));
  const signalByTicker = new Map(signals.map((row) => [String(row.ticker || "").toUpperCase(), row]));
  const rows = [];
  shadowPositions.forEach((position) => {
    const ticker = String(position.ticker || "").toUpperCase();
    const gap = stopGapPct(position);
    const pnl = position.pnl_pct != null ? `${position.pnl_pct > 0 ? "+" : ""}${position.pnl_pct.toFixed(1)}%` : "pnl n/a";
    const stop = effectiveStop(position);
    rows.push({
      ticker,
      sort: 10 + (gap == null ? 50 : gap),
      state: `Open · ${pnl}`,
      reason: gap == null
        ? "Open shadow position; stop gap unavailable."
        : `Open shadow position; stop gap ${gap.toFixed(1)}%, lower gap ranks first.`,
      next: stop == null ? "Confirm stop state" : `Watch stop ${formatValue(stop)}`,
      rowClass: gap != null && gap <= 6 ? "signal-blocked" : "signal-actionable",
    });
  });
  selectorLockRows.forEach((row) => {
    const ticker = String(row.ticker || "").toUpperCase();
    const signal = signalByTicker.get(ticker) || row;
    if (held.has(ticker)) {
      rows.push({
        ticker,
        sort: 220 + Number(row.selector_lock_rank || row.rank || 99),
        state: `${row.selector_lock_bucket || "locked"} · held`,
        reason: "Already held; do not count it as a fresh new-position target.",
        next: signal.initial_probe_block_reason || signal.blocked_reason || "Only consider add if followthrough gate qualifies",
        rowClass: "signal-stale",
      });
      return;
    }
    const dailyScan = row.selector_lock_bucket === "daily_scan";
    rows.push({
      ticker,
      sort: (dailyScan ? 100 : 140) + Number(row.selector_lock_rank || row.rank || 99),
      state: dailyScan ? "Daily scan · not held" : "Retained · not held",
      reason: dailyScan
        ? "Latest selector lock placed it in the active daily scan."
        : "Retained from prior lock window; lower urgency than new daily scan.",
      next: signal.initial_probe_block_reason || signal.blocked_reason || "Wait for regular-session entry gate",
      rowClass: dailyScan ? "signal-actionable" : "",
    });
  });
  rows.sort((a, b) => a.sort - b.sort || a.ticker.localeCompare(b.ticker));
  return rows;
}

function effectiveStop(position) {
  return numberOrNull(position.effective_stop_price ?? position.stop_price ?? position.trailing_stop_level);
}

function stopGapPct(position) {
  const mark = numberOrNull(position.current_mark);
  const stop = effectiveStop(position);
  if (mark == null || stop == null || stop <= 0) return null;
  return (mark / stop - 1) * 100;
}

function numberOrNull(value) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function selectorLockHeader(report) {
  const artifact = report.daily_selector_artifact || {};
  const asOf = artifact.as_of || "unknown date";
  const lock = artifact.selector_lock || {};
  const daily = Array.isArray(lock.daily_scan_symbols) ? lock.daily_scan_symbols.length : 0;
  const retained = Array.isArray(lock.retained_symbols) ? lock.retained_symbols.length : 0;
  return `Selector Lock · ${asOf} · ${daily} daily scan · ${retained} retained`;
}

function currentRunQueueHeader(report, signals) {
  const date = report.date || "current report";
  const shown = signals.length;
  const generated = report.signals_generated ?? "unknown";
  return `Current Run Signal Rows · ${date} · showing ${shown} of ${generated}`;
}

function currentDateIso() {
  return new Date().toISOString().slice(0, 10);
}

function researchEvidenceTickerList(selectorLockRows, signals) {
  const tickers = [];
  [...(selectorLockRows || []), ...(signals || [])].forEach((row) => {
    const ticker = String(row?.ticker || "").toUpperCase();
    if (ticker && !tickers.includes(ticker)) tickers.push(ticker);
  });
  DEFAULT_RESEARCH_EVIDENCE_TICKERS.forEach((ticker) => {
    if (!tickers.includes(ticker)) tickers.push(ticker);
  });
  return tickers.slice(0, 12);
}

function renderResearchEvidencePanelShell(tickers, asOfDate) {
  const panel = document.getElementById("research-evidence-panel");
  const status = document.getElementById("research-evidence-status");
  if (!panel) return;
  if (!tickers.length) {
    if (status) status.textContent = "no ticker selected";
    panel.innerHTML = emptyState("No current ticker available for research evidence.");
    return;
  }
  if (status) status.textContent = `${selectedResearchEvidenceTicker || tickers[0]} · ${asOfDate}`;
  panel.innerHTML = `
    <div class="research-evidence-toolbar">
      ${tickers.map((ticker) => `
        <button
          type="button"
          class="research-evidence-ticker ${ticker === selectedResearchEvidenceTicker ? "active" : ""}"
          data-research-evidence-ticker="${escapeHtml(ticker)}"
        >${escapeHtml(ticker)}</button>
      `).join("")}
    </div>
    <div id="research-evidence-content">${emptyState("Loading research evidence.")}</div>
  `;
  panel.querySelectorAll("[data-research-evidence-ticker]").forEach((button) => {
    button.addEventListener("click", () => {
      selectedResearchEvidenceTicker = String(button.dataset.researchEvidenceTicker || "").toUpperCase();
      renderResearchEvidencePanelShell(tickers, asOfDate);
      loadResearchEvidenceForTicker(selectedResearchEvidenceTicker, asOfDate);
    });
  });
}

async function loadResearchEvidenceForTicker(ticker, asOfDate) {
  const content = document.getElementById("research-evidence-content");
  if (!content || !ticker) return;
  try {
    const payload = await fetchJson(
      `/investment/research-evidence?ticker=${encodeURIComponent(ticker)}&as_of_date=${encodeURIComponent(asOfDate)}`
    );
    content.innerHTML = renderResearchEvidenceSnapshot(payload, ticker);
  } catch (error) {
    content.innerHTML = emptyState(`Research evidence unavailable: ${error.message}`);
  }
}

function renderResearchEvidenceSnapshot(payload, selectedTicker, options = {}) {
  const rows = Array.isArray(payload?.rows) ? payload.rows : [];
  const ticker = String(selectedTicker || "").toUpperCase() || "--";
  const filteredRows = rows.filter((row) => String(row?.ticker || ticker).toUpperCase() === ticker);
  const facts = filteredRows.filter((row) => row.source_family === "finrobot_equity_research");
  const debate = filteredRows.filter((row) => row.source_family === "tradingagents_debate");
  const coverage = payload?.summary?.coverage_by_ticker?.[ticker] || null;
  const note = `<p class="research-evidence-copy">Research evidence is observation-only and cannot change Lester decisions.</p>`;
  if (!filteredRows.length) {
    return `${note}${emptyState(`No research evidence rows for ${ticker}.`)}`;
  }
  return `
    ${note}
    ${renderResearchEvidenceCoverage(coverage)}
    <div class="research-evidence-groups">
      ${renderResearchEvidenceGroup("FinRobot-style facts", facts, ["filing_summary", "financial_snapshot", "valuation_snapshot", "news_context"], options)}
      ${renderResearchEvidenceGroup("TradingAgents-style debate", debate, ["bull_case", "bear_case", "risk_case", "debate_summary"], options)}
    </div>
  `;
}

function renderResearchEvidenceCoverage(coverage) {
  if (!coverage) return "";
  const facts = [
    ["filings", coverage.module_diagnostics?.filing_summary || { status: "missing_source" }],
    ["financials", coverage.module_diagnostics?.financial_snapshot || { status: "missing_source" }],
    ["valuation", coverage.module_diagnostics?.valuation_snapshot || { status: "missing_source" }],
    ["news", coverage.module_diagnostics?.news_context || { status: "missing_source" }],
  ];
  return `
    <div class="research-evidence-coverage">
      <div class="research-evidence-coverage-summary">
        <span>facts fresh=${escapeHtml(String(coverage.fresh_fact_count ?? 0))}</span>
        <span>limited=${escapeHtml(String(coverage.limited_fact_count ?? 0))}</span>
        <span>stale=${escapeHtml(String(coverage.stale_fact_count ?? 0))}</span>
        <span>missing=${escapeHtml(String(coverage.missing_fact_count ?? 0))}</span>
      </div>
      <div class="research-evidence-coverage-grid">
        ${facts.map(([label, module]) => `
          <span class="research-evidence-coverage-chip ${escapeHtml(module.status || "missing_source")}">${escapeHtml(label)}:${escapeHtml(module.status || "missing_source")}</span>
        `).join("")}
      </div>
    </div>
  `;
}

function renderResearchEvidenceGroup(title, rows, order, options = {}) {
  const sorted = [...rows].sort((left, right) => {
    const leftIndex = order.indexOf(left.evidence_type);
    const rightIndex = order.indexOf(right.evidence_type);
    return (leftIndex < 0 ? 99 : leftIndex) - (rightIndex < 0 ? 99 : rightIndex);
  });
  return `
    <section class="research-evidence-group">
      <h4>${escapeHtml(title)}</h4>
      ${sorted.length ? sorted.map((row) => renderResearchEvidenceRow(row, options)).join("") : emptyState(`No ${title} rows.`)}
    </section>
  `;
}

function renderResearchEvidenceRow(row, options = {}) {
  const refs = researchEvidenceSourceRefs(row);
  const provenance = researchEvidenceProvenance(row, refs, options);
  const permissions = row.decision_permission || {};
  const summary = researchEvidenceSummary(row);
  const sourceDiagnostics = renderResearchEvidenceDiagnostics(row, provenance);
  return `
    <article class="research-evidence-row">
      <div class="research-evidence-row-head">
        <strong>${escapeHtml(row.agent_role || "--")}</strong>
        <span>${escapeHtml(row.evidence_type || "--")}</span>
        <span class="research-evidence-status ${escapeHtml(provenance)}">${escapeHtml(provenance)}</span>
        <span class="research-evidence-observation">OBSERVATION_ONLY</span>
      </div>
      <p>${escapeHtml(summary)}</p>
      <div class="research-evidence-meta">
        <span>confidence=${escapeHtml(row.confidence || "--")}</span>
        <span>evidence_quality=${escapeHtml(row.evidence_quality || row.payload?.evidence_quality || "--")}</span>
        <span>as_of=${escapeHtml(row.as_of || "--")}</span>
        <span>generated_at=${escapeHtml(row.generated_at || row.as_of || "--")}</span>
      </div>
      <div class="research-evidence-permissions">
        <span>may_change_signal=${permissions.may_change_signal === true ? "true" : "false"}</span>
        <span>may_change_sizing=${permissions.may_change_sizing === true ? "true" : "false"}</span>
        <span>may_route_order=${permissions.may_route_order === true ? "true" : "false"}</span>
        <span>may_mutate_account=${permissions.may_mutate_account === true ? "true" : "false"}</span>
      </div>
      <div class="research-evidence-sources">
        source_refs: ${refs.length ? refs.map(researchEvidenceSourceLabel).map(escapeHtml).join(" · ") : "none"}
      </div>
      ${sourceDiagnostics}
    </article>
  `;
}

function renderResearchEvidenceDiagnostics(row, provenance) {
  const shouldShow = provenance === "missing_source" || provenance === "limited_source" || row.freshness_status === "limited_source";
  if (!shouldShow) return "";
  const diagnostics = row.diagnostics || {};
  const attempted = Array.isArray(diagnostics.attempted_sources) ? diagnostics.attempted_sources.join(", ") : "--";
  const fallback = row.suggested_fallback || "--";
  const reason = row.source_resolution_reason || "--";
  const repairAttempted = Array.isArray(diagnostics.attempted_sources) && diagnostics.attempted_sources.length ? "yes" : "no";
  return `
    <div class="research-evidence-diagnostics">
      <span>repair_attempted=${escapeHtml(repairAttempted)}</span>
      <span>reason=${escapeHtml(reason)}</span>
      <span>attempted_sources=${escapeHtml(attempted)}</span>
      <span>suggested_next_fallback=${escapeHtml(fallback)}</span>
    </div>
  `;
}

function researchEvidenceSummary(row) {
  if (row.summary) return String(row.summary);
  const payload = row.payload || {};
  if (payload.summary) return String(payload.summary);
  if (payload.capability) return String(payload.capability);
  if (Array.isArray(payload.questions)) return payload.questions.join(" ");
  if (payload.financials?.status) return `Financials ${payload.financials.status}`;
  if (payload.valuation?.status) return `Valuation ${payload.valuation.status}`;
  return "No summary provided.";
}

function researchEvidenceSourceRefs(row) {
  const refs = Array.isArray(row.source_refs) ? row.source_refs : (Array.isArray(row.sources) ? row.sources : []);
  return refs.filter((ref) => ref && typeof ref === "object");
}

function researchEvidenceSourceLabel(ref) {
  const title = ref.title || ref.source || ref.url || "source";
  return ref.url ? `${title} (${ref.url})` : title;
}

function researchEvidenceProvenance(row, refs, options = {}) {
  if (row.freshness_status === "limited_source") return "limited_source";
  if (!refs.length) return "missing_source";
  const now = new Date(options.now || new Date().toISOString());
  const timestamp = new Date(row.generated_at || row.as_of || "");
  const thresholdDays = Number(options.freshnessDays || RESEARCH_EVIDENCE_FRESHNESS_DAYS);
  if (Number.isFinite(timestamp.getTime()) && Number.isFinite(now.getTime())) {
    const ageMs = now.getTime() - timestamp.getTime();
    if (ageMs > thresholdDays * 24 * 60 * 60 * 1000) return "stale";
  }
  return "fresh";
}

function selectorLockGateLabel(row) {
  const retainedSource = row.setup_source === "lock_time_candidates"
    ? `lock ${row.setup_source_as_of || "--"} #${row.selector_lock_original_rank ?? "--"}`
    : null;
  return [
    row.selector_lock_bucket,
    retainedSource,
    row.daily_selected ? "daily selected" : null,
    row.universe_tier,
    row.signal_state,
  ].filter(Boolean).join(" · ");
}

function selectorLockQuoteLabel(row) {
  return [
    row.bid != null ? `bid ${formatValue(row.bid)}` : null,
    row.ask != null ? `ask ${formatValue(row.ask)}` : null,
    row.market_session,
    row.selector_lock_as_of ? `as_of ${row.selector_lock_as_of}` : null,
  ].filter(Boolean).join(" · ") || "selector artifact";
}

function renderDecisionSummary(report, shadowPositions, ordersSinceYesterday, signals) {
  const target = document.getElementById("decision-summary");
  if (!target) return;
  const actionable = signals.filter((row) => row.signal_state === "ACTIONABLE_SMALL_TRADE" && !row.blocked_reason);
  const stale = signals.filter((row) => row.selector_row_fresh === false);
  const fresh = signals.filter((row) => row.selector_row_fresh === true);
  const opened = Number(report.paper_trades_opened || 0);
  const topBlocker = topBlockedReason(report.blocked_reasons);
  const entryWaits = signals.filter((row) => {
    const reason = String(row.initial_probe_block_reason || "");
    return reason.startsWith("buyday_entry_engine") || reason === "buyday_intraday_history_stale_or_missing";
  }).length;
  const paperSummary = report.paper_trading_summary || {};
  const ordersLabel = ordersSinceYesterday.length
    ? `${ordersSinceYesterday.length} ledger row${ordersSinceYesterday.length === 1 ? "" : "s"}`
    : "none";

  target.innerHTML = [
    decisionCard(
      "Current action",
      opened > 0 ? `${opened} paper fill${opened === 1 ? "" : "s"}` : "No new buys",
      actionable.length ? `${actionable.map((row) => row.ticker).join(" / ")} actionable` : "Shadow run is observing or blocked.",
      opened > 0 ? "good" : "neutral",
    ),
    decisionCard(
      "Selector freshness",
      stale.length ? `${stale.length} stale ranks` : `${fresh.length || signals.length} fresh rows`,
      stale.length ? "Stale ranks remain diagnostic only." : "All visible Lester rows carry fresh scorecard payload.",
      stale.length ? "warning" : "good",
    ),
    decisionCard(
      "Paper P&L",
      formatSignedMoney(paperSummary.total_pnl),
      [
        `invested ${formatMoney(paperSummary.open_cost_basis)}`,
        `unreal ${formatSignedMoney(paperSummary.unrealized_pnl)}`,
        `realized ${formatSignedMoney(paperSummary.realized_pnl)}`,
      ].join(" · "),
      Number(paperSummary.total_pnl || 0) >= 0 ? "good" : "warning",
    ),
    decisionCard(
      "Main blocker",
      topBlocker || "none",
      entryWaits ? `${entryWaits} waiting on VWAP/entry quality` : "No dominant blocker in top queue.",
      topBlocker ? "warning" : "good",
    ),
    decisionCard(
      "Decision surface",
      decisionSupportRoleLabel(),
      decisionSupportRoleDetail(report),
      "warning",
    ),
    decisionCard(
      "Exposure",
      `${shadowPositions.length} open`,
      `${ordersLabel} since yesterday. Ledger rows are history, not instructions.`,
      shadowPositions.length ? "neutral" : "good",
    ),
  ].join("");
}

function decisionCard(label, value, detail, tone = "neutral") {
  return `
    <article class="decision-card decision-${escapeHtml(tone)}">
      <span>${escapeHtml(label)}</span>
      <strong>${escapeHtml(value)}</strong>
      <small>${escapeHtml(detail)}</small>
    </article>
  `;
}

function lesterProfileLabel(profile) {
  if (!profile) return "not loaded";
  return profile.profile_version || profile.profile_label || "Lester Engine";
}

function engineRoleLabel(payload) {
  const profile = payload?.lester_engine_profile || {};
  if (payload?.engine_role_label) return payload.engine_role_label;
  if (profile.engine_role_label) return profile.engine_role_label;
  return String(payload?.engine_role || profile.engine_role || "rotation") === "hold_primary_defensive"
    ? "Hold Primary Defensive"
    : "Rotation";
}

function decisionSupportRoleLabel() {
  return DECISION_SUPPORT_ROLE === "hold_primary_defensive"
    ? DECISION_SUPPORT_ROLE_LABEL
    : "Rotation";
}

function decisionSupportRoleDetail(payload) {
  return `Default decision support: hold the pool; selector/router positives stay observation-only, shadow runtime remains ${engineRoleLabel(payload || {})}.`;
}

function lesterSizingLabel(profile) {
  if (!profile) return "not loaded";
  const size = profile.initial_position_pct != null ? `${Math.round(Number(profile.initial_position_pct) * 100)}%` : "--";
  const cap = profile.max_concurrent_positions ?? "--";
  const gross = profile.max_gross_exposure_pct != null ? `${Math.round(Number(profile.max_gross_exposure_pct) * 100)}%` : "--";
  const buys = profile.max_new_buys_per_day ?? "--";
  const tstop = profile.time_stop_days ?? "--";
  const entry = profile.buyday_entry_engine || "--";
  return `cap${cap} · ${size}/pos · gross ${gross} · ${buys}/day · ${entry} · tstop ${tstop}`;
}

function lesterReplayLabel(profile) {
  const summary = profile?.validation_summary;
  if (!summary) return "not loaded";
  return [
    `mean ${formatSignedPercent(Number(summary.mean_return_pct) / 100)}`,
    `median ${formatSignedPercent(Number(summary.median_return_pct) / 100)}`,
    `worst ${formatSignedPercent(Number(summary.worst_return_pct) / 100)}`,
    `dd ${formatSignedPercent(Number(summary.worst_drawdown_pct) / 100)}`,
    `PF ${formatValue(summary.mean_position_profit_factor)}`,
  ].join(" · ");
}

function validationLaneLabel(lanes) {
  if (!lanes || !Array.isArray(lanes.active_lanes)) return "not loaded";
  const primary = lanes.primary_operating_lane || "unknown";
  return `${lanes.status || "DUAL_TRACK"} · primary ${primary.replaceAll("_", " ")}`;
}

function validationGapLabel(lanes) {
  const gap = lanes?.return_gap?.full_method_minus_simplified;
  if (gap == null) return "--";
  return `${formatSignedPercent(gap)} full vs simplified`;
}

function updateShadowStatusPill(shadowPositions, ordersSinceYesterday) {
  const pill = document.getElementById("shadow-status-pill");
  if (!pill) return;
  if (shadowPositions.length > 0) {
    pill.textContent = `${shadowPositions.length} Shadow Position${shadowPositions.length === 1 ? "" : "s"}`;
    return;
  }
  if (ordersSinceYesterday.length > 0) {
    pill.textContent = `${ordersSinceYesterday.length} Shadow Order${ordersSinceYesterday.length === 1 ? "" : "s"}`;
    return;
  }
  pill.textContent = "No Shadow Orders";
}

function toggleShadowLedger() {
  const panel = document.querySelector(".shadow-ledger-panel");
  if (!panel || !shadowLedgerToggle) return;
  const isCollapsed = panel.classList.toggle("ledger-collapsed");
  shadowLedgerToggle.textContent = isCollapsed ? "Expand" : "Compact";
  shadowLedgerToggle.setAttribute("aria-expanded", String(!isCollapsed));
}

function exitReviewByTicker(rows) {
  const result = {};
  if (!Array.isArray(rows)) return result;
  rows.forEach((row) => {
    if (row?.ticker) result[row.ticker] = row;
  });
  return result;
}

function exitReviewAction(review) {
  if (!review) return "SHADOW";
  const decision = String(review.decision || "hold").toUpperCase();
  if (decision === "SELL" || decision === "TRIM") return decision;
  return String(review.trigger || "HOLD").toUpperCase();
}

function exitReviewClass(review) {
  const decision = String(review?.decision || "").toLowerCase();
  if (decision === "sell" || decision === "trim") return "loss-tag";
  return "";
}

function exitReviewLabel(review) {
  if (!review) return null;
  return [
    `exit ${review.trigger || review.decision || "review"}`,
    review.new_stop != null ? `stop ${formatValue(review.new_stop)}` : null,
    review.evidence?.holding_days != null ? `${formatValue(review.evidence.holding_days)}d held` : null,
    review.reason,
  ].filter(Boolean).join(" · ");
}

function shadowShareLabel(row) {
  const quantity = row.quantity ?? row.shares ?? row.share_count;
  if (quantity == null || quantity === "") return null;
  return `${formatValue(quantity)} sh`;
}

function renderRecentOrders(report) {
  const target = document.getElementById("recent-orders");
  if (!target) return;
  const orders = Array.isArray(report.orders_since_yesterday) ? report.orders_since_yesterday : [];
  if (!orders.length) {
    target.innerHTML = emptyState("No shadow orders since yesterday.");
    return;
  }
  target.innerHTML = orders.slice(0, 12).map((row) => `
    <div class="row-item">
      <div>
        <div class="ticker">${escapeHtml(row.ticker || "--")} ${escapeHtml(row.side || "--")}</div>
        <div class="row-meta">${escapeHtml([
          formatTime(row.timestamp),
          row.execution_tier,
          row.deployment_class,
          row.setup_maturity_label ? `${row.setup_maturity_stage || "setup"} ${row.setup_maturity_label}` : null,
          row.initial_position_pct != null ? `${formatPercent(row.initial_position_pct)} size` : null,
          row.simulated_fill_price != null ? `fill ${formatValue(row.simulated_fill_price)}` : null,
          row.paper_trade_id,
        ].filter(Boolean).join(" · "))}</div>
      </div>
      <span class="action-tag">${escapeHtml(row.side || "ORDER")}</span>
    </div>
  `).join("");
}

function renderUniversePlumbing(universe) {
  const target = document.getElementById("universe-plumbing");
  if (!target) return;
  if (!universe || universe.available === false) {
    target.innerHTML = emptyState(universe?.message || "No current universe artifact.");
    return;
  }
  const coverage = universe.coverage_report || {};
  const split = universe.split_report || coverage || {};
  const missingQuote = coverage.missing_by_stage?.quote || [];
  target.innerHTML = [
    metricRow("Dynamic universe", coverage.dynamic_universe_count ?? (universe.universe || []).length),
    metricRow("Core / Extended", `${split.core_universe_count ?? "--"} / ${split.extended_universe_count ?? "--"}`),
    metricRow("Top3 eligible", split.top3_eligible_count ?? "--"),
    metricRow("Watch only", split.watch_only_count ?? "--"),
    metricRow("Price panel", formatPercent(coverage.price_panel_coverage_rate)),
    metricRow("Scorecard", formatPercent(coverage.scorecard_coverage_rate)),
    metricRow("Quote coverage", formatPercent(coverage.shadow_live_quote_coverage_rate)),
    metricRow("Request set", formatPercent(coverage.shadow_live_seen_rate)),
    metricRow("Missing quote", missingQuote.length ? missingQuote.slice(0, 6).join(" / ") : "none"),
  ].join("");
}

function renderLiveNow(report) {
  const signals = Array.isArray(report.recent_signals) ? report.recent_signals : [];
  const latestSignals = signals.slice(0, 5);
  const currentOrders = Array.isArray(report.orders_since_yesterday)
    ? report.orders_since_yesterday.filter((row) => row.timestamp && row.timestamp === report.run_id)
    : [];
  const detecting = latestSignals.map((row) => row.ticker).filter(Boolean);
  const blocked = latestSignals.filter((row) => row.blocked_reason);

  document.getElementById("detecting-now").textContent = detecting.length ? detecting.join(" / ") : "No active scan";
  document.getElementById("detecting-detail").textContent = latestSignals.length
    ? `${latestSignals.length} observations · ${blocked.length} blocked · ${latestSignals.map((row) => `${row.ticker || "--"} ${rankLabel(row)}`).join(" / ")}`
    : "No Phase 13 signal ledger rows yet.";

  if ((report.paper_trades_opened || 0) > 0 && currentOrders.length) {
    document.getElementById("trading-now").textContent = currentOrders.map((row) => `${row.side || "TRADE"} ${row.ticker}`).join(" / ");
    document.getElementById("trading-detail").textContent = currentOrders
      .map((row) => `${formatValue(row.simulated_fill_price)} · ${row.fill_price_source || "paper_fill"} · ${row.setup_maturity_label || "setup n/a"}`)
      .join(" | ");
  } else if ((report.paper_trades_opened || 0) > 0) {
    document.getElementById("trading-now").textContent = `${report.paper_trades_opened} current paper fill${report.paper_trades_opened === 1 ? "" : "s"}`;
    document.getElementById("trading-detail").textContent = "Current run opened paper trades; see paper ledger below.";
  } else {
    document.getElementById("trading-now").textContent = "No active paper fills";
    document.getElementById("trading-detail").textContent = blocked.length
      ? `Latest block: ${blocked[0].blocked_reason}`
      : "Waiting for ACTIONABLE_SMALL_TRADE + valid real-time bid/ask.";
  }
}

function updateMarketDataChip(shadowReport) {
  const signals = Array.isArray(shadowReport?.recent_signals) ? shadowReport.recent_signals : [];
  const latest = signals[signals.length - 1];
  const ageSeconds = latest?.quote_age_seconds ?? latest?.freshness_seconds;
  const lastQuoteUpdate = latest?.last_quote_update ?? shadowReport?.last_quote_update;
  const quoteCadence = shadowReport?.quote_refresh_interval;
  const decisionCadence = shadowReport?.decision_refresh_interval;
  const snapshotSuffix = shadowReport?.shadow_snapshot_stale ? " · snapshot stale" : "";
  if (ageSeconds != null) {
    const cadenceText = quoteCadence && decisionCadence
      ? ` · q${Math.round(Number(quoteCadence) / 60)}m/d${Math.round(Number(decisionCadence) / 60)}m`
      : "";
    brokerSyncChip.textContent = `Schwab quote · ${formatValue(ageSeconds)}s${cadenceText}${snapshotSuffix}`;
    return;
  }
  if (lastQuoteUpdate) {
    brokerSyncChip.textContent = `Schwab quote · ${formatTime(lastQuoteUpdate)}${snapshotSuffix}`;
    return;
  }
  if (latest?.freshness_seconds != null) {
    brokerSyncChip.textContent = `Schwab quote · ${formatValue(latest.freshness_seconds)}s`;
    return;
  }
  brokerSyncChip.textContent = "Schwab market data";
}

function shadowSnapshotLabel(report) {
  const freshness = report?.shadow_snapshot_freshness || {};
  if (freshness.status === "stale") {
    return `STALE · ${formatDateTime(freshness.snapshot_time)} · ${freshness.reason || "snapshot stale"}`;
  }
  if (freshness.status === "current") {
    return `${formatDateTime(freshness.snapshot_time)} · current`;
  }
  const finishedAt = report?.run_metadata?.finished_at || report?.run_metadata?.run_id || report?.run_id;
  if (!finishedAt) return "missing run metadata";
  const runDate = new Date(finishedAt);
  if (Number.isNaN(runDate.getTime())) return String(finishedAt);
  const stale = !sameLocalDate(runDate, new Date());
  return stale ? `STALE · ${formatDateTime(finishedAt)}` : `${formatDateTime(finishedAt)} · current`;
}

function updateSnapshotChip(shadowReport, artifactsPayload) {
  const freshness = shadowReport?.shadow_snapshot_freshness || {};
  if (freshness.status === "stale") {
    updatedChip.textContent = `Shadow stale ${formatDateTime(freshness.snapshot_time)}`;
    return;
  }
  if (freshness.status === "current") {
    updatedChip.textContent = `Shadow run ${formatTime(freshness.snapshot_time)}`;
    return;
  }
  const finishedAt = shadowReport?.run_metadata?.finished_at || shadowReport?.run_metadata?.run_id || shadowReport?.run_id;
  if (finishedAt) {
    const runDate = new Date(finishedAt);
    if (!Number.isNaN(runDate.getTime())) {
      const stale = !sameLocalDate(runDate, new Date());
      updatedChip.textContent = stale ? `Shadow stale ${formatDateTime(finishedAt)}` : `Shadow run ${formatTime(finishedAt)}`;
      return;
    }
  }
  updatedChip.textContent = `Artifacts ${formatTime(artifactsPayload?.generated_at)}`;
}

function updateAutoRefreshChip() {
  const decisionRemaining = Math.max(0, nextRefreshAt - Date.now());
  const quoteRemaining = Math.max(0, nextQuoteRefreshAt - Date.now());
  const remaining = Math.min(decisionRemaining, quoteRemaining);
  const seconds = Math.ceil(remaining / 1000);
  const mm = Math.floor(seconds / 60);
  const ss = String(seconds % 60).padStart(2, "0");
  autoRefreshChip.textContent = remaining === quoteRemaining ? `Quote ${mm}:${ss}` : `Decision ${mm}:${ss}`;
}

function firstAction(brief) {
  const actions = brief.suggested_actions || [];
  if (actions.length) return formatValue(actions[0]);
  const rec = (brief.position_level_recommendations || [])[0];
  if (rec) return `${rec.ticker}: ${rec.recommended_action || "WATCH"}`;
  return "Observe only";
}

function quoteStatus(report) {
  if (!report.available) return "No report";
  if (report.shadow_snapshot_stale) return "Snapshot stale";
  if ((report.signals_generated || 0) === 0) return "No signals";
  if ((report.paper_trades_opened || 0) > 0) return "Executable";
  return "Observed / blocked";
}

function shadowVerdictLabel(report, verdict) {
  if (verdict !== "SHADOW_BLOCKED") return verdict;
  if (!report.available) return "No Shadow Report";
  if ((report.paper_trades_opened || 0) > 0) return "Shadow Buy Opened";
  if ((report.open_positions || 0) > 0) return "No New Shadow Buys";
  return "Shadow Observing";
}

function healthLabel(payload) {
  if (!payload) return "--";
  if (payload.final_verdict) return `${payload.status || "--"} · ${payload.final_verdict}`;
  if (payload.completeness_rate != null) return `${payload.status || "--"} · ${(Number(payload.completeness_rate) * 100).toFixed(0)}%`;
  if (payload.tracked_trade_count != null) return `${payload.status || "--"} · ${payload.tracked_trade_count} trades`;
  return payload.status || "--";
}

function entryPolicyLabel(report) {
  const buyday = report?.buyday_entry_engine;
  const initialProbe = report.initial_probe_rank_mode === "top3" ? "top3" : "first cluster";
  return buyday ? `${buyday} · ${initialProbe}` : initialProbe;
}

function paperLedgerCountLabel(report, shadowPositions = []) {
  const summary = report?.paper_trading_summary || {};
  const opened = summary.position_episode_opened_count ?? summary.buy_trade_count ?? report?.paper_trades_opened ?? 0;
  const closed = summary.position_episode_closed_count ?? summary.closed_trade_count ?? report?.paper_trades_closed ?? 0;
  const open = summary.position_episode_open_count ?? summary.open_positions ?? shadowPositions.length ?? report?.open_positions ?? 0;
  return `${formatValue(opened)} ledger opened · ${formatValue(closed)} closed · ${formatValue(open)} open`;
}

function paperLedgerPnlLabel(report) {
  const summary = report?.paper_trading_summary || {};
  const pnl = summary.total_pnl ?? report?.paper_pnl;
  return [
    formatSignedMoney(pnl),
    `invested ${formatMoney(summary.open_cost_basis ?? 0)}`,
    `unreal ${formatSignedMoney(summary.unrealized_pnl ?? 0)}`,
    `realized ${formatSignedMoney(summary.realized_pnl ?? 0)}`,
  ].join(" · ");
}

function paperLedgerExposureLabel(report, shadowPositions = []) {
  const summary = report?.paper_trading_summary || {};
  const open = summary.position_episode_open_count ?? summary.open_positions ?? shadowPositions.length ?? report?.open_positions ?? 0;
  const openedThisRun = report?.paper_trades_opened ?? 0;
  const closedThisRun = report?.paper_trades_closed ?? 0;
  return `${formatValue(open)} open · this run ${formatValue(openedThisRun)} opened / ${formatValue(closedThisRun)} closed`;
}

function rankLabel(rowOrRank) {
  const row = typeof rowOrRank === "object" && rowOrRank !== null ? rowOrRank : {};
  const value = Number(row.rank ?? rowOrRank);
  if (row.selector_row_fresh === false && Number.isFinite(value)) return `OLD RANK${value}`;
  if (value >= 1 && value <= 3) return `RANK${value}`;
  if (Number.isFinite(value) && row.first_cluster_flag === true) return `RANK${value} · FIRST_CLUSTER`;
  if (Number.isFinite(value)) return `RANK${value}`;
  return "--";
}

function metricRow(label, value) {
  return `<div class="metric-row"><span>${escapeHtml(label)}</span><strong>${escapeHtml(formatValue(value))}</strong></div>`;
}

function signalGateLabel(row) {
  return [
    row.signal_state || "--",
    row.daily_selected === true ? "selected" : null,
    row.universe_tier || null,
    row.selector_row_fresh === false ? "old rank" : null,
  ].filter(Boolean).join(" · ");
}

function signalWhyLabel(row) {
  const confirmation = intradayConfirmationLabel(row);
  const fallback = (
    row.initial_probe_block_reason
    || row.mapping_block_reason
    || row.entry_engine_signal
    || row.blocked_reason
    || "--"
  );
  if (row.paper_trade_created) return "paper_fill";
  if (
    row.mapping_block_reason === "retained_lock_missing_fresh_scorecard_row"
    && row.setup_source === "lock_time_candidates"
  ) {
    return [
      `retained from ${row.setup_source_as_of || "--"}`,
      row.selector_lock_original_rank != null ? `rank ${row.selector_lock_original_rank}` : null,
      "missing fresh scorecard row",
    ].filter(Boolean).join(" · ");
  }
  return [confirmation, fallback].filter(Boolean).join(" · ");
}

function intradayConfirmationLabel(row) {
  if (row?.intraday_confirmation_score == null) return null;
  const score = Number(row.intraday_confirmation_score);
  const total = intradayConfirmationScoreMax(row);
  const bucket = row.intraday_confirmation_bucket || "UNKNOWN";
  const components = row.intraday_confirmation_components || {};
  const missing = Array.isArray(row.intraday_confirmation_missing_components)
    ? row.intraday_confirmation_missing_components.filter((key) => intradayCoreConfirmationKeys().includes(key))
    : [];
  return [
    Number.isFinite(score) ? `Confirm ${score}/${total || 0}` : null,
    bucket,
    components.qqq_above_vwap != null ? `QQQ VWAP ${yesNo(components.qqq_above_vwap)}` : null,
    components.smh_above_vwap != null ? `SMH VWAP ${yesNo(components.smh_above_vwap)}` : null,
    missing.length ? `missing ${missing.slice(0, 3).join(",")}` : null,
  ].filter(Boolean).join(" · ");
}

function yesNo(value) {
  return value === true ? "yes" : value === false ? "no" : "n/a";
}

function intradayCoreConfirmationKeys() {
  return ["reclaim_open", "above_vwap", "qqq_above_vwap", "smh_above_vwap"];
}

function intradayConfirmationScoreMax(row) {
  const explicit = Number(row?.intraday_confirmation_score_max);
  if (Number.isFinite(explicit) && explicit > 0) return explicit;
  const components = row?.intraday_confirmation_components || {};
  const weights = {
    reclaim_open: 2,
    above_vwap: 1,
    qqq_above_vwap: 1,
    smh_above_vwap: 1,
    relative_strength_improving: 1,
    ai_breadth_improving: 1,
    upper_25pct_day_range: 1,
    volume_expansion_on_reclaim: 1,
  };
  return Object.entries(weights).reduce((total, [key, weight]) => (
    components[key] == null ? total : total + weight
  ), 0);
}

function signalRowClass(row) {
  if (row.selector_row_fresh === false) return "signal-stale";
  if (row.signal_state === "ACTIONABLE_SMALL_TRADE" && !row.blocked_reason) return "signal-actionable";
  if (row.blocked_reason) return "signal-blocked";
  return "";
}

function signalTone(row) {
  if (row.selector_row_fresh === false) return "stale";
  if (row.signal_state === "ACTIONABLE_SMALL_TRADE" && !row.blocked_reason) return "good";
  if (row.paper_trade_created) return "good";
  if (row.blocked_reason || row.initial_probe_block_reason || row.mapping_block_reason) return "watch";
  if (String(row.signal_state || "").toUpperCase().includes("WATCH")) return "watch";
  return "neutral";
}

function signalGateMarkup(row, label) {
  return `<span class="semantic-pill tone-${escapeHtml(signalTone(row))}">${escapeHtml(label || "--")}</span>`;
}

function signalWhyMarkup(row) {
  const label = signalWhyLabel(row);
  const tone = signalTone(row);
  return `<span class="reason-copy tone-${escapeHtml(tone)}">${escapeHtml(label)}</span>`;
}

function topBlockedReason(blocked) {
  const entries = Object.entries(blocked || {});
  if (!entries.length) return null;
  entries.sort((a, b) => Number(b[1] || 0) - Number(a[1] || 0));
  return `${entries[0][0]}:${entries[0][1]}`;
}

function evidenceCard(label, value, status) {
  return `
    <section class="evidence-card">
      <span class="row-meta">${escapeHtml(label || "--")}</span>
      <strong>${escapeHtml(formatValue(value))}</strong>
      <span class="status-tag status-${escapeHtml(status || "UNKNOWN")}">${escapeHtml(status || "UNKNOWN")}</span>
    </section>
  `;
}

function summarizeObservation(observation) {
  const explanation = String(observation?.explanation || "").trim();
  if (explanation) {
    const cutIndex = explanation.search(/[.!?]\s/);
    const sentence = cutIndex >= 0 ? explanation.slice(0, cutIndex + 1) : explanation;
    return sentence.length > 180 ? `${sentence.slice(0, 177)}...` : sentence;
  }
  return "No daily observation generated.";
}

function emptyState(text) {
  return `<div class="empty-state">${escapeHtml(text)}</div>`;
}

function metricValue(metric, fallback = "--") {
  return metric && Object.prototype.hasOwnProperty.call(metric, "current_value") ? metric.current_value : fallback;
}

function statusOf(metric) {
  return metric?.status || "UNKNOWN";
}

function formatBlocked(blocked) {
  const entries = Object.entries(blocked || {});
  if (!entries.length) return "none";
  return entries.map(([key, value]) => `${key}:${value}`).join(", ");
}

function formatValue(value) {
  if (value === null || value === undefined || value === "") return "--";
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "object") return JSON.stringify(value);
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(2);
  return String(value);
}

function formatMoney(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "--";
  return number.toLocaleString([], {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: Math.abs(number) >= 1000 ? 0 : 2,
  });
}

function formatSignedMoney(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "--";
  const sign = number > 0 ? "+" : number < 0 ? "-" : "";
  return `${sign}${formatMoney(Math.abs(number))}`;
}

function pnlToneClass(formatted) {
  if (typeof formatted !== "string") return "";
  if (formatted.startsWith("+")) return "pnl-positive";
  if (formatted.startsWith("-")) return "pnl-negative";
  return "";
}

function flagToneClass(value, safeValue) {
  return value === safeValue ? "flag-safe" : "flag-notable";
}

function formatSignedPercent(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "--";
  const sign = number > 0 ? "+" : "";
  return `${sign}${number.toFixed(2)}%`;
}

function formatPercent(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "--";
  return `${(number * 100).toFixed(number === 0 ? 0 : 1)}%`;
}

function formatTime(value) {
  if (!value) return "--";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function formatDateTime(value) {
  if (!value) return "--";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return `${date.toLocaleDateString([], { month: "2-digit", day: "2-digit" })} ${formatTime(value)}`;
}

function sameLocalDate(left, right) {
  return left.getFullYear() === right.getFullYear()
    && left.getMonth() === right.getMonth()
    && left.getDate() === right.getDate();
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}
