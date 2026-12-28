"""Dedicated GitHub Pages HTML/JS views for:
1. OPAs en efectivo + CVR ("CVR Gratis") -> cvr-mergers.html
2. Compras CEO/CFO a mercado abierto (Ventana táctica 30d) -> insider-buys.html
3. Spin-offs tras venta forzada de ETFs (Entrada Día +7 -> 90d) -> spinoffs.html
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


def _build_nav(active_href: str) -> str:
    items = [
        ("index.html", "Tender Offers"),
        ("reverse-splits.html", "Reverse Splits"),
        ("cvr-mergers.html", "OPAs + CVR"),
        ("insider-buys.html", "Insiders 30d"),
        ("spinoffs.html", "Spin-offs Día +7"),
    ]
    links = "\n          ".join(
        f'<a class="nav-link{" active" if href == active_href else ""}" href="{href}">{label}</a>'
        for href, label in items
    )
    return f'<nav class="page-nav" aria-label="Secciones">\n          {links}\n        </nav>'


# =============================================================================
# 1. OPAs + CVR (cvr-mergers.html / cvr-mergers.js)
# =============================================================================

_CVR_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>SEC OPAs en Efectivo + CVR Monitor</title>
  <link rel="stylesheet" href="styles.css?v=__CSS_HASH__" />
</head>
<body>
  <header class="topbar">
    <div class="container topbar-inner">
      <div>
        <h1>SEC OPAs en Efectivo + CVR &mdash; Monitor</h1>
        <p class="subtitle">Adquisiciones con suelo en efectivo + Contingent Value Rights (NYSE &amp; Nasdaq)</p>
      </div>
      <div class="topbar-right">
        __NAV__
        <div class="updated-badge" id="updatedAt">Cargando datos...</div>
      </div>
    </div>
  </header>

  <main class="container">
    <section class="kpi-grid">
      <article class="kpi-card highlight">
        <span class="kpi-label">OPAs + CVR Activas</span>
        <strong class="kpi-value" id="kpiActive">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">CVR Gratis / Bajo Suelo</span>
        <strong class="kpi-value" id="kpiFreeCvr">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Total OPAs CVR (Histórico)</span>
        <strong class="kpi-value" id="kpiTotal">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Empresas Hito CVR Logrado (8-K)</span>
        <strong class="kpi-value" id="kpiMilestones">-</strong>
      </article>
    </section>

    <div class="info-banner">
      <strong>Regla de seguridad (Suelo en efectivo):</strong> La ventaja aparece cuando los fondos institucionales venden antes del cierre porque sus estatutos les impiden mantener un CVR no cotizado. Entra <strong>solo cuando el precio de mercado sea &le; al tramo en efectivo garantizado</strong> (<em>CVR Gratis</em>) y con aprobaciones encaminadas: cobras el efectivo al cerrarse la OPA y conservas el CVR sin inmovilizar capital.
    </div>

    <section class="controls">
      <div class="tabs" role="tablist">
        <button class="tab active" data-status="ACTIVE">Activas</button>
        <button class="tab" data-status="ALL">Todas</button>
        <button class="tab" data-status="CLOSED">Cerradas / Adquiridas</button>
      </div>

      <div class="filters">
        <label class="checkbox-label">
          <input type="checkbox" id="onlyFreeCvr" />
          Solo CVR Gratis (&le; +$0.05 sobre efectivo)
        </label>
        <select id="yearFilter" aria-label="Filtrar por año">
          <option value="ALL">Todos los años</option>
        </select>
        <input
          type="search"
          id="searchInput"
          placeholder="Buscar empresa o ticker..."
          autocomplete="off"
        />
      </div>
    </section>

    <section class="table-wrapper">
      <table id="cvrTable">
        <thead>
          <tr>
            <th>Estado</th>
            <th class="sortable" data-sort="company_name">Empresa Objetivo <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="ticker">Símbolo <span class="sort-icon">↕</span></th>
            <th>Bolsa / Estado</th>
            <th class="sortable" data-sort="filing_date">Fecha Filing <span class="sort-icon">↕</span></th>
            <th>Form</th>
            <th class="sortable" data-sort="cash_per_share">Efectivo OPA <span class="sort-icon">↕</span></th>
            <th>CVR Máx.</th>
            <th>Precio Mercado / Anuncio</th>
            <th class="sortable" data-sort="implied_cvr_cost">Coste Implícito CVR <span class="sort-icon">↕</span></th>
            <th>SEC</th>
          </tr>
        </thead>
        <tbody id="cvrBody">
          <tr><td colspan="11" class="empty">Cargando OPAs + CVR...</td></tr>
        </tbody>
      </table>
    </section>

    <section class="summary-section">
      <div class="summary-header">
        <div>
          <h2>Hitos CVR logrados y pagados recientemente (<code>8-K</code>)</h2>
          <p class="subtitle">Comunicaciones oficiales en SEC EDGAR confirmando cumplimiento de hitos CVR</p>
        </div>
      </div>
      <div class="table-wrapper">
        <table>
          <thead>
            <tr>
              <th>Fecha 8-K</th>
              <th>Empresa / Emisor</th>
              <th>Símbolo</th>
              <th>SEC Filing</th>
            </tr>
          </thead>
          <tbody id="milestonesBody">
            <tr><td colspan="4" class="empty">Cargando hitos...</td></tr>
          </tbody>
        </table>
      </div>
    </section>
  </main>

  <footer class="footer container">
    <p>Fuente: SEC EDGAR (<code>SC TO-T</code>, <code>DEFM14A</code>, <code>8-K</code>) y Yahoo Finance. Verifica siempre las condiciones de cierre en el folleto oficial.</p>
  </footer>

  <script src="cvr-mergers.js?v=__JS_HASH__"></script>
</body>
</html>
"""

