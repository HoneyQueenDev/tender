"""Static GitHub Pages site generator for SEC Odd-Lot Tender Offers."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_SITE_DIR = Path("docs")


def _parse_float(raw: str | None) -> float | None:
    if raw is None or not str(raw).strip():
        return None
    try:
        return float(str(raw).strip())
    except ValueError:
        return None


def _parse_int(raw: str | None) -> int | None:
    if raw is None or not str(raw).strip():
        return None
    try:
        return int(float(str(raw).strip()))
    except ValueError:
        return None


def _format_offer_price(
    offer_type: str, p_min: float | None, p_max: float | None
) -> str:
    if p_min is not None and p_max is not None:
        if abs(p_min - p_max) < 1e-6:
            return f"${p_min:,.2f} (Fijo)" if p_min >= 1 else f"${p_min:,.4f} (Fijo)"
        return f"${p_min:,.2f} – ${p_max:,.2f} (Rango)"
    if p_min is not None:
        return f"${p_min:,.2f}"
    return offer_type or "Por determinar"


def _load_ai_overrides(overrides_path: Path) -> dict[str, dict[str, object]]:
    if not overrides_path.is_file():
        return {}
    try:
        raw = json.loads(overrides_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {
                str(k): v
                for k, v in raw.items()
                if isinstance(v, dict) and not str(k).startswith("_")
            }
    except Exception:
        pass
    return {}


def build_offers_payload(
    summary_csv_path: Path,
    overrides_path: Path | None = None,
) -> dict[str, object]:
    """Read ofertas_resumen.csv, merge optional ai_overrides.json, and return JSON payload."""
    if not summary_csv_path.is_file():
        raise FileNotFoundError(
            f"No se encontro {summary_csv_path}. Ejecuta antes 'analyze' o 'watch'."
        )

    overrides = _load_ai_overrides(overrides_path) if overrides_path else {}
    offers: list[dict[str, object]] = []
    with summary_csv_path.open("r", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            p_min = _parse_float(row.get("offer_price_min"))
            p_max = _parse_float(row.get("offer_price_max"))
            final_px = _parse_float(row.get("final_repurchase_price"))
            mkt_cur = _parse_float(row.get("market_price_current"))
            mkt_ann = _parse_float(row.get("market_price_at_announcement"))
            prof_min = _parse_float(row.get("profit_99_min"))
            prof_max = _parse_float(row.get("profit_99_max"))
            ret_min = _parse_float(row.get("return_pct_min"))
            ret_max = _parse_float(row.get("return_pct_max"))
            days_rem = _parse_int(row.get("days_remaining"))

            offer_type = (row.get("offer_type") or "").strip()
            ticker = (row.get("ticker") or "").strip()
            start_date = (row.get("first_sc_to_i_date") or "").strip()
            cik = (row.get("cik") or "").strip().zfill(10)
            offer_key = f"{ticker}_{start_date}" if ticker else f"{cik}_{start_date}"
            sec_url = (
                f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany"
                f"&CIK={cik}&type=SC+TO&dateb=&owner=include&count=40"
            )

            offer_obj: dict[str, object] = {
                "offer_key": offer_key,
                "company_name": (row.get("company_name") or "").strip(),
                "ticker": ticker,
                "exchange": (row.get("exchange") or "").strip(),
                "cik": cik,
                "status": (row.get("status") or "UNKNOWN").strip(),
                "start_date": start_date,
                "expiration_date": (row.get("expiration_date") or "").strip(),
                "days_remaining": days_rem,
                "security_type": (row.get("security_type") or "").strip(),
                "offer_type": offer_type,
                "offer_price_display": _format_offer_price(offer_type, p_min, p_max),
                "offer_price_min": p_min,
                "offer_price_max": p_max,
                "final_repurchase_price": final_px,
                "odd_lot_priority": (row.get("odd_lot_priority") or "").strip(),
                "market_price_current": mkt_cur,
                "market_price_at_announcement": mkt_ann,
                "profit_99_min": prof_min,
                "profit_99_max": prof_max,
                "return_pct_min": ret_min,
                "return_pct_max": ret_max,
                "latest_filing_date": (row.get("latest_filing_date") or "").strip(),
                "latest_form": (row.get("latest_form") or "").strip(),
                "alert_flags": (row.get("alert_flags") or "").strip(),
                "notes": (row.get("notes") or "").strip(),
                "local_dir": (row.get("local_dir") or "").strip(),
                "sec_url": sec_url,
                "ai_analyzed": False,
                "ai_rating": "",
                "ai_summary": "",
                "ai_risks": "",
            }

            # Merge external AI overrides/enrichments by offer_key or cik_startDate
            ai_patch = overrides.get(offer_key) or overrides.get(f"{cik}_{start_date}")
            if ai_patch:
                offer_obj.update(ai_patch)
                offer_obj["ai_analyzed"] = True

            offers.append(offer_obj)

    open_count = sum(1 for o in offers if o["status"] == "OPEN")
    open_odd_lot = sum(
        1 for o in offers if o["status"] == "OPEN" and o["odd_lot_priority"] == "YES"
    )
    closed_count = sum(1 for o in offers if o["status"] == "CLOSED")
    ai_analyzed_count = sum(1 for o in offers if o.get("ai_analyzed"))

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "stats": {
            "total": len(offers),
            "open": open_count,
            "open_odd_lot": open_odd_lot,
            "closed": closed_count,
            "ai_analyzed": ai_analyzed_count,
        },
        "offers": offers,
    }


_INDEX_HTML = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>SEC Tender Offers Odd-Lot Monitor</title>
  <link rel="stylesheet" href="styles.css?v=__CSS_HASH__" />
</head>
<body>
  <header class="topbar">
    <div class="container topbar-inner">
      <div>
        <h1>SEC Tender Offers &mdash; Monitor Odd-Lot</h1>
        <p class="subtitle">Seguimiento automático diario de ofertas de recompra (NYSE &amp; Nasdaq)</p>
      </div>
      <div class="updated-badge" id="updatedAt">Cargando datos...</div>
    </div>
  </header>

  <main class="container">
    <section class="kpi-grid" id="kpiGrid">
      <article class="kpi-card highlight">
        <span class="kpi-label">Ofertas Abiertas (Odd-Lot)</span>
        <strong class="kpi-value" id="kpiOpenOddLot">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Total Abiertas</span>
        <strong class="kpi-value" id="kpiOpen">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Ofertas Cerradas</span>
        <strong class="kpi-value" id="kpiClosed">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Total Histórico</span>
        <strong class="kpi-value" id="kpiTotal">-</strong>
      </article>
    </section>

    <section class="controls">
      <div class="tabs" role="tablist">
        <button class="tab active" data-status="OPEN">Abiertas</button>
        <button class="tab" data-status="ALL">Todas</button>
        <button class="tab" data-status="CLOSED">Cerradas</button>
      </div>

      <div class="filters">
        <label class="checkbox-label">
          <input type="checkbox" id="onlyOddLot" checked />
          Solo prioridad Odd-Lot
        </label>
        <select id="exchangeFilter" aria-label="Filtrar por bolsa">
          <option value="ALL">Todas las bolsas</option>
          <option value="NYSE">NYSE</option>
          <option value="Nasdaq">Nasdaq</option>
        </select>
        <input
          type="search"
          id="searchInput"
          placeholder="Buscar empresa o ticker (ej. GTE, BARK, SEER)..."
          autocomplete="off"
        />
      </div>
    </section>

    <section class="table-wrapper">
      <table id="offersTable">
        <thead>
          <tr>
            <th>Estado</th>
            <th>Acción / Empresa</th>
            <th>Símbolo</th>
            <th>Bolsa</th>
            <th>Inicio</th>
            <th>Fin / Cierre</th>
            <th>Precio de la Oferta</th>
            <th>Precio Actual / Cierre Final</th>
            <th>Est. 99 acc.</th>
            <th>SEC</th>
          </tr>
        </thead>
        <tbody id="offersBody">
          <tr><td colspan="10" class="empty">Cargando ofertas...</td></tr>
        </tbody>
      </table>
    </section>

    <section class="summary-section" id="monthlySummarySection">
      <div class="summary-header">
        <div>
          <h2>Resumen de beneficios por mes y año</h2>
          <p class="subtitle">Ofertas cerradas con precio final de recompra (inversión de 99 acciones)</p>
        </div>
        <div class="summary-controls">
          <label class="checkbox-label">
            <input type="checkbox" id="onlyActionable" checked />
            Solo operables (mercado &lt; oferta máx.)
          </label>
          <div class="total-pill" id="summaryTotalPill">Total: —</div>
        </div>
      </div>

      <div class="table-wrapper">
        <table id="summaryTable">
          <thead>
            <tr>
              <th>Mes / Año</th>
              <th>Operaciones</th>
              <th>Ganadoras / Perdedoras</th>
              <th>Símbolos</th>
              <th class="num">Beneficio (99 acc.)</th>
            </tr>
          </thead>
          <tbody id="summaryBody">
            <tr><td colspan="5" class="empty">Calculando resumen...</td></tr>
          </tbody>
          <tfoot id="summaryFoot"></tfoot>
        </table>
      </div>
    </section>
  </main>

  <footer class="footer container">
    <p>Fuente: SEC EDGAR (<code>SC TO-I</code>, <code>SC TO-I/A</code>, <code>SC TO-T</code>) y Yahoo Finance. Información meramente informativa; verifica siempre el folleto oficial antes de operar.</p>
  </footer>

  <script src="app.js?v=__JS_HASH__"></script>
</body>
</html>
"""

