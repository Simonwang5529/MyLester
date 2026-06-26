const refreshButton = document.getElementById("refresh-button");
const runShadowButton = document.getElementById("run-shadow-button");
const runBuydayButton = document.getElementById("run-buyday-button");
const updatedChip = document.getElementById("updated-chip");
const brokerSyncChip = document.getElementById("broker-sync-chip");
const autoRefreshChip = document.getElementById("auto-refresh-chip");
const shadowLedgerToggle = document.getElementById("shadow-ledger-toggle");
const liveViewButtons = document.querySelectorAll("[data-live-view]");
const AUTO_REFRESH_MS = 900000;
const QUOTE_REFRESH_MS = 60000;
let nextRefreshAt = Date.now() + AUTO_REFRESH_MS;
let nextQuoteRefreshAt = Date.now() + QUOTE_REFRESH_MS;
let shadowRunInFlight = false;
let lastAiInfraView = null;
let lastShadowReport = null;
const DECISION_SUPPORT_ROLE = "hold_primary_defensive";
const DECISION_SUPPORT_ROLE_LABEL = "Hold Primary Defensive";

refreshButton.addEventListener("click", () => loadDashboard(true));
if (runShadowButton) {
  runShadowButton.addEventListener("click", runShadow);
}
if (runBuydayButton) {
  runBuydayButton.addEventListener("click", runBuydaySameStart);
}
if (shadowLedgerToggle) {
  shadowLedgerToggle.addEventListener("click", toggleShadowLedger);
}
liveViewButtons.forEach((button) => {
  button.addEventListener("click", () => showLiveView(button.dataset.liveView || "premarket"));
});
document.querySelectorAll("[data-collapse-toggle]").forEach((button) => {
  button.addEventListener("click", () => toggleCollapsible(button));
});
loadDashboard(false);
loadAiInfraMonitor();
setInterval(() => loadDashboard(false), AUTO_REFRESH_MS);
setInterval(refreshQuoteCache, QUOTE_REFRESH_MS);
setInterval(updateAutoRefreshChip, 1000);

// AI Infra Opportunity Monitor (observation-only). Reads /ai-infra-monitor,
// organized by router_queue + theme. No buy/sell, no sizing, no broker.
const AIINFRA_QUEUES = {
  actionable_now: ["Actionable Now", "#2f81f7"],
  entry_ready_pullback: ["Entry-Ready Pullback", "#2ea043"],
  structural_pullback_watch: ["Structural Pullback Watch", "#d29922"],
  extended_do_not_chase: ["Extended Momentum Risk", "#f85149"],
  no_current_edge: ["No Current Edge", "#6e7681"],
};

function aiinfraEsc(value) {
  return String(value == null ? "" : value).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
}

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

function queueTickers(aiInfraView, queueName, limit = 3) {
  const queue = (Array.isArray(aiInfraView?.queues) ? aiInfraView.queues : []).find((row) => row?.queue === queueName);
  return (Array.isArray(queue?.tickers) ? queue.tickers : [])
    .map((row) => String(row?.ticker || "").toUpperCase())
    .filter(Boolean)
    .slice(0, limit);
}

function regimeRead(regime) {
  const value = String(regime || "").trim().toLowerCase().replaceAll("_", " ");
  if (!value || value === "unknown") return "market-regime feed is unavailable; use hold-primary-defensive until refreshed";
  if (value === "risk on") return "market regime is risk-on";
  if (value === "risk off") return "market regime is risk-off";
  return `market regime is ${value}`;
}

function regimeBadge(aiInfraView) {
  const value = String(aiInfraView?.journal?.regime || aiInfraView?.market_regime || "").trim();
  if (!value || value.toLowerCase() === "unknown") return "Regime feed unavailable";
  return value.replaceAll("_", " ");
}

function queueRead(aiInfraView, queueName, label, limit = 5) {
  const tickers = queueTickers(aiInfraView, queueName, limit);
  return tickers.length ? `${label}: ${tickers.join(", ")}.` : `${label}: none.`;
}

