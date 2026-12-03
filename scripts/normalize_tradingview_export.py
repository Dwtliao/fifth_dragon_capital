"""Archive a TradingView SPX daily export byte-for-byte and write a normalized OHLC extract, both privately.

The export is a manual chart download kept for reconciliation. It must not feed scripted research outcomes unless the
owner confirms TradingView's terms allow it. Nothing is written inside the repository checkout.
"""

import argparse
import csv
import hashlib
import io
import logging
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cycle_research import sessions
from cycle_research.archive_io import LICENSE, publish_pair
from cycle_research.history import DEFAULT_ARCHIVE, OHLC_FIELDS, normalize_tradingview, read_sidecar, require_private
from cycle_research.registry import MARKET_TZ, iso_date, require

PROVIDER = "TradingView (manual chart CSV export)"
CHART_URL = "https://www.tradingview.com/symbols/SPX/?exchange=SP"
EXPORT_URL = "https://www.tradingview.com/support/solutions/43000537255-how-to-export-chart-data/"
NOTE = (" Retained privately for reconciliation with the owner's approval. TradingView restricts automated and non-display use, so this "
        "file must not feed scripted research outcomes without confirmed permission.")


def aware_timestamp(value):
    moment = datetime.fromisoformat(value)
    if moment.utcoffset() is None:
        raise argparse.ArgumentTypeError("a retrieval time needs a timezone offset")
    return moment


def reuse_if_archived(directory, stem, check):
    """The path of a complete archived extract that `check(sidecar)` accepts, else None. A mismatch stops the run."""
    path = directory / f"{stem}.csv"
    if path.exists() and path.with_suffix(".json").exists():
        sidecar = read_sidecar(path)
        require(check(sidecar), f"{path.name} is archived for different input. Archived extracts are immutable")
        logging.info("%s: reusing the verified archive (sha256 %s)", path.name, sidecar["csv_sha256"][:12])
        return path, sidecar
    return None


def archive_export(source, directory, retrieved, evidence, through=None, source_url=CHART_URL):
    raw = Path(source).read_bytes()
    require_private(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    completed = sessions.completed_through(retrieved.astimezone(MARKET_TZ).date(), retrieved)  # always derived from the retrieval time
    if through is not None:
        require(through <= completed, f"--through {through} is beyond the last session completed at retrieval ({completed}); "
                                      "an unfinished bar cannot be admitted")
    rows, summary = normalize_tradingview(raw, through or completed)
    window = {"start": summary["first"], "through": summary["last"]}
    coverage = {"first": summary["first"], "last": summary["last"], "rows": summary["rows"]}
    shared = {"provider": PROVIDER, "symbol": "SP:SPX", "interval": "1D", "source_url": source_url, "export_instructions": EXPORT_URL,
              "retrieved_at": retrieved.isoformat(timespec="seconds"), "retrieved_at_evidence": evidence, "requested": window,
              "requested_note": "A manual export has no request parameters, so the exported range is declared as requested."}
    digest = hashlib.sha256(raw).hexdigest()
    original_stem, normalized_stem = f"{summary['last']}-tradingview-sp-spx-1d-original", f"{summary['last']}-tradingview-spx-ohlc"

    original = reuse_if_archived(directory, original_stem, lambda sidecar: sidecar["csv_sha256"] == digest)
    if original is None:
        original = publish_pair(directory, original_stem, raw, lambda name, sha: {
            "filename": name, **shared, "original_download": True, "original_filename": Path(source).name,
            "coverage": coverage, "csv_sha256": sha, "license": LICENSE + NOTE})
        logging.info("%s: archived byte-for-byte, sha256 %s", original[0].name, digest[:12])
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(OHLC_FIELDS)
    writer.writerows(rows)
    normalized = reuse_if_archived(directory, normalized_stem, lambda sidecar: sidecar["derived_from"]["sha256"] == digest)
    if normalized is None:
        normalization = {"ignored_columns": summary["ignored_columns"], "repeated_headers": summary["repeated_headers"],
                         "fields_beyond_two_decimals": summary["fields_beyond_two_decimals"],
                         "known_closures_confirmed": summary["known_closures_confirmed"],
                         "rules": "Dates are the export's ISO day labels used directly as session dates. Prices keep their printed "
                                  "precision. Sessions were checked against the holiday rules."}
        normalized = publish_pair(directory, normalized_stem, buffer.getvalue().encode("utf-8"), lambda name, sha: {
            "filename": name, **shared, "derived_from": {"filename": original[0].name, "sha256": digest},
            "normalization": normalization, "coverage": coverage, "csv_sha256": sha, "license": LICENSE + NOTE})
        logging.info("%s: %d sessions %s to %s, sha256 %s", normalized[0].name, summary["rows"], summary["first"], summary["last"],
                     normalized[1]["csv_sha256"][:12])
    return original, normalized, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="The downloaded TradingView CSV")
    parser.add_argument("--archive-dir", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--retrieved-at", type=aware_timestamp, help="When the file was downloaded, with a timezone offset")
    parser.add_argument("--retrieved-evidence", help="What supports --retrieved-at. Required with it")
    parser.add_argument("--through", type=iso_date, help="Expected last session. Defaults to the last session completed at retrieval and cannot be later than it")
    args = parser.parse_args()
    if bool(args.retrieved_at) != bool(args.retrieved_evidence):
        parser.error("--retrieved-at and --retrieved-evidence go together")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if args.retrieved_at:
            retrieved, evidence = args.retrieved_at, args.retrieved_evidence
        else:
            retrieved = datetime.fromtimestamp(args.input.stat().st_mtime).astimezone()
            evidence = "estimated from the downloaded file's modification time"
            logging.warning("No retrieval time given; using the file modification time %s as an estimate", retrieved.isoformat(timespec="seconds"))
        archive_export(args.input, args.archive_dir, retrieved, evidence, args.through)
    except (OSError, ValueError, KeyError) as exc:
        logging.error("Normalization failed: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
