"""Validate and cross-check archived SPX daily extracts. Pure functions: no network, no repository data."""

import csv
import hashlib
import io
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from decimal import Decimal, InvalidOperation

from morning_brief.event_dates import is_business_day

from .registry import ROOT, iso_date, require
from .sessions import EXTRA_CLOSURES

REPO = ROOT.parent
DEFAULT_ARCHIVE = REPO.parent / ".private" / REPO.name / "cycle_research" / "market_data"
# Sessions NYSE did not hold although a weekday rule says it should have. 2018-12-05 was the national day of mourning for
# President George H. W. Bush, and the observed TradingView export omits it. 2025-01-09 comes from the evaluator calendar.
HISTORICAL_CLOSURES = frozenset({date(2018, 12, 5)})
KNOWN_CLOSURES = EXTRA_CLOSURES | HISTORICAL_CLOSURES
OHLC_FIELDS = "instrument date open high low close".split()
CLOSE_FIELDS = "date close".split()
THRESHOLD = Decimal("0.01")  # a difference counts when it is at least this many index points, exactly


def differs(first, second):
    """True when two prices differ by at least 0.01. A sub-cent difference from a three-decimal price does not count."""
    return abs(first - second) >= THRESHOLD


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
            if differs(a, b):
                differences.append((day, name, abs(a - b)))
    return differences, sorted(first.keys() - second.keys()), sorted(second.keys() - first.keys())


def compare_closes(bars, closes):
    differences = [(day, "close", abs(bars[day][3] - closes[day])) for day in sorted(bars.keys() & closes.keys())
                   if differs(bars[day][3], closes[day])]
    return differences, sorted(bars.keys() - closes.keys()), sorted(closes.keys() - bars.keys())


def require_private(directory):
    """Refuse an archive location inside the repository checkout. Symlinks are resolved first."""
    resolved, repo = Path(directory).resolve(), REPO.resolve()
    require(resolved != repo and repo not in resolved.parents,
            f"{resolved} is inside the checkout; the archive must stay outside the repository")


def requested_coverage(meta):
    """The sessions window a retrieval asked for. Older sidecars declared their coverage as start and end instead."""
    window = meta.get("requested") or meta.get("coverage") or {}
    start, end = window.get("start"), window.get("through", window.get("end"))
    require(start and end, f"{meta.get('filename')}: sidecar records no requested coverage")
    return iso_date(start), iso_date(end)


def rule_sessions(first, last):
    """Sessions per the holiday rules from `first` through `last` inclusive, known closures excluded, in order."""
    return [day for day in (first + timedelta(days=i) for i in range((last - first).days + 1))
            if is_business_day(day) and day not in KNOWN_CLOSURES]


def coverage_gaps(first, second):
    """Sessions only one source holds, split by whether they fall inside the other source's own range.

    Returns (first-only inside second's range, second-only inside first's range, first-only outside second's range,
    second-only outside first's range). Sessions inside the other's range are gaps. Those outside are coverage the
    other source does not claim. Both are computed from the original date sets, never from their intersection.
    """
    lo_a, hi_a, lo_b, hi_b = min(first), max(first), min(second), max(second)
    only_a, only_b = sorted(first.keys() - second.keys()), sorted(second.keys() - first.keys())
    return ([d for d in only_a if lo_b <= d <= hi_b], [d for d in only_b if lo_a <= d <= hi_a],
            [d for d in only_a if not lo_b <= d <= hi_b], [d for d in only_b if not lo_a <= d <= hi_a])


def calendar_gaps(days, first, last):
    """Compare observed sessions with the holiday rules over the requested window [first, last].

    Extraordinary closures are not sessions, so a bar on one is reported as unexpected. Returns rule sessions
    absent from the data, observed dates that are not rule sessions (a bar on a closure, or outside the window),
    and the known extra closures in the window that the data correctly omits.
    """
    observed = set(days)
    rule = {first + timedelta(days=i) for i in range((last - first).days + 1)
            if is_business_day(first + timedelta(days=i))} - KNOWN_CLOSURES
    missing = sorted(rule - observed)
    extra = sorted(observed - rule)
    confirmed = sorted(day for day in KNOWN_CLOSURES if first <= day <= last and day not in observed)
    return missing, extra, confirmed


def extract_coverage(days, meta):
    """Validate an extract's sessions against the window its sidecar says was requested."""
    start, through = requested_coverage(meta)
    missing, extra, confirmed = calendar_gaps(days, start, through)
    return start, through, missing, extra, confirmed