CVR_MERGERS_JS = r"""let allEvents = [];
let milestones = [];
let activeStatus = "ACTIVE";
let sortKey = "filing_date";
let sortDir = "desc";
const expanded = new Set();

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
    const u = new URL(String(url ?? ""));
    if (u.protocol === "https:" || u.protocol === "http:") return u.href;
  } catch (_) {}
  return "#";
}

function fmtUsd(v) {
  if (v === null || v === undefined || v === "" || Number.isNaN(Number(v))) return "—";
  return `$${Number(v).toFixed(2)}`;
}

function populateYears(events) {
  const sel = document.getElementById("yearFilter");
  const yrs = Array.from(new Set(events.map((e) => (e.filing_date || "").slice(0, 4)).filter(Boolean))).sort().reverse();
  for (const y of yrs) {
    const opt = document.createElement("option");
    opt.value = y;
    opt.textContent = y;
    sel.appendChild(opt);
  }
}

function filteredEvents() {
  const onlyFree = document.getElementById("onlyFreeCvr").checked;
  const yr = document.getElementById("yearFilter").value;
  const q = document.getElementById("searchInput").value.trim().toLowerCase();

  return allEvents.filter((e) => {
    if (activeStatus !== "ALL" && e.status !== activeStatus) return false;
    if (onlyFree && !e.is_free_cvr) return false;
    if (yr !== "ALL" && !(e.filing_date || "").startsWith(yr)) return false;
    if (q) {
      const hay = `${e.ticker || ""} ${e.company_name || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderTable() {
  const tbody = document.getElementById("cvrBody");
  const rows = [...filteredEvents()];
  const dir = sortDir === "asc" ? 1 : -1;
  rows.sort((a, b) => {
    const va = a[sortKey];
    const vb = b[sortKey];
    if (va === null || va === undefined || va === "") return 1;
    if (vb === null || vb === undefined || vb === "") return -1;
    if (typeof va === "number" && typeof vb === "number") return (va - vb) * dir;
    return String(va).localeCompare(String(vb)) * dir;
  });

  if (!rows.length) {
    const msg = activeStatus === "ACTIVE"
      ? "No hay OPAs + CVR activas con estos filtros (cambia a 'Todas' o 'Cerradas / Adquiridas' para ver el historial 2024–2026)."
      : "Sin resultados para estos filtros.";
    tbody.innerHTML = `<tr><td colspan="11" class="empty">${esc(msg)}</td></tr>`;
    return;
  }

  tbody.innerHTML = rows.map((e) => {
    const k = e.event_key;
    const isExp = expanded.has(k);
    const hasSnip = Boolean(e.snippet);
    const stBadge = e.status === "ACTIVE"
      ? `<span class="badge badge-open">ACTIVA</span>`
      : `<span class="badge badge-closed">CERRADA</span>`;
    const yf = e.ticker ? `https://finance.yahoo.com/quote/${encodeURIComponent(e.ticker)}` : "#";
    const pxRef = e.status === "ACTIVE" ? e.live_price : e.ann_price;

    let costHtml = "—";
    if (e.implied_cvr_cost !== null && e.implied_cvr_cost !== undefined) {
      const c = Number(e.implied_cvr_cost);
      if (e.is_free_cvr) {
        costHtml = `<span class="badge badge-beneficial">CVR GRATIS (${c <= 0 ? "-" : "+"}$${Math.abs(c).toFixed(2)})</span>`;
      } else {
        costHtml = `<span>Pagas $${c.toFixed(2)} por CVR</span>`;
      }
    }

    const btn = hasSnip
      ? `<button type="button" class="ai-detail-toggle" data-key="${esc(k)}">${isExp ? "Ocultar extracto ▲" : "Ver condiciones ▼"}</button>`
      : "";

    const mainRow = `<tr>
      <td>${stBadge}</td>
      <td class="company-cell"><span class="company-name">${esc(e.company_name)}</span>${btn}</td>
      <td>${e.ticker ? `<a class="ticker-link" href="${yf}" target="_blank" rel="noopener noreferrer">${esc(e.ticker)}</a>` : "—"}</td>
      <td>${esc(e.exchange || "—")}</td>
      <td>${esc(e.filing_date)}</td>
      <td><code>${esc(e.form)}</code></td>
      <td><strong>${esc(fmtUsd(e.cash_per_share))}</strong></td>
      <td>${e.cvr_max_per_share ? `Hasta ${esc(fmtUsd(e.cvr_max_per_share))}` : "CVR"}</td>
      <td>${esc(fmtUsd(pxRef))}</td>
      <td>${costHtml}</td>
      <td><a class="sec-link" href="${safeHref(e.sec_url)}" target="_blank" rel="noopener noreferrer">SEC ↗</a></td>
    </tr>`;
    if (!hasSnip || !isExp) return mainRow;
    return mainRow + `<tr class="ai-detail-row"><td colspan="11"><div class="ai-detail-box"><div class="ai-detail-item"><span class="ai-detail-label">Extracto oficial SEC</span><p class="ai-detail-text">${esc(e.snippet)}</p></div></div></td></tr>`;
  }).join("");
}

function renderMilestones() {
  const tb = document.getElementById("milestonesBody");
  if (!milestones.length) {
    tb.innerHTML = `<tr><td colspan="4" class="empty">Sin hitos recientes registrados.</td></tr>`;
    return;
  }
  tb.innerHTML = milestones.slice(0, 25).map((m) => {
    const yf = m.ticker ? `https://finance.yahoo.com/quote/${encodeURIComponent(m.ticker)}` : "#";
    return `<tr>
      <td>${esc(m.filing_date)}</td>
      <td><strong>${esc(m.company_name)}</strong></td>
      <td>${m.ticker ? `<a class="ticker-link" href="${yf}" target="_blank" rel="noopener noreferrer">${esc(m.ticker)}</a>` : "—"}</td>
      <td><a class="sec-link" href="${safeHref(m.sec_url)}" target="_blank" rel="noopener noreferrer">8-K Hito ↗</a></td>
    </tr>`;
  }).join("");
}

async function init() {
  try {
    const res = await fetch(`data/cvr_mergers.json?v=${Date.now()}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    allEvents = Array.isArray(data.events) ? data.events : [];
    milestones = Array.isArray(data.milestones_achieved) ? data.milestones_achieved : [];

    document.getElementById("updatedAt").textContent = `Actualizado: ${data.generated_at || "N/D"}`;
    document.getElementById("kpiActive").textContent = String(data.active_count ?? 0);
    document.getElementById("kpiFreeCvr").textContent = String(data.free_cvr_active_count ?? 0);
    document.getElementById("kpiTotal").textContent = String(data.count ?? allEvents.length);
    document.getElementById("kpiMilestones").textContent = String(data.milestones_achieved_companies ?? milestones.length);

    populateYears(allEvents);
    if (!allEvents.some((e) => e.status === "ACTIVE") && allEvents.length) {
      activeStatus = "ALL";
      document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.status === "ALL"));
    }
    renderTable();
    renderMilestones();
  } catch (err) {
    document.getElementById("cvrBody").innerHTML = `<tr><td colspan="11" class="empty">Error cargando data/cvr_mergers.json (${esc(err.message)}).</td></tr>`;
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
document.querySelectorAll("#cvrTable th.sortable").forEach((th) => {
  th.addEventListener("click", () => {
    const k = th.dataset.sort;
    if (sortKey === k) sortDir = sortDir === "asc" ? "desc" : "asc";
    else { sortKey = k; sortDir = "desc"; }
    renderTable();
  });
});
document.getElementById("onlyFreeCvr").addEventListener("change", renderTable);
document.getElementById("yearFilter").addEventListener("change", renderTable);
document.getElementById("searchInput").addEventListener("input", renderTable);
document.getElementById("cvrBody").addEventListener("click", (ev) => {
  const b = ev.target.closest(".ai-detail-toggle");
  if (!b) return;
  const k = b.dataset.key;
  if (expanded.has(k)) expanded.delete(k); else expanded.add(k);
  renderTable();
});

init();
"""


