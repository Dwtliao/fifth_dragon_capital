"""Fetch SPX daily history into the private archive with provenance sidecars. The repository never stores the data."""

import argparse
import csv
import hashlib
import json
import logging
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cycle_research import sessions
from cycle_research.history import DEFAULT_ARCHIVE
from cycle_research.registry import MARKET_TZ, iso_date, require

YAHOO = {"provider": "Yahoo Finance ^GSPC (yfinance), daily unadjusted OHLC",
         "source_url": "https://finance.yahoo.com/quote/%5EGSPC/history/",
         "parameters": {"interval": "1d", "auto_adjust": False}}
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500&cosd={start}&coed={end}"
FRED = {"provider": "FRED SP500 (S&P Dow Jones Indices), daily close only", "source_url": "https://fred.stlouisfed.org/series/SP500"}
LICENSE = "Private archive only. Provider terms may restrict redistribution; do not commit or share this extract."


def fetch_yahoo(start, through):
    import yfinance as yf

    frame = yf.Ticker("^GSPC").history(start=start.isoformat(), end=(through + timedelta(days=1)).isoformat(),
                                       interval="1d", auto_adjust=False, raise_errors=True, timeout=30)
    rows = []
    for stamp, row in frame.iterrows():
        day = stamp.tz_convert(MARKET_TZ).date() if stamp.tzinfo else stamp.date()
        if day > through or any(row[k] != row[k] for k in ("Open", "High", "Low", "Close")):
            continue
        rows.append(["SPX", day.isoformat(), *(f"{row[k]:.2f}" for k in ("Open", "High", "Low", "Close"))])
    return ["instrument", "date", "open", "high", "low", "close"], rows


def fetch_fred(start, through):
    # Python's bundled TLS roots are unavailable here, so curl performs the verified request.
    text = subprocess.run(["curl", "-fsS", "--max-time", "60", FRED_URL.format(start=start, end=through)],
                          check=True, capture_output=True, text=True).stdout
    rows = [[day, value] for day, value in list(csv.reader(text.splitlines()))[1:] if value not in ("", ".") and day <= through.isoformat()]
    return ["date", "close"], rows


def write_extract(directory, stem, header, rows, meta, retrieved_at):
    path = directory / f"{stem}.csv"
    require(not path.exists(), f"{path} exists; archived extracts are immutable")
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
    days = [row[header.index("date")] for row in rows]
    sidecar = {"filename": path.name, **meta, "retrieved_at": retrieved_at,
               "coverage": {"first": days[0], "last": days[-1], "rows": len(rows)},
               "csv_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "license": LICENSE}
    path.with_suffix(".json").write_text(json.dumps(sidecar, indent=2) + "\n", encoding="utf-8")
    for written in (path, path.with_suffix(".json")):
        written.chmod(0o600)  # match the private archive's owner-only permissions
    return path, sidecar


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=iso_date, default=iso_date("2019-01-01"))
    parser.add_argument("--archive-dir", type=Path, default=DEFAULT_ARCHIVE)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        now = datetime.now(timezone.utc)
        through = sessions.completed_through(now.astimezone(MARKET_TZ).date(), now)
        args.archive_dir.mkdir(parents=True, exist_ok=True)
        retrieved = now.astimezone(MARKET_TZ).isoformat(timespec="seconds")
        for stem, meta, fetch in ((f"{through}-yahoo-spx-ohlc", YAHOO, fetch_yahoo), (f"{through}-fred-sp500-close", FRED, fetch_fred)):
            header, rows = fetch(args.start, through)
            require(rows, f"{stem}: provider returned no completed sessions")
            path, sidecar = write_extract(args.archive_dir, stem, header, rows, meta, retrieved)
            logging.info("%s: %d rows %s to %s, sha256 %s", path.name, len(rows), sidecar["coverage"]["first"],
                         sidecar["coverage"]["last"], sidecar["csv_sha256"][:12])
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        logging.error("Archiving failed: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