_STYLES_CSS = """:root {
  --bg: #0b1120;
  --surface: #111827;
  --surface-alt: #1f2937;
  --border: #263248;
  --text: #f3f4f6;
  --muted: #9ca3af;
  --accent: #38bdf8;
  --green: #22c55e;
  --green-bg: rgba(34, 197, 94, 0.14);
  --amber: #f59e0b;
  --amber-bg: rgba(245, 158, 11, 0.16);
  --red: #ef4444;
  --red-bg: rgba(239, 68, 68, 0.14);
}

* { box-sizing: border-box; }

body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.5;
}

.container {
  max-width: 1280px;
  margin: 0 auto;
  padding: 0 20px;
}

.topbar {
  border-bottom: 1px solid var(--border);
  background: rgba(17, 24, 39, 0.9);
  padding: 20px 0;
}

.topbar-inner {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}

h1 {
  margin: 0;
  font-size: 1.45rem;
  letter-spacing: -0.02em;
}

.subtitle {
  margin: 4px 0 0;
  color: var(--muted);
  font-size: 0.92rem;
}

.updated-badge {
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 6px 14px;
  font-size: 0.84rem;
  color: var(--accent);
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 14px;
  margin: 22px 0;
}

.kpi-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 18px;
}

.kpi-card.highlight {
  border-color: rgba(56, 189, 248, 0.45);
  background: linear-gradient(135deg, rgba(56, 189, 248, 0.12), var(--surface));
}

.kpi-label {
  display: block;
  color: var(--muted);
  font-size: 0.82rem;
}

.kpi-value {
  display: block;
  margin-top: 6px;
  font-size: 1.75rem;
  font-weight: 700;
}

.controls {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.tabs {
  display: flex;
  gap: 8px;
}

.tab {
  background: var(--surface);
  color: var(--muted);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 16px;
  font-size: 0.9rem;
  font-weight: 600;
  cursor: pointer;
}

.tab.active {
  background: var(--accent);
  color: #082f49;
  border-color: var(--accent);
}

.filters {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.checkbox-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 0.9rem;
  color: var(--text);
  cursor: pointer;
}

select, input[type="search"] {
  background: var(--surface);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 12px;
  font-size: 0.9rem;
}

input[type="search"] {
  min-width: 260px;
}

.table-wrapper {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  overflow-x: auto;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.9rem;
}

th, td {
  padding: 10px 11px;
  text-align: left;
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
}

th {
  background: var(--surface-alt);
  color: var(--muted);
  font-size: 0.78rem;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}

tbody tr:hover {
  background: rgba(56, 189, 248, 0.05);
}

.company-cell {
  white-space: normal;
  min-width: 200px;
}

.company-name {
  font-weight: 600;
  display: block;
}

.company-sub {
  font-size: 0.78rem;
  color: var(--muted);
}

.ticker-pill {
  display: inline-block;
  background: rgba(56, 189, 248, 0.14);
  color: var(--accent);
  font-weight: 700;
  padding: 3px 9px;
  border-radius: 6px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  text-decoration: none;
  transition: background 0.15s ease;
}

a.ticker-pill:hover {
  background: rgba(56, 189, 248, 0.28);
  text-decoration: underline;
}

.badge {
  display: inline-block;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 0.76rem;
  font-weight: 700;
}

.badge-open { background: var(--green-bg); color: var(--green); }
.badge-soon { background: var(--amber-bg); color: var(--amber); }
.badge-closed { background: var(--surface-alt); color: var(--muted); }
.badge-ai { background: rgba(168, 85, 247, 0.18); color: #c084fc; margin-left: 6px; }

.ai-box {
  margin-top: 6px;
  padding: 6px 8px;
  background: rgba(168, 85, 247, 0.08);
  border-left: 2px solid #a855f7;
  border-radius: 4px;
  font-size: 0.78rem;
  color: #e5e7eb;
}

.pos { color: var(--green); font-weight: 600; }
.neg { color: var(--red); font-weight: 600; }
.muted { color: var(--muted); }

a.sec-link {
  color: var(--accent);
  text-decoration: none;
  font-weight: 600;
}

a.sec-link:hover { text-decoration: underline; }

.empty {
  text-align: center;
  color: var(--muted);
  padding: 36px 16px;
}

.summary-section {
  margin-top: 32px;
}

.summary-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}

.summary-header h2 {
  margin: 0;
  font-size: 1.18rem;
  letter-spacing: -0.01em;
}

.summary-controls {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.total-pill {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 6px 14px;
  font-size: 0.9rem;
  font-weight: 700;
}

.num {
  text-align: right;
}

.tickers-cell {
  white-space: normal;
  color: var(--muted);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.82rem;
}

tr.year-subtotal td {
  background: rgba(56, 189, 248, 0.08);
  font-weight: 700;
  border-top: 1px solid rgba(56, 189, 248, 0.25);
}

tfoot tr.grand-total td {
  background: var(--surface-alt);
  font-weight: 700;
  font-size: 0.95rem;
  border-top: 2px solid var(--border);
  border-bottom: none;
}

.footer {
  margin: 24px auto 40px;
  color: var(--muted);
  font-size: 0.82rem;
}
"""

