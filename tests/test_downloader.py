from pathlib import Path

from sec_tender_offers.downloader import FilingDownloader


class FakeAttachment:
    def __init__(self, document: str, content: bytes | str, size: int | None = None) -> None:
        self.document = document
        self._content = content
        self.size = size
        self.download_calls = 0

    def download(self) -> bytes | str:
        self.download_calls += 1
        return self._content


class FakeFiling:
    def __init__(self, attachments: list[FakeAttachment], full_txt: str = "FULL SGML TEXT") -> None:
        self.cik = 1000228
        self.company = "HENRY SCHEIN INC"
        self.form = "SC TO-I"
        self.filing_date = "2024-05-10"
        self.accession_no = "0001193125-24-135790"
        self.homepage_url = (
            "https://www.sec.gov/Archives/edgar/data/1000228/000119312524135790/index.htm"
        )
        self.attachments = attachments
        self._full_txt = full_txt
        self.full_txt_calls = 0

    def full_text_submission(self) -> str:
        self.full_txt_calls += 1
        return self._full_txt


def test_downloader_saves_utf8_and_binary_resumes_and_writes_manifest(tmp_path: Path) -> None:
    att_html = FakeAttachment("d12345dsctoi.htm", "<html>Oferta pública — €100</html>")
    att_pdf = FakeAttachment("exhibit99.pdf", b"%PDF-1.7 binary", size=15)
    filing = FakeFiling([att_html, att_pdf])

    downloader = FilingDownloader(output_dir=tmp_path, include_full_txt=True)

    first = downloader.download_all([filing])
    assert first.filings_ok == 1
    assert first.files_downloaded == 3
    assert first.files_skipped == 0
    assert (tmp_path / "manifest.csv").is_file()

    expected_dir = (
        tmp_path
        / "HENRY_SCHEIN_INC_0001000228"
        / "2024"
        / "SC_TO-I"
        / "2024-05-10_0001193125-24-135790"
    )
    assert (expected_dir / "d12345dsctoi.htm").read_text(encoding="utf-8") == (
        "<html>Oferta pública — €100</html>"
    )
    assert (expected_dir / "exhibit99.pdf").read_bytes() == b"%PDF-1.7 binary"
    assert (expected_dir / "0001193125-24-135790.txt").read_text(encoding="utf-8") == (
        "FULL SGML TEXT"
    )

    # Re-run: should skip all 3 files without calling download() again
    second = downloader.download_all([filing])
    assert second.filings_skipped == 1
    assert second.files_downloaded == 0
    assert second.files_skipped == 3
    assert att_html.download_calls == 1
    assert att_pdf.download_calls == 1
    assert filing.full_txt_calls == 1


def test_downloader_filters_by_extensions(tmp_path: Path) -> None:
    att_html = FakeAttachment("main.htm", "<html>doc</html>")
    att_pdf = FakeAttachment("exhibit.pdf", b"%PDF-1.7")
    filing = FakeFiling([att_html, att_pdf])

    downloader = FilingDownloader(output_dir=tmp_path, extensions=["pdf"])
    summary = downloader.download_all([filing])

    assert summary.files_downloaded == 1
    assert att_html.download_calls == 0
    assert att_pdf.download_calls == 1
