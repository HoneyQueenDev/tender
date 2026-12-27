from datetime import date

from sec_tender_offers.analyzer import (
    _extract_expiration_date,
    _extract_odd_lot_priority,
    _extract_offer_pricing,
    _extract_security_type,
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
