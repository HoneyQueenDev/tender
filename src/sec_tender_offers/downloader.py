"""Download all original documents for edgartools filings with resume support."""

from __future__ import annotations

import csv
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .config import DEFAULT_OUTPUT_DIR
from .efts import analyze_odd_lot_text
from .paths import build_filing_dir, sanitize_filename
from .search import filing_accession, filing_cik_str, filing_date_str

logger = logging.getLogger(__name__)

_TEXT_SUFFIXES = {".htm", ".html", ".txt", ".xml"}
_STATUS_RANK = {"not_found": 0, "mentioned": 1, "no_odd_lot_excluded": 2, "priority_likely": 3}


@dataclass
class FilingDownloadResult:
    """Summary of downloading a single edgartools Filing."""

    date_filed: str
    form_type: str
    cik: str
    company_name: str
    accession_number: str
    homepage_url: str
    local_dir: Path
    total_files: int = 0
    downloaded_files: int = 0
    skipped_files: int = 0
    failed_files: int = 0
    bytes_downloaded: int = 0
    odd_lot_status: str = ""
    odd_lot_snippet: str = ""
    errors: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.failed_files > 0:
            return "partial_error" if (self.downloaded_files + self.skipped_files) > 0 else "error"
        if self.total_files == 0:
            return "empty"
        if self.downloaded_files == 0 and self.skipped_files == self.total_files:
            return "skipped_existing"
        return "ok"


@dataclass
class DownloadSummary:
    """Aggregate download statistics across all filings."""

    filings_total: int = 0
    filings_ok: int = 0
    filings_skipped: int = 0
    filings_failed: int = 0
    files_downloaded: int = 0
    files_skipped: int = 0
    files_failed: int = 0
    bytes_downloaded: int = 0
    results: list[FilingDownloadResult] = field(default_factory=list)


def _should_skip_existing(dest_path: Path, expected_size: int | None) -> bool:
    if not dest_path.is_file():
        return False
    local_size = dest_path.stat().st_size
    if expected_size is not None and expected_size > 0:
        return local_size == expected_size
    return local_size > 0