_APP_JS = """let allOffers = [];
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
"""


def render_index_html() -> str:
    """Render index.html with content-hash cache busting for CSS and JS."""
    css_hash = hashlib.sha256(_STYLES_CSS.encode("utf-8")).hexdigest()[:8]
    js_hash = hashlib.sha256(_APP_JS.encode("utf-8")).hexdigest()[:8]
    return (
        _INDEX_HTML.replace("__CSS_HASH__", css_hash).replace("__JS_HASH__", js_hash)
    )


def build_static_site(
    summary_csv_path: Path,
    site_dir: Path = DEFAULT_SITE_DIR,
) -> Path:
    """Generate GitHub Pages site under site_dir, preserving ai_overrides.json and emitting pending_ai.json."""
    data_dir = site_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    overrides_path = data_dir / "ai_overrides.json"
    if not overrides_path.is_file():
        overrides_path.write_text(
            json.dumps(
                {
                    "_comment": (
                        "Anade aqui entradas por clave TICKER_YYYY-MM-DD (ej. GTE_2026-12-18) "
                        "desde tu IA externa. Campos soportados: ai_rating, ai_summary, ai_risks, "
                        "o cualquier campo de offers.json para sobrescribirlo."
                    )
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    payload = build_offers_payload(summary_csv_path, overrides_path=overrides_path)

    # Queue of OPEN odd-lot offers not yet analyzed by the external AI
    pending_ai = [
        {
            "offer_key": o["offer_key"],
            "company_name": o["company_name"],
            "ticker": o["ticker"],
            "exchange": o["exchange"],
            "cik": o["cik"],
            "start_date": o["start_date"],
            "expiration_date": o["expiration_date"],
            "offer_price_display": o["offer_price_display"],
            "local_dir": o["local_dir"],
            "sec_url": o["sec_url"],
        }
        for o in payload["offers"]  # type: ignore[index]
        if o["status"] == "OPEN" and o["odd_lot_priority"] == "YES" and not o["ai_analyzed"]
    ]

    (site_dir / ".nojekyll").write_text("", encoding="utf-8")
    (site_dir / "index.html").write_text(render_index_html(), encoding="utf-8")
    (site_dir / "styles.css").write_text(_STYLES_CSS, encoding="utf-8")
    (site_dir / "app.js").write_text(_APP_JS, encoding="utf-8")
    (data_dir / "offers.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (data_dir / "pending_ai.json").write_text(
        json.dumps(
            {"generated_at": payload["generated_at"], "pending": pending_ai},
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return site_dir
