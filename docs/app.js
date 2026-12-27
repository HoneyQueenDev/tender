let allOffers = [];
let activeStatus = "OPEN";

function fmtMoney(val) {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return `$${Number(val).toFixed(2)}`;
}

function fmtProfit(o) {
  if (o.profit_99_min === null || o.profit_99_max === null) return '<span class="muted">—</span>';
  const min = Number(o.profit_99_min);
  const max = Number(o.profit_99_max);
  const cls = max >= 0 ? "pos" : "neg";
  if (Math.abs(min - max) < 0.01) {
    const sign = min >= 0 ? "+" : "";
    return `<span class="${cls}">${sign}$${min.toFixed(2)}</span>`;
  }
  const s1 = min >= 0 ? "+" : "";
  const s2 = max >= 0 ? "+" : "";
  return `<span class="${cls}">${s1}$${min.toFixed(0)} a ${s2}$${max.toFixed(0)}</span>`;
}

function fmtStatusBadge(o) {
  if (o.status === "OPEN") {
    if (o.days_remaining !== null && o.days_remaining >= 0 && o.days_remaining <= 5) {
      return `<span class="badge badge-soon">VENCE EN ${o.days_remaining}d</span>`;
    }
    return '<span class="badge badge-open">ABIERTA</span>';
  }
  if (o.status === "CLOSED") {
    return '<span class="badge badge-closed">CERRADA</span>';
  }
  return '<span class="badge badge-closed">REVISAR</span>';
}

function fmtExpiration(o) {
  if (!o.expiration_date) return '<span class="muted">—</span>';
  if (o.status === "OPEN" && o.days_remaining !== null) {
    return `${o.expiration_date} <span class="muted">(${o.days_remaining}d)</span>`;
  }
  return o.expiration_date;
}

function fmtMarketOrFinal(o) {
  if (o.status === "OPEN") {
    return o.market_price_current !== null
      ? `${fmtMoney(o.market_price_current)} <span class="muted">en bolsa</span>`
      : '<span class="muted">—</span>';
  }
  if (o.final_repurchase_price !== null) {
    const closeDate = o.expiration_date || o.latest_filing_date || "";
    const dateTag = closeDate ? `<br><span class="company-sub">Cerró ${escapeHtml(closeDate)}</span>` : "";
    return `<strong>${fmtMoney(o.final_repurchase_price)}</strong> <span class="muted">recompra</span>${dateTag}`;
  }
  const closeDate = o.expiration_date || o.latest_filing_date || "";
  return closeDate
    ? `<span class="muted">Cerró ${escapeHtml(closeDate)}</span>`
    : '<span class="muted">—</span>';
}