def _write_atomic(dest_path: Path, content: bytes | str) -> int:
    """Write bytes or UTF-8 text atomically using a .part temporary file."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_name(f"{dest_path.name}.part")
    data = content if isinstance(content, bytes) else content.encode("utf-8")
    try:
        tmp_path.write_bytes(data)
        os.replace(tmp_path, dest_path)
        return len(data)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _normalize_extensions(extensions: Iterable[str] | None) -> set[str] | None:
    if not extensions:
        return None
    return {
        ext.strip().lower() if ext.strip().startswith(".") else f".{ext.strip().lower()}"
        for ext in extensions
        if ext.strip()
    }


def _attachment_filename(attachment: Any) -> str:
    doc = getattr(attachment, "document", None) or getattr(attachment, "name", None) or ""
    return str(doc).strip()


class FilingDownloader:
    """Downloads all attachments of edgartools Filing objects organized by company/year/form."""

    def __init__(
        self,
        output_dir: Path = DEFAULT_OUTPUT_DIR,
        extensions: Iterable[str] | None = None,
        include_full_txt: bool = False,
        overwrite: bool = False,
        detect_odd_lot: bool = False,
        skip_accessions: set[str] | None = None,
    ) -> None:
        self.output_dir = output_dir
        self.extensions = _normalize_extensions(extensions)
        self.include_full_txt = include_full_txt
        self.overwrite = overwrite
        self.detect_odd_lot = detect_odd_lot
        self.skip_accessions = skip_accessions or set()

    def _update_odd_lot_detection(
        self, result: FilingDownloadResult, filename: str, content: bytes | str
    ) -> None:
        if not self.detect_odd_lot:
            return
        if Path(filename).suffix.lower() not in _TEXT_SUFFIXES:
            return
        text = content if isinstance(content, str) else content.decode("utf-8", errors="ignore")
        status, snippet = analyze_odd_lot_text(text)
        current_rank = _STATUS_RANK.get(result.odd_lot_status or "not_found", 0)
        if _STATUS_RANK.get(status, 0) > current_rank:
            result.odd_lot_status = status
            result.odd_lot_snippet = snippet

    def download_filing(self, filing: Any) -> FilingDownloadResult:
        """Download every matching attachment of a single edgartools Filing."""
        date_filed = filing_date_str(filing)
        form_type = str(getattr(filing, "form", ""))
        cik = filing_cik_str(filing)
        company_name = str(getattr(filing, "company", ""))
        accession_number = filing_accession(filing)
        homepage_url = str(getattr(filing, "homepage_url", "") or "")
        year = date_filed[:4] if len(date_filed) >= 4 else "0000"

        filing_dir = build_filing_dir(
            output_dir=self.output_dir,
            company_name=company_name,
            cik=cik,
            year=year,
            form_type=form_type,
            date_filed=date_filed,
            accession_number=accession_number,
        )
        result = FilingDownloadResult(
            date_filed=date_filed,
            form_type=form_type,
            cik=cik,
            company_name=company_name,
            accession_number=accession_number,
            homepage_url=homepage_url,
            local_dir=filing_dir,
        )

        if not self.overwrite and accession_number in self.skip_accessions:
            result.total_files = 1
            result.skipped_files = 1
            return result

        try:
            attachments = list(filing.attachments)
        except Exception as exc:  # noqa: BLE001
            result.failed_files += 1
            result.errors.append(f"Error obteniendo attachments: {exc}")
            logger.error("Error obteniendo attachments para %s: %s", accession_number, exc)
            return result

        selected_attachments: list[tuple[Any, str]] = []
        for att in attachments:
            raw_name = _attachment_filename(att)
            if not raw_name:
                continue
            if self.extensions is not None:
                if Path(raw_name).suffix.lower() not in self.extensions:
                    continue
            selected_attachments.append((att, raw_name))

        include_txt = self.include_full_txt and (
            self.extensions is None or ".txt" in self.extensions
        )
        result.total_files = len(selected_attachments) + (1 if include_txt else 0)
        if result.total_files == 0:
            return result

        filing_dir.mkdir(parents=True, exist_ok=True)

        for att, raw_name in selected_attachments:
            try:
                safe_name = sanitize_filename(raw_name)
                dest_path = filing_dir / safe_name
                expected_size = getattr(att, "size", None)
                if not isinstance(expected_size, int):
                    expected_size = None

                if not self.overwrite and _should_skip_existing(dest_path, expected_size):
                    result.skipped_files += 1
                    if self.detect_odd_lot and dest_path.suffix.lower() in _TEXT_SUFFIXES:
                        self._update_odd_lot_detection(
                            result, safe_name, dest_path.read_bytes()
                        )
                    continue

                content = att.download()
                if content is None:
                    result.failed_files += 1
                    result.errors.append(f"{raw_name}: contenido vacio/nulo")
                    continue

                written = _write_atomic(dest_path, content)
                self._update_odd_lot_detection(result, safe_name, content)
                result.downloaded_files += 1
                result.bytes_downloaded += written
            except Exception as exc:  # noqa: BLE001
                result.failed_files += 1
                result.errors.append(f"{raw_name}: {exc}")
                logger.error("Error descargando %s (%s): %s", raw_name, accession_number, exc)

        if include_txt:
            txt_name = sanitize_filename(f"{accession_number}.txt")
            txt_path = filing_dir / txt_name
            if not self.overwrite and _should_skip_existing(txt_path, None):
                result.skipped_files += 1
            else:
                try:
                    full_text = filing.full_text_submission()
                    if full_text:
                        written = _write_atomic(txt_path, full_text)
                        self._update_odd_lot_detection(result, txt_name, full_text)
                        result.downloaded_files += 1
                        result.bytes_downloaded += written
                    else:
                        result.failed_files += 1
                        result.errors.append(f"{txt_name}: submission completa vacia")
                except Exception as exc:  # noqa: BLE001
                    result.failed_files += 1
                    result.errors.append(f"{txt_name}: {exc}")
                    logger.error(
                        "Error descargando submission completa %s: %s", accession_number, exc
                    )

        return result

    def download_all(
        self,
        filings: list[Any],
        write_manifest: bool = True,
    ) -> DownloadSummary:
        """Download all filings sequentially (edgartools handles throttling and caching)."""
        summary = DownloadSummary(filings_total=len(filings))
        total = len(filings)

        for idx, filing in enumerate(filings, start=1):
            logger.info(
                "[%d/%d] %s | %s | %s | %s",
                idx,
                total,
                filing_date_str(filing),
                getattr(filing, "form", ""),
                getattr(filing, "company", ""),
                filing_accession(filing),
            )
            res = self.download_filing(filing)
            summary.results.append(res)
            summary.files_downloaded += res.downloaded_files
            summary.files_skipped += res.skipped_files
            summary.files_failed += res.failed_files
            summary.bytes_downloaded += res.bytes_downloaded

            if res.status == "ok":
                summary.filings_ok += 1
            elif res.status == "skipped_existing":
                summary.filings_skipped += 1
            elif res.status in {"error", "partial_error"}:
                summary.filings_failed += 1

        if write_manifest and summary.results:
            self.write_manifest_csv(summary.results, self.output_dir / "manifest.csv")

        return summary

    @staticmethod
    def write_manifest_csv(results: list[FilingDownloadResult], manifest_path: Path) -> None:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = [
            "date_filed",
            "form_type",
            "cik",
            "company_name",
            "accession_number",
            "status",
            "odd_lot_status",
            "odd_lot_snippet",
            "total_files",
            "downloaded_files",
            "skipped_files",
            "failed_files",
            "bytes_downloaded",
            "local_dir",
            "homepage_url",
            "errors",
        ]
        with manifest_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for res in results:
                writer.writerow(
                    {
                        "date_filed": res.date_filed,
                        "form_type": res.form_type,
                        "cik": res.cik,
                        "company_name": res.company_name,
                        "accession_number": res.accession_number,
                        "status": res.status,
                        "odd_lot_status": res.odd_lot_status,
                        "odd_lot_snippet": res.odd_lot_snippet,
                        "total_files": res.total_files,
                        "downloaded_files": res.downloaded_files,
                        "skipped_files": res.skipped_files,
                        "failed_files": res.failed_files,
                        "bytes_downloaded": res.bytes_downloaded,
                        "local_dir": str(res.local_dir),
                        "homepage_url": res.homepage_url,
                        "errors": " | ".join(res.errors),
                    }
                )
