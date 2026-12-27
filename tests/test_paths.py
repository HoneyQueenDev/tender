from pathlib import Path

import pytest

from sec_tender_offers.paths import build_filing_dir, sanitize_filename, sanitize_segment


def test_sanitize_segment_removes_windows_invalid_chars() -> None:
    assert sanitize_segment('Acme: "Corp" / Inc. *?') == "Acme_Corp_Inc"


def test_sanitize_segment_handles_reserved_names() -> None:
    assert sanitize_segment("CON") == "CON_"
    assert sanitize_segment("nul") == "nul_"


def test_sanitize_segment_truncates_and_strips_trailing_dots() -> None:
    long_name = "A" * 59 + ". " + "B" * 20
    result = sanitize_segment(long_name, max_length=60)
    assert len(result) <= 60
    assert not result.endswith(".")


def test_sanitize_filename_blocks_traversal() -> None:
    assert sanitize_filename("../../secret.htm") == "secret.htm"
    with pytest.raises(ValueError):
        sanitize_filename("..")


def test_build_filing_dir_structure() -> None:
    out = build_filing_dir(
        output_dir=Path("downloads"),
        company_name="ACME CORP /DE/",
        cik="320193",
        year="2024",
        form_type="SC TO-I/A",
        date_filed="2024-05-10",
        accession_number="0001193125-24-135790",
    )
    assert out == Path(
        "downloads/ACME_CORP_DE_0000320193/2024/SC_TO-I_A/2024-05-10_0001193125-24-135790"
    )
