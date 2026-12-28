let allEvents = [];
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
