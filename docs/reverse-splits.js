let allEvents = [];
let ibkrCost = 0.80;
let activeStatus = "UPCOMING";
let sortKey = "display_profit";
let sortDir = "desc";
const expandedKeys = new Set();

const MONTH_NAMES = [
  "Ene", "Feb", "Mar", "Abr", "May", "Jun",
  "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"
];

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeHref(url) {
  try {
    const parsed = new URL(String(url ?? ""));
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return parsed.href;
    }
  } catch (_) {}
  return "#";
}

function fmtPrice(val) {
  if (val === null || val === undefined || val === "") return "—";
  const num = Number(val);
  if (Number.isNaN(num)) return "—";
  return num < 1 ? `$${num.toFixed(4)}` : `$${num.toFixed(2)}`;
}

function fmtSigned(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  const num = Number(val);
  return `${num >= 0 ? "+" : "-"}$${Math.abs(num).toFixed(2)}`;
}

function eventMetricProfit(ev) {
  if (ev.status === "EXECUTED" && ev.profit_gross !== null && ev.profit_gross !== undefined) {
    return Number(ev.profit_gross);
  }
  if (ev.est_profit_gross !== null && ev.est_profit_gross !== undefined) {
    return Number(ev.est_profit_gross);
  }
  return null;
}

function eventEstThresholdProfit(ev) {
  if (ev.est_profit_gross !== null && ev.est_profit_gross !== undefined) {
    return Number(ev.est_profit_gross);
  }
  if (ev.profit_gross !== null && ev.profit_gross !== undefined) {
    return Number(ev.profit_gross);
  }
  return null;
}

function statusBadge(ev) {
  if (ev.status === "UPCOMING") {
    return `<span class="badge badge-open">PRÓXIMO</span>`;
  }
  if (ev.status === "EXECUTED") {
    return `<span class="badge badge-closed">EJECUTADO</span>`;
  }
  return `<span class="badge badge-unspecified">SIN SPLIT</span>`;
}

function roundingBadge(level) {
  if (level === "BENEFICIAL") {
    return `<span class="badge badge-beneficial" title="El 8-K indica redondeo a nivel de beneficiario final">Beneficial</span>`;
  }
  if (level === "PARTICIPANT") {
    return `<span class="badge badge-participant" title="El 8-K indica redondeo a nivel participante DTC / record holder">DTC / Partic.</span>`;
  }
  return `<span class="badge badge-unspecified" title="El 8-K menciona redondeo al alza sin precisar nivel DTC">Sin especificar</span>`;
}

function populateYears(events) {
  const select = document.getElementById("yearFilter");
  const years = new Set();
  for (const e of events) {
    const d = e.split_date || e.filing_date || "";
    if (d.length >= 4) years.add(d.slice(0, 4));
  }
  const sorted = Array.from(years).sort((a, b) => b.localeCompare(a));
  for (const y of sorted) {
    const opt = document.createElement("option");
    opt.value = y;
    opt.textContent = y;
    select.appendChild(opt);
  }
}

