"""Intraday monitoring: 8-K/SC TO-C pre-announcements, new odd-lot filings, and price-dip alerts."""

from __future__ import annotations

import csv
import html as html_mod
import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from .efts import (
    ODD_LOT_QUERY,
    PRE_ANNOUNCE_QUERY,
    SC_TO_C_PRE_ANNOUNCE_QUERY,
    search_efts_filings,
)
from .market import ListedSecurity, fetch_yahoo_prices

if TYPE_CHECKING:
    from .reverse_splits import ReverseSplitAlert
    from .special_situations import SpecialSituationAlert

logger = logging.getLogger(__name__)

INTRADAY_ODD_LOT_FORMS: tuple[str, ...] = ("SC TO-I", "SC TO-I/A", "SC TO-T", "SC TO-T/A")


@dataclass(frozen=True)
class FilingAlert:
    """Lightweight intraday alert for a new SEC filing or pre-announcement."""

    category: str  # "PRE_ANNOUNCE" or "NEW_FILING"
    accession_number: str
    form: str
    filing_date: str
    cik: str
    ticker: str
    exchange: str
    company_name: str
    edgar_url: str


@dataclass(frozen=True)
class PriceOpportunity:
    """Alert when an open odd-lot offer trades below its minimum offer price."""

    offer_key: str
    ticker: str
    exchange: str
    company_name: str
    expiration_date: str
    days_remaining: int | None
    offer_price_min: float
    offer_price_max: float
    live_price: float
    capital_99: float
    floor_profit_99: float
    floor_return_pct: float
    max_profit_99: float
    max_return_pct: float
    reason: str
    sec_url: str


def build_filing_index_url(cik: str, accession_number: str) -> str:
    """Build direct SEC EDGAR filing index URL from CIK and accession number."""
    cik_int = str(int(cik)) if cik.isdigit() else cik
    adsh_nodash = accession_number.replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{adsh_nodash}/{accession_number}-index.htm"


def load_intraday_state(state_path: Path | None) -> dict[str, object]:
    default: dict[str, object] = {
        "seen_preannouncements": [],
        "seen_filings": [],
        "seen_reverse_splits": [],
        "seen_special_situations": [],
        "price_alerts": {},
    }
    if state_path is None or not state_path.is_file():
        return default
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {
                "seen_preannouncements": list(raw.get("seen_preannouncements") or []),
                "seen_filings": list(raw.get("seen_filings") or []),
                "seen_reverse_splits": list(raw.get("seen_reverse_splits") or []),
                "seen_special_situations": list(raw.get("seen_special_situations") or []),
                "price_alerts": dict(raw.get("price_alerts") or {}),
            }
    except Exception:
        pass
    return default


def save_intraday_state(state_path: Path | None, state: dict[str, object]) -> None:
    if state_path is None:
        return
    # Keep bounded history of seen accessions to avoid unbounded growth
    trimmed = {
        "seen_preannouncements": list(state.get("seen_preannouncements") or [])[-1000:],
        "seen_filings": list(state.get("seen_filings") or [])[-1000:],
        "seen_reverse_splits": list(state.get("seen_reverse_splits") or [])[-1000:],
        "seen_special_situations": list(state.get("seen_special_situations") or [])[-1000:],
        "price_alerts": dict(state.get("price_alerts") or {}),
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
    }
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(trimmed, indent=2, ensure_ascii=False), encoding="utf-8")


