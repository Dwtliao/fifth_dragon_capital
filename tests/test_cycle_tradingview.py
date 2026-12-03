import hashlib
import importlib.util
import json
import os
import re
import stat
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from cycle_research import history, history_report, sessions
from cycle_research.registry import ROOT

HEADER = "time,open,high,low,close,EMA,EMA,EMA,Volume,RSI,Regular Bullish"
EDT = timezone(timedelta(hours=-4))


def load_script():
    spec = importlib.util.spec_from_file_location("normalize_tradingview_export", ROOT.parent / "scripts" / "normalize_tradingview_export.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def export(days, header=HEADER, newline="\n", prices=None):
    """A synthetic TradingView export: indicator columns after the OHLC fields, repeated EMA headers, ISO day labels."""
    lines = [header]
    for day in days:
        o, h, l, c = (prices or {}).get(day, ("100.5", "103", "99.25", "102.123"))
        lines.append(f"{day.isoformat()},{o},{h},{l},{c},101.1,102.2,103.3,1234567,55.5,")
    return (newline.join(lines) + newline).encode("utf-8")


JULY = [date(2025, 7, 2), date(2025, 7, 3), date(2025, 7, 7)]  # July 4 is a holiday


class TestNormalize(unittest.TestCase):
    def test_repeated_indicator_headers_and_iso_dates(self):
        rows, summary = history.normalize_tradingview(export(JULY))
        self.assertEqual(rows[0], ["SPX", "2025-07-02", "100.5", "103", "99.25", "102.123"])  # printed precision is kept
        self.assertEqual([r[1] for r in rows], ["2025-07-02", "2025-07-03", "2025-07-07"])
        self.assertEqual(summary["repeated_headers"], ["EMA"])
        self.assertEqual(summary["ignored_columns"], ["EMA", "Volume", "RSI", "Regular Bullish"])
        self.assertEqual((summary["first"], summary["last"], summary["rows"], summary["fields_beyond_two_decimals"]), ("2025-07-02", "2025-07-07", 3, 3))
        bom = b"\xef\xbb\xbf" + export(JULY, newline="\r\n")
        self.assertEqual(history.normalize_tradingview(bom)[0], rows)

    def test_a_missing_last_session_is_rejected_when_the_expected_end_is_known(self):
        raw = export(JULY[:2])
        self.assertEqual(history.normalize_tradingview(raw)[1]["last"], "2025-07-03")  # fine without an expectation
        with self.assertRaisesRegex(ValueError, "ends 2025-07-03, before the expected last session 2025-07-07"):
            history.normalize_tradingview(raw, through=date(2025, 7, 7))
        with self.assertRaisesRegex(ValueError, "after the expected last session 2025-07-03"):
            history.normalize_tradingview(export(JULY), through=date(2025, 7, 3))
        self.assertEqual(history.normalize_tradingview(export(JULY), through=date(2025, 7, 7))[1]["rows"], 3)

    def test_sessions_must_match_the_holiday_rules(self):
        with self.assertRaisesRegex(ValueError, r"1 missing \(2025-07-03\)"):
            history.normalize_tradingview(export([JULY[0], JULY[2]]))
        with self.assertRaisesRegex(ValueError, r"1 unexpected \(2025-07-04\)"):
            history.normalize_tradingview(export([JULY[0], JULY[1], date(2025, 7, 4), JULY[2]]))
        with self.assertRaisesRegex(ValueError, "weekend"):
            history.normalize_tradingview(export([date(2025, 7, 4 + 1), date(2025, 7, 7)]))

    def test_known_closures_are_expected_to_be_absent(self):
        days = [date(2018, 12, 4), date(2018, 12, 6)]  # 2018-12-05 was a national day of mourning
        self.assertEqual(history.normalize_tradingview(export(days))[1]["known_closures_confirmed"], ["2018-12-05"])
        with self.assertRaisesRegex(ValueError, "unexpected"):
            history.normalize_tradingview(export([days[0], date(2018, 12, 5), days[1]]))
        self.assertNotIn(date(2018, 12, 5), sessions.EXTRA_CLOSURES)  # the evaluator calendar is untouched
        self.assertIn(date(2018, 12, 5), history.KNOWN_CLOSURES)
        january = [date(2025, 1, 8), date(2025, 1, 10)]
        self.assertEqual(history.normalize_tradingview(export(january))[1]["known_closures_confirmed"], ["2025-01-09"])

    def test_malformed_exports_are_rejected(self):
        good = export(JULY).decode().splitlines()
        cases = {
            "exactly one 'high'": HEADER.replace(",high", ",highs"),
            "exactly one 'time'": HEADER + ",time",
            "is empty": "",
            "holds no bars": HEADER + "\n",
            "wrong number of columns": "\n".join(good[:2] + ["2025-07-03,1,2"]),
            "line 2: time '07/02/2025' is not an ISO calendar date": "\n".join([good[0], good[1].replace("2025-07-02", "07/02/2025")]),
            "line 2: time '2025-07-02T00:00:00' is not an ISO calendar date": "\n".join([good[0], good[1].replace("2025-07-02", "2025-07-02T00:00:00")]),
            "unique and ascending": "\n".join([good[0], good[2], good[1], good[3]]),
            "invalid number": "\n".join([good[0], good[1].replace("100.5", "abc")]),
            "positive": "\n".join([good[0], good[1].replace("99.25", "-1")]),
            "finite": "\n".join([good[0], good[1].replace("99.25", "nan")]),
            "invalid bars": "\n".join([good[0], good[1].replace("103,", "90,")]),
        }
        for message, text in cases.items():
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, re.escape(message.strip())):
                history.normalize_tradingview(text.encode("utf-8"))
        with self.assertRaisesRegex(ValueError, "not UTF-8"):
            history.normalize_tradingview(b"\xff\xfe\x00")
        with self.assertRaisesRegex(ValueError, "unique and ascending"):
            history.normalize_tradingview(export([JULY[0], JULY[0], JULY[1]]))


