/* d-desk Control Plane UI — zero external dependencies, modular, extensible */
(() => {
  "use strict";

  const CSRF = document.querySelector('meta[name="ddesk-token"]')?.content || "";
  const READ_ONLY = document.querySelector('meta[name="ddesk-read-only"]')?.content === "true";

  const state = {
    data: null,
    tab: "home",
    sankeyMode: "signals", // "signals" | "theses"
    selectedSankeyNode: null,
    screenerBucket: "all",
    allocView: "thesis",
    auditExpandedAll: false,
    autoRefreshTimer: null,
    loadedCustomScripts: new Set(),
  };

  window.DDESK_WIDGETS = window.DDESK_WIDGETS || [];

  /* --- Helpers ------------------------------------------------------------------------ */

  const esc = (v) =>
    String(v ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  function fmtMoney(amount, vault) {
    const sym = vault?.currency_symbol || "$";
    const scale = vault?.display_scale || "compact";
    const num = Number(amount || 0);
    const sign = num < 0 ? "-" : "";
    const val = Math.abs(num);
    if (scale === "indian") {
      if (val >= 1e7) return `${sign}${sym}${(val / 1e7).toFixed(2)} Cr`;
      if (val >= 1e5) return `${sign}${sym}${(val / 1e5).toFixed(2)} L`;
      return `${sign}${sym}${val.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
    }
    if (scale === "compact") {
      if (val >= 1e9) return `${sign}${sym}${(val / 1e9).toFixed(2)}B`;
      if (val >= 1e6) return `${sign}${sym}${(val / 1e6).toFixed(2)}M`;
      if (val >= 1e4) return `${sign}${sym}${(val / 1e3).toFixed(1)}K`;
    }
    return `${sign}${sym}${val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }

  function fmtPct(v, signed = true) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const n = Number(v) * 100;
    const prefix = signed && n > 0 ? "+" : "";
    return `${prefix}${n.toFixed(1)}%`;
  }

  function badgeClass(val) {
    const s = String(val || "").toLowerCase();
    if (["ok", "passed", "signal", "cleared", "strong", "active", "held", "approved", "buy", "champion"].includes(s)) return "badge-ok";
    if (["warn", "caution", "thin_sample", "proposed", "watching", "unverified", "alert", "weakening", "medium", "challenger"].includes(s)) return "badge-warn";
    if (["critical", "vetoed", "failed", "contradicted", "gaps", "at risk", "alarm", "avoid", "error", "weak", "sell", "rejected"].includes(s)) return "badge-danger";
    if (["knowledge", "info", "briefed", "split", "bench"].includes(s)) return "badge-info";
    return "badge-muted";
  }

  function showToast(msg, duration = 2800) {
    const el = document.getElementById("status-toast");
    if (!el) return;
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(el._t);
    el._t = setTimeout(() => { el.hidden = true; }, duration);
  }

  function cliCommandFor(kind) {
    const vp = state.data?.vault?.path || ".";
    const map = {
      run: `ddesk run --vault "${vp}"`,
      run_offline: `ddesk run --vault "${vp}" --offline`,
      ingest: `ddesk run --vault "${vp}" --ingest`,
      reconcile: `ddesk reconcile --vault "${vp}"`,
      survival: `ddesk survival --vault "${vp}"`,
      check: `ddesk check --vault "${vp}"`,
      test_signals: `ddesk test-signals --offline --vault "${vp}"`,
      backtest_log: `ddesk backtest-log --name "<STRATEGY>" --kind strategy --status challenger --period 2019-2025 --trades 30 --win-rate 0.55 --avg-r 1.1 --max-dd -0.14 --vault "${vp}"`,
      plan: `ddesk plan <SYMBOL> --entry <PRICE> --stop <STOP> --invalidation "<SELL_IF>" --vault "${vp}"`,
    };
    return map[kind] || kind;
  }

  async function copyCli(cmdText) {
    try {
      await navigator.clipboard.writeText(cmdText);
      showToast(`Copied CLI: ${cmdText}`, 2600);
    } catch {
      window.prompt("Copy CLI command:", cmdText);
    }
  }

  const symBtn = (symbol) =>
    `<button class="sym-link" data-open-stock="${esc(symbol)}" type="button" title="Open ${esc(symbol)} audit trail">${esc(symbol)}</button>`;

  /* --- Theme Toggle ------------------------------------------------------------------- */

  const THEMES = ["auto", "light", "dark"];
  function applyTheme(mode) {
    const m = THEMES.includes(mode) ? mode : "auto";
    document.documentElement.dataset.theme = m;
    localStorage.setItem("ddesk.theme", m);
    const btn = document.getElementById("theme-toggle-btn");
    if (btn) btn.textContent = `Theme: ${m[0].toUpperCase()}${m.slice(1)}`;
  }

  /* --- Navigation --------------------------------------------------------------------- */

  function setTab(tabName) {
    state.tab = tabName;
    document.querySelectorAll(".tab").forEach((btn) => {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.querySelectorAll(".panel").forEach((panel) => {
      const active = panel.id === `panel-${tabName}`;
      panel.hidden = !active;
      panel.classList.toggle("is-active", active);
    });
  }

  /* --- Data Fetching & Safe Refresh Actions ------------------------------------------- */

  async function fetchBoard(force = false) {
    const res = await fetch(force ? "/api/board?refresh=1" : "/api/board");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    state.data = await res.json();
    await loadCustomWidgets(state.data.home?.custom_widgets || []);
    renderAll();
  }

  async function refreshSection(section) {
    const res = await fetch(`/api/section/${section}?refresh=1`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const partial = await res.json();
    if (!state.data) { await fetchBoard(true); return; }
    state.data.generated_at = partial.generated_at;
    state.data.vault = partial.vault;
    state.data[section] = partial[section];
    renderAll();
    showToast(`Refreshed ${section[0].toUpperCase()}${section.slice(1)}.`, 1800);
  }

  async function runSafeAction(action) {
    if (READ_ONLY) { showToast("Read-only mode: pipeline refresh actions are disabled."); return; }
    showToast(`Running ${action}…`, 5000);
    const res = await fetch("/api/refresh", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Desk-Token": CSRF },
      body: JSON.stringify({ action }),
    });
    const out = await res.json();
    if (!res.ok) { showToast(`Action failed: ${out.error || res.status}`, 4000); return; }
    await fetchBoard(true);
    showToast(`Completed ${action} (${out.status}).`, 2500);
  }

  async function loadCustomWidgets(files) {
    for (const file of files) {
      if (state.loadedCustomScripts.has(file)) continue;
      state.loadedCustomScripts.add(file);
      await new Promise((resolve) => {
        const s = document.createElement("script");
        s.src = `/widgets/${encodeURIComponent(file)}`;
        s.onload = resolve;
        s.onerror = resolve;
        document.body.appendChild(s);
      });
    }
  }

  /* --- Stock Audit-Trail Native Modal Dialog ------------------------------------------ */

  async function openStockModal(symbol) {
    const dlg = document.getElementById("stock-dialog");
    const title = document.getElementById("stock-dialog-title");
    const sub = document.getElementById("stock-dialog-sub");
    const body = document.getElementById("stock-dialog-body");
    title.textContent = `${symbol} · Loading…`;
    sub.textContent = "";
    body.innerHTML = `<p class="muted">Fetching trade-history mirror &amp; audit trail…</p>`;
    if (!dlg.open) dlg.showModal();

    try {
      const res = await fetch(`/api/stock/${encodeURIComponent(symbol)}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const d = await res.json();
      const v = state.data?.vault || {};
      const al = d.allocation;

      title.innerHTML = `${esc(d.symbol)} · ${esc(d.company)} <span class="badge ${d.thesis_confirmed ? "badge-ok" : "badge-warn"}">${d.thesis_confirmed ? "Confirmed Thesis" : "Unconfirmed"}</span>`;
      sub.textContent = `${d.sector} · Playbook: ${d.playbook} · ${al ? `Held ${al.qty} sh (${fmtPct(al.pct, false)} of book, now ${v.currency_symbol}${al.price})` : "Watchlist / Exited"}`;

      const hist = d.history || {};
      const rounds = hist.rounds || [];
      const flags = hist.early_exit_flags || [];

      body.innerHTML = `
        <div class="dialog-section">
          <h3>Thesis &amp; Invalidation</h3>
          <p style="margin:0 0 6px">${esc(d.thesis_text || "No written thesis yet — add one in Trader/cards/" + d.symbol + ".md.")}</p>
          ${(d.sell_if || []).length
            ? `<div class="small"><strong>Sell if:</strong> ${d.sell_if.map(esc).join(" · ")}</div>`
            : `<div class="small"><span class="badge badge-warn">Missing Sell-if rule</span></div>`}
          <div style="margin-top:8px;display:flex;flex-wrap:wrap;gap:6px">
            ${(d.theses || []).map((t) => `<span class="badge badge-info">Thesis: ${esc(t.thesis)} (${Math.round(t.weight * 100)}%)</span>`).join("")}
            ${(d.drivers || []).map((dr) => `<span class="badge ${dr.direction >= 0 ? "badge-ok" : "badge-danger"}">Driver: ${esc(dr.driver)} (${dr.direction >= 0 ? "+" : ""}${dr.direction})</span>`).join("")}
          </div>
        </div>

        ${(d.levels || []).length ? `
        <div class="dialog-section">
          <h3>Planned Ladder Levels</h3>
          ${d.levels.map((lv) => `<div class="ladder-step side-${esc(lv.side)}"><div><strong>${esc(lv.id)} ${esc(lv.side)}</strong> @ ${esc(lv.price || "—")} (${esc(lv.qty || "—")} sh) · <span class="muted">${esc(lv.condition)}</span></div><span class="badge ${badgeClass(lv.status)}">${esc(lv.status || "planned")}</span></div>`).join("")}
        </div>` : ""}

        <div class="dialog-section">
          <h3>Trade-History Mirror (${rounds.length} round(s) · Realized ${esc(fmtMoney(hist.total_realized_pnl, v))})</h3>
          ${flags.length ? flags.map((f) => `<div class="small" style="color:var(--warn);margin-bottom:4px">⚠ ${esc(f)}</div>`).join("") : ""}
          ${rounds.length ? `
            <div class="table-wrap"><table>
              <thead><tr><th>#</th><th>Opened</th><th>Closed</th><th class="num">Hold</th><th class="num">Avg Buy</th><th class="num">Avg Sell</th><th class="num">Return</th><th class="num">+90d</th><th class="num">+1Y</th></tr></thead>
              <tbody>${rounds.map((r) => `
                <tr>
                  <td>${r.round_num}</td><td>${esc(r.opened)}</td><td>${esc(r.closed || "OPEN")}</td>
                  <td class="num">${r.hold_days}d</td>
                  <td class="num">${esc(v.currency_symbol)}${Number(r.avg_buy_price).toFixed(2)}</td>
                  <td class="num">${r.avg_sell_price ? `${esc(v.currency_symbol)}${Number(r.avg_sell_price).toFixed(2)}` : "—"}</td>
                  <td class="num">${esc(fmtPct(r.return_pct))}</td>
                  <td class="num">${esc(fmtPct(r.post_exit_90d_pct))}</td>
                  <td class="num">${esc(fmtPct(r.post_exit_252d_pct))}</td>
                </tr>`).join("")}</tbody></table></div>`
            : `<p class="muted small">No fills on record for ${esc(d.symbol)}.</p>`}
        </div>

        <div class="dialog-section">
          <h3>Chronological Audit Trail (${(d.timeline || []).length} event(s))</h3>
          ${(d.timeline || []).length
            ? d.timeline.map((ev) => `
                <div class="stat-row">
                  <div>
                    <span class="badge ${badgeClass(ev.status)}">${esc(ev.status || ev.kind)}</span>
                    <strong style="margin-left:6px">${esc(ev.summary)}</strong>
                    ${ev.note ? `<div class="small muted">${esc(ev.note)}</div>` : ""}
                  </div>
                  <span class="small muted">${esc(ev.date)} · ${esc(ev.actor)}</span>
                </div>`).join("")
            : `<p class="muted small">No fills, splits, or handoffs logged yet.</p>`}
        </div>

        <div class="dialog-section">
          <h3>Run in CLI</h3>
          ${Object.entries(d.cli_commands || {}).map(([k, cmd]) => `
            <div class="cmd-row">
              <code>${esc(cmd)}</code>
              <button class="btn btn-sm" data-copy-raw="${esc(cmd)}" type="button">📋 Copy</button>
            </div>`).join("")}
        </div>
      `;
    } catch (err) {
      body.innerHTML = `<p class="muted">Failed to load ${esc(symbol)}: ${esc(err.message)}</p>`;
    }
  }

  /* --- Render: Topbar & Home Widgets -------------------------------------------------- */

  function renderHeader() {
    const v = state.data.vault || {};
    document.getElementById("vault-name").textContent = v.name || "d-desk";
    document.getElementById("vault-meta").textContent = `${v.currency || "USD"} · ${v.timezone || "UTC"}`;
    document.getElementById("home-timestamp").textContent = `Updated ${state.data.generated_at || "—"}`;
  }

  function renderHome() {
    const wrap = document.getElementById("home-widgets");
    const { home, vault } = state.data;
    const score = home.survivorship_score || { score: 0, grade: "—", deductions: [] };
    const alloc = home.allocation_summary || {};
    const cov = alloc.thesis_coverage || {};
    const pb = home.playbooks || { rows: [], swing_sleeve: {} };
    const sigSum = home.signals_summary || {};

    wrap.innerHTML = "";

    // Widget 1: Needs My Attention (each row jumps to owning tab or opens stock trail)
    const wAttn = document.createElement("article");
    wAttn.className = "card";
    const attnItems = home.attention || [];
    wAttn.innerHTML = `
      <div class="card-head">
        <div><h2>Needs My Attention</h2><p class="muted small">${attnItems.length} open item(s) across personas</p></div>
        <button class="btn btn-icon" data-refresh-section="home" type="button" title="Refresh attention">↻</button>
      </div>
      <div class="attention-list">
        ${attnItems.length === 0
          ? `<p class="muted">All clear — zero discipline alerts.</p>`
          : attnItems.slice(0, 6).map((a) => `
              <button class="attention-item" data-jump-tab="${esc(a.tab)}" type="button">
                <div><strong>${esc(a.title)}</strong><div class="muted small">${esc(a.detail)}</div></div>
                <span class="badge ${badgeClass(a.severity)}">${esc(a.persona)} →</span>
              </button>`).join("")}
      </div>`;
    wrap.appendChild(wAttn);

    // Widget 2: Survivorship Score -> Auditor
    const wScore = document.createElement("article");
    wScore.className = "card card-clickable";
    wScore.innerHTML = `
      <div class="card-head">
        <div><h2>Survivorship Score</h2><p class="muted small">Mechanical health &amp; discipline index</p></div>
        <button class="widget-nav-btn" data-jump-tab="auditor" type="button">Open Auditor →</button>
      </div>
      <div class="kpi-big">${esc(score.score)} <span class="muted" style="font-size:14px">/ 100</span> <span class="badge ${badgeClass(score.grade)}" style="vertical-align:middle">${esc(score.grade)}</span></div>
      <div class="bar-track" style="margin:8px 0 12px"><div class="bar-fill ${score.score >= 80 ? "ok" : score.score >= 60 ? "warn" : "danger"}" style="width:${Math.max(0, Math.min(100, score.score))}%"></div></div>
      ${(score.deductions || []).length === 0
        ? `<p class="muted small">No deductions — reconcile, caps, drawdown, and theses are clean.</p>`
        : score.deductions.map((d) => `<div class="stat-row"><span>${esc(d.reason)}</span><strong class="muted">${esc(d.points)}</strong></div>`).join("")}
    `;
    wrap.appendChild(wScore);

    // Widget 3: Allocation Summary -> Auditor
    const wAlloc = document.createElement("article");
    wAlloc.className = "card card-clickable";
    const confPct = Math.round((cov.confirmed_pct || 0) * 100);
    wAlloc.innerHTML = `
      <div class="card-head">
        <div><h2>Allocation Summary</h2><p class="muted small">Book value &amp; thesis coverage</p></div>
        <div class="card-controls">
          <button class="widget-nav-btn" data-jump-tab="auditor" type="button">Open Auditor →</button>
          <button class="btn btn-icon" data-refresh-section="auditor" type="button" title="Refresh allocation">↻</button>
        </div>
      </div>
      <div class="kpi-big">${esc(fmtMoney(alloc.book_value, vault))}</div>
      <div class="muted small" style="margin-bottom:10px">
        Unrealized ${esc(fmtMoney(alloc.unrealized_pnl, vault))} (${esc(fmtPct(alloc.unrealized_pct))}) ·
        Realized ${esc(fmtMoney(alloc.realized_pnl, vault))}
      </div>
      <div class="stat-row"><span>Confirmed human thesis</span><strong>${confPct}%</strong></div>
      <div class="bar-track" style="margin:4px 0 10px"><div class="bar-fill ${confPct >= 90 ? "ok" : "warn"}" style="width:${confPct}%"></div></div>
      ${(alloc.top_theses || []).map((t) => `<div class="stat-row"><span>${esc(t.title || t.group)}</span><span>${esc(fmtPct(t.pct, false))}</span></div>`).join("")}
    `;
    wrap.appendChild(wAlloc);

    // Widget 4: Playbooks & Capital Mix (generic across hold/swing/watch/custom) -> Trader
    const wPlay = document.createElement("article");
    wPlay.className = "card card-clickable";
    const sl = pb.swing_sleeve || {};
    wPlay.innerHTML = `
      <div class="card-head">
        <div><h2>Playbooks &amp; Capital Mix</h2><p class="muted small">Deployed across your active strategy styles</p></div>
        <div class="card-controls">
          <button class="widget-nav-btn" data-jump-tab="trader" type="button">Open Trader →</button>
          <button class="btn btn-icon" data-refresh-section="trader" type="button" title="Refresh playbooks">↻</button>
        </div>
      </div>
      <div class="stat-row"><span>Deployed vs reference capital</span><strong>${esc(fmtPct(pb.deployed_pct, false))} of ${esc(fmtMoney(pb.total_capital_ref, vault))}</strong></div>
      ${(pb.rows || []).map((r) => `
        <div class="stat-row">
          <span><strong>${esc(r.playbook)}</strong> <span class="muted small">(${r.count} name${r.count === 1 ? "" : "s"})</span></span>
          <span>${esc(fmtMoney(r.value, vault))} · ${esc(fmtPct(r.pct, false))}</span>
        </div>`).join("")}
      ${pb.swing_enabled ? `<div class="stat-row"><span class="muted small">Optional swing risk heat</span><span class="small">${esc(fmtMoney(sl.open_heat, vault))} / ${esc(fmtMoney(sl.max_heat, vault))}</span></div>` : ""}
    `;
    wrap.appendChild(wPlay);

    // Widget 5: Signals Pipeline -> Researcher
    const wSig = document.createElement("article");
    wSig.className = "card card-clickable";
    wSig.innerHTML = `
      <div class="card-head">
        <div><h2>Signals Pipeline</h2><p class="muted small">Validated intelligence vs filtered noise</p></div>
        <div class="card-controls">
          <button class="widget-nav-btn" data-jump-tab="researcher" type="button">Open Researcher →</button>
          <button class="btn btn-icon" data-refresh-section="researcher" type="button" title="Refresh signals">↻</button>
        </div>
      </div>
      <div class="stat-row"><span>Total signals tracked</span><strong>${esc(sigSum.total || 0)}</strong></div>
      <div class="stat-row"><span>Strong signals (≥70)</span><span class="badge badge-ok">${esc(sigSum.strong || 0)}</span></div>
      <div class="stat-row"><span>Used in active strategies</span><strong>${esc(sigSum.used || 0)}</strong></div>
      <div class="stat-row"><span>Filtered (contradicted / noise)</span><span class="badge badge-danger">${esc(sigSum.filtered || 0)}</span></div>
    `;
    wrap.appendChild(wSig);

    // Custom User Widgets loaded from Desk/widgets/*.js
    const helpers = { fmtMoney: (n) => fmtMoney(n, vault), fmtPct, esc, setTab, openStockModal };
    for (const widget of window.DDESK_WIDGETS) {
      try {
        const card = document.createElement("article");
        card.className = "card";
        card.innerHTML = `<div class="card-head"><div><h2>${esc(widget.title || widget.id)}</h2></div><span class="badge badge-info">Custom</span></div>`;
        const body = widget.render(state.data, helpers);
        if (body instanceof Node) card.appendChild(body);
        wrap.appendChild(card);
      } catch (err) {
        console.error("Custom widget failed:", widget?.id, err);
      }
    }

    const wExt = document.createElement("article");
    wExt.className = "card custom-slot";
    wExt.innerHTML = `
      <div class="card-head" style="margin-bottom:4px">
        <h2>+ Add Your Own Widget</h2>
        <button class="widget-nav-btn" data-jump-tab="desk" type="button">System →</button>
      </div>
      <p class="muted small">Drop any <code>.js</code> file into <code>Desk/widgets/</code> pushing to <code>window.DDESK_WIDGETS</code> — zero build step required.</p>
    `;
    wrap.appendChild(wExt);
  }

  /* --- Render: Strength-Coded & Causal Sankey + Live Inspector ------------------------ */

  function renderSankeyInspector(node) {
    const insp = document.getElementById("sankey-inspector");
    if (!node) {
      insp.innerHTML = `
        <strong style="display:block;margin-bottom:6px">Inspector</strong>
        <p class="muted small">Hover or click any node in the Sankey graph to read the full untruncated label, strength breakdown, and jump directly to its table row or stock audit trail.</p>
      `;
      return;
    }

    const bt = node.backtest || {};
    const parts = [
      `<div class="small muted" style="text-transform:uppercase;letter-spacing:0.05em">${esc(node.group || "node")}</div>`,
      `<strong style="display:block;font-size:14px;margin:2px 0 8px">${esc(node.full_name || node.name)}</strong>`,
    ];

    if (node.strength !== undefined) {
      parts.push(
        `<div class="stat-row"><span>Strength</span><span class="badge ${badgeClass(node.strength_band)}">${esc(node.strength)} / 100 (${esc(node.strength_band)})</span></div>`,
        `<div class="stat-row"><span>Verdict</span><span class="badge ${badgeClass(node.verdict)}">${esc(node.verdict)}</span></div>`,
        `<div class="stat-row"><span>Status</span><span>${node.used ? "Used in strategy" : "Unused / Filtered"}</span></div>`
      );
    }
    if (node.why) parts.push(`<p style="margin:8px 0 4px"><strong>Why:</strong> ${esc(node.why)}</p>`);
    if (node.counter_evidence) parts.push(`<p class="muted small" style="margin:4px 0"><strong>Counter:</strong> ${esc(node.counter_evidence)}</p>`);
    if (node.early_warning) parts.push(`<p class="muted small" style="margin:4px 0"><strong>Early warning:</strong> ${esc(node.early_warning)}</p>`);
    if (bt.sample_size) {
      parts.push(`<div class="stat-row" style="margin-top:6px"><span>Backtest (n=${bt.sample_size})</span><span>hit ${fmtPct(bt.hit_rate, false)} · 90d ${fmtPct(bt.avg_return_90d)}</span></div>`);
    }
    if (node.signal_id) {
      parts.push(`<button class="btn btn-sm" style="margin-top:10px;width:100%;justify-content:center" data-jump-signal="${esc(node.signal_id)}" type="button">Jump to Signals Table ↓</button>`);
    }
    if (node.symbol) {
      parts.push(`<button class="btn btn-sm" style="margin-top:10px;width:100%;justify-content:center" data-open-stock="${esc(node.symbol)}" type="button">Open ${esc(node.symbol)} Audit Trail →</button>`);
    }
    insp.innerHTML = parts.join("");
  }

  function renderSankey(container, graph) {
    const nodes = graph?.nodes || [];
    const links = graph?.links || [];
    const colHeaders = graph?.columns || [];

    // Legend
    const leg = document.getElementById("sankey-legend");
    if (state.sankeyMode === "signals") {
      document.getElementById("sankey-title").textContent = "Signal Flow Sankey (Color-Coded by Strength)";
      leg.innerHTML = `
        <span><i class="sw" style="background:var(--ok)"></i>Strong signal (≥70)</span>
        <span><i class="sw" style="background:var(--warn)"></i>Medium (45–69)</span>
        <span><i class="sw" style="background:var(--danger)"></i>Weak / Filtered (&lt;45)</span>
        <span><i class="sw" style="background:var(--accent)"></i>Target / Destination</span>`;
    } else {
      document.getElementById("sankey-title").textContent = "Relationship Map (Theses › Drivers › Stocks › Anti-Theses)";
      leg.innerHTML = `
        <span><i class="sw" style="background:var(--thesis)"></i>Macro Thesis</span>
        <span><i class="sw" style="background:var(--company)"></i>Company Story</span>
        <span><i class="sw" style="background:var(--driver)"></i>Driver</span>
        <span><i class="sw" style="background:var(--ok)"></i>Stock</span>
        <span><i class="sw" style="background:var(--danger)"></i>Anti-Thesis / Headwind</span>`;
    }

    if (!nodes.length || !links.length) {
      container.innerHTML = `<p class="muted">No flow links yet. Add signals in <code>Researcher/claims/signals.jsonl</code> or link theses and drivers.</p>`;
      renderSankeyInspector(null);
      return;
    }

    const cols = new Map();
    nodes.forEach((n, idx) => {
      const c = Number(n.col ?? 0);
      if (!cols.has(c)) cols.set(c, []);
      cols.get(c).push({ ...n, idx, total: 0 });
    });

    const byIdx = new Map();
    for (const list of cols.values()) list.forEach((n) => byIdx.set(n.idx, n));
    const inSum = new Map();
    const outSum = new Map();
    for (const l of links) {
      const v = Math.max(1, Number(l.value || 1));
      outSum.set(l.source, (outSum.get(l.source) || 0) + v);
      inSum.set(l.target, (inSum.get(l.target) || 0) + v);
    }
    for (const [i, n] of byIdx.entries()) n.total = Math.max(inSum.get(i) || 0, outSum.get(i) || 0, 1);

    const sortedCols = Array.from(cols.keys()).sort((a, b) => a - b);
    const width = 920;
    const height = Math.max(280, Math.max(...sortedCols.map((c) => cols.get(c).length)) * 48 + 46);
    const padX = 16;
    const padTop = 30;
    const nodeW = 14;
    const colGap = sortedCols.length > 1 ? (width - padX * 2 - nodeW) / (sortedCols.length - 1) : 0;

    sortedCols.forEach((c, ci) => {
      const list = cols.get(c);
      const sumVal = list.reduce((a, n) => a + n.total, 0);
      const gap = 12;
      const availH = height - padTop - 16 - gap * Math.max(0, list.length - 1);
      let y = padTop;
      for (const n of list) {
        n.x = padX + ci * colGap;
        n.y = y;
        n.h = Math.max(18, (n.total / sumVal) * availH);
        n.outY = n.y;
        n.inY = n.y;
        y += n.h + gap;
      }
    });

    const nodeColor = (g) => ({
      "signal-strong": "var(--ok)",
      "signal-medium": "var(--warn)",
      "signal-weak": "var(--danger)",
      used: "var(--ok)",
      target: "var(--accent)",
      unused: "var(--muted)",
      source: "var(--accent)",
      thesis: "var(--thesis)",
      "company-thesis": "var(--company)",
      driver: "var(--driver)",
      stock: "var(--ok)",
      anti: "var(--danger)",
    }[g] || "var(--accent)");

    const linkColor = (band) => (band === "strong" ? "var(--ok)" : band === "medium" ? "var(--warn)" : "var(--danger)");

    const parts = [`<svg class="sankey-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="Sankey flow diagram">`];
    sortedCols.forEach((c, ci) => {
      const x = padX + ci * colGap;
      const anchor = ci === sortedCols.length - 1 ? "end" : "start";
      const tx = ci === sortedCols.length - 1 ? x + nodeW : x;
      parts.push(`<text x="${tx}" y="15" text-anchor="${anchor}" fill="var(--muted)" font-size="11" font-weight="700" style="text-transform:uppercase">${esc(colHeaders[ci] || "")}</text>`);
    });

    links.forEach((l, li) => {
      const src = byIdx.get(l.source);
      const dst = byIdx.get(l.target);
      if (!src || !dst) return;
      const v = Math.max(1, Number(l.value || 1));
      const sh = (v / src.total) * src.h;
      const dh = (v / dst.total) * dst.h;
      const strokeW = Math.max(2.5, Math.min(sh, dh));
      const x0 = src.x + nodeW;
      const y0 = src.outY + strokeW / 2;
      const x1 = dst.x;
      const y1 = dst.inY + strokeW / 2;
      src.outY += sh;
      dst.inY += dh;
      const mx = (x0 + x1) / 2;
      parts.push(
        `<path class="sankey-link" data-link-idx="${li}" data-node-idx="${src.signal_id ? src.idx : dst.idx}" d="M${x0},${y0} C${mx},${y0} ${mx},${y1} ${x1},${y1}" stroke="${linkColor(l.band)}" stroke-width="${strokeW.toFixed(1)}"><title>${esc(src.full_name || src.name)} → ${esc(dst.full_name || dst.name)}</title></path>`
      );
    });

    for (const n of byIdx.values()) {
      const isRight = n.x > width * 0.72;
      const labelX = isRight ? n.x - 8 : n.x + nodeW + 8;
      const anchor = isRight ? "end" : "start";
      parts.push(
        `<g class="sankey-node" data-node-idx="${n.idx}">` +
        `<rect x="${n.x}" y="${n.y}" width="${nodeW}" height="${n.h}" rx="3" fill="${nodeColor(n.group)}"><title>${esc(n.full_name || n.name)}</title></rect>` +
        `<text class="sankey-label" x="${labelX}" y="${n.y + n.h / 2 + 4}" text-anchor="${anchor}">${esc(n.name)}</text>` +
        `</g>`
      );
    }
    parts.push("</svg>");
    container.innerHTML = parts.join("");

    // Wire hover & click inspector directly to live nodes
    container.querySelectorAll("[data-node-idx]").forEach((el) => {
      const idx = Number(el.dataset.nodeIdx);
      const nodeObj = byIdx.get(idx);
      if (!nodeObj) return;
      el.addEventListener("mouseenter", () => renderSankeyInspector(nodeObj));
      el.addEventListener("click", () => {
        state.selectedSankeyNode = nodeObj;
        renderSankeyInspector(nodeObj);
        if (nodeObj.symbol && state.sankeyMode === "theses") openStockModal(nodeObj.symbol);
      });
    });

    renderSankeyInspector(state.selectedSankeyNode || byIdx.get(1) || nodes[0]);
  }

  /* --- Render: Researcher Tab --------------------------------------------------------- */

  function renderResearcher() {
    const r = state.data.researcher || {};
    const graph = state.sankeyMode === "signals" ? r.sankey : r.thesis_sankey;
    renderSankey(document.getElementById("sankey-wrap"), graph);

    const vFilter = document.getElementById("sig-filter-verdict").value;
    const uFilter = document.getElementById("sig-filter-usage").value;
    const q = document.getElementById("sig-filter-search").value.trim().toLowerCase();

    const rows = (r.signals || []).filter((s) => {
      if (vFilter !== "all" && s.verdict !== vFilter) return false;
      if (uFilter === "used" && !s.used) return false;
      if (uFilter === "unused" && s.used) return false;
      if (q && !`${s.title} ${s.source} ${s.why} ${(s.symbols || []).join(" ")}`.toLowerCase().includes(q)) return false;
      return true;
    });

    const wrap = document.getElementById("signals-table-wrap");
    if (!rows.length) { wrap.innerHTML = `<p class="muted">No signals match the active filters.</p>`; return; }

    wrap.innerHTML = `
      <table>
        <thead>
          <tr><th>Signal</th><th>Source</th><th>Strength</th><th>Verdict</th><th>Usage</th><th>Why &amp; Counter-Evidence</th><th>Backtest / Validation</th></tr>
        </thead>
        <tbody>
          ${rows.map((s) => {
            const bt = s.backtest || {};
            const btHtml = bt.sample_size
              ? `<span class="badge ${badgeClass(bt.status)}">${esc(bt.status || "tested")}</span><div class="small muted">n=${bt.sample_size} · hit ${fmtPct(bt.hit_rate, false)} · 90d ${fmtPct(bt.avg_return_90d)}</div>`
              : `<span class="muted small">Not tested yet</span>`;
            return `
              <tr id="signal-row-${esc(s.id)}">
                <td><strong>${esc(s.title)}</strong><div class="small muted">${esc(s.date)} · ${(s.symbols || []).map(symBtn).join(" ") || "macro"}</div></td>
                <td>${esc(s.source)}</td>
                <td>
                  <strong>${esc(s.strength)}</strong>
                  <div class="bar-track" style="margin-top:4px"><div class="bar-fill ${s.strength >= 70 ? "ok" : s.strength >= 45 ? "warn" : "danger"}" style="width:${Math.min(100, s.strength)}%"></div></div>
                </td>
                <td><span class="badge ${badgeClass(s.verdict)}">${esc(s.verdict)}</span></td>
                <td>${s.used ? `<span class="badge badge-ok">Used</span><div class="small muted">${esc(s.used_in)}</div>` : `<span class="badge badge-muted">Unused</span>`}</td>
                <td><div>${esc(s.why)}</div>${s.counter_evidence ? `<div class="small muted"><strong>Counter:</strong> ${esc(s.counter_evidence)}</div>` : ""}</td>
                <td>${btHtml}</td>
              </tr>`;
          }).join("")}
        </tbody>
      </table>`;
  }

  /* --- Render: Trader Tab ------------------------------------------------------------- */

  function renderTrader() {
    const t = state.data.trader || {};
    const v = state.data.vault || {};
    const sum = t.summary || {};

    // Summary Header KPI Strip
    document.getElementById("trader-summary-strip").innerHTML = [
      ["Screener Buckets", sum.screener_buckets ?? 0, "Independent lists"],
      ["Candidates", sum.candidates ?? 0, `${Math.round((sum.confluence_pct || 0) * 100)}% thesis confluence`],
      ["Waiting / Cleared", sum.waiting_plans ?? 0, "Ready for your yes"],
      ["Vetoed / Passed", sum.vetoed_or_passed ?? 0, "Saved from bias"],
      ["Active Ladders", sum.active_ladders ?? 0, "Planned price levels"],
      ["Backtest Trials", sum.backtest_trials ?? 0, `${sum.champion_strategies ?? 0} champion strategy`],
    ].map(([k, val, sub]) => `<div class="kpi-tile"><div class="k">${esc(k)}</div><div class="v">${esc(val)}</div><div class="s">${esc(sub)}</div></div>`).join("");

    // Multi-Screener Bucket Pills
    const screener = t.screener || [];
    const buckets = t.screener_buckets || [];
    const bucketBar = document.getElementById("screener-buckets-bar");
    bucketBar.innerHTML =
      `<button class="bucket-pill ${state.screenerBucket === "all" ? "is-active" : ""}" data-bucket="all" type="button">All Buckets (${screener.length})</button>` +
      buckets.map((b) => `
        <button class="bucket-pill ${state.screenerBucket === b.name ? "is-active" : ""}" data-bucket="${esc(b.name)}" type="button">
          ${esc(b.name)} <span>(${b.count})</span>
        </button>`).join("");

    const secSel = document.getElementById("scr-filter-sector");
    const prevSec = secSel.value || "all";
    const sectors = Array.from(new Set(screener.map((r) => r.sector).filter(Boolean))).sort();
    secSel.innerHTML = `<option value="all">All sectors</option>` + sectors.map((s) => `<option value="${esc(s)}">${esc(s)}</option>`).join("");
    secSel.value = sectors.includes(prevSec) ? prevSec : "all";

    const stFilter = document.getElementById("scr-filter-status").value;
    const confOnly = document.getElementById("scr-filter-confluence").checked;
    const q = document.getElementById("scr-filter-search").value.trim().toLowerCase();

    const filteredScr = screener.filter((r) => {
      if (state.screenerBucket !== "all" && r.screener !== state.screenerBucket) return false;
      if (secSel.value !== "all" && r.sector !== secSel.value) return false;
      if (stFilter !== "all" && r.status !== stFilter) return false;
      if (confOnly && (!r.thesis_confluence || r.thesis_confluence === "none")) return false;
      if (q && !`${r.screener} ${r.symbol} ${r.company} ${r.setup} ${r.notes} ${r.thesis_confluence}`.toLowerCase().includes(q)) return false;
      return true;
    });

    document.getElementById("screener-table-wrap").innerHTML = filteredScr.length
      ? `<table>
          <thead><tr><th>Screener Bucket</th><th>Symbol</th><th>Sector</th><th>Setup</th><th class="num">Price</th><th class="num">Score</th><th>Status</th><th>Thesis Confluence</th><th>Notes</th></tr></thead>
          <tbody>${filteredScr.map((r) => `
            <tr>
              <td><span class="badge badge-info">${esc(r.screener)}</span></td>
              <td>${symBtn(r.symbol)}<div class="small muted">${esc(r.company)}</div></td>
              <td>${esc(r.sector)}</td>
              <td>${esc(r.setup)}</td>
              <td class="num">${r.price ? esc(`${v.currency_symbol}${r.price}`) : "—"}</td>
              <td class="num"><strong>${esc(r.score)}</strong></td>
              <td><span class="badge ${badgeClass(r.status)}">${esc(r.status)}</span></td>
              <td>${r.thesis_confluence && r.thesis_confluence !== "none" ? `<code>${esc(r.thesis_confluence)}</code>` : `<span class="badge badge-warn">None</span>`}</td>
              <td class="small">${esc(r.notes)}</td>
            </tr>`).join("")}
          </tbody></table>`
      : `<p class="muted">No screener rows match current filters.</p>`;

    const renderPlanList = (elId, items, emptyText) => {
      const el = document.getElementById(elId);
      if (!items.length) { el.innerHTML = `<p class="muted small">${esc(emptyText)}</p>`; return; }
      el.innerHTML = items.map((p) => `
        <div class="stat-row" style="flex-direction:column;align-items:stretch;gap:4px">
          <div style="display:flex;justify-content:space-between;align-items:center">
            <div><strong>${esc(p.id)}</strong> · ${symBtn(p.symbol)}</div>
            <span class="badge ${badgeClass(p.status)}">${esc(p.status)}</span>
          </div>
          <div class="small muted">Entry ${esc(v.currency_symbol)}${esc(p.entry)} · Stop ${esc(v.currency_symbol)}${esc(p.stop)} · Target ${esc(v.currency_symbol)}${esc(p.target)} · ${esc(p.shares)} sh (risk ${esc(fmtMoney(p.risk_amount, v))})</div>
          ${p.reason ? `<div class="small">${esc(p.reason)}</div>` : ""}
        </div>`).join("");
    };
    renderPlanList("trader-waiting-wrap", t.plans_waiting || [], "No waiting or proposed plans.");
    renderPlanList("trader-missed-wrap", t.plans_missed_or_vetoed || [], "No vetoed or missed plans.");

    // Ladder Flow
    const ladders = t.ladders || [];
    document.getElementById("trader-ladders-wrap").innerHTML = ladders.length
      ? ladders.map((lad) => `
          <div class="ladder-card">
            <div style="display:flex;justify-content:space-between;align-items:center">
              <div>${symBtn(lad.symbol)} <span class="muted small">· ${esc(lad.playbook)}</span></div>
              <span class="badge badge-info">Now: ${lad.current_price ? esc(`${v.currency_symbol}${lad.current_price}`) : "—"}</span>
            </div>
            ${lad.levels.map((lv) => `
              <div class="ladder-step side-${esc(lv.side)}">
                <div><strong>${esc(lv.id)} ${esc(lv.side)}</strong> @ ${esc(lv.price || "—")} <span class="muted">(${esc(lv.qty || "—")} sh)</span><div class="small muted">${esc(lv.condition)}</div></div>
                <span class="badge ${badgeClass(lv.status)}">${esc(lv.status || "planned")}</span>
              </div>`).join("")}
          </div>`).join("")
      : `<p class="muted small">Add rows under <code>## 1 · Plan &amp; Levels</code> in any company card to see ladder flows.</p>`;

    // Strategy & Ladder Backtest Scorecard
    const bts = t.backtests || [];
    document.getElementById("trader-backtests-wrap").innerHTML = bts.length
      ? `<table>
          <thead><tr><th>Run</th><th>Strategy / Ladder</th><th>Status</th><th>Period</th><th class="num">Trades</th><th class="num">Win Rate</th><th class="num">Avg R</th><th class="num">Max DD</th><th class="num">vs Bench</th><th>Engine &amp; Notes</th></tr></thead>
          <tbody>${bts.map((b) => `
            <tr>
              <td><code>${esc(b.id)}</code><div class="small muted">${esc(b.date)}</div></td>
              <td><strong>${esc(b.name)}</strong><div class="small muted">${esc(b.kind)}</div></td>
              <td><span class="badge ${badgeClass(b.status)}">${esc(b.status)}</span></td>
              <td>${esc(b.period || "—")}</td>
              <td class="num">${esc(b.trades)}</td>
              <td class="num">${esc(fmtPct(b.win_rate, false))}</td>
              <td class="num">${b.avg_r !== null && b.avg_r !== undefined ? `${Number(b.avg_r) >= 0 ? "+" : ""}${Number(b.avg_r).toFixed(2)}R` : "—"}</td>
              <td class="num">${esc(fmtPct(b.max_dd))}</td>
              <td class="num">${esc(fmtPct(b.vs_benchmark))}</td>
              <td class="small"><code>${esc(b.engine || "custom")}</code> ${esc(b.notes)}</td>
            </tr>`).join("")}
          </tbody></table>`
      : `<p class="muted small">No backtest trials logged yet. Run <code>ddesk backtest-log</code> to record results from Python, VectorBT, or TradingView.</p>`;

    // Trades We Did
    const done = t.trades_done || [];
    document.getElementById("trader-done-wrap").innerHTML = done.length
      ? `<table>
          <thead><tr><th>Symbol</th><th>Round</th><th>Opened</th><th>Closed</th><th class="num">Hold</th><th class="num">Avg Buy</th><th class="num">Avg Sell</th><th class="num">Realized P&amp;L</th><th class="num">Return</th><th class="num">+90d Post-Exit</th></tr></thead>
          <tbody>${done.map((r) => `
            <tr>
              <td>${symBtn(r.symbol)}</td>
              <td>#${esc(r.round)}</td>
              <td>${esc(r.opened)}</td>
              <td>${r.closed === "OPEN" ? `<span class="badge badge-info">OPEN</span>` : esc(r.closed)}</td>
              <td class="num">${esc(r.hold_days)}d</td>
              <td class="num">${esc(v.currency_symbol)}${Number(r.avg_buy).toFixed(2)}</td>
              <td class="num">${r.avg_sell ? `${esc(v.currency_symbol)}${Number(r.avg_sell).toFixed(2)}` : "—"}</td>
              <td class="num">${esc(fmtMoney(r.realized_pnl, v))}</td>
              <td class="num">${esc(fmtPct(r.return_pct))}</td>
              <td class="num">${esc(fmtPct(r.post_exit_90d))}</td>
            </tr>`).join("")}
          </tbody></table>`
      : `<p class="muted">No fills recorded yet.</p>`;
  }

  /* --- Render: Auditor Tab ------------------------------------------------------------ */

  function renderDrawdownSvg(series) {
    if (!series || series.length < 2) return `<p class="muted small">Not enough history for drawdown curve.</p>`;
    const w = 440, h = 110, pad = 10;
    const minDd = Math.min(-0.05, ...series.map((p) => Number(p.drawdown || 0)));
    const pts = series.map((p, i) => {
      const x = pad + (i / (series.length - 1)) * (w - pad * 2);
      const y = pad + (Number(p.drawdown || 0) / minDd) * (h - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    return `<svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;display:block;margin:8px 0">
      <line x1="${pad}" y1="${pad}" x2="${w - pad}" y2="${pad}" stroke="var(--border)" stroke-dasharray="3 3" />
      <polyline fill="none" stroke="var(--danger)" stroke-width="2" points="${pts.join(" ")}" />
      <text x="${w - pad}" y="${h - 2}" text-anchor="end" font-size="10" fill="var(--muted)">Max DD ${fmtPct(minDd)}</text>
    </svg>`;
  }

  function renderAuditor() {
    const a = state.data.auditor || {};
    const v = state.data.vault || {};
    const alloc = a.allocation;
    const surv = a.survival;

    const allocWrap = document.getElementById("auditor-allocation-wrap");
    if (!alloc) {
      allocWrap.innerHTML = `<p class="muted">Allocation blocked or not built yet (Reconcile status: <strong>${esc(a.reconcile?.status || "never_run")}</strong>).</p>`;
    } else {
      document.getElementById("alloc-subtitle").textContent = `As of ${alloc.as_of} · Book ${fmtMoney(alloc.book_value, v)} · Reconcile: ${alloc.reconcile_status}`;
      const rows = alloc.tables?.[state.allocView] || [];
      if (state.allocView === "driver") {
        allocWrap.innerHTML = `<table>
          <thead><tr><th>Driver</th><th>Gross %</th><th class="num">Gross</th><th class="num">Net Signed</th><th>Names</th></tr></thead>
          <tbody>${rows.map((r) => `
            <tr>
              <td><strong>${esc(r.group)}</strong></td>
              <td><div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, (r.gross_pct || 0) * 100)}%"></div></div><span class="small muted">${esc(fmtPct(r.gross_pct, false))}</span></td>
              <td class="num">${esc(fmtMoney(r.gross_value, v))}</td>
              <td class="num">${esc(fmtMoney(r.net_value, v))} (${esc(fmtPct(r.net_pct))})</td>
              <td>${(r.names || []).map(symBtn).join(" ")}</td>
            </tr>`).join("")}</tbody></table>`;
      } else {
        allocWrap.innerHTML = `<table>
          <thead><tr><th>${esc(state.allocView)}</th><th>% Book</th><th class="num">Value</th><th class="num">Unrealized</th><th>Detail</th></tr></thead>
          <tbody>${rows.map((r) => `
            <tr>
              <td>${state.allocView === "company" ? symBtn(r.group) : `<strong>${esc(r.title || r.group)}</strong>`}${r.status ? ` <span class="badge ${badgeClass(r.status)}">${esc(r.status)}</span>` : ""}</td>
              <td><div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, (r.pct || 0) * 100)}%"></div></div><span class="small muted">${esc(fmtPct(r.pct, false))}</span></td>
              <td class="num">${esc(fmtMoney(r.value, v))}</td>
              <td class="num">${esc(fmtMoney(r.unrealized_pnl, v))}</td>
              <td class="small muted">${r.names ? r.names.map(symBtn).join(" ") : `${esc(r.sector || "")} · ${esc(r.playbook || "")} ${r.thesis_confirmed === false ? "· UNCONFIRMED" : ""}`}</td>
            </tr>`).join("")}</tbody></table>`;
      }
    }

    const survWrap = document.getElementById("auditor-survival-wrap");
    if (!surv) {
      survWrap.innerHTML = `<p class="muted small">Run pipeline to compute survivorship checks.</p>`;
    } else {
      const dd = surv.drawdown || {};
      const br = surv.breaches || {};
      const breachList = [
        ...(br.single_name || []).map((b) => `Single-name cap: ${b.symbol} at ${fmtPct(b.pct, false)} (limit ${fmtPct(b.limit, false)})`),
        ...(br.sector || []).map((b) => `Sector cap: ${b.sector} at ${fmtPct(b.pct, false)} (limit ${fmtPct(b.limit, false)})`),
        ...(br.thesis || []).map((b) => `Thesis cap: ${b.thesis} at ${fmtPct(b.pct, false)} (limit ${fmtPct(b.limit, false)})`),
        ...(br.liquidity || []).map((b) => `Liquidity: ${b.symbol} needs ${b.exit_days}d to exit`),
      ];
      survWrap.innerHTML = `
        <div class="stat-row"><span>Drawdown status</span><span class="badge ${badgeClass(dd.state)}">${esc(dd.state || "ok")}</span></div>
        <div class="stat-row"><span>Current / Max drawdown</span><strong>${esc(fmtPct(dd.current_dd))} / ${esc(fmtPct(dd.max_dd))}</strong></div>
        ${renderDrawdownSvg(dd.series)}
        <div class="small muted" style="margin:6px 0 4px"><strong>Active Breaches (Block New Buys):</strong></div>
        ${breachList.length ? breachList.map((b) => `<div class="stat-row"><span>${esc(b)}</span><span class="badge badge-danger">Cap</span></div>`).join("") : `<p class="muted small">None — all caps green.</p>`}
      `;
    }

    const shockWrap = document.getElementById("auditor-shocks-wrap");
    if (!surv) {
      shockWrap.innerHTML = `<p class="muted small">No shock data.</p>`;
    } else {
      const rows = [...(surv.stress_shocks?.top_names || [])];
      const sec = surv.stress_shocks?.largest_sector;
      shockWrap.innerHTML = `<table>
        <thead><tr><th>Stress Scenario</th><th class="num">Est. Loss</th><th class="num">Book Impact</th></tr></thead>
        <tbody>
          ${rows.map((s) => `<tr><td>${symBtn(s.symbol)} ${esc(fmtPct(s.shock_pct))}</td><td class="num">${esc(fmtMoney(s.loss, v))}</td><td class="num">${esc(fmtPct(-s.book_impact_pct))}</td></tr>`).join("")}
          ${sec ? `<tr><td>Largest sector (<strong>${esc(sec.sector)}</strong>) ${esc(fmtPct(sec.shock_pct))}</td><td class="num">${esc(fmtMoney(sec.loss, v))}</td><td class="num">${esc(fmtPct(-sec.book_impact_pct))}</td></tr>` : ""}
        </tbody></table>`;
    }

    const actorFilter = document.getElementById("audit-filter-actor").value;
    const logs = (a.audit_log || []).filter((e) => actorFilter === "all" || String(e.actor).toLowerCase() === actorFilter);
    document.getElementById("auditor-log-wrap").innerHTML = logs.length
      ? logs.map((e) => `
          <details class="audit-item" ${state.auditExpandedAll ? "open" : ""}>
            <summary>
              <div>
                <span class="badge ${badgeClass(e.status)}">${esc(e.status || e.kind)}</span>
                <strong style="margin-left:6px">${esc(e.target || e.kind)}</strong>
                <span class="muted"> — ${esc(e.summary)}</span>
              </div>
              <span class="small muted">${esc(e.actor)} · ${esc(String(e.ts || "").replace("T", " ").slice(0, 19))}</span>
            </summary>
            <pre>${esc(JSON.stringify(e.detail, null, 2))}</pre>
          </details>`).join("")
      : `<p class="muted small">No audit log entries match this filter.</p>`;
  }

  /* --- Render: Desk / System Tab ------------------------------------------------------ */

  function renderDesk() {
    const d = state.data.desk || {};
    const run = d.run || {};
    document.getElementById("desk-run-date").textContent = `Last pipeline run: ${run.run_date || "never"}`;

    const stages = run.stages || [];
    document.getElementById("desk-stages-wrap").innerHTML = stages.length
      ? `<table><thead><tr><th>Stage</th><th>Status</th><th>Details</th><th class="num">Time</th></tr></thead>
          <tbody>${stages.map((s) => `
            <tr><td><code>${esc(s.stage)}</code></td><td><span class="badge ${badgeClass(s.status)}">${esc(s.status)}</span></td><td class="small">${esc(s.note)}</td><td class="num muted">${esc(s.seconds)}s</td></tr>`).join("")}
          </tbody></table>`
      : `<p class="muted small">Click "Rebuild Offline" to run all deterministic stages.</p>`;

    const widgets = d.custom_widgets || [];
    const manErrs = d.manifest_errors || [];
    const quickCmds = ["run", "run_offline", "reconcile", "survival", "check"];
    document.getElementById("desk-extensions-wrap").innerHTML = `
      <div class="stat-row"><span>Manifest integrity</span><span class="badge ${manErrs.length ? "badge-danger" : "badge-ok"}">${manErrs.length ? `${manErrs.length} error(s)` : "Valid"}</span></div>
      <div class="stat-row"><span>Loaded custom widgets</span><strong>${widgets.length}</strong></div>
      ${widgets.map((w) => `<div class="stat-row"><code>Desk/widgets/${esc(w)}</code><span class="badge badge-info">Loaded</span></div>`).join("")}
      <div class="small muted" style="margin-top:10px"><strong>Copy CLI commands for this vault:</strong></div>
      ${quickCmds.map((k) => `<div class="cmd-row"><code>${esc(cliCommandFor(k))}</code><button class="btn btn-sm" data-copy-cmd="${esc(k)}" type="button">📋 Copy</button></div>`).join("")}
    `;

    const fmtTomlVal = (v) => {
      if (typeof v === "string") return `"${v}"`;
      if (Array.isArray(v)) return `[${v.map(fmtTomlVal).join(", ")}]`;
      return String(v);
    };
    const renderTomlSection = (section, obj) => {
      const lines = [`[${section}]`];
      const nested = [];
      for (const [k, v] of Object.entries(obj || {})) {
        if (v && typeof v === "object" && !Array.isArray(v)) {
          nested.push([`${section}.${k}`, v]);
        } else {
          lines.push(`${k} = ${fmtTomlVal(v)}`);
        }
      }
      for (const [sub, subObj] of nested) {
        lines.push("", `[${sub}]`);
        for (const [sk, sv] of Object.entries(subObj)) {
          lines.push(`${sk} = ${fmtTomlVal(sv)}`);
        }
      }
      return lines.join("\n");
    };

    const cfg = d.config_summary || {};
    document.getElementById("desk-config-wrap").innerHTML = Object.entries(cfg).map(([section, obj]) => `
      <div style="border:1px solid var(--border);border-radius:8px;padding:12px;background:var(--surface-2)">
        <pre style="margin:0;font-family:var(--font-mono);font-size:12px;line-height:1.55;overflow-x:auto">${esc(renderTomlSection(section, obj))}</pre>
      </div>`).join("");
  }

  function renderAll() {
    if (!state.data) return;
    renderHeader();
    renderHome();
    renderResearcher();
    renderTrader();
    renderAuditor();
    renderDesk();
  }

  /* --- Wiring Events ------------------------------------------------------------------ */

  function setupEvents() {
    applyTheme(localStorage.getItem("ddesk.theme") || "auto");

    document.getElementById("theme-toggle-btn").addEventListener("click", () => {
      const cur = document.documentElement.dataset.theme || "auto";
      applyTheme(THEMES[(THEMES.indexOf(cur) + 1) % THEMES.length]);
    });

    document.getElementById("global-refresh-btn").addEventListener("click", () => {
      fetchBoard(true).then(() => showToast("Reloaded all views.", 1800));
    });

    document.getElementById("auto-refresh-select").addEventListener("change", (e) => {
      clearInterval(state.autoRefreshTimer);
      const ms = Number(e.target.value || 0);
      if (ms > 0) {
        state.autoRefreshTimer = setInterval(() => fetchBoard(true), ms);
        showToast(`Auto-refresh set to ${ms / 60000}m.`, 1800);
      }
    });

    const dlg = document.getElementById("stock-dialog");
    document.getElementById("stock-dialog-close").addEventListener("click", () => dlg.close());
    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });

    document.addEventListener("click", (e) => {
      const stockBtn = e.target.closest("[data-open-stock]");
      if (stockBtn) { openStockModal(stockBtn.dataset.openStock); return; }

      const copyRaw = e.target.closest("[data-copy-raw]");
      if (copyRaw) { copyCli(copyRaw.dataset.copyRaw); return; }

      const copyKey = e.target.closest("[data-copy-cmd]");
      if (copyKey) { copyCli(cliCommandFor(copyKey.dataset.copyCmd)); return; }

      const jumpSig = e.target.closest("[data-jump-signal]");
      if (jumpSig) {
        document.getElementById("sig-filter-verdict").value = "all";
        document.getElementById("sig-filter-usage").value = "all";
        document.getElementById("sig-filter-search").value = "";
        renderResearcher();
        const row = document.getElementById(`signal-row-${jumpSig.dataset.jumpSignal}`);
        if (row) {
          row.scrollIntoView({ behavior: "smooth", block: "center" });
          row.classList.add("row-flash");
          setTimeout(() => row.classList.remove("row-flash"), 1600);
        }
        return;
      }

      const bucketBtn = e.target.closest("[data-bucket]");
      if (bucketBtn) { state.screenerBucket = bucketBtn.dataset.bucket; renderTrader(); return; }

      const tabBtn = e.target.closest("[data-tab]");
      if (tabBtn) { setTab(tabBtn.dataset.tab); return; }

      const jump = e.target.closest("[data-jump-tab]");
      if (jump) { setTab(jump.dataset.jumpTab); return; }

      const secRef = e.target.closest("[data-refresh-section]");
      if (secRef) { refreshSection(secRef.dataset.refreshSection); return; }

      const actBtn = e.target.closest("[data-action]");
      if (actBtn) { runSafeAction(actBtn.dataset.action); return; }

      const skBtn = e.target.closest("[data-sankey-mode]");
      if (skBtn) {
        state.sankeyMode = skBtn.dataset.sankeyMode;
        state.selectedSankeyNode = null;
        document.querySelectorAll("[data-sankey-mode]").forEach((b) => b.classList.toggle("is-active", b === skBtn));
        renderResearcher();
        return;
      }

      const alBtn = e.target.closest("[data-alloc-view]");
      if (alBtn) {
        state.allocView = alBtn.dataset.allocView;
        document.querySelectorAll("[data-alloc-view]").forEach((b) => b.classList.toggle("is-active", b === alBtn));
        renderAuditor();
      }
    });

    ["sig-filter-verdict", "sig-filter-usage", "sig-filter-search"].forEach((id) =>
      document.getElementById(id).addEventListener("input", renderResearcher)
    );
    ["scr-filter-sector", "scr-filter-status", "scr-filter-confluence", "scr-filter-search"].forEach((id) =>
      document.getElementById(id).addEventListener("input", renderTrader)
    );
    document.getElementById("audit-filter-actor").addEventListener("change", renderAuditor);

    document.getElementById("audit-expand-all-btn").addEventListener("click", (e) => {
      state.auditExpandedAll = !state.auditExpandedAll;
      e.target.textContent = state.auditExpandedAll ? "Collapse All" : "Expand All";
      renderAuditor();
    });
  }

  setupEvents();
  fetchBoard(false).catch((err) => showToast(`Failed to load board: ${err.message}`, 6000));
})();
