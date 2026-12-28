"""Static GitHub Pages site generator for SEC Odd-Lot Tender Offers."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .web_pages import write_special_situation_pages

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


def _load_historical_archive(archive_path: Path | None) -> list[dict[str, object]]:
    if archive_path is None or not archive_path.is_file():
        return []
    try:
        raw = json.loads(archive_path.read_text(encoding="utf-8"))
        items = raw.get("offers", []) if isinstance(raw, dict) else raw
        if isinstance(items, list):
            return [dict(item) for item in items if isinstance(item, dict)]
    except Exception:
        pass
    return []


def _load_preannouncements(pre_path: Path | None) -> list[dict[str, object]]:
    if pre_path is None or not pre_path.is_file():
        return []
    try:
        raw = json.loads(pre_path.read_text(encoding="utf-8"))
        items = raw.get("drafts", []) if isinstance(raw, dict) else raw
        if isinstance(items, list):
            return [dict(item) for item in items if isinstance(item, dict)]
    except Exception:
        pass
    return []


def _normalize_draft_offer(item: dict[str, object]) -> dict[str, object]:
    ticker = str(item.get("ticker") or "").strip().upper()
    cik = str(item.get("cik") or "").strip().zfill(10)
    filing_date = str(item.get("filing_date") or item.get("start_date") or "").strip()
    form = str(item.get("form") or item.get("latest_form") or "SC TO-C").strip()
    offer_key = str(item.get("offer_key") or (f"{ticker}_{filing_date}" if ticker else f"{cik}_{filing_date}"))
    sec_url = str(item.get("sec_url") or item.get("edgar_url") or "").strip()
    return {
        "offer_key": offer_key,
        "company_name": str(item.get("company_name") or "").strip(),
        "ticker": ticker,
        "exchange": str(item.get("exchange") or "").strip(),
        "cik": cik,
        "status": "DRAFT",
        "start_date": filing_date,
        "expiration_date": str(item.get("expiration_date") or "").strip(),
        "days_remaining": None,
        "security_type": str(item.get("security_type") or f"Pre-anuncio ({form})").strip(),
        "offer_type": "PRE_ANNOUNCEMENT",
        "offer_price_display": str(item.get("offer_price_display") or "Pendiente de SC TO-I").strip(),
        "offer_price_min": item.get("offer_price_min"),
        "offer_price_max": item.get("offer_price_max"),
        "final_repurchase_price": None,
        "odd_lot_priority": "TBD",
        "market_price_current": item.get("market_price_current"),
        "market_price_at_announcement": item.get("market_price_at_announcement"),
        "capital_99_shares": None,
        "profit_99_min": None,
        "profit_99_max": None,
        "return_pct_min": None,
        "return_pct_max": None,
        "latest_filing_date": filing_date,
        "latest_form": form,
        "alert_flags": f"PRÓXIMO ({form})",
        "notes": str(item.get("notes") or f"Pre-anuncio {form} sin folleto oficial SC TO-I todavía").strip(),
        "local_dir": "",
        "sec_url": sec_url,
        "ai_analyzed": False,
        "ai_rating": "",
        "ai_summary": "",
        "ai_risks": "",
    }


def _merge_active_drafts(
    official_offers: list[dict[str, object]],
    raw_drafts: list[dict[str, object]],
    overrides: dict[str, dict[str, object]],
    max_age_days: int = 35,
    today: date | None = None,
) -> list[dict[str, object]]:
    """Return active DRAFT offers not yet superseded by an official SC TO-I/T and within max_age_days."""
    now_d = today or datetime.now(timezone.utc).date()
    cutoff = now_d - timedelta(days=max_age_days)

    # Index official offers by ticker and cik -> list of start dates
    official_dates_by_ticker: dict[str, list[date]] = {}
    official_dates_by_cik: dict[str, list[date]] = {}
    for o in official_offers:
        if o.get("status") == "DRAFT":
            continue
        sd_str = str(o.get("start_date") or "")
        if not sd_str:
            continue
        try:
            sd = date.fromisoformat(sd_str)
        except ValueError:
            continue
        tk = str(o.get("ticker") or "").upper()
        cik = str(o.get("cik") or "").zfill(10)
        if tk:
            official_dates_by_ticker.setdefault(tk, []).append(sd)
        if cik:
            official_dates_by_cik.setdefault(cik, []).append(sd)

    # Deduplicate drafts by ticker (keep latest filing_date per ticker)
    latest_by_ticker: dict[str, dict[str, object]] = {}
    for item in raw_drafts:
        draft = _normalize_draft_offer(item)
        fd_str = str(draft.get("start_date") or "")
        try:
            fd = date.fromisoformat(fd_str)
        except ValueError:
            continue
        if fd < cutoff:
            continue
        tk = str(draft.get("ticker") or "").upper()
        cik = str(draft.get("cik") or "").zfill(10)
        # Skip if an official SC TO-I/T already launched around or after the pre-announcement
        superseded = any(sd >= fd - timedelta(days=5) for sd in official_dates_by_ticker.get(tk, [])) or any(
            sd >= fd - timedelta(days=5) for sd in official_dates_by_cik.get(cik, [])
        )
        if superseded:
            continue
        dedup_key = tk or cik
        prev = latest_by_ticker.get(dedup_key)
        if prev is None or str(draft["start_date"]) >= str(prev["start_date"]):
            latest_by_ticker[dedup_key] = draft

    active_drafts: list[dict[str, object]] = []
    for draft in sorted(latest_by_ticker.values(), key=lambda d: str(d.get("start_date") or ""), reverse=True):
        offer_key = str(draft.get("offer_key") or "")
        cik_key = f"{draft.get('cik')}_{draft.get('start_date')}"
        ai_patch = overrides.get(offer_key) or overrides.get(cik_key)
        if ai_patch:
            draft.update(ai_patch)
            draft["ai_analyzed"] = True
        active_drafts.append(draft)
    return active_drafts


def upsert_preannouncements_json(
    pre_path: Path,
    new_items: list[dict[str, object]],
    max_age_days: int = 35,
    today: date | None = None,
) -> bool:
    """Merge new pre-announcement dicts into preannouncements.json. Return True if file changed."""
    now_d = today or datetime.now(timezone.utc).date()
    cutoff = (now_d - timedelta(days=max_age_days)).isoformat()
    existing = _load_preannouncements(pre_path)
    by_key: dict[str, dict[str, object]] = {}
    for item in existing:
        fd = str(item.get("filing_date") or item.get("start_date") or "")
        if fd and fd < cutoff:
            continue
        tk = str(item.get("ticker") or item.get("cik") or "").upper()
        if tk:
            by_key[tk] = dict(item)

    changed = False
    for item in new_items:
        tk = str(item.get("ticker") or item.get("cik") or "").upper()
        if not tk:
            continue
        fd = str(item.get("filing_date") or item.get("start_date") or "")
        prev = by_key.get(tk)
        if prev is None or fd > str(prev.get("filing_date") or prev.get("start_date") or ""):
            by_key[tk] = dict(item)
            changed = True
        elif item.get("market_price_current") is not None and prev.get("market_price_current") != item.get("market_price_current"):
            prev["market_price_current"] = item.get("market_price_current")
            changed = True

    if changed or not pre_path.is_file():
        pre_path.parent.mkdir(parents=True, exist_ok=True)
        ordered = sorted(
            by_key.values(),
            key=lambda x: str(x.get("filing_date") or x.get("start_date") or ""),
            reverse=True,
        )
        pre_path.write_text(
            json.dumps(
                {
                    "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                    "drafts": ordered,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    return changed


def sync_preannouncements_into_offers_json(site_dir: Path = DEFAULT_SITE_DIR) -> bool:
    """Merge docs/data/preannouncements.json into existing docs/data/offers.json without requiring CSV."""
    data_dir = site_dir / "data"
    offers_path = data_dir / "offers.json"
    if not offers_path.is_file():
        return False
    raw = json.loads(offers_path.read_text(encoding="utf-8"))
    existing_offers = [o for o in raw.get("offers", []) if o.get("status") != "DRAFT"]
    overrides = _load_ai_overrides(data_dir / "ai_overrides.json")
    raw_drafts = _load_preannouncements(data_dir / "preannouncements.json")
    drafts = _merge_active_drafts(existing_offers, raw_drafts, overrides)

    # Re-apply ai_overrides to official offers too in case overrides were updated
    for o in existing_offers:
        ok = str(o.get("offer_key") or "")
        ck = f"{o.get('cik')}_{o.get('start_date')}"
        patch = overrides.get(ok) or overrides.get(ck)
        if patch:
            o.update(patch)
            o["ai_analyzed"] = True

    combined = existing_offers + drafts
    open_count = sum(1 for o in combined if o.get("status") == "OPEN")
    open_odd_lot = sum(1 for o in combined if o.get("status") == "OPEN" and o.get("odd_lot_priority") == "YES")
    draft_count = len(drafts)
    closed_count = sum(1 for o in combined if o.get("status") == "CLOSED")
    ai_analyzed_count = sum(1 for o in combined if o.get("ai_analyzed"))

    raw["generated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    raw["stats"] = {
        "total": len(combined),
        "open": open_count,
        "open_odd_lot": open_odd_lot,
        "draft": draft_count,
        "closed": closed_count,
        "ai_analyzed": ai_analyzed_count,
    }
    raw["offers"] = combined
    offers_path.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    (site_dir / "index.html").write_text(render_index_html(), encoding="utf-8")
    (site_dir / "styles.css").write_text(_STYLES_CSS, encoding="utf-8")
    (site_dir / "app.js").write_text(_APP_JS, encoding="utf-8")
    return True


def _row_to_offer_obj(row: dict[str, str]) -> dict[str, object]:
    p_min = _parse_float(row.get("offer_price_min"))
    p_max = _parse_float(row.get("offer_price_max"))
    final_px = _parse_float(row.get("final_repurchase_price"))
    mkt_cur = _parse_float(row.get("market_price_current"))
    mkt_ann = _parse_float(row.get("market_price_at_announcement"))
    cap_99 = _parse_float(row.get("capital_99_shares"))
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

    return {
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
        "capital_99_shares": cap_99,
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


def export_historical_archive(
    summary_csv_path: Path,
    archive_path: Path,
    max_year: int,
) -> int:
    """Export closed offers up to max_year (inclusive) into a lightweight JSON archive without local paths."""
    archived: list[dict[str, object]] = []
    with summary_csv_path.open("r", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            offer = _row_to_offer_obj(row)
            if offer["status"] != "CLOSED":
                continue
            ref_date = str(
                offer.get("expiration_date")
                or offer.get("latest_filing_date")
                or offer.get("start_date")
                or ""
            )
            if len(ref_date) < 4 or not ref_date[:4].isdigit():
                continue
            if int(ref_date[:4]) > max_year:
                continue
            offer["local_dir"] = ""
            archived.append(offer)

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    archive_path.write_text(
        json.dumps(
            {
                "_comment": (
                    f"Archivo histórico de ofertas cerradas hasta {max_year} "
                    "para mantener el resumen de 5 años en GitHub Pages sin almacenar ficheros crudos en disco."
                ),
                "offers": archived,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return len(archived)


def build_offers_payload(
    summary_csv_path: Path,
    overrides_path: Path | None = None,
    archive_path: Path | None = None,
    preannouncements_path: Path | None = None,
) -> dict[str, object]:
    """Read ofertas_resumen.csv, merge historical_archive.json and ai_overrides.json, and return JSON payload."""
    if not summary_csv_path.is_file():
        raise FileNotFoundError(
            f"No se encontro {summary_csv_path}. Ejecuta antes 'analyze' o 'watch'."
        )

    overrides = _load_ai_overrides(overrides_path) if overrides_path else {}
    offers: list[dict[str, object]] = []
    seen_keys: set[str] = set()

    with summary_csv_path.open("r", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            offer_obj = _row_to_offer_obj(row)
            offer_key = str(offer_obj["offer_key"])
            cik_key = f"{offer_obj['cik']}_{offer_obj['start_date']}"
            seen_keys.add(offer_key)
            seen_keys.add(cik_key)
            offers.append(offer_obj)

    for archived in _load_historical_archive(archive_path):
        a_key = str(archived.get("offer_key") or "")
        a_cik_key = f"{str(archived.get('cik') or '').zfill(10)}_{archived.get('start_date') or ''}"
        if (a_key and a_key in seen_keys) or (a_cik_key and a_cik_key in seen_keys):
            continue
        archived.setdefault("capital_99_shares", None)
        archived.setdefault("ai_analyzed", False)
        archived.setdefault("ai_rating", "")
        archived.setdefault("ai_summary", "")
        archived.setdefault("ai_risks", "")
        archived["local_dir"] = ""
        if a_key:
            seen_keys.add(a_key)
        seen_keys.add(a_cik_key)
        offers.append(archived)

    for offer_obj in offers:
        offer_key = str(offer_obj.get("offer_key") or "")
        cik_key = f"{offer_obj.get('cik')}_{offer_obj.get('start_date')}"
        ai_patch = overrides.get(offer_key) or overrides.get(cik_key)
        if ai_patch:
            offer_obj.update(ai_patch)
            offer_obj["ai_analyzed"] = True

    drafts = _merge_active_drafts(
        offers,
        _load_preannouncements(preannouncements_path),
        overrides,
    )
    offers.extend(drafts)

    open_count = sum(1 for o in offers if o["status"] == "OPEN")
    open_odd_lot = sum(
        1 for o in offers if o["status"] == "OPEN" and o["odd_lot_priority"] == "YES"
    )
    draft_count = len(drafts)
    closed_count = sum(1 for o in offers if o["status"] == "CLOSED")
    ai_analyzed_count = sum(1 for o in offers if o.get("ai_analyzed"))

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "stats": {
            "total": len(offers),
            "open": open_count,
            "open_odd_lot": open_odd_lot,
            "draft": draft_count,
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
      <div class="topbar-right">
        <nav class="page-nav" aria-label="Secciones">
          <a class="nav-link active" href="index.html">Tender Offers</a>
          <a class="nav-link" href="reverse-splits.html">Reverse Splits</a>
          <a class="nav-link" href="cvr-mergers.html">OPAs + CVR</a>
          <a class="nav-link" href="insider-buys.html">Insiders 30d</a>
          <a class="nav-link" href="spinoffs.html">Spin-offs Día +7</a>
        </nav>
        <div class="updated-badge" id="updatedAt">Cargando datos...</div>
      </div>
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
        <span class="kpi-label">Próximos (Pre-anuncios)</span>
        <strong class="kpi-value" id="kpiDraft">-</strong>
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
        <button class="tab" data-status="DRAFT">Próximos</button>
        <button class="tab" data-status="ALL">Todas</button>
        <button class="tab" data-status="CLOSED">Cerradas</button>
      </div>

      <div class="filters">
        <label class="checkbox-label">
          <input type="checkbox" id="onlyOddLot" checked />
          Solo prioridad Odd-Lot
        </label>
        <label class="checkbox-label">
          <input type="checkbox" id="hideSpecial" checked />
          Solo efectivo (ocultar NAV / Canjes)
        </label>
        <select id="yearFilter" aria-label="Filtrar por año">
          <option value="ALL">Todos los años</option>
        </select>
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
            <th class="sortable" data-sort="status">Estado <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="company_name">Acción / Empresa <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="ticker">Símbolo <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="exchange">Bolsa <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="start_date">Inicio <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="expiration_date">Fin / Cierre <span class="sort-icon">↕</span></th>
            <th>Precio de la Oferta</th>
            <th>Precio Actual / Cierre Final</th>
            <th class="sortable" data-sort="profit_99_max">Est. 99 acc. / % <span class="sort-icon">↕</span></th>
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

      <div class="chart-card" id="profitChartCard">
        <div class="chart-header">
          <span class="chart-title">Evolución mensual y beneficio acumulado (99 acc.)</span>
          <div class="chart-legend">
            <span class="legend-item"><span class="dot dot-pos"></span>Mes positivo</span>
            <span class="legend-item"><span class="dot dot-neg"></span>Mes negativo</span>
            <span class="legend-item"><span class="dot dot-line"></span>Acumulado</span>
          </div>
        </div>
        <div id="profitChart" class="chart-container"></div>
      </div>

      <div class="table-wrapper">
        <table id="summaryTable">
          <thead>
            <tr>
              <th>Mes / Año</th>
              <th>Operaciones</th>
              <th>Gan. / Perd.</th>
              <th>Símbolos</th>
              <th class="num">Capital (99 acc.)</th>
              <th class="num">Rentab. %</th>
              <th class="num">Beneficio (99 acc.)</th>
            </tr>
          </thead>
          <tbody id="summaryBody">
            <tr><td colspan="7" class="empty">Calculando resumen...</td></tr>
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
  max-width: 1320px;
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

.topbar-right {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.page-nav {
  display: inline-flex;
  flex-wrap: wrap;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 3px;
  gap: 4px;
}

.nav-link {
  color: var(--muted);
  text-decoration: none;
  font-size: 0.85rem;
  font-weight: 600;
  padding: 6px 12px;
  border-radius: 7px;
  transition: background 0.15s ease, color 0.15s ease;
}

.nav-link:hover {
  color: var(--text);
  background: rgba(56, 189, 248, 0.1);
}

.nav-link.active {
  background: var(--accent);
  color: #082f49;
}

.badge-beneficial {
  background: var(--green-bg);
  color: var(--green);
  border: 1px solid rgba(34, 197, 94, 0.35);
}

.badge-participant {
  background: var(--amber-bg);
  color: var(--amber);
  border: 1px solid rgba(245, 158, 11, 0.35);
}

.badge-unspecified {
  background: rgba(156, 163, 175, 0.14);
  color: var(--muted);
  border: 1px solid rgba(156, 163, 175, 0.3);
}

.badge-draft {
  background: rgba(245, 158, 11, 0.14);
  color: #fbbf24;
  border: 1px dashed rgba(245, 158, 11, 0.55);
}

.info-banner {
  background: rgba(56, 189, 248, 0.08);
  border: 1px solid rgba(56, 189, 248, 0.3);
  border-radius: 10px;
  padding: 10px 14px;
  margin-bottom: 16px;
  font-size: 0.84rem;
  color: var(--text);
}

.info-banner strong {
  color: var(--accent);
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
  gap: 10px;
  flex-wrap: wrap;
}

.checkbox-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 0.86rem;
  color: var(--text);
  cursor: pointer;
}

select, input[type="search"] {
  background: var(--surface);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 7px 11px;
  font-size: 0.88rem;
}

input[type="search"] {
  min-width: 220px;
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
  font-size: 0.88rem;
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
  font-size: 0.76rem;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  user-select: none;
}

th.sortable {
  cursor: pointer;
  transition: color 0.15s ease;
}

th.sortable:hover, th.sortable.sorted {
  color: var(--text);
}

.sort-icon {
  opacity: 0.45;
  margin-left: 3px;
  font-size: 0.72rem;
}

th.sortable.sorted .sort-icon {
  opacity: 1;
  color: var(--accent);
}

tbody tr:hover {
  background: rgba(56, 189, 248, 0.05);
}

.company-cell {
  white-space: normal;
  min-width: 220px;
  max-width: 360px;
}

.company-name {
  font-weight: 600;
  display: block;
}

.company-sub {
  font-size: 0.76rem;
  color: var(--muted);
}

.ticker-pill {
  display: inline-block;
  background: rgba(56, 189, 248, 0.14);
  color: var(--accent);
  font-weight: 700;
  padding: 3px 8px;
  border-radius: 6px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  text-decoration: none;
  transition: background 0.15s ease;
}

a.ticker-pill:hover {
  background: rgba(56, 189, 248, 0.28);
  text-decoration: underline;
}

.ticker-chip {
  display: inline-block;
  background: rgba(56, 189, 248, 0.12);
  color: var(--accent);
  border: 1px solid rgba(56, 189, 248, 0.25);
  border-radius: 5px;
  padding: 1px 6px;
  margin: 2px 4px 2px 0;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.76rem;
  font-weight: 600;
  cursor: pointer;
}

.ticker-chip:hover {
  background: rgba(56, 189, 248, 0.28);
}

.badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.72rem;
  font-weight: 700;
  vertical-align: middle;
}

.badge-open { background: var(--green-bg); color: var(--green); }
.badge-soon { background: var(--amber-bg); color: var(--amber); }
.badge-closed { background: var(--surface-alt); color: var(--muted); }
.badge-warn { background: var(--amber-bg); color: var(--amber); margin-left: 6px; }
.badge-ai { background: rgba(168, 85, 247, 0.18); color: #c084fc; margin-left: 6px; }
.badge-ai-good { background: var(--green-bg); color: var(--green); margin-left: 6px; }
.badge-ai-danger { background: var(--red-bg); color: var(--red); margin-left: 6px; }

tr.offer-row.has-detail td {
  border-bottom: none;
  padding-bottom: 6px;
}

tr.offer-detail-row:hover {
  background: transparent;
}

tr.offer-detail-row td {
  padding: 0 11px 11px;
  white-space: normal;
  border-bottom: 1px solid var(--border);
}

.ai-detail-card {
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid var(--border);
  border-left: 3px solid #a855f7;
  border-radius: 8px;
  overflow: hidden;
}

.ai-detail-card.ai-detail-good {
  border-left-color: var(--green);
}

.ai-detail-card.ai-detail-danger {
  background: rgba(239, 68, 68, 0.06);
  border-left-color: var(--red);
}

.ai-detail-toggle {
  width: 100%;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 7px 12px;
  background: transparent;
  border: none;
  color: var(--text);
  font-family: inherit;
  font-size: 0.8rem;
  text-align: left;
  cursor: pointer;
  transition: background 0.15s ease;
}

.ai-detail-toggle:hover {
  background: rgba(56, 189, 248, 0.08);
}

.ai-detail-toggle-main {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.ai-detail-chevron {
  color: var(--accent);
  font-size: 0.85rem;
  line-height: 1;
}

.ai-detail-title {
  color: var(--accent);
  font-weight: 600;
}

.ai-detail-hint {
  color: var(--muted);
  font-size: 0.76rem;
}

.ai-detail-action {
  color: var(--muted);
  font-size: 0.76rem;
  white-space: nowrap;
}

.ai-detail-body {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 14px;
  padding: 10px 12px 12px;
  border-top: 1px solid var(--border);
  font-size: 0.82rem;
  line-height: 1.5;
}

.ai-detail-body[hidden] {
  display: none;
}

.ai-detail-section-title {
  font-size: 0.76rem;
  font-weight: 700;
  color: var(--text);
  margin-bottom: 4px;
}

.ai-detail-section-title.risks {
  color: var(--amber);
}

.ai-detail-text {
  margin: 0;
  color: #e5e7eb;
}

.ai-detail-text.muted-text {
  color: #cbd5e1;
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
  padding: 32px 16px;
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

.chart-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px 16px;
  margin-bottom: 16px;
}

.chart-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.chart-title {
  font-size: 0.85rem;
  font-weight: 600;
  color: var(--text);
}

.chart-legend {
  display: flex;
  gap: 14px;
  font-size: 0.78rem;
  color: var(--muted);
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.dot {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 2px;
}

.dot-pos { background: var(--green); }
.dot-neg { background: var(--red); }
.dot-line { background: var(--accent); height: 3px; width: 12px; border-radius: 2px; }

.chart-container {
  width: 100%;
  overflow-x: auto;
}

.chart-container svg {
  display: block;
  width: 100%;
  height: auto;
}

.num {
  text-align: right;
}

.tickers-cell {
  white-space: normal;
  min-width: 150px;
}

tr.year-subtotal td {
  background: rgba(56, 189, 248, 0.08);
  font-weight: 700;
  border-top: 1px solid rgba(56, 189, 248, 0.25);
}

tfoot tr.grand-total td {
  background: var(--surface-alt);
  font-weight: 700;
  font-size: 0.93rem;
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
"""