function aiInfraDecisionDraft(aiInfraView) {
  const journal = aiInfraView?.journal || {};
  const decision = journal.human_recorded
    ? (journal.human_decision || {})
    : (journal.assistant_decision || {});
  const action = String(decision.action || (journal.drafted_by_assistant ? "AI_DRAFT" : "HOLD")).replaceAll("_", " ");
  const rationale = String(decision.rationale || "").trim();
  const source = journal.human_recorded
    ? "human journal"
    : (journal.draft_source || decision.source || (journal.drafted_by_assistant ? "assistant draft" : "standing policy"));
  return {
    action,
    rationale,
    source,
  };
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

function aiInfraOpsSummary(aiInfraView, report, { label = "AI daily operations" } = {}) {
  const backend = aiInfraView?.daily_operations_summary || {};
  const runtimeLabel = engineRoleLabel(report || {});
  const journal = aiInfraView?.journal || {};
  const opened = Number(report?.paper_trades_opened || 0);
  const openPositions = Number(report?.open_positions || Object.keys(report?.shadow_positions || {}).length || 0);
  const pullbacks = (Array.isArray(journal.entry_ready_pullback) ? journal.entry_ready_pullback : queueTickers(aiInfraView, "entry_ready_pullback", 5))
    .map((ticker) => String(ticker || "").toUpperCase())
    .filter(Boolean)
    .slice(0, 5);
  const draft = aiInfraDecisionDraft(aiInfraView);
  const paperRead = opened > 0
    ? `${opened} paper trade${opened === 1 ? "" : "s"} opened in this snapshot; email notification is tracked in the paper-trade lane.`
    : "No new paper buys opened in this snapshot.";
  const pullbackRead = pullbacks.length
    ? `Entry-ready pullbacks to observe: ${pullbacks.join(", ")}.`
    : "No entry-ready pullback names are emphasized.";
  const rationaleRead = draft.rationale ? `AI/journal rationale: ${draft.rationale}` : "AI/journal rationale: standing hold-primary-defensive policy.";
  if (backend && backend.copy) {
    const source = backend.source || draft.source || "daily_operations_summary";
    const model = backend.model ? ` · ${backend.model}` : "";
    return {
      title: label,
      mode: `${decisionSupportRoleLabel()} · ${String(backend.action || draft.action || "HOLD").replaceAll("_", " ")}`,
      copy: [
        `${label}: ${backend.copy}`,
        `${paperRead} ${openPositions} shadow position${openPositions === 1 ? "" : "s"} ${openPositions === 1 ? "remains" : "remain"} open.`,
        parallelLaneOpsRead(report),
        `Shadow runtime remains ${runtimeLabel}.`,
        `Summary source: ${source}${model}.`,
      ].join(" "),
    };
  }
  return {
    title: label,
    mode: `${decisionSupportRoleLabel()} · ${draft.action}`,
    copy: [
      `${label}: ${regimeRead(journal.regime || aiInfraView?.market_regime)}.`,
      `${paperRead} ${openPositions} shadow position${openPositions === 1 ? "" : "s"} ${openPositions === 1 ? "remains" : "remain"} open.`,
      parallelLaneOpsRead(report),
      `Decision surface stays hold-primary-defensive: hold the pool, make paper-trade observations only, and let coarse risk controls dominate; shadow runtime remains ${runtimeLabel}.`,
      queueRead(aiInfraView, "actionable_now", "Router-positive observation names"),
      pullbackRead,
      queueRead(aiInfraView, "extended_do_not_chase", "Extended momentum / chase-risk names"),
      "Extended Momentum Risk is a volatility/chase-risk label, not a bearish forecast.",
      rationaleRead,
      `Summary source: ${draft.source}.`,
    ].join(" "),
  };
}

function aiInfraTopSummary(aiInfraView, report) {
  return aiInfraOpsSummary(aiInfraView, report, { label: "AI Infra operations summary" });
}

function aiInfraQueueMeta(queueName) {
  return AIINFRA_QUEUES[queueName] || [queueName || "Unknown", "#6e7681"];
}

function aiInfraTickerCard(t) {
  const setup = t.setup_family || t.setup_state || "unclassified";
  const quality = t.setup_quality_score != null ? `q ${formatValue(t.setup_quality_score)}` : null;
  const rank = t.source_rank != null ? `<span class="aiinfra-card-rank">Lester #${aiinfraEsc(t.source_rank)}</span>` : "";
  return `
    <div class="aiinfra-card">
      <div class="aiinfra-card-head">
        <strong>${aiinfraEsc(t.ticker)}</strong>
        <span>${aiinfraEsc(t.theme_family)}</span>
        ${rank}
      </div>
      <div class="aiinfra-card-meta">${aiinfraEsc([setup, t.setup_subtype, quality].filter(Boolean).join(" · "))}</div>
      <div class="aiinfra-card-meta">${aiinfraEsc([t.stage_state, `entry:${t.entry_quality}`, `ext:${t.extension_risk}`, `risk:${t.risk_quality}`].filter(Boolean).join(" · "))}</div>
      <div class="aiinfra-card-reasons">${(t.reasons || []).slice(0, 3).map(aiinfraEsc).join(" · ")}</div>
    </div>
  `;
}

function renderAiInfraQueueColumns(view) {
  return (view.queues || []).map((q) => {
    const [label, color] = aiInfraQueueMeta(q.queue);
    const body = (q.tickers || []).slice(0, 8).map(aiInfraTickerCard).join("") || "<div class='empty-copy'>--</div>";
    return `
      <section class="aiinfra-queue" style="--queue-color:${color}">
        <h3>${aiinfraEsc(label)} <span>${q.count}</span></h3>
        ${body}
      </section>
    `;
  }).join("");
}

function renderAiInfraPlaybook(view) {
  const rows = Array.isArray(view?.swing_trader?.playbook) ? view.swing_trader.playbook : [];
  if (!rows.length) return emptyState("No setup-first playbook rows in the current snapshot.");
  return `
    <table class="data-table setup-playbook-table">
      <thead><tr><th>Ticker</th><th>Queue</th><th>Setup</th><th>Trigger discipline</th><th>Invalidation</th></tr></thead>
      <tbody>
        ${rows.slice(0, 12).map((row) => {
          const plan = row.trade_plan || {};
          const [label] = aiInfraQueueMeta(row.router_queue);
          const isEntryReady = row.router_queue === "entry_ready_pullback";
          return `
            <tr class="${isEntryReady ? "playbook-entry-ready" : ""}">
              <td class="ticker">${aiinfraEsc(row.ticker)}<div class="row-meta">${aiinfraEsc(row.theme_family)}</div></td>
              <td>${aiinfraEsc(label)}<div class="row-meta">${aiinfraEsc(plan.posture || "")}</div></td>
              <td>${aiinfraEsc(plan.setup_family || row.setup_family || row.setup_state || "--")}<div class="row-meta">${aiinfraEsc(row.setup_subtype || "")}</div></td>
              <td>${aiinfraEsc(plan.trigger || "--")}<div class="row-meta">${aiinfraEsc(plan.expected_hold || "")}</div></td>
              <td>${aiinfraEsc(plan.invalidation || "--")}</td>
            </tr>
          `;
        }).join("")}
      </tbody>
    </table>
  `;
}

function renderAiInfraSetupResearch(view) {
  const research = view?.setup_research || {};
  const rows = Array.isArray(research.families) ? research.families : [];
  const status = research.current_honest_status || {};
  const honestRead = [
    status.primary_hypothesis ? `Current hypothesis: ${String(status.primary_hypothesis).replaceAll("_", " ")}.` : null,
    status.positive_evidence_status ? `Positive evidence: ${String(status.positive_evidence_status).replaceAll("_", " ")}.` : null,
    status.negative_filter_read || null,
    status.label_correction || null,
    status.survivorship_warning || null,
  ].filter(Boolean).join(" ");
  const body = rows.map((row) => `
    <tr>
      <td>${aiinfraEsc(row.setup_family)}</td>
      <td>${aiinfraEsc(row.day_count ?? "--")}</td>
      <td>${aiinfraEsc(row.candidate_count ?? "--")}</td>
      <td>${aiinfraEsc(row.selected_count ?? "--")}</td>
      <td>${aiinfraEsc(row.rejected_winner_count ?? "--")}</td>
      <td>${aiinfraEsc(formatAlphaPercent(row.avg_fwd_5d_alpha_vs_qqq))}</td>
      <td>${aiinfraEsc(formatAlphaPercent(row.avg_fwd_10d_alpha_vs_qqq))}</td>
    </tr>
  `).join("");
  return `
    ${honestRead ? `<p class="aiinfra-command-detail setup-honest-read">${aiinfraEsc(honestRead)}</p>` : ""}
    <p class="section-note">${aiinfraEsc(research.promotion_gate || "Setup family remains measurement-only.")}</p>
    <table class="data-table setup-evidence-table">
      <thead><tr><th>Setup</th><th>Days</th><th>Candidates</th><th>Selected</th><th>Rejected winners</th><th>5d alpha</th><th>10d alpha</th></tr></thead>
      <tbody>${body || `<tr><td colspan="7">${emptyState("No setup-family attribution artifact.")}</td></tr>`}</tbody>
    </table>
  `;
}

function renderMomentumExceptionWatch(view) {
  const watch = view?.momentum_exception_watch || {};
  const rows = Array.isArray(watch.rows) ? watch.rows : [];
  const body = rows.map((row) => `
    <tr>
      <td class="ticker">${aiinfraEsc(row.ticker || "--")}</td>
      <td>${aiinfraEsc(row.source_rank ?? "--")}</td>
      <td>${aiinfraEsc(String(row.setup_state || "--").replaceAll("_", " "))}</td>
      <td>${aiinfraEsc(row.extension_risk || "--")}</td>
      <td>${aiinfraEsc(row.router_queue || "--")}</td>
      <td>${aiinfraEsc(row.reason || "observation only")}</td>
    </tr>
  `).join("");
  return `
    <section class="quiet-panel aiinfra-section">
      <div class="panel-title-row">
        <h3>Momentum Exception Watch</h3>
        <span class="section-note">${aiinfraEsc(watch.status || "observation_only")} · no buy permission</span>
      </div>
      <p class="section-note">${aiinfraEsc(watch.purpose || "Track extended runners separately from v1 pullback validation.")}</p>
      <table class="data-table">
        <thead><tr><th>Ticker</th><th>Rank</th><th>Setup</th><th>Extension</th><th>Queue</th><th>Read</th></tr></thead>
        <tbody>${body || `<tr><td colspan="6">${emptyState("No extended momentum runners in this snapshot.")}</td></tr>`}</tbody>
      </table>
    </section>
  `;
}

function renderAiInfraReplayEvidence(view) {
  const replay = view?.setup_first_replay || {};
  const runs = Array.isArray(replay.runs) ? replay.runs : [];
  if (!runs.length) {
    return `
      <section class="quiet-panel aiinfra-section aiinfra-replay-panel">
        <div class="panel-title-row">
          <h3>Pool74 Replay Evidence</h3>
          <span class="section-note">not generated</span>
        </div>
        ${emptyState("Run Pool74 membership replay to populate this panel.")}
      </section>
    `;
  }
  const membership = replay.membership_summary || {};
  const firstCounts = membership.active_count_on_first_trading_day || {};
  const lastCounts = membership.active_count_on_last_trading_day || {};
  const cards = runs.map((run) => `
    <article class="aiinfra-replay-card ${run.membership_mode === "pit_confirmed" ? "pit" : "recon"}">
      <div class="aiinfra-replay-head">
        <span>${aiinfraEsc(run.membership_mode)}</span>
        <span class="aiinfra-replay-raw">raw ${aiinfraEsc(formatPercent(run.portfolio_total_return))}</span>
      </div>
      <div class="aiinfra-edge-read">
        <strong>${aiinfraEsc(formatSignedPercent((Number(run.return_vs_gross_matched_buy_hold || 0)) * 100))}</strong>
        <span>per-exposure vs gross-matched buy-hold — capital efficiency only; drawdown not improved once exposure is matched.</span>
      </div>
      <div class="aiinfra-drawdown-read ${run.drawdown_improved_vs_gross_matched ? "good" : "bad"}">
        <strong>${aiinfraEsc(formatSignedPercent((Number(run.maxdd_vs_gross_matched_buy_hold || 0)) * 100))}</strong>
        <span>same-exposure maxDD diff vs pool</span>
      </div>
      <div class="aiinfra-replay-metrics">
        <span>${aiinfraEsc(run.snapshot_count ?? "--")} days</span>
        <span>${aiinfraEsc(run.unique_ticker_count ?? "--")} tickers</span>
        <span>DD ${aiinfraEsc(formatPercent(run.portfolio_max_drawdown))}</span>
        <span>${aiinfraEsc(run.trade_count ?? "--")} trades</span>
        <span>win ${aiinfraEsc(formatPercent(run.win_rate))}</span>
        <span>PF ${aiinfraEsc(formatValue(run.profit_factor))}</span>
      </div>
      <p>${aiinfraEsc(run.interpretation || "")}</p>
    </article>
  `).join("");
  const limit = (Array.isArray(replay.honest_limits) ? replay.honest_limits : []).slice(0, 2).join(" ");
  return `
    <section class="quiet-panel aiinfra-section aiinfra-replay-panel">
      <div class="panel-title-row">
        <h3>Pool74 Replay Evidence</h3>
        <span class="section-note">${aiinfraEsc(replay.requested_window?.start || "--")} -&gt; ${aiinfraEsc(replay.requested_window?.end || "--")}</span>
      </div>
      <div class="aiinfra-replay-verdict">
        <strong>Capital-efficiency observation — not promotion-grade</strong>
        <span>Per-unit-exposure return only · single path · unpowered · drawdown not improved at matched exposure · price_listed carries survivorship.</span>
        <code>${aiinfraEsc(replay.edge_audit_verdict || replay.evidence_grade || "reconstruction")}</code>
      </div>
      <div class="aiinfra-replay-strip">
        <div>
          <span>Window</span>
          <strong>${aiinfraEsc(replay.requested_window?.start || "--")} -> ${aiinfraEsc(replay.requested_window?.end || "--")}</strong>
        </div>
        <div>
          <span>Active on first day</span>
          <strong>price ${aiinfraEsc(firstCounts.price_listed ?? "--")} · PIT ${aiinfraEsc(firstCounts.pit_confirmed ?? "--")}</strong>
        </div>
        <div>
          <span>Active on last day</span>
          <strong>price ${aiinfraEsc(lastCounts.price_listed ?? "--")} · PIT ${aiinfraEsc(lastCounts.pit_confirmed ?? "--")}</strong>
        </div>
      </div>
      <div class="aiinfra-replay-grid">${cards}</div>
      <p class="aiinfra-replay-limit">Selection-only audit: ${aiinfraEsc(replay.selection_audit_verdict || "not generated")}.</p>
      <p class="aiinfra-replay-limit">${aiinfraEsc(replay.edge_audit_promotion_status || "promotes_nothing_without_out_of_sample_powered_evidence")}</p>
      <p class="aiinfra-replay-limit">${aiinfraEsc(limit || "Replay evidence is diagnostic, not promotion-grade selector proof.")}</p>
    </section>
  `;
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

  const buydaySameStart = report?.buyday_entry_challenger?.same_start_comparison || null;
  const buydayAudit = report?.buyday_entry_challenger?.relaxation_audit || null;
  const cards = lanes.map((lane) => renderParallelSelectorAccountCard(
    lane,
    lanePayloads[lane.lane] || {},
    { buydaySameStart, buydayAudit }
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

function renderParallelSelectorAccountCard(def, accountPayload, context = {}) {
  const payload = normalizeParallelSelectorAccountPayload(def, accountPayload || {});
  const tone = selectorAccountTone(payload);
  const accountStartAt = payload.accountStartAt ? formatDateTimeCompact(payload.accountStartAt) : "";
  const blockedReasonHtml = renderParallelSelectorAccountBlockedReasons(payload.blockedReasons);
  const positionHtml = renderParallelSelectorAccountRows("Latest shadow positions", payload.latestShadowPositions, formatParallelSelectorPositionRow);
  const tradeHtml = renderParallelSelectorAccountRows("Latest paper trades", payload.latestShadowPaperTrades, formatParallelSelectorPaperTradeRow);
  const notificationHtml = renderParallelSelectorAccountRows("Trade email notifications", payload.tradeEmailNotifications, formatParallelSelectorEmailNotificationRow);
  const buydayGateHtml = payload.lane === "lester_v1" ? renderBuydaySameStartGate(context.buydaySameStart, context.buydayAudit) : "";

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
        <span class="selector-account-primary-metric">Ledger P&L: ${escapeHtml(payload.paperPnl)}</span>
      </div>
      <div class="selector-account-meta selector-account-pnl-detail">
        <span>This run events: ${escapeHtml(payload.paperTradesOpenedThisRun)} opened · ${escapeHtml(payload.paperTradesClosedThisRun)} closed</span>
        <span>Ledger fills: ${escapeHtml(payload.cumulativeBuys)} buy · ${escapeHtml(payload.cumulativeClosed)} sell</span>
        <span>Buy notional: ${escapeHtml(payload.cumulativeBuyNotional)}</span>
      </div>
      <div class="selector-account-meta selector-account-pnl-detail">
        <span>Invested: ${escapeHtml(payload.invested)}</span>
        <span>Unreal: ${escapeHtml(payload.unrealizedPnl)}</span>
        <span>Realized: ${escapeHtml(payload.realizedPnl)}</span>
      </div>
      <div class="selector-account-meta">
        <span>Daily verdict: ${escapeHtml(payload.dailyVerdict)}</span>
        <span>Run id: ${escapeHtml(payload.runId || "--")}</span>
      </div>
      <div class="selector-account-section">
        <div class="selector-account-section-title">Blocked reason distribution</div>
        <div class="selector-chip-grid">
          ${blockedReasonHtml}
        </div>
      </div>
      ${buydayGateHtml}
      ${positionHtml}
      ${tradeHtml}
      ${notificationHtml}
    </article>
  `;
}

function renderBuydaySameStartGate(sameStart, audit) {
  if (!sameStart || sameStart.available === false) {
    const readiness = sameStart?.readiness || {};
    const reason = sameStart?.comparison_start_source || sameStart?.interpretation || readiness.status || "same_start_unavailable";
    const next = readiness.next_observation_time ? `Next observation ${formatTime(readiness.next_observation_time)}` : "";
    const collectorLabel = buydayCollectorLabel(readiness.collector);
    const auditLabel = buydayAuditLabel(audit);
    const policyLabel = buydayPolicyContractLabel(readiness.policy_contract);
    return `
      <div class="selector-account-section buyday-gate-panel">
        <div class="selector-account-section-title">Buyday v1 Gate</div>
        ${policyLabel ? `<div class="selector-account-empty">${escapeHtml(policyLabel)}</div>` : ""}
        <div class="selector-account-empty">${escapeHtml(reason)}${next ? ` · ${escapeHtml(next)}` : ""}</div>
        <div class="selector-account-empty">${escapeHtml(collectorLabel)}</div>
        ${auditLabel ? `<div class="selector-account-empty">${escapeHtml(auditLabel)}</div>` : ""}
      </div>
    `;
  }
  const gate = sameStart.promotion_gate || {};
  const challenger = sameStart.challenger || {};
  const deltas = sameStart.deltas || {};
  const failed = Array.isArray(gate.failed_checks) ? gate.failed_checks : [];
  const status = String(gate.status || "insufficient_paper_evidence");
  const statusTone = status.includes("candidate") ? "good" : "warning";
  const collectorLabel = buydayCollectorLabel(sameStart.readiness?.collector);
  const auditLabel = buydayAuditLabel(audit);
  const policyLabel = buydayPolicyContractLabel(sameStart.readiness?.policy_contract);
  return `
    <div class="selector-account-section buyday-gate-panel">
      <div class="selector-account-section-title">
        <span>Buyday v1 Gate</span>
        <span class="buyday-gate-status ${statusTone}">${escapeHtml(status)}</span>
      </div>
      <div class="buyday-gate-metrics">
        <span>Days ${escapeHtml(formatValue(challenger.trading_day_count ?? 0))}/${escapeHtml(formatValue(gate.min_trading_days_required ?? 5))}</span>
        <span>v1 buys ${escapeHtml(formatValue(challenger.buy_count ?? 0))}/${escapeHtml(formatValue(gate.min_challenger_buys_required ?? 3))}</span>
        <span>P&L delta ${escapeHtml(formatSignedMoney(deltas.total_pnl_delta ?? 0))}</span>
        <span>Losing episodes ${escapeHtml(formatValue(challenger.losing_episode_count ?? 0))}</span>
        <span>Worst episode ${escapeHtml(formatSignedMoney(challenger.worst_episode_pnl ?? 0))}</span>
        <span>${escapeHtml(collectorLabel)}</span>
        ${policyLabel ? `<span>${escapeHtml(policyLabel)}</span>` : ""}
        ${auditLabel ? `<span>${escapeHtml(auditLabel)}</span>` : ""}
      </div>
      <div class="selector-chip-grid buyday-gate-failed">
        ${failed.length
          ? failed.map((item) => `<span class="selector-chip">${escapeHtml(String(item).replaceAll("_", " "))}</span>`).join("")
          : `<span class="selector-chip">gate checks passed for paper review</span>`}
      </div>
    </div>
  `;
}

function buydayCollectorLabel(collector) {
  if (!collector || typeof collector !== "object") return "Collector unknown";
  if (collector.running) {
    return `Collector running${collector.pid ? ` · PID ${collector.pid}` : ""}`;
  }
  return `Collector ${collector.launchctl_state || "unknown"}`;
}

function buydayAuditLabel(audit) {
  if (!audit || audit.available === false) return "";
  const best = audit.best_policy || "policy";
  const windows = audit.tested_windows != null ? `${formatValue(audit.positive_windows ?? 0)}/${formatValue(audit.tested_windows)} positive windows` : "";
  const lift = audit.min_return_pp_vs_current != null && audit.avg_return_pp_vs_current != null
    ? `return lift min ${formatValue(audit.min_return_pp_vs_current)}pp · avg ${formatValue(audit.avg_return_pp_vs_current)}pp`
    : "";
  const downside = audit.worst_challenger_only_episode_pnl != null
    ? `worst added ${formatSignedMoney(audit.worst_challenger_only_episode_pnl)}`
    : "";
  return [`Replay pick ${best}`, windows, lift, downside].filter(Boolean).join(" · ");
}

function buydayPolicyContractLabel(contract) {
  if (!contract || typeof contract !== "object") return "";
  const baseline = contract.baseline || {};
  const challenger = contract.challenger || {};
  const left = baseline.buyday_entry_engine || "v0";
  const right = challenger.profile || challenger.buyday_entry_engine || "v1";
  return `Policy race ${left} vs ${right}`;
}

function normalizeParallelSelectorAccountPayload(def, payload) {
  const normalized = payload?.daily_report && typeof payload.daily_report === "object"
    ? payload.daily_report
    : (payload || {});
  const summary = normalized.paper_trading_summary || {};
  const positions = normalizeParallelSelectorRows(normalized.shadow_positions);
  const paperTrades = normalizeParallelSelectorRows(normalized.shadow_paper_trades)
    .concat(normalizeParallelSelectorRows(normalized.recent_paper_trades));
  const buyPaperTrades = paperTrades.filter((row) => String(row?.side || row?.action || "").toUpperCase() === "BUY").length;
  const sellPaperTrades = paperTrades.filter((row) => String(row?.side || row?.action || "").toUpperCase() === "SELL").length;
  const dailyVerdict = String(normalized.daily_verdict || normalized.daily_verdict_note || "RUNNING");
  const blockedReasons = Array.isArray(normalized.blocked_reasons) ? normalized.blocked_reasons : (normalized.blocked_reasons || {});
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
  if (verdict.includes("block") || verdict.includes("error") || verdict.includes("waiting")) return "warning";
  if (verdict.includes("ready") || verdict.includes("enabled") || verdict.includes("running")) return "good";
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

function formatAlphaPercent(value) {
  if (value == null) return "--";
  const number = Number(value);
  if (!Number.isFinite(number)) return "--";
  return formatSignedPercent(number * 100);
}

function renderAiInfraThemeRows(view) {
  return (view.themes || []).map((t) =>
    `<tr class="${t.crowded ? "signal-blocked" : ""}"><td>${aiinfraEsc(t.theme_family)}</td><td>${t.total}</td><td>${Math.round(t.extended_share * 100)}% extended</td></tr>`
  ).join("");
}

function tradingDeskTopSummary(report, aiInfraView) {
  return aiInfraOpsSummary(aiInfraView, report, { label: "Trading Desk AI operations summary" });
}

async function fetchAiInfraView() {
  try {
    const view = await fetchJson("/ai-infra-monitor");
    lastAiInfraView = view;
    return view;
  } catch (_error) {
    lastAiInfraView = null;
    return null;
  }
}

async function loadAiInfraMonitor() {
  const root = document.getElementById("aiinfra-root");
  if (!root) return;
  const pill = document.getElementById("aiinfra-status");
  try {
    const view = lastAiInfraView || await fetchAiInfraView();
    if (!view) throw new Error("AI Infra monitor unavailable");
    if (pill) pill.textContent = `${view.as_of} · ${regimeBadge(view)} · ${view.coverage?.ticker_count || 0} names`;
    const j = view.journal || {};
    const jDraft = j.assistant_decision || {};
    const topSummary = aiInfraTopSummary(view, lastShadowReport || {});
    const entryReady = queueTickers(view, "entry_ready_pullback") || [];
    const jCardValue = j.human_recorded ? "Recorded" : (j.drafted_by_assistant ? `AI · ${aiinfraEsc(jDraft.action)}` : "—");
    const selectorSource = String(view.sources?.selector_artifact || "").split("/").slice(-2).join("/");
    const positioning = view.product_positioning || {};
    root.innerHTML = `
      <section class="aiinfra-command">
        <div class="panel-title-row">
          <h3>${aiinfraEsc(topSummary.title)}</h3>
          <span class="section-note">${aiinfraEsc(topSummary.mode)}</span>
        </div>
        <div class="aiinfra-hero-line">
          <span class="aiinfra-hero-stance">${aiinfraEsc(regimeBadge(view))} · ${aiinfraEsc(decisionSupportRoleLabel())}</span>
          ${entryReady.length
            ? `<span class="aiinfra-hero-label">Entry-ready</span>${entryReady.map((t) => `<span class="aiinfra-chip">${aiinfraEsc(t)}</span>`).join("")}`
            : `<span class="aiinfra-hero-none">No entry-ready names today</span>`}
        </div>
        <p class="aiinfra-command-detail">${aiinfraEsc(topSummary.copy)}</p>
      </section>
      <div class="aiinfra-guardrail">AI-infra / setup-first is the product interface and research unit. Phase13 remains the execution base. Score/rank is auxiliary context only. No buy/sell, no sizing, no broker.</div>
      <section class="decision-summary-grid aiinfra-snapshot-grid">
        ${decisionCard("Primary interface", "Setup-first swing desk", "Setup family groups candidates and evidence.", "good")}
        ${decisionCard("Execution base", "Phase13 preserved", "Actual selection/execution path is unchanged.", "neutral")}
        ${decisionCard("Score / rank", "Auxiliary only", selectorSource || "selector artifact", "warning")}
        ${decisionCard("Forward evidence", "Measurement only", "Not an execution rule.", "neutral")}
        ${decisionCard("Coverage", String(view.coverage?.ticker_count || 0), `${view.coverage?.missing_theme_family_count || 0} missing theme tags`, view.coverage?.missing_theme_family_count ? "warning" : "good")}
        ${decisionCard("Journal", jCardValue, j.as_of ? `journal ${j.as_of}` : "no journal row yet", j.human_recorded ? "good" : "neutral")}
      </section>
      ${renderAiInfraReplayEvidence(view)}
      <section class="quiet-panel aiinfra-section">
        <div class="panel-title-row">
          <h3>Setup-First Swing Playbook</h3>
          <span class="section-note">${aiinfraEsc(view.swing_trader?.claim_scope || "observation only")}</span>
        </div>
        <div class="data-table-wrap">${renderAiInfraPlaybook(view)}</div>
      </section>
      ${renderMomentumExceptionWatch(view)}
      <section class="quiet-panel aiinfra-section">
        <div class="panel-title-row">
          <h3>Queue Board</h3>
          <span class="section-note">${aiinfraEsc(view.as_of || "--")} · ${aiinfraEsc(regimeBadge(view))}</span>
        </div>
        <div class="aiinfra-queues">${renderAiInfraQueueColumns(view)}</div>
      </section>
      <section class="subgrid aiinfra-bottom-grid">
        <section class="quiet-panel">
          <h3>Setup-Family Forward Evidence</h3>
          <div class="data-table-wrap">${renderAiInfraSetupResearch(view)}</div>
        </section>
        <section class="quiet-panel">
          <h3>Theme Confluence</h3>
          <table class="data-table"><thead><tr><th>Theme</th><th>N</th><th>Extended</th></tr></thead><tbody>${renderAiInfraThemeRows(view)}</tbody></table>
        </section>
      </section>`;
  } catch (e) {
    if (pill) pill.textContent = "Unavailable";
    root.innerHTML = "<div style='color:#8b949e;padding:12px'>AI Infra Monitor unavailable. Run <code>scripts/refresh_ai_infra_command_center.sh</code> to generate the snapshot, then Refresh.</div>";
  }
}
window.loadAiInfraMonitor = loadAiInfraMonitor;

// ── Old Lester vs new setup-first comparison (observation-only) ──────────────
function swingVerdictClass(verdict) {
  if (verdict === "powered_win") return "swing-v-good";
  if (verdict === "powered_loss") return "swing-v-bad";
  if (verdict === "powered_no_edge") return "swing-v-flat";
  return "swing-v-dim";
}

function swingArmRow(label, arm, opts = {}) {
  const metrics = (arm && arm.metrics) || {};
  const verdictBlock = (arm && arm.verdict_vs_full_pool) || {};
  const verdict = opts.isBaseline ? "full-pool baseline" : (verdictBlock.verdict || "--");
  const tStat = verdictBlock.t_stat != null ? ` · t ${formatValue(verdictBlock.t_stat)}` : "";
  const cls = opts.highlight ? "swing-arm swing-arm-new" : (opts.isBaseline ? "swing-arm swing-arm-base" : "swing-arm");
  return `
    <div class="${cls}">
      <span class="swing-arm-label">${aiinfraEsc(label)}</span>
      <span class="swing-arm-ret">${aiinfraEsc(formatPercent(metrics.total_return))}</span>
      <span class="swing-arm-dd">DD ${aiinfraEsc(formatPercent(metrics.max_drawdown))}</span>
      <span class="swing-arm-verdict ${opts.isBaseline ? "swing-v-dim" : swingVerdictClass(verdictBlock.verdict)}">${aiinfraEsc(verdict)}${opts.isBaseline ? "" : tStat}</span>
    </div>`;
}

function swingMetricTile(label, value, tone = "") {
  return `
    <div class="swing-metric-tile ${tone}">
      <span>${aiinfraEsc(label)}</span>
      <strong>${aiinfraEsc(value)}</strong>
    </div>`;
}

function swingSummaryStat(label, value) {
  return `
    <div>
      <span>${aiinfraEsc(label)}</span>
      <strong>${aiinfraEsc(value)}</strong>
    </div>`;
}

function swingArmDetail(label, arm, opts = {}) {
  const metrics = (arm && arm.metrics) || {};
  const verdictBlock = (arm && arm.verdict_vs_full_pool) || {};
  const verdict = opts.isBaseline ? "Full-pool baseline" : (verdictBlock.verdict || "--").replaceAll("_", " ");
  return `
    <section class="swing-detail ${opts.highlight ? "swing-detail-new" : ""}">
      <div class="swing-detail-head">
        <div>
          <span>${aiinfraEsc(opts.kicker || "Selector")}</span>
          <strong>${aiinfraEsc(label)}</strong>
        </div>
        <em class="${opts.isBaseline ? "swing-v-dim" : swingVerdictClass(verdictBlock.verdict)}">${aiinfraEsc(verdict)}</em>
      </div>
      <div class="swing-metric-grid">
        ${swingMetricTile("Total return", formatPercent(metrics.total_return), opts.highlight ? "tone-new" : "")}
        ${swingMetricTile("Max drawdown", formatPercent(metrics.max_drawdown))}
        ${swingMetricTile("Sharpe", formatValue(metrics.sharpe))}
        ${swingMetricTile("Up-day rate", formatPercent(metrics.up_day_rate))}
      </div>
    </section>`;
}

function swingBestWindow(byHold) {
  return Object.entries(byHold || {}).reduce((best, [key, value]) => {
    const oldRet = Number(value?.daily_momentum_topn?.metrics?.total_return);
    const newRet = Number(value?.setup_first_topn?.metrics?.total_return);
    if (!Number.isFinite(oldRet) || !Number.isFinite(newRet)) return best;
    const drawdownDelta = Math.abs(Number(value?.daily_momentum_topn?.metrics?.max_drawdown || 0))
      - Math.abs(Number(value?.setup_first_topn?.metrics?.max_drawdown || 0));
    const score = drawdownDelta + ((newRet - oldRet) * 0.2);
    if (!best || score > best.score) return { key, value, score, oldRet, newRet, drawdownDelta };
    return best;
  }, null);
}

async function loadParallelAccountComparison() {
  const root = document.getElementById("compare-root");
  if (!root) return;
  const pill = document.getElementById("compare-status");
  if (pill) pill.textContent = "Loading";
  const report = await fetchJsonOrNull("/investment/shadow-live/phase13/report");
  const payload = report?.parallel_selector_accounts || {};
  const accounts = Array.isArray(payload.accounts) ? payload.accounts : [];
  const v0 = accounts.find((row) => row?.lane === "lester_v0") || {};
  const v1 = accounts.find((row) => row?.lane === "lester_v1") || {};
  const ready = payload && payload.available !== false && accounts.length > 0;
  if (pill) pill.textContent = ready ? "Parallel paper accounts" : "Not ready";
  root.innerHTML = `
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
}
window.loadParallelAccountComparison = loadParallelAccountComparison;

async function loadDashboard(force) {
  refreshButton.disabled = true;
  refreshButton.textContent = force ? "Refreshing" : "Loading";
  try {
    const auditEnabled = Boolean(document.getElementById("audit-status-pill"));
    const [artifactsPayload, shadowReportRaw, shadowAudit, liveBroker, universeReport, aiInfraView, buydayStatus] = await Promise.all([
      fetchJson("/dashboard-v2/artifacts?persist=true"),
      fetchJsonOrNull("/investment/shadow-live/lester/report"),
      auditEnabled ? fetchJsonOrNull("/investment/shadow-live/lester/audit") : Promise.resolve(null),
      fetchJsonOrNull("/investment/broker/live-positions"),
      fetchJsonOrNull("/investment/universe/current"),
      fetchAiInfraView(),
      fetchJsonOrNull("/investment/shadow-live/phase13/buyday-entry/same-start/status"),
    ]);
    const shadowReport = mergeBuydayStatusIntoShadowReport(shadowReportRaw, buydayStatus);
    const artifacts = artifactsPayload.artifacts || {};
    lastShadowReport = shadowReport;
    updateSnapshotChip(shadowReport, artifactsPayload);
    updateMarketDataChip(shadowReport);
    renderTodayCommand(artifacts, liveBroker);
    renderLiveBoard({ shadowReport, universeReport, artifacts, aiInfraView });
    if (auditEnabled) {
      renderAuditBoard(shadowAudit || auditFromShadowReport(shadowReport));
    }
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

function mergeBuydayStatusIntoShadowReport(report, status) {
  if (!report || !status) return report;
  const challenger = report.buyday_entry_challenger && typeof report.buyday_entry_challenger === "object"
    ? report.buyday_entry_challenger
    : {};
  const sameStart = status.same_start_comparison && typeof status.same_start_comparison === "object"
    ? { ...status.same_start_comparison, readiness: status }
    : challenger.same_start_comparison;
  return {
    ...report,
    buyday_entry_same_start_status: status,
    buyday_entry_challenger: {
      ...challenger,
      readiness: status,
      same_start_comparison: sameStart,
    },
  };
}

function auditFromShadowReport(report) {
  if (!report || report.available === false) return null;
  const positions = Object.entries(report.shadow_positions || {}).map(([ticker, row]) => positionAuditFromReport(ticker, row));
  const orders = Array.isArray(report.orders_since_yesterday) ? report.orders_since_yesterday : [];
  const exits = Array.isArray(report.exit_engine_open_position_reviews) ? report.exit_engine_open_position_reviews : [];
  const blockers = Array.isArray(report.blocker_attribution?.rows) ? report.blocker_attribution.rows : [];
  return {
    available: true,
    run_id: report.run_id,
    daily_verdict: report.daily_verdict || "SHADOW_AUDIT_FALLBACK",
    run_metadata: report.run_metadata || { run_id: report.run_id },
    engine_role: report.engine_role,
    engine_role_label: report.engine_role_label,
    lester_engine_profile: report.lester_engine_profile,
    trade_scope: "report_fallback",
    event_scope: "not_loaded",
    llm: {
      enabled: false,
      mode: "report_fallback",
      reason: "Audit endpoint was unavailable; this view is built from /investment/shadow-live/lester/report.",
      context_sources: ["lester report endpoint"],
    },
    position_summaries: positions,
    trade_summaries: orders.map(tradeAuditFromReport),
    blocker_summaries: blockers.map(blockerAuditFromReport),
    exit_summaries: exits.map(exitAuditFromReport),
    winner_floor_backtest: report.winner_floor_backtest,
    event_timeline: [],
    context_counts: {
      trade_rows: orders.length,
      blocker_rows: blockers.length,
      exit_review_rows: exits.length,
      event_rows: 0,
    },
  };
}

function positionAuditFromReport(ticker, row) {
  const symbol = String(row?.ticker || ticker || "--").toUpperCase();
  const pnl = row?.pnl_pct != null ? formatSignedPercent(Number(row.pnl_pct) / 100) : "--";
  return {
    ticker: symbol,
    status: "open",
    headline: `${symbol} open position · ${pnl}`,
    summary: [
      shadowShareLabel(row),
      `entry ${formatValue(row?.entry_price)}`,
      `mark ${formatValue(row?.current_mark)}`,
      row?.days_held != null ? `${row.days_held}d held` : null,
    ].filter(Boolean).join(" · "),
    risk_notes: [
      row?.deployment_class,
      row?.grade,
      row?.time_stop_remaining != null ? `time stop ${row.time_stop_remaining}d left` : null,
      row?.trailing_stop_level != null ? `trail stop ${formatValue(row.trailing_stop_level)}` : null,
    ].filter(Boolean).join(" · ") || "No position risk fields recorded.",
  };
}

function tradeAuditFromReport(row) {
  const side = String(row?.side || "TRADE").toUpperCase();
  const ticker = String(row?.ticker || "--").toUpperCase();
  return {
    ticker,
    side,
    status: side === "SELL" ? "closed" : side === "BUY" ? "opened" : "recorded",
    headline: `${side} ${ticker} @ ${formatValue(row?.simulated_fill_price)}`,
    summary: [row?.fill_price_source, row?.exit_trigger, row?.blocked_reason].filter(Boolean).join(" · ") || "Report order row.",
    risk_notes: [
      row?.deployment_class,
      row?.execution_tier,
      row?.initial_position_pct != null ? `size ${formatPercent(row.initial_position_pct)}` : null,
    ].filter(Boolean).join(" · ") || "No sizing/risk fields recorded.",
  };
}

function blockerAuditFromReport(row) {
  return {
    ticker: String(row?.ticker || "--").toUpperCase(),
    stage: row?.stage || row?.blocker_stage || "blocked",
    summary: row?.summary || row?.reason || row?.blocked_reason || row?.initial_probe_block_reason || "blocked",
  };
}

function exitAuditFromReport(row) {
  return {
    ticker: String(row?.ticker || "--").toUpperCase(),
    decision: row?.decision || row?.trigger || "review",
    trigger: row?.trigger,
    summary: row?.reason || exitReviewLabel(row) || "No exit reason recorded.",
    winner_floor: winnerFloorAuditLabel(row),
    trace: Array.isArray(row?.decision_trace) ? row.decision_trace : [],
  };
}

function renderAuditBoard(auditPayload) {
  const audit = auditPayload || {};
  const statusPill = document.getElementById("audit-status-pill");
  // The Shadow Audit tab was replaced by the Old-vs-New comparison tab; this
  // renderer no-ops when its containers are absent so loadDashboard stays safe.
  if (!statusPill) return;

  if (!audit.available) {
    statusPill.textContent = "No Audit";
    document.getElementById("audit-run-id").textContent = "--";
    document.getElementById("audit-llm-status").textContent = "disabled";
    document.getElementById("audit-context-counts").textContent = "--";
    document.getElementById("audit-position-summaries").innerHTML = emptyState("No current paper positions.");
    document.getElementById("audit-trade-summaries").innerHTML = emptyState(audit.message || "No Phase 13 audit payload.");
    document.getElementById("audit-exit-capture").innerHTML = emptyState("No exit capture audit.");
    document.getElementById("audit-blocker-summaries").innerHTML = emptyState("No blocker rows.");
    document.getElementById("audit-exit-summaries").innerHTML = emptyState("No exit reviews.");
    document.getElementById("audit-event-timeline").innerHTML = emptyState("No run events.");
    document.getElementById("audit-context-sources").innerHTML = emptyState("No context sources.");
    [
      "audit-positions-panel",
      "audit-trades-panel",
      "audit-exit-capture-panel",
      "audit-blockers-panel",
      "audit-exits-panel",
      "audit-events-panel",
      "audit-context-panel",
    ].forEach((id) => setPanelVisible(id, true));
    return;
  }

  const counts = audit.context_counts || {};
  const llm = audit.llm || {};
  const positions = Array.isArray(audit.position_summaries) ? audit.position_summaries : [];
  const trades = Array.isArray(audit.trade_summaries) ? audit.trade_summaries : [];
  const blockers = Array.isArray(audit.blocker_summaries) ? audit.blocker_summaries : [];
  const exits = Array.isArray(audit.exit_summaries) ? audit.exit_summaries : [];
  const events = Array.isArray(audit.event_timeline) ? audit.event_timeline : [];
  const sources = Array.isArray(llm.context_sources) ? llm.context_sources : [];
  const exitCapture = audit.exit_capture_audit || {};
  const winnerFloorBacktest = audit.winner_floor_backtest || {};
  const quantstatsPerformance = audit.quantstats_performance || {};
  const candidateForwardAttribution = audit.candidate_forward_attribution || {};
  const atrProxyChallenger = audit.atr_proxy_challenger_summary || {};
  const ppConditionedChallenger = audit.pp_conditioned_challenger_summary || {};

  statusPill.textContent = audit.daily_verdict || "Audit Ready";
  document.getElementById("audit-run-id").textContent = shortRunId(audit.run_id || audit.run_metadata?.run_id);
  document.getElementById("audit-llm-status").textContent = llm.enabled ? "enabled" : `${llm.mode || "deterministic"} · off`;
  document.getElementById("audit-context-counts").textContent = [
    audit.trade_scope === "report_orders_since_yesterday" ? "report orders" : audit.trade_scope || "orders",
    `${positions.length} open`,
    `${counts.trade_rows ?? trades.length} trades`,
    `${counts.blocker_rows ?? blockers.length} blockers`,
    `${counts.exit_review_rows ?? exits.length} exits`,
    `${counts.event_rows ?? events.length} events`,
  ].join(" · ");

  document.getElementById("audit-position-summaries").innerHTML = positions.map((row) => auditSummaryCard(row)).join("")
    || emptyState("No current paper positions.");
  document.getElementById("audit-trade-summaries").innerHTML = trades.map((row) => auditSummaryCard(row)).join("")
    || emptyState("No report orders since yesterday.");
  document.getElementById("audit-exit-capture").innerHTML = [
    renderExitCaptureAudit(exitCapture),
    renderWinnerFloorBacktest(winnerFloorBacktest),
    renderAtrProxyChallenger(atrProxyChallenger),
    renderPpConditionedChallenger(ppConditionedChallenger),
    renderQuantStatsPerformance(quantstatsPerformance),
    renderCandidateForwardAttribution(candidateForwardAttribution),
  ].filter(Boolean).join("");
  document.getElementById("audit-blocker-summaries").innerHTML = blockers.slice(0, 20).map((row) => auditRowItem(row, row.stage || "BLOCKED")).join("")
    || emptyState("No blocked candidates recorded.");
  document.getElementById("audit-exit-summaries").innerHTML = exits.slice(0, 20).map((row) => auditExitItem(row)).join("")
    || emptyState("No exit reviews recorded.");
  document.getElementById("audit-event-timeline").innerHTML = renderAuditEvents(events);
  document.getElementById("audit-context-sources").innerHTML = [
    metricRow("LLM mode", llm.reason || "Deterministic audit summary."),
    metricRow("Engine role", engineRoleLabel(audit)),
    ...sources.map((source, index) => metricRow(`Source ${index + 1}`, source)),
  ].join("");

  setPanelVisible("audit-positions-panel", positions.length > 0);
  setPanelVisible("audit-trades-panel", trades.length > 0);
  setPanelVisible("audit-exit-capture-panel", hasExecutionAuditContent(exitCapture, winnerFloorBacktest, atrProxyChallenger, ppConditionedChallenger, quantstatsPerformance, candidateForwardAttribution));
  setPanelVisible("audit-blockers-panel", blockers.length > 0);
  setPanelVisible("audit-exits-panel", exits.length > 0);
  setPanelVisible("audit-events-panel", events.length > 0);
  setPanelVisible("audit-context-panel", sources.length > 0 || Boolean(llm.reason));
}

function renderExitCaptureAudit(capture) {
  if (!capture || capture.available === false) return emptyState("No sell/trim events available.");
  const buckets = capture.capture_buckets || {};
  return [
    metricRow("Coverage", `${formatPercent(capture.capture_coverage_rate)} · ${capture.audited_event_count ?? 0}/${capture.sell_event_count ?? 0} audited`),
    metricRow("Mean / Median capture", `${formatValue(capture.mean_exit_capture_ratio)} / ${formatValue(capture.median_exit_capture_ratio)}`),
    metricRow("Trim / closed", `${capture.trim_event_count ?? 0} / ${capture.closed_position_count ?? 0}`),
    metricRow("Missing peak", capture.missing_peak_count ?? 0),
    metricRow("Buckets", Object.entries(buckets).map(([key, value]) => `${key}:${value}`).join(" · ") || "--"),
    metricRow("Read", capture.interpretation || "--"),
  ].join("");
}

function renderWinnerFloorBacktest(summary) {
  if (!summary || summary.available === false) {
    return [
      metricRow("Winner floor", summary?.message || "No winner-floor backtest summary."),
    ].join("");
  }
  const tickers = Object.entries(summary.ticker_counts || {})
    .map(([ticker, count]) => `${ticker}:${count}`)
    .join(" · ") || "none";
  return [
    metricRow("Winner floor profile", summary.profile || "winner_floor"),
    metricRow("Winner floor mode", summary.execution_mode || "replay_only"),
    metricRow("Winner floor runs", `${summary.triggered_run_count ?? 0}/${summary.tested_run_count ?? 0} triggered · ${summary.total_winner_floor_sells ?? 0} sells`),
    metricRow("Winner floor delta", `best ${formatMoney(summary.best_delta_final_equity)} · worst ${formatMoney(summary.worst_delta_final_equity)}`),
    metricRow("Winner floor tickers", tickers),
    metricRow("Winner floor read", summary.recommendation || "--"),
  ].join("");
}

function renderAtrProxyChallenger(summary) {
  if (!summary || !summary.enabled) {
    return [
      metricRow("ATR proxy", "No ATR proxy observations in this report."),
    ].join("");
  }
  const sourceCounts = Object.entries(summary.source_quality_counts || {})
    .map(([key, value]) => `${key}:${value}`)
    .join(" · ") || "--";
  const directions = Object.entries(summary.divergence_by_direction || {})
    .map(([key, value]) => `${key}:${value}`)
    .join(" · ") || "none";
  const examples = Array.isArray(summary.examples) ? summary.examples : [];
  const exampleRead = examples.slice(0, 4).map((row) => {
    const ticker = row.ticker || "--";
    const original = [row.original_decision, row.original_trigger].filter(Boolean).join(":") || "original";
    return `${ticker} ${original}->ATR ${row.exit_if_atr_proxy || "--"}`;
  }).join(" · ") || "none";
  return [
    metricRow("ATR proxy profile", `${summary.profile || "atr_proxy_trailing_v1"} · ${summary.execution_mode || "off"} · observe-only`),
    metricRow("ATR proxy coverage", `${summary.reviews_with_atr ?? 0}/${summary.total_exit_reviews ?? 0} reviews · usable ${summary.usable_reviews ?? 0} · active ${summary.active_reviews ?? 0}`),
    metricRow("ATR proxy source", sourceCounts),
    metricRow("ATR proxy divergence", `${summary.divergence_count ?? 0} · ${directions}`),
    metricRow("ATR proxy examples", exampleRead),
    metricRow("ATR proxy read", summary.conclusion_scope || "Divergence audit only; no execution change."),
  ].join("");
}

function renderPpConditionedChallenger(summary) {
  if (!summary || !summary.enabled) {
    return [
      metricRow("PP conditioned", "No profit-protection conditioned observations in this report."),
    ].join("");
  }
  const exitIfCounts = Object.entries(summary.exit_if_counts || {})
    .map(([key, value]) => `${key}:${value}`)
    .join(" · ") || "--";
  const directions = Object.entries(summary.divergence_by_direction || {})
    .map(([key, value]) => `${key}:${value}`)
    .join(" · ") || "none";
  const examples = Array.isArray(summary.examples) ? summary.examples : [];
  const exampleRead = examples.slice(0, 4).map((row) => {
    const ticker = row.ticker || "--";
    const original = [row.original_decision, row.original_trigger].filter(Boolean).join(":") || "original";
    const giveback = row.return_giveback_pct != null ? ` (giveback ${formatPercent(row.return_giveback_pct)})` : "";
    return `${ticker} ${original}->PP ${row.exit_if_pp_conditioned || "--"}${giveback}`;
  }).join(" · ") || "none";
  return [
    metricRow("PP conditioned profile", `${summary.profile || "profit_protection_conditioned_v1"} · ${summary.execution_mode || "off"} · observe-only`),
    metricRow("PP conditioned coverage", `${summary.reviews_with_pp_conditioned ?? 0}/${summary.total_exit_reviews ?? 0} reviews · active ${summary.active_reviews ?? 0} · inactive ${summary.inactive_reviews ?? 0}`),
    metricRow("PP conditioned verdicts", exitIfCounts),
    metricRow("PP conditioned divergence", `${summary.divergence_count ?? 0} · ${directions}`),
    metricRow("PP conditioned examples", exampleRead),
    metricRow("PP conditioned read", summary.conclusion_scope || "Divergence audit only; no execution change."),
  ].join("");
}

function renderQuantStatsPerformance(summary) {
  if (!summary || summary.available === false) {
    return [
      metricRow("QuantStats", summary?.message || "No QuantStats performance artifact."),
    ].join("");
  }
  const metrics = summary.summary_metrics || {};
  const benchmark = summary.benchmark_metrics || {};
  const quantstats = summary.quantstats || {};
  return [
    metricRow("QuantStats scope", `${summary.start_date || "--"} to ${summary.end_date || "--"} · ${summary.trading_days ?? 0} days`),
    metricRow("Strategy vs benchmark", `${formatPercent(metrics.total_return)} vs ${summary.benchmark || "QQQ"} ${formatPercent(benchmark.total_return)}`),
    metricRow("Risk metrics", `Sharpe ${formatValue(metrics.sharpe)} · max DD ${formatPercent(metrics.max_drawdown)}`),
    metricRow("Trade quality", `win ${formatPercent(metrics.win_rate)} · PF ${formatValue(metrics.profit_factor)} · capture ${formatValue(summary.trade_metrics?.mean_exit_capture_ratio)}`),
    metricRow("QuantStats HTML", quantstats.html_report || quantstats.message || "--"),
  ].join("");
}

function renderCandidateForwardAttribution(summary) {
  if (!summary || summary.available === false) {
    return [
      metricRow("Candidate forward", summary?.message || "No candidate forward-attribution artifact."),
    ].join("");
  }
  const selected = summary.selected_vs_rejected || {};
  const primary = selected["5d"] || selected["3d"] || selected["1d"] || {};
  const momentumRows = Array.isArray(summary.bucket_tables?.momentum_52w_signal)
    ? summary.bucket_tables.momentum_52w_signal
    : [];
  const adjustmentRows = Array.isArray(summary.bucket_tables?.momentum_52w_adjustment)
    ? summary.bucket_tables.momentum_52w_adjustment
    : [];
  const momentumRead = momentumRows.slice(0, 4).map((row) => {
    const avg = row.avg_return_5d ?? row.avg_return_3d ?? row.avg_return_1d;
    return `${row.bucket}:${formatPercent(avg)} n=${row.count}`;
  }).join(" · ") || "--";
  const adjustmentRead = adjustmentRows.slice(0, 4).map((row) => {
    const avg = row.avg_return_5d ?? row.avg_return_3d ?? row.avg_return_1d;
    return `${row.bucket}:${formatPercent(avg)} n=${row.count}`;
  }).join(" · ") || "--";
  return [
    metricRow("Candidate forward scope", `${summary.priced_candidate_count ?? 0}/${summary.candidate_count ?? 0} priced · ${formatPercent(summary.coverage_rate)}`),
    metricRow("Selected vs rejected", `5d ${formatPercent(primary.chosen_avg_return)} vs ${formatPercent(primary.rejected_avg_return)} · spread ${formatPercent(primary.chosen_minus_rejected_avg_return)}`),
    metricRow("52w signal buckets", momentumRead),
    metricRow("52w adjustment buckets", adjustmentRead),
    metricRow("Candidate forward read", summary.interpretation || "--"),
  ].join("");
}

async function runShadow() {
  if (!runShadowButton) return;
  runShadowButton.disabled = true;
  runShadowButton.textContent = "Running…";
  try {
    const role = encodeURIComponent(String(lastShadowReport?.engine_role || "rotation"));
    await fetchJson(`/investment/shadow-live/phase13/run?engine_role=${role}&parallel_selector_accounts=true`, { method: "POST" });
    await loadDashboard(true);
  } catch (error) {
    updatedChip.textContent = `Run Shadow failed: ${error.message}`;
  } finally {
    runShadowButton.disabled = false;
    runShadowButton.textContent = "Run Shadow";
  }
}

async function runBuydaySameStart() {
  if (!runBuydayButton) return;
  runBuydayButton.disabled = true;
  runBuydayButton.textContent = "Running";
  try {
    const result = await fetchJson("/investment/shadow-live/phase13/buyday-entry/same-start/run", { method: "POST" });
    const status = result?.status || "updated";
    const reason = result?.reason ? ` · ${result.reason}` : "";
    const nextObservationTime = result?.readiness?.next_observation_time || result?.next_observation_time;
    const next = nextObservationTime ? ` · next ${formatTime(nextObservationTime)}` : "";
    const resultMessage = `Buyday ${status}${reason}${next}`;
    await loadDashboard(true);
    updatedChip.textContent = resultMessage;
  } catch (error) {
    updatedChip.textContent = `Buyday failed: ${error.message}`;
  } finally {
    runBuydayButton.disabled = false;
    runBuydayButton.textContent = "Run Buyday";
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

function renderTodayCommand(artifacts, liveBroker) {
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

  const recommendations = brief.position_level_recommendations || [];
  document.getElementById("recommendation-list").innerHTML = recommendations.slice(0, 5).map((row) => `
    <div class="row-item">
      <div>
        <div class="ticker">${escapeHtml(row.ticker || "--")}</div>
        <div class="row-meta">${escapeHtml([
          row.recommended_action || "WATCH",
          row.reason || null,
          row.confidence != null ? `conf ${formatValue(row.confidence)}` : null,
        ].filter(Boolean).join(" · ") || "No reason recorded.")}</div>
      </div>
      <span class="action-tag">${escapeHtml(row.recommended_action || "WATCH")}</span>
    </div>
  `).join("") || emptyState("No position recommendations.");

  const warnings = Array.from(new Set([
    ...(brief.risk_warnings || risk.risk_warnings || []),
    ...(brief.invalidation_conditions || []),
  ].filter(Boolean)));
  document.getElementById("risk-list").innerHTML = listHtml(warnings.slice(0, 8));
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
}

function renderLiveHoldings(payload) {
  const statusEl = document.getElementById("live-holdings-status");
  const listEl = document.getElementById("live-holdings-list");
  if (!payload || payload.available === false) {
    const message = payload?.error
      ? `Live account read unavailable · ${payload.error}`
      : "Live account read unavailable.";
    statusEl.textContent = message;
    const authStartUrl = payload?.auth_start_url || "/investment/broker/schwab/auth/start";
    listEl.innerHTML = `
      <div class="empty-state live-auth-empty">
        <span>No real-time holdings loaded.</span>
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

function renderLiveBoard({ shadowReport, universeReport, artifacts, aiInfraView }) {
  const report = shadowReport || {};
  const universe = universeReport || report.current_universe || {};
  const verdict = report.daily_verdict || "SHADOW_BLOCKED";
  const shadowPositions = Object.values(report.shadow_positions || {});
  const exitReviews = exitReviewByTicker(report.exit_engine_open_position_reviews);
  const ordersSinceYesterday = Array.isArray(report.orders_since_yesterday) ? report.orders_since_yesterday : [];
  const signals = Array.isArray(report.recent_signals) ? report.recent_signals.slice(0, 8) : [];
  const selectorLockRows = Array.isArray(report.selector_lock_rows) ? report.selector_lock_rows : [];
  renderParallelSelectorAccounts(report);
  document.getElementById("shadow-verdict").textContent = verdict;
  document.getElementById("quote-status").textContent = quoteStatus(report);
  document.getElementById("paper-trade-count").textContent = paperLedgerCountLabel(report, shadowPositions);
  updateShadowStatusPill(shadowPositions, ordersSinceYesterday);
  renderShadowLiveSummary(report, aiInfraView);
  renderLiveNow(report);
  renderDecisionSummary(report, shadowPositions, ordersSinceYesterday, signals, aiInfraView);
  renderFusionBoard(report, signals, aiInfraView);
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
    metricRow("Buyday challenger", buydayChallengerLabel(report.buyday_entry_challenger)),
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
    <table class="data-table">
      <thead><tr><th>Ticker</th><th>Rank</th><th>Gate</th><th>Quote</th><th>Why</th></tr></thead>
      <tbody>
        ${selectorLockRows.length ? `
          <tr><td colspan="5">${escapeHtml(selectorLockHeader(report))}</td></tr>
          ${selectorLockRows.map((row) => `
            <tr class="${signalRowClass(row)}">
              <td class="ticker">${escapeHtml(row.ticker || "--")}</td>
              <td>${escapeHtml(`LOCK${row.selector_lock_rank ?? ""}`)}</td>
              <td>${escapeHtml(selectorLockGateLabel(row))}</td>
              <td>${escapeHtml(selectorLockQuoteLabel(row))}</td>
              <td>${escapeHtml(signalWhyLabel(row))}</td>
            </tr>
          `).join("")}
          <tr><td colspan="5">${escapeHtml(currentRunQueueHeader(report, signals))}</td></tr>
        ` : ""}
        ${signals.map((row) => `
          <tr class="${signalRowClass(row)}">
            <td class="ticker">${escapeHtml(row.ticker || "--")}</td>
            <td>${escapeHtml(rankLabel(row))}</td>
            <td>${escapeHtml(signalGateLabel(row))}</td>
            <td>${escapeHtml([`bid ${formatValue(row.bid)}`, `ask ${formatValue(row.ask)}`, row.market_session, row.freshness_seconds != null ? `${formatValue(row.freshness_seconds)}s` : null].filter(Boolean).join(" · "))}</td>
            <td>${escapeHtml(signalWhyLabel(row))}</td>
          </tr>
        `).join("") || `<tr><td colspan="5">${emptyState("No shadow signal rows.")}</td></tr>`}
      </tbody>
    </table>
  `;
}

function renderShadowLiveSummary(report, aiInfraView) {
  const modeEl = document.getElementById("shadowlive-summary-mode");
  const copyEl = document.getElementById("shadowlive-summary-copy");
  if (!modeEl || !copyEl) return;
  const summary = tradingDeskTopSummary(report, aiInfraView);
  modeEl.textContent = summary.mode;
  copyEl.textContent = summary.copy;
}

function showLiveView(viewName) {
  document.querySelectorAll(".live-view-panel").forEach((panel) => {
    panel.classList.toggle("hidden", panel.id !== `live-view-${viewName}`);
  });
  liveViewButtons.forEach((button) => {
    const active = button.dataset.liveView === viewName;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", active ? "true" : "false");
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

function selectorLockGateLabel(row) {
  return [
    row.selector_lock_bucket,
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

function renderDecisionSummary(report, shadowPositions, ordersSinceYesterday, signals, aiInfraView) {
  const target = document.getElementById("decision-summary");
  if (!target) return;
  const actionable = signals.filter((row) => row.signal_state === "ACTIONABLE_SMALL_TRADE" && !row.blocked_reason);
  const stale = signals.filter((row) => row.selector_row_fresh === false);
  const fresh = signals.filter((row) => row.selector_row_fresh === true);
  const opened = Number(report.paper_trades_opened || 0);
  const topBlocker = topBlockedReason(report.blocked_reasons);
  const entryWaits = signals.filter((row) => String(row.initial_probe_block_reason || "").startsWith("buyday_entry_engine")).length;
  const paperSummary = report.paper_trading_summary || {};
  const fusionRows = buildFusionRows(signals, aiInfraView);
  const routerReady = fusionRows.filter((row) => row.routerDecision === "paper_trade_candidate").length;
  const routerWaiting = fusionRows.filter((row) => row.routerDecision === "wait_for_pullback_trigger").length;
  const routerBlocked = fusionRows.filter((row) => row.routerDecision && row.routerDecision !== "paper_trade_candidate" && row.routerDecision !== "wait_for_pullback_trigger").length;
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
      "Selector x router",
      `${routerReady} positive · ${routerWaiting} wait`,
      routerBlocked ? `${routerBlocked} AI Infra watch/risk labels.` : (stale.length ? `${stale.length} stale ranks remain diagnostic only.` : `${fresh.length || signals.length} fresh Lester rows.`),
      routerBlocked ? "warning" : "good",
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

function renderFusionBoard(report, signals, aiInfraView) {
  const summaryTarget = document.getElementById("fusion-summary");
  const tableTarget = document.getElementById("fusion-table");
  const statusTarget = document.getElementById("fusion-status");
  if (!summaryTarget || !tableTarget || !statusTarget) return;
  const rows = buildFusionRows(signals, aiInfraView);
  if (!rows.length) {
    statusTarget.textContent = aiInfraView ? `AI Infra ${aiInfraView.as_of || "--"} loaded · no overlapping Lester queue rows.` : "AI Infra router unavailable.";
    summaryTarget.innerHTML = "";
    tableTarget.innerHTML = emptyState("No fused Lester/AI Infra rows for the current shadow queue.");
    return;
  }
  const ready = rows.filter((row) => row.routerDecision === "paper_trade_candidate").length;
  const wait = rows.filter((row) => row.routerDecision === "wait_for_pullback_trigger").length;
  const blocked = rows.filter((row) => row.routerDecision && row.routerDecision !== "paper_trade_candidate" && row.routerDecision !== "wait_for_pullback_trigger").length;
  const noRouter = rows.filter((row) => !row.routerQueue).length;
  statusTarget.textContent = aiInfraView
    ? `AI Infra ${aiInfraView.as_of || "--"} · ${ready} positive · ${wait} wait · ${blocked} watch/risk`
    : "AI Infra router unavailable.";
  summaryTarget.innerHTML = [
    decisionCard("Setup-ready", String(ready), ready ? `${rows.filter((row) => row.routerDecision === "paper_trade_candidate").slice(0, 3).map((row) => row.ticker).join(" / ")} · Phase13 still executes` : "No current setup-ready labels.", ready ? "good" : "neutral"),
    decisionCard("Pullback wait", String(wait), wait ? "AI Infra/setup wants better entry before Phase13 can act." : "No pullback waits in the current queue.", wait ? "warning" : "good"),
    decisionCard("Risk / watch", String(blocked), blocked ? rows.filter((row) => row.routerDecision !== "paper_trade_candidate" && row.routerDecision !== "wait_for_pullback_trigger").slice(0, 3).map((row) => row.ticker).join(" / ") : "No AI Infra watch/risk states in current queue.", blocked ? "warning" : "good"),
    decisionCard("Router coverage", `${rows.length - noRouter}/${rows.length}`, noRouter ? `${noRouter} rows still lack AI Infra overlay.` : "All visible Lester rows have AI Infra context.", noRouter ? "warning" : "good"),
  ].join("");
  tableTarget.innerHTML = `
    <table class="data-table">
      <thead><tr><th>Ticker</th><th>Lester</th><th>AI Infra</th><th>Shadow decision</th><th>Why</th></tr></thead>
      <tbody>
        ${rows.slice(0, 10).map((row) => `
          <tr>
            <td class="ticker">${escapeHtml(row.ticker)}</td>
            <td>${escapeHtml(row.lesterLabel)}</td>
            <td>${fusionQueueBadge(row.routerQueue)}</td>
            <td><span class="fusion-queue ${escapeHtml(fusionDecisionTone(row.routerDecision))}">${escapeHtml(fusionDecisionLabel(row.routerDecision))}</span></td>
            <td>${escapeHtml(row.why)}</td>
          </tr>
        `).join("")}
      </tbody>
    </table>
    <p class="fusion-note">AI Infra / setup-first is the product interface and research unit; Phase13 remains the execution base. Score/rank is auxiliary context only. None are trade instructions.</p>
  `;
}

function buildFusionRows(signals, aiInfraView) {
  const aiMap = aiInfraTickerMap(aiInfraView);
  return (Array.isArray(signals) ? signals : [])
    .filter((row) => row?.ticker)
    .map((row) => {
      const ticker = String(row.ticker || "").toUpperCase();
      const ai = aiMap[ticker] || {};
      const routerQueue = row.router_queue || ai.routerQueue || null;
      const routerDecision = row.router_shadow_decision || inferRouterShadowDecision(routerQueue);
      const whyParts = [
        row.router_shadow_decision_reason || null,
        row.initial_probe_block_reason || null,
        row.blocked_reason || null,
        Array.isArray(ai.reasons) ? ai.reasons[0] : null,
      ].filter(Boolean);
      return {
        ticker,
        lesterLabel: [rankLabel(row), row.signal_state || "--", row.selector_row_fresh === false ? "old rank" : null].filter(Boolean).join(" · "),
        routerQueue,
        routerDecision,
        why: whyParts[0] || "selector-led candidate",
      };
    });
}

function aiInfraTickerMap(aiInfraView) {
  const out = {};
  const queues = Array.isArray(aiInfraView?.queues) ? aiInfraView.queues : [];
  queues.forEach((queueRow) => {
    const tickers = Array.isArray(queueRow?.tickers) ? queueRow.tickers : [];
    tickers.forEach((tickerRow) => {
      const ticker = String(tickerRow?.ticker || "").toUpperCase();
      if (!ticker) return;
      out[ticker] = {
        ...tickerRow,
        routerQueue: queueRow.queue,
      };
    });
  });
  return out;
}

function inferRouterShadowDecision(queue) {
  switch (queue) {
    case "actionable_now":
      return "paper_trade_candidate";
    case "entry_ready_pullback":
      return "wait_for_pullback_trigger";
    case "structural_pullback_watch":
      return "structural_watch_only";
    case "extended_do_not_chase":
      return "do_not_chase";
    case "no_current_edge":
      return "no_current_edge_watch";
    default:
      return "selector_only";
  }
}

function fusionQueueBadge(queue) {
  if (!queue) return `<span class="fusion-queue">No router</span>`;
  const meta = AIINFRA_QUEUES[queue];
  const label = meta ? meta[0] : queue;
  return `<span class="fusion-queue">${escapeHtml(label)}</span>`;
}

function fusionDecisionLabel(decision) {
  switch (decision) {
    case "paper_trade_candidate":
      return "Paper trade";
    case "wait_for_pullback_trigger":
      return "Wait pullback";
    case "structural_watch_only":
      return "Structural watch";
    case "do_not_chase":
      return "Chase risk";
    case "no_current_edge_watch":
      return "No edge";
    default:
      return "Selector only";
  }
}

function fusionDecisionTone(decision) {
  switch (decision) {
    case "paper_trade_candidate":
      return "fusion-ready";
    case "wait_for_pullback_trigger":
      return "fusion-wait";
    case "structural_watch_only":
    case "do_not_chase":
    case "no_current_edge_watch":
      return "fusion-blocked";
    default:
      return "";
  }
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

function engineRoleDetail(payload) {
  const role = String(payload?.engine_role || payload?.lester_engine_profile?.engine_role || "rotation");
  if (role === "hold_primary_defensive") {
    return "No new BUY/add rotation. Defensive SELL exits still run.";
  }
  return "Normal Lester rotation plus defensive exits.";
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

function worldLaneLabel(lanes) {
  const lane = laneById(lanes, "with_world_live_shadow");
  if (!lane) return "not loaded";
  return `${lane.tracking_status || "tracking"} · backtest ${lane.historical_backtest_status || "--"}`;
}

function noWorldLaneLabel(lanes) {
  const simplified = laneById(lanes, "no_world_price_flow_simplified");
  const strict = laneById(lanes, "no_world_price_flow_strict_execution");
  if (!simplified && !strict) return "not loaded";
  return [
    simplified ? `simple ${formatSignedPercent(simplified.portfolio_return)}` : null,
    strict ? `strict ${formatSignedPercent(strict.portfolio_return)}` : null,
  ].filter(Boolean).join(" · ");
}

function laneById(lanes, id) {
  const rows = Array.isArray(lanes?.lanes) ? lanes.lanes : [];
  return rows.find((row) => row.lane_id === id);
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

// Generic collapse for secondary panels (e.g. demoted audit diagnostics).
// Panels carry `.collapsible` (+ optional `.collapsed` to start folded) and
// hold a `[data-collapse-toggle]` button next to a `.collapsible-body`.
function toggleCollapsible(button) {
  const panel = button.closest(".collapsible");
  if (!panel) return;
  const isCollapsed = panel.classList.toggle("collapsed");
  button.textContent = isCollapsed ? "Expand" : "Collapse";
  button.setAttribute("aria-expanded", String(!isCollapsed));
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

function findUniverseTicker(universe, ticker) {
  const rows = Array.isArray(universe?.universe) ? universe.universe : [];
  return rows.find((row) => String(row?.ticker || "").toUpperCase() === ticker);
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

function buydayChallengerLabel(challenger) {
  if (!challenger || challenger.available === false) {
    return challenger?.message || "Lester v1 paper challenger not generated";
  }
  const sameStart = challenger.same_start_comparison || {};
  const readiness = challenger.readiness || {};
  const anchor = readiness.anchor || {};
  const sameStartGate = sameStart.promotion_gate || {};
  const deltas = sameStart.deltas || {};
  const sameStartRead = sameStart.available === false
    ? "same-start unavailable"
    : sameStart.interpretation === "same_start_observation_not_started_or_no_trades" || sameStart.interpretation === "no_same_start_trades_yet"
      ? "same-start no trades yet"
      : sameStart.available
        ? `same-start ${formatSignedMoney(deltas.total_pnl_delta ?? 0)} delta · ${sameStartGate.status || "insufficient"}`
        : "not comparable yet";
  const readinessRead = readiness.status
    ? `${readiness.status}${anchor.exists === false ? " · anchor missing" : ""}${readiness.next_observation_time ? ` · next ${formatTime(readiness.next_observation_time)}` : ""}`
    : null;
  return [
    challenger.profile || "open_price_green_bar_rank2_no_chase_plus_buyday",
    challenger.open_price_entry_filter || null,
    challenger.buyday_entry_engine || "vwap_or_green_reclaim",
    challenger.green_reclaim_rank_limit != null ? `rank<=${challenger.green_reclaim_rank_limit}` : null,
    challenger.green_reclaim_reject_chasing ? "no chase fallback" : null,
    sameStartRead,
    readinessRead,
    `${formatValue(challenger.open_positions ?? 0)} open`,
  ].filter(Boolean).join(" · ");
}

function rankDiagnosticSummary(report) {
  return [
    `R1 ${report.rank1_forward_pending_count ?? 0}`,
    `R2 ${report.rank2_forward_pending_count ?? 0}`,
    `R3 ${report.rank3_forward_pending_count ?? 0}`,
    "first-cluster gate",
  ].join(" · ");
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

function sizingLabel(row) {
  if (row.paper_trade_created) {
    return [`fill`, formatMoney(row.target_notional), formatPercent(row.position_cap_pct)].filter(Boolean).join(" · ");
  }
  if (row.initial_probe_eligible || row.deployment_class === "EXTENDED_ALPHA_QUALIFIED") {
    return [`target ${formatMoney(row.target_notional)}`, formatPercent(row.position_cap_pct)].filter(Boolean).join(" · ");
  }
  return "watch";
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
  if (row.paper_trade_created) return "paper_fill";
  return (
    row.initial_probe_block_reason
    || row.mapping_block_reason
    || row.entry_engine_signal
    || row.blocked_reason
    || "--"
  );
}

function signalRowClass(row) {
  if (row.selector_row_fresh === false) return "signal-stale";
  if (row.signal_state === "ACTIONABLE_SMALL_TRADE" && !row.blocked_reason) return "signal-actionable";
  if (row.blocked_reason) return "signal-blocked";
  return "";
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

function outcomeCountSummary(rows) {
  if (!rows.length) return "no rows";
  const counts = rows.reduce((acc, row) => {
    const key = String(row?.outcome || "UNKNOWN").toUpperCase();
    acc[key] = (acc[key] || 0) + 1;
    return acc;
  }, {});
  return Object.entries(counts)
    .slice(0, 3)
    .map(([key, value]) => `${key.toLowerCase()}:${value}`)
    .join(" · ");
}

function hasExecutionAuditContent(exitCapture, winnerFloorBacktest, atrProxyChallenger, ppConditionedChallenger, quantstatsPerformance, candidateForwardAttribution) {
  return Boolean(
    (exitCapture && exitCapture.available !== false)
    || (winnerFloorBacktest && winnerFloorBacktest.available !== false)
    || (atrProxyChallenger && atrProxyChallenger.enabled)
    || (ppConditionedChallenger && ppConditionedChallenger.enabled)
    || (quantstatsPerformance && quantstatsPerformance.available !== false)
    || (candidateForwardAttribution && candidateForwardAttribution.available !== false)
  );
}

function setPanelVisible(id, visible) {
  const panel = document.getElementById(id);
  if (!panel) return;
  panel.classList.toggle("hidden-panel", !visible);
}

function auditSummaryCard(row) {
  const statusClass = row.status === "closed" ? "loss-tag" : row.status === "opened" ? "gain-tag" : "";
  return `
    <article class="audit-summary-card">
      <div class="audit-summary-head">
        <span class="ticker">${escapeHtml(row.ticker || "--")}</span>
        <span class="action-tag ${statusClass}">${escapeHtml(row.status || row.side || "recorded")}</span>
      </div>
      <strong>${escapeHtml(row.headline || "--")}</strong>
      <p>${escapeHtml(row.summary || "--")}</p>
      <small>${escapeHtml(row.risk_notes || "No risk notes recorded.")}</small>
    </article>
  `;
}

function auditRowItem(row, tag) {
  return `
    <div class="row-item audit-row">
      <div>
        <div class="ticker">${escapeHtml(row.ticker || "--")}</div>
        <div class="row-meta">${escapeHtml(row.summary || row.reason || "--")}</div>
      </div>
      <span class="action-tag">${escapeHtml(tag || "AUDIT")}</span>
    </div>
  `;
}

function auditExitItem(row) {
  const trace = Array.isArray(row.trace) ? row.trace : [];
  const triggered = trace.filter((step) => step && step.outcome === "triggered").map((step) => step.rule).filter(Boolean);
  return auditRowItem(
    {
      ticker: row.ticker,
      summary: [row.summary, row.winner_floor, triggered.length ? `triggered ${triggered.join(" / ")}` : null].filter(Boolean).join(" · "),
    },
    row.decision || row.trigger || "EXIT",
  );
}

function winnerFloorAuditLabel(row) {
  if (!row?.winner_floor_triggered) return "";
  const challenger = row.exit_if_winner_floor || {};
  const decision = challenger.decision || "trim";
  const size = challenger.size_pct != null ? formatPercent(challenger.size_pct) : "50%";
  const profile = row.winner_floor_profile || "winner_floor";
  return `${profile} challenger ${decision} ${size} at snapshot bid/mark`;
}

function renderAuditEvents(events) {
  if (!events.length) return emptyState("No run events recorded.");
  return `
    <table class="data-table audit-event-table">
      <thead><tr><th>Time</th><th>Event</th><th>Ticker</th><th>Decision</th><th>Detail</th></tr></thead>
      <tbody>
        ${events.slice(-40).map((row) => `
          <tr>
            <td>${escapeHtml(formatTime(row.timestamp || row.created_at || row.run_id))}</td>
            <td>${escapeHtml(row.event_type || "--")}</td>
            <td class="ticker">${escapeHtml(row.ticker || "--")}</td>
            <td>${escapeHtml(row.decision || row.side || row.action || "--")}</td>
            <td>${escapeHtml(auditEventDetail(row))}</td>
          </tr>
        `).join("")}
      </tbody>
    </table>
  `;
}

function auditEventDetail(row) {
  return [
    row.stage,
    row.reason,
    row.blocked_reason,
    row.signal_state,
    row.event_count != null ? `${row.event_count} events` : null,
  ].filter(Boolean).join(" · ") || "--";
}

function shortRunId(value) {
  if (!value) return "--";
  const text = String(value);
  if (text.length <= 24) return text;
  return `${text.slice(0, 10)} ${text.slice(11, 19)}`;
}

function listHtml(items) {
  const values = Array.isArray(items) ? items : [items].filter(Boolean);
  if (!values.length) return emptyState("No risk warnings.");
  return `<ul>${values.map((item) => `<li>${escapeHtml(formatValue(item))}</li>`).join("")}</ul>`;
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

function setupMaturityTradeLabel(report) {
  const counts = report?.setup_maturity_trade_label_counts || {};
  const entries = Object.entries(counts);
  if (!entries.length) return "no buys";
  return entries.map(([label, count]) => `${label}:${count}`).join(", ");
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