# =============================================================================
# Shared JS helpers for Tactical pages (Insiders 30d & Spin-offs Day +7)
# =============================================================================

_TACTICAL_CHART_JS = r"""
const MONTH_NAMES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"];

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
    const u = new URL(String(url ?? ""));
    if (u.protocol === "https:" || u.protocol === "http:") return u.href;
  } catch (_) {}
  return "#";
}

function fmtUsd(v) {
  if (v === null || v === undefined || v === "" || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  return n < 1 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`;
}

function fmtSignedUsd(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  return `${n >= 0 ? "+" : "-"}$${Math.abs(n).toFixed(2)}`;
}

function fmtPct(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  return `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;
}

function renderTacticalChart(rows) {
  const container = document.getElementById("profitChart");
  if (!rows.length) {
    container.innerHTML = `<div class="chart-empty">Sin operaciones cerradas para graficar.</div>`;
    return;
  }
  const ordered = [...rows].reverse();
  let running = 0;
  const points = ordered.map((r) => {
    running += r.pnl;
    return { label: r.label, val: r.pnl, cum: running };
  });

  const width = 920, height = 230, padL = 62, padR = 20, padT = 18, padB = 42;
  const plotW = width - padL - padR, plotH = height - padT - padB;
  const allVals = points.flatMap((p) => [p.val, p.cum, 0]);
  let minV = Math.min(...allVals), maxV = Math.max(...allVals);
  if (maxV === minV) { maxV += 100; minV -= 100; }
  const margin = (maxV - minV) * 0.12;
  minV -= margin; maxV += margin;

  const yOf = (v) => padT + ((maxV - v) / (maxV - minV)) * plotH;
  const zeroY = yOf(0);
  const step = plotW / points.length;
  const barW = Math.max(6, Math.min(28, step * 0.56));

  const bars = points.map((p, i) => {
    const cx = padL + i * step + step / 2;
    const yVal = yOf(p.val);
    const fill = p.val >= 0 ? "#22c55e" : "#ef4444";
    return `<rect x="${(cx - barW / 2).toFixed(1)}" y="${Math.min(zeroY, yVal).toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(2, Math.abs(zeroY - yVal)).toFixed(1)}" rx="3" fill="${fill}" opacity="0.82"><title>${esc(p.label)}: ${esc(fmtSignedUsd(p.val))} (acum: ${esc(fmtSignedUsd(p.cum))})</title></rect>`;
  }).join("");

  const polyPts = points.map((p, i) => `${(padL + i * step + step / 2).toFixed(1)},${yOf(p.cum).toFixed(1)}`).join(" ");
  const labelStride = Math.max(1, Math.ceil(points.length / 14));
  const labels = points.map((p, i) => {
    if (i % labelStride !== 0 && i !== points.length - 1) return "";
    const cx = padL + i * step + step / 2;
    return `<text x="${cx.toFixed(1)}" y="${height - 14}" text-anchor="middle" fill="#9ca3af" font-size="11">${esc(p.label)}</text>`;
  }).join("");

  const ticks = [maxV, (maxV + minV) / 2, minV].map((v) => {
    const y = yOf(v);
    return `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${width - padR}" y2="${y.toFixed(1)}" stroke="#263248" stroke-dasharray="3 3" />
      <text x="${padL - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="#9ca3af" font-size="11">$${Math.round(v)}</text>`;
  }).join("");

  container.innerHTML = `<svg viewBox="0 0 ${width} ${height}" class="profit-svg" role="img" aria-label="Evolución mensual ($1,000/op)">
    ${ticks}
    <line x1="${padL}" y1="${zeroY.toFixed(1)}" x2="${width - padR}" y2="${zeroY.toFixed(1)}" stroke="#475569" stroke-width="1.2" />
    ${bars}
    <polyline fill="none" stroke="#38bdf8" stroke-width="2.2" points="${polyPts}" />
    ${labels}
  </svg>`;
}
"""


# =============================================================================
# 2. Insiders CEO/CFO 30d (insider-buys.html / insider-buys.js)
# =============================================================================

_INSIDER_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>SEC Compras CEO/CFO (Ventana 30d) Monitor</title>
  <link rel="stylesheet" href="styles.css?v=__CSS_HASH__" />
