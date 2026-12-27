import csv
from datetime import date
from pathlib import Path

from sec_tender_offers.analyzer import (
    OfferSummary,
    _extract_expiration_date,
    _extract_odd_lot_priority,
    _extract_offer_pricing,
    _extract_security_type,
    load_pruned_accessions,
    prune_closed_filings,
)
from sec_tender_offers.market import ListedSecurity, pick_primary_listing


def test_pick_primary_listing_prefers_shortest_common_ticker() -> None:
    listings = [
        ListedSecurity(cik="0000930236", name="Redwood", ticker="RWT-PA", exchange="NYSE"),
        ListedSecurity(cik="0000930236", name="Redwood", ticker="RWTS", exchange="NYSE"),
        ListedSecurity(cik="0000930236", name="Redwood", ticker="RWT", exchange="NYSE"),
    ]
    picked = pick_primary_listing(listings, allowed_exchanges={"NYSE"})
    assert picked is not None
    assert picked.ticker == "RWT"
    assert pick_primary_listing(listings, allowed_exchanges={"Nasdaq"}) is None


def test_extract_offer_pricing_and_expiration() -> None:
    text = (
        "GRAN TIERRA ENERGY INC. Offer to Purchase for Cash Shares of its Common Stock "
        "at a Per Share Purchase Price Not Less Than $9.95 Per Share Nor Greater Than $10.95 Per Share. "
        "THE OFFER WILL EXPIRE AT ONE MINUTE AFTER 11:59 P.M. ON JANUARY 19, 2027."
    )
    offer_type, p_min, p_max = _extract_offer_pricing(text)
    assert offer_type == "Modified Dutch Auction"
    assert p_min == 9.95
    assert p_max == 10.95
    assert _extract_expiration_date(text) == date(2027, 1, 19)
    assert _extract_security_type(text) == "Common Stock"


def test_extract_odd_lot_priority_distinguishes_exclusion() -> None:
    excluded = "This tender offer will not have any special pro ration provision for odd-lot tenders."
    assert _extract_odd_lot_priority(excluded, "mentioned") == "NO_PRORATION_APPLIES"

    included = "Subject to odd lot priority for holders of fewer than 100 shares."
    assert _extract_odd_lot_priority(included, "priority_likely") == "YES"


