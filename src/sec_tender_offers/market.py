"""SEC listed company/exchange lookup and stock price helpers."""

from __future__ import annotations

import datetime as dt
import gzip
import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

SEC_TICKERS_EXCHANGE_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
DEFAULT_EXCHANGE_CACHE = Path(".cache") / "company_tickers_exchange.json"
_CACHE_TTL_SECONDS = 24 * 3600


@dataclass(frozen=True)
class ListedSecurity:
    cik: str
    name: str
    ticker: str
    exchange: str


def _fetch_json(url: str, headers: dict[str, str], timeout: float = 25.0) -> dict:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))


def load_listed_securities(
    identity: str,
    cache_path: Path = DEFAULT_EXCHANGE_CACHE,
    refresh: bool = False,
) -> dict[str, list[ListedSecurity]]:
    """Return mapping of 10-digit CIK -> list of ListedSecurity (ticker, exchange)."""
    data: dict | None = None
    if (
        not refresh
        and cache_path.is_file()
        and (time.time() - cache_path.stat().st_mtime) < _CACHE_TTL_SECONDS
    ):
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            data = None

    if data is None:
        logger.info("Descargando registro oficial de tickers/bolsas SEC...")
        data = _fetch_json(
            SEC_TICKERS_EXCHANGE_URL,
            headers={
                "User-Agent": identity,
                "Accept": "application/json",
                "Accept-Encoding": "gzip, deflate",
            },
        )
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(data), encoding="utf-8")

    by_cik: dict[str, list[ListedSecurity]] = {}
    for row in data.get("data", []):
        if len(row) < 4:
            continue
        cik_raw, name, ticker, exchange = row[0], row[1], row[2], row[3]
        if not ticker or not exchange:
            continue
        cik_str = str(cik_raw).zfill(10)
        by_cik.setdefault(cik_str, []).append(
            ListedSecurity(
                cik=cik_str,
                name=str(name or ""),
                ticker=str(ticker).strip().upper(),
                exchange=str(exchange).strip(),
            )
        )
    return by_cik


def pick_primary_listing(
    listings: list[ListedSecurity],
    allowed_exchanges: set[str] | None = None,
) -> ListedSecurity | None:
    """Pick the primary common-stock ticker (avoiding preferred/notes suffixes when possible)."""
    if not listings:
        return None
    filtered = listings
    if allowed_exchanges:
        ex_upper = {e.strip().upper() for e in allowed_exchanges}
        filtered = [item for item in listings if item.exchange.upper() in ex_upper]
        if not filtered:
            return None

    # Prefer shortest ticker without '-' or extra class letters (e.g. RWT over RWT-PA / RWTS)
    ranked = sorted(
        filtered,
        key=lambda item: ("-" in item.ticker, len(item.ticker), item.ticker),
    )
    return ranked[0]


def fetch_yahoo_prices(
    ticker: str,
    target_date: str | None = None,
    timeout: float = 15.0,
) -> tuple[float | None, float | None]:
    """Return (unadjusted_close_on_or_after_target_date, current_market_price) from Yahoo Finance."""
    if not ticker:
        return (None, None)

    if target_date:
        d = dt.date.fromisoformat(target_date)
        p1 = int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp()) - 86400 * 3
        p2 = int(dt.datetime.now(dt.timezone.utc).timestamp()) + 86400
        url = (
            f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
            f"?period1={p1}&period2={p2}&interval=1d&events=splits"
        )
    else:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range=5d&interval=1d"

    try:
        data = _fetch_json(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=timeout)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as exc:
        logger.debug("No se pudo obtener precio Yahoo para %s: %s", ticker, exc)
        return (None, None)

    results = data.get("chart", {}).get("result")
    if not results:
        return (None, None)

    result = results[0]
    meta = result.get("meta", {})
    raw_cur = meta.get("regularMarketPrice")
    cur_price = round(float(raw_cur), 4) if raw_cur is not None else None

    date_close: float | None = None
    if target_date:
        timestamps = result.get("timestamp", [])
        closes = result.get("indicators", {}).get("quote", [{}])[0].get("close", [])
        splits = result.get("events", {}).get("splits", {})
        trade_ts: int | None = None
        adj_close: float | None = None
        for ts, close in zip(timestamps, closes):
            if close is None:
                continue
            day_str = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).date().isoformat()
            if day_str >= target_date:
                trade_ts = int(ts)
                adj_close = float(close)
                break
        if adj_close is not None and trade_ts is not None:
            factor = 1.0
            for sp in splits.values():
                sp_date = sp.get("date", 0)
                if sp_date > trade_ts:
                    num = float(sp.get("numerator", 1))
                    den = float(sp.get("denominator", 1))
                    if den > 0:
                        factor *= num / den
            date_close = round(adj_close * factor, 4)

    return (date_close, cur_price)
