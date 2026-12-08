/* Aurelia Quant II Dashboard Controller */

(() => {
  "use strict";

  const TRIGGER_ENDPOINT =
    "https://aurelia-quant-v2-cron.roicortegosoperez.workers.dev/trigger";

  const state = {
    portfolio: null,
    history: null,
    news: null,
    chart: null,
    chartRange: "ALL",
    tradeFilter: "ALL",
    tradeQuery: "",
    screenerQuery: "",
    newsFilter: "ALL",
    newsQuery: "",
  };

  const eurFmt = new Intl.NumberFormat("es-ES", { style: "currency", currency: "EUR", minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const numFmt = new Intl.NumberFormat("es-ES", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const qtyFmt = new Intl.NumberFormat("es-ES", { minimumFractionDigits: 2, maximumFractionDigits: 6 });

  const formatEur = (v) => eurFmt.format(Number(v || 0));
  const formatSignedEur = (v) => `${Number(v || 0) > 0 ? "+" : ""}${eurFmt.format(Number(v || 0))}`;
  const formatSignedPct = (v) => `${Number(v || 0) > 0 ? "+" : ""}${numFmt.format(Number(v || 0))}%`;

  function formatDateTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("es-ES", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
  }

  function formatShortDate(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("es-ES", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
  }

  function formatRelativeTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    const diff = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
    if (diff < 60) return "hace unos segundos";
    const m = Math.floor(diff / 60);
    if (m < 60) return `hace ${m} min`;
    const h = Math.floor(m / 60);
    if (h < 24) return `hace ${h} h`;
    return `hace ${Math.floor(h / 24)} d`;
  }

  function escapeHtml(s) {
    return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  async function fetchJson(path) {
    const resp = await fetch(`${path}?t=${Date.now()}`, { cache: "no-store" });
    if (!resp.ok) throw new Error(`HTTP ${resp.status} al cargar ${path}`);
    return resp.json();
  }

  function showToast(msg, variant = "") {
    const el = document.getElementById("bot-toast");
    if (!el) return;
    if (!msg) { el.hidden = true; return; }
    el.textContent = msg;
    el.className = `bot-toast${variant ? ` ${variant}` : ""}`;
    el.hidden = false;
  }

  function showError(msg) {
    const el = document.getElementById("error-banner");
    if (!el) return;
    if (!msg) { el.hidden = true; return; }
    el.textContent = msg;
    el.hidden = false;
  }

  function renderHeaderAndKpis() {
    const p = state.portfolio;
    if (!p) return;

    document.getElementById("fund-name").textContent = p.fund_name || "Aurelia Quant II";
    document.getElementById("last-updated-text").textContent = formatDateTime(p.last_updated);
    document.getElementById("run-relative-time").textContent = formatRelativeTime(p.last_updated);

    const statusBadge = document.getElementById("run-status-badge");
    const runStatus = p.last_run_status || "INITIALIZED";
    statusBadge.textContent = runStatus;
    statusBadge.className = `run-badge${runStatus === "OK" ? " ok" : ""}`;
    document.getElementById("last-run-summary").textContent = p.last_run_summary || "";

    // Macro regime bar
    const mr = p.macro_regime || {};
    const reg = (mr.regime || "BULL").toUpperCase();
    const pill = document.getElementById("regime-pill");
    pill.textContent = reg;
    pill.className = `regime-pill${reg === "CAUTIOUS" ? " cautious" : reg === "BEAR" ? " bear" : ""}`;
    document.getElementById("regime-desc").textContent = mr.description || "";
    document.getElementById("macro-spy").textContent = mr.spy_price ? `$${numFmt.format(mr.spy_price)}` : "—";
    document.getElementById("macro-vix").textContent = mr.vix ? numFmt.format(mr.vix) : "—";
    document.getElementById("macro-cap").textContent = mr.exposure_cap_pct ? `${mr.exposure_cap_pct}%` : "—";
    document.getElementById("macro-scanned").textContent = `${p.scanned_count || 0} / ${p.universe_count || 1000}`;

    document.getElementById("fx-rate-badge").textContent = `EUR/USD ${Number(p.eur_usd_rate || 1.08).toFixed(4)}`;
    document.getElementById("kpi-total-value").textContent = formatEur(p.total_value);
    document.getElementById("kpi-positions-value").textContent = formatEur(p.positions_value);

    const retEur = Number(p.total_return_eur || 0);
    const retPct = Number(p.total_return_pct || 0);
    const retEurEl = document.getElementById("kpi-return-eur");
    const retPctEl = document.getElementById("kpi-return-pct");
    retEurEl.textContent = formatSignedEur(retEur);
    retPctEl.textContent = formatSignedPct(retPct);
    retEurEl.className = `kpi-value mono${retEur > 0 ? " positive" : retEur < 0 ? " negative" : ""}`;
    retPctEl.className = `delta-badge mono${retEur > 0 ? " positive" : retEur < 0 ? " negative" : ""}`;

    const totalVal = Number(p.total_value || 0);
    const cashVal = Number(p.cash || 0);
    document.getElementById("kpi-cash").textContent = formatEur(cashVal);
    document.getElementById("kpi-cash-pct").textContent = `${numFmt.format(totalVal > 0 ? (cashVal / totalVal) * 100 : 100)}%`;
    document.getElementById("kpi-commissions").textContent = formatEur(p.total_commissions);
    document.getElementById("kpi-trades").textContent = String(p.total_trades || 0);

    const w = Number(p.winning_trades || 0);
    const l = Number(p.losing_trades || 0);
    document.getElementById("kpi-win-loss").textContent = w + l > 0 ? `${w}W · ${l}L (${((w / (w + l)) * 100).toFixed(0)}%)` : "Sin cierres todavía";
  }

  function renderAllocation() {
    const container = document.getElementById("allocation-bars");
    const p = state.portfolio;
    if (!container || !p) return;
    const totalVal = Number(p.total_value || 0);
    const cashPct = totalVal > 0 ? (Number(p.cash || 0) / totalVal) * 100 : 100;
    const rows = [
      { label: "Efectivo (EUR)", pct: cashPct, amount: formatEur(p.cash), isCash: true },
      ...(p.positions || []).slice().sort((a, b) => Number(b.weight_pct || 0) - Number(a.weight_pct || 0)).map((pos) => ({
        label: `${pos.ticker} · ${pos.sector || pos.name}`,
        pct: Number(pos.weight_pct || 0),
        amount: formatEur(pos.market_value),
        isCash: false,
      })),
    ];
    container.innerHTML = rows.map((r) => `
      <div class="alloc-row">
        <div class="alloc-meta"><span>${escapeHtml(r.label)}</span><span class="mono">${numFmt.format(r.pct)}% · ${r.amount}</span></div>
        <div class="alloc-track"><div class="alloc-fill ${r.isCash ? "cash" : ""}" style="width:${Math.min(100, Math.max(0, r.pct)).toFixed(1)}%"></div></div>
      </div>`).join("");
  }

  function renderChart() {
    const canvas = document.getElementById("equity-chart");
    const footnote = document.getElementById("chart-footnote");
    if (!canvas || !state.history || typeof Chart === "undefined") return;
    let snaps = state.history.snapshots || [];
    if (state.chartRange !== "ALL") {
      const days = { "7D": 7, "30D": 30, "90D": 90 }[state.chartRange] || 3650;
      const cutoff = Date.now() - days * 86400_000;
      const f = snaps.filter((s) => new Date(s.timestamp).getTime() >= cutoff);
      snaps = f.length ? f : snaps.slice(-1);
    }
    const base = Number(state.portfolio?.initial_capital || 1000);
    const values = snaps.map((s) => Number(s.total_value || base));
    footnote.textContent = snaps.length <= 1
      ? "Datos iniciales (1.000,00 €). La curva se actualizará automáticamente cada 10 minutos."
      : `${snaps.length} puntos · Mín: ${formatEur(Math.min(...values))} · Máx: ${formatEur(Math.max(...values))}`;

    const ctx = canvas.getContext("2d");
    const grad = ctx.createLinearGradient(0, 0, 0, 290);
    grad.addColorStop(0, "rgba(16, 185, 129, 0.24)");
    grad.addColorStop(1, "rgba(16, 185, 129, 0.0)");

    if (state.chart) state.chart.destroy();
    state.chart = new Chart(ctx, {
      type: "line",
      data: {
        labels: snaps.map((s) => formatShortDate(s.timestamp)),
        datasets: [
          { label: "Aurelia Quant II (€)", data: values, borderColor: "#10b981", backgroundColor: grad, borderWidth: 2, fill: true, tension: 0.25, pointRadius: snaps.length <= 2 ? 4 : 0, pointHoverRadius: 5 },
          { label: "Capital Inicial (1.000 €)", data: snaps.map(() => base), borderColor: "rgba(148,163,184,0.45)", borderWidth: 1.4, borderDash: [5, 5], fill: false, pointRadius: 0 },
        ],
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: { legend: { position: "top", align: "end", labels: { color: "#94a3b8", boxWidth: 12, boxHeight: 2 } } },
        scales: {
          x: { grid: { color: "rgba(255,255,255,0.03)" }, ticks: { color: "#64748b", maxTicksLimit: 7, font: { family: "JetBrains Mono", size: 10 } } },
          y: { grid: { color: "rgba(255,255,255,0.05)" }, ticks: { color: "#64748b", font: { family: "JetBrains Mono", size: 11 }, callback: (v) => `${numFmt.format(v)} €` } },
        },
      },
    });
  }

  function renderPositions() {
    const tbody = document.getElementById("positions-tbody");
    const positions = state.portfolio?.positions || [];
    document.getElementById("positions-count-pill").textContent = `${positions.length} ${positions.length === 1 ? "activa" : "activas"}`;
    if (!positions.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">100% en liquidez — Sin posiciones abiertas actualmente.</td></tr>`;
      return;
    }
    tbody.innerHTML = positions.map((pos) => {
      const pnl = Number(pos.unrealized_pnl_eur || 0);
      const cls = pnl > 0 ? "positive" : pnl < 0 ? "negative" : "";
      return `<tr>
        <td><div class="asset-cell"><span class="asset-ticker mono">${escapeHtml(pos.ticker)}</span><span class="asset-name">${escapeHtml(pos.name)} · ${escapeHtml(pos.sector || "")}</span></div></td>
        <td class="num mono">${qtyFmt.format(Number(pos.quantity || 0))}</td>
        <td class="num mono">${formatEur(pos.avg_buy_price)}</td>
        <td class="num mono">${formatEur(pos.current_price)}</td>
        <td class="num mono muted">${formatEur(pos.trailing_stop_price)}<div style="font-size:0.72rem">-${numFmt.format(pos.distance_to_stop_pct || 0)}%</div></td>
        <td class="num mono"><strong>${formatEur(pos.market_value)}</strong></td>
        <td class="num mono ${cls}"><strong>${formatSignedEur(pnl)}</strong><div style="font-size:0.73rem">${formatSignedPct(pos.unrealized_pnl_pct)}</div></td>
        <td class="num mono">${numFmt.format(pos.weight_pct || 0)}%</td>
      </tr>`;
    }).join("");
  }

  function renderScreener() {
    const section = document.getElementById("screener-section");
    const tbody = document.getElementById("screener-tbody");
    const list = state.portfolio?.top_screener || [];
    if (!list.length) { section.hidden = true; return; }
    section.hidden = false;

    const q = state.screenerQuery.toLowerCase();
    const filtered = q ? list.filter((x) => `${x.ticker} ${x.name} ${x.sector} ${x.region}`.toLowerCase().includes(q)) : list;
    document.getElementById("screener-count-pill").textContent = `${state.portfolio?.eligible_count || 0} aptos de ${state.portfolio?.scanned_count || 0}`;

    tbody.innerHTML = filtered.map((m) => `<tr>
      <td><div class="asset-cell"><span class="asset-ticker mono">${escapeHtml(m.ticker)}</span><span class="asset-name">${escapeHtml(m.name)}</span></div></td>
      <td class="muted">${escapeHtml(m.sector)} · ${escapeHtml(m.region)}</td>
      <td class="num mono">${formatEur(m.price_eur)}</td>
      <td class="num mono ${m.ret_3m >= 0 ? "positive" : "negative"}">${formatSignedPct(m.ret_3m)}</td>
      <td class="num mono ${m.rel_strength_spy >= 0 ? "positive" : "negative"}">${formatSignedPct(m.rel_strength_spy)}</td>
      <td class="num mono">${Number(m.trend_r2 || 0).toFixed(2)}</td>
      <td class="num mono muted">${numFmt.format(m.vol_20d || 0)}%</td>
      <td class="num mono">${Number(m.rsi_14 || 50).toFixed(1)}</td>
      <td class="num mono ${m.alpha_score >= 0.45 ? "positive" : ""}"><strong>${m.alpha_score >= 0 ? "+" : ""}${Number(m.alpha_score || 0).toFixed(2)}</strong></td>
    </tr>`).join("");
  }

  function renderTrades() {
    const tbody = document.getElementById("trades-tbody");
    const all = (state.history?.trades || []).slice().reverse();
    const filtered = all.filter((t) => {
      if (state.tradeFilter !== "ALL" && t.type !== state.tradeFilter) return false;
      if (state.tradeQuery) {
        const hay = `${t.ticker} ${t.name} ${t.sector || ""} ${t.reason}`.toLowerCase();
        if (!hay.includes(state.tradeQuery.toLowerCase())) return false;
      }
      return true;
    });
    if (!filtered.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">${all.length ? "Sin coincidencias." : "Aún no se ha ejecutado ninguna operación."}</td></tr>`;
      return;
    }
    tbody.innerHTML = filtered.map((t) => {
      const isBuy = t.type === "COMPRA";
      const pnlHtml = !isBuy && t.realized_pnl_eur != null
        ? `<span class="realized-pnl-tag mono ${t.realized_pnl_eur >= 0 ? "positive" : "negative"}">Resultado neto: ${formatSignedEur(t.realized_pnl_eur)} (${formatSignedPct(t.realized_pnl_pct)})</span>` : "";
      return `<tr>
        <td class="mono" style="white-space:nowrap;font-size:0.78rem">${formatDateTime(t.timestamp)}</td>
        <td><span class="type-badge ${isBuy ? "buy" : "sell"}">${escapeHtml(t.type)}</span></td>
        <td><div class="asset-cell"><span class="asset-ticker mono">${escapeHtml(t.ticker)}</span><span class="asset-name">${escapeHtml(t.name)}</span></div></td>
        <td class="num mono">${qtyFmt.format(Number(t.quantity || 0))}</td>
        <td class="num mono">${formatEur(t.price)}</td>
        <td class="num mono muted">${formatEur(t.commission)}</td>
        <td class="reason-cell">${escapeHtml(t.reason)}${pnlHtml}</td>
      </tr>`;
    }).join("");
  }

  function renderBreakingAlerts() {
    const bar = document.getElementById("breaking-alerts-bar");
    const n = state.news;
    if (!bar || !n) return;
    const alerts = n.breaking_alerts || [];
    const shock = Boolean(n.macro_shock_active);
    if (!alerts.length && !shock) {
      bar.hidden = true;
      return;
    }
    bar.hidden = false;
    bar.className = `breaking-bar${shock ? " shock" : ""}`;
    const vetoes = n.vetoed_tickers || [];
    const vetoTxt = vetoes.length ? ` · Vetos de compra activos: ${vetoes.join(", ")}` : "";
    const headTitle = shock
      ? `ALERTA DE SHOCK MACRO EN TIEMPO REAL (-15% exposición automática)${vetoTxt}`
      : `ALERTAS CRÍTICAS DETECTADAS EN TIEMPO REAL (${alerts.length})${vetoTxt}`;

    bar.innerHTML = `
      <div class="breaking-head">
        <span>${escapeHtml(headTitle)}</span>
        <span class="mono">${n.total_headlines_scanned || 0} titulares analizados</span>
      </div>
      <div class="breaking-items">
        ${alerts.slice(0, 4).map((a) => {
          const href = a.link && /^https?:\/\//i.test(a.link) ? a.link : "#";
          const tks = (a.matched_tickers || []).map((tk) => `<span class="ticker-chip">${escapeHtml(tk)}</span>`).join(" ");
          return `<a class="breaking-link" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">
            <span><strong>${escapeHtml(a.source)}:</strong> ${escapeHtml(a.title)} ${tks}</span>
            <span class="mono muted" style="white-space:nowrap">${formatRelativeTime(a.published)}</span>
          </a>`;
        }).join("")}
      </div>`;
  }

  function renderNews() {
    renderBreakingAlerts();
    const list = document.getElementById("news-list");
    const badge = document.getElementById("overall-sentiment-badge");
    const sub = document.getElementById("news-telemetry-subtitle");
    const n = state.news;
    if (!n) return;

    const ov = Number(n.overall_sentiment || 0);
    badge.textContent = `${n.overall_sentiment_label || "Neutral"} (${ov >= 0 ? "+" : ""}${ov.toFixed(2)})`;
    badge.className = `sentiment-summary-badge${ov >= 0.18 ? " positive" : ov <= -0.18 ? " negative" : ""}`;

    if (sub) {
      const scanned = n.total_headlines_scanned || (n.items || []).length;
      const srcs = n.sources_checked || 0;
      const vetoes = (n.vetoed_tickers || []).length;
      sub.textContent = `${scanned} titulares en tiempo real · ${srcs} fuentes activas · ${vetoes} vetos de riesgo`;
    }

    const allItems = n.items || [];
    const filtered = allItems.filter((it) => {
      if (state.newsFilter === "CRITICAL" && it.impact !== "CRITICAL" && it.impact !== "HIGH") return false;
      if (state.newsFilter === "TICKERS" && !(it.matched_tickers && it.matched_tickers.length)) return false;
      if (!["ALL", "CRITICAL", "TICKERS"].includes(state.newsFilter) && it.topic !== state.newsFilter) return false;
      if (state.newsQuery) {
        const hay = `${it.title} ${it.source} ${it.topic || ""} ${(it.matched_tickers || []).join(" ")}`.toLowerCase();
        if (!hay.includes(state.newsQuery.toLowerCase())) return false;
      }
      return true;
    });

    if (!filtered.length) {
      list.innerHTML = `<p class="empty-state-text">${allItems.length ? "Ningún titular coincide con el filtro." : "Sin titulares todavía."}</p>`;
      return;
    }

    list.innerHTML = filtered.map((it) => {
      const s = Number(it.sentiment_score || 0);
      const href = it.link && /^https?:\/\//i.test(it.link) ? it.link : "#";
      const impactBadge = it.impact === "CRITICAL"
        ? `<span class="impact-chip">CRÍTICA</span>`
        : it.impact === "HIGH"
          ? `<span class="impact-chip high">ALTO IMPACTO</span>`
          : "";
      const topicChip = it.topic ? `<span class="topic-chip">${escapeHtml(it.topic)}</span>` : "";
      const tickerChips = (it.matched_tickers || [])
        .map((tk) => `<span class="ticker-chip">${escapeHtml(tk)}</span>`)
        .join("");
      const ageTxt = formatRelativeTime(it.published) || formatShortDate(it.published);

      return `<a class="news-item" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">
        <div class="news-meta">
          <span>${escapeHtml(it.source)}</span>
          <span class="mono">${escapeHtml(ageTxt)}</span>
        </div>
        <h3 class="news-title">${escapeHtml(it.title)}</h3>
        <div class="news-footer">
          <div class="news-tags">${impactBadge}${topicChip}${tickerChips}</div>
          <span class="news-sent ${s >= 0.18 ? "positive" : s <= -0.18 ? "negative" : ""}">${escapeHtml(it.sentiment_label)} (${s >= 0 ? "+" : ""}${s.toFixed(2)})</span>
        </div>
      </a>`;
    }).join("");
  }

  async function loadAllData() {
    const btn = document.getElementById("reload-btn");
    btn?.classList.add("loading");
    showError("");
    try {
      const [portfolio, history, news] = await Promise.all([
        fetchJson("./data/portfolio.json"),
        fetchJson("./data/history.json"),
        fetchJson("./data/news.json"),
      ]);
      state.portfolio = portfolio;
      state.history = history;
      state.news = news;
      renderHeaderAndKpis();
      renderAllocation();
      renderChart();
      renderPositions();
      renderScreener();
      renderTrades();
      renderNews();
    } catch (err) {
      showError(`Error cargando datos JSON: ${err.message}`);
    } finally {
      btn?.classList.remove("loading");
    }
  }

  async function triggerBotNow() {
    const btn = document.getElementById("trigger-bot-btn");
    const label = document.getElementById("trigger-bot-label");
    if (!btn || btn.disabled) return;
    const prevTs = state.portfolio?.last_updated || "";
    btn.disabled = true;
    btn.classList.add("running");
    if (label) label.textContent = "Lanzando...";
    showToast("Activando escaneo de 1.000 activos en GitHub Actions...");
    try {
      const resp = await fetch(TRIGGER_ENDPOINT, { method: "POST" });
      const data = await resp.json().catch(() => ({}));
      if (resp.status === 429) {
        showToast(data.error || "Espera 60s antes de lanzar otro escaneo manual.", "warn");
        return;
      }
      if (!resp.ok || !data.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      if (label) label.textContent = "Escaneando 1.000...";
      showToast("Motor v2 ejecutándose (~60-90s para escanear 1.000 activos). La web se actualizará sola.");
      const deadline = Date.now() + 150_000;
      while (Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, 10_000));
        try {
          const latest = await fetchJson("./data/portfolio.json");
          if (latest.last_updated && latest.last_updated !== prevTs) {
            await loadAllData();
            showToast(`¡Escaneo completado! Último dato: ${formatDateTime(latest.last_updated)}.`, "success");
            setTimeout(() => showToast(""), 10_000);
            return;
          }
        } catch (_) {}
      }
      await loadAllData();
      showToast("GitHub Pages aún está publicando los datos. Se actualizará automáticamente en 60s.", "warn");
    } catch (err) {
      showToast(`No se pudo activar el bot (${err.message}).`, "warn");
    } finally {
      btn.disabled = false;
      btn.classList.remove("running");
      if (label) label.textContent = "Ejecutar bot ahora";
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.getElementById("trigger-bot-btn")?.addEventListener("click", triggerBotNow);
    document.getElementById("reload-btn")?.addEventListener("click", loadAllData);
    document.querySelectorAll(".range-btn").forEach((b) => b.addEventListener("click", () => {
      document.querySelectorAll(".range-btn").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      state.chartRange = b.dataset.range || "ALL";
      renderChart();
    }));
    document.querySelectorAll(".filter-btn").forEach((b) => b.addEventListener("click", () => {
      document.querySelectorAll(".filter-btn").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      state.tradeFilter = b.dataset.filter || "ALL";
      renderTrades();
    }));
    document.getElementById("trade-search")?.addEventListener("input", (e) => { state.tradeQuery = e.target.value.trim(); renderTrades(); });
    document.getElementById("screener-search")?.addEventListener("input", (e) => { state.screenerQuery = e.target.value.trim(); renderScreener(); });
    document.querySelectorAll(".news-filter-btn").forEach((b) => b.addEventListener("click", () => {
      document.querySelectorAll(".news-filter-btn").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      state.newsFilter = b.dataset.newsFilter || "ALL";
      renderNews();
    }));
    document.getElementById("news-search")?.addEventListener("input", (e) => { state.newsQuery = e.target.value.trim(); renderNews(); });

    loadAllData();
    setInterval(() => { if (!document.hidden) loadAllData(); }, 60_000);
  });
})();
