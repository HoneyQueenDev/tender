from pathlib import Path

from sec_tender_offers.cli import main


def test_presets_command(capsys) -> None:
    exit_code = main(["presets"])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "sc-to-i" in captured.out
    assert "all-tender-offers" in captured.out


def test_missing_identity_returns_error(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.delenv("EDGAR_IDENTITY", raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.chdir(tmp_path)
    exit_code = main(["search", "--start-year", "2024", "--end-year", "2024"])
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "EDGAR_IDENTITY" in captured.err or "identidad" in captured.err.lower()
