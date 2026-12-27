"""Windows-safe path sanitization and output folder layout."""

from __future__ import annotations

import re
from pathlib import Path

_INVALID_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WHITESPACE_RE = re.compile(r"[\s_]+")
_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_segment(name: str, max_length: int = 80, fallback: str = "UNKNOWN") -> str:
    """Convert arbitrary text into a safe, cross-platform (Windows-safe) path segment."""
    cleaned = _INVALID_CHARS_RE.sub("_", name.strip())
    cleaned = _WHITESPACE_RE.sub("_", cleaned)
    cleaned = cleaned.strip(" ._")
    if max_length > 0 and len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" ._")
    if not cleaned:
        cleaned = fallback
    if cleaned.upper() in _WINDOWS_RESERVED_NAMES:
        cleaned = f"{cleaned}_"
    return cleaned


def sanitize_filename(filename: str) -> str:
    """Sanitize an individual filename from SEC index.json, preventing path traversal."""
    base = Path(filename).name
    if base in {"", ".", ".."}:
        raise ValueError(f"Nombre de fichero invalido: {filename!r}")
    cleaned = _INVALID_CHARS_RE.sub("_", base).strip(" .")
    if not cleaned:
        raise ValueError(f"Nombre de fichero invalido tras sanitizar: {filename!r}")
    stem = Path(cleaned).stem.upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned


def build_filing_dir(
    output_dir: Path,
    company_name: str,
    cik: str,
    year: str,
    form_type: str,
    date_filed: str,
    accession_number: str,
) -> Path:
    """Build organized directory: <output>/<COMPANY>_<CIK>/<YEAR>/<FORM>/<DATE>_<ACCESSION>."""
    company_slug = sanitize_segment(company_name, max_length=60, fallback="COMPANY")
    cik_padded = cik.zfill(10)
    company_folder = f"{company_slug}_{cik_padded}"
    year_folder = sanitize_segment(year, max_length=10, fallback="0000")
    form_folder = sanitize_segment(form_type, max_length=30, fallback="FORM")
    filing_folder = sanitize_segment(
        f"{date_filed}_{accession_number}", max_length=60, fallback=accession_number
    )
    return output_dir / company_folder / year_folder / form_folder / filing_folder