_REVERSE_SPLITS_HTML = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>SEC Reverse Splits Round-Up Monitor</title>
  <link rel="stylesheet" href="styles.css?v=__CSS_HASH__" />
</head>
<body>
  <header class="topbar">
    <div class="container topbar-inner">
      <div>
        <h1>SEC Reverse Splits &mdash; Monitor Round-Up</h1>
        <p class="subtitle">Seguimiento automático de reverse splits con redondeo al alza a 1 acción entera (NYSE &amp; Nasdaq)</p>
      </div>
      <div class="topbar-right">
        <nav class="page-nav" aria-label="Secciones">
          <a class="nav-link" href="index.html">Tender Offers</a>
          <a class="nav-link active" href="reverse-splits.html">Reverse Splits</a>
          <a class="nav-link" href="cvr-mergers.html">OPAs + CVR</a>
          <a class="nav-link" href="insider-buys.html">Insiders 30d</a>
          <a class="nav-link" href="spinoffs.html">Spin-offs Día +7</a>
        </nav>
        <div class="updated-badge" id="updatedAt">Cargando datos...</div>
      </div>
    </div>
  </header>

  <main class="container">
    <section class="kpi-grid" id="kpiGrid">
      <article class="kpi-card highlight">
        <span class="kpi-label">Próximos / Activos (&ge; $5)</span>
        <strong class="kpi-value" id="kpiUpcoming">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Splits Ejecutados (con P&amp;L)</span>
        <strong class="kpi-value" id="kpiExecuted">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Beneficio Bruto (1 acc.)</span>
        <strong class="kpi-value" id="kpiGross">-</strong>
      </article>
      <article class="kpi-card">
        <span class="kpi-label">Neto Est. IBKR Tiered</span>
        <strong class="kpi-value" id="kpiNetIbkr">-</strong>
      </article>
    </section>

    <div class="info-banner">
      <strong>Nota operativa (IBKR):</strong> El neto estimado descuenta <code>$0.80</code> ida y vuelta (plan <em>Tiered</em>, sin <em>reorg fee</em>). Desactiva <em>Trading en Fracciones</em> en IBKR y revisa siempre el nivel de redondeo (<strong>Beneficial</strong> vs <strong>DTC/Participante</strong>) desplegando la cláusula exacta del <code>8-K</code>.
    </div>

    <section class="controls">
      <div class="tabs" role="tablist">
        <button class="tab active" data-status="UPCOMING">Próximos</button>
        <button class="tab" data-status="ALL">Todos</button>
        <button class="tab" data-status="EXECUTED">Ejecutados</button>
      </div>

      <div class="filters">
        <label class="checkbox-label">
          <input type="checkbox" id="onlyMinProfit" checked />
          Solo beneficio est. &ge; $5
        </label>
        <select id="roundingFilter" aria-label="Nivel de redondeo">
          <option value="ALL">Todo redondeo</option>
          <option value="BENEFICIAL">Beneficial Owner</option>
          <option value="PARTICIPANT">DTC / Participante</option>
          <option value="UNSPECIFIED">Sin especificar</option>
        </select>
        <select id="yearFilter" aria-label="Filtrar por año">
          <option value="ALL">Todos los años</option>
        </select>
        <select id="exchangeFilter" aria-label="Filtrar por bolsa">
          <option value="ALL">Todas las bolsas</option>
          <option value="NYSE">NYSE</option>
          <option value="Nasdaq">Nasdaq</option>
        </select>
        <input
          type="search"
          id="searchInput"
          placeholder="Buscar empresa o ticker (ej. ONCY, KRSA)..."
          autocomplete="off"
        />
      </div>
    </section>

    <section class="table-wrapper">
      <table id="splitsTable">
        <thead>
          <tr>
            <th class="sortable" data-sort="status">Estado <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="company_name">Acción / Empresa <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="ticker">Símbolo <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="exchange">Bolsa <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="filing_date">Fecha 8-K <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="split_date">Fecha Split <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="ratio_num">Ratio <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="rounding_level">Redondeo <span class="sort-icon">↕</span></th>
            <th class="sortable" data-sort="buy_price_1sh">Compra (1 acc.) <span class="sort-icon">↕</span></th>
            <th>Post-Split / Est.</th>
            <th class="sortable" data-sort="display_profit">Bruto / Neto IBKR <span class="sort-icon">↕</span></th>
            <th>SEC</th>
          </tr>
        </thead>
        <tbody id="splitsBody">
          <tr><td colspan="12" class="empty">Cargando reverse splits...</td></tr>
        </tbody>
      </table>
    </section>

    <section class="summary-section" id="monthlySummarySection">
      <div class="summary-header">
        <div>
          <h2>Resumen mensual de Reverse Splits ejecutados</h2>
          <p class="subtitle">Cálculo real (1 acción pre-split &rarr; 1 acción redondeada vendida al cierre del día del split)</p>
        </div>
        <div class="summary-controls">
          <div class="total-pill" id="summaryTotalPill">Neto IBKR: &mdash;</div>
        </div>
      </div>

      <div class="chart-card" id="profitChartCard">
        <div class="chart-header">
          <span class="chart-title">Evolución mensual y beneficio neto acumulado (IBKR Tiered)</span>
          <div class="chart-legend">
            <span class="legend-item"><span class="dot dot-pos"></span>Mes positivo</span>
            <span class="legend-item"><span class="dot dot-neg"></span>Mes negativo</span>
            <span class="legend-item"><span class="dot dot-line"></span>Acumulado</span>
          </div>
        </div>
        <div id="profitChart" class="chart-container"></div>
      </div>

      <div class="table-wrapper">
        <table id="summaryTable">
          <thead>
            <tr>
              <th>Mes / Año</th>
              <th>Splits</th>
              <th>Símbolos</th>
              <th class="num">Capital (1 acc.)</th>
              <th class="num">Bruto</th>
              <th class="num">Neto IBKR Tiered</th>
            </tr>
          </thead>
          <tbody id="summaryBody">
            <tr><td colspan="6" class="empty">Calculando resumen...</td></tr>
          </tbody>
          <tfoot id="summaryFoot"></tfoot>
        </table>
      </div>
    </section>
  </main>

  <footer class="footer container">
    <p>Fuente: SEC EDGAR (<code>8-K</code>) y Yahoo Finance. Verifica siempre la cláusula de fracciones en el 8-K y las condiciones de tu bróker antes de operar.</p>
  </footer>

  <script src="reverse-splits.js?v=__RS_JS_HASH__"></script>
