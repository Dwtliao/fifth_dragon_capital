"""Completed SPX index OHLC from Yahoo Finance or a sourced local extract."""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from . import sessions
from .registry import MARKET_TZ, iso_date, number, read_rows, require

BAR_FIELDS = "instrument date open high low close".split()
YAHOO_SOURCE = "Yahoo Finance ^GSPC (yfinance, daily unadjusted OHLC)"


@dataclass(frozen=True)
class Bar:
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


def bars_from_rows(rows, through):
    bars = {}
    for row in rows:
        require(row["instrument"] == "SPX", "Every OHLC row must identify the SPX index")
        day = iso_date(row["date"])
        if day > through:
            continue
        require(day in sessions.POSITIONS, f"{day}: OHLC on a non-session or outside the verified calendar")
        require(day not in bars, f"{day}: duplicate OHLC session")
        bar = Bar(*(number(row[field]) for field in BAR_FIELDS[2:]))
        require(0 < bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high,
                f"{day}: invalid OHLC price bounds")
        bars[day] = bar
    return bars


def read_ohlc(path, through):
    return bars_from_rows(read_rows(path, BAR_FIELDS), through)


def fetch_spx(start, through):
    import yfinance as yf

    try:
        frame = yf.Ticker("^GSPC").history(start=start.isoformat(), end=(through + timedelta(days=1)).isoformat(),
                                          interval="1d", auto_adjust=False, raise_errors=True, timeout=10)
    except Exception as exc:
        raise ValueError(f"Yahoo Finance SPX download failed: {exc}. A sourced SPX OHLC CSV can be used instead.") from exc
    if frame.empty:
        return {}
    rows = []
    for stamp, row in frame.iterrows():
        day = stamp.tz_convert(MARKET_TZ).date() if stamp.tzinfo else stamp.date()
        if any(row[field] != row[field] for field in ("Open", "High", "Low", "Close")):
            continue  # The evaluator reports this expected session as missing.
        rows.append({"instrument": "SPX", "date": day.isoformat(),
                     **{field: f"{row[field.title()]:.2f}" for field in BAR_FIELDS[2:]}})
    return bars_from_rows(rows, through)