def bars(lows, highs=None):
    days = [date(2025, 7, 7) + timedelta(days=i) for i in range(len(lows))]
    return {d: (D(10), D(highs[i] if highs else 50), D(l), D(10)) for i, (d, l) in enumerate(zip(days, lows))}, days


class TestTurnCandidates(unittest.TestCase):
    def test_a_low_discrepancy_that_changes_the_detected_turn(self):
        first, days = bars([10, 9, 8, 7, 6, 7, 8, 9, 10])
        second, _ = bars([10, 9, 8, 7, "7.5", 7, 8, 9, 10])  # the provider disagrees on the extreme low
        only_first, only_second, tie_diff, n_first, n_second, skipped = history.compare_turn_candidates(first, second, 2, days)
        self.assertEqual(only_first, [(days[4], "low")])  # the turn the first source detects
        self.assertEqual(only_second, [(days[3], "low"), (days[5], "low")])  # becomes a tied pair in the second
        lows = lambda found: sum(1 for key in found if key[1] == "low")
        self.assertEqual((lows(history.turn_candidates(first, 2, days)), lows(history.turn_candidates(second, 2, days))), (1, 2))
        self.assertEqual((n_first, n_second, skipped), (6, 7, 0))  # the constant highs make every interior session a tied high
        self.assertTrue(all(history.turn_candidates(second, 2, days)[key] for key in only_second))

    def test_a_high_discrepancy_that_moves_the_detected_turn(self):
        first, days = bars([10] * 9, highs=[1, 2, 3, 4, 9, 4, 3, 2, 1])
        second, _ = bars([10] * 9, highs=[1, 2, 3, 10, 9, 4, 3, 2, 1])  # the provider's high is a session earlier
        only_first, only_second, _, _, _, _ = history.compare_turn_candidates(first, second, 2, days)
        self.assertEqual((only_first, only_second), ([(days[4], "high")], [(days[3], "high")]))

    def test_a_discrepancy_that_is_not_an_extreme_changes_nothing(self):
        first, days = bars([10, 9, 8, 7, 6, 7, 8, 9, 10])
        second, _ = bars([10, 9, 8, 7, 6, 7, "8.4", 9, 10])
        self.assertEqual(history.compare_turn_candidates(first, second, 2, days)[:3], ([], [], []))

    def test_a_tie_flag_difference_is_reported(self):
        first, days = bars([10, 9, 8, 7, 6, 7, 8, 9, 10])
        second, _ = bars([10, 9, 8, 6, 6, 7, 8, 9, 10])  # a second session shares the minimum
        _, _, tie_diff, _, _, _ = history.compare_turn_candidates(first, second, 2, days)
        self.assertEqual(tie_diff, [(days[4], "low")])

    def test_edges_without_a_full_neighborhood_are_not_candidates(self):
        first, days = bars([1, 5, 5, 5, 5, 5, 5])
        self.assertNotIn((days[0], "low"), history.turn_candidates(first, 2, days))

    def test_a_missing_session_is_a_gap_that_is_never_closed_up(self):
        first, days = bars([10, 9, 8, 7, 6, 7, 8, 9, 10])
        second = {d: v for d, v in first.items() if d != days[3]}  # one source lacks a session
        self.assertNotIn((days[4], "low"), history.turn_candidates(second, 2, days))  # its windows spanning the gap are invalid
        closed_up = history.turn_candidates(second, 2, sorted(second))  # what a gap-blind sequence would claim
        self.assertIn((days[4], "low"), closed_up)
        only_first, only_second, tie_diff, _, _, skipped = history.compare_turn_candidates(first, second, 2, days)
        self.assertEqual((only_first, only_second, tie_diff), ([], [], []))  # no spurious difference from the gap
        self.assertEqual(skipped, 4)  # the windows centred on sessions 2 to 5 span the missing session
        self.assertEqual(history.compare_turn_candidates(first, first, 2, days)[5], 0)


