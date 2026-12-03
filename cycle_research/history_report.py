"""Render the archived-extract verification as Markdown. Reports dates and sizes of differences, never prices."""

from datetime import date
from decimal import Decimal

from . import history

WINDOW_START = date(2026, 11, 12)  # first required session for the SH-001 market check
WINDOW_END = date(2026, 12, 7)  # last required session, inclusive


def table(headers, rows):
    return ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|",
            *("| " + " | ".join(map(str, row)) + " |" for row in rows)]


def day_list(days, limit=12):
    shown = ", ".join(map(str, days[:limit]))
    return (shown + (f" and {len(days) - limit} more" if len(days) > limit else "")) or "none"


def difference_rows(differences):
    return [(day, field, f"{size:.2f}") for day, field, size in differences]


NEIGHBORHOODS = (5, 3, 10, 20)


def window_section(sources):
    """Coverage of the SH-001 window, November 12 to December 7 inclusive, and field differences on the sessions both hold."""
    required = history.rule_sessions(WINDOW_START, WINDOW_END)
    rows = [(name, f"{sum(day in data for day in required)} of {len(required)}", day_list([d for d in required if d not in data]))
            for name, data in sources]
    lines = ["", "## SH-001 window pre-check", "",
             f"The required window is {WINDOW_START} to {WINDOW_END} inclusive, {len(required)} sessions. Sessions outside it are not counted. "
             "Each source is checked against the whole window, so a missing session shows here.", ""]
    lines += table(["Source", "Required sessions present", "Missing required sessions"], rows)
    primary = sources[0][1]
    compared = []
    for name, data in sources[1:]:
        both = [day for day in required if day in primary and day in data]
        differences = history.compare_ohlc({d: primary[d] for d in both}, {d: data[d] for d in both})[0] if both else []
        compared.append((name, len(both), len(differences)))
    lines += [""] + table(["Compared with the primary extract", "Required sessions both hold", "Fields differing by at least 0.01"], compared)
    lines += ["", "This is a partial look until every source holds every required session. The required window runs through December 7, 2026. "
              "One complete primary snapshot is sufficient for the SH-001 check, and the other sources are used to investigate a discrepancy "
              "that could change the result."]
    return lines


