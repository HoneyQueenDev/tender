"""Scanners and P&L trackers for 3 additional SEC Special Situations strategies:
1. CVR Merger Arbitrage (OPAs en efectivo + CVR gratis: SC TO-T / DEFM14A + 8-K milestone payouts)
2. Tactical CEO/CFO Open-Market Purchases (Form 4 -> strict 30-day window)
3. Tactical Spin-offs after ETF forced selling (8-K -> entry Day +7, exit +90 days)
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import gzip
import html as html_mod
import json
import logging
import re
import time
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .efts import search_efts_filings
from .intraday import build_filing_index_url
from .market import ListedSecurity

logger = logging.getLogger(__name__)

# Flat queries only — SEC EFTS breaks on nested `AND (...)` boolean groups.
CVR_OPA_QUERY = '"contingent value right" "per share" "in cash"'
CVR_MILESTONE_ACHIEVED_QUERY = '"contingent value right" "milestone" "achieved"'

INSIDER_CFO_QUERY = '"Chief Financial Officer" "open market purchase"'
INSIDER_CEO_QUERY = '"Chief Executive Officer" "purchased" "open market"'
INSIDER_BUY_QUERIES: tuple[str, ...] = (INSIDER_CFO_QUERY, INSIDER_CEO_QUERY)

SPINOFF_QUERY = '"completed the spin-off" OR "spin-off distribution"'

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_CASH_CVR_RE = re.compile(
    r"\$(\d+(?:\.\d{1,4})?)\s+(?:per\s+(?:share|Share|ADS)\s+)?in\s+cash"
    r"[^.]{0,180}?(?:plus|and|\+)\s+[^.]{0,120}?(?:contingent\s+value\s+right|CVR)",
    re.IGNORECASE,
)
_CASH_FALLBACK_RE = re.compile(
    r"\$(\d+(?:\.\d{1,4})?)\s+per\s+(?:share|Share)\s+in\s+cash",
    re.IGNORECASE,
)
_CVR_VALUE_RE = re.compile(
    r"(?:contingent\s+value\s+right|CVR)[^.]{0,160}?(?:up\s+to\s+|of\s+|worth\s+|receive\s+)\$(\d+(?:\.\d{1,4})?)"
    r"\s+(?:per\s+(?:CVR|share|Share)|in\s+cash)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SpecialSituationAlert:
    """Unified intraday alert for CVR OPAs, CEO/CFO Form 4 buys, and Spin-offs."""

    strategy: str  # "CVR_OPA", "INSIDER_30D", "SPINOFF_D7"
    event_key: str
    accession_number: str
    filing_date: str
    ticker: str
    exchange: str
    company_name: str
    headline: str
    detail: str
    edgar_url: str


def _http_get_text(url: str, headers: dict[str, str], timeout: float = 15.0) -> str:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip":
            data = gzip.decompress(data)
        return data.decode("utf-8", errors="replace")


def _clean_html(raw_html: str) -> str:
    return _WHITESPACE_RE.sub(" ", html_mod.unescape(_HTML_TAG_RE.sub(" ", raw_html))).strip()


def _iter_date_chunks(
    start_date: dt.date, end_date: dt.date, chunk_days: int = 180
) -> list[tuple[dt.date, dt.date]]:
    chunks: list[tuple[dt.date, dt.date]] = []
    cur = start_date
    while cur <= end_date:
        nxt = min(end_date, cur + dt.timedelta(days=chunk_days))
        chunks.append((cur, nxt))
        cur = nxt + dt.timedelta(days=1)
    return chunks


def fetch_yahoo_5y_series(ticker: str) -> tuple[list[tuple[dt.date, float]], float | None]:
    """Return (daily_closes_5y, regular_market_price) from Yahoo Finance."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range=5y&interval=1d"
    try:
        raw = _http_get_text(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12.0)
        data = json.loads(raw)
        res = (data.get("chart", {}).get("result") or [None])[0]
        if not res:
            return [], None
        meta = res.get("meta") or {}
        cur = meta.get("regularMarketPrice")
        live_px = round(float(cur), 4) if cur is not None else None
        ts = res.get("timestamp") or []
        quote = (res.get("indicators", {}).get("quote") or [{}])[0]
        closes = quote.get("close") or []
        series = [
            (dt.datetime.fromtimestamp(t, tz=dt.timezone.utc).date(), round(float(c), 4))
            for t, c in zip(ts, closes)
            if c is not None and float(c) > 0
        ]
        return series, live_px
    except Exception:
        return [], None