class TestSecondSourceReport(unittest.TestCase):
    META = {"provider": "Candidate", "symbol": "SP:SPX", "interval": "1D", "retrieved_at": "2026-12-02T19:26:59-06:00",
            "retrieved_at_evidence": "estimated", "csv_sha256": "d" * 64, "requested": {"start": "2026-10-05", "through": "2026-12-08"}}
    PRIMARY_META = {"provider": "P", "retrieved_at": "2026-12-02T20:00:00-05:00", "csv_sha256": "a" * 64,
                    "requested": {"start": "2026-10-05", "through": "2026-12-08"}}
    SESSIONS = history.rule_sessions(date(2026, 10, 5), date(2026, 12, 8))

    def series(self, change=None, drop=(), through=date(2026, 12, 7)):
        days = [d for d in self.SESSIONS if d <= through and d not in drop]
        center = self.SESSIONS.index(date(2026, 10, 5)) + 22
        out = {}
        for day in days:
            i = self.SESSIONS.index(day)
            out[day] = (D(20), D(60 - abs(i - center)), D(abs(i - center) + 10), D(20))
        for index, value in (change or {}).items():
            day = self.SESSIONS[index]
            o, h, l, c = out[day]
            out[day] = (o, h, D(value), c)
        return out

    def render(self, second, primary=None):
        primary = primary or self.series()
        closes = {day: values[3] for day, values in primary.items()}
        return history_report.render((primary, self.PRIMARY_META), (closes, self.PRIMARY_META), (primary, self.PRIMARY_META),
                                     second=(second, self.META))

    def test_a_matching_source_is_not_consequential(self):
        text = self.render(self.series())
        self.assertIn("## Second OHLC source comparison", text)
        self.assertIn("| low | 0 |", text)
        self.assertIn("are not consequential for turn detection", text)
        self.assertIn("does not settle", text)  # the permission question stays separate
        self.assertNotIn("candidate differences", text)
        self.assertNotIn("windows were skipped", text)

    def test_a_discrepancy_on_a_turning_session_is_called_out_as_consequential(self):
        text = self.render(self.series(change={22: 12}))  # the extreme low is raised above its neighbors
        self.assertIn("| low | 1 |", text)
        self.assertRegex(text, r"\*\*\d+ candidate differences\*\* are consequential")
        self.assertIn("| low | 2026-11-04 |", text)

    def test_a_discrepancy_away_from_any_extreme_is_not_consequential(self):
        text = self.render(self.series(change={30: "18.5"}))
        self.assertIn("| low | 1 |", text)
        self.assertIn("are not consequential", text)

    def test_the_section_is_absent_without_a_candidate(self):
        primary = self.series()
        closes = {d: v[3] for d, v in primary.items()}
        text = history_report.render((primary, self.PRIMARY_META), (closes, self.PRIMARY_META), (primary, self.PRIMARY_META))
        self.assertNotIn("Second OHLC source comparison", text)

    def test_a_session_missing_from_one_source_is_reported_not_hidden(self):
        missing = date(2026, 12, 3)
        text = self.render(self.series(drop={missing}))
        self.assertIn("| Second OHLC source (candidate) | 16 of 17 | 2026-12-03 |", text)
        self.assertIn("| Primary OHLC | 17 of 17 | none |", text)
        self.assertIn("Sessions the primary holds that the candidate lacks inside the candidate's own range: 2026-12-03", text)
        self.assertRegex(text, r"\*\*\d+ windows were skipped because a session is missing from one source")
        gaps = history.coverage_gaps(self.series(), self.series(drop={missing}))
        self.assertEqual(gaps[0], [missing])  # computed from the original date sets, not their intersection

    def test_a_missing_session_beyond_the_candidates_range_is_a_different_retrieval_not_a_gap(self):
        text = self.render(self.series(through=date(2026, 12, 2)))
        self.assertIn("lacks inside the candidate's own range: none", text)
        self.assertIn("outside the candidate's range, which a later or earlier retrieval would cover: 2026-12-03, 2026-12-04, 2026-12-07", text)
        self.assertIn("| Second OHLC source (candidate) | 14 of 17 | 2026-12-03, 2026-12-04, 2026-12-07 |", text)

    def test_the_sh001_window_is_bounded_to_november_12_through_december_7_inclusive(self):
        extra = self.series(through=date(2026, 12, 8))  # a December 8 bar sits outside the window
        self.assertIn(date(2026, 12, 8), extra)
        text = self.render(extra, primary=extra)
        self.assertIn("| Primary OHLC | 17 of 17 | none |", text)  # December 8 is not counted
        self.assertIn("| Second OHLC source (candidate) | 17 of 17 | none |", text)
        self.assertIn("| Second OHLC source (candidate) | 17 | 0 |", text)
        self.assertNotIn("18 of 17", text)
        required = history.rule_sessions(history_report.WINDOW_START, history_report.WINDOW_END)
        self.assertEqual((required[0], required[-1], len(required)), (date(2026, 11, 12), date(2026, 12, 7), 17))
        self.assertNotIn(date(2026, 11, 11), required)  # nor does a session before the window count

    def test_three_decimal_prices_use_an_exact_threshold(self):
        base = {date(2026, 12, 2): (D("100"), D("102"), D("99"), D("101.000"))}
        for value, flagged in (("101.006", False), ("101.0099", False), ("101.010", True), ("100.990", True), ("101.100", True)):
            other = {date(2026, 12, 2): (D("100"), D("102"), D("99"), D(value))}
            with self.subTest(close=value):
                self.assertEqual(bool(history.compare_ohlc(base, other)[0]), flagged)
                self.assertEqual(bool(history.compare_closes(base, {date(2026, 12, 2): D(value)})[0]), flagged)
                self.assertEqual(history.differs(D("101.000"), D(value)), flagged)
        primary = self.series()
        second = self.series()
        day = date(2026, 11, 13)
        o, h, l, c = second[day]
        second[day] = (o, h, l, c + D("0.006"))  # sub-cent, so it is not a difference
        self.assertIn("| close | 0 |", self.render(second, primary=primary))
        second[day] = (o, h, l, c + D("0.010"))
        text = self.render(second, primary=primary)
        self.assertIn("| close | 1 |", text)
        self.assertIn("Sessions differing by at least 0.01", text)


