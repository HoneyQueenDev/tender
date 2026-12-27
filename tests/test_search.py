from datetime import date
from types import SimpleNamespace

import pytest

from sec_tender_offers.config import resolve_forms, wants_amendments
from sec_tender_offers.search import (
    _collect_matching_filings,
    filing_to_dict,
    iter_quarters,
    normalize_cik,
)


def test_iter_quarters_across_years() -> None:
    assert iter_quarters(date(2023, 11, 1), date(2024, 5, 15)) == [
        (2023, 4),
        (2024, 1),
        (2024, 2),
    ]


def test_iter_quarters_rejects_inverted_range() -> None:
    with pytest.raises(ValueError):
        iter_quarters(date(2024, 5, 1), date(2024, 1, 1))


def test_normalize_cik() -> None:
    assert normalize_cik("320193") == "0000320193"
    assert normalize_cik("CIK0000320193") == "0000320193"
    with pytest.raises(ValueError):
        normalize_cik("ABC")


def test_resolve_forms_presets_and_amendments() -> None:
    assert resolve_forms(preset="sc-to-i") == ("SC TO-I",)
    assert not wants_amendments(("SC TO-I",))
    with_amend = resolve_forms(preset="sc-to-i", include_amendments=True)
    assert with_amend == ("SC TO-I", "SC TO-I/A")
    assert wants_amendments(with_amend)
    assert "SC 14D9" in resolve_forms(preset="all-tender-offers")


def test_collect_matching_filings_filters_deduplicates_and_serializes() -> None:
    f1 = SimpleNamespace(
        cik=1000228,
        company="HENRY SCHEIN INC",
        form="SC TO-I",
        filing_date=date(2024, 5, 10),
        accession_no="0001193125-24-135790",
        homepage_url="https://www.sec.gov/Archives/edgar/data/1000228/000119312524135790/index.htm",
        filing_url="https://www.sec.gov/Archives/edgar/data/1000228/000119312524135790/doc.htm",
    )
    f1_dup = SimpleNamespace(
        cik=1000228,
        company="HENRY SCHEIN INC",
        form="SC TO-I",
        filing_date="2024-05-10",
        accession_no="0001193125-24-135790",
        homepage_url="",
        filing_url="",
    )
    f2_other_form = SimpleNamespace(
        cik=320193,
        company="Apple Inc.",
        form="10-K",
        filing_date="2024-05-15",
        accession_no="0000320193-24-000001",
    )
    f3_out_of_range = SimpleNamespace(
        cik=1000228,
        company="HENRY SCHEIN INC",
        form="SC TO-I",
        filing_date="2023-12-31",
        accession_no="0001193125-23-999999",
    )

    out: list[object] = []
    seen: set[tuple[str, str]] = set()
    _collect_matching_filings(
        [f1, f1_dup, f2_other_form, f3_out_of_range],
        allowed_forms={"SC TO-I"},
        start_str="2024-01-01",
        end_str="2024-12-31",
        company_needle="henry",
        seen_keys=seen,
        out=out,
    )
    assert len(out) == 1
    meta = filing_to_dict(out[0])
    assert meta["cik"] == "0001000228"
    assert meta["date_filed"] == "2024-05-10"
    assert meta["accession_number"] == "0001193125-24-135790"
