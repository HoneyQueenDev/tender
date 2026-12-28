let allOffers = [];
let activeStatus = "OPEN";
let sortField = null;
let sortDir = "asc";
const expandedOfferKeys = new Set();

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

const MONTH_SHORT_ES = [
  "Ene", "Feb", "Mar", "Abr", "May", "Jun",
  "Jul", "Ago", "Sep", "Oct", "Nov", "Dic",
];

function escapeHtml(text) {
  return String(text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeHttpsUrl(url) {
  const s = String(url || "").trim();
  return s.startsWith("https://") ? s : "#";
}

function fmtMoney(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  return `$${Number(val).toFixed(2)}`;
}

function fmtCapital(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  return `$${Math.round(Number(val)).toLocaleString("en-US")}`;
}

function fmtSignedMoney(val) {
  const num = Number(val);
  const cls = num >= 0 ? "pos" : "neg";
  const sign = num >= 0 ? "+" : "-";
  return `<span class="${cls}">${sign}$${Math.abs(num).toFixed(2)}</span>`;
}

function fmtSignedPct(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) {
    return '<span class="muted">—</span>';
  }
  const num = Number(val);
  const cls = num >= 0 ? "pos" : "neg";
  const sign = num >= 0 ? "+" : "";
  return `<span class="${cls}">${sign}${num.toFixed(1)}%</span>`;
}

function getOfferYear(o) {
  const ref = o.expiration_date || o.latest_filing_date || o.start_date || "";
  return ref.length >= 4 ? ref.slice(0, 4) : "";
}

function getOfferCapital(o) {
  if (o.capital_99_shares !== null && o.capital_99_shares !== undefined) {
    return Number(o.capital_99_shares);
  }
  const px = o.status === "OPEN" ? o.market_price_current : o.market_price_at_announcement;
  if (px !== null && px !== undefined && !Number.isNaN(Number(px))) {
    return Number(px) * 99;
  }
  return null;
}

function isSpecialNonCash(o) {
  const ot = (o.offer_type || "").toLowerCase();
  const st = (o.security_type || "").toLowerCase();
  return (
    ot.includes("nav") ||
    ot.includes("exchange") ||
    ot === "unknown" ||
    st.includes("exchange") ||
    st.includes("preferred")
  );
}

function fmtSpecialWarning(o) {
  const ot = (o.offer_type || "").toLowerCase();
  const st = (o.security_type || "").toLowerCase();
  const badges = [];
  if (ot.includes("nav") || ot === "unknown") {
    badges.push('<span class="badge badge-warn">Sin precio fijo / NAV</span>');
  } else if (ot.includes("exchange") || st.includes("exchange")) {
    badges.push('<span class="badge badge-warn">Canje / Exchange</span>');
  }
  if (st.includes("preferred")) {
    badges.push('<span class="badge badge-warn">Preferente</span>');
  }
  return badges.join("");
}

function fmtAiBadge(o) {
  if (!o.ai_rating) return "";
  const r = o.ai_rating.toLowerCase();
  let cls = "badge-ai";
  if (r.includes("descart") || r.includes("evitar") || r.includes("no operar")) {
    cls = "badge-ai-danger";
  } else if (r.includes("muy atractiva") || r.includes("alta")) {
    cls = "badge-ai-good";
  }
  return `<span class="badge ${cls}">IA: ${escapeHtml(o.ai_rating)}</span>`;
}

function fmtProfit(o) {
  if (o.profit_99_min === null || o.profit_99_max === null) return '<span class="muted">—</span>';
  const min = Number(o.profit_99_min);
  const max = Number(o.profit_99_max);
  const cls = max >= 0 ? "pos" : "neg";
  let mainLine;
  if (Math.abs(min - max) < 0.01) {
    const sign = min >= 0 ? "+" : "-";
    mainLine = `<span class="${cls}">${sign}$${Math.abs(min).toFixed(2)}</span>`;
  } else {
    const s1 = min >= 0 ? "+" : "-";
    const s2 = max >= 0 ? "+" : "-";
    mainLine = `<span class="${cls}">${s1}$${Math.abs(min).toFixed(0)} a ${s2}$${Math.abs(max).toFixed(0)}</span>`;
  }

  const subParts = [];
  if (o.return_pct_min !== null && o.return_pct_max !== null) {
    const rMin = Number(o.return_pct_min);
    const rMax = Number(o.return_pct_max);
    if (Math.abs(rMin - rMax) < 0.05) {
      subParts.push(`${rMin >= 0 ? "+" : ""}${rMin.toFixed(1)}%`);
    } else {
      subParts.push(`${rMin >= 0 ? "+" : ""}${rMin.toFixed(1)}% a ${rMax >= 0 ? "+" : ""}${rMax.toFixed(1)}%`);
    }
  }
  const cap = getOfferCapital(o);
  if (cap !== null && cap > 0) {
    subParts.push(`${fmtCapital(cap)} cap.`);
  }
  const subLine = subParts.length ? `<br><span class="company-sub">${escapeHtml(subParts.join(" · "))}</span>` : "";
  return `${mainLine}${subLine}`;
}

function fmtStatusBadge(o) {
  if (o.status === "OPEN") {
    if (o.days_remaining !== null && o.days_remaining >= 0 && o.days_remaining <= 5) {
      return `<span class="badge badge-soon">VENCE EN ${o.days_remaining}d</span>`;
    }
    return '<span class="badge badge-open">ABIERTA</span>';
  }
  if (o.status === "DRAFT") {
    const formTag = o.latest_form ? ` · ${escapeHtml(o.latest_form)}` : "";
    return `<span class="badge badge-draft" title="Pre-anuncio preliminar (todavía sin SC TO-I oficial)">PRÓXIMO${formTag}</span>`;
  }
  if (o.status === "CLOSED") {
    return '<span class="badge badge-closed">CERRADA</span>';
  }
  return '<span class="badge badge-closed">REVISAR</span>';
}

function fmtExpiration(o) {
  if (!o.expiration_date) return '<span class="muted">—</span>';
  const exp = escapeHtml(o.expiration_date);
  if (o.status === "OPEN" && o.days_remaining !== null) {
    return `${exp} <span class="muted">(${Number(o.days_remaining)}d)</span>`;
  }
  return exp;
}

function fmtMarketOrFinal(o) {
  if (o.status === "OPEN" || o.status === "DRAFT") {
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

function fmtYearMonth(ym) {
  const parts = ym.split("-");
  if (parts.length !== 2) return ym;
  const year = parts[0];
  const monthIdx = Number(parts[1]) - 1;
  const name = MONTH_NAMES_ES[monthIdx] || parts[1];
  return `${name} ${year}`;
}

function fmtShortYearMonth(ym) {
  const parts = ym.split("-");
  if (parts.length !== 2) return ym;
  const monthIdx = Number(parts[1]) - 1;
  return `${MONTH_SHORT_ES[monthIdx] || parts[1]} ${parts[0].slice(2)}`;
}

function compareOffers(a, b) {
  if (!sortField) return 0;
  const dir = sortDir === "asc" ? 1 : -1;
  const va = a[sortField];
  const vb = b[sortField];
  if (va === null || va === undefined || va === "") return 1;
  if (vb === null || vb === undefined || vb === "") return -1;
  if (typeof va === "number" && typeof vb === "number") {
    return (va - vb) * dir;
  }
  return String(va).localeCompare(String(vb)) * dir;
}

function updateSortHeaders() {
  document.querySelectorAll("th.sortable").forEach((th) => {
    const icon = th.querySelector(".sort-icon");
    if (th.dataset.sort === sortField) {
      th.classList.add("sorted");
      if (icon) icon.textContent = sortDir === "asc" ? "▲" : "▼";
    } else {
      th.classList.remove("sorted");
      if (icon) icon.textContent = "↕";
    }
  });
}

function populateYearFilter() {
  const select = document.getElementById("yearFilter");
  const years = Array.from(new Set(allOffers.map(getOfferYear).filter(Boolean))).sort((a, b) =>
    b.localeCompare(a)
  );
  select.innerHTML =
    '<option value="ALL">Todos los años</option>' +
    years.map((y) => `<option value="${escapeHtml(y)}">${escapeHtml(y)}</option>`).join("");
}

function renderTable() {
  const onlyOddLot = document.getElementById("onlyOddLot").checked;
  const hideSpecial = document.getElementById("hideSpecial").checked;
  const year = document.getElementById("yearFilter").value;
  const exchange = document.getElementById("exchangeFilter").value;
  const query = document.getElementById("searchInput").value.trim().toLowerCase();

  const filtered = allOffers
    .filter((o) => {
      if (activeStatus === "OPEN") {
        if (o.status !== "OPEN" && o.status !== "DRAFT") return false;
      } else if (activeStatus !== "ALL" && o.status !== activeStatus) {
        return false;
      }
      if (onlyOddLot && o.status !== "DRAFT" && o.odd_lot_priority !== "YES") return false;
      if (hideSpecial && o.status !== "DRAFT" && isSpecialNonCash(o)) return false;
      if (year !== "ALL" && getOfferYear(o) !== year) return false;
      if (exchange !== "ALL" && o.exchange.toLowerCase() !== exchange.toLowerCase()) return false;
      if (query) {
        const hay = `${o.company_name} ${o.ticker} ${o.exchange} ${o.offer_type} ${o.latest_form || ""}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      return true;
    })
    .slice()
    .sort((a, b) => {
      if (!sortField && activeStatus === "OPEN" && a.status !== b.status) {
        return a.status === "OPEN" ? -1 : 1;
      }
      return compareOffers(a, b);
    });

  const tbody = document.getElementById("offersBody");
  if (!filtered.length) {
    tbody.innerHTML = '<tr><td colspan="10" class="empty">No hay ofertas que coincidan con los filtros actuales.</td></tr>';
    return;
  }

  tbody.innerHTML = filtered
    .map((o) => {
      const offerKey = String(o.offer_key || `${o.ticker || o.cik || ""}_${o.start_date || ""}`);
      const hasAiDetail = Boolean(o.ai_summary || o.ai_risks);
      const isOpen = hasAiDetail && expandedOfferKeys.has(offerKey);
      const ratingLower = (o.ai_rating || "").toLowerCase();
      let detailTone = "";
      if (ratingLower.includes("descart") || ratingLower.includes("evitar") || ratingLower.includes("no operar")) {
        detailTone = " ai-detail-danger";
      } else if (ratingLower.includes("muy atractiva") || ratingLower.includes("alta")) {
        detailTone = " ai-detail-good";
      }

      const mainRow = `
      <tr class="offer-row${hasAiDetail ? " has-detail" : ""}">
        <td>${fmtStatusBadge(o)}</td>
        <td class="company-cell">
          <span class="company-name">${escapeHtml(o.company_name)}${fmtAiBadge(o)}${fmtSpecialWarning(o)}</span>
          <span class="company-sub">${escapeHtml(o.security_type)}${o.notes ? " · " + escapeHtml(o.notes) : ""}</span>
        </td>
        <td>${o.ticker ? `<a class="ticker-pill" href="https://finance.yahoo.com/quote/${encodeURIComponent(o.ticker)}" target="_blank" rel="noopener" title="Ver ${escapeHtml(o.ticker)} en Yahoo Finance">${escapeHtml(o.ticker)} ↗</a>` : '<span class="muted">—</span>'}</td>
        <td>${escapeHtml(o.exchange || "—")}</td>
        <td>${escapeHtml(o.start_date || "—")}</td>
        <td>${fmtExpiration(o)}</td>
        <td><strong>${escapeHtml(o.offer_price_display)}</strong></td>
        <td>${fmtMarketOrFinal(o)}</td>
        <td>${fmtProfit(o)}</td>
        <td><a class="sec-link" href="${escapeHtml(safeHttpsUrl(o.sec_url))}" target="_blank" rel="noopener noreferrer">EDGAR ↗</a></td>
      </tr>`;

      if (!hasAiDetail) return mainRow;

      const tickerHint = o.ticker ? ` (${escapeHtml(o.ticker)})` : "";
      const summaryBlock = o.ai_summary
        ? `<div><div class="ai-detail-section-title">Resumen de la oferta</div><p class="ai-detail-text">${escapeHtml(o.ai_summary)}</p></div>`
        : "";
      const risksBlock = o.ai_risks
        ? `<div><div class="ai-detail-section-title risks">Riesgos y condiciones</div><p class="ai-detail-text muted-text">${escapeHtml(o.ai_risks)}</p></div>`
        : "";

      const detailRow = `
      <tr class="offer-detail-row">
        <td colspan="10">
          <div class="ai-detail-card${detailTone}">
            <button type="button" class="ai-detail-toggle" data-offer-key="${escapeHtml(offerKey)}" aria-expanded="${isOpen ? "true" : "false"}">
              <span class="ai-detail-toggle-main">
                <span class="ai-detail-chevron">${isOpen ? "▾" : "▸"}</span>
                <span class="ai-detail-title">Más información</span>
                <span class="ai-detail-hint">· Análisis del folleto y riesgos${tickerHint}</span>
              </span>
              <span class="ai-detail-action">${isOpen ? "Ocultar" : "Ver detalle"}</span>
            </button>
            <div class="ai-detail-body"${isOpen ? "" : " hidden"}>
              ${summaryBlock}
              ${risksBlock}
            </div>
          </div>
        </td>
      </tr>`;

      return mainRow + detailRow;
    })
    .join("");
}

function renderProfitChart(monthsDesc) {
  const card = document.getElementById("profitChartCard");
  const container = document.getElementById("profitChart");
  if (!monthsDesc.length) {
    card.style.display = "none";
    container.innerHTML = "";
    return;
  }
  card.style.display = "block";

  const chrono = monthsDesc.slice().reverse();
  let running = 0;
  const points = chrono.map((m) => {
    running += m.profit;
    return { ...m, cum: running };
  });

  const width = Math.max(720, points.length * 46 + 96);
  const height = 210;
  const padL = 56;
  const padR = 24;
  const padT = 18;
  const padB = 34;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const vals = [0, ...points.map((p) => p.profit), ...points.map((p) => p.cum)];
  const rawMin = Math.min(...vals);
  const rawMax = Math.max(...vals);
  const span = Math.max(50, rawMax - rawMin);
  const minY = rawMin - span * 0.08;
  const maxY = rawMax + span * 0.1;

  const yOf = (v) => padT + ((maxY - v) / (maxY - minY)) * plotH;
  const zeroY = yOf(0);
  const stepX = plotW / points.length;
  const barW = Math.max(10, Math.min(28, stepX * 0.56));

  const gridTicks = 4;
  const gridLines = [];
  for (let i = 0; i <= gridTicks; i += 1) {
    const v = minY + ((maxY - minY) * i) / gridTicks;
    const y = yOf(v);
    gridLines.push(
      `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${width - padR}" y2="${y.toFixed(1)}" stroke="#263248" stroke-dasharray="3 3" stroke-width="1" />` +
      `<text x="${padL - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="#9ca3af" font-size="10">$${Math.round(v)}</text>`
    );
  }

  const bars = [];
  const lineCoords = [];
  const dots = [];
  const labels = [];

  points.forEach((p, idx) => {
    const cx = padL + stepX * idx + stepX / 2;
    const yVal = yOf(p.profit);
    const barTop = Math.min(zeroY, yVal);
    const barH = Math.max(2, Math.abs(zeroY - yVal));
    const fill = p.profit >= 0 ? "#22c55e" : "#ef4444";
    const tip = `${fmtYearMonth(p.ym)} | Mes: ${p.profit >= 0 ? "+" : "-"}$${Math.abs(p.profit).toFixed(2)} | Acum: ${p.cum >= 0 ? "+" : "-"}$${Math.abs(p.cum).toFixed(2)} (${p.tickers.join(", ")})`;

    bars.push(
      `<rect x="${(cx - barW / 2).toFixed(1)}" y="${barTop.toFixed(1)}" width="${barW.toFixed(1)}" height="${barH.toFixed(1)}" rx="3" fill="${fill}" fill-opacity="0.82"><title>${escapeHtml(tip)}</title></rect>`
    );

    const cy = yOf(p.cum);
    lineCoords.push(`${cx.toFixed(1)},${cy.toFixed(1)}`);
    dots.push(
      `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="3.4" fill="#38bdf8" stroke="#0b1120" stroke-width="1.2"><title>${escapeHtml(tip)}</title></circle>`
    );

    if (points.length <= 16 || idx % Math.ceil(points.length / 14) === 0 || idx === points.length - 1) {
      labels.push(
        `<text x="${cx.toFixed(1)}" y="${height - 10}" text-anchor="middle" fill="#9ca3af" font-size="10">${escapeHtml(fmtShortYearMonth(p.ym))}</text>`
      );
    }
  });

  container.innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Gráfico mensual y acumulado de beneficios">
      ${gridLines.join("")}
      <line x1="${padL}" y1="${zeroY.toFixed(1)}" x2="${width - padR}" y2="${zeroY.toFixed(1)}" stroke="#4b5563" stroke-width="1.2" />
      ${bars.join("")}
      <polyline fill="none" stroke="#38bdf8" stroke-width="2.2" points="${lineCoords.join(" ")}" />
      ${dots.join("")}
      ${labels.join("")}
    </svg>`;
}

function jumpToTicker(ticker) {
  document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
  const allTab = document.querySelector('.tab[data-status="ALL"]');
  if (allTab) allTab.classList.add("active");
  activeStatus = "ALL";
  document.getElementById("yearFilter").value = "ALL";
  document.getElementById("searchInput").value = ticker;
  renderTable();
  document.getElementById("offersTable").scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderMonthlySummary() {
  const onlyOddLot = document.getElementById("onlyOddLot").checked;
  const year = document.getElementById("yearFilter").value;
  const exchange = document.getElementById("exchangeFilter").value;
  const onlyActionable = document.getElementById("onlyActionable").checked;

  const eligible = allOffers.filter((o) => {
    if (o.status !== "CLOSED") return false;
    if (o.profit_99_min === null || o.profit_99_min === undefined) return false;
    if (onlyOddLot && o.odd_lot_priority !== "YES") return false;
    if (year !== "ALL" && getOfferYear(o) !== year) return false;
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
    renderProfitChart([]);
    tbody.innerHTML =
      '<tr><td colspan="7" class="empty">No hay ofertas cerradas con beneficio calculado para los filtros actuales.</td></tr>';
    tfoot.innerHTML = "";
    totalPill.innerHTML = "Total: $0.00";
    return;
  }

  const byMonth = new Map();
  for (const o of eligible) {
    const rawDate = o.expiration_date || o.latest_filing_date || o.start_date || "";
    const ym = rawDate.length >= 7 ? rawDate.slice(0, 7) : "Sin fecha";
    if (!byMonth.has(ym)) {
      byMonth.set(ym, {
        ym,
        year: ym.slice(0, 4),
        count: 0,
        wins: 0,
        losses: 0,
        profit: 0,
        capital: 0,
        tickers: [],
      });
    }
    const bucket = byMonth.get(ym);
    const p = Number(o.profit_99_min);
    const cap = getOfferCapital(o) || 0;
    bucket.count += 1;
    if (p >= 0) bucket.wins += 1;
    else bucket.losses += 1;
    bucket.profit += p;
    bucket.capital += cap;
    if (o.ticker) bucket.tickers.push(o.ticker);
  }

  const months = Array.from(byMonth.values()).sort((a, b) => b.ym.localeCompare(a.ym));
  renderProfitChart(months);

  const yearsCount = new Set(months.map((m) => m.year)).size;
  const rowsHtml = [];
  let grandCount = 0;
  let grandWins = 0;
  let grandLosses = 0;
  let grandProfit = 0;
  let grandCapital = 0;

  let curYear = null;
  let yCount = 0;
  let yWins = 0;
  let yLosses = 0;
  let yProfit = 0;
  let yCapital = 0;

  const flushYearSubtotal = () => {
    if (curYear !== null && yearsCount > 1) {
      const yRoi = yCapital > 0 ? (yProfit / yCapital) * 100 : null;
      rowsHtml.push(`
        <tr class="year-subtotal">
          <td>Subtotal ${escapeHtml(curYear)}</td>
          <td>${yCount}</td>
          <td><span class="pos">${yWins}</span> / <span class="neg">${yLosses}</span></td>
          <td class="muted">${yCount ? Math.round((yWins / yCount) * 100) : 0}% acierto</td>
          <td class="num">${fmtCapital(yCapital)}</td>
          <td class="num">${fmtSignedPct(yRoi)}</td>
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
      yCapital = 0;
    }
    curYear = m.year;
    yCount += m.count;
    yWins += m.wins;
    yLosses += m.losses;
    yProfit += m.profit;
    yCapital += m.capital;

    grandCount += m.count;
    grandWins += m.wins;
    grandLosses += m.losses;
    grandProfit += m.profit;
    grandCapital += m.capital;

    const mRoi = m.capital > 0 ? (m.profit / m.capital) * 100 : null;
    const tickerChips = m.tickers
      .map(
        (tk) =>
          `<button type="button" class="ticker-chip" data-ticker="${escapeHtml(tk)}" title="Ver ${escapeHtml(tk)} en la tabla superior">${escapeHtml(tk)}</button>`
      )
      .join("");

    rowsHtml.push(`
      <tr>
        <td><strong>${escapeHtml(fmtYearMonth(m.ym))}</strong></td>
        <td>${m.count}</td>
        <td><span class="pos">${m.wins}</span> / <span class="neg">${m.losses}</span></td>
        <td class="tickers-cell">${tickerChips || "—"}</td>
        <td class="num">${fmtCapital(m.capital)}</td>
        <td class="num">${fmtSignedPct(mRoi)}</td>
        <td class="num">${fmtSignedMoney(m.profit)}</td>
      </tr>`);
  }
  flushYearSubtotal();

  const grandRoi = grandCapital > 0 ? (grandProfit / grandCapital) * 100 : null;
  tbody.innerHTML = rowsHtml.join("");
  tfoot.innerHTML = `
    <tr class="grand-total">
      <td>TOTAL</td>
      <td>${grandCount}</td>
      <td><span class="pos">${grandWins}</span> / <span class="neg">${grandLosses}</span></td>
      <td class="muted">${grandCount ? Math.round((grandWins / grandCount) * 100) : 0}% acierto</td>
      <td class="num">${fmtCapital(grandCapital)}</td>
      <td class="num">${fmtSignedPct(grandRoi)}</td>
      <td class="num">${fmtSignedMoney(grandProfit)}</td>
    </tr>`;

  totalPill.innerHTML = `Total: ${fmtSignedMoney(grandProfit)}${grandRoi !== null ? ` <span class="muted">(${grandRoi >= 0 ? "+" : ""}${grandRoi.toFixed(1)}%)</span>` : ""}`;

  tbody.querySelectorAll(".ticker-chip").forEach((btn) => {
    btn.addEventListener("click", () => jumpToTicker(btn.dataset.ticker));
  });
}

async function init() {
  try {
    const res = await fetch("data/offers.json?t=" + Date.now());
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const payload = await res.json();

    document.getElementById("updatedAt").textContent = `Actualizado: ${payload.generated_at}`;
    document.getElementById("kpiOpenOddLot").textContent = payload.stats.open_odd_lot;
    document.getElementById("kpiOpen").textContent = payload.stats.open;
    const draftEl = document.getElementById("kpiDraft");
    if (draftEl) draftEl.textContent = payload.stats.draft ?? 0;
    document.getElementById("kpiClosed").textContent = payload.stats.closed;
    document.getElementById("kpiTotal").textContent = payload.stats.total;

    allOffers = payload.offers || [];
    populateYearFilter();
    renderTable();
    renderMonthlySummary();
  } catch (err) {
    document.getElementById("offersBody").innerHTML =
      `<tr><td colspan="10" class="empty">Error cargando data/offers.json: ${escapeHtml(err.message)}</td></tr>`;
    document.getElementById("summaryBody").innerHTML =
      `<tr><td colspan="7" class="empty">Error cargando resumen.</td></tr>`;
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

document.querySelectorAll("th.sortable").forEach((th) => {
  th.addEventListener("click", () => {
    const field = th.dataset.sort;
    if (sortField === field) {
      sortDir = sortDir === "asc" ? "desc" : "asc";
    } else {
      sortField = field;
      sortDir = field === "profit_99_max" || field === "start_date" ? "desc" : "asc";
    }
    updateSortHeaders();
    renderTable();
  });
});

document.getElementById("onlyOddLot").addEventListener("change", () => {
  renderTable();
  renderMonthlySummary();
});
document.getElementById("hideSpecial").addEventListener("change", renderTable);
document.getElementById("yearFilter").addEventListener("change", () => {
  renderTable();
  renderMonthlySummary();
});
document.getElementById("exchangeFilter").addEventListener("change", () => {
  renderTable();
  renderMonthlySummary();
});
document.getElementById("searchInput").addEventListener("input", renderTable);
document.getElementById("offersBody").addEventListener("click", (event) => {
  const btn = event.target.closest(".ai-detail-toggle");
  if (!btn) return;
  const key = btn.dataset.offerKey;
  if (!key) return;
  if (expandedOfferKeys.has(key)) {
    expandedOfferKeys.delete(key);
  } else {
    expandedOfferKeys.add(key);
  }
  renderTable();
});

document.getElementById("onlyActionable").addEventListener("change", renderMonthlySummary);

init();
