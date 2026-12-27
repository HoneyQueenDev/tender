"""Automated extraction of tender offer terms, 99-share profit, and summary CSV."""

from __future__ import annotations

import csv
import html
import json
import logging
import re
import shutil
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from .efts import analyze_odd_lot_text
from .market import fetch_yahoo_prices, load_listed_securities, pick_primary_listing

logger = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}

_EXP_DATE_RE = re.compile(
    r"(?:expir(?:e|es|ed|ing|ation)|withdrawal\s+rights\s+expire).{0,100}?"
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(\d{1,2})\s*,\s*(20\d{2})\b",
    re.IGNORECASE,
)

_DUTCH_RE_1 = re.compile(
    r"not\s+(?:less|lower)\s+than\s+(?:US)?\$\s*([0-9]+(?:\.[0-9]+)?)"
    r"\s+(?:per\s+(?:share|ADS)\s+)?(?:nor|and)\s+(?:not\s+)?(?:greater|more|higher)\s+than\s+"
    r"(?:US)?\$\s*([0-9]+(?:\.[0-9]+)?)",
    re.IGNORECASE,
)
_DUTCH_RE_2 = re.compile(
    r"not\s+(?:greater|more|higher)\s+than\s+(?:US)?\$\s*([0-9]+(?:\.[0-9]+)?)"
    r"\s+(?:per\s+(?:share|ADS)\s+)?(?:nor|and)\s+(?:not\s+)?(?:less|lower)\s+than\s+"
    r"(?:US)?\$\s*([0-9]+(?:\.[0-9]+)?)",
    re.IGNORECASE,
)
_DUTCH_RANGE_RE = re.compile(
    r"price\s+range\s+(?:from|of)\s+(?:US)?\$\s*([0-9]+(?:\.[0-9]+)?)\s+(?:per\s+\w+\s+)?to\s+"
    r"(?:US)?\$\s*([0-9]+(?:\.[0-9]+)?)",
    re.IGNORECASE,
)
_FIXED_PRICE_RE = re.compile(
    r"(?:purchase\s+price|offer\s+price|price)\s+of\s+(?:US)?\$\s*([0-9]+(?:\.[0-9]+)?)"
    r"\s+per\s+(?:common\s+|ordinary\s+|class\s+[ab]\s+)?(?:share|ADS)",
    re.IGNORECASE,
)
_NAV_PCT_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+(?:the\s+)?(?:Fund.?s\s+|Company.?s\s+)?net\s+asset\s+value",
    re.IGNORECASE,
)
_FINAL_PRICE_RE = re.compile(
    r"(?:final\s+purchase\s+price\s+of|purchase\s+price\s+of|"
    r"accepted\s+(?:for\s+(?:purchase|payment)\s+)?(?:a\s+total\s+of\s+)?[0-9,.]+\s+"
    r"(?:shares|common\s+shares|ordinary\s+shares|adss?|units).{0,100}?(?:at\s+(?:a\s+)?(?:purchase\s+)?price\s+of|at)|"
    r"repurchased\s+at\s+(?:a\s+)?(?:purchase\s+)?price\s+of)\s+"
    r"(?:US|C)?\$\s*([0-9]+(?:\.[0-9]+)?)\s*(?:per\s+(?:share|common\s+share|ADS))?",
    re.IGNORECASE,
)


@dataclass
class OfferSummary:
    company_name: str
    ticker: str
    exchange: str
    cik: str
    status: str  # OPEN | CLOSED | UNKNOWN
    expiration_date: str
    days_remaining: int | None
    security_type: str
    offer_type: str
    offer_price_min: float | None
    offer_price_max: float | None
    final_repurchase_price: float | None
    odd_lot_priority: str
    market_price_current: float | None
    market_price_at_announcement: float | None
    capital_99_shares: float | None
    profit_99_min: float | None
    profit_99_max: float | None
    return_pct_min: float | None
    return_pct_max: float | None
    latest_filing_date: str
    latest_form: str
    first_sc_to_i_date: str
    filing_count: int
    alert_flags: str
    local_dir: str
    notes: str = ""


def _clean_html(raw: str) -> str:
    return _WS_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", raw))).strip()


