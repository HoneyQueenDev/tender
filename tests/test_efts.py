from sec_tender_offers.efts import _base_forms_for_efts, analyze_odd_lot_text


def test_base_forms_for_efts_deduplicates_amendments() -> None:
    assert _base_forms_for_efts(["SC TO-I", "SC TO-I/A", "SC TO-T", "SC TO-T/A"]) == [
        "SC TO-I",
        "SC TO-T",
    ]


def test_analyze_odd_lot_text_detects_priority() -> None:
    html = "<p>The Company will give Odd Lot Priority to holders of fewer than 100 shares.</p>"
    status, snippet = analyze_odd_lot_text(html)
    assert status == "priority_likely"
    assert "Odd Lot Priority" in snippet


def test_analyze_odd_lot_text_detects_exclusion() -> None:
    html = "<p>There is no odd lot priority provision in this Offer.</p>"
    status, snippet = analyze_odd_lot_text(html)
    assert status == "no_odd_lot_excluded"
    assert "no odd lot priority" in snippet.lower()


def test_analyze_odd_lot_text_not_found() -> None:
    assert analyze_odd_lot_text("<p>Standard tender offer text.</p>") == ("not_found", "")
