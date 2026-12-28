import json
from datetime import date
from pathlib import Path
from unittest.mock import patch

from sec_tender_offers.efts import EftsHit
from sec_tender_offers.intraday import (
    build_filing_index_url,
    check_open_price_opportunities,
    scan_new_intraday_filings,
    scan_preannouncements,
)
from sec_tender_offers.market import ListedSecurity


def test_build_filing_index_url() -> None:
    url = build_filing_index_url("0001726445", "0001193125-26-495976")
    assert url == "https://www.sec.gov/Archives/edgar/data/1726445/000119312526495976/0001193125-26-495976-index.htm"


def test_scan_preannouncements_filters_listed_and_deduplicates() -> None:
    listed = {
        "0001726445": ListedSecurity("0001726445", "Seer, Inc.", "SEER", "Nasdaq"),
        "0001703056": ListedSecurity("0001703056", "ADT Inc.", "ADT", "NYSE"),
    }
    hits_8k = {
        "0001193125-26-111111": EftsHit(
            accession_number="0001193125-26-111111",
            form="8-K",
            filing_date="2026-12-26",
            ciks=("0001726445",),
            company_name="Seer, Inc.",
        ),
    }
    hits_toc = {
        "0001193125-26-222222": EftsHit(
            accession_number="0001193125-26-222222",
            form="SC TO-C",
            filing_date="2026-12-26",
            ciks=("0009999999",),  # unlisted -> ignored
            company_name="Private Fund LLC",
        ),
        "0001193125-26-333333": EftsHit(
            accession_number="0001193125-26-333333",
            form="SC TO-C",
            filing_date="2026-12-27",
            ciks=("0001703056",),  # fixed-price SC TO-C -> included
            company_name="ADT Inc.",
        ),
    }

    def fake_search(identity, query, forms, start_date, end_date):
        return hits_8k if "8-K" in forms else hits_toc

    with patch("sec_tender_offers.intraday.search_efts_filings", side_effect=fake_search):
        alerts1, seen1 = scan_preannouncements(
            identity="Test test@example.com",
            listed_by_cik=listed,
            days=3,
            today=date(2026, 12, 27),
        )
        assert [(a.ticker, a.form) for a in alerts1] == [("ADT", "SC TO-C"), ("SEER", "8-K")]

        # Second scan with seen1 -> deduplicated
        alerts2, _ = scan_preannouncements(
            identity="Test test@example.com",
            listed_by_cik=listed,
            days=3,
            seen_accessions=seen1,
            today=date(2026, 12, 27),
        )
        assert alerts2 == []


def test_scan_new_intraday_filings_skips_manifest_accessions(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.csv"
    manifest.write_text(
        "date_filed,form_type,cik,company_name,accession_number,local_dir\n"
        "2026-12-26,SC TO-I,0001726445,Seer Inc.,acc-old,downloads/seer\n",
        encoding="utf-8",
    )
    listed = {"0001726445": ListedSecurity("0001726445", "Seer, Inc.", "SEER", "Nasdaq")}
    fake_hits = {
        "acc-old": EftsHit("acc-old", "SC TO-I", "2026-12-26", ("0001726445",), "Seer, Inc."),
        "acc-new": EftsHit("acc-new", "SC TO-I/A", "2026-12-27", ("0001726445",), "Seer, Inc."),
    }

    with patch("sec_tender_offers.intraday.search_efts_filings", return_value=fake_hits):
        alerts, _ = scan_new_intraday_filings(
            identity="Test test@example.com",
            listed_by_cik=listed,
            manifest_path=manifest,
            today=date(2026, 12, 27),
        )
    assert [a.accession_number for a in alerts] == ["acc-new"]


def test_check_open_price_opportunities_floor_and_dip_step(tmp_path: Path) -> None:
    offers_json = tmp_path / "offers.json"
    offers_json.write_text(
        json.dumps(
            {
                "offers": [
                    {
                        "offer_key": "SEER_2026-11-30",
                        "company_name": "Seer, Inc.",
                        "ticker": "SEER",
                        "exchange": "Nasdaq",
                        "cik": "0001726445",
                        "status": "OPEN",
                        "odd_lot_priority": "YES",
                        "expiration_date": "2027-02-25",
                        "days_remaining": 60,
                        "offer_price_min": 2.05,
                        "offer_price_max": 2.35,
                        "sec_url": "https://www.sec.gov/example",
                    },
                    {
                        "offer_key": "PRIF-PD_2026-06-18",
                        "company_name": "Priority Income Fund",
                        "ticker": "PRIF-PD",
                        "exchange": "NYSE",
                        "cik": "0001554625",
                        "status": "OPEN",
                        "odd_lot_priority": "YES",
                        "expiration_date": "2027-01-29",
                        "days_remaining": 33,
                        "offer_price_min": 25.0,
                        "offer_price_max": 25.0,
                        "sec_url": "https://www.sec.gov/example2",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    overrides = tmp_path / "ai_overrides.json"
    overrides.write_text(
        json.dumps({"PRIF-PD_2026-06-18": {"ai_rating": "Descartar"}}),
        encoding="utf-8",
    )

    # 1) SEER drops to $1.95 (below $2.05 floor -> +5.13% guaranteed) -> alerts; PRIF-PD skipped
    opps1, state1 = check_open_price_opportunities(
        offers_json_path=offers_json,
        overrides_path=overrides,
        min_floor_pct=1.0,
        dip_step_pct=3.0,
        price_fetcher=lambda tk, td: (None, 1.95),
    )
    assert len(opps1) == 1
    assert opps1[0].ticker == "SEER"
    assert opps1[0].reason == "DEBAJO DEL SUELO"
    assert opps1[0].floor_profit_99 == 9.9

    # 2) Small tick to $1.93 (< 3% further drop) -> no spam
    opps2, state2 = check_open_price_opportunities(
        offers_json_path=offers_json,
        overrides_path=overrides,
        price_state=state1,
        min_floor_pct=1.0,
        dip_step_pct=3.0,
        price_fetcher=lambda tk, td: (None, 1.93),
    )
    assert opps2 == []

    # 3) Further dip to $1.85 (> 3% below $1.95) -> re-alerts!
    opps3, state3 = check_open_price_opportunities(
        offers_json_path=offers_json,
        overrides_path=overrides,
        price_state=state2,
        min_floor_pct=1.0,
        dip_step_pct=3.0,
        price_fetcher=lambda tk, td: (None, 1.85),
    )
    assert len(opps3) == 1
    assert opps3[0].reason.startswith("NUEVA CAIDA")

    # 4) Recovers above floor ($2.10) -> resets state
    opps4, state4 = check_open_price_opportunities(
        offers_json_path=offers_json,
        overrides_path=overrides,
        price_state=state3,
        min_floor_pct=1.0,
        dip_step_pct=3.0,
        price_fetcher=lambda tk, td: (None, 2.10),
    )
    assert opps4 == []
    assert state4["SEER_2026-11-30"]["below_floor"] is False