def prefetch_yahoo_map(
    tickers: set[str], max_workers: int = 8
) -> dict[str, tuple[list[tuple[dt.date, float]], float | None]]:
    clean = sorted({t for t in tickers if t})
    if not clean:
        return {}
    out: dict[str, tuple[list[tuple[dt.date, float]], float | None]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        for tk, res in zip(clean, pool.map(fetch_yahoo_5y_series, clean)):
            out[tk] = res
    return out


def _price_on_or_after(
    series: list[tuple[dt.date, float]], target: dt.date, max_lag_days: int = 6
) -> tuple[dt.date, float] | None:
    for d, c in series:
        if target <= d <= target + dt.timedelta(days=max_lag_days):
            return (d, c)
    return None


def _spy_return_between(
    spy_series: list[tuple[dt.date, float]], d1: dt.date, d2: dt.date
) -> float:
    p1 = _price_on_or_after(spy_series, d1, max_lag_days=6)
    p2 = _price_on_or_after(spy_series, d2, max_lag_days=6)
    if not p1 or not p2 or p1[1] <= 0:
        return 0.0
    return (p2[1] - p1[1]) / p1[1] * 100.0


# =============================================================================
# 1. OPAs en efectivo + CVR ("CVR Gratis")
# =============================================================================


def parse_cvr_terms_from_text(text: str) -> tuple[float | None, float | None, str]:
    """Extract (cash_per_share, cvr_max_per_share, snippet) from filing text."""
    cash_px: float | None = None
    cvr_px: float | None = None
    snippet = ""

    m = _CASH_CVR_RE.search(text)
    if m:
        cash_px = float(m.group(1))
        snippet = text[max(0, m.start() - 60) : min(len(text), m.end() + 180)].strip()
    else:
        m2 = _CASH_FALLBACK_RE.search(text)
        if m2:
            cash_px = float(m2.group(1))
            snippet = text[max(0, m2.start() - 60) : min(len(text), m2.end() + 180)].strip()

    if not snippet:
        mc = re.search(r"contingent\s+value\s+right", text, re.IGNORECASE)
        if mc:
            snippet = text[max(0, mc.start() - 90) : min(len(text), mc.end() + 190)].strip()

    search_zone = snippet if snippet else text[:12000]
    mv = _CVR_VALUE_RE.search(search_zone) or _CVR_VALUE_RE.search(text[:25000])
    if mv:
        val = float(mv.group(1))
        if 0 < val <= 200:
            cvr_px = val

    if len(snippet) > 300:
        snippet = snippet[:297].rstrip() + "..."
    return cash_px, cvr_px, snippet


def _fetch_cvr_filing_terms(
    cik: str, accession_number: str, identity: str
) -> tuple[float | None, float | None, str]:
    cik_int = str(int(cik)) if cik.isdigit() else cik
    adsh_nodash = accession_number.replace("-", "")
    headers = {"User-Agent": identity, "Accept-Encoding": "gzip"}
    try:
        idx = json.loads(
            _http_get_text(
                f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{adsh_nodash}/index.json",
                headers=headers,
            )
        )
        items = idx.get("directory", {}).get("item", [])
        htms = [
            it["name"]
            for it in items
            if isinstance(it, dict)
            and str(it.get("name", "")).lower().endswith((".htm", ".html"))
            and "index" not in str(it.get("name", "")).lower()
            and not re.match(r"^r\d+\.htm", str(it.get("name", "")), re.IGNORECASE)
        ]
        texts: list[str] = []
        for fn in htms[:2]:
            raw = _http_get_text(
                f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{adsh_nodash}/{fn}",
                headers=headers,
            )
            texts.append(_clean_html(raw)[:30000])
            time.sleep(0.1)
        return parse_cvr_terms_from_text("\n".join(texts))
    except Exception:
        return None, None, ""


def _name_matches_listing(hit_name: str, listing_name: str) -> bool:
    """Prevent matching an acquirer CIK on SC TO-T when the target was already delisted."""
    if not hit_name or not listing_name:
        return True
    w1 = [w for w in re.split(r"[^a-z0-9]+", hit_name.lower()) if len(w) >= 3]
    w2 = set(re.split(r"[^a-z0-9]+", listing_name.lower()))
    if not w1 or not w2:
        return True
    return w1[0] in w2


def scan_cvr_mergers(
    identity: str,
    listed_by_cik: dict[str, ListedSecurity],
    start_date: dt.date,
    end_date: dt.date,
    existing_path: Path | None = None,
    parse_sec_details: bool = True,
    today: dt.date | None = None,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    """Scan SEC EFTS for Cash + CVR OPAs (SC TO-T / DEFM14A) and 8-K milestone payouts."""
    now_d = today or dt.datetime.now(dt.timezone.utc).date()
    existing_by_key: dict[str, dict[str, object]] = {}
    existing_milestones: dict[str, dict[str, object]] = {}
    if existing_path and existing_path.is_file():
        try:
            raw_ex = json.loads(existing_path.read_text(encoding="utf-8"))
            for ev in raw_ex.get("events", []):
                if isinstance(ev, dict) and ev.get("event_key"):
                    existing_by_key[str(ev["event_key"])] = dict(ev)
            for ms in raw_ex.get("milestones_achieved", []):
                if isinstance(ms, dict) and ms.get("accession_number"):
                    existing_milestones[str(ms["accession_number"])] = dict(ms)
        except Exception:
            pass

    all_hits = {}
    ms_hits = {}
    for c_start, c_end in _iter_date_chunks(start_date, end_date, chunk_days=365):
        all_hits.update(
            search_efts_filings(identity, CVR_OPA_QUERY, ("SC TO-T", "DEFM14A"), c_start, c_end)
        )
        ms_hits.update(
            search_efts_filings(identity, CVR_MILESTONE_ACHIEVED_QUERY, ("8-K",), c_start, c_end)
        )

    # Record milestone achievement 8-Ks (deduplicated by primary CIK + year)
    for adsh, h in sorted(ms_hits.items(), key=lambda kv: kv[1].filing_date, reverse=True):
        if adsh in existing_milestones or not h.ciks:
            continue
        primary_cik = h.ciks[0]
        listing = listed_by_cik.get(primary_cik)
        existing_milestones[adsh] = {
            "accession_number": adsh,
            "filing_date": h.filing_date,
            "cik": primary_cik,
            "ticker": listing.ticker if listing else "",
            "company_name": h.company_name or (listing.name if listing else ""),
            "sec_url": build_filing_index_url(primary_cik, adsh),
        }

    # Group CVR OPAs by target CIK (first CIK in EFTS hit is Subject Company / Target)
    target_hits: dict[str, tuple[str, str, str, str, ListedSecurity | None]] = {}
    for adsh, h in sorted(all_hits.items(), key=lambda kv: kv[1].filing_date):
        if not h.ciks:
            continue
        subj_cik = h.ciks[0]
        listing = listed_by_cik.get(subj_cik)
        if listing and not _name_matches_listing(h.company_name, listing.name):
            listing = None
        year_bucket = h.filing_date[:4]
        dedup_k = f"{subj_cik}_{year_bucket}"
        # Keep earliest base filing date, or prefer SC TO-T / DEFM14A base over /A
        if dedup_k not in target_hits or not h.form.endswith("/A"):
            target_hits[dedup_k] = (h.filing_date, h.form, adsh, h.company_name, listing)

    listed_tickers = {item[4].ticker for item in target_hits.values() if item[4] is not None}
    yahoo_map = prefetch_yahoo_map(listed_tickers)

    merged: dict[str, dict[str, object]] = dict(existing_by_key)
    brand_new: list[dict[str, object]] = []

    for dedup_k, (fdate_str, form, adsh, comp_name, listing) in target_hits.items():
        subj_cik = dedup_k.split("_")[0]
        ticker = listing.ticker if listing else ""
        event_key = f"{ticker}_{fdate_str[:4]}" if ticker else dedup_k
        prev = merged.get(event_key)
        f_d = dt.date.fromisoformat(fdate_str)
        age_days = (now_d - f_d).days

        cash_px = prev.get("cash_per_share") if prev else None
        cvr_px = prev.get("cvr_max_per_share") if prev else None
        snippet = str(prev.get("snippet") or "") if prev else ""

        # Parse SEC HTML for recent or listed deals that haven't been parsed yet
        if parse_sec_details and cash_px is None and (listing is not None or age_days <= 180):
            cash_px, cvr_px, snippet = _fetch_cvr_filing_terms(subj_cik, adsh, identity)

        ann_px: float | None = None
        live_px: float | None = None
        if ticker and ticker in yahoo_map:
            ser, cur_p = yahoo_map[ticker]
            live_px = cur_p
            ann_pair = _price_on_or_after(ser, f_d, max_lag_days=6)
            ann_px = ann_pair[1] if ann_pair else None

        # Sanity check: if cash_px differs wildly (>3x) from ann_px, ticker may have had a later split or mismatch
        if cash_px is not None and ann_px is not None and not (0.25 <= float(cash_px) / ann_px <= 3.5):
            cash_px = None

        status = "ACTIVE" if (listing is not None and age_days <= 150 and live_px is not None) else "CLOSED"
        ref_mkt = live_px if status == "ACTIVE" else ann_px
        implied_cvr_cost: float | None = None
        cash_spread_pct: float | None = None
        is_free_cvr = False
        if cash_px is not None and ref_mkt is not None and ref_mkt > 0:
            implied_cvr_cost = round(ref_mkt - float(cash_px), 4)
            cash_spread_pct = round((float(cash_px) - ref_mkt) / ref_mkt * 100.0, 2)
            is_free_cvr = implied_cvr_cost <= 0.05

        ev_obj: dict[str, object] = {
            "event_key": event_key,
            "cik": subj_cik,
            "ticker": ticker,
            "exchange": listing.exchange if listing else "Adquirida / Deslistada",
            "company_name": comp_name or (listing.name if listing else subj_cik),
            "filing_date": fdate_str,
            "form": form,
            "accession_number": adsh,
            "status": status,
            "cash_per_share": cash_px,
            "cvr_max_per_share": cvr_px,
            "ann_price": ann_px,
            "live_price": live_px,
            "implied_cvr_cost": implied_cvr_cost,
            "cash_spread_pct": cash_spread_pct,
            "is_free_cvr": is_free_cvr,
            "snippet": snippet,
            "sec_url": build_filing_index_url(subj_cik, adsh),
        }
        if event_key not in existing_by_key:
            brand_new.append(ev_obj)
        merged[event_key] = ev_obj

    ordered = sorted(
        merged.values(),
        key=lambda e: (
            0 if e.get("status") == "ACTIVE" else 1,
            0 if e.get("is_free_cvr") else 1,
            str(e.get("filing_date") or ""),
        ),
    )
    active_list = [e for e in merged.values() if e.get("status") == "ACTIVE"]
    active_list.sort(
        key=lambda e: (0 if e.get("is_free_cvr") else 1, str(e.get("filing_date") or "")),
    )
    closed_list = sorted(
        [e for e in merged.values() if e.get("status") != "ACTIVE"],
        key=lambda e: str(e.get("filing_date") or ""),
        reverse=True,
    )
    ordered = active_list + closed_list

    ms_sorted = sorted(
        existing_milestones.values(),
        key=lambda m: str(m.get("filing_date") or ""),
        reverse=True,
    )
    unique_ms_ciks = len({str(m.get("cik")) for m in ms_sorted if m.get("cik")})

    payload: dict[str, object] = {
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "count": len(ordered),
        "active_count": len(active_list),
        "free_cvr_active_count": sum(1 for e in active_list if e.get("is_free_cvr")),
        "milestones_achieved_companies": unique_ms_ciks,
        "milestones_achieved": ms_sorted[:40],
        "events": ordered,
    }
    return payload, brand_new


# =============================================================================
# 2. Compras a mercado abierto CEO / CFO (Form 4 -> Ventana táctica 30 días)
# =============================================================================


def scan_insider_buys(
    identity: str,
    listed_by_cik: dict[str, ListedSecurity],
    start_date: dt.date,
    end_date: dt.date,
    existing_path: Path | None = None,
    today: dt.date | None = None,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    """Scan SEC EFTS for CEO/CFO open-market Form 4 purchases and track strict 30-day returns."""
    now_d = today or dt.datetime.now(dt.timezone.utc).date()
    existing_by_key: dict[str, dict[str, object]] = {}
    if existing_path and existing_path.is_file():
        try:
            raw_ex = json.loads(existing_path.read_text(encoding="utf-8"))
            for ev in raw_ex.get("events", []):
                if isinstance(ev, dict) and ev.get("event_key"):
                    existing_by_key[str(ev["event_key"])] = dict(ev)
        except Exception:
            pass

    cfo_hits = {}
    ceo_hits = {}
    for c_start, c_end in _iter_date_chunks(start_date, end_date, chunk_days=365):
        cfo_hits.update(search_efts_filings(identity, INSIDER_CFO_QUERY, ("4",), c_start, c_end))
        ceo_hits.update(search_efts_filings(identity, INSIDER_CEO_QUERY, ("4",), c_start, c_end))

    all_hits = {**ceo_hits, **cfo_hits}
    # Count raw Form 4 filings per (ticker, 14-day window) to detect multi-insider clusters
    raw_by_ticker: dict[str, list[tuple[dt.date, str, str]]] = defaultdict(list)
    for adsh, h in sorted(all_hits.items(), key=lambda kv: kv[1].filing_date):
        listing = next((listed_by_cik[c] for c in h.ciks if c in listed_by_cik), None)
        if not listing:
            continue
        role = "CFO" if adsh in cfo_hits else "CEO"
        raw_by_ticker[listing.ticker].append((dt.date.fromisoformat(h.filing_date), adsh, role))

    # Deduplicate to 1 tactical entry per (ticker, 30-day window)
    candidates: list[tuple[dt.date, str, ListedSecurity, str, int]] = []
    for adsh, h in sorted(all_hits.items(), key=lambda kv: kv[1].filing_date):
        listing = next((listed_by_cik[c] for c in h.ciks if c in listed_by_cik), None)
        if not listing:
            continue
        f_d = dt.date.fromisoformat(h.filing_date)
        if any(
            c_ls.ticker == listing.ticker and abs((f_d - c_d).days) <= 30
            for c_d, _, c_ls, _, _ in candidates
        ):
            continue
        cluster_filings = [
            r_role for r_d, _, r_role in raw_by_ticker[listing.ticker] if 0 <= (r_d - f_d).days <= 14
        ]
        roles_set = set(cluster_filings)
        if len(cluster_filings) >= 2:
            role_label = "CLUSTER (CEO+CFO)" if len(roles_set) >= 2 else f"CLUSTER ({len(cluster_filings)} filings)"
        else:
            role_label = "CFO" if adsh in cfo_hits else "CEO"
        candidates.append((f_d, adsh, listing, role_label, len(cluster_filings)))

    tickers_needed = {ls.ticker for _, _, ls, _, _ in candidates} | {
        str(ev.get("ticker") or "") for ev in existing_by_key.values() if ev.get("status") == "ACTIVE"
    } | {"SPY"}
    yahoo_map = prefetch_yahoo_map(tickers_needed)
    spy_series = yahoo_map.get("SPY", ([], None))[0]

    merged: dict[str, dict[str, object]] = dict(existing_by_key)
    brand_new: list[dict[str, object]] = []

    def _compute_30d_event(
        f_d: dt.date, adsh: str, listing: ListedSecurity, role_label: str, cluster_n: int
    ) -> dict[str, object] | None:
        ser, live_px = yahoo_map.get(listing.ticker, ([], None))
        ent = _price_on_or_after(ser, f_d, max_lag_days=6)
        if not ent or ent[1] <= 0:
            return None
        ent_d, ent_px = ent
        target_exit_d = ent_d + dt.timedelta(days=30)
        elapsed = (now_d - ent_d).days

        if elapsed < 30:
            cur_px = live_px or (ser[-1][1] if ser else ent_px)
            ret = round((cur_px - ent_px) / ent_px * 100.0, 2)
            spy_r = _spy_return_between(spy_series, ent_d, now_d)
            alpha = round(ret - spy_r, 2)
            return {
                "event_key": f"{listing.ticker}_{f_d.isoformat()}",
                "ticker": listing.ticker,
                "exchange": listing.exchange,
                "cik": listing.cik,
                "company_name": listing.name,
                "filing_date": f_d.isoformat(),
                "accession_number": adsh,
                "insider_role": role_label,
                "cluster_count": cluster_n,
                "status": "ACTIVE",
                "days_remaining": max(0, 30 - elapsed),
                "entry_date": ent_d.isoformat(),
                "entry_price": ent_px,
                "exit_date": target_exit_d.isoformat(),
                "exit_price": cur_px,
                "return_pct": ret,
                "alpha_vs_spy_pct": alpha,
                "pnl_1000": round(1000.0 * ret / 100.0, 2),
                "is_outlier_250": abs(ret) > 250.0,
                "sec_url": build_filing_index_url(listing.cik, adsh),
            }

        ex = _price_on_or_after(ser, target_exit_d, max_lag_days=10)
        if not ex:
            if ser and (ser[-1][0] - ent_d).days >= 15:
                ex = ser[-1]
            else:
                return None
        ex_d, ex_px = ex
        ret = round((ex_px - ent_px) / ent_px * 100.0, 2)
        spy_r = _spy_return_between(spy_series, ent_d, ex_d)
        alpha = round(ret - spy_r, 2)
        return {
            "event_key": f"{listing.ticker}_{f_d.isoformat()}",
            "ticker": listing.ticker,
            "exchange": listing.exchange,
            "cik": listing.cik,
            "company_name": listing.name,
            "filing_date": f_d.isoformat(),
            "accession_number": adsh,
            "insider_role": role_label,
            "cluster_count": cluster_n,
            "status": "CLOSED_30D",
            "days_remaining": 0,
            "entry_date": ent_d.isoformat(),
            "entry_price": ent_px,
            "exit_date": ex_d.isoformat(),
            "exit_price": ex_px,
            "return_pct": ret,
            "alpha_vs_spy_pct": alpha,
            "pnl_1000": round(1000.0 * ret / 100.0, 2),
            "is_outlier_250": abs(ret) > 250.0,
            "sec_url": build_filing_index_url(listing.cik, adsh),
        }

    for f_d, adsh, listing, role_label, cluster_n in candidates:
        ev_key = f"{listing.ticker}_{f_d.isoformat()}"
        if ev_key in merged and merged[ev_key].get("status") == "CLOSED_30D":
            continue
        ev_obj = _compute_30d_event(f_d, adsh, listing, role_label, cluster_n)
        if ev_obj is not None:
            if ev_key not in existing_by_key:
                brand_new.append(ev_obj)
            merged[ev_key] = ev_obj

    # Refresh any pre-existing ACTIVE events that weren't in current short date window
    for ev_key, prev in list(merged.items()):
        if prev.get("status") != "ACTIVE":
            continue
        tk = str(prev.get("ticker") or "")
        cik = str(prev.get("cik") or "")
        ls = listed_by_cik.get(cik) or ListedSecurity(cik, str(prev.get("company_name") or ""), tk, str(prev.get("exchange") or ""))
        refreshed = _compute_30d_event(
            dt.date.fromisoformat(str(prev["filing_date"])),
            str(prev.get("accession_number") or ""),
            ls,
            str(prev.get("insider_role") or "CEO"),
            int(prev.get("cluster_count") or 1),
        )
        if refreshed is not None:
            merged[ev_key] = refreshed

    active_list = sorted(
        [e for e in merged.values() if e.get("status") == "ACTIVE"],
        key=lambda e: str(e.get("filing_date") or ""),
        reverse=True,
    )
    closed_list = sorted(
        [e for e in merged.values() if e.get("status") != "ACTIVE"],
        key=lambda e: str(e.get("filing_date") or ""),
        reverse=True,
    )
    ordered = active_list + closed_list
    payload: dict[str, object] = {
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "tactical_hold_days": 30,
        "simulated_capital_usd": 1000,
        "count": len(ordered),
        "active_count": len(active_list),
        "closed_count": len(closed_list),
        "events": ordered,
    }
    return payload, brand_new


# =============================================================================
# 3. Spin-offs tras venta forzada de ETFs (8-K -> Entrada Día +7, Salida +90d)
# =============================================================================


def scan_spinoffs(
    identity: str,
    listed_by_cik: dict[str, ListedSecurity],
    start_date: dt.date,
    end_date: dt.date,
    existing_path: Path | None = None,
    today: dt.date | None = None,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    """Scan SEC EFTS for Spin-offs (8-K) and track Greenblatt's Day +7 -> +90d window."""
    now_d = today or dt.datetime.now(dt.timezone.utc).date()
    existing_by_key: dict[str, dict[str, object]] = {}
    if existing_path and existing_path.is_file():
        try:
            raw_ex = json.loads(existing_path.read_text(encoding="utf-8"))
            for ev in raw_ex.get("events", []):
                if isinstance(ev, dict) and ev.get("event_key"):
                    existing_by_key[str(ev["event_key"])] = dict(ev)
        except Exception:
            pass

    all_hits = {}
    for c_start, c_end in _iter_date_chunks(start_date, end_date, chunk_days=365):
        all_hits.update(search_efts_filings(identity, SPINOFF_QUERY, ("8-K",), c_start, c_end))

    candidates: list[tuple[dt.date, str, ListedSecurity, str]] = []
    for adsh, h in sorted(all_hits.items(), key=lambda kv: kv[1].filing_date):
        listing = next((listed_by_cik[c] for c in h.ciks if c in listed_by_cik), None)
        if not listing:
            continue
        f_d = dt.date.fromisoformat(h.filing_date)
        if any(
            c_ls.ticker == listing.ticker and abs((f_d - c_d).days) <= 60
            for c_d, _, c_ls, _ in candidates
        ):
            continue
        candidates.append((f_d, adsh, listing, h.company_name or listing.name))

    tickers_needed = {ls.ticker for _, _, ls, _ in candidates} | {
        str(ev.get("ticker") or "")
        for ev in existing_by_key.values()
        if ev.get("status") in ("WAITING_DAY7", "ACTIVE")
    } | {"SPY"}
    yahoo_map = prefetch_yahoo_map(tickers_needed)
    spy_series = yahoo_map.get("SPY", ([], None))[0]

    merged: dict[str, dict[str, object]] = dict(existing_by_key)
    brand_new: list[dict[str, object]] = []

    def _compute_spinoff_event(
        f_d: dt.date, adsh: str, listing: ListedSecurity, comp_name: str
    ) -> dict[str, object] | None:
        ser, live_px = yahoo_map.get(listing.ticker, ([], None))
        d0 = _price_on_or_after(ser, f_d, max_lag_days=6)
        if not d0 and live_px is None:
            return None
        d0_px = d0[1] if d0 else live_px
        entry_target = f_d + dt.timedelta(days=7)
        exit_target = entry_target + dt.timedelta(days=90)
        age = (now_d - f_d).days

        if age < 7:
            return {
                "event_key": f"{listing.ticker}_{f_d.isoformat()}",
                "ticker": listing.ticker,
                "exchange": listing.exchange,
                "cik": listing.cik,
                "company_name": comp_name,
                "filing_date": f_d.isoformat(),
                "accession_number": adsh,
                "status": "WAITING_DAY7",
                "day0_price": d0_px,
                "entry_date": entry_target.isoformat(),
                "entry_price": None,
                "exit_date": exit_target.isoformat(),
                "exit_price": live_px,
                "etf_drop_pct": round((live_px - d0_px) / d0_px * 100.0, 2) if (live_px and d0_px) else None,
                "return_pct": None,
                "alpha_vs_spy_pct": None,
                "pnl_1000": None,
                "is_outlier_250": False,
                "sec_url": build_filing_index_url(listing.cik, adsh),
            }

        ent = _price_on_or_after(ser, entry_target, max_lag_days=7)
        if not ent or ent[1] <= 0:
            return None
        ent_d, ent_px = ent
        etf_drop = round((ent_px - d0_px) / d0_px * 100.0, 2) if d0_px else None
        hold_elapsed = (now_d - ent_d).days

        if hold_elapsed < 90:
            cur_px = live_px or (ser[-1][1] if ser else ent_px)
            ret = round((cur_px - ent_px) / ent_px * 100.0, 2)
            spy_r = _spy_return_between(spy_series, ent_d, now_d)
            return {
                "event_key": f"{listing.ticker}_{f_d.isoformat()}",
                "ticker": listing.ticker,
                "exchange": listing.exchange,
                "cik": listing.cik,
                "company_name": comp_name,
                "filing_date": f_d.isoformat(),
                "accession_number": adsh,
                "status": "ACTIVE",
                "day0_price": d0_px,
                "entry_date": ent_d.isoformat(),
                "entry_price": ent_px,
                "exit_date": (ent_d + dt.timedelta(days=90)).isoformat(),
                "exit_price": cur_px,
                "etf_drop_pct": etf_drop,
                "return_pct": ret,
                "alpha_vs_spy_pct": round(ret - spy_r, 2),
                "pnl_1000": round(1000.0 * ret / 100.0, 2),
                "is_outlier_250": abs(ret) > 250.0,
                "sec_url": build_filing_index_url(listing.cik, adsh),
            }

        ex = _price_on_or_after(ser, ent_d + dt.timedelta(days=90), max_lag_days=10)
        if not ex:
            if ser and (ser[-1][0] - ent_d).days >= 30:
                ex = ser[-1]
            else:
                return None
        ex_d, ex_px = ex
        ret = round((ex_px - ent_px) / ent_px * 100.0, 2)
        spy_r = _spy_return_between(spy_series, ent_d, ex_d)
        return {
            "event_key": f"{listing.ticker}_{f_d.isoformat()}",
            "ticker": listing.ticker,
            "exchange": listing.exchange,
            "cik": listing.cik,
            "company_name": comp_name,
            "filing_date": f_d.isoformat(),
            "accession_number": adsh,
            "status": "CLOSED_90D",
            "day0_price": d0_px,
            "entry_date": ent_d.isoformat(),
            "entry_price": ent_px,
            "exit_date": ex_d.isoformat(),
            "exit_price": ex_px,
            "etf_drop_pct": etf_drop,
            "return_pct": ret,
            "alpha_vs_spy_pct": round(ret - spy_r, 2),
            "pnl_1000": round(1000.0 * ret / 100.0, 2),
            "is_outlier_250": abs(ret) > 250.0,
            "sec_url": build_filing_index_url(listing.cik, adsh),
        }

    for f_d, adsh, listing, comp_name in candidates:
        ev_key = f"{listing.ticker}_{f_d.isoformat()}"
        if ev_key in merged and merged[ev_key].get("status") == "CLOSED_90D":
            continue
        ev_obj = _compute_spinoff_event(f_d, adsh, listing, comp_name)
        if ev_obj is not None:
            if ev_key not in existing_by_key:
                brand_new.append(ev_obj)
            merged[ev_key] = ev_obj

    for ev_key, prev in list(merged.items()):
        if prev.get("status") not in ("WAITING_DAY7", "ACTIVE"):
            continue
        tk = str(prev.get("ticker") or "")
        cik = str(prev.get("cik") or "")
        ls = listed_by_cik.get(cik) or ListedSecurity(cik, str(prev.get("company_name") or ""), tk, str(prev.get("exchange") or ""))
        refreshed = _compute_spinoff_event(
            dt.date.fromisoformat(str(prev["filing_date"])),
            str(prev.get("accession_number") or ""),
            ls,
            str(prev.get("company_name") or ""),
        )
        if refreshed is not None:
            merged[ev_key] = refreshed

    status_rank = {"WAITING_DAY7": 0, "ACTIVE": 1, "CLOSED_90D": 2}
    waiting_and_active = sorted(
        [e for e in merged.values() if e.get("status") in ("WAITING_DAY7", "ACTIVE")],
        key=lambda e: (status_rank.get(str(e.get("status")), 9), str(e.get("filing_date") or "")),
    )
    closed_list = sorted(
        [e for e in merged.values() if e.get("status") == "CLOSED_90D"],
        key=lambda e: str(e.get("filing_date") or ""),
        reverse=True,
    )
    ordered = waiting_and_active + closed_list
    payload: dict[str, object] = {
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "entry_delay_days": 7,
        "tactical_hold_days": 90,
        "simulated_capital_usd": 1000,
        "count": len(ordered),
        "active_count": len(waiting_and_active),
        "closed_count": len(closed_list),
        "events": ordered,
    }
    return payload, brand_new


def collect_special_situation_alerts(
    cvr_events: list[dict[str, object]],
    insider_events: list[dict[str, object]],
    spinoff_events: list[dict[str, object]],
    seen_accessions: set[str] | None = None,
) -> tuple[list[SpecialSituationAlert], set[str]]:
    """Collect deduplicated intraday alerts for active CVR OPAs, new CEO/CFO Form 4 buys, and new Spin-offs."""
    seen = set(seen_accessions or set())
    alerts: list[SpecialSituationAlert] = []

    for ev in cvr_events:
        adsh = str(ev.get("accession_number") or "")
        if not adsh or adsh in seen:
            continue
        if ev.get("status") != "ACTIVE" or not ev.get("ticker"):
            seen.add(adsh)
            continue
        seen.add(adsh)
        cash_s = f"${float(ev['cash_per_share']):.2f}" if ev.get("cash_per_share") is not None else "Por confirmar"
        cvr_s = f" + CVR hasta ${float(ev['cvr_max_per_share']):.2f}" if ev.get("cvr_max_per_share") is not None else " + CVR"
        live_s = f"${float(ev['live_price']):.2f}" if ev.get("live_price") is not None else "N/D"
        tag = " [CVR GRATIS / BAJO SUELO]" if ev.get("is_free_cvr") else ""
        alerts.append(
            SpecialSituationAlert(
                strategy="CVR_OPA",
                event_key=str(ev.get("event_key") or ""),
                accession_number=adsh,
                filing_date=str(ev.get("filing_date") or ""),
                ticker=str(ev.get("ticker") or ""),
                exchange=str(ev.get("exchange") or ""),
                company_name=str(ev.get("company_name") or ""),
                headline=f"OPA + CVR{tag}: {cash_s}{cvr_s}",
                detail=f"Mercado actual: {live_s} · Form {ev.get('form')}",
                edgar_url=str(ev.get("sec_url") or ""),
            )
        )

    for ev in insider_events:
        adsh = str(ev.get("accession_number") or "")
        if not adsh or adsh in seen:
            continue
        if ev.get("status") != "ACTIVE":
            seen.add(adsh)
            continue
        seen.add(adsh)
        px_s = f"${float(ev['entry_price']):.2f}" if ev.get("entry_price") is not None else "N/D"
        alerts.append(
            SpecialSituationAlert(
                strategy="INSIDER_30D",
                event_key=str(ev.get("event_key") or ""),
                accession_number=adsh,
                filing_date=str(ev.get("filing_date") or ""),
                ticker=str(ev.get("ticker") or ""),
                exchange=str(ev.get("exchange") or ""),
                company_name=str(ev.get("company_name") or ""),
                headline=f"Compra {ev.get('insider_role')} a mercado abierto (Form 4)",
                detail=f"Entrada: {px_s} · Salida táctica 30d: {ev.get('exit_date')}",
                edgar_url=str(ev.get("sec_url") or ""),
            )
        )

    for ev in spinoff_events:
        adsh = str(ev.get("accession_number") or "")
        if not adsh or adsh in seen:
            continue
        if ev.get("status") not in ("WAITING_DAY7", "ACTIVE"):
            seen.add(adsh)
            continue
        seen.add(adsh)
        alerts.append(
            SpecialSituationAlert(
                strategy="SPINOFF_D7",
                event_key=str(ev.get("event_key") or ""),
                accession_number=adsh,
                filing_date=str(ev.get("filing_date") or ""),
                ticker=str(ev.get("ticker") or ""),
                exchange=str(ev.get("exchange") or ""),
                company_name=str(ev.get("company_name") or ""),
                headline="Spin-off detectado (Regla Día +7 tras venta ETFs)",
                detail=f"Entrada objetivo Día +7: {ev.get('entry_date')} · Salida +90d: {ev.get('exit_date')}",
                edgar_url=str(ev.get("sec_url") or ""),
            )
        )

    return alerts, seen


def write_json_payload(payload: dict[str, object], output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return output_path
