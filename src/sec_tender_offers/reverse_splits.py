"""SEC EDGAR Reverse Split Round-Up (8-K) scanner, parser, and Yahoo Finance P&L tracker."""

from __future__ import annotations

import datetime as dt
import gzip
import html as html_mod
import json
import logging
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .efts import search_efts_filings
from .intraday import build_filing_index_url
from .market import ListedSecurity

logger = logging.getLogger(__name__)

IBKR_TIERED_ROUNDTRIP_USD = 0.80

# Flat space-AND queries only (SEC EFTS breaks on nested `AND (...)` groups).
REVERSE_SPLIT_ROUND_UP_QUERIES: tuple[str, ...] = (
    '"reverse stock split" "rounded up to the nearest whole share"',
    '"reverse stock split" "rounded up to one whole share"',
    '"reverse stock split" "rounded up to the next whole share"',
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_ROUND_UP_RE = re.compile(
    r"round(?:ed|ing)?\s+up\s+to\s+(?:the\s+)?(?:nearest|next|one)\s+(?:\(1\)\s+)?whole\s+share",
    re.IGNORECASE,
)
_RANGE_RATIO_RE = re.compile(
    r"(?:between|from|range\s+of)\s+(?:one|1)[\s\-]+(?:for|to)[\s\-]+(\d{1,4})\s+(?:and|to)\s+(?:one|1)[\s\-]+(?:for|to)[\s\-]+(\d{1,4})",
    re.IGNORECASE,
)
_RATIO_NUM_RE = re.compile(
    r"\b(?:1|one)[\s\-]+(?:for|to)[\s\-]+(\d{1,4})\b|\b1\s*:\s*(\d{1,4})\b",
    re.IGNORECASE,
)
_RATIO_WORD_MAP = {
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "twenty-five": 25, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy-five": 75, "eighty": 80, "one hundred": 100, "hundred": 100,
}
_RATIO_WORD_RE = re.compile(
    r"\bone[\s\-]+for[\s\-]+(" + "|".join(sorted(_RATIO_WORD_MAP, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}
_EFF_DATE_RE = re.compile(
    r"(?:effective|split[\-\s]adjusted\s+basis|begin\s+trading|commence\s+trading|trading\s+on\s+a\s+split)"
    r"[^.]{0,160}?\b("
    + "|".join(_MONTHS.keys())
    + r")\.?\s+(\d{1,2}),?\s+(202\d)\b",
    re.IGNORECASE,
)
_PARTICIPANT_RE = re.compile(
    r"participant\s+level|dtc\s+participant|depository\s+trust|cede\s*&\s*co|"
    r"registered\s+(?:stock)?holder|holder\s+of\s+record|record\s+holder",
    re.IGNORECASE,
)
_BENEFICIAL_RE = re.compile(
    r"beneficial\s+(?:owner|holder)\s+level|each\s+beneficial\s+(?:owner|holder)|"
    r"street\s+name|beneficial\s+holders?\s+(?:who|will|shall)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ReverseSplitAlert:
    """Alert payload for a newly detected Reverse Split Round-Up 8-K."""

    event_key: str
    accession_number: str
    filing_date: str
    ticker: str
    exchange: str
    company_name: str
    ratio_display: str
    ratio_num: float | None
    effective_date: str
    rounding_level: str
    live_price: float | None
    est_post_price: float | None
    est_profit_gross: float | None
    est_profit_ibkr: float | None
    edgar_url: str
    snippet: str


def _clean_html_text(raw_html: str) -> str:
    text = _HTML_TAG_RE.sub(" ", raw_html)
    text = html_mod.unescape(text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def _http_get_text(url: str, headers: dict[str, str], timeout: float = 20.0) -> str:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip":
            data = gzip.decompress(data)
        return data.decode("utf-8", errors="replace")


def classify_rounding_level(text: str) -> tuple[str, str]:
    """Return (rounding_level, snippet) around the round-up clause.

    Levels:
    - PARTICIPANT: explicitly at DTC participant / registered / record holder level
    - BENEFICIAL: explicitly at beneficial owner / street-name level (without participant caveat)
    - UNSPECIFIED: round-up mentioned without clarifying beneficial vs participant level
    """
    match = _ROUND_UP_RE.search(text)
    if not match:
        return "UNSPECIFIED", ""
    start = max(0, match.start() - 220)
    end = min(len(text), match.end() + 260)
    window = text[start:end]
    snippet = text[max(0, match.start() - 120) : min(len(text), match.end() + 180)].strip()
    if len(snippet) > 300:
        snippet = snippet[:297].rstrip() + "..."

    # Participant / record-holder caveats take precedence because they limit retail round-up
    if _PARTICIPANT_RE.search(window):
        return "PARTICIPANT", snippet
    if _BENEFICIAL_RE.search(window):
        return "BENEFICIAL", snippet
    return "UNSPECIFIED", snippet


def extract_ratio_and_effective_date(text: str, filing_date: str) -> tuple[str, float | None, bool, str]:
    """Extract (ratio_display, ratio_num, is_range_only, effective_date) from cleaned 8-K text."""
    # Check effective date first
    effective_date = ""
    f_d = dt.date.fromisoformat(filing_date)
    for m in _EFF_DATE_RE.finditer(text):
        month_num = _MONTHS.get(m.group(1).lower())
        day_num = int(m.group(2))
        year_num = int(m.group(3))
        if month_num:
            try:
                cand = dt.date(year_num, month_num, day_num)
                if -5 <= (cand - f_d).days <= 90:
                    effective_date = cand.isoformat()
                    break
            except ValueError:
                continue

    # Search for reverse split ratio in sentences mentioning reverse stock split
    ratio_num: float | None = None
    is_range = False
    split_windows: list[str] = []
    for m in re.finditer(r"reverse\s+(?:stock\s+)?split", text, re.IGNORECASE):
        split_windows.append(text[max(0, m.start() - 120) : min(len(text), m.end() + 220)])
    search_blob = " ".join(split_windows) if split_windows else text[:6000]

    # Collect range spans to avoid mistaking a shareholder-approval range for a fixed enacted ratio
    range_spans = [(rm.start(), rm.end()) for rm in _RANGE_RATIO_RE.finditer(search_blob)]

    def _inside_range(pos: int) -> bool:
        return any(rs <= pos <= re_ for rs, re_ in range_spans)

    for m in _RATIO_NUM_RE.finditer(search_blob):
        if _inside_range(m.start()):
            continue
        raw_den = m.group(1) or m.group(2)
        if raw_den:
            val = int(raw_den)
            if 2 <= val <= 1000:
                ratio_num = float(val)
                break

    if ratio_num is None:
        for m in _RATIO_WORD_RE.finditer(search_blob):
            if _inside_range(m.start()):
                continue
            val = _RATIO_WORD_MAP.get(m.group(1).lower())
            if val and 2 <= val <= 1000:
                ratio_num = float(val)
                break

    if ratio_num is None and range_spans:
        is_range = True
        rm = _RANGE_RATIO_RE.search(search_blob)
        if rm:
            return f"1:{rm.group(1)}–1:{rm.group(2)} (Rango)", None, True, effective_date

    ratio_display = f"1:{int(ratio_num)}" if ratio_num is not None else ""
    return ratio_display, ratio_num, is_range, effective_date


def parse_reverse_split_filing(
    cik: str,
    accession_number: str,
    filing_date: str,
    identity: str,
) -> dict[str, object]:
    """Fetch primary 8-K and key exhibits from SEC EDGAR and extract reverse split details."""
    cik_int = str(int(cik)) if cik.isdigit() else cik
    adsh_nodash = accession_number.replace("-", "")
    headers = {"User-Agent": identity, "Accept-Encoding": "gzip"}
    idx_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{adsh_nodash}/index.json"

    try:
        idx = json.loads(_http_get_text(idx_url, headers=headers))
    except Exception as exc:
        logger.debug("No se pudo leer index.json para %s: %s", accession_number, exc)
        return {
            "ratio_display": "",
            "ratio_num": None,
            "is_range_only": False,
            "effective_date": "",
            "rounding_level": "UNSPECIFIED",
            "snippet": "",
        }

    items = idx.get("directory", {}).get("item", [])
    htms = [
        it["name"]
        for it in items
        if isinstance(it, dict)
        and str(it.get("name", "")).lower().endswith((".htm", ".html"))
        and "index" not in str(it.get("name", "")).lower()
        and not re.match(r"^r\d+\.htm", str(it.get("name", "")), re.IGNORECASE)
    ]

    combined_texts: list[str] = []
    for fname in htms[:4]:
        doc_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{adsh_nodash}/{fname}"
        try:
            raw_html = _http_get_text(doc_url, headers=headers)
            cleaned = _clean_html_text(raw_html)
            if cleaned:
                combined_texts.append(cleaned)
        except Exception:
            continue
        time.sleep(0.12)

    full_text = "\n".join(combined_texts)
    if not full_text:
        return {
            "ratio_display": "",
            "ratio_num": None,
            "is_range_only": False,
            "effective_date": "",
            "rounding_level": "UNSPECIFIED",
            "snippet": "",
        }

    rounding_level, snippet = classify_rounding_level(full_text)
    ratio_display, ratio_num, is_range, effective_date = extract_ratio_and_effective_date(
        full_text, filing_date
    )
    return {
        "ratio_display": ratio_display,
        "ratio_num": ratio_num,
        "is_range_only": is_range,
        "effective_date": effective_date,
        "rounding_level": rounding_level,
        "snippet": snippet,
    }


def fetch_yahoo_split_pricing(
    ticker: str,
    filing_date: str,
    parsed_ratio: float | None = None,
    effective_date: str = "",
    today: dt.date | None = None,
    timeout: float = 15.0,
) -> dict[str, object]:
    """Query Yahoo Finance for live price and executed reverse split pre/post prices."""
    now_d = today or dt.datetime.now(dt.timezone.utc).date()
    f_d = dt.date.fromisoformat(filing_date)
    age_days = (now_d - f_d).days
    range_str = "2y" if age_days > 300 else "1y"
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
        f"?range={range_str}&interval=1d&events=splits"
    )

    try:
        raw = _http_get_text(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=timeout)
        data = json.loads(raw)
        results = data.get("chart", {}).get("result")
        res = results[0] if results else None
    except Exception:
        res = None

    if not res:
        status = "UNCONFIRMED" if age_days > 65 else "UPCOMING"
        return {
            "status": status,
            "split_date": effective_date,
            "live_price": None,
            "buy_price_1sh": None,
            "post_price_open": None,
            "post_price_close": None,
            "est_post_price": None,
            "est_profit_gross": None,
            "est_profit_ibkr": None,
            "profit_gross": None,
            "profit_ibkr": None,
        }

    meta = res.get("meta") or {}
    raw_cur = meta.get("regularMarketPrice")
    live_price = round(float(raw_cur), 4) if raw_cur is not None else None

    splits = res.get("events", {}).get("splits") or {}
    timestamps = res.get("timestamp") or []
    quote = (res.get("indicators", {}).get("quote") or [{}])[0]
    closes = quote.get("close") or []
    opens = quote.get("open") or []
    series = [
        (dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).date(), op, cl)
        for ts, op, cl in zip(timestamps, opens, closes)
        if cl is not None
    ]

    candidates = []
    for sp in splits.values():
        num = float(sp.get("numerator", 1))
        den = float(sp.get("denominator", 1))
        if den <= num or num <= 0:
            continue
        sp_date = dt.datetime.fromtimestamp(sp["date"], tz=dt.timezone.utc).date()
        delta = (sp_date - f_d).days
        if -5 <= delta <= 65:
            candidates.append(
                (abs(delta), sp_date, num, den, str(sp.get("splitRatio") or f"{int(num)}:{int(den)}"))
            )

    if candidates and series:
        candidates.sort(key=lambda x: x[0])
        _, sp_date, num, den, ratio_str = candidates[0]
        later_factor = 1.0
        for sp in splits.values():
            s_d = dt.datetime.fromtimestamp(sp["date"], tz=dt.timezone.utc).date()
            if s_d > sp_date:
                s_num = float(sp.get("numerator", 1))
                s_den = float(sp.get("denominator", 1))
                if s_num > 0:
                    later_factor *= s_num / s_den

        pre_row = None
        post_row = None
        for d, op, cl in series:
            if d < sp_date:
                pre_row = (d, op, cl)
            elif d >= sp_date and post_row is None:
                post_row = (d, op, cl)

        if pre_row and post_row:
            post_close = round(post_row[2] * later_factor, 4)
            post_open = round((post_row[1] or post_row[2]) * later_factor, 4)
            buy_1sh = round(pre_row[2] * later_factor * (num / den), 4)
            ratio_val = den / num
            if 0 < buy_1sh and 0 < post_close <= 500:
                est_post = round(buy_1sh * ratio_val, 4)
                est_gross = round(buy_1sh * (ratio_val - 1.0), 2)
                profit_gross = round(post_close - buy_1sh, 2)
                return {
                    "status": "EXECUTED",
                    "split_date": sp_date.isoformat(),
                    "ratio_display": ratio_str,
                    "ratio_num": round(ratio_val, 4),
                    "live_price": live_price,
                    "buy_price_1sh": buy_1sh,
                    "post_price_open": post_open,
                    "post_price_close": post_close,
                    "est_post_price": est_post,
                    "est_profit_gross": est_gross,
                    "est_profit_ibkr": round(est_gross - IBKR_TIERED_ROUNDTRIP_USD, 2),
                    "profit_gross": profit_gross,
                    "profit_ibkr": round(profit_gross - IBKR_TIERED_ROUNDTRIP_USD, 2),
                }

    # Not yet executed (or unconfirmed if stale)
    eff_d: dt.date | None = None
    eff_passed_long_ago = False
    if effective_date:
        try:
            eff_d = dt.date.fromisoformat(effective_date)
            if (now_d - eff_d).days > 14:
                eff_passed_long_ago = True
        except ValueError:
            eff_d = None
    status = "UNCONFIRMED" if (age_days > 65 or eff_passed_long_ago) else "UPCOMING"

    # Guard: if effective_date is today or already passed (and Yahoo hasn't posted split metadata yet),
    # live_price may already be post-split -> never multiply live_price * ratio again.
    already_at_or_past_split_day = eff_d is not None and eff_d <= now_d

    est_post = None
    est_gross = None
    est_ibkr = None
    if (
        not already_at_or_past_split_day
        and live_price is not None
        and parsed_ratio is not None
        and parsed_ratio > 1
    ):
        est_post = round(live_price * parsed_ratio, 4)
        est_gross = round(live_price * (parsed_ratio - 1.0), 2)
        est_ibkr = round(est_gross - IBKR_TIERED_ROUNDTRIP_USD, 2)

    return {
        "status": status,
        "split_date": effective_date,
        "live_price": live_price,
        "buy_price_1sh": live_price if status == "UPCOMING" else None,
        "post_price_open": None,
        "post_price_close": None,
        "est_post_price": est_post,
        "est_profit_gross": est_gross,
        "est_profit_ibkr": est_ibkr,
        "profit_gross": None,
        "profit_ibkr": None,
    }


def _iter_date_chunks(start_date: dt.date, end_date: dt.date, chunk_days: int = 90) -> list[tuple[dt.date, dt.date]]:
    chunks: list[tuple[dt.date, dt.date]] = []
    cur = start_date
    while cur <= end_date:
        nxt = min(end_date, cur + dt.timedelta(days=chunk_days))
        chunks.append((cur, nxt))
        cur = nxt + dt.timedelta(days=1)
    return chunks


def scan_reverse_split_roundups(
    identity: str,
    listed_by_cik: dict[str, ListedSecurity],
    start_date: dt.date,
    end_date: dt.date,
    existing_path: Path | None = None,
    parse_sec_details: bool = True,
    pricing_fetcher: Callable[..., dict[str, object]] = fetch_yahoo_split_pricing,
    today: dt.date | None = None,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    """Scan SEC EFTS for Reverse Split Round-Up 8-Ks, merge with existing JSON, and return (payload, brand_new_events)."""
    existing_events: dict[str, dict[str, object]] = {}
    existing_by_adsh: dict[str, dict[str, object]] = {}
    if existing_path and existing_path.is_file():
        try:
            raw_existing = json.loads(existing_path.read_text(encoding="utf-8"))
            for item in raw_existing.get("events", []):
                if isinstance(item, dict) and item.get("event_key"):
                    k = str(item["event_key"])
                    existing_events[k] = dict(item)
                    if item.get("accession_number"):
                        existing_by_adsh[str(item["accession_number"])] = existing_events[k]
        except Exception:
            pass

    all_hits = {}
    for c_start, c_end in _iter_date_chunks(start_date, end_date, chunk_days=90):
        for query in REVERSE_SPLIT_ROUND_UP_QUERIES:
            hits = search_efts_filings(
                identity=identity,
                query=query,
                forms=("8-K",),
                start_date=c_start,
                end_date=c_end,
            )
            all_hits.update(hits)

    # Deduplicate by (ticker, 45-day window), preferring latest filing in window
    listed_hits: list[tuple[str, str, ListedSecurity, str]] = []
    for adsh, hit in sorted(all_hits.items(), key=lambda kv: kv[1].filing_date):
        listing = next((listed_by_cik[c] for c in hit.ciks if c in listed_by_cik), None)
        if listing is None:
            continue
        listed_hits.append((hit.filing_date, adsh, listing, hit.company_name or listing.name))

    merged_events: dict[str, dict[str, object]] = dict(existing_events)
    brand_new: list[dict[str, object]] = []
    now_d = today or dt.datetime.now(dt.timezone.utc).date()

    # Track ticker dates already present to avoid duplicate rows within 45 days
    ticker_date_index: dict[str, list[tuple[dt.date, str]]] = {}
    for k, ev in merged_events.items():
        tk = str(ev.get("ticker") or "")
        fd_str = str(ev.get("filing_date") or "")
        if tk and fd_str:
            try:
                ticker_date_index.setdefault(tk, []).append((dt.date.fromisoformat(fd_str), k))
            except ValueError:
                pass

    for fdate_str, adsh, listing, company_name in listed_hits:
        if adsh in existing_by_adsh:
            continue

        f_d = dt.date.fromisoformat(fdate_str)
        # Check if same ticker already has an event within 45 days
        near_key = None
        for prev_d, prev_k in ticker_date_index.get(listing.ticker, []):
            if abs((f_d - prev_d).days) <= 45:
                near_key = prev_k
                break

        if near_key and merged_events.get(near_key, {}).get("status") == "EXECUTED":
            continue

        event_key = near_key or f"{listing.ticker}_{fdate_str}"
        edgar_url = build_filing_index_url(listing.cik, adsh)

        details: dict[str, object] = {
            "ratio_display": "",
            "ratio_num": None,
            "is_range_only": False,
            "effective_date": "",
            "rounding_level": "UNSPECIFIED",
            "snippet": "",
        }
        if parse_sec_details:
            details = parse_reverse_split_filing(
                cik=listing.cik,
                accession_number=adsh,
                filing_date=fdate_str,
                identity=identity,
            )

        pricing = pricing_fetcher(
            listing.ticker,
            fdate_str,
            parsed_ratio=details.get("ratio_num"),  # type: ignore[arg-type]
            effective_date=str(details.get("effective_date") or ""),
            today=now_d,
        )

        ratio_display = str(pricing.get("ratio_display") or details.get("ratio_display") or "")
        ratio_num = pricing.get("ratio_num") if pricing.get("ratio_num") is not None else details.get("ratio_num")

        ev_obj: dict[str, object] = {
            "event_key": event_key,
            "ticker": listing.ticker,
            "exchange": listing.exchange,
            "cik": listing.cik,
            "company_name": company_name,
            "filing_date": fdate_str,
            "accession_number": adsh,
            "status": str(pricing.get("status") or "UPCOMING"),
            "split_date": str(pricing.get("split_date") or details.get("effective_date") or ""),
            "ratio_display": ratio_display,
            "ratio_num": ratio_num,
            "is_range_only": bool(details.get("is_range_only", False)) and ratio_num is None,
            "rounding_level": str(details.get("rounding_level") or "UNSPECIFIED"),
            "snippet": str(details.get("snippet") or ""),
            "live_price": pricing.get("live_price"),
            "buy_price_1sh": pricing.get("buy_price_1sh"),
            "post_price_open": pricing.get("post_price_open"),
            "post_price_close": pricing.get("post_price_close"),
            "est_post_price": pricing.get("est_post_price"),
            "est_profit_gross": pricing.get("est_profit_gross"),
            "est_profit_ibkr": pricing.get("est_profit_ibkr"),
            "profit_gross": pricing.get("profit_gross"),
            "profit_ibkr": pricing.get("profit_ibkr"),
            "sec_url": edgar_url,
        }
        merged_events[event_key] = ev_obj
        if not near_key:
            ticker_date_index.setdefault(listing.ticker, []).append((f_d, event_key))
            brand_new.append(ev_obj)

    # Refresh existing UPCOMING events so live prices & newly executed splits stay current
    for key, ev in list(merged_events.items()):
        if ev.get("status") != "UPCOMING":
            continue
        if ev in brand_new:
            continue
        tk = str(ev.get("ticker") or "")
        fd_str = str(ev.get("filing_date") or "")
        if not tk or not fd_str:
            continue
        pricing = pricing_fetcher(
            tk,
            fd_str,
            parsed_ratio=ev.get("ratio_num"),  # type: ignore[arg-type]
            effective_date=str(ev.get("split_date") or ""),
            today=now_d,
        )
        ev["status"] = str(pricing.get("status") or ev["status"])
        if pricing.get("split_date"):
            ev["split_date"] = str(pricing["split_date"])
        if pricing.get("ratio_display"):
            ev["ratio_display"] = str(pricing["ratio_display"])
        if pricing.get("ratio_num") is not None:
            ev["ratio_num"] = pricing["ratio_num"]
        for field in (
            "live_price",
            "buy_price_1sh",
            "post_price_open",
            "post_price_close",
            "est_post_price",
            "est_profit_gross",
            "est_profit_ibkr",
            "profit_gross",
            "profit_ibkr",
        ):
            ev[field] = pricing.get(field)

    # Sort: UPCOMING first (highest est_profit_gross), then EXECUTED (latest split_date), then UNCONFIRMED
    status_order = {"UPCOMING": 0, "EXECUTED": 1, "UNCONFIRMED": 2}
    ordered = sorted(
        merged_events.values(),
        key=lambda e: (
            status_order.get(str(e.get("status")), 9),
            -(float(e["est_profit_gross"]) if e.get("status") == "UPCOMING" and e.get("est_profit_gross") is not None else -9999.0),
            "" if e.get("status") == "UPCOMING" else "",
            str(e.get("split_date") or e.get("filing_date") or ""),
        ),
    )
    # Re-sort EXECUTED and UNCONFIRMED descending by date cleanly
    upcoming = sorted(
        [e for e in merged_events.values() if e.get("status") == "UPCOMING"],
        key=lambda e: (
            e.get("est_profit_gross") is None,
            -(float(e["est_profit_gross"]) if e.get("est_profit_gross") is not None else 0.0),
            str(e.get("filing_date") or ""),
        ),
    )
    executed = sorted(
        [e for e in merged_events.values() if e.get("status") == "EXECUTED"],
        key=lambda e: str(e.get("split_date") or e.get("filing_date") or ""),
        reverse=True,
    )
    unconfirmed = sorted(
        [e for e in merged_events.values() if e.get("status") not in ("UPCOMING", "EXECUTED")],
        key=lambda e: str(e.get("filing_date") or ""),
        reverse=True,
    )
    ordered = upcoming + executed + unconfirmed

    payload: dict[str, object] = {
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "ibkr_tiered_roundtrip_usd": IBKR_TIERED_ROUNDTRIP_USD,
        "count": len(ordered),
        "upcoming_count": len(upcoming),
        "executed_count": len(executed),
        "events": ordered,
    }
    return payload, brand_new


def filter_alertable_reverse_splits(
    events: list[dict[str, object]],
    seen_accessions: set[str] | None = None,
    min_profit_usd: float = 5.0,
    today: dt.date | None = None,
) -> tuple[list[ReverseSplitAlert], set[str]]:
    """Return new UPCOMING reverse split round-up alerts meeting the minimum gross profit threshold."""
    now_d = today or dt.datetime.now(dt.timezone.utc).date()
    seen = set(seen_accessions or set())
    alerts: list[ReverseSplitAlert] = []
    for ev in events:
        adsh = str(ev.get("accession_number") or "")
        if not adsh or adsh in seen:
            continue
        if ev.get("status") != "UPCOMING":
            seen.add(adsh)
            continue
        eff_str = str(ev.get("split_date") or "")
        if eff_str:
            try:
                if dt.date.fromisoformat(eff_str) <= now_d:
                    seen.add(adsh)
                    continue
            except ValueError:
                pass
        est_gross = ev.get("est_profit_gross")
        if est_gross is None or float(est_gross) < min_profit_usd:
            continue
        seen.add(adsh)
        alerts.append(
            ReverseSplitAlert(
                event_key=str(ev.get("event_key") or ""),
                accession_number=adsh,
                filing_date=str(ev.get("filing_date") or ""),
                ticker=str(ev.get("ticker") or ""),
                exchange=str(ev.get("exchange") or ""),
                company_name=str(ev.get("company_name") or ""),
                ratio_display=str(ev.get("ratio_display") or ""),
                ratio_num=float(ev["ratio_num"]) if ev.get("ratio_num") is not None else None,
                effective_date=str(ev.get("split_date") or ""),
                rounding_level=str(ev.get("rounding_level") or "UNSPECIFIED"),
                live_price=float(ev["live_price"]) if ev.get("live_price") is not None else None,
                est_post_price=float(ev["est_post_price"]) if ev.get("est_post_price") is not None else None,
                est_profit_gross=float(est_gross),
                est_profit_ibkr=float(ev["est_profit_ibkr"]) if ev.get("est_profit_ibkr") is not None else None,
                edgar_url=str(ev.get("sec_url") or ""),
                snippet=str(ev.get("snippet") or ""),
            )
        )
    return alerts, seen


def write_reverse_splits_json(payload: dict[str, object], output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return output_path