function escapeHtml(text) {
  return String(text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderTable() {
  const onlyOddLot = document.getElementById("onlyOddLot").checked;
  const exchange = document.getElementById("exchangeFilter").value;
  const query = document.getElementById("searchInput").value.trim().toLowerCase();

  const filtered = allOffers.filter((o) => {
    if (activeStatus !== "ALL" && o.status !== activeStatus) return false;
    if (onlyOddLot && o.odd_lot_priority !== "YES") return false;
    if (exchange !== "ALL" && o.exchange.toLowerCase() !== exchange.toLowerCase()) return false;
    if (query) {
      const hay = `${o.company_name} ${o.ticker} ${o.exchange} ${o.offer_type}`.toLowerCase();
      if (!hay.includes(query)) return false;
    }
    return true;
  });

  const tbody = document.getElementById("offersBody");
  if (!filtered.length) {
    tbody.innerHTML = '<tr><td colspan="10" class="empty">No hay ofertas que coincidan con los filtros actuales.</td></tr>';
    return;
  }

  tbody.innerHTML = filtered
    .map(
      (o) => `
      <tr>
        <td>${fmtStatusBadge(o)}</td>
        <td class="company-cell">
          <span class="company-name">${escapeHtml(o.company_name)}${o.ai_rating ? `<span class="badge badge-ai">IA: ${escapeHtml(o.ai_rating)}</span>` : ""}</span>
          <span class="company-sub">${escapeHtml(o.security_type)}${o.notes ? " · " + escapeHtml(o.notes) : ""}</span>
          ${o.ai_summary ? `<div class="ai-box">${escapeHtml(o.ai_summary)}${o.ai_risks ? `<br><strong>Riesgos:</strong> ${escapeHtml(o.ai_risks)}` : ""}</div>` : ""}
        </td>
        <td>${o.ticker ? `<a class="ticker-pill" href="https://finance.yahoo.com/quote/${encodeURIComponent(o.ticker)}" target="_blank" rel="noopener" title="Ver ${escapeHtml(o.ticker)} en Yahoo Finance">${escapeHtml(o.ticker)} ↗</a>` : '<span class="muted">—</span>'}</td>
        <td>${escapeHtml(o.exchange || "—")}</td>
        <td>${escapeHtml(o.start_date || "—")}</td>
        <td>${fmtExpiration(o)}</td>
        <td><strong>${escapeHtml(o.offer_price_display)}</strong></td>
        <td>${fmtMarketOrFinal(o)}</td>
        <td>${fmtProfit(o)}</td>
        <td><a class="sec-link" href="${escapeHtml(o.sec_url)}" target="_blank" rel="noopener">EDGAR ↗</a></td>
      </tr>`
    )
    .join("");
}

const MONTH_NAMES_ES = [
  "Enero",
  "Febrero",
  "Marzo",
  "Abril",
  "Mayo",
  "Junio",
  "Julio",
  "Agosto",
  "Septiembre",
  "Octubre",
  "Noviembre",
  "Diciembre",
];

function fmtSignedMoney(val) {
  const num = Number(val);
  const cls = num >= 0 ? "pos" : "neg";
  const sign = num >= 0 ? "+" : "-";
  return `<span class="${cls}">${sign}$${Math.abs(num).toFixed(2)}</span>`;
}

function fmtYearMonth(ym) {
  const parts = ym.split("-");
  if (parts.length !== 2) return ym;
  const year = parts[0];
  const monthIdx = Number(parts[1]) - 1;
  const name = MONTH_NAMES_ES[monthIdx] || parts[1];
  return `${name} ${year}`;
}

function renderMonthlySummary() {
  const onlyOddLot = document.getElementById("onlyOddLot").checked;
  const exchange = document.getElementById("exchangeFilter").value;
  const onlyActionable = document.getElementById("onlyActionable").checked;

  const eligible = allOffers.filter((o) => {
    if (o.status !== "CLOSED") return false;
    if (o.profit_99_min === null || o.profit_99_min === undefined) return false;
    if (onlyOddLot && o.odd_lot_priority !== "YES") return false;
    if (exchange !== "ALL" && o.exchange.toLowerCase() !== exchange.toLowerCase()) return false;
    if (
      onlyActionable &&
      o.market_price_at_announcement !== null &&
      o.offer_price_max !== null &&
      Number(o.market_price_at_announcement) >= Number(o.offer_price_max)
    ) {
      return false;
    }
    return true;
  });

  const tbody = document.getElementById("summaryBody");
  const tfoot = document.getElementById("summaryFoot");
  const totalPill = document.getElementById("summaryTotalPill");

  if (!eligible.length) {
    tbody.innerHTML =
      '<tr><td colspan="5" class="empty">No hay ofertas cerradas con beneficio calculado para los filtros actuales.</td></tr>';
    tfoot.innerHTML = "";
    totalPill.innerHTML = "Total: $0.00";
    return;
  }

  const byMonth = new Map();
  for (const o of eligible) {
    const rawDate = o.expiration_date || o.latest_filing_date || o.start_date || "";
    const ym = rawDate.length >= 7 ? rawDate.slice(0, 7) : "Sin fecha";
    if (!byMonth.has(ym)) {
      byMonth.set(ym, { ym, year: ym.slice(0, 4), count: 0, wins: 0, losses: 0, profit: 0, tickers: [] });
    }
    const bucket = byMonth.get(ym);
    const p = Number(o.profit_99_min);
    bucket.count += 1;
    if (p >= 0) bucket.wins += 1;
    else bucket.losses += 1;
    bucket.profit += p;
    if (o.ticker) bucket.tickers.push(o.ticker);
  }

  const months = Array.from(byMonth.values()).sort((a, b) => b.ym.localeCompare(a.ym));
  const yearsCount = new Set(months.map((m) => m.year)).size;

  const rowsHtml = [];
  let grandCount = 0;
  let grandWins = 0;
  let grandLosses = 0;
  let grandProfit = 0;

  let curYear = null;
  let yCount = 0;
  let yWins = 0;
  let yLosses = 0;
  let yProfit = 0;

  const flushYearSubtotal = () => {
    if (curYear !== null && yearsCount > 1) {
      rowsHtml.push(`
        <tr class="year-subtotal">
          <td>Subtotal ${escapeHtml(curYear)}</td>
          <td>${yCount}</td>
          <td><span class="pos">${yWins}</span> / <span class="neg">${yLosses}</span></td>
          <td class="muted">—</td>
          <td class="num">${fmtSignedMoney(yProfit)}</td>
        </tr>`);
    }
  };

  for (const m of months) {
    if (curYear !== null && m.year !== curYear) {
      flushYearSubtotal();
      yCount = 0;
      yWins = 0;
      yLosses = 0;
      yProfit = 0;
    }
    curYear = m.year;
    yCount += m.count;
    yWins += m.wins;
    yLosses += m.losses;
    yProfit += m.profit;

    grandCount += m.count;
    grandWins += m.wins;
    grandLosses += m.losses;
    grandProfit += m.profit;

    rowsHtml.push(`
      <tr>
        <td><strong>${escapeHtml(fmtYearMonth(m.ym))}</strong></td>
        <td>${m.count}</td>
        <td><span class="pos">${m.wins}</span> / <span class="neg">${m.losses}</span></td>
        <td class="tickers-cell">${escapeHtml(m.tickers.join(", ") || "—")}</td>
        <td class="num">${fmtSignedMoney(m.profit)}</td>
      </tr>`);
  }
  flushYearSubtotal();

  tbody.innerHTML = rowsHtml.join("");
  tfoot.innerHTML = `
    <tr class="grand-total">
      <td>TOTAL</td>
      <td>${grandCount}</td>
      <td><span class="pos">${grandWins}</span> / <span class="neg">${grandLosses}</span></td>
      <td class="muted">${grandCount ? Math.round((grandWins / grandCount) * 100) : 0}% acierto</td>
      <td class="num">${fmtSignedMoney(grandProfit)}</td>
    </tr>`;

  totalPill.innerHTML = `Total: ${fmtSignedMoney(grandProfit)}`;
}

async function init() {
  try {
    const res = await fetch("data/offers.json?t=" + Date.now());
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const payload = await res.json();

    document.getElementById("updatedAt").textContent = `Actualizado: ${payload.generated_at}`;
    document.getElementById("kpiOpenOddLot").textContent = payload.stats.open_odd_lot;
    document.getElementById("kpiOpen").textContent = payload.stats.open;
    document.getElementById("kpiClosed").textContent = payload.stats.closed;
    document.getElementById("kpiTotal").textContent = payload.stats.total;

    allOffers = payload.offers || [];
    renderTable();
    renderMonthlySummary();
  } catch (err) {
    document.getElementById("offersBody").innerHTML =
      `<tr><td colspan="10" class="empty">Error cargando data/offers.json: ${escapeHtml(err.message)}</td></tr>`;
    document.getElementById("summaryBody").innerHTML =
      `<tr><td colspan="5" class="empty">Error cargando resumen.</td></tr>`;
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

document.getElementById("onlyOddLot").addEventListener("change", () => {
  renderTable();
  renderMonthlySummary();
});
document.getElementById("exchangeFilter").addEventListener("change", () => {
  renderTable();
  renderMonthlySummary();
});
document.getElementById("searchInput").addEventListener("input", renderTable);
document.getElementById("onlyActionable").addEventListener("change", renderMonthlySummary);

init();
