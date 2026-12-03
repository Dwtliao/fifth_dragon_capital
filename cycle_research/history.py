"""Validate and cross-check archived SPX daily extracts. Pure functions: no network, no repository data."""

import csv
import hashlib
import json
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from morning_brief.event_dates import is_business_day

from .registry import ROOT, iso_date, require
from .sessions import EXTRA_CLOSURES

REPO = ROOT.parent
DEFAULT_ARCHIVE = REPO.parent / ".private" / REPO.name / "cycle_research" / "market_data"
OHLC_FIELDS = "instrument date open high low close".split()
CLOSE_FIELDS = "date close".split()
TOLERANCE = Decimal("0.005")  # prices carry two decimals, so any disagreement is at least 0.01


def sha256_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _decimal(value, label):
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"{label}: invalid number {value!r}") from exc
    require(number.is_finite() and number > 0, f"{label}: price must be positive and finite")
    return number


def read_ohlc(path):
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file, strict=True)
        require(reader.fieldnames == OHLC_FIELDS, f"{path.name}: unexpected OHLC header")
        bars = {}
        for row in reader:
            require(row["instrument"] == "SPX", f"{path.name}: every row must identify SPX")
            day = iso_date(row["date"])
            require(day not in bars, f"{path.name}: duplicate session {day}")
            bars[day] = tuple(_decimal(row[field], f"{day} {field}") for field in OHLC_FIELDS[2:])
    return bars


def read_closes(path):
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file, strict=True)
        require(reader.fieldnames == CLOSE_FIELDS, f"{path.name}: unexpected close header")
        closes = {}
        for row in reader:
            day = iso_date(row["date"])
            require(day not in closes, f"{path.name}: duplicate session {day}")
            closes[day] = _decimal(row["close"], f"{day} close")
    return closes


def bar_issues(bars):
    """Sessions whose prices break OHLC bounds or fall on a weekend."""
    issues = []
    for day, (open_, high, low, close) in sorted(bars.items()):
        if day.weekday() >= 5:
            issues.append((day, "weekend"))
        elif not low <= min(open_, close) <= max(open_, close) <= high:
            issues.append((day, "invalid OHLC bounds"))
    return issues


def compare_ohlc(first, second):
    """Per-field disagreements on common sessions, plus the sessions each source alone holds."""
    differences = []
    for day in sorted(first.keys() & second.keys()):
        for name, a, b in zip(OHLC_FIELDS[2:], first[day], second[day]):
            if abs(a - b) > TOLERANCE:
                differences.append((day, name, abs(a - b)))
    return differences, sorted(first.keys() - second.keys()), sorted(second.keys() - first.keys())


def compare_closes(bars, closes):
    differences = [(day, "close", abs(bars[day][3] - closes[day])) for day in sorted(bars.keys() & closes.keys())
                   if abs(bars[day][3] - closes[day]) > TOLERANCE]
    return differences, sorted(bars.keys() - closes.keys()), sorted(closes.keys() - bars.keys())


def calendar_gaps(days, first, last):
    """Compare observed sessions with the repository's holiday rules over [first, last].

    Returns rule sessions absent from the data (excluding known extra closures), data dates the rules call
    non-sessions, and the known extra closures that the data confirms.
    """
    observed = set(days)
    rule = {first + timedelta(days=i) for i in range((last - first).days + 1) if is_business_day(first + timedelta(days=i))}
    missing = sorted(rule - observed - EXTRA_CLOSURES)
    extra = sorted(observed - rule)
    confirmed = sorted(day for day in EXTRA_CLOSURES if first <= day <= last and day not in observed)
    return missing, extra, confirmed


def read_sidecar(csv_path):
    """Load the provenance sidecar and verify it against the CSV it describes."""
    sidecar = csv_path.with_suffix(".json")
    meta = json.loads(sidecar.read_text(encoding="utf-8"))
    require(meta["filename"] == csv_path.name, f"{sidecar.name}: sidecar names a different file")
    require(meta["csv_sha256"] == sha256_file(csv_path), f"{csv_path.name}: file hash does not match its sidecar")
    return meta