function filteredBaseEvents() {
  const onlyMin5 = document.getElementById("onlyMinProfit").checked;
  const rounding = document.getElementById("roundingFilter").value;
  const year = document.getElementById("yearFilter").value;
  const exch = document.getElementById("exchangeFilter").value;
  const q = document.getElementById("searchInput").value.trim().toLowerCase();

  return allEvents.filter((ev) => {
    if (onlyMin5) {
      const estP = eventEstThresholdProfit(ev);
      if (estP === null || estP < 5.0) return false;
    }
    if (rounding !== "ALL" && (ev.rounding_level || "UNSPECIFIED") !== rounding) return false;
    if (year !== "ALL") {
      const ref = ev.split_date || ev.filing_date || "";
      if (!ref.startsWith(year)) return false;
    }
    if (exch !== "ALL" && (ev.exchange || "").toUpperCase() !== exch.toUpperCase()) return false;
    if (q) {
      const hay = `${ev.ticker || ""} ${ev.company_name || ""} ${ev.ratio_display || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function updateKpis() {
  const base = filteredBaseEvents();
  const upcoming5 = allEvents.filter((e) => {
    const p = eventEstThresholdProfit(e);
    return e.status === "UPCOMING" && p !== null && p >= 5.0;
  }).length;
  const executed = base.filter((e) => e.status === "EXECUTED" && e.profit_gross !== null);
  const totalGross = executed.reduce((acc, e) => acc + Number(e.profit_gross || 0), 0);
  const totalNet = executed.reduce((acc, e) => acc + Number(e.profit_ibkr ?? (Number(e.profit_gross || 0) - ibkrCost)), 0);

  document.getElementById("kpiUpcoming").textContent = String(upcoming5);
  document.getElementById("kpiExecuted").textContent = String(executed.length);
  document.getElementById("kpiGross").textContent = fmtSigned(totalGross);
  document.getElementById("kpiNetIbkr").textContent = fmtSigned(totalNet);
}

function sortEvents(list) {
  const copy = [...list];
  const dir = sortDir === "asc" ? 1 : -1;
  copy.sort((a, b) => {
    let va;
    let vb;
    if (sortKey === "display_profit") {
      va = eventMetricProfit(a);
      vb = eventMetricProfit(b);
    } else {
      va = a[sortKey];
      vb = b[sortKey];
    }
    if (va === null || va === undefined || va === "") return 1;
    if (vb === null || vb === undefined || vb === "") return -1;
    if (typeof va === "number" && typeof vb === "number") {
      return (va - vb) * dir;
    }
    return String(va).localeCompare(String(vb)) * dir;
  });
  return copy;
}

function renderTable() {
  updateKpis();
  const tbody = document.getElementById("splitsBody");
  let rows = filteredBaseEvents().filter((ev) => {
    if (activeStatus === "ALL") return true;
    return ev.status === activeStatus;
  });
  rows = sortEvents(rows);

  if (!rows.length) {
    const hint = activeStatus === "UPCOMING"
      ? "No hay reverse splits próximos con estos filtros (prueba a desmarcar 'Solo beneficio ≥ $5' o cambia a 'Ejecutados')."
      : "No hay reverse splits que coincidan con estos filtros.";
    tbody.innerHTML = `<tr><td colspan="12" class="empty">${esc(hint)}</td></tr>`;
    return;
  }

  tbody.innerHTML = rows.map((ev) => {
    const key = ev.event_key || `${ev.ticker}_${ev.filing_date}`;
    const hasSnippet = Boolean(ev.snippet);
    const isExpanded = expandedKeys.has(key);
    const yahooUrl = ev.ticker ? `https://finance.yahoo.com/quote/${encodeURIComponent(ev.ticker)}` : "#";
    const secHref = safeHref(ev.sec_url);

    let postHtml = "—";
    let profitHtml = "—";
    if (ev.status === "EXECUTED") {
      postHtml = `<strong>${esc(fmtPrice(ev.post_price_close))}</strong>`
        + (ev.post_price_open ? `<span class="company-sub">Apert: ${esc(fmtPrice(ev.post_price_open))}</span>` : "");
      const g = Number(ev.profit_gross ?? 0);
      const n = Number(ev.profit_ibkr ?? (g - ibkrCost));
      const cls = n >= 0 ? "pos" : "neg";
      profitHtml = `<span class="${cls}"><strong>${esc(fmtSigned(n))}</strong> neto</span>`
        + `<span class="company-sub">Bruto: ${esc(fmtSigned(g))}</span>`;
    } else if (ev.est_profit_gross !== null && ev.est_profit_gross !== undefined) {
      postHtml = `Est. <strong>${esc(fmtPrice(ev.est_post_price))}</strong>`;
      const g = Number(ev.est_profit_gross);
      const n = Number(ev.est_profit_ibkr ?? (g - ibkrCost));
      const cls = n >= 0 ? "pos" : "neg";
      profitHtml = `<span class="${cls}">Est. <strong>${esc(fmtSigned(n))}</strong></span>`
        + `<span class="company-sub">Bruto: ${esc(fmtSigned(g))}</span>`;
    }

    const detailBtn = hasSnippet
      ? `<button type="button" class="ai-detail-toggle" data-rs-key="${esc(key)}">${isExpanded ? "Ocultar cláusula 8-K ▲" : "Ver cláusula 8-K ▼"}</button>`
      : "";

    const mainRow = `<tr>
      <td>${statusBadge(ev)}</td>
      <td class="company-cell">
        <span class="company-name">${esc(ev.company_name || "—")}</span>
        ${detailBtn}
      </td>
      <td>${ev.ticker ? `<a class="ticker-link" href="${yahooUrl}" target="_blank" rel="noopener noreferrer">${esc(ev.ticker)}</a>` : "—"}</td>
      <td>${esc(ev.exchange || "—")}</td>
      <td>${esc(ev.filing_date || "—")}</td>
      <td>${esc(ev.split_date || "Por confirmar")}</td>
      <td><strong>${esc(ev.ratio_display || "—")}</strong></td>
      <td>${roundingBadge(ev.rounding_level || "UNSPECIFIED")}</td>
      <td>${esc(fmtPrice(ev.buy_price_1sh ?? ev.live_price))}</td>
      <td>${postHtml}</td>
      <td>${profitHtml}</td>
      <td><a class="sec-link" href="${secHref}" target="_blank" rel="noopener noreferrer">8-K ↗</a></td>
    </tr>`;

    if (!hasSnippet || !isExpanded) return mainRow;
    const subRow = `<tr class="ai-detail-row">
      <td colspan="12">
        <div class="ai-detail-box">
          <div class="ai-detail-item">
            <span class="ai-detail-label">Cláusula de redondeo en el 8-K</span>
            <p class="ai-detail-text">${esc(ev.snippet)}</p>
          </div>
        </div>
      </td>
    </tr>`;
    return mainRow + subRow;
  }).join("");
}

function renderProfitChart(rows) {
  const container = document.getElementById("profitChart");
  if (!rows.length) {
    container.innerHTML = `<div class="chart-empty">Sin datos mensuales para graficar.</div>`;
    return;
  }
  const ordered = [...rows].reverse();
  let running = 0;
  const points = ordered.map((r) => {
    running += r.net;
    return { ym: r.ym, label: r.label, val: r.net, cum: running };
  });

  const width = 920;
  const height = 230;
  const padL = 56;
  const padR = 20;
  const padT = 18;
  const padB = 42;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const allVals = points.flatMap((p) => [p.val, p.cum, 0]);
  let minV = Math.min(...allVals);
  let maxV = Math.max(...allVals);
  if (maxV === minV) { maxV += 10; minV -= 10; }
  const margin = (maxV - minV) * 0.12;
  minV -= margin;
  maxV += margin;

  const yOf = (v) => padT + ((maxV - v) / (maxV - minV)) * plotH;
  const zeroY = yOf(0);
  const step = plotW / points.length;
  const barW = Math.max(8, Math.min(34, step * 0.56));

  const bars = points.map((p, i) => {
    const cx = padL + i * step + step / 2;
    const yVal = yOf(p.val);
    const yTop = Math.min(zeroY, yVal);
    const h = Math.max(2, Math.abs(zeroY - yVal));
    const fill = p.val >= 0 ? "#22c55e" : "#ef4444";
    return `<rect x="${(cx - barW / 2).toFixed(1)}" y="${yTop.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="3" fill="${fill}" opacity="0.82"><title>${esc(p.label)}: ${esc(fmtSigned(p.val))} neto (acum: ${esc(fmtSigned(p.cum))})</title></rect>`;
  }).join("");

  const polyPts = points.map((p, i) => {
    const cx = padL + i * step + step / 2;
    return `${cx.toFixed(1)},${yOf(p.cum).toFixed(1)}`;
  }).join(" ");

  const dots = points.map((p, i) => {
    const cx = padL + i * step + step / 2;
    return `<circle cx="${cx.toFixed(1)}" cy="${yOf(p.cum).toFixed(1)}" r="3.4" fill="#38bdf8"><title>${esc(p.label)} acumulado: ${esc(fmtSigned(p.cum))}</title></circle>`;
  }).join("");

  const labels = points.map((p, i) => {
    const cx = padL + i * step + step / 2;
    return `<text x="${cx.toFixed(1)}" y="${height - 14}" text-anchor="middle" fill="#9ca3af" font-size="11">${esc(p.label)}</text>`;
  }).join("");

  const ticks = [maxV, (maxV + minV) / 2, minV].map((v) => {
    const y = yOf(v);
    return `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${width - padR}" y2="${y.toFixed(1)}" stroke="#263248" stroke-dasharray="3 3" />
      <text x="${padL - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="#9ca3af" font-size="11">$${Math.round(v)}</text>`;
  }).join("");

  container.innerHTML = `<svg viewBox="0 0 ${width} ${height}" class="profit-svg" role="img" aria-label="Evolución mensual de beneficio neto IBKR">
    ${ticks}
    <line x1="${padL}" y1="${zeroY.toFixed(1)}" x2="${width - padR}" y2="${zeroY.toFixed(1)}" stroke="#475569" stroke-width="1.2" />
    ${bars}
    <polyline fill="none" stroke="#38bdf8" stroke-width="2.2" points="${polyPts}" />
    ${dots}
    ${labels}
  </svg>`;
}

function renderMonthlySummary() {
  const tbody = document.getElementById("summaryBody");
  const tfoot = document.getElementById("summaryFoot");
  const pill = document.getElementById("summaryTotalPill");

  const executed = filteredBaseEvents().filter((e) => e.status === "EXECUTED" && e.profit_gross !== null);
  const buckets = new Map();
  for (const ev of executed) {
    const ref = ev.split_date || ev.filing_date || "";
    if (ref.length < 7) continue;
    const ym = ref.slice(0, 7);
    if (!buckets.has(ym)) {
      const [y, m] = ym.split("-");
      const mIdx = Number(m) - 1;
      buckets.set(ym, {
        ym,
        label: `${MONTH_NAMES[mIdx] || m} ${y}`,
        count: 0,
        tickers: [],
        cap: 0,
        gross: 0,
        net: 0,
      });
    }
    const b = buckets.get(ym);
    b.count += 1;
    if (ev.ticker) b.tickers.push(ev.ticker);
    b.cap += Number(ev.buy_price_1sh || 0);
    const g = Number(ev.profit_gross || 0);
    const n = Number(ev.profit_ibkr ?? (g - ibkrCost));
    b.gross += g;
    b.net += n;
  }

  const rows = Array.from(buckets.values()).sort((a, b) => b.ym.localeCompare(a.ym));
  renderProfitChart(rows);

  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty">Sin splits ejecutados con estos filtros.</td></tr>`;
    tfoot.innerHTML = "";
    pill.textContent = "Neto IBKR: $0.00";
    return;
  }

  let totCount = 0;
  let totCap = 0;
  let totGross = 0;
  let totNet = 0;

  tbody.innerHTML = rows.map((r) => {
    totCount += r.count;
    totCap += r.cap;
    totGross += r.gross;
    totNet += r.net;
    const cls = r.net >= 0 ? "pos" : "neg";
    const shown = r.tickers.slice(0, 8).join(", ") + (r.tickers.length > 8 ? ` (+${r.tickers.length - 8})` : "");
    return `<tr>
      <td><strong>${esc(r.label)}</strong></td>
      <td>${r.count}</td>
      <td class="company-cell">${esc(shown)}</td>
      <td class="num">$${r.cap.toFixed(2)}</td>
      <td class="num">${esc(fmtSigned(r.gross))}</td>
      <td class="num ${cls}"><strong>${esc(fmtSigned(r.net))}</strong></td>
    </tr>`;
  }).join("");

  const totCls = totNet >= 0 ? "pos" : "neg";
  tfoot.innerHTML = `<tr>
    <td><strong>TOTAL</strong></td>
    <td><strong>${totCount}</strong></td>
    <td></td>
    <td class="num"><strong>$${totCap.toFixed(2)}</strong></td>
    <td class="num"><strong>${esc(fmtSigned(totGross))}</strong></td>
    <td class="num ${totCls}"><strong>${esc(fmtSigned(totNet))}</strong></td>
  </tr>`;
  pill.textContent = `Neto IBKR: ${fmtSigned(totNet)}`;
  pill.className = `total-pill ${totCls}`;
}