def _resolve_filing_dir(local_dir_str: str, manifest_dir: Path) -> Path:
    p = Path(local_dir_str)
    if p.is_dir():
        return p
    candidate = manifest_dir / p.name
    if candidate.is_dir():
        return candidate
    # Try relative to project root / parent of manifest_dir
    for parent in [manifest_dir, manifest_dir.parent, manifest_dir.parent.parent]:
        rel = parent / p
        if rel.is_dir():
            return rel
    return p


def _read_filing_texts(filing_dir: Path, max_files: int = 4, max_chars: int = 30000) -> str:
    if not filing_dir.is_dir():
        return ""
    files = sorted(
        [f for f in filing_dir.iterdir() if f.suffix.lower() in {".htm", ".html", ".txt"}],
        key=lambda f: f.stat().st_size,
        reverse=True,
    )
    chunks: list[str] = []
    for f in files[:max_files]:
        try:
            chunks.append(_clean_html(f.read_text(encoding="utf-8", errors="ignore"))[:max_chars])
        except OSError:
            continue
    return " ".join(chunks)


def _extract_expiration_date(text: str) -> date | None:
    matches = list(_EXP_DATE_RE.finditer(text))
    if not matches:
        return None
    # Pick the latest date mentioned in expiration clauses (extensions update the date)
    parsed: list[date] = []
    for m in matches:
        month_num = _MONTHS.get(m.group(1).lower())
        day_num = int(m.group(2))
        year_num = int(m.group(3))
        if month_num:
            try:
                parsed.append(date(year_num, month_num, day_num))
            except ValueError:
                pass
    return max(parsed) if parsed else None


def _extract_offer_pricing(text: str) -> tuple[str, float | None, float | None]:
    """Return (offer_type, min_price, max_price)."""
    for regex in (_DUTCH_RE_1, _DUTCH_RE_2, _DUTCH_RANGE_RE):
        m = regex.search(text)
        if m:
            p1, p2 = float(m.group(1)), float(m.group(2))
            return ("Modified Dutch Auction", min(p1, p2), max(p1, p2))

    m_fixed = _FIXED_PRICE_RE.search(text)
    if m_fixed:
        p = float(m_fixed.group(1))
        return ("Fixed Price", p, p)

    m_nav = _NAV_PCT_RE.search(text)
    if m_nav:
        return (f"{m_nav.group(1)}% NAV", None, None)

    if "exchange offer" in text.lower() or "offer to exchange" in text.lower():
        return ("Exchange Offer", None, None)

    return ("Unknown", None, None)


def _extract_security_type(text: str) -> str:
    head = text[:2500].lower()
    if "offer to exchange" in head or "exchange offer" in head:
        return "Exchange Offer"
    if "preferred stock" in head or "preferred shares" in head:
        return "Preferred Stock"
    if "american depositary shares" in head or "adss" in head:
        return "ADSs"
    if "warrants" in head:
        return "Warrants"
    if "common stock" in head or "ordinary shares" in head or "common shares" in head:
        return "Common Stock"
    return "Other"


def _extract_odd_lot_priority(text: str, fallback_status: str) -> str:
    no_prio_re = re.compile(
        r"(?:no|not\s+have\s+any)\s+(?:special\s+)?pro\s*ration\s+provision\s+for\s+odd[\s\-]+lots?|"
        r"odd[\s\-]+lots?\s+tenders?.{0,60}?(?:still\s+)?subject\s+to\s+pro\s*ration",
        re.IGNORECASE,
    )
    if no_prio_re.search(text):
        return "NO_PRORATION_APPLIES"
    status, _ = analyze_odd_lot_text(text)
    if status == "priority_likely" or fallback_status == "priority_likely":
        return "YES"
    if status == "no_odd_lot_excluded":
        return "NO_PRORATION_APPLIES"
    if status == "mentioned" or fallback_status == "mentioned":
        return "MENTIONED"
    return "NOT_FOUND"


