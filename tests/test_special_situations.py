import datetime as dt
import json
from pathlib import Path
from unittest.mock import patch

from sec_tender_offers.efts import EftsHit
from sec_tender_offers.intraday import _format_intraday_telegram_html
from sec_tender_offers.market import ListedSecurity
from sec_tender_offers.special_situations import (
    CVR_MILESTONE_ACHIEVED_QUERY,
    CVR_OPA_QUERY,
    INSIDER_BUY_QUERIES,
    SPINOFF_QUERY,
    collect_special_situation_alerts,
    parse_cvr_terms_from_text,
    scan_cvr_mergers,
    scan_insider_buys,
    scan_spinoffs,
)
from sec_tender_offers.web import render_index_html, render_reverse_splits_html, write_reverse_splits_site_assets


def test_special_situation_efts_queries_avoid_unsupported_syntax() -> None:
    for q in (CVR_OPA_QUERY, CVR_MILESTONE_ACHIEVED_QUERY, *INSIDER_BUY_QUERIES, SPINOFF_QUERY):
        assert " AND " not in q
        assert "(" not in q
        assert ")" not in q


def test_parse_cvr_terms_extracts_cash_and_cvr_cap() -> None:
    txt = (
        "Stockholders will receive $12.50 per share in cash, plus one non-transferable "
        "contingent value right (CVR) representing the right to receive up to $3.00 in cash "
        "upon FDA approval."
    )
    cash, cvr, snip = parse_cvr_terms_from_text(txt)
    assert cash == 12.50
    assert cvr == 3.00
    assert "12.50" in snip


def test_scan_cvr_insiders_spinoffs_and_alerts(tmp_path: Path) -> None:
    listed = {
        "0001000001": ListedSecurity("0001000001", "BioTarget Inc.", "BIOT", "Nasdaq"),
        "0001000002": ListedSecurity("0001000002", "InsiderCo Corp", "INSD", "NYSE"),
        "0001000003": ListedSecurity("0001000003", "SpinNew Co", "SPNW", "Nasdaq"),
    }

    # 1. CVR Merger (trading at $9.95 vs $10.00 cash -> is_free_cvr = True!)
    cvr_hits = {
        "0001-26-100001": EftsHit("0001-26-100001", "SC TO-T", "2026-12-20", ("0001000001",), "BioTarget Inc.")
    }
    ms_hits = {
        "0001-26-999999": EftsHit("0001-26-999999", "8-K", "2026-11-10", ("0009999999",), "PriorBio Corp")
    }

    def fake_cvr_efts(identity, query, forms, start_date, end_date):
        return ms_hits if "8-K" in forms else cvr_hits

    fake_yahoo_biot = {
        "BIOT": ([(dt.date(2026, 12, 21), 9.95), (dt.date(2026, 12, 28), 9.95)], 9.95),
    }

    with patch("sec_tender_offers.special_situations.search_efts_filings", side_effect=fake_cvr_efts), patch(
        "sec_tender_offers.special_situations._fetch_cvr_filing_terms", return_value=(10.0, 2.5, "$10.00 in cash plus CVR")
    ), patch("sec_tender_offers.special_situations.prefetch_yahoo_map", return_value=fake_yahoo_biot):
        cvr_payload, _ = scan_cvr_mergers(
            "Test test@example.com",
            listed,
            dt.date(2026, 12, 1),
            dt.date(2026, 12, 28),
            today=dt.date(2026, 12, 28),
        )

    assert cvr_payload["active_count"] == 1
    assert cvr_payload["free_cvr_active_count"] == 1
    assert cvr_payload["milestones_achieved_companies"] == 1
    ev0 = cvr_payload["events"][0]  # type: ignore[index]
    assert ev0["is_free_cvr"] is True
    assert ev0["implied_cvr_cost"] == -0.05

    # 2. Insider 30d active window
    ins_hits = {
        "0001-26-200001": EftsHit("0001-26-200001", "4", "2026-12-20", ("0001000002",), "InsiderCo Corp"),
    }
    fake_yahoo_ins = {
        "INSD": ([(dt.date(2026, 12, 21), 5.0), (dt.date(2026, 12, 28), 5.5)], 5.5),
        "SPY": ([(dt.date(2026, 12, 21), 600.0), (dt.date(2026, 12, 28), 606.0)], 606.0),
    }
    with patch("sec_tender_offers.special_situations.search_efts_filings", return_value=ins_hits), patch(
        "sec_tender_offers.special_situations.prefetch_yahoo_map", return_value=fake_yahoo_ins
    ):
        ins_payload, _ = scan_insider_buys(
            "Test test@example.com",
            listed,
            dt.date(2026, 12, 1),
            dt.date(2026, 12, 28),
            today=dt.date(2026, 12, 28),
        )
    assert ins_payload["active_count"] == 1
    ins0 = ins_payload["events"][0]  # type: ignore[index]
    assert ins0["return_pct"] == 10.0
    assert ins0["pnl_1000"] == 100.0

    # 3. Spin-off waiting Day +7
    sp_hits = {
        "0001-26-300001": EftsHit("0001-26-300001", "8-K", "2026-12-26", ("0001000003",), "SpinNew Co"),
    }
    fake_yahoo_sp = {
        "SPNW": ([(dt.date(2026, 12, 26), 20.0), (dt.date(2026, 12, 28), 18.0)], 18.0),
        "SPY": ([(dt.date(2026, 12, 26), 605.0), (dt.date(2026, 12, 28), 606.0)], 606.0),
    }
    with patch("sec_tender_offers.special_situations.search_efts_filings", return_value=sp_hits), patch(
        "sec_tender_offers.special_situations.prefetch_yahoo_map", return_value=fake_yahoo_sp
    ):
        sp_payload, _ = scan_spinoffs(
            "Test test@example.com",
            listed,
            dt.date(2026, 12, 1),
            dt.date(2026, 12, 28),
            today=dt.date(2026, 12, 28),
        )
    assert sp_payload["active_count"] == 1
    assert sp_payload["events"][0]["status"] == "WAITING_DAY7"  # type: ignore[index]

    # 4. Collect & format Telegram alerts across all 3
    alerts, seen = collect_special_situation_alerts(
        cvr_payload["events"],  # type: ignore[arg-type]
        ins_payload["events"],  # type: ignore[arg-type]
        sp_payload["events"],  # type: ignore[arg-type]
    )
    assert [a.ticker for a in alerts] == ["BIOT", "INSD", "SPNW"]
    assert collect_special_situation_alerts(
        cvr_payload["events"], ins_payload["events"], sp_payload["events"], seen_accessions=seen  # type: ignore[arg-type]
    )[0] == []

    tg = _format_intraday_telegram_html([], [], [], special_situations=alerts)
    assert "CVR GRATIS" in tg
    assert "INSD" in tg
    assert "SPNW" in tg


def test_all_five_pages_render_and_link_each_other(tmp_path: Path) -> None:
    write_reverse_splits_site_assets(tmp_path)
    expected_pages = [
        "index.html",
        "reverse-splits.html",
        "cvr-mergers.html",
        "insider-buys.html",
        "spinoffs.html",
    ]
    for page in expected_pages:
        p = tmp_path / page
        assert p.is_file(), f"Missing {page}"
        html = p.read_text(encoding="utf-8")
        for target in expected_pages:
            assert f'href="{target}"' in html

    for json_file in ("cvr_mergers.json", "insider_buys.json", "spinoffs.json"):
        d = json.loads((tmp_path / "data" / json_file).read_text(encoding="utf-8"))
        assert "events" in d