</head>
<body>
  <header class="topbar">
    <div class="container topbar-inner">
      <div>
        <h1>SEC Compras CEO / CFO &mdash; Táctica 30 Días</h1>
        <p class="subtitle">Compras en mercado abierto (Form 4) con salida táctica estricta a +30 días (NYSE &amp; Nasdaq)</p>
      </div>
      <div class="topbar-right">
        __NAV__
        <div class="updated-badge" id="updatedAt">Cargando datos...</div>
      </div>
    </div>
  </header>

  <main class="container">
    <section class="kpi-grid">
      <article class="kpi-card highlight">
        <span class="kpi-label">En Ventana Activa (30d)</span>
        <strong class="kpi-value" id="kpiActive">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Cerradas (30d) / % Acierto</span>
        <strong class="kpi-value" id="kpiClosedWin">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Beneficio ($1,000 / op.)</span>
        <strong class="kpi-value" id="kpiPnl">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Alpha vs S&amp;P 500 (SPY)</span>
        <strong class="kpi-value" id="kpiAlpha">-</strong>
      </article>
    </section>

    <div class="info-banner">
      <strong>Advertencia Táctica (Sin suelo garantizado):</strong> Las compras con dinero propio de CEO/CFO en <code>Form 4</code> generan un rebote medio fuerte durante las primeras <strong>3–4 semanas (+30 días)</strong>, pero en el backtest 2024–2026 mantener a 90 días revierte el beneficio. Tiene alta volatilidad individual: diversificar siempre en importes pequeños.
    </div>

    <section class="controls">
      <div class="tabs" role="tablist">
        <button class="tab active" data-status="ACTIVE">En ventana 30d</button>
        <button class="tab" data-status="ALL">Todas</button>
        <button class="tab" data-status="CLOSED_30D">Cerradas (30d)</button>
      </div>

      <div class="filters">
        <label class="checkbox-label">
          <input type="checkbox" id="excludeOutliers" />
          Excluir outliers (&gt;250%)
        </label>
        <select id="roleFilter" aria-label="Filtrar por cargo">
          <option value="ALL">Todos (CEO / CFO / Cluster)</option>
          <option value="CLUSTER">Solo Clusters (&ge;2 filings)</option>
          <option value="CFO">CFO</option>
          <option value="CEO">CEO</option>
        </select>
        <select id="yearFilter" aria-label="Filtrar por año">
          <option value="ALL">Todos los años</option>
        </select>
        <select id="exchangeFilter" aria-label="Filtrar por bolsa">
          <option value="ALL">Todas las bolsas</option>
          <option value="NYSE">NYSE</option>
          <option value="Nasdaq">Nasdaq</option>
        </select>
        <input type="search" id="searchInput" placeholder="Buscar ticker o empresa..." autocomplete="off" />
      </div>
    </section>

    <section class="table-wrapper">
      <table id="insiderTable">
        <thead>
          <tr>
            <th>Estado</th>
            <th class="sortable" data-sort="company_name">Empresa <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="ticker">Símbolo <span class="sort-icon">↕</span></th>
            <th>Bolsa</th>
            <th>Cargo Insider</th>
            <th class="sortable" data-sort="filing_date">Fecha Form 4 <span class="sort-icon">↕</span></th>
            <th>Salida (+30d)</th>
            <th>Precio Entrada</th>
            <th>Precio Salida / Actual</th>
            <th class="sortable" data-sort="return_pct">Rentab. 30d / Alpha SPY <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="pnl_1000">P&amp;L ($1,000) <span class="sort-icon">↕</span></th>
            <th>SEC</th>
          </tr>
        </thead>
        <tbody id="insiderBody">
          <tr><td colspan="12" class="empty">Cargando compras de CEO/CFO...</td></tr>
        </tbody>
      </table>
    </section>

    <section class="summary-section">
      <div class="summary-header">
        <div>
          <h2>Evolución mensual y beneficio acumulado (Ventana 30 días, $1,000/op.)</h2>
          <p class="subtitle">Histórico 2024–2026 evaluado desde la fecha pública del Form 4 (sin look-ahead)</p>
        </div>
        <div class="summary-controls">
          <div class="total-pill" id="summaryTotalPill">Total: &mdash;</div>
        </div>
      </div>

      <div class="chart-card">
        <div class="chart-header">
          <span class="chart-title">P&amp;L mensual y curva acumulada ($1,000/op.)</span>
          <div class="chart-legend">
            <span class="legend-item"><span class="dot dot-pos"></span>Mes positivo</span>
            <span class="legend-item"><span class="dot dot-neg"></span>Mes negativo</span>
            <span class="legend-item"><span class="dot dot-line"></span>Acumulado</span>
          </div>
        </div>
        <div id="profitChart" class="chart-container"></div>
      </div>

      <div class="table-wrapper">
        <table>
          <thead>
            <tr>
              <th>Mes / Año</th>
              <th>Operaciones</th>
              <th>Gan. / Perd.</th>
              <th>Símbolos</th>
              <th class="num">Alpha vs SPY</th>
              <th class="num">Beneficio ($1,000/op.)</th>
            </tr>
          </thead>
          <tbody id="summaryBody"></tbody>
          <tfoot id="summaryFoot"></tfoot>
        </table>
      </div>
    </section>
  </main>

  <footer class="footer container">
    <p>Fuente: SEC EDGAR (<code>Form 4</code>) y Yahoo Finance. Estrategia táctica con riesgo de mercado; no constituye asesoramiento financiero.</p>
  </footer>

  <script src="insider-buys.js?v=__JS_HASH__"></script>
</body>
</html>
"""

INSIDER_BUYS_JS = _TACTICAL_CHART_JS + r"""
let allEvents = [];
let activeStatus = "ACTIVE";
let sortKey = "filing_date";
let sortDir = "desc";

function populateYears(events) {
  const sel = document.getElementById("yearFilter");
  const yrs = Array.from(new Set(events.map((e) => (e.filing_date || "").slice(0, 4)).filter(Boolean))).sort().reverse();
  for (const y of yrs) {
    const opt = document.createElement("option");
    opt.value = y;
    opt.textContent = y;
    sel.appendChild(opt);
  }
}

function baseFiltered() {
  const noOut = document.getElementById("excludeOutliers").checked;
  const role = document.getElementById("roleFilter").value;
  const yr = document.getElementById("yearFilter").value;
  const ex = document.getElementById("exchangeFilter").value;
  const q = document.getElementById("searchInput").value.trim().toLowerCase();

  return allEvents.filter((e) => {
    if (noOut && e.is_outlier_250) return false;
    if (role === "CLUSTER" && !(e.insider_role || "").startsWith("CLUSTER")) return false;
    if ((role === "CFO" || role === "CEO") && !(e.insider_role || "").includes(role)) return false;
    if (yr !== "ALL" && !(e.filing_date || "").startsWith(yr)) return false;
    if (ex !== "ALL" && (e.exchange || "").toUpperCase() !== ex.toUpperCase()) return false;
    if (q && !`${e.ticker || ""} ${e.company_name || ""}`.toLowerCase().includes(q)) return false;
    return true;
  });
}

