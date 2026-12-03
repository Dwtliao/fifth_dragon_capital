"""Replay the indep-v1 independent daily-cycle cohort against the pinned archived SPX snapshot and write its CSVs and report."""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cycle_research import history
from cycle_research.independent_report import outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, default=history.DEFAULT_ARCHIVE)
    parser.add_argument("--check", action="store_true", help="Fail if any committed output differs from a fresh run")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        files = outputs(args.archive_dir)
    except (OSError, ValueError, KeyError) as exc:
        logging.error("Independent cohort run failed: %s", exc)
        return 1
    stale = [path for path, text in files.items() if not path.exists() or path.read_text(encoding="utf-8") != text]
    if args.check:
        for path in stale:
            logging.error("%s is out of date", path)
        return 1 if stale else 0
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
        logging.info("Wrote %s", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