def second_source_section(bars, closes, second, meta):
    """Compare a candidate second OHLC source with the primary. Coverage comes from the original date sets. Dates and sizes only."""
    shared = sorted(bars.keys() & second.keys())
    differences = history.compare_ohlc(bars, second)[0]
    gap_primary, gap_second, beyond_primary, beyond_second = history.coverage_gaps(bars, second)
    by_field = {field: [(day, size) for day, name, size in differences if name == field] for field in ("open", "high", "low", "close")}
    lines = ["", "## Second OHLC source comparison", "",
             f"Candidate: {meta['provider']} ({meta.get('symbol', 'symbol not recorded')}, {meta.get('interval', 'interval not recorded')}). "
             f"The retrieval time `{meta['retrieved_at']}` is {meta.get('retrieved_at_evidence', 'not evidenced')}. "
             f"Whether this source may be used for scripted research is a separate permission question that this comparison does not settle.", "",
             f"{len(shared)} sessions are shared with the primary extract ({shared[0] if shared else 'none'} to {shared[-1] if shared else 'none'}). "
             f"Sessions the primary holds that the candidate lacks inside the candidate's own range: {day_list(gap_primary)}. "
             f"Sessions the candidate holds that the primary lacks inside the primary's own range: {day_list(gap_second)}. "
             f"Primary sessions outside the candidate's range, which a later or earlier retrieval would cover: {day_list(beyond_primary)}. "
             f"Candidate sessions outside the primary's range: {len(beyond_second)}.", ""]
    lines += table(["Field", "Sessions differing by at least 0.01"], [(field, len(items)) for field, items in by_field.items()])
    lines += ["", "The SH-001 window is checked above, against the full November 12 to December 7 window.", "", "### Disputed highs and lows", ""]
    extremes = [(field, day, size) for field in ("high", "low") for day, size in by_field[field]]
    lines += table(["Field", "Session", "Absolute difference"], [(f, d, f"{s:.2f}") for f, d, s in sorted(extremes, key=lambda x: (x[0], x[1]))]) if extremes else ["None."]
    calendar = history.rule_sessions(max(min(bars), min(second)), min(max(bars), max(second)))
    lines += ["", "### Effect on turn candidates", "",
              "The `turn-v1` extremum rule applied to both sources on the expected session calendar. A candidate is a session whose low is a minimum, "
              "or high a maximum, within the neighborhood. A window that spans a session missing from either source is skipped, never closed up. "
              "A disputed value matters only if it changes a candidate or its tie flag.", ""]
    rows = []
    for n in NEIGHBORHOODS:
        only_a, only_b, tie_diff, count_a, count_b, skipped = history.compare_turn_candidates(bars, second, n, calendar)
        rows.append((f"±{n}", count_a, count_b, len(only_a), len(only_b), len(tie_diff), skipped))
    lines += table(["Neighborhood", "Primary candidates", "Candidate-source candidates", "Only primary", "Only candidate",
                    "Tie-flag differences", "Windows skipped for a gap"], rows)
    consequential = sum(row[3] + row[4] + row[5] for row in rows)
    skipped_any = sum(row[6] for row in rows)
    verdict = ("Neither reading of a disputed value changes a detected candidate or tie flag at any neighborhood, so the disputed highs and lows "
               "are not consequential for turn detection." if not consequential else
               f"**{consequential} candidate differences** are consequential. A third source must settle the affected sessions before any turn is detected.")
    if skipped_any:
        verdict += f" **{skipped_any} windows were skipped because a session is missing from one source, so they are unresolved.**"
    lines += ["", verdict]
    disputed = [day for day in bars if day in closes and history.differs(bars[day][3], closes[day])]
    agrees = [day for day in disputed if day in second and not history.differs(second[day][3], closes[day])]
    lines += ["", "### Closes", "",
              f"Closes differing by at least 0.01 between the candidate and the primary extract: {len(by_field['close'])} sessions "
              f"({sum(1 for _, size in by_field['close'] if size == Decimal('0.01'))} by exactly 0.01). Of the {len(disputed)} sessions where the primary extract and the "
              f"independent close series disagree, the candidate matches the close series on {len(agrees)}. Unresolved: "
              f"{day_list(sorted(set(disputed) - set(agrees)))}. Closes are reconciled separately wherever they anchor a reported return."]
    return lines