function updateKpis(base) {
  const act = allEvents.filter((e) => e.status === "ACTIVE").length;
  const closed = base.filter((e) => e.status === "CLOSED_30D");
  const wins = closed.filter((e) => Number(e.pnl_1000 || 0) > 0).length;
  const winPct = closed.length ? `${Math.round((100 * wins) / closed.length)}%` : "0%";
  const pnl = closed.reduce((s, e) => s + Number(e.pnl_1000 || 0), 0);
  const alpha = closed.reduce((s, e) => s + (1000 * Number(e.alpha_vs_spy_pct || 0)) / 100, 0);

  document.getElementById("kpiActive").textContent = String(act);
  document.getElementById("kpiClosedWin").textContent = `${closed.length} (${winPct})`;
  document.getElementById("kpiPnl").textContent = fmtSignedUsd(pnl);
  document.getElementById("kpiAlpha").textContent = fmtSignedUsd(alpha);
}

function renderAll() {
  const base = baseFiltered();
  updateKpis(base);
  const tbody = document.getElementById("insiderBody");
  const rows = base.filter((e) => activeStatus === "ALL" || e.status === activeStatus);
  const dir = sortDir === "asc" ? 1 : -1;
  rows.sort((a, b) => {
    const va = a[sortKey], vb = b[sortKey];
    if (va === null || va === undefined) return 1;
    if (vb === null || vb === undefined) return -1;
    if (typeof va === "number" && typeof vb === "number") return (va - vb) * dir;
    return String(va).localeCompare(String(vb)) * dir;
  });

  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="12" class="empty">Sin operaciones en esta vista (prueba 'Cerradas (30d)' o 'Todas').</td></tr>`;
  } else {
    tbody.innerHTML = rows.map((e) => {
      const st = e.status === "ACTIVE"
        ? `<span class="badge badge-open">ACTIVA (${e.days_remaining}d)</span>`
        : `<span class="badge badge-closed">CERRADA 30D</span>`;
      const roleCls = (e.insider_role || "").startsWith("CLUSTER") ? "badge-beneficial" : "badge-participant";
      const yf = `https://finance.yahoo.com/quote/${encodeURIComponent(e.ticker)}`;
      const cls = Number(e.pnl_1000 || 0) >= 0 ? "pos" : "neg";
      return `<tr>
        <td>${st}</td>
        <td class="company-cell"><span class="company-name">${esc(e.company_name)}</span></td>
        <td><a class="ticker-link" href="${yf}" target="_blank" rel="noopener noreferrer">${esc(e.ticker)}</a></td>
        <td>${esc(e.exchange)}</td>
        <td><span class="badge ${roleCls}">${esc(e.insider_role)}</span></td>
        <td>${esc(e.filing_date)}</td>
        <td>${esc(e.exit_date)}</td>
        <td>${esc(fmtUsd(e.entry_price))}</td>
        <td>${esc(fmtUsd(e.exit_price))}</td>
        <td class="${cls}"><strong>${esc(fmtPct(e.return_pct))}</strong><span class="company-sub">Alpha SPY: ${esc(fmtPct(e.alpha_vs_spy_pct))}</span></td>
        <td class="${cls}"><strong>${esc(fmtSignedUsd(e.pnl_1000))}</strong></td>
        <td><a class="sec-link" href="${safeHref(e.sec_url)}" target="_blank" rel="noopener noreferrer">Form 4 ↗</a></td>
      </tr>`;
    }).join("");
  }

  // Monthly summary on CLOSED_30D
  const closed = base.filter((e) => e.status === "CLOSED_30D");
  const map = new Map();
  for (const e of closed) {
    const ym = (e.filing_date || "").slice(0, 7);
    if (!ym) continue;
    if (!map.has(ym)) {
      const [y, m] = ym.split("-");
      map.set(ym, { ym, label: `${MONTH_NAMES[Number(m) - 1] || m} ${y}`, n: 0, w: 0, tks: [], pnl: 0, alpha: 0 });
    }
    const b = map.get(ym);
    b.n += 1;
    if (Number(e.pnl_1000 || 0) > 0) b.w += 1;
    b.tks.push(e.ticker);
    b.pnl += Number(e.pnl_1000 || 0);
    b.alpha += (1000 * Number(e.alpha_vs_spy_pct || 0)) / 100;
  }
  const mRows = Array.from(map.values()).sort((a, b) => b.ym.localeCompare(a.ym));
  renderTacticalChart(mRows);

  const sb = document.getElementById("summaryBody");
  const sf = document.getElementById("summaryFoot");
  const pill = document.getElementById("summaryTotalPill");
  if (!mRows.length) {
    sb.innerHTML = `<tr><td colspan="6" class="empty">Sin operaciones cerradas.</td></tr>`;
    sf.innerHTML = "";
    pill.textContent = "Total: $0.00";
    return;
  }
  let totN = 0, totW = 0, totP = 0, totA = 0;
  sb.innerHTML = mRows.map((r) => {
    totN += r.n; totW += r.w; totP += r.pnl; totA += r.alpha;
    const cls = r.pnl >= 0 ? "pos" : "neg";
    return `<tr>
      <td><strong>${esc(r.label)}</strong></td>
      <td>${r.n}</td>
      <td>${r.w}G / ${r.n - r.w}P</td>
      <td class="company-cell">${esc(r.tks.slice(0, 8).join(", "))}</td>
      <td class="num">${esc(fmtSignedUsd(r.alpha))}</td>
      <td class="num ${cls}"><strong>${esc(fmtSignedUsd(r.pnl))}</strong></td>
    </tr>`;
  }).join("");
  const totCls = totP >= 0 ? "pos" : "neg";
  sf.innerHTML = `<tr>
    <td><strong>TOTAL</strong></td>
    <td><strong>${totN}</strong></td>
    <td><strong>${totW}G / ${totN - totW}P</strong></td>
    <td></td>
    <td class="num"><strong>${esc(fmtSignedUsd(totA))}</strong></td>
    <td class="num ${totCls}"><strong>${esc(fmtSignedUsd(totP))}</strong></td>
  </tr>`;
  pill.textContent = `Total: ${fmtSignedUsd(totP)}`;
  pill.className = `total-pill ${totCls}`;
}

