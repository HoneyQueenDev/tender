"""Search SEC EDGAR tender offer filings using edgartools and optional EFTS full-text filter."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

from .config import DEFAULT_START_YEAR, wants_amendments
from .efts import search_efts_filings

logger = logging.getLogger(__name__)


def quarter_for_date(d: date) -> int:
    return (d.month - 1) // 3 + 1


def iter_quarters(start_date: date, end_date: date) -> list[tuple[int, int]]:
    """Return inclusive list of (year, quarter) tuples spanning start_date..end_date."""
    if start_date > end_date:
        raise ValueError(
            f"La fecha inicial ({start_date}) no puede ser posterior a la fecha final ({end_date})."
        )
    quarters: list[tuple[int, int]] = []
    year = start_date.year
    quarter = quarter_for_date(start_date)
    end_year = end_date.year
    end_quarter = quarter_for_date(end_date)
    while (year, quarter) <= (end_year, end_quarter):
        quarters.append((year, quarter))
        quarter += 1
        if quarter > 4:
            quarter = 1
            year += 1
    return quarters


def normalize_cik(raw_cik: str) -> str:
    digits = raw_cik.strip().lstrip("CIK").lstrip("cik").strip()
    if not digits.isdigit():
        raise ValueError(f"CIK invalido: {raw_cik!r} (debe contener solo digitos)")
    return digits.zfill(10)


def filing_date_str(filing: Any) -> str:
    """Extract YYYY-MM-DD date string from an edgartools Filing."""
    raw = getattr(filing, "filing_date", "")
    if isinstance(raw, (date, datetime)):
        return raw.isoformat()[:10]
    return str(raw)[:10]


def filing_cik_str(filing: Any) -> str:
    return str(getattr(filing, "cik", "")).zfill(10)


def filing_accession(filing: Any) -> str:
    return str(getattr(filing, "accession_no", None) or getattr(filing, "accession_number", ""))


def filing_to_dict(filing: Any) -> dict[str, str]:
    """Convert an edgartools Filing to a serializable metadata dictionary."""
    return {
        "date_filed": filing_date_str(filing),
        "form_type": str(getattr(filing, "form", "")),
        "cik": filing_cik_str(filing),
        "company_name": str(getattr(filing, "company", "")),
        "accession_number": filing_accession(filing),
        "homepage_url": str(getattr(filing, "homepage_url", "") or ""),
        "filing_url": str(getattr(filing, "filing_url", "") or ""),
    }


def _collect_matching_filings(
    filings_iterable: Iterable[Any],
    allowed_forms: set[str],
    start_str: str,
    end_str: str,
    company_needle: str | None,
    seen_keys: set[tuple[str, str]],
    out: list[Any],
    allowed_accessions: set[str] | None = None,
    allowed_ciks: set[str] | None = None,
) -> None:
    for filing in filings_iterable:
        form = str(getattr(filing, "form", "")).strip().upper()
        if form not in allowed_forms:
            continue
        fdate = filing_date_str(filing)
        if fdate < start_str or fdate > end_str:
            continue
        cik_str = filing_cik_str(filing)
        if allowed_ciks is not None and cik_str not in allowed_ciks:
            continue
        acc = filing_accession(filing)
        if allowed_accessions is not None and acc not in allowed_accessions:
            continue
        company = str(getattr(filing, "company", ""))
        if company_needle and company_needle not in company.lower():
            continue
        key = (cik_str, acc)
        if key not in seen_keys:
            seen_keys.add(key)
            out.append(filing)


def _collect_followup_amendments(
    matched_filings: list[Any],
    allowed_forms: set[str],
    max_date: date,
    window_days: int = 100,
) -> list[Any]:
    """Fetch closing/extension amendments (e.g. SC TO-I/A) for each matched offer window."""
    import edgar

    amendment_forms = [f for f in allowed_forms if f.endswith("/A")]
    if not amendment_forms:
        return matched_filings

    # Group matched filing dates by CIK
    windows_by_cik: dict[int, list[date]] = {}
    seen_keys: set[tuple[str, str]] = set()
    for f in matched_filings:
        cik_str = filing_cik_str(f)
        acc = filing_accession(f)
        seen_keys.add((cik_str, acc))
        try:
            d = date.fromisoformat(filing_date_str(f))
            windows_by_cik.setdefault(int(cik_str), []).append(d)
        except ValueError:
            continue

    if not windows_by_cik:
        return matched_filings

    logger.info(
        "Buscando enmiendas de cierre/seguimiento (%s) para %d empresas...",
        ", ".join(sorted(amendment_forms)),
        len(windows_by_cik),
    )
    extra: list[Any] = []
    for cik_int, anchor_dates in windows_by_cik.items():
        min_d = min(anchor_dates)
        max_d = min(max_date, max(anchor_dates) + timedelta(days=window_days))
        try:
            comp = edgar.Company(cik_int)
            amendments = comp.get_filings(
                form=amendment_forms,
                amendments=True,
                filing_date=f"{min_d.isoformat()}:{max_d.isoformat()}",
            )
            if not amendments:
                continue
            for am in amendments:
                am_form = str(getattr(am, "form", "")).strip().upper()
                if am_form not in allowed_forms:
                    continue
                am_date_str = filing_date_str(am)
                try:
                    am_date = date.fromisoformat(am_date_str)
                except ValueError:
                    continue
                # Only attach if within [anchor, anchor + window_days] of a matched filing
                if not any(
                    anchor <= am_date <= min(max_date, anchor + timedelta(days=window_days))
                    for anchor in anchor_dates
                ):
                    continue
                key = (filing_cik_str(am), filing_accession(am))
                if key not in seen_keys:
                    seen_keys.add(key)
                    extra.append(am)
        except Exception as exc:  # noqa: BLE001
            logger.debug("No se pudieron consultar enmiendas para CIK %s: %s", cik_int, exc)

    if extra:
        logger.info("Anadidas %d enmiendas de seguimiento/cierre.", len(extra))
    return matched_filings + extra


def search_filings(
    identity: str,
    forms: tuple[str, ...],
    start_date: date | None = None,
    end_date: date | None = None,
    ciks: list[str] | None = None,
    tickers: list[str] | None = None,
    company_query: str | None = None,
    text_query: str | None = None,
    allowed_ciks: set[str] | None = None,
    include_followups: bool = True,
    oldest_first: bool = False,
) -> list[Any]:
    """Search SEC EDGAR filings via edgartools with optional EFTS full-text filtering."""
    import edgar

    edgar.set_identity(identity)

    effective_start = start_date or date(DEFAULT_START_YEAR, 1, 1)
    effective_end = end_date or datetime.now(timezone.utc).date()
    if effective_start > effective_end:
        raise ValueError(
            f"La fecha inicial ({effective_start}) no puede ser posterior a la fecha final ({effective_end})."
        )

    start_str = effective_start.isoformat()
    end_str = effective_end.isoformat()
    date_range_str = f"{start_str}:{end_str}"

    allowed_forms = {f.strip().upper() for f in forms if f.strip()}
    if not allowed_forms:
        raise ValueError("Debe especificarse al menos un tipo de formulario.")

    company_needle = company_query.strip().lower() if company_query else None

    # Fast path: when full-text query (EFTS) is active and no entity ticker/CIK list is given,
    # EFTS already returns exact accession, CIK, company, form, and filing_date in seconds,
    # avoiding slow quarterly form.idx loading across many years.
    if text_query and not tickers and not ciks:
        logger.info("Filtrando por texto completo en SEC EFTS: %s", text_query)
        efts_hits = search_efts_filings(
            identity=identity,
            query=text_query,
            forms=forms,
            start_date=effective_start,
            end_date=effective_end,
        )
        logger.info("EFTS encontro %d filings unicos coincidentes.", len(efts_hits))
        direct_results: list[Any] = []
        for hit in efts_hits.values():
            if not hit.ciks:
                continue
            matched_cik = hit.ciks[0]
            if allowed_ciks is not None:
                found = next((c for c in hit.ciks if c in allowed_ciks), None)
                if found is None:
                    continue
                matched_cik = found
            if company_needle and company_needle not in hit.company_name.lower():
                continue
            direct_results.append(
                edgar.Filing(
                    cik=int(matched_cik),
                    company=hit.company_name,
                    form=hit.form,
                    filing_date=hit.filing_date,
                    accession_no=hit.accession_number,
                )
            )
        if include_followups and direct_results:
            today_cap = datetime.now(timezone.utc).date()
            followup_cap = max(effective_end, min(today_cap, effective_end + timedelta(days=100)))
            direct_results = _collect_followup_amendments(
                matched_filings=direct_results,
                allowed_forms=allowed_forms,
                max_date=followup_cap,
            )
        direct_results.sort(
            key=lambda f: (filing_date_str(f), filing_accession(f)),
            reverse=not oldest_first,
        )
        return direct_results

    allowed_accessions: set[str] | None = None
    if text_query:
        logger.info("Filtrando por texto completo en SEC EFTS: %s", text_query)
        efts_hits = search_efts_filings(
            identity=identity,
            query=text_query,
            forms=forms,
            start_date=effective_start,
            end_date=effective_end,
        )
        allowed_accessions = set(efts_hits.keys())
        logger.info("EFTS encontro %d filings unicos coincidentes.", len(allowed_accessions))
        if not allowed_accessions:
            return []

    include_amendments = wants_amendments(forms)
    form_arg: str | list[str] = list(forms) if len(forms) > 1 else forms[0]

    results: list[Any] = []
    seen_keys: set[tuple[str, str]] = set()

    # Fast path: specific ticker(s) or CIK(s) via edgar.Company
    entity_targets: list[str] = []
    if tickers:
        entity_targets.extend(t.strip().upper() for t in tickers if t.strip())
    if ciks:
        entity_targets.extend(normalize_cik(c) for c in ciks if c.strip())

    if entity_targets:
        for target in dict.fromkeys(entity_targets):
            logger.info("Consultando filings en edgartools para %s...", target)
            company = edgar.Company(target)
            entity_filings = company.get_filings(
                form=form_arg,
                amendments=include_amendments,
                filing_date=date_range_str,
            )
            if entity_filings is None or len(entity_filings) == 0:
                continue
            _collect_matching_filings(
                entity_filings,
                allowed_forms=allowed_forms,
                start_str=start_str,
                end_str=end_str,
                company_needle=company_needle,
                seen_keys=seen_keys,
                out=results,
                allowed_accessions=allowed_accessions,
                allowed_ciks=allowed_ciks,
            )
    else:
        # Global EDGAR search across all companies, quarter-by-quarter for resilience
        quarters = iter_quarters(effective_start, effective_end)
        for year, quarter in quarters:
            logger.info("Consultando indice EDGAR %d QTR%d via edgartools...", year, quarter)
            try:
                q_filings = edgar.get_filings(
                    year=year,
                    quarter=quarter,
                    form=form_arg,
                    amendments=include_amendments,
                    filing_date=date_range_str,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "No se pudo cargar el indice %d QTR%d (%s); se omite.", year, quarter, exc
                )
                continue

            if q_filings is None or len(q_filings) == 0:
                continue

            _collect_matching_filings(
                q_filings,
                allowed_forms=allowed_forms,
                start_str=start_str,
                end_str=end_str,
                company_needle=company_needle,
                seen_keys=seen_keys,
                out=results,
                allowed_accessions=allowed_accessions,
                allowed_ciks=allowed_ciks,
            )

    results.sort(
        key=lambda f: (filing_date_str(f), filing_accession(f)),
        reverse=not oldest_first,
    )
    return results