def retrieval_time(meta):
    """The retrieval timestamp. It must carry a timezone offset so extracts compare unambiguously."""
    name = meta.get("filename", "sidecar")
    try:
        moment = datetime.fromisoformat(meta["retrieved_at"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{name}: retrieved_at must be an ISO timestamp with a timezone offset") from exc
    require(moment.utcoffset() is not None, f"{name}: retrieved_at has no timezone offset")
    return moment


def last_session(csv_path):
    """The latest session date actually present in an extract."""
    with csv_path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file, strict=True)
        require("date" in (reader.fieldnames or []), f"{csv_path.name}: no date column")
        days = [iso_date(row["date"]) for row in reader]
    require(days, f"{csv_path.name}: extract holds no sessions")
    return max(days)


def select_extracts(directory, pattern):
    """The newest verified extract matching `pattern`, with the sidecars of the older ones it supersedes.

    Newest means the latest session actually present, then the latest retrieval time. The requested window is for
    validation only: an extract that asked for more than the provider returned must not displace a complete one.
    Filenames are not used, because a tagged re-retrieval can sort before the original. Every candidate is
    hash-verified.
    """
    found = []
    for path in sorted(Path(directory).glob(pattern)):
        meta = read_sidecar(path)
        found.append((last_session(path), retrieval_time(meta), path.name, path, meta))
    require(found, f"No archived extract matches {pattern} in {directory}")
    found.sort(key=lambda item: item[:3])
    return found[-1][3], found[-1][4], [item[4] for item in found[:-1]]


def read_sidecar(csv_path):
    """Load the provenance sidecar and verify it against the CSV it describes."""
    sidecar = csv_path.with_suffix(".json")
    meta = json.loads(sidecar.read_text(encoding="utf-8"))
    require(meta["filename"] == csv_path.name, f"{sidecar.name}: sidecar names a different file")
    require(meta["csv_sha256"] == sha256_file(csv_path), f"{csv_path.name}: file hash does not match its sidecar")
    retrieval_time(meta)  # reject a timestamp that is unreadable or lacks a timezone offset
    return meta


TRADINGVIEW_COLUMNS = ("time", "open", "high", "low", "close")


def normalize_tradingview(raw, through=None):
    """Turn a TradingView daily chart CSV export into `instrument,date,open,high,low,close` rows.

    Only the five named columns are read. Indicator and volume columns are ignored, including repeated names such as
    `EMA`. Dates are the export's ISO day labels, taken directly as exchange session dates. Prices keep their printed
    precision. The data must be strictly ascending with valid OHLC bounds and must match the holiday rules (known
    closures excepted) from its first to its last bar. When `through` is given, the last bar must reach it, so an export
    that omits the latest completed session is rejected. Returns the rows and a summary of what was kept and ignored.
    """
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("TradingView export is not UTF-8 text") from exc
    table = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    require(table, "TradingView export is empty")
    header = table[0]
    for name in TRADINGVIEW_COLUMNS:
        require(header.count(name) == 1, f"TradingView export needs exactly one {name!r} column, found {header.count(name)}")
    positions = [header.index(name) for name in TRADINGVIEW_COLUMNS]
    bars, rows = {}, []
    for number, record in enumerate(table[1:], start=2):
        require(len(record) == len(header), f"line {number}: wrong number of columns")
        label = record[positions[0]].strip()
        try:
            day = iso_date(label)
        except ValueError as exc:
            raise ValueError(f"line {number}: time {label!r} is not an ISO calendar date (YYYY-MM-DD)") from exc
        require(not rows or day > bars_last(rows), f"line {number}: dates must be unique and ascending ({day})")
        prices = [_decimal(record[i].strip(), f"{day} {name}") for i, name in zip(positions[1:], TRADINGVIEW_COLUMNS[1:])]
        bars[day] = tuple(prices)
        rows.append(["SPX", day.isoformat(), *(format(price, "f") for price in prices)])
    require(rows, "TradingView export holds no bars")
    issues = bar_issues(bars)
    require(not issues, f"invalid bars: {', '.join(f'{day} {kind}' for day, kind in issues[:5])}")
    first, last = min(bars), max(bars)
    missing, extra, confirmed = calendar_gaps(bars, first, last)
    require(not missing and not extra,
            f"sessions do not match the holiday rules: {len(missing)} missing ({', '.join(map(str, missing[:5]))}), "
            f"{len(extra)} unexpected ({', '.join(map(str, extra[:5]))})")
    if through is not None:
        require(last >= through, f"the export ends {last}, before the expected last session {through}")
        require(last == through, f"the export ends {last}, after the expected last session {through}")
    ignored = [name for name in dict.fromkeys(header) if name not in TRADINGVIEW_COLUMNS]
    extra_precision = sum(len(row[i].partition(".")[2]) > 2 for row in rows for i in range(2, 6))
    return rows, {"first": first.isoformat(), "last": last.isoformat(), "rows": len(rows), "ignored_columns": ignored,
                  "repeated_headers": sorted({name for name in header if header.count(name) > 1}),
                  "fields_beyond_two_decimals": extra_precision, "known_closures_confirmed": [d.isoformat() for d in confirmed]}


def bars_last(rows):
    return date.fromisoformat(rows[-1][1])


def turn_candidates(bars, neighborhood, calendar):
    """Sessions whose low is a minimum, or high a maximum, over `neighborhood` calendar sessions either side (turn-v1).

    Windows follow `calendar`, the expected sessions in order, so a session missing from `bars` invalidates every window
    that spans it. Gaps are never closed up. The value is True when the extreme is shared with another session.
    """
    found = {}
    for position in range(neighborhood, len(calendar) - neighborhood):
        window = calendar[position - neighborhood:position + neighborhood + 1]
        if any(day not in bars for day in window):
            continue
        for field, index, pick in (("low", 2, min), ("high", 1, max)):
            prices = [bars[day][index] for day in window]
            price = bars[calendar[position]][index]
            if price == pick(prices):
                found[(calendar[position], field)] = prices.count(price) > 1
    return found


def compare_turn_candidates(first, second, neighborhood, calendar):
    """Candidates only one source has, and candidates both have but disagree on being tied.

    Only windows complete in both sources are compared, so a gap in either cannot create a spurious difference. Returns
    (only first, only second, tie-flag differences, first's candidates, second's candidates, windows skipped for a gap).
    """
    usable = {calendar[p] for p in range(neighborhood, len(calendar) - neighborhood)
              if all(day in first and day in second for day in calendar[p - neighborhood:p + neighborhood + 1])}
    a = {key: tied for key, tied in turn_candidates(first, neighborhood, calendar).items() if key[0] in usable}
    b = {key: tied for key, tied in turn_candidates(second, neighborhood, calendar).items() if key[0] in usable}
    skipped = max(len(calendar) - 2 * neighborhood, 0) - len(usable)
    return sorted(set(a) - set(b)), sorted(set(b) - set(a)), sorted(key for key in set(a) & set(b) if a[key] != b[key]), len(a), len(b), skipped