async function init() {
  try {
    const res = await fetch(`data/insider_buys.json?v=${Date.now()}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    allEvents = Array.isArray(data.events) ? data.events : [];
    document.getElementById("updatedAt").textContent = `Actualizado: ${data.generated_at || "N/D"}`;
    populateYears(allEvents);
    if (!allEvents.some((e) => e.status === "ACTIVE") && allEvents.length) {
      activeStatus = "CLOSED_30D";
      document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.status === activeStatus));
    }
    renderAll();
  } catch (err) {
    document.getElementById("insiderBody").innerHTML = `<tr><td colspan="12" class="empty">Error cargando data/insider_buys.json (${esc(err.message)}).</td></tr>`;
  }
}

document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    activeStatus = btn.dataset.status;
    renderAll();
  });
});
document.querySelectorAll("#insiderTable th.sortable").forEach((th) => {
  th.addEventListener("click", () => {
    const k = th.dataset.sort;
    if (sortKey === k) sortDir = sortDir === "asc" ? "desc" : "asc";
    else { sortKey = k; sortDir = "desc"; }
    renderAll();
  });
});
for (const id of ["excludeOutliers", "roleFilter", "yearFilter", "exchangeFilter"]) {
  document.getElementById(id).addEventListener("change", renderAll);
}
document.getElementById("searchInput").addEventListener("input", renderAll);

init();
"""


# =============================================================================
# 3. Spin-offs Día +7 -> +90d (spinoffs.html / spinoffs.js)
# =============================================================================

_SPINOFFS_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>SEC Spin-offs (Regla Día +7) Monitor</title>
  <link rel="stylesheet" href="styles.css?v=__CSS_HASH__" />
</head>
<body>
  <header class="topbar">
    <div class="container topbar-inner">
      <div>
        <h1>SEC Spin-offs &mdash; Táctica Día +7 (90d)</h1>
        <p class="subtitle">Escisiones corporativas esperando 7 días a que terminen las ventas forzadas de ETFs (NYSE &amp; Nasdaq)</p>
      </div>
      <div class="topbar-right">
        __NAV__
        <div class="updated-badge" id="updatedAt">Cargando datos...</div>
      </div>
    </div>
  </header>

  <main class="container">
    <section class="kpi-grid">
      <article class="kpi-card highlight">
        <span class="kpi-label">En Espera Día +7 / Activos</span>
        <strong class="kpi-value" id="kpiActive">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Cerrados (90d) / % Acierto</span>
        <strong class="kpi-value" id="kpiClosedWin">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Beneficio ($1,000 / op.)</span>
        <strong class="kpi-value" id="kpiPnl">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Alpha vs S&amp;P 500 (SPY)</span>
        <strong class="kpi-value" id="kpiAlpha">-</strong>
      </article>
    </section>

    <div class="info-banner">
      <strong>Regla de Joel Greenblatt (Día +7 &rarr; +90d):</strong> Cuando una empresa grande escinde una filial pequeña, los fondos indexados venden forzosamente durante los primeros días. Este monitor espera al <strong>Día +7</strong> para fijar el precio de entrada y cierra a los <strong>+90 días</strong>. Revisa siempre que la filial escindida no venga sobrecargada de deuda.
    </div>

    <section class="controls">
      <div class="tabs" role="tablist">
        <button class="tab active" data-status="OPEN_ANY">Activos / Día +7</button>
        <button class="tab" data-status="ALL">Todos</button>
        <button class="tab" data-status="CLOSED_90D">Cerrados (90d)</button>
      </div>

      <div class="filters">
        <label class="checkbox-label">
          <input type="checkbox" id="excludeOutliers" checked />
          Excluir outliers extremos (&gt;250%)
        </label>
        <select id="yearFilter" aria-label="Filtrar por año">
          <option value="ALL">Todos los años</option>
        </select>
        <select id="exchangeFilter" aria-label="Filtrar por bolsa">
          <option value="ALL">Todas las bolsas</option>
          <option value="NYSE">NYSE</option>
          <option value="Nasdaq">Nasdaq</option>
        </select>
        <input type="search" id="searchInput" placeholder="Buscar ticker o empresa..." autocomplete="off" />
      </div>
    </section>

    <section class="table-wrapper">
      <table id="spinoffTable">
        <thead>
          <tr>
            <th>Estado</th>
            <th class="sortable" data-sort="company_name">Empresa <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="ticker">Símbolo <span class="sort-icon">↕</span></th>
            <th>Bolsa</th>
            <th class="sortable" data-sort="filing_date">Fecha 8-K <span class="sort-icon">↕</span></th>
            <th>Precio Día 0</th>
            <th>Entrada (Día +7)</th>
            <th>Salida (+90d) / Actual</th>
            <th class="sortable" data-sort="return_pct">Rentab. 90d / Alpha SPY <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="pnl_1000">P&amp;L ($1,000) <span class="sort-icon">↕</span></th>
            <th>SEC</th>
          </tr>
        </thead>
        <tbody id="spinoffBody">
          <tr><td colspan="11" class="empty">Cargando spin-offs...</td></tr>
        </tbody>
      </table>
    </section>

    <section class="summary-section">
      <div class="summary-header">
        <div>
          <h2>Evolución mensual y beneficio acumulado (Entrada Día +7 &rarr; +90d, $1,000/op.)</h2>
          <p class="subtitle">Histórico 2024–2026 (marca/desmarca 'Excluir outliers' para ver el efecto con y sin casos &gt;250%)</p>
        </div>
        <div class="summary-controls">
          <div class="total-pill" id="summaryTotalPill">Total: &mdash;</div>
        </div>
      </div>

      <div class="chart-card">
        <div class="chart-header">
          <span class="chart-title">P&amp;L mensual y curva acumulada ($1,000/op.)</span>
          <div class="chart-legend">
            <span class="legend-item"><span class="dot dot-pos"></span>Mes positivo</span>
            <span class="legend-item"><span class="dot dot-neg"></span>Mes negativo</span>
            <span class="legend-item"><span class="dot dot-line"></span>Acumulado</span>
          </div>
        </div>
        <div id="profitChart" class="chart-container"></div>
      </div>

      <div class="table-wrapper">
        <table>
          <thead>
            <tr>
              <th>Mes / Año</th>
              <th>Operaciones</th>
              <th>Gan. / Perd.</th>
              <th>Símbolos</th>
              <th class="num">Alpha vs SPY</th>
              <th class="num">Beneficio ($1,000/op.)</th>
            </tr>
          </thead>
          <tbody id="summaryBody"></tbody>
          <tfoot id="summaryFoot"></tfoot>
        </table>
      </div>
    </section>
  </main>

  <footer class="footer container">
    <p>Fuente: SEC EDGAR (<code>8-K</code>) y Yahoo Finance. Estrategia táctica sujeta a riesgo de mercado.</p>
  </footer>

  <script src="spinoffs.js?v=__JS_HASH__"></script>
</body>
</html>
"""

SPINOFFS_JS = _TACTICAL_CHART_JS + r"""
let allEvents = [];
let activeStatus = "OPEN_ANY";
let sortKey = "filing_date";
let sortDir = "desc";

function populateYears(events) {
  const sel = document.getElementById("yearFilter");
  const yrs = Array.from(new Set(events.map((e) => (e.filing_date || "").slice(0, 4)).filter(Boolean))).sort().reverse();
  for (const y of yrs) {
    const opt = document.createElement("option");
    opt.value = y;
    opt.textContent = y;
    sel.appendChild(opt);
  }
}

function baseFiltered() {
  const noOut = document.getElementById("excludeOutliers").checked;
  const yr = document.getElementById("yearFilter").value;
  const ex = document.getElementById("exchangeFilter").value;
  const q = document.getElementById("searchInput").value.trim().toLowerCase();

  return allEvents.filter((e) => {
    if (noOut && e.is_outlier_250) return false;
    if (yr !== "ALL" && !(e.filing_date || "").startsWith(yr)) return false;
    if (ex !== "ALL" && (e.exchange || "").toUpperCase() !== ex.toUpperCase()) return false;
    if (q && !`${e.ticker || ""} ${e.company_name || ""}`.toLowerCase().includes(q)) return false;
    return true;
  });
}

function renderAll() {
  const base = baseFiltered();
  const actCount = allEvents.filter((e) => e.status === "WAITING_DAY7" || e.status === "ACTIVE").length;
  const closed = base.filter((e) => e.status === "CLOSED_90D");
  const wins = closed.filter((e) => Number(e.pnl_1000 || 0) > 0).length;
  const winPct = closed.length ? `${Math.round((100 * wins) / closed.length)}%` : "0%";
  const pnl = closed.reduce((s, e) => s + Number(e.pnl_1000 || 0), 0);
  const alpha = closed.reduce((s, e) => s + (1000 * Number(e.alpha_vs_spy_pct || 0)) / 100, 0);

  document.getElementById("kpiActive").textContent = String(actCount);
  document.getElementById("kpiClosedWin").textContent = `${closed.length} (${winPct})`;
  document.getElementById("kpiPnl").textContent = fmtSignedUsd(pnl);
  document.getElementById("kpiAlpha").textContent = fmtSignedUsd(alpha);

  const tbody = document.getElementById("spinoffBody");
  const rows = base.filter((e) => {
    if (activeStatus === "ALL") return true;
    if (activeStatus === "OPEN_ANY") return e.status === "WAITING_DAY7" || e.status === "ACTIVE";
    return e.status === activeStatus;
  });

  const dir = sortDir === "asc" ? 1 : -1;
  rows.sort((a, b) => {
    const va = a[sortKey], vb = b[sortKey];
    if (va === null || va === undefined) return 1;
    if (vb === null || vb === undefined) return -1;
    if (typeof va === "number" && typeof vb === "number") return (va - vb) * dir;
    return String(va).localeCompare(String(vb)) * dir;
  });

  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="11" class="empty">Sin spin-offs en esta vista (cambia a 'Cerrados (90d)' o 'Todos').</td></tr>`;
  } else {
    tbody.innerHTML = rows.map((e) => {
      let st = `<span class="badge badge-closed">CERRADO 90D</span>`;
      if (e.status === "WAITING_DAY7") st = `<span class="badge badge-participant">ESPERA DÍA +7</span>`;
      else if (e.status === "ACTIVE") st = `<span class="badge badge-open">ACTIVO 90D</span>`;

      const yf = `https://finance.yahoo.com/quote/${encodeURIComponent(e.ticker)}`;
      const cls = e.pnl_1000 === null ? "" : (Number(e.pnl_1000) >= 0 ? "pos" : "neg");
      const etfSub = e.etf_drop_pct !== null && e.etf_drop_pct !== undefined
        ? `<span class="company-sub">7d ETF: ${esc(fmtPct(e.etf_drop_pct))}</span>` : "";

      return `<tr>
        <td>${st}</td>
        <td class="company-cell"><span class="company-name">${esc(e.company_name)}</span></td>
        <td><a class="ticker-link" href="${yf}" target="_blank" rel="noopener noreferrer">${esc(e.ticker)}</a></td>
        <td>${esc(e.exchange)}</td>
        <td>${esc(e.filing_date)}</td>
        <td>${esc(fmtUsd(e.day0_price))}${etfSub}</td>
        <td>${esc(fmtUsd(e.entry_price))}<span class="company-sub">${esc(e.entry_date || "")}</span></td>
        <td>${esc(fmtUsd(e.exit_price))}<span class="company-sub">${esc(e.exit_date || "")}</span></td>
        <td class="${cls}"><strong>${esc(fmtPct(e.return_pct))}</strong><span class="company-sub">Alpha SPY: ${esc(fmtPct(e.alpha_vs_spy_pct))}</span></td>
        <td class="${cls}"><strong>${esc(fmtSignedUsd(e.pnl_1000))}</strong></td>
        <td><a class="sec-link" href="${safeHref(e.sec_url)}" target="_blank" rel="noopener noreferrer">8-K ↗</a></td>
      </tr>`;
    }).join("");
  }

  const map = new Map();
  for (const e of closed) {
    const ym = (e.filing_date || "").slice(0, 7);
    if (!ym) continue;
    if (!map.has(ym)) {
      const [y, m] = ym.split("-");
      map.set(ym, { ym, label: `${MONTH_NAMES[Number(m) - 1] || m} ${y}`, n: 0, w: 0, tks: [], pnl: 0, alpha: 0 });
    }
    const b = map.get(ym);
    b.n += 1;
    if (Number(e.pnl_1000 || 0) > 0) b.w += 1;
    b.tks.push(e.ticker);
    b.pnl += Number(e.pnl_1000 || 0);
    b.alpha += (1000 * Number(e.alpha_vs_spy_pct || 0)) / 100;
  }
  const mRows = Array.from(map.values()).sort((a, b) => b.ym.localeCompare(a.ym));
  renderTacticalChart(mRows);

  const sb = document.getElementById("summaryBody");
  const sf = document.getElementById("summaryFoot");
  const pill = document.getElementById("summaryTotalPill");
  if (!mRows.length) {
    sb.innerHTML = `<tr><td colspan="6" class="empty">Sin spin-offs cerrados.</td></tr>`;
    sf.innerHTML = "";
    pill.textContent = "Total: $0.00";
    return;
  }
  let totN = 0, totW = 0, totP = 0, totA = 0;
  sb.innerHTML = mRows.map((r) => {
    totN += r.n; totW += r.w; totP += r.pnl; totA += r.alpha;
    const cls = r.pnl >= 0 ? "pos" : "neg";
    return `<tr>
      <td><strong>${esc(r.label)}</strong></td>
      <td>${r.n}</td>
      <td>${r.w}G / ${r.n - r.w}P</td>
      <td class="company-cell">${esc(r.tks.slice(0, 8).join(", "))}</td>
      <td class="num">${esc(fmtSignedUsd(r.alpha))}</td>
      <td class="num ${cls}"><strong>${esc(fmtSignedUsd(r.pnl))}</strong></td>
    </tr>`;
  }).join("");
  const totCls = totP >= 0 ? "pos" : "neg";
  sf.innerHTML = `<tr>
    <td><strong>TOTAL</strong></td>
    <td><strong>${totN}</strong></td>
    <td><strong>${totW}G / ${totN - totW}P</strong></td>
    <td></td>
    <td class="num"><strong>${esc(fmtSignedUsd(totA))}</strong></td>
    <td class="num ${totCls}"><strong>${esc(fmtSignedUsd(totP))}</strong></td>
  </tr>`;
  pill.textContent = `Total: ${fmtSignedUsd(totP)}`;
  pill.className = `total-pill ${totCls}`;
}

async function init() {
  try {
    const res = await fetch(`data/spinoffs.json?v=${Date.now()}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    allEvents = Array.isArray(data.events) ? data.events : [];
    document.getElementById("updatedAt").textContent = `Actualizado: ${data.generated_at || "N/D"}`;
    populateYears(allEvents);
    if (!allEvents.some((e) => e.status === "WAITING_DAY7" || e.status === "ACTIVE") && allEvents.length) {
      activeStatus = "CLOSED_90D";
      document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.status === activeStatus));
    }
    renderAll();
  } catch (err) {
    document.getElementById("spinoffBody").innerHTML = `<tr><td colspan="11" class="empty">Error cargando data/spinoffs.json (${esc(err.message)}).</td></tr>`;
  }
}

document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    activeStatus = btn.dataset.status;
    renderAll();
  });
});
document.querySelectorAll("#spinoffTable th.sortable").forEach((th) => {
  th.addEventListener("click", () => {
    const k = th.dataset.sort;
    if (sortKey === k) sortDir = sortDir === "asc" ? "desc" : "asc";
    else { sortKey = k; sortDir = "desc"; }
    renderAll();
  });
});
for (const id of ["excludeOutliers", "yearFilter", "exchangeFilter"]) {
  document.getElementById(id).addEventListener("change", renderAll);
}
document.getElementById("searchInput").addEventListener("input", renderAll);

init();
"""


def render_cvr_mergers_html(css_hash: str) -> str:
    js_hash = hashlib.sha256(CVR_MERGERS_JS.encode("utf-8")).hexdigest()[:8]
    return (
        _CVR_HTML_TEMPLATE.replace("__NAV__", _build_nav("cvr-mergers.html"))
        .replace("__CSS_HASH__", css_hash)
        .replace("__JS_HASH__", js_hash)
    )


def render_insider_buys_html(css_hash: str) -> str:
    js_hash = hashlib.sha256(INSIDER_BUYS_JS.encode("utf-8")).hexdigest()[:8]
    return (
        _INSIDER_HTML_TEMPLATE.replace("__NAV__", _build_nav("insider-buys.html"))
        .replace("__CSS_HASH__", css_hash)
        .replace("__JS_HASH__", js_hash)
    )


def render_spinoffs_html(css_hash: str) -> str:
    js_hash = hashlib.sha256(SPINOFFS_JS.encode("utf-8")).hexdigest()[:8]
    return (
        _SPINOFFS_HTML_TEMPLATE.replace("__NAV__", _build_nav("spinoffs.html"))
        .replace("__CSS_HASH__", css_hash)
        .replace("__JS_HASH__", js_hash)
    )


def write_special_situation_pages(site_dir: Path, styles_css: str) -> Path:
    """Write cvr-mergers, insider-buys, and spinoffs HTML/JS assets without clobbering existing JSONs."""
    site_dir.mkdir(parents=True, exist_ok=True)
    data_dir = site_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    css_hash = hashlib.sha256(styles_css.encode("utf-8")).hexdigest()[:8]

    now_s = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    defaults = {
        "cvr_mergers.json": {
            "generated_at": now_s,
            "count": 0,
            "active_count": 0,
            "free_cvr_active_count": 0,
            "milestones_achieved_companies": 0,
            "milestones_achieved": [],
            "events": [],
        },
        "insider_buys.json": {
            "generated_at": now_s,
            "tactical_hold_days": 30,
            "simulated_capital_usd": 1000,
            "count": 0,
            "active_count": 0,
            "closed_count": 0,
            "events": [],
        },
        "spinoffs.json": {
            "generated_at": now_s,
            "entry_delay_days": 7,
            "tactical_hold_days": 90,
            "simulated_capital_usd": 1000,
            "count": 0,
            "active_count": 0,
            "closed_count": 0,
            "events": [],
        },
    }
    for fname, skeleton in defaults.items():
        p = data_dir / fname
        if not p.is_file():
            p.write_text(json.dumps(skeleton, indent=2, ensure_ascii=False), encoding="utf-8")

    (site_dir / "cvr-mergers.html").write_text(render_cvr_mergers_html(css_hash), encoding="utf-8")
    (site_dir / "cvr-mergers.js").write_text(CVR_MERGERS_JS, encoding="utf-8")

    (site_dir / "insider-buys.html").write_text(render_insider_buys_html(css_hash), encoding="utf-8")
    (site_dir / "insider-buys.js").write_text(INSIDER_BUYS_JS, encoding="utf-8")

    (site_dir / "spinoffs.html").write_text(render_spinoffs_html(css_hash), encoding="utf-8")
    (site_dir / "spinoffs.js").write_text(SPINOFFS_JS, encoding="utf-8")
    return site_dir
