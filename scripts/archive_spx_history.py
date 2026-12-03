"""Fetch SPX daily history into the private archive with provenance sidecars. The repository never stores the data."""

import argparse
import csv
import hashlib
import io
import json
import logging
import os
import re
import secrets
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cycle_research import sessions
from cycle_research.history import DEFAULT_ARCHIVE, read_sidecar, require_private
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


def write_private(path, text):
    """Create a file that is owner-only from its first byte."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())


def quarantine_incomplete(path, sidecar_path):
    """Move aside a half-published pair so a retry can proceed. Nothing is deleted."""
    if path.exists() != sidecar_path.exists():
        for orphan in (path, sidecar_path):
            if orphan.exists():
                target = orphan.with_name(orphan.name + ".incomplete")
                for counter in range(2, 100):
                    if not target.exists():
                        break
                    target = orphan.with_name(f"{orphan.name}.incomplete{counter}")
                orphan.rename(target)
                logging.warning("Moved incomplete archive file aside: %s", target.name)


def write_extract(directory, stem, header, rows, meta, retrieved_at, requested):
    """Publish a CSV and its sidecar atomically and exclusively. The sidecar's arrival marks a complete extract."""
    directory = Path(directory)
    require_private(directory)
    path = directory / f"{stem}.csv"
    sidecar_path = path.with_suffix(".json")
    temporaries = [directory / f".tmp-{path.name}.partial", directory / f".tmp-{sidecar_path.name}.partial"]
    for stale in temporaries:
        stale.unlink(missing_ok=True)
    quarantine_incomplete(path, sidecar_path)
    require(not path.exists() and not sidecar_path.exists(), f"{path} exists; archived extracts are immutable")
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    text = buffer.getvalue()
    days = [row[header.index("date")] for row in rows]
    sidecar = {"filename": path.name, **meta, "retrieved_at": retrieved_at, "requested": requested,
               "coverage": {"first": days[0], "last": days[-1], "rows": len(rows)},
               "csv_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "license": LICENSE}
    try:
        write_private(temporaries[0], text)
        write_private(temporaries[1], json.dumps(sidecar, indent=2) + "\n")
        os.link(temporaries[0], path)  # atomic, and fails if the name already exists
        os.link(temporaries[1], sidecar_path)
    finally:
        for temporary in temporaries:
            temporary.unlink(missing_ok=True)
    return path, sidecar


def archive_provider(directory, stem, meta, fetch, start, through, retrieved, requested):
    """Archive one provider, or verify and reuse a complete archive of the same requested window.

    A retry after a partial run therefore skips the providers that already succeeded. A complete archive that
    fails its hash, or was made for a different window, stops the run and is never modified.
    """
    path = directory / f"{stem}.csv"
    if path.exists() and path.with_suffix(".json").exists():
        sidecar = read_sidecar(path)  # verifies the filename and the file hash
        require(sidecar.get("requested") == requested,
                f"{path.name} was archived for {sidecar.get('requested')}, not {requested}. Archived extracts are immutable, "
                "so use a new window or a new day")
        logging.info("%s: reusing the verified archive (sha256 %s)", path.name, sidecar["csv_sha256"][:12])
        return path, sidecar
    header, rows = fetch(start, through)
    require(rows, f"{stem}: provider returned no completed sessions")
    path, sidecar = write_extract(directory, stem, header, rows, meta, retrieved, requested)
    logging.info("%s: %d rows %s to %s, sha256 %s", path.name, len(rows), sidecar["coverage"]["first"],
                 sidecar["coverage"]["last"], sidecar["csv_sha256"][:12])
    return path, sidecar


def retrieval_tag(value):
    if not re.fullmatch(r"[A-Za-z0-9]{1,32}", value):
        raise argparse.ArgumentTypeError("a retrieval tag is 1 to 32 letters or digits")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=iso_date, default=iso_date("2019-01-01"))
    parser.add_argument("--archive-dir", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--new-retrieval", nargs="?", const="auto", type=retrieval_tag, metavar="TAG",
                        help="Fetch again into new extracts instead of reusing the archive for this window, for example after a "
                             "provider backfills an incomplete snapshot. The tag names the extracts and defaults to the retrieval time plus a random suffix. "
                             "Re-run with the same tag to continue after a partial failure. Earlier extracts are never modified.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        now = datetime.now(timezone.utc)
        through = sessions.completed_through(now.astimezone(MARKET_TZ).date(), now)
        require_private(args.archive_dir)
        args.archive_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        requested = {"start": args.start.isoformat(), "through": through.isoformat()}
        retrieved = now.astimezone(MARKET_TZ).isoformat(timespec="seconds")
        tag = args.new_retrieval
        if tag == "auto":
            tag = now.strftime("r%Y%m%dT%H%M%SZ") + secrets.token_hex(3)  # unique even within one second
        if tag:
            logging.info("New retrieval tag %s. After a failure, re-run with --new-retrieval %s to continue this retrieval", tag, tag)
        label = f"{through}-{tag}" if tag else str(through)
        providers = ((f"{label}-yahoo-spx-ohlc", YAHOO, fetch_yahoo), (f"{label}-fred-sp500-close", FRED, fetch_fred))
        for stem, meta, fetch in providers:
            meta = {**meta, "retrieval_tag": tag} if tag else meta
            archive_provider(args.archive_dir, stem, meta, fetch, args.start, through, retrieved, requested)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        logging.error("Archiving failed: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