def render(primary, closes, reference, superseded=None, second=None):
    """`primary` and `reference` are (OHLC bars, sidecar) pairs; `closes` is a (closes, sidecar) pair."""
    bars, bars_meta = primary
    close_map, close_meta = closes
    ref_bars, ref_meta = reference
    lines = ["# SPX history verification", "",
             "Generated by `scripts/check_spx_history.py` from extracts in the private archive. The extracts are not in this repository, because provider "
             "terms may restrict redistribution. This report lists dates and the size of differences, never prices. Each extract's sidecar hash was "
             "verified against its file before comparison.", "",
             "## Sources", ""]
    roles = [("Primary OHLC", bars, bars_meta), ("Close cross-check", close_map, close_meta),
             ("Partial OHLC reference", ref_bars, ref_meta)]
    if second:
        roles.append(("Second OHLC source (candidate)", second[0], second[1]))
    lines += table(["Role", "Provider", "Retrieved", "Requested", "Returned", "Rows", "SHA-256"],
                   [(role, meta["provider"], meta["retrieved_at"], " to ".join(map(str, history.requested_coverage(meta))),
                     f"{min(data)} to {max(data)}", len(data), f"`{meta['csv_sha256']}`") for role, data, meta in roles])
    issues = history.bar_issues(bars)
    lines += ["", "## Integrity", "",
              f"Primary extract: {len(bars)} sessions, {len(issues)} with invalid OHLC bounds or weekend dates"
              + (f" ({day_list([d for d, _ in issues])})." if issues else ".")]
    coverage = {role: history.extract_coverage(data, meta) for role, data, meta in roles}
    start, through, missing, extra, confirmed = coverage["Primary OHLC"]
    lines += ["", "## Session calendar against the repository holiday rules", "",
              f"Over the requested window {start} to {through}, the observed sessions are compared with `morning_brief.event_dates` rules. "
              "Known extraordinary closures are not sessions, so a bar on one counts as unexpected.", "",
              f"- Requested sessions absent from the data: {day_list(missing)}.",
              f"- Data dates that are not sessions (a bar on a closure, or outside the requested window): {day_list(extra)}.",
              f"- Known extra closures in the window that the data correctly omits: {day_list(confirmed)}.", "",
              "Zero unexplained differences supports extending the verified schedule backward. That extension changes the calendar version that "
              "outcome rows record, so it is a separate, deliberate change." if not (missing or extra) else
              "**The primary extract does not cover its requested window cleanly.** Resolve this before the extract is used."]
    lines += ["", "## Coverage of each requested window", "",
              "Each extract is checked against the window its own sidecar recorded, not against the first and last bar returned, so a provider "
              "that omits the latest requested session is visible here.", ""]
    lines += table(["Role", "Requested", "Missing requested sessions", "Unexpected dates"],
                   [(role, f"{a} to {b}", day_list(m), day_list(e)) for role, (a, b, m, e, _) in coverage.items()])
    differences, only_bars, only_closes = history.compare_closes(bars, close_map)
    lines += ["", "## Primary OHLC against the independent close series", "",
              f"{len(bars.keys() & close_map.keys())} shared sessions. Sessions only in the primary extract: {day_list(only_bars)}. "
              f"Sessions only in the close series: {day_list(only_closes)}. Closes differing by at least 0.01: **{len(differences)}**."]
    if differences:
        lines += [""] + table(["Session", "Field", "Absolute difference"], difference_rows(differences))
        lines += ["", "The series cannot say which value is right. A third source must settle any difference that falls on a required session."]
    differences = history.compare_ohlc(bars, ref_bars)[0]
    gap_primary, gap_ref, _, beyond_ref = history.coverage_gaps(bars, ref_bars)
    lines += ["", "## Primary OHLC against the partial reference extract", "",
              f"{len(bars.keys() & ref_bars.keys())} shared sessions (reference range {min(ref_bars)} to {max(ref_bars)}). "
              f"Sessions the primary holds that the reference lacks inside the reference's range: {day_list(gap_primary)}. "
              f"Sessions the reference holds that the primary lacks inside the primary's range: {day_list(gap_ref)}. "
              f"Reference sessions outside the primary's range: {day_list(beyond_ref)}. Fields differing by at least 0.01: **{len(differences)}**."]
    if differences:
        lines += [""] + table(["Session", "Field", "Absolute difference"], difference_rows(differences))
    window_sources = [("Primary OHLC", bars), ("Partial OHLC reference", ref_bars)]
    if second:
        window_sources.append(("Second OHLC source (candidate)", second[0]))
    lines += window_section(window_sources)
    if second:
        lines += second_source_section(bars, close_map, *second)
    older = [(role, meta) for role, metas in (superseded or {}).items() for meta in metas]
    if older:
        lines += ["", "## Superseded extracts", "",
                  "Earlier retrievals stay in the archive unchanged. The extracts above are the newest by covered-through date and retrieval time.", ""]
        lines += table(["Role", "Retrieval tag", "Retrieved", "Requested", "Rows", "SHA-256"],
                       [(role, meta.get("retrieval_tag", "none"), meta["retrieved_at"],
                         " to ".join(map(str, history.requested_coverage(meta))), meta.get("coverage", {}).get("rows", "—"),
                         f"`{meta['csv_sha256']}`") for role, meta in older])
    lines += ["", "## Limits", "",
              "- The primary and reference extracts come from unofficial web sources whose history can be revised. The close series is close-only.",
              "- Agreement between sources shows consistency, not correctness. Any disagreement on a required session needs a third source.",
              "- Confirmation dates in the walk-forward replay stay rule-assumed until turns are checked against these bars."]
    return "\n".join(lines) + "\n"