def _cluster_cik_campaigns(
    filings: list[dict[str, str]], gap_days: int = 75
) -> list[list[dict[str, str]]]:
    """Split a company's filings into distinct tender offer campaigns separated by > gap_days."""
    ordered = sorted(filings, key=lambda r: (r["date_filed"], r["accession_number"]))
    if not ordered:
        return []
    clusters: list[list[dict[str, str]]] = [[ordered[0]]]
    for row in ordered[1:]:
        try:
            prev_d = date.fromisoformat(clusters[-1][-1]["date_filed"])
            cur_d = date.fromisoformat(row["date_filed"])
            if (cur_d - prev_d).days > gap_days:
                clusters.append([row])
                continue
        except ValueError:
            pass
        clusters[-1].append(row)
    return clusters


def load_pruned_accessions(output_dir: Path) -> set[str]:
    """Load accession numbers whose files were already pruned after closing."""
    p = output_dir / "pruned_accessions.json"
    if not p.is_file():
        return set()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return {str(x) for x in raw if x}
    except Exception:
        pass
    return set()


def _load_closed_archive(output_dir: Path) -> dict[str, dict]:
    p = output_dir / "closed_archive.json"
    if not p.is_file():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return raw
    except Exception:
        pass
    return {}


def _dir_size_bytes(path: Path) -> int:
    if not path.is_dir():
        return 0
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def _cleanup_empty_parents(path: Path, stop_at: Path) -> None:
    cur = path
    stop_resolved = stop_at.resolve()
    while cur.resolve() != stop_resolved:
        try:
            cur.rmdir()
        except OSError:
            break
        cur = cur.parent