class TestArchiveExport(unittest.TestCase):
    def setUp(self):
        self.script = load_script()
        self.retrieved = datetime(2025, 7, 7, 18, 0, tzinfo=EDT)  # after the close, so the last completed session is 2025-07-07

    def run_export(self, directory, raw, retrieved=None, through=None, name="SP_DLY_SPX_1D_tradingview.csv"):
        source = Path(directory) / "downloads" / name
        source.parent.mkdir(exist_ok=True)
        source.write_bytes(raw)
        archive = Path(directory) / "archive"
        return self.script.archive_export(source, archive, retrieved or self.retrieved, "test evidence", through), archive

    def test_the_original_is_kept_byte_for_byte_and_the_normalized_file_is_derived_from_it(self):
        raw = export(JULY, newline="\r\n").replace(b"102.123", b"102.123 ")  # CRLF and stray spaces must survive in the original
        with tempfile.TemporaryDirectory() as directory:
            (original, normalized, summary), archive = self.run_export(directory, raw)
            self.assertEqual(original[0].read_bytes(), raw)
            digest = hashlib.sha256(raw).hexdigest()
            self.assertEqual(original[1]["csv_sha256"], digest)
            self.assertEqual(history.read_sidecar(original[0])["original_filename"], "SP_DLY_SPX_1D_tradingview.csv")
            self.assertEqual(normalized[1]["derived_from"], {"filename": original[0].name, "sha256": digest})
            self.assertEqual(sorted(p.name for p in archive.iterdir()), [
                "2025-07-07-tradingview-sp-spx-1d-original.csv", "2025-07-07-tradingview-sp-spx-1d-original.json",
                "2025-07-07-tradingview-spx-ohlc.csv", "2025-07-07-tradingview-spx-ohlc.json"])
            parsed = history.read_ohlc(normalized[0])
            self.assertEqual(parsed[date(2025, 7, 2)], (D("100.5"), D("103"), D("99.25"), D("102.123")))
            for path in archive.iterdir():
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            meta = history.read_sidecar(normalized[0])
            self.assertEqual((meta["symbol"], meta["interval"], meta["requested"]), ("SP:SPX", "1D", {"start": "2025-07-02", "through": "2025-07-07"}))
            self.assertEqual(meta["retrieved_at"], "2025-07-07T18:00:00-04:00")
            self.assertEqual(meta["retrieved_at_evidence"], "test evidence")
            self.assertEqual(meta["normalization"]["repeated_headers"], ["EMA"])
            self.assertIn("restricts automated", meta["license"])
            self.assertEqual(history.extract_coverage(parsed, meta)[2:4], ([], []))  # the requested window is covered cleanly

    def test_a_rerun_reuses_the_archive_and_different_input_is_refused(self):
        raw = export(JULY)
        with tempfile.TemporaryDirectory() as directory:
            (_, normalized, _), archive = self.run_export(directory, raw)
            before = {p.name: p.read_bytes() for p in archive.iterdir()}
            with self.assertLogs(level="INFO") as logs:
                self.run_export(directory, raw)
            self.assertEqual(sum("reusing the verified archive" in line for line in logs.output), 2)
            self.assertEqual({p.name: p.read_bytes() for p in archive.iterdir()}, before)
            changed = export(JULY, prices={JULY[0]: ("100", "104", "99", "101")})
            with self.assertRaisesRegex(ValueError, "immutable"):
                self.run_export(directory, changed)
            self.assertEqual({p.name: p.read_bytes() for p in archive.iterdir()}, before)

    def test_an_export_missing_the_last_completed_session_is_refused_and_nothing_is_archived(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "before the expected last session 2025-07-07"):
                self.run_export(directory, export(JULY[:2]))
            self.assertFalse((Path(directory) / "archive").exists() and any((Path(directory) / "archive").iterdir()))
            early = datetime(2025, 7, 7, 14, 0, tzinfo=EDT)  # before the close: the 07-07 bar is not yet a completed session
            with self.assertRaisesRegex(ValueError, "after the expected last session 2025-07-03"):
                self.run_export(directory, export(JULY), retrieved=early)

    def test_through_cannot_admit_an_unfinished_bar(self):
        one_pm = datetime(2025, 7, 7, 13, 0, tzinfo=EDT)  # 1 p.m. in New York: the 07-07 bar is unfinished
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "after the expected last session 2025-07-03"):
                self.run_export(directory, export(JULY), retrieved=one_pm)  # the default path
            with self.assertRaisesRegex(ValueError, r"--through 2025-07-07 is beyond the last session completed at retrieval \(2025-07-03\)"):
                self.run_export(directory, export(JULY), retrieved=one_pm, through=date(2025, 7, 7))  # an override cannot lift it
            with self.assertRaisesRegex(ValueError, "beyond the last session completed"):
                self.run_export(directory, export(JULY), retrieved=one_pm, through=date(2026, 1, 2))
            self.assertFalse((Path(directory) / "archive").exists() and any((Path(directory) / "archive").iterdir()))
            (original, normalized, summary), _ = self.run_export(directory, export(JULY[:2]), retrieved=one_pm, through=date(2025, 7, 3))
            self.assertEqual(summary["last"], "2025-07-03")  # an override at or before the completed session is still allowed
            with self.assertRaisesRegex(ValueError, "after the expected last session 2025-07-02"):
                self.run_export(directory, export(JULY[:2]), retrieved=one_pm, through=date(2025, 7, 2), name="other.csv")

    def test_cli_through_is_also_bounded_by_the_retrieval_time(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "export.csv"
            source.write_bytes(export(JULY))
            argv = ["normalize", "--input", str(source), "--archive-dir", str(Path(directory) / "a"), "--retrieved-at",
                    "2025-07-07T13:00:00-04:00", "--retrieved-evidence", "x", "--through", "2025-07-07"]
            with mock.patch.object(sys, "argv", argv), self.assertLogs(level="ERROR") as logs:
                self.assertEqual(self.script.main(), 1)
            self.assertIn("beyond the last session completed at retrieval", logs.output[0])
            self.assertFalse((Path(directory) / "a").exists() and any((Path(directory) / "a").iterdir()))

    def test_the_destination_cannot_be_inside_the_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "export.csv"
            source.write_bytes(export(JULY))
            inside = ROOT.parent / "tv_archive_probe_not_created"
            with self.assertRaisesRegex(ValueError, "inside the checkout"):
                self.script.archive_export(source, inside, self.retrieved, "e")
            self.assertFalse(inside.exists())

    def test_cli_requires_retrieval_time_and_evidence_together_and_an_offset(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "export.csv"
            source.write_bytes(export(JULY))
            for args in (["--retrieved-at", "2025-07-07T18:00:00-04:00"], ["--retrieved-evidence", "x"],
                         ["--retrieved-at", "2025-07-07T18:00:00", "--retrieved-evidence", "x"]):
                argv = ["normalize", "--input", str(source), "--archive-dir", str(Path(directory) / "a"), *args]
                with self.subTest(args=args), mock.patch.object(sys, "argv", argv), self.assertRaises(SystemExit):
                    self.script.main()

    def test_cli_estimates_the_retrieval_time_from_the_file_when_none_is_given(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "export.csv"
            source.write_bytes(export(JULY))
            moment = datetime(2025, 7, 7, 18, 0, tzinfo=EDT).timestamp()
            os.utime(source, (moment, moment))
            argv = ["normalize", "--input", str(source), "--archive-dir", str(Path(directory) / "a")]
            with mock.patch.object(sys, "argv", argv), self.assertLogs(level="WARNING") as logs:
                self.assertEqual(self.script.main(), 0)
            self.assertIn("estimate", logs.output[0])
            meta = json.loads(next((Path(directory) / "a").glob("*-tradingview-spx-ohlc.json")).read_text())
            self.assertEqual(meta["retrieved_at_evidence"], "estimated from the downloaded file's modification time")
            self.assertEqual(datetime.fromisoformat(meta["retrieved_at"]).timestamp(), moment)

    def test_the_repository_holds_no_tradingview_data(self):
        offenders = [p for pattern in ("*tradingview*", "*SP_DLY*") for p in ROOT.rglob(pattern) if p.suffix in {".csv", ".json"}]
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
