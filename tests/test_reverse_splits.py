import json
from datetime import date
from pathlib import Path
from unittest.mock import patch

from sec_tender_offers.efts import EftsHit
from sec_tender_offers.intraday import _format_intraday_telegram_html
from sec_tender_offers.market import ListedSecurity
from sec_tender_offers.reverse_splits import (
    REVERSE_SPLIT_ROUND_UP_QUERIES,
    ReverseSplitAlert,
    classify_rounding_level,
    extract_ratio_and_effective_date,
    filter_alertable_reverse_splits,
    scan_reverse_split_roundups,
)
from sec_tender_offers.web import render_index_html, render_reverse_splits_html, write_reverse_splits_site_assets


def test_reverse_split_efts_queries_have_no_unsupported_syntax() -> None:
    for q in REVERSE_SPLIT_ROUND_UP_QUERIES:
        assert " AND " not in q
        assert "(" not in q
        assert ")" not in q


def test_classify_rounding_level_distinguishes_beneficial_vs_participant() -> None:
    txt_part = (
        "No fractional shares will be issued. Holdings will be rounded up to the next whole share, "
        "with fractional shares of beneficial holders rounded up at the participant level."
    )
    lvl, snip = classify_rounding_level(txt_part)
    assert lvl == "PARTICIPANT"
    assert "participant level" in snip.lower()

    txt_ben = (
        "Each beneficial owner holding shares in street name who would receive a fractional share "
        "will have their shares rounded up to the nearest whole share."
    )
    lvl2, _ = classify_rounding_level(txt_ben)
    assert lvl2 == "BENEFICIAL"

    txt_unspec = "Any fractional shares will be rounded up to one whole share."
    lvl3, _ = classify_rounding_level(txt_unspec)
    assert lvl3 == "UNSPECIFIED"


def test_extract_ratio_and_effective_date() -> None:
    text = (
        "The Board approved a 1-for-20 reverse stock split of its common stock. "
        "The reverse stock split will become effective on January 5, 2027, and shares will "
        "begin trading on a split-adjusted basis on January 5, 2027."
    )
    ratio_disp, ratio_num, is_range, eff = extract_ratio_and_effective_date(text, "2026-12-28")
    assert ratio_disp == "1:20"
    assert ratio_num == 20.0
    assert is_range is False
    assert eff == "2027-01-05"

    range_text = (
        "Stockholders approved a reverse stock split at a ratio between 1-for-5 and 1-for-25 "
        "to be determined by the Board."
    )
    r_disp, r_num, r_is_range, _ = extract_ratio_and_effective_date(range_text, "2026-12-28")
    assert r_num is None
    assert r_is_range is True
    assert "1:5" in r_disp and "1:25" in r_disp


def test_scan_and_filter_alertable_reverse_splits(tmp_path: Path) -> None:
    listed = {
        "0001111111": ListedSecurity("0001111111", "Alpha Corp", "ALPH", "Nasdaq"),
        "0002222222": ListedSecurity("0002222222", "Beta Tiny Inc", "BETA", "NYSE"),
    }
    fake_hits = {
        "0001-26-000001": EftsHit("0001-26-000001", "8-K", "2026-12-28", ("0001111111",), "Alpha Corp"),
        "0002-26-000002": EftsHit("0002-26-000002", "8-K", "2026-12-28", ("0002222222",), "Beta Tiny Inc"),
    }

    def fake_parse(cik, accession_number, filing_date, identity):
        if cik == "0001111111":
            return {
                "ratio_display": "1:20",
                "ratio_num": 20.0,
                "is_range_only": False,
                "effective_date": "2027-01-04",
                "rounding_level": "BENEFICIAL",
                "snippet": "rounded up at the beneficial owner level",
            }
        return {
            "ratio_display": "1:5",
            "ratio_num": 5.0,
            "is_range_only": False,
            "effective_date": "2027-01-04",
            "rounding_level": "PARTICIPANT",
            "snippet": "rounded up at the participant level",
        }

    def fake_pricing(ticker, filing_date, parsed_ratio=None, effective_date="", today=None):
        if ticker == "ALPH":
            return {
                "status": "UPCOMING",
                "split_date": effective_date,
                "live_price": 0.50,
                "buy_price_1sh": 0.50,
                "post_price_open": None,
                "post_price_close": None,
                "est_post_price": 10.0,
                "est_profit_gross": 9.5,
                "est_profit_ibkr": 8.7,
                "profit_gross": None,
                "profit_ibkr": None,
            }
        return {
            "status": "UPCOMING",
            "split_date": effective_date,
            "live_price": 0.20,
            "buy_price_1sh": 0.20,
            "post_price_open": None,
            "post_price_close": None,
            "est_post_price": 1.0,
            "est_profit_gross": 0.8,
            "est_profit_ibkr": 0.0,
            "profit_gross": None,
            "profit_ibkr": None,
        }

    with patch("sec_tender_offers.reverse_splits.search_efts_filings", return_value=fake_hits), patch(
        "sec_tender_offers.reverse_splits.parse_reverse_split_filing", side_effect=fake_parse
    ):
        payload, brand_new = scan_reverse_split_roundups(
            identity="Test test@example.com",
            listed_by_cik=listed,
            start_date=date(2026, 12, 26),
            end_date=date(2026, 12, 28),
            existing_path=tmp_path / "reverse_splits.json",
            pricing_fetcher=fake_pricing,
            today=date(2026, 12, 28),
        )

    assert payload["count"] == 2
    assert len(brand_new) == 2

    alerts, seen = filter_alertable_reverse_splits(
        payload["events"], seen_accessions=set(), min_profit_usd=5.0, today=date(2026, 12, 28)  # type: ignore[arg-type]
    )
    assert [a.ticker for a in alerts] == ["ALPH"]
    assert alerts[0].est_profit_gross == 9.5
    assert alerts[0].rounding_level == "BENEFICIAL"

    # Skip alerting once effective_date <= today (already post-split day)
    alerts_late, _ = filter_alertable_reverse_splits(
        payload["events"], seen_accessions=set(), min_profit_usd=5.0, today=date(2027, 1, 4)  # type: ignore[arg-type]
    )
    assert alerts_late == []

    # Deduplicated on second pass
    alerts2, _ = filter_alertable_reverse_splits(
        payload["events"], seen_accessions=seen, min_profit_usd=5.0  # type: ignore[arg-type]
    )
    assert alerts2 == []

    # Telegram HTML includes reverse split alert cleanly
    msg = _format_intraday_telegram_html([], [], [], reverse_splits=alerts)
    assert "Reverse Split Round-Up" in msg
    assert "ALPH" in msg
    assert "Beneficial Owner" in msg


def test_web_pages_have_cross_navigation_and_reverse_split_assets(tmp_path: Path) -> None:
    idx_html = render_index_html()
    rs_html = render_reverse_splits_html()
    assert 'href="reverse-splits.html"' in idx_html
    assert 'href="index.html"' in rs_html
    assert "reverse-splits.js?v=" in rs_html

    write_reverse_splits_site_assets(tmp_path)
    assert (tmp_path / "reverse-splits.html").is_file()
    assert (tmp_path / "reverse-splits.js").is_file()
    assert (tmp_path / "styles.css").is_file()
    data = json.loads((tmp_path / "data" / "reverse_splits.json").read_text(encoding="utf-8"))
    assert data["events"] == []