def prune_closed_filings(
    output_dir: Path,
    summaries: list[OfferSummary],
    manifest_path: Path,
) -> tuple[int, int]:
    """Archive CLOSED offer summaries and delete their raw downloaded filing folders.

    Returns (pruned_filing_folders, bytes_freed).
    """
    archive = _load_closed_archive(output_dir)
    pruned_accs = load_pruned_accessions(output_dir)

    manifest_rows: list[dict[str, str]] = []
    if manifest_path.is_file():
        with manifest_path.open("r", encoding="utf-8") as handle:
            manifest_rows = list(csv.DictReader(handle))

    pruned_folders = 0
    bytes_freed = 0

    for s in summaries:
        if s.status != "CLOSED":
            continue
        offer_key = f"{s.ticker}_{s.first_sc_to_i_date}" if s.ticker else f"{s.cik}_{s.first_sc_to_i_date}"
        archive[offer_key] = asdict(s)

        for row in manifest_rows:
            if row.get("cik", "").zfill(10) != s.cik:
                continue
            rdate = row.get("date_filed", "")
            if s.first_sc_to_i_date and s.latest_filing_date:
                if not (s.first_sc_to_i_date <= rdate <= s.latest_filing_date):
                    continue
            acc = row.get("accession_number", "").strip()
            if acc:
                pruned_accs.add(acc)
            fdir = _resolve_filing_dir(row.get("local_dir", ""), output_dir)
            if fdir.is_dir():
                bytes_freed += _dir_size_bytes(fdir)
                shutil.rmtree(fdir, ignore_errors=True)
                _cleanup_empty_parents(fdir.parent, output_dir)
                pruned_folders += 1

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "closed_archive.json").write_text(
        json.dumps(archive, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (output_dir / "pruned_accessions.json").write_text(
        json.dumps(sorted(pruned_accs), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return (pruned_folders, bytes_freed)


def analyze_manifest(
    manifest_path: Path,
    identity: str,
    listed_only: bool = True,
    allowed_exchanges: set[str] | None = None,
    fetch_prices: bool = True,
    today: date | None = None,
    min_year: int | None = None,
) -> list[OfferSummary]:
    """Analyze all downloaded filings in manifest.csv and return structured OfferSummary rows."""
    if not manifest_path.is_file():
        raise FileNotFoundError(f"No existe el manifiesto: {manifest_path}")

    ref_today = today or datetime.now(timezone.utc).date()
    manifest_dir = manifest_path.parent
    closed_archive = _load_closed_archive(manifest_dir)

    with manifest_path.open("r", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    cik_map = load_listed_securities(identity=identity)

    by_cik: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        by_cik.setdefault(row["cik"].zfill(10), []).append(row)

    summaries: list[OfferSummary] = []
    seen_offer_keys: set[str] = set()

    for cik, all_cik_filings in by_cik.items():
        listings = cik_map.get(cik, [])
        primary = pick_primary_listing(listings, allowed_exchanges=allowed_exchanges)
        if listed_only and primary is None:
            continue

        ticker = primary.ticker if primary else ""
        exchange = primary.exchange if primary else "Unlisted"

        for campaign in _cluster_cik_campaigns(all_cik_filings):
            filings = sorted(
                campaign, key=lambda r: (r["date_filed"], r["accession_number"]), reverse=True
            )
            newest = filings[0]
            oldest_initial = next(
                (
                    r
                    for r in reversed(filings)
                    if r["form_type"] in {"SC TO-I", "SC TO-T", "SC TO-C"}
                ),
                filings[-1],
            )
            offer_key = (
                f"{ticker}_{oldest_initial['date_filed']}"
                if ticker
                else f"{cik}_{oldest_initial['date_filed']}"
            )
            newest_dir = _resolve_filing_dir(newest["local_dir"], manifest_dir)
            initial_dir = _resolve_filing_dir(oldest_initial["local_dir"], manifest_dir)

            # If already pruned and archived as CLOSED, reuse archived summary
            if not newest_dir.is_dir() and not initial_dir.is_dir() and offer_key in closed_archive:
                archived = closed_archive[offer_key]
                summaries.append(OfferSummary(**archived))
                seen_offer_keys.add(offer_key)
                continue

            newest_text = _read_filing_texts(newest_dir)
            initial_text = (
                _read_filing_texts(initial_dir) if initial_dir != newest_dir else newest_text
            )
            combined_text = (newest_text + " " + initial_text).strip()

            sec_type = _extract_security_type(initial_text or newest_text)
            offer_type, p_min, p_max = _extract_offer_pricing(initial_text or newest_text)
            odd_lot_prio = _extract_odd_lot_priority(
                combined_text, newest.get("odd_lot_status", "")
            )

            exp_date = _extract_expiration_date(newest_text) or _extract_expiration_date(
                initial_text
            )
            exp_str = exp_date.isoformat() if exp_date else ""
            days_rem = (exp_date - ref_today).days if exp_date else None

            is_cash_common = (
                sec_type in {"Common Stock", "ADSs", "Other"}
                and offer_type in {"Modified Dutch Auction", "Fixed Price"}
            )

            if exp_date is not None:
                status = "OPEN" if exp_date >= ref_today else "CLOSED"
            elif "final results" in newest_text.lower():
                status = "CLOSED"
            else:
                status = "UNKNOWN"

            final_price: float | None = None
            if status != "OPEN" and is_cash_common:
                m_final = _FINAL_PRICE_RE.search(newest_text)
                if m_final:
                    val = float(m_final.group(1))
                    if p_min is None or (p_min * 0.6 <= val <= (p_max or p_min) * 1.5):
                        final_price = val
                if (
                    final_price is None
                    and offer_type == "Fixed Price"
                    and exp_date
                    and exp_date < ref_today
                ):
                    final_price = p_min
                if final_price is not None and status == "UNKNOWN":
                    status = "CLOSED"

            is_cad = bool(
                re.search(
                    r"(?:C\$|Canadian\s+dollars)", (initial_text or newest_text)[:4000], re.I
                )
            )

            mkt_ann: float | None = None
            mkt_cur: float | None = None
            notes_parts: list[str] = []
            if is_cad:
                notes_parts.append("Oferta en CAD (C$)")
            if fetch_prices and ticker:
                mkt_ann, mkt_cur = fetch_yahoo_prices(
                    ticker=ticker, target_date=oldest_initial["date_filed"]
                )

            cap_99: float | None = None
            prof_min: float | None = None
            prof_max: float | None = None
            ret_min: float | None = None
            ret_max: float | None = None

            if not is_cad and is_cash_common:
                if status == "OPEN" and mkt_cur and p_min is not None and p_max is not None:
                    cap_99 = round(99 * mkt_cur, 2)
                    prof_min = round(99 * (p_min - mkt_cur), 2)
                    prof_max = round(99 * (p_max - mkt_cur), 2)
                    ret_min = round(((p_min - mkt_cur) / mkt_cur) * 100, 2)
                    ret_max = round(((p_max - mkt_cur) / mkt_cur) * 100, 2)
                elif status == "CLOSED" and mkt_ann and final_price is not None:
                    # Guard against reverse-split distortion on historical Yahoo prices
                    if p_max and mkt_ann > p_max * 4:
                        notes_parts.append("Precio historico distorsionado (posible reverse split)")
                    else:
                        cap_99 = round(99 * mkt_ann, 2)
                        prof_min = round(99 * (final_price - mkt_ann), 2)
                        prof_max = prof_min
                        ret_min = round(((final_price - mkt_ann) / mkt_ann) * 100, 2)
                        ret_max = ret_min

            flags: list[str] = []
            if status == "OPEN":
                flags.append("OPEN")
                if days_rem is not None and 0 <= days_rem <= 5:
                    flags.append("EXPIRING_SOON")
                if prof_max is not None and prof_max > 0 and odd_lot_prio == "YES":
                    flags.append("POSITIVE_SPREAD")
            elif status == "CLOSED":
                flags.append("CLOSED")

            summaries.append(
                OfferSummary(
                    company_name=newest["company_name"],
                    ticker=ticker,
                    exchange=exchange,
                    cik=cik,
                    status=status,
                    expiration_date=exp_str,
                    days_remaining=days_rem,
                    security_type=sec_type,
                    offer_type=offer_type,
                    offer_price_min=p_min,
                    offer_price_max=p_max,
                    final_repurchase_price=final_price,
                    odd_lot_priority=odd_lot_prio,
                    market_price_current=mkt_cur,
                    market_price_at_announcement=mkt_ann,
                    capital_99_shares=cap_99,
                    profit_99_min=prof_min,
                    profit_99_max=prof_max,
                    return_pct_min=ret_min,
                    return_pct_max=ret_max,
                    latest_filing_date=newest["date_filed"],
                    latest_form=newest["form_type"],
                    first_sc_to_i_date=oldest_initial["date_filed"],
                    filing_count=len(filings),
                    alert_flags=",".join(flags),
                    local_dir=str(newest_dir),
                    notes="; ".join(notes_parts),
                )
            )
            seen_offer_keys.add(offer_key)

    # Include any archived closed offers within min_year not already in manifest
    for key, archived in closed_archive.items():
        if key in seen_offer_keys:
            continue
        if min_year is not None:
            fdate = str(archived.get("first_sc_to_i_date", ""))
            if len(fdate) >= 4 and fdate[:4].isdigit() and int(fdate[:4]) < min_year:
                continue
        summaries.append(OfferSummary(**archived))

    # Sort: OPEN first (soonest expiring first), then CLOSED newest first
    summaries.sort(
        key=lambda s: (
            0 if s.status == "OPEN" else (1 if s.status == "UNKNOWN" else 2),
            s.days_remaining if (s.status == "OPEN" and s.days_remaining is not None) else 9999,
            s.latest_filing_date,
        )
    )
    return summaries


def write_summary_csv(summaries: list[OfferSummary], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(OfferSummary.__dataclass_fields__.keys())
    with out_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for item in summaries:
            writer.writerow(asdict(item))


def write_alert_markdown(summaries: list[OfferSummary], out_path: Path, today: date | None = None) -> None:
    ref_today = today or datetime.now(timezone.utc).date()
    open_offers = [s for s in summaries if s.status == "OPEN" and s.odd_lot_priority == "YES"]
    expiring_soon = [
        s for s in open_offers if s.days_remaining is not None and 0 <= s.days_remaining <= 5
    ]

    lines = [
        f"# Alerta Tender Offers Odd-Lot ({ref_today.isoformat()})",
        "",
        f"- Total empresas analizadas: **{len(summaries)}**",
        f"- Ofertas **ABIERTAS** con prioridad *odd-lot*: **{len(open_offers)}**",
        f"- Próximas a vencer (<= 5 días): **{len(expiring_soon)}**",
        "",
    ]

    if expiring_soon:
        lines.append("## Próximas a vencer (¡revisar cutoff del bróker!)")
        for s in expiring_soon:
            lines.append(
                f"- **{s.ticker}** ({s.exchange}) — {s.company_name}: "
                f"expira **{s.expiration_date}** (en {s.days_remaining} días) | "
                f"Precio actual: ${s.market_price_current} | Oferta: ${s.offer_price_min}–${s.offer_price_max}"
            )
        lines.append("")

    if open_offers:
        lines.append("## Todas las ofertas abiertas con prioridad odd-lot")
        for s in open_offers:
            prof = (
                f"+${s.profit_99_min} a +${s.profit_99_max}"
                if s.profit_99_min is not None and s.profit_99_max is not None
                else "N/D"
            )
            lines.append(
                f"- **{s.ticker}** ({s.exchange}) — {s.company_name} | "
                f"Expira: {s.expiration_date} | Actual: ${s.market_price_current} | "
                f"Oferta: ${s.offer_price_min}–${s.offer_price_max} | "
                f"Ganancia 99 acc.: {prof}"
            )
        lines.append("")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")


def _offer_alert_key(s: OfferSummary) -> str:
    return f"{s.ticker}_{s.first_sc_to_i_date}" if s.ticker else f"{s.cik}_{s.first_sc_to_i_date}"


def _format_offer_price_short(s: OfferSummary) -> str:
    if s.offer_price_min is not None and s.offer_price_max is not None:
        if abs(s.offer_price_min - s.offer_price_max) < 1e-6:
            return f"${s.offer_price_min:.2f} (Fijo)"
        return f"${s.offer_price_min:.2f}–${s.offer_price_max:.2f}"
    return s.offer_type or "Por determinar"


def collect_alert_events(
    summaries: list[OfferSummary],
    state_path: Path | None = None,
) -> tuple[list[tuple[str, OfferSummary]], dict[str, dict[str, object]]]:
    """Identify open odd-lot offers worth alerting (NEW, EXTENDED, EXPIRING_SOON)."""
    prev_state: dict[str, dict[str, object]] = {}
    if state_path and state_path.is_file():
        try:
            loaded = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                prev_state = loaded
        except Exception:
            prev_state = {}

    open_offers = [s for s in summaries if s.status == "OPEN" and s.odd_lot_priority == "YES"]
    next_state: dict[str, dict[str, object]] = dict(prev_state)
    events: list[tuple[str, OfferSummary]] = []

    for s in open_offers:
        key = _offer_alert_key(s)
        exp = s.expiration_date or ""
        days = s.days_remaining
        prev = prev_state.get(key)

        if state_path is None:
            reason = "VENCE PRONTO" if (days is not None and 0 <= days <= 3) else "ACTIVA"
            events.append((reason, s))
            continue

        reason: str | None = None
        if prev is None:
            reason = "NUEVA"
        elif exp and str(prev.get("expiration_date") or "") != exp:
            reason = "EXTENDIDA"
        elif (
            days is not None
            and 0 <= days <= 3
            and str(prev.get("expiring_soon_sent_for") or "") != exp
        ):
            reason = "VENCE PRONTO"

        if reason:
            events.append((reason, s))

        next_state[key] = {
            "expiration_date": exp,
            "expiring_soon_sent_for": (
                exp
                if reason == "VENCE PRONTO"
                else (prev.get("expiring_soon_sent_for", "") if prev else "")
            ),
            "last_seen": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        }

    return events, next_state


def _save_alert_state(state_path: Path | None, state: dict[str, dict[str, object]]) -> None:
    if state_path is None:
        return
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def send_webhook_alert(
    webhook_url: str,
    summaries: list[OfferSummary],
    events: list[tuple[str, OfferSummary]] | None = None,
) -> int:
    """Send a concise JSON alert to a Discord/Slack-compatible webhook."""
    import urllib.error
    import urllib.request

    alert_items = events if events is not None else collect_alert_events(summaries)[0]
    if not alert_items:
        return 0

    lines = ["**SEC Odd-Lot Tender Offers — Alerta:**"]
    for reason, s in alert_items[:10]:
        prof = (
            f"+${s.profit_99_min:.0f} a +${s.profit_99_max:.0f} ({s.return_pct_min:.1f}%–{s.return_pct_max:.1f}%)"
            if s.profit_99_min is not None and s.profit_99_max is not None and s.return_pct_max is not None
            else "Revisar precio/folleto"
        )
        cur = f"${s.market_price_current:.2f}" if s.market_price_current is not None else "N/D"
        lines.append(
            f"• [{reason}] **{s.ticker}** ({s.exchange}) — Expira {s.expiration_date or 'N/D'} ({s.days_remaining}d) | "
            f"Actual {cur} vs Oferta {_format_offer_price_short(s)} | 99 acc: {prof}"
        )
    payload = json.dumps({"content": "\n".join(lines), "text": "\n".join(lines)}).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "sec-tender-offers/0.4"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Error enviando alerta al webhook (HTTP {exc.code})") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Error de red enviando alerta al webhook ({exc.reason})") from None
    return len(alert_items)


def send_telegram_alert(
    bot_token: str,
    chat_id: str,
    summaries: list[OfferSummary],
    events: list[tuple[str, OfferSummary]] | None = None,
) -> int:
    """Send an HTML-formatted alert via the Telegram Bot API."""
    import html as html_mod
    import urllib.error
    import urllib.request

    alert_items = events if events is not None else collect_alert_events(summaries)[0]
    if not alert_items:
        return 0

    lines = ["<b>SEC Odd-Lot Tender Offers</b>"]
    for reason, s in alert_items[:10]:
        ticker = html_mod.escape(s.ticker or s.cik)
        ex = html_mod.escape(s.exchange or "")
        offer_px = html_mod.escape(_format_offer_price_short(s))
        cur = f"${s.market_price_current:.2f}" if s.market_price_current is not None else "N/D"
        if s.profit_99_min is not None and s.profit_99_max is not None and s.return_pct_max is not None:
            prof = (
                f"+${s.profit_99_min:.0f} a +${s.profit_99_max:.0f} "
                f"({s.return_pct_min:.1f}%–{s.return_pct_max:.1f}%)"
            )
        else:
            prof = "Sin precio fijo / revisar"
        yf_url = f"https://finance.yahoo.com/quote/{s.ticker}" if s.ticker else ""
        ticker_link = f'<a href="{yf_url}">{ticker}</a>' if yf_url else ticker
        lines.append(
            f"\n<b>[{html_mod.escape(reason)}] {ticker_link}</b> ({ex})\n"
            f"• Oferta: {offer_px} | Actual: {cur}\n"
            f"• Expira: {html_mod.escape(s.expiration_date or 'N/D')} ({s.days_remaining}d)\n"
            f"• Est. 99 acc.: {html_mod.escape(prof)}"
        )

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = json.dumps(
        {
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "sec-tender-offers/0.4"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Error enviando alerta a Telegram (HTTP {exc.code})") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Error de red enviando alerta a Telegram ({exc.reason})") from None
    return len(alert_items)


def dispatch_alerts(
    summaries: list[OfferSummary],
    webhook_url: str | None = None,
    telegram_token: str | None = None,
    telegram_chat_id: str | None = None,
    state_path: Path | None = None,
) -> list[str]:
    """Send deduplicated alerts to configured channels (Discord/Slack webhook and/or Telegram)."""
    channels_sent: list[str] = []
    has_webhook = bool(webhook_url and webhook_url.strip())
    has_telegram = bool(
        telegram_token and telegram_token.strip() and telegram_chat_id and telegram_chat_id.strip()
    )
    if not has_webhook and not has_telegram:
        return channels_sent

    events, next_state = collect_alert_events(summaries, state_path=state_path)
    if not events:
        _save_alert_state(state_path, next_state)
        return channels_sent

    if has_webhook:
        send_webhook_alert(webhook_url.strip(), summaries, events=events)  # type: ignore[union-attr]
        channels_sent.append(f"webhook ({len(events)} ofertas)")
    if has_telegram:
        send_telegram_alert(
            telegram_token.strip(),  # type: ignore[union-attr]
            telegram_chat_id.strip(),  # type: ignore[union-attr]
            summaries,
            events=events,
        )
        channels_sent.append(f"telegram ({len(events)} ofertas)")

    _save_alert_state(state_path, next_state)
    return channels_sent
