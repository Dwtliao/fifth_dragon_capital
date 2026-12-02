"""Validate or append to the local market cycle forecast registry."""

import argparse
import csv
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cycle_research.registry import (
    EVIDENCE_FIELDS, FORECAST_FIELDS, OUTCOME_FIELDS, ROOT, forecast_evidence_digest, load_sources, read_rows,
    validate_registry,
)
from cycle_research.provenance import PROVENANCE_FIELDS, provenance_digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    batches = parser.add_mutually_exclusive_group()
    batches.add_argument("--forecasts", type=Path, help="CSV batch matching the forecast register header")
    batches.add_argument("--outcomes", type=Path, help="CSV batch of outcome snapshots")
    batches.add_argument("--evidence", type=Path, help="CSV batch of forecast verification evidence")
    batches.add_argument("--provenance", type=Path, help="CSV batch of prospective evidence level records")
    batches.add_argument("--evidence-digest", metavar="FORECAST_ID", help="Print the digest for a forecast and its source")
    batches.add_argument("--provenance-digest", metavar="FORECAST_ID", help="Print the digest for a provenance entry")
    parser.add_argument("--dry-run", action="store_true", help="Validate the batch without writing it")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if requested := args.evidence_digest or args.provenance_digest:
            forecasts = read_rows(ROOT / "data" / "cycle_forecasts.csv", FORECAST_FIELDS)
            forecast = next((row for row in forecasts if row["forecast_id"] == requested), None)
            if forecast is None:
                raise ValueError(f"Unknown forecast: {requested}")
            source = load_sources(ROOT).get(forecast["source_id"])
            if source is None:
                raise ValueError(f"Unknown source: {forecast['source_id']}")
            digest = provenance_digest if args.provenance_digest else forecast_evidence_digest
            print(digest(forecast, source))
            return 0
        register, batch, fields = next(
            ((name, path, schema) for name, path, schema in (
                ("forecasts", args.forecasts, FORECAST_FIELDS),
                ("outcomes", args.outcomes, OUTCOME_FIELDS),
                ("evidence", args.evidence, EVIDENCE_FIELDS),
                ("provenance", args.provenance, PROVENANCE_FIELDS),
            ) if path is not None),
            ("forecasts", None, FORECAST_FIELDS),
        )
        incoming = read_rows(batch, fields) if batch else []
        counts, additions = validate_registry(incoming=incoming, register=register, write=not args.dry_run)
    except (OSError, ValueError, csv.Error) as exc:
        logging.error("Registry update failed: %s", exc)
        return 1

    action = "would be appended" if args.dry_run else "appended"
    if batch:
        logging.info("%d %s rows %s", additions, register, action)
    logging.info("Validated registry: %s", ", ".join(f"{value} {name}" for name, value in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