def test_prune_closed_filings_deletes_closed_and_keeps_open(tmp_path: Path) -> None:
    closed_dir = tmp_path / "CLOSED_CO_0000000001" / "2026" / "SC_TO-I" / "2026-03-01_acc-closed"
    open_dir = tmp_path / "OPEN_CO_0000000002" / "2026" / "SC_TO-I" / "2026-12-18_acc-open"
    closed_dir.mkdir(parents=True)
    open_dir.mkdir(parents=True)
    (closed_dir / "doc.htm").write_text("<html>closed</html>", encoding="utf-8")
    (open_dir / "doc.htm").write_text("<html>open</html>", encoding="utf-8")

    manifest = tmp_path / "manifest.csv"
    with manifest.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["date_filed", "form_type", "cik", "company_name", "accession_number", "local_dir"],
        )
        writer.writeheader()
        writer.writerow(
            {
                "date_filed": "2026-03-01",
                "form_type": "SC TO-I",
                "cik": "0000000001",
                "company_name": "CLOSED CO",
                "accession_number": "acc-closed",
                "local_dir": str(closed_dir),
            }
        )
        writer.writerow(
            {
                "date_filed": "2026-12-18",
                "form_type": "SC TO-I",
                "cik": "0000000002",
                "company_name": "OPEN CO",
                "accession_number": "acc-open",
                "local_dir": str(open_dir),
            }
        )

    summaries = [
        OfferSummary(
            company_name="CLOSED CO",
            ticker="CLSD",
            exchange="NYSE",
            cik="0000000001",
            status="CLOSED",
            expiration_date="2026-03-31",
            days_remaining=-270,
            security_type="Common Stock",
            offer_type="Fixed Price",
            offer_price_min=10.0,
            offer_price_max=10.0,
            final_repurchase_price=10.0,
            odd_lot_priority="YES",
            market_price_current=9.5,
            market_price_at_announcement=9.0,
            capital_99_shares=891.0,
            profit_99_min=99.0,
            profit_99_max=99.0,
            return_pct_min=11.11,
            return_pct_max=11.11,
            latest_filing_date="2026-03-01",
            latest_form="SC TO-I",
            first_sc_to_i_date="2026-03-01",
            filing_count=1,
            alert_flags="CLOSED",
            local_dir=str(closed_dir),
        ),
        OfferSummary(
            company_name="OPEN CO",
            ticker="OPEN",
            exchange="Nasdaq",
            cik="0000000002",
            status="OPEN",
            expiration_date="2027-01-19",
            days_remaining=23,
            security_type="Common Stock",
            offer_type="Fixed Price",
            offer_price_min=10.0,
            offer_price_max=10.0,
            final_repurchase_price=None,
            odd_lot_priority="YES",
            market_price_current=9.5,
            market_price_at_announcement=9.5,
            capital_99_shares=940.5,
            profit_99_min=49.5,
            profit_99_max=49.5,
            return_pct_min=5.26,
            return_pct_max=5.26,
            latest_filing_date="2026-12-18",
            latest_form="SC TO-I",
            first_sc_to_i_date="2026-12-18",
            filing_count=1,
            alert_flags="OPEN",
            local_dir=str(open_dir),
        ),
    ]

    pruned_n, freed_b = prune_closed_filings(tmp_path, summaries, manifest)
    assert pruned_n == 1
    assert freed_b > 0
    assert not closed_dir.exists()
    assert open_dir.is_dir()
    assert load_pruned_accessions(tmp_path) == {"acc-closed"}
    assert (tmp_path / "closed_archive.json").is_file()


def test_collect_alert_events_deduplicates_and_detects_extension(tmp_path: Path) -> None:
    from sec_tender_offers.analyzer import collect_alert_events, _save_alert_state

    state_path = tmp_path / "alert_state.json"
    open_offer = OfferSummary(
        company_name="OPEN CO",
        ticker="OPEN",
        exchange="NYSE",
        cik="0000000002",
        status="OPEN",
        expiration_date="2027-01-19",
        days_remaining=20,
        security_type="Common Stock",
        offer_type="Fixed Price",
        offer_price_min=10.0,
        offer_price_max=10.0,
        final_repurchase_price=None,
        odd_lot_priority="YES",
        market_price_current=9.5,
        market_price_at_announcement=9.5,
        capital_99_shares=940.5,
        profit_99_min=49.5,
        profit_99_max=49.5,
        return_pct_min=5.26,
        return_pct_max=5.26,
        latest_filing_date="2026-12-18",
        latest_form="SC TO-I",
        first_sc_to_i_date="2026-12-18",
        filing_count=1,
        alert_flags="OPEN",
        local_dir="",
    )

    # First run -> NUEVA
    events1, state1 = collect_alert_events([open_offer], state_path=state_path)
    assert [(r, s.ticker) for r, s in events1] == [("NUEVA", "OPEN")]
    _save_alert_state(state_path, state1)

    # Second run unchanged -> no spam
    events2, _ = collect_alert_events([open_offer], state_path=state_path)
    assert events2 == []

    # Extended expiration -> EXTENDIDA
    open_offer.expiration_date = "2027-02-25"
    events3, state3 = collect_alert_events([open_offer], state_path=state_path)
    assert [(r, s.ticker) for r, s in events3] == [("EXTENDIDA", "OPEN")]
    _save_alert_state(state_path, state3)

    # Expiring within 3 days -> VENCE PRONTO (only once)
    open_offer.days_remaining = 2
    events4, state4 = collect_alert_events([open_offer], state_path=state_path)
    assert [(r, s.ticker) for r, s in events4] == [("VENCE PRONTO", "OPEN")]
    _save_alert_state(state_path, state4)

    events5, _ = collect_alert_events([open_offer], state_path=state_path)
    assert events5 == []