</body>
</html>
"""

_REVERSE_SPLITS_JS = r"""let allEvents = [];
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
"""


def render_index_html() -> str:
    """Render index.html with content-hash cache busting for CSS and JS."""
    css_hash = hashlib.sha256(_STYLES_CSS.encode("utf-8")).hexdigest()[:8]
    js_hash = hashlib.sha256(_APP_JS.encode("utf-8")).hexdigest()[:8]
    return (
        _INDEX_HTML.replace("__CSS_HASH__", css_hash).replace("__JS_HASH__", js_hash)
    )


def render_reverse_splits_html() -> str:
    """Render reverse-splits.html with content-hash cache busting for CSS and JS."""
    css_hash = hashlib.sha256(_STYLES_CSS.encode("utf-8")).hexdigest()[:8]
    rs_js_hash = hashlib.sha256(_REVERSE_SPLITS_JS.encode("utf-8")).hexdigest()[:8]
    return (
        _REVERSE_SPLITS_HTML.replace("__CSS_HASH__", css_hash).replace(
            "__RS_JS_HASH__", rs_js_hash
        )
    )


def write_reverse_splits_site_assets(site_dir: Path = DEFAULT_SITE_DIR) -> Path:
    """Write shared CSS plus reverse-splits.html / reverse-splits.js, preserving reverse_splits.json."""
    data_dir = site_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    rs_json = data_dir / "reverse_splits.json"
    if not rs_json.is_file():
        rs_json.write_text(
            json.dumps(
                {
                    "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                    "ibkr_tiered_roundtrip_usd": 0.8,
                    "count": 0,
                    "upcoming_count": 0,
                    "executed_count": 0,
                    "events": [],
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    (site_dir / "styles.css").write_text(_STYLES_CSS, encoding="utf-8")
    (site_dir / "index.html").write_text(render_index_html(), encoding="utf-8")
    (site_dir / "reverse-splits.html").write_text(
        render_reverse_splits_html(), encoding="utf-8"
    )
    (site_dir / "reverse-splits.js").write_text(_REVERSE_SPLITS_JS, encoding="utf-8")
    write_special_situation_pages(site_dir, _STYLES_CSS)
    return site_dir


def build_static_site(
    summary_csv_path: Path,
    site_dir: Path = DEFAULT_SITE_DIR,
) -> Path:
    """Generate GitHub Pages site under site_dir, preserving ai_overrides.json & historical_archive.json."""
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

    archive_path = data_dir / "historical_archive.json"
    pre_path = data_dir / "preannouncements.json"
    payload = build_offers_payload(
        summary_csv_path,
        overrides_path=overrides_path,
        archive_path=archive_path if archive_path.is_file() else None,
        preannouncements_path=pre_path if pre_path.is_file() else None,
    )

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
    write_reverse_splits_site_assets(site_dir)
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
