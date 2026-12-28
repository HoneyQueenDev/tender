"""SEC EDGAR Full-Text Search (EFTS) helper for content filtering (e.g. odd-lot offers)."""

from __future__ import annotations

import gzip
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date
from typing import Iterable

logger = logging.getLogger(__name__)

SEC_EFTS_URL = "https://efts.sec.gov/LATEST/search-index"
ODD_LOT_QUERY = '"odd lot" OR "odd-lot" OR "odd lots" OR "odd-lots"'
# NOTE: SEC EFTS does not evaluate nested `AND (...)` boolean groups reliably
# (they silently return 0 hits). Keep EFTS queries as flat `OR`-separated phrases.
PRE_ANNOUNCE_QUERY = (
    '"modified Dutch auction" OR "Dutch auction tender offer" '
    'OR "self-tender offer" OR "issuer tender offer" '
    'OR "odd-lot priority" OR "odd lot priority"'
)
SC_TO_C_PRE_ANNOUNCE_QUERY = (
    '"common stock" OR "common shares" OR "ordinary shares" '
    'OR "ADSs" OR "American Depositary Shares"'
)
PRE_ANNOUNCE_FORMS: tuple[str, ...] = ("8-K", "SC TO-C")

_RETRYABLE_CODES = {429, 500, 502, 503, 504}
_ODD_LOT_RE = re.compile(r"odd[\s\-]+lots?", re.IGNORECASE)
_NO_ODD_LOT_RE = re.compile(
    r"(?:no|not\s+(?:include|have|provide|offer|contain|apply)|without)\s+"
    r"(?:an?\s+)?odd[\s\-]+lots?\s+(?:priority|preference|provision|tender|treatment|feature)?",
    re.IGNORECASE,
)
_PRIORITY_RE = re.compile(
    r"(?:odd[\s\-]+lots?\s+(?:priority|preference|holders?|provisions?|tenders?)|"
    r"fewer\s+than\s+100\s+shares|less\s+than\s+100\s+shares|priority\s+to\s+odd[\s\-]+lots?)",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_EFTS_CIK_SUFFIX_RE = re.compile(r"\s*\(CIK\s+\d+\)\s*$", re.IGNORECASE)
_EFTS_TICKER_SUFFIX_RE = re.compile(r"\s*\([A-Z0-9.,\-\s]{1,40}\)\s*$")


@dataclass(frozen=True)
class EftsHit:
    """Metadata for a unique filing returned by SEC EFTS."""

    accession_number: str
    form: str
    filing_date: str
    ciks: tuple[str, ...]
    company_name: str


def _clean_efts_display_name(raw_name: str) -> str:
    cleaned = _EFTS_CIK_SUFFIX_RE.sub("", raw_name.strip())
    cleaned = _EFTS_TICKER_SUFFIX_RE.sub("", cleaned).strip()
    return _WHITESPACE_RE.sub(" ", cleaned)


def _base_forms_for_efts(forms: Iterable[str]) -> list[str]:
    """Deduplicate base form names for EFTS (which matches /A amendments under the base form)."""
    seen: list[str] = []
    for form in forms:
        base = form.strip().upper()
        if base.endswith("/A"):
            base = base[:-2]
        if base and base not in seen:
            seen.append(base)
    return seen


def _efts_get_json(url: str, identity: str, max_retries: int = 4, timeout: float = 30.0) -> dict:
    headers = {
        "User-Agent": identity,
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
    }
    for attempt in range(max_retries + 1):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in _RETRYABLE_CODES and attempt < max_retries:
                delay = min(30.0, 1.5 * (2**attempt))
                logger.warning(
                    "EFTS devolvio HTTP %d; reintentando en %.1fs (intento %d)...",
                    exc.code,
                    delay,
                    attempt + 1,
                )
                time.sleep(delay)
                continue
            raise RuntimeError(f"Error HTTP {exc.code} en SEC EFTS: {url}") from exc
        except urllib.error.URLError as exc:
            if attempt < max_retries:
                delay = min(30.0, 1.5 * (2**attempt))
                logger.warning("Error de red en EFTS (%s); reintentando en %.1fs...", exc, delay)
                time.sleep(delay)
                continue
            raise RuntimeError(f"Error de red en SEC EFTS: {exc}") from exc
    raise RuntimeError(f"No se pudo completar la consulta EFTS: {url}")


def search_efts_filings(
    identity: str,
    query: str,
    forms: Iterable[str],
    start_date: date,
    end_date: date,
) -> dict[str, EftsHit]:
    """Return mapping of accession_number -> EftsHit matching full-text query across forms."""
    base_forms = _base_forms_for_efts(forms)
    exact_forms = {f.strip().upper() for f in forms if f.strip()}
    hits_by_adsh: dict[str, EftsHit] = {}

    for base_form in base_forms:
        offset = 0
        while True:
            params = {
                "q": query,
                "dateRange": "custom",
                "startdt": start_date.isoformat(),
                "enddt": end_date.isoformat(),
                "category": "custom",
                "forms": base_form,
                "from": str(offset),
            }
            url = f"{SEC_EFTS_URL}?{urllib.parse.urlencode(params)}"
            data = _efts_get_json(url, identity=identity)
            hits_obj = data.get("hits", {})
            hits = hits_obj.get("hits", [])
            total = int(hits_obj.get("total", {}).get("value", 0))

            if offset == 0:
                logger.info(
                    "EFTS [%s] (%s -> %s): %d coincidencias de documentos.",
                    base_form,
                    start_date.isoformat(),
                    end_date.isoformat(),
                    total,
                )

            if not hits:
                break

            for hit in hits:
                src = hit.get("_source", {})
                adsh = str(src.get("adsh", "")).strip()
                hit_form = str(src.get("form", "")).strip().upper()
                if not adsh or (exact_forms and hit_form not in exact_forms):
                    continue
                if adsh in hits_by_adsh:
                    continue

                raw_ciks = src.get("ciks") or []
                padded_ciks = tuple(str(c).zfill(10) for c in raw_ciks if str(c).strip().isdigit())
                display_names = src.get("display_names") or []
                comp_name = (
                    _clean_efts_display_name(str(display_names[0])) if display_names else ""
                )
                hits_by_adsh[adsh] = EftsHit(
                    accession_number=adsh,
                    form=hit_form,
                    filing_date=str(src.get("file_date", ""))[:10],
                    ciks=padded_ciks,
                    company_name=comp_name,
                )

            offset += len(hits)
            if offset >= total or offset >= 10000:
                break
            time.sleep(0.2)

    return hits_by_adsh


def search_efts_accessions(
    identity: str,
    query: str,
    forms: Iterable[str],
    start_date: date,
    end_date: date,
) -> set[str]:
    """Return all SEC accession numbers matching full-text query across the requested forms."""
    return set(search_efts_filings(identity, query, forms, start_date, end_date).keys())


def analyze_odd_lot_text(raw_text: str) -> tuple[str, str]:
    """Inspect HTML/plain text for odd-lot provisions and return (status, snippet)."""
    plain = _HTML_TAG_RE.sub(" ", raw_text)
    plain = _WHITESPACE_RE.sub(" ", plain).strip()
    matches = list(_ODD_LOT_RE.finditer(plain))
    if not matches:
        return ("not_found", "")

    best_snippet = ""
    saw_priority = False
    saw_exclusion = False

    for m in matches[:15]:
        start = max(0, m.start() - 90)
        end = min(len(plain), m.end() + 150)
        snippet = plain[start:end].strip()
        if not best_snippet:
            best_snippet = snippet
        if _NO_ODD_LOT_RE.search(snippet):
            saw_exclusion = True
            best_snippet = snippet
        elif _PRIORITY_RE.search(snippet):
            saw_priority = True
            best_snippet = snippet
            break

    if saw_priority:
        return ("priority_likely", best_snippet)
    if saw_exclusion:
        return ("no_odd_lot_excluded", best_snippet)
    return ("mentioned", best_snippet)
