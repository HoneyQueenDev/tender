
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
