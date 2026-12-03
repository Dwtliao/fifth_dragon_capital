"""Verify archived SPX extracts against each other and the holiday rules, and write an aggregate-only report."""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cycle_research import history
from cycle_research.history_report import render
from cycle_research.registry import ROOT

REPORT = ROOT / "reports" / "spx_history_verification.md"


def newest(directory, pattern):
    matches = sorted(directory.glob(pattern))
    if not matches:
        raise ValueError(f"No archived extract matches {pattern} in {directory}")
    return matches[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, default=history.DEFAULT_ARCHIVE)
    parser.add_argument("--check", action="store_true", help="Fail if the committed report differs from a fresh render")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        ohlc = newest(args.archive_dir, "*-yahoo-spx-ohlc.csv")
        close = newest(args.archive_dir, "*-fred-sp500-close.csv")
        reference = newest(args.archive_dir, "*-chartexchange-spx-ohlc.csv")
        primary = (history.read_ohlc(ohlc), history.read_sidecar(ohlc))
        _, _, missing, extra, _ = history.extract_coverage(*primary)
        if missing or extra:
            raise ValueError(f"{ohlc.name} does not cover its requested window cleanly: "
                             f"{len(missing)} requested sessions missing, {len(extra)} unexpected dates")
        text = render(primary, (history.read_closes(close), history.read_sidecar(close)),
                      (history.read_ohlc(reference), history.read_sidecar(reference)))
    except (OSError, ValueError, KeyError) as exc:
        logging.error("Verification failed: %s", exc)
        return 1
    if args.check:
        if not REPORT.exists() or REPORT.read_text(encoding="utf-8") != text:
            logging.error("%s is out of date", REPORT)
            return 1
        return 0
    REPORT.write_text(text, encoding="utf-8")
    logging.info("Wrote %s", REPORT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
