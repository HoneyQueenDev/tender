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
  } catch (err) {
    document.getElementById("offersBody").innerHTML =
      `<tr><td colspan="10" class="empty">Error cargando data/offers.json: ${escapeHtml(err.message)}</td></tr>`;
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

document.getElementById("onlyOddLot").addEventListener("change", renderTable);
document.getElementById("exchangeFilter").addEventListener("change", renderTable);
document.getElementById("searchInput").addEventListener("input", renderTable);

init();