function updateSortHeaders() {
  document.querySelectorAll("#splitsTable th.sortable").forEach((th) => {
    const active = th.dataset.sort === sortKey;
    th.classList.toggle("sorted", active);
    const icon = th.querySelector(".sort-icon");
    if (icon) icon.textContent = active ? (sortDir === "asc" ? "↑" : "↓") : "↕";
  });
}

async function init() {
  try {
    const res = await fetch(`data/reverse_splits.json?v=${Date.now()}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    allEvents = Array.isArray(data.events) ? data.events : [];
    if (typeof data.ibkr_tiered_roundtrip_usd === "number") {
      ibkrCost = data.ibkr_tiered_roundtrip_usd;
    }
    document.getElementById("updatedAt").textContent = `Actualizado: ${data.generated_at || "N/D"}`;
    populateYears(allEvents);

    // If there are no upcoming >= $5 events right now, default to EXECUTED so user sees real data immediately
    const hasUpcoming5 = allEvents.some((e) => e.status === "UPCOMING" && (eventEstThresholdProfit(e) ?? 0) >= 5.0);
    if (!hasUpcoming5 && allEvents.some((e) => e.status === "EXECUTED")) {
      activeStatus = "EXECUTED";
      document.querySelectorAll(".tab").forEach((t) => {
        t.classList.toggle("active", t.dataset.status === activeStatus);
      });
    }

    updateSortHeaders();
    renderTable();
    renderMonthlySummary();
  } catch (err) {
    document.getElementById("updatedAt").textContent = "Error cargando datos";
    document.getElementById("splitsBody").innerHTML = `<tr><td colspan="12" class="empty">No se pudo cargar data/reverse_splits.json (${esc(err.message)}).</td></tr>`;
  }
}

document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    activeStatus = btn.dataset.status;
    renderTable();
  });
});

document.querySelectorAll("#splitsTable th.sortable").forEach((th) => {
  th.addEventListener("click", () => {
    const key = th.dataset.sort;
    if (sortKey === key) {
      sortDir = sortDir === "asc" ? "desc" : "asc";
    } else {
      sortKey = key;
      sortDir = (key === "company_name" || key === "ticker" || key === "exchange") ? "asc" : "desc";
    }
    updateSortHeaders();
    renderTable();
  });
});

for (const id of ["onlyMinProfit", "roundingFilter", "yearFilter", "exchangeFilter"]) {
  document.getElementById(id).addEventListener("change", () => {
    renderTable();
    renderMonthlySummary();
  });
}
document.getElementById("searchInput").addEventListener("input", () => {
  renderTable();
  renderMonthlySummary();
});
document.getElementById("splitsBody").addEventListener("click", (event) => {
  const btn = event.target.closest(".ai-detail-toggle");
  if (!btn) return;
  const key = btn.dataset.rsKey;
  if (!key) return;
  if (expandedKeys.has(key)) expandedKeys.delete(key);
  else expandedKeys.add(key);
  renderTable();
});

init();
