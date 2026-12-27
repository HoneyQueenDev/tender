import csv
import json
from pathlib import Path

from sec_tender_offers.web import build_static_site


def test_build_static_site_generates_docs_and_json(tmp_path: Path) -> None:
    csv_path = tmp_path / "ofertas_resumen.csv"
    fieldnames = [
        "company_name",
        "ticker",
        "exchange",
        "cik",
        "status",
        "expiration_date",
        "days_remaining",
        "security_type",
        "offer_type",
        "offer_price_min",
        "offer_price_max",
        "final_repurchase_price",
        "odd_lot_priority",
        "market_price_current",
        "market_price_at_announcement",
        "capital_99_shares",
        "profit_99_min",
        "profit_99_max",
        "return_pct_min",
        "return_pct_max",
        "latest_filing_date",
        "latest_form",
        "first_sc_to_i_date",
        "filing_count",
        "alert_flags",
        "local_dir",
        "notes",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerow(
            {
                "company_name": "GRAN TIERRA ENERGY INC.",
                "ticker": "GTE",
                "exchange": "NYSE",
                "cik": "0001273441",
                "status": "OPEN",
                "expiration_date": "2027-01-19",
                "days_remaining": "23",
                "security_type": "Common Stock",
                "offer_type": "Modified Dutch Auction",
                "offer_price_min": "9.95",
                "offer_price_max": "10.95",
                "final_repurchase_price": "",
                "odd_lot_priority": "YES",
                "market_price_current": "9.95",
                "market_price_at_announcement": "9.73",
                "capital_99_shares": "985.05",
                "profit_99_min": "0.0",
                "profit_99_max": "99.0",
                "return_pct_min": "0.0",
                "return_pct_max": "10.05",
                "latest_filing_date": "2026-12-18",
                "latest_form": "SC TO-I",
                "first_sc_to_i_date": "2026-12-18",
                "filing_count": "1",
                "alert_flags": "OPEN,POSITIVE_SPREAD",
                "local_dir": "downloads/GTE",
                "notes": "",
            }
        )

    site_dir = tmp_path / "docs"
    build_static_site(csv_path, site_dir=site_dir)

    assert (site_dir / "index.html").is_file()
    assert (site_dir / "styles.css").is_file()
    assert (site_dir / "app.js").is_file()
    assert (site_dir / ".nojekyll").is_file()

    index_html = (site_dir / "index.html").read_text(encoding="utf-8")
    app_js = (site_dir / "app.js").read_text(encoding="utf-8")
    assert 'id="summaryTable"' in index_html
    assert "renderMonthlySummary" in app_js

    payload = json.loads((site_dir / "data" / "offers.json").read_text(encoding="utf-8"))
    assert payload["stats"]["open_odd_lot"] == 1
    assert payload["offers"][0]["ticker"] == "GTE"
    assert payload["offers"][0]["offer_price_display"] == "$9.95 – $10.95 (Rango)"
    assert payload["offers"][0]["start_date"] == "2026-12-18"
    assert payload["offers"][0]["expiration_date"] == "2027-01-19"

    # Verify pending_ai.json lists the unanalyzed open offer
    pending = json.loads((site_dir / "data" / "pending_ai.json").read_text(encoding="utf-8"))
    assert [p["offer_key"] for p in pending["pending"]] == ["GTE_2026-12-18"]

    # Add external AI override and rebuild: override persists and removes offer from pending_ai.json
    (site_dir / "data" / "ai_overrides.json").write_text(
        json.dumps(
            {
                "GTE_2026-12-18": {
                    "ai_rating": "Atractiva",
                    "ai_summary": "Sin condicion de financiacion.",
                    "expiration_date": "2027-01-20",
                }
            }
        ),
        encoding="utf-8",
    )
    build_static_site(csv_path, site_dir=site_dir)
    payload2 = json.loads((site_dir / "data" / "offers.json").read_text(encoding="utf-8"))
    assert payload2["offers"][0]["ai_analyzed"] is True
    assert payload2["offers"][0]["ai_rating"] == "Atractiva"
    assert payload2["offers"][0]["expiration_date"] == "2027-01-20"
    pending2 = json.loads((site_dir / "data" / "pending_ai.json").read_text(encoding="utf-8"))
    assert pending2["pending"] == []