def _load_manifest_accessions(manifest_path: Path | None) -> set[str]:
    if manifest_path is None or not manifest_path.is_file():
        return set()
    accs: set[str] = set()
    try:
        with manifest_path.open("r", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                acc = (row.get("accession_number") or "").strip()
                if acc:
                    accs.add(acc)
    except Exception:
        pass
    return accs


def _match_listing(ciks: tuple[str, ...], listed_by_cik: dict[str, ListedSecurity]) -> ListedSecurity | None:
    for cik in ciks:
        if cik in listed_by_cik:
            return listed_by_cik[cik]
    return None


def scan_preannouncements(
    identity: str,
    listed_by_cik: dict[str, ListedSecurity],
    days: int = 3,
    seen_accessions: set[str] | None = None,
    today: date | None = None,
) -> tuple[list[FilingAlert], set[str]]:
    """Query SEC EFTS for 8-K (strict query) and SC TO-C (all stock tender offers) on listed companies."""
    end_d = today or datetime.now(timezone.utc).date()
    start_d = end_d - timedelta(days=max(1, days))
    seen = set(seen_accessions or set())
    hits_8k = search_efts_filings(
        identity=identity,
        query=PRE_ANNOUNCE_QUERY,
        forms=("8-K",),
        start_date=start_d,
        end_date=end_d,
    )
    hits_toc = search_efts_filings(
        identity=identity,
        query=SC_TO_C_PRE_ANNOUNCE_QUERY,
        forms=("SC TO-C",),
        start_date=start_d,
        end_date=end_d,
    )
    hits = {**hits_8k, **hits_toc}

    alerts: list[FilingAlert] = []
    for adsh, hit in sorted(hits.items(), key=lambda kv: kv[1].filing_date, reverse=True):
        listing = _match_listing(hit.ciks, listed_by_cik)
        if listing is None:
            continue
        if adsh in seen:
            continue
        seen.add(adsh)
        alerts.append(
            FilingAlert(
                category="PRE_ANNOUNCE",
                accession_number=adsh,
                form=hit.form,
                filing_date=hit.filing_date,
                cik=listing.cik,
                ticker=listing.ticker,
                exchange=listing.exchange,
                company_name=hit.company_name or listing.name,
                edgar_url=build_filing_index_url(listing.cik, adsh),
            )
        )
    return alerts, seen


def scan_new_intraday_filings(
    identity: str,
    listed_by_cik: dict[str, ListedSecurity],
    days: int = 2,
    seen_accessions: set[str] | None = None,
    manifest_path: Path | None = None,
    today: date | None = None,
) -> tuple[list[FilingAlert], set[str]]:
    """Query SEC EFTS for brand-new odd-lot SC TO-I / SC TO-T filings not yet downloaded."""
    end_d = today or datetime.now(timezone.utc).date()
    start_d = end_d - timedelta(days=max(1, days))
    seen = set(seen_accessions or set())
    known_in_manifest = _load_manifest_accessions(manifest_path)

    hits = search_efts_filings(
        identity=identity,
        query=ODD_LOT_QUERY,
        forms=INTRADAY_ODD_LOT_FORMS,
        start_date=start_d,
        end_date=end_d,
    )

    alerts: list[FilingAlert] = []
    for adsh, hit in sorted(hits.items(), key=lambda kv: kv[1].filing_date, reverse=True):
        listing = _match_listing(hit.ciks, listed_by_cik)
        if listing is None:
            continue
        if adsh in seen or adsh in known_in_manifest:
            seen.add(adsh)
            continue
        seen.add(adsh)
        alerts.append(
            FilingAlert(
                category="NEW_FILING",
                accession_number=adsh,
                form=hit.form,
                filing_date=hit.filing_date,
                cik=listing.cik,
                ticker=listing.ticker,
                exchange=listing.exchange,
                company_name=hit.company_name or listing.name,
                edgar_url=build_filing_index_url(listing.cik, adsh),
            )
        )
    return alerts, seen


def _load_open_offers(
    summary_csv_path: Path | None,
    offers_json_path: Path | None,
    overrides_path: Path | None = None,
) -> list[dict[str, object]]:
    """Load OPEN odd-lot cash offers from ofertas_resumen.csv (or fallback offers.json)."""
    overrides: dict[str, dict[str, object]] = {}
    if overrides_path and overrides_path.is_file():
        try:
            raw_ov = json.loads(overrides_path.read_text(encoding="utf-8"))
            if isinstance(raw_ov, dict):
                overrides = {
                    str(k): v for k, v in raw_ov.items() if isinstance(v, dict) and not str(k).startswith("_")
                }
        except Exception:
            pass

    rows: list[dict[str, object]] = []
    if summary_csv_path and summary_csv_path.is_file():
        with summary_csv_path.open("r", encoding="utf-8") as handle:
            for r in csv.DictReader(handle):
                ticker = (r.get("ticker") or "").strip()
                start_date = (r.get("first_sc_to_i_date") or "").strip()
                cik = (r.get("cik") or "").strip().zfill(10)
                offer_key = f"{ticker}_{start_date}" if ticker else f"{cik}_{start_date}"
                p_min_s = (r.get("offer_price_min") or "").strip()
                p_max_s = (r.get("offer_price_max") or "").strip()
                days_s = (r.get("days_remaining") or "").strip()
                rows.append(
                    {
                        "offer_key": offer_key,
                        "company_name": (r.get("company_name") or "").strip(),
                        "ticker": ticker,
                        "exchange": (r.get("exchange") or "").strip(),
                        "cik": cik,
                        "status": (r.get("status") or "").strip(),
                        "odd_lot_priority": (r.get("odd_lot_priority") or "").strip(),
                        "expiration_date": (r.get("expiration_date") or "").strip(),
                        "days_remaining": int(float(days_s)) if days_s else None,
                        "offer_price_min": float(p_min_s) if p_min_s else None,
                        "offer_price_max": float(p_max_s) if p_max_s else None,
                        "sec_url": (
                            f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany"
                            f"&CIK={cik}&type=SC+TO&dateb=&owner=include&count=40"
                        ),
                    }
                )
    elif offers_json_path and offers_json_path.is_file():
        try:
            payload = json.loads(offers_json_path.read_text(encoding="utf-8"))
            rows = list(payload.get("offers") or [])
        except Exception:
            rows = []

    open_cash: list[dict[str, object]] = []
    for item in rows:
        if item.get("status") != "OPEN" or item.get("odd_lot_priority") != "YES":
            continue
        p_min = item.get("offer_price_min")
        p_max = item.get("offer_price_max")
        ticker = str(item.get("ticker") or "").strip()
        if not ticker or p_min is None or p_max is None:
            continue
        ov = overrides.get(str(item.get("offer_key") or ""))
        if ov and "descart" in str(ov.get("ai_rating") or "").lower():
            continue
        open_cash.append(item)
    return open_cash


def check_open_price_opportunities(
    summary_csv_path: Path | None = None,
    offers_json_path: Path | None = None,
    overrides_path: Path | None = None,
    price_state: dict[str, dict[str, object]] | None = None,
    min_floor_pct: float = 1.0,
    dip_step_pct: float = 3.0,
    price_fetcher: Callable[[str, str | None], tuple[float | None, float | None]] = fetch_yahoo_prices,
) -> tuple[list[PriceOpportunity], dict[str, dict[str, object]]]:
    """Check live prices of OPEN odd-lot offers and flag opportunities trading below the offer floor."""
    next_state: dict[str, dict[str, object]] = {
        str(k): dict(v) for k, v in (price_state or {}).items() if isinstance(v, dict)
    }
    open_offers = _load_open_offers(summary_csv_path, offers_json_path, overrides_path=overrides_path)
    opportunities: list[PriceOpportunity] = []

    for item in open_offers:
        offer_key = str(item["offer_key"])
        ticker = str(item["ticker"])
        p_min = float(item["offer_price_min"])  # type: ignore[arg-type]
        p_max = float(item["offer_price_max"])  # type: ignore[arg-type]

        _, live_price = price_fetcher(ticker, None)
        if live_price is None or live_price <= 0:
            continue

        prev = next_state.get(offer_key, {})
        floor_return_pct = ((p_min - live_price) / live_price) * 100.0
        max_return_pct = ((p_max - live_price) / live_price) * 100.0

        if live_price >= p_min or floor_return_pct < min_floor_pct:
            # Price recovered above floor (or margin < threshold): reset so future dips re-alert
            next_state[offer_key] = {
                "below_floor": False,
                "last_price": live_price,
                "last_alerted_price": None,
            }
            continue

        was_below = bool(prev.get("below_floor"))
        last_alerted = prev.get("last_alerted_price")
        reason: str | None = None
        if not was_below or last_alerted is None:
            reason = "DEBAJO DEL SUELO"
        else:
            last_px = float(last_alerted)  # type: ignore[arg-type]
            if live_price <= last_px * (1.0 - dip_step_pct / 100.0):
                reason = f"NUEVA CAIDA (-{((last_px - live_price) / last_px) * 100:.1f}%)"

        if reason:
            cap_99 = round(live_price * 99, 2)
            floor_prof = round((p_min - live_price) * 99, 2)
            max_prof = round((p_max - live_price) * 99, 2)
            opportunities.append(
                PriceOpportunity(
                    offer_key=offer_key,
                    ticker=ticker,
                    exchange=str(item.get("exchange") or ""),
                    company_name=str(item.get("company_name") or ""),
                    expiration_date=str(item.get("expiration_date") or ""),
                    days_remaining=item.get("days_remaining"),  # type: ignore[arg-type]
                    offer_price_min=p_min,
                    offer_price_max=p_max,
                    live_price=live_price,
                    capital_99=cap_99,
                    floor_profit_99=floor_prof,
                    floor_return_pct=round(floor_return_pct, 2),
                    max_profit_99=max_prof,
                    max_return_pct=round(max_return_pct, 2),
                    reason=reason,
                    sec_url=str(item.get("sec_url") or ""),
                )
            )
            next_state[offer_key] = {
                "below_floor": True,
                "last_price": live_price,
                "last_alerted_price": live_price,
                "alerted_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            }
        else:
            next_state[offer_key] = {
                **prev,
                "below_floor": True,
                "last_price": live_price,
            }

    return opportunities, next_state


def _format_intraday_markdown(
    new_filings: list[FilingAlert],
    preannouncements: list[FilingAlert],
    opportunities: list[PriceOpportunity],
    reverse_splits: list[ReverseSplitAlert] | None = None,
    special_situations: list[SpecialSituationAlert] | None = None,
) -> str:
    lines = ["**SEC Monitor — Radar Intradía**"]
    if new_filings:
        lines.append("\n**🚨 Nuevos filings Odd-Lot:**")
        for f in new_filings[:8]:
            lines.append(
                f"• **{f.ticker}** ({f.exchange}) — `{f.form}` ({f.filing_date}) | {f.company_name} | {f.edgar_url}"
            )
    if preannouncements:
        lines.append("\n**📣 Pre-anuncios (8-K / SC TO-C):**")
        for p in preannouncements[:8]:
            lines.append(
                f"• **{p.ticker}** ({p.exchange}) — `{p.form}` ({p.filing_date}) | {p.company_name} | {p.edgar_url}"
            )
    if opportunities:
        lines.append("\n**📉 Oportunidades de precio (debajo del suelo):**")
        for o in opportunities[:8]:
            lines.append(
                f"• [{o.reason}] **{o.ticker}** ({o.exchange}) — Actual **${o.live_price:.2f}** "
                f"vs Oferta ${o.offer_price_min:.2f}–${o.offer_price_max:.2f} | "
                f"99 acc: +${o.floor_profit_99:.2f} ({o.floor_return_pct:+.1f}%) a "
                f"+${o.max_profit_99:.2f} ({o.max_return_pct:+.1f}%) | Cap: ${o.capital_99:,.0f} | "
                f"Expira {o.expiration_date}"
            )
    if reverse_splits:
        lines.append("\n**🔁 Reverse Splits Round-Up (1 acción):**")
        for rs in reverse_splits[:8]:
            live_s = f"${rs.live_price:.4f}" if rs.live_price is not None else "N/D"
            post_s = f"${rs.est_post_price:.2f}" if rs.est_post_price is not None else "N/D"
            gross_s = f"+${rs.est_profit_gross:.2f}" if rs.est_profit_gross is not None else "N/D"
            net_s = f"+${rs.est_profit_ibkr:.2f}" if rs.est_profit_ibkr is not None else "N/D"
            lines.append(
                f"• **{rs.ticker}** ({rs.exchange}) — Ratio `{rs.ratio_display or 'N/D'}` | "
                f"Efectivo: {rs.effective_date or 'Por confirmar'} | Redondeo: `{rs.rounding_level}` | "
                f"1 acc {live_s} → {post_s} | Est. {gross_s} bruto / **{net_s} IBKR** | {rs.edgar_url}"
            )
    if special_situations:
        lines.append("\n**⚡ Situaciones Especiales (OPAs CVR / Insiders 30d / Spin-offs):**")
        for ss in special_situations[:8]:
            lines.append(
                f"• **{ss.ticker}** ({ss.exchange}) — {ss.headline} | {ss.detail} | {ss.edgar_url}"
            )
    return "\n".join(lines)


def _format_intraday_telegram_html(
    new_filings: list[FilingAlert],
    preannouncements: list[FilingAlert],
    opportunities: list[PriceOpportunity],
    reverse_splits: list[ReverseSplitAlert] | None = None,
    special_situations: list[SpecialSituationAlert] | None = None,
) -> str:
    lines = ["<b>SEC Monitor — Radar Intradía</b>"]
    if new_filings:
        lines.append("\n<b>🚨 Nuevos filings Odd-Lot</b>")
        for f in new_filings[:8]:
            yf = f"https://finance.yahoo.com/quote/{f.ticker}"
            lines.append(
                f'• <a href="{yf}"><b>{html_mod.escape(f.ticker)}</b></a> ({html_mod.escape(f.exchange)}) '
                f"— <code>{html_mod.escape(f.form)}</code> ({html_mod.escape(f.filing_date)})\n"
                f'  {html_mod.escape(f.company_name)} · <a href="{html_mod.escape(f.edgar_url)}">Ver SEC ↗</a>'
            )
    if preannouncements:
        lines.append("\n<b>📣 Pre-anuncios (8-K / SC TO-C)</b>")
        for p in preannouncements[:8]:
            yf = f"https://finance.yahoo.com/quote/{p.ticker}"
            lines.append(
                f'• <a href="{yf}"><b>{html_mod.escape(p.ticker)}</b></a> ({html_mod.escape(p.exchange)}) '
                f"— <code>{html_mod.escape(p.form)}</code> ({html_mod.escape(p.filing_date)})\n"
                f'  {html_mod.escape(p.company_name)} · <a href="{html_mod.escape(p.edgar_url)}">Ver SEC ↗</a>'
            )
    if opportunities:
        lines.append("\n<b>📉 Oportunidad de precio (debajo del suelo)</b>")
        for o in opportunities[:8]:
            yf = f"https://finance.yahoo.com/quote/{o.ticker}"
            lines.append(
                f'• <b>[{html_mod.escape(o.reason)}]</b> <a href="{yf}"><b>{html_mod.escape(o.ticker)}</b></a> '
                f"({html_mod.escape(o.exchange)})\n"
                f"  Actual: <b>${o.live_price:.2f}</b> vs Oferta ${o.offer_price_min:.2f}–${o.offer_price_max:.2f}\n"
                f"  99 acc.: <b>+${o.floor_profit_99:.2f} ({o.floor_return_pct:+.1f}%)</b> a "
                f"+${o.max_profit_99:.2f} ({o.max_return_pct:+.1f}%) · Cap: ${o.capital_99:,.0f}\n"
                f"  Expira: {html_mod.escape(o.expiration_date or 'N/D')}"
            )
    if reverse_splits:
        lines.append("\n<b>🔁 Reverse Split Round-Up (1 acción)</b>")
        for rs in reverse_splits[:8]:
            yf = f"https://finance.yahoo.com/quote/{rs.ticker}"
            live_s = f"${rs.live_price:.4f}" if rs.live_price is not None else "N/D"
            post_s = f"${rs.est_post_price:.2f}" if rs.est_post_price is not None else "N/D"
            gross_s = f"+${rs.est_profit_gross:.2f}" if rs.est_profit_gross is not None else "N/D"
            net_s = f"+${rs.est_profit_ibkr:.2f}" if rs.est_profit_ibkr is not None else "N/D"
            lvl_label = {
                "BENEFICIAL": "Beneficial Owner",
                "PARTICIPANT": "DTC / Participante",
            }.get(rs.rounding_level, "Sin especificar")
            lines.append(
                f'• <a href="{yf}"><b>{html_mod.escape(rs.ticker)}</b></a> ({html_mod.escape(rs.exchange)}) '
                f"— Ratio <code>{html_mod.escape(rs.ratio_display or 'N/D')}</code> · "
                f"Redondeo: <b>{html_mod.escape(lvl_label)}</b>\n"
                f"  1 acc: {live_s} → {post_s} · Est. <b>{net_s} neto IBKR</b> ({gross_s} bruto)\n"
                f"  Efectivo: {html_mod.escape(rs.effective_date or 'Por confirmar')} · "
                f'<a href="{html_mod.escape(rs.edgar_url)}">Ver 8-K ↗</a>'
            )
    if special_situations:
        lines.append("\n<b>⚡ Situaciones Especiales (CVR / Insiders / Spin-offs)</b>")
        for ss in special_situations[:8]:
            yf = f"https://finance.yahoo.com/quote/{ss.ticker}"
            lines.append(
                f'• <a href="{yf}"><b>{html_mod.escape(ss.ticker)}</b></a> ({html_mod.escape(ss.exchange)}) '
                f"— <b>{html_mod.escape(ss.headline)}</b>\n"
                f'  {html_mod.escape(ss.detail)} · <a href="{html_mod.escape(ss.edgar_url)}">Ver SEC ↗</a>'
            )
    return "\n".join(lines)


def dispatch_intraday_alerts(
    new_filings: list[FilingAlert],
    preannouncements: list[FilingAlert],
    opportunities: list[PriceOpportunity],
    reverse_splits: list[ReverseSplitAlert] | None = None,
    special_situations: list[SpecialSituationAlert] | None = None,
    webhook_url: str | None = None,
    telegram_token: str | None = None,
    telegram_chat_id: str | None = None,
) -> list[str]:
    """Send intraday alerts to Discord/Slack webhook and/or Telegram without leaking secrets on errors."""
    rs_list = list(reverse_splits or [])
    ss_list = list(special_situations or [])
    if not (new_filings or preannouncements or opportunities or rs_list or ss_list):
        return []

    sent: list[str] = []
    if webhook_url and webhook_url.strip():
        msg = _format_intraday_markdown(new_filings, preannouncements, opportunities, rs_list, ss_list)
        payload = json.dumps({"content": msg, "text": msg}).encode("utf-8")
        req = urllib.request.Request(
            webhook_url.strip(),
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "sec-tender-offers/0.4"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                resp.read()
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Error enviando alerta intradia al webhook (HTTP {exc.code})") from None
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Error de red enviando alerta intradia al webhook ({exc.reason})") from None
        sent.append("webhook")

    if telegram_token and telegram_token.strip() and telegram_chat_id and telegram_chat_id.strip():
        html_msg = _format_intraday_telegram_html(new_filings, preannouncements, opportunities, rs_list, ss_list)
        url = f"https://api.telegram.org/bot{telegram_token.strip()}/sendMessage"
        payload = json.dumps(
            {
                "chat_id": telegram_chat_id.strip(),
                "text": html_msg,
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
            raise RuntimeError(f"Error enviando alerta intradia a Telegram (HTTP {exc.code})") from None
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Error de red enviando alerta intradia a Telegram ({exc.reason})") from None
        sent.append("telegram")

    return sent
