import hashlib
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from cycle_research import archive_io, history, history_report
from cycle_research.registry import ROOT

D = Decimal
REQUEST = {"start": "2024-01-02", "through": "2024-01-02"}
RETRIEVED = "2024-01-03T00:00:00-05:00"


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT.parent / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def bar(low, high, open_=None, close=None):
    return tuple(D(str(v)) for v in (open_ or low, high, low, close or high))


class TestHistory(unittest.TestCase):
    def test_extracts_are_validated(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "x.csv"
            header = "instrument,date,open,high,low,close\n"
            path.write_text(header + "SPX,2024-01-02,10,12,9,11\n")
            self.assertEqual(history.read_ohlc(path)[date(2024, 1, 2)], bar(9, 12, 10, 11))
            for text, message in ((header + "SPX,2024-01-02,10,12,9,11\nSPX,2024-01-02,10,12,9,11\n", "duplicate"),
                                  (header + "ES,2024-01-02,10,12,9,11\n", "identify SPX"),
                                  (header + "SPX,2024-01-02,10,12,-9,11\n", "positive"),
                                  (header + "SPX,2024-01-02,10,nan,9,11\n", "finite"),
                                  ("wrong\n", "unexpected OHLC header")):
                path.write_text(text)
                with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                    history.read_ohlc(path)

    def test_bar_issues_flag_bounds_and_weekends(self):
        bars = {date(2024, 1, 2): bar(9, 12), date(2024, 1, 3): (D(10), D(9), D(8), D(11)), date(2024, 1, 6): bar(9, 12)}
        self.assertEqual(history.bar_issues(bars), [(date(2024, 1, 3), "invalid OHLC bounds"), (date(2024, 1, 6), "weekend")])

    def test_comparison_uses_the_cent_threshold(self):
        day = date(2024, 1, 2)
        first = {day: bar(100, 110), date(2024, 1, 3): bar(100, 110)}
        same = {day: bar(100, 110)}
        self.assertEqual(history.compare_ohlc(first, same), ([], [date(2024, 1, 3)], []))
        off = {day: (D(100), D("110.01"), D(100), D("110.00"))}
        differences, _, _ = history.compare_ohlc({day: bar(100, 110)}, off)
        self.assertEqual([(d, f, str(s)) for d, f, s in differences], [(day, "high", "0.01")])
        closes, only_bars, only_closes = history.compare_closes(first, {day: D("110.00"), date(2024, 1, 4): D(1)})
        self.assertEqual((closes, only_bars, only_closes), ([], [date(2024, 1, 3)], [date(2024, 1, 4)]))
        self.assertEqual(history.compare_closes(first, {day: D("109.99")})[0][0][2], D("0.01"))

    def test_calendar_gaps_use_holiday_rules_and_known_closures(self):
        days = [date(2024, 7, 2), date(2024, 7, 3), date(2024, 7, 5)]  # July 4 is a holiday
        self.assertEqual(history.calendar_gaps(days, date(2024, 7, 2), date(2024, 7, 5)), ([], [], []))
        self.assertEqual(history.calendar_gaps(days + [date(2024, 7, 4)], date(2024, 7, 2), date(2024, 7, 5))[1], [date(2024, 7, 4)])
        self.assertEqual(history.calendar_gaps([date(2024, 7, 2), date(2024, 7, 5)], date(2024, 7, 2), date(2024, 7, 5))[0], [date(2024, 7, 3)])
        january = [date(2025, 1, 8), date(2025, 1, 10)]  # 2025-01-09 was a national day of mourning
        self.assertEqual(history.calendar_gaps(january, date(2025, 1, 8), date(2025, 1, 10)), ([], [], [date(2025, 1, 9)]))

    def test_sidecar_must_match_its_file(self):
        archive = load_script("archive_spx_history")
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            path, meta = archive.write_extract(directory, "x", ["date", "close"], [["2024-01-02", "10.00"]],
                                               {"provider": "P", "source_url": "u"}, "2024-01-03T00:00:00-05:00", REQUEST)
            self.assertEqual(history.read_sidecar(path)["coverage"], {"first": "2024-01-02", "last": "2024-01-02", "rows": 1})
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.with_suffix(".json").stat().st_mode), 0o600)
            self.assertIn("Private archive only", meta["license"])
            with self.assertRaisesRegex(ValueError, "immutable"):
                archive.write_extract(directory, "x", ["date", "close"], [["2024-01-02", "11.00"]], {}, RETRIEVED, REQUEST)
            path.write_text("date,close\n2024-01-02,99.00\n")
            with self.assertRaisesRegex(ValueError, "does not match"):
                history.read_sidecar(path)
            path.with_suffix(".json").write_text(json.dumps({**meta, "filename": "other.csv"}))
            with self.assertRaisesRegex(ValueError, "different file"):
                history.read_sidecar(path)

    def test_report_lists_dates_and_sizes_but_never_prices(self):
        days = [date(2026, 11, 12), date(2026, 11, 13), date(2026, 11, 16)]
        prices = {day: bar(7123.45 + i, 7223.45 + i) for i, day in enumerate(days)}
        reference = dict(prices)
        reference[days[1]] = (D("7124.46"), D("7224.40"), D("7124.46"), D("7224.46"))  # high differs by 0.06
        closes = {day: values[3] for day, values in prices.items()}
        closes[days[2]] += D("1.50")
        meta = lambda name: {"provider": name, "retrieved_at": "2026-12-02T20:00:00-05:00", "csv_sha256": "a" * 64,
                             "requested": {"start": "2026-11-12", "through": "2026-11-16"}}
        text = history_report.render((prices, meta("Primary")), (closes, meta("Closes")), (reference, meta("Reference")))
        self.assertIn("Closes differing by at least 0.01: **1**", text)
        self.assertIn("| 2026-11-16 | close | 1.50 |", text)
        self.assertIn("Fields differing by at least 0.01: **", text)
        self.assertIn("| 2026-11-13 | high |", text)
        self.assertEqual(text, history_report.render((prices, meta("Primary")), (closes, meta("Closes")), (reference, meta("Reference"))))
        self.assertIsNone(re.search(r"7[12]\d\d\.\d\d", text), "report must not contain prices")

    def test_repository_holds_no_extracts(self):
        offenders = [p for pattern in ("*ohlc*", "*sp500*", "*yahoo*", "*fred*") for p in ROOT.rglob(pattern)
                     if p.suffix in {".csv", ".json"}]
        self.assertEqual(offenders, [])

    def test_archive_destination_inside_the_checkout_is_rejected(self):
        archive = load_script("archive_spx_history")
        inside = ROOT.parent / "archive_probe_not_created"
        with self.assertRaisesRegex(ValueError, "inside the checkout"):
            archive.write_extract(inside, "x", ["date", "close"], [["2024-01-02", "10.00"]], {}, RETRIEVED, REQUEST)
        self.assertFalse(inside.exists())
        with tempfile.TemporaryDirectory() as directory:
            link = Path(directory) / "link"
            link.symlink_to(ROOT)  # a symlink into the checkout resolves to the checkout
            with self.assertRaisesRegex(ValueError, "inside the checkout"):
                archive.write_extract(link / "sub", "x", ["date", "close"], [["2024-01-02", "10.00"]], {}, RETRIEVED, REQUEST)
            self.assertEqual(list(ROOT.glob("sub")), [])
        with self.assertRaisesRegex(ValueError, "inside the checkout"):
            history.require_private(ROOT.parent)

    def test_archive_files_are_owner_only_from_creation_even_with_an_open_umask(self):
        archive = load_script("archive_spx_history")
        previous = os.umask(0)
        try:
            with tempfile.TemporaryDirectory() as directory:
                path, _ = archive.write_extract(Path(directory), "x", ["date", "close"], [["2024-01-02", "10.00"]], {}, RETRIEVED, REQUEST)
                for written in (path, path.with_suffix(".json")):
                    self.assertEqual(stat.S_IMODE(written.stat().st_mode), 0o600)
                self.assertEqual([p.name for p in Path(directory).iterdir() if p.name.startswith(".tmp-")], [])
        finally:
            os.umask(previous)

    def test_interrupted_publish_stays_private_and_a_retry_recovers(self):
        archive = load_script("archive_spx_history")
        args = (["date", "close"], [["2024-01-02", "10.00"]], {"provider": "P"}, RETRIEVED, REQUEST)
        previous = os.umask(0)
        try:
            with tempfile.TemporaryDirectory() as directory:
                directory = Path(directory)
                real_link, calls = os.link, []

                def failing_second_link(source, target):
                    calls.append(target)
                    if len(calls) == 2:
                        raise OSError("simulated sidecar failure")
                    return real_link(source, target)

                with mock.patch.object(os, "link", failing_second_link), self.assertRaises(OSError):
                    archive.write_extract(directory, "x", *args)
                orphan = directory / "x.csv"
                self.assertTrue(orphan.exists() and not (directory / "x.json").exists())
                self.assertEqual(stat.S_IMODE(orphan.stat().st_mode), 0o600)
                self.assertEqual([p.name for p in directory.iterdir() if p.name.startswith(".tmp-")], [])
                path, _ = archive.write_extract(directory, "x", *args)  # the retry proceeds
                self.assertEqual(history.read_sidecar(path)["coverage"]["rows"], 1)
                self.assertEqual((directory / "x.csv.incomplete").read_bytes(), b"date,close\n2024-01-02,10.00\n")
                self.assertEqual(stat.S_IMODE((directory / "x.csv.incomplete").stat().st_mode), 0o600)
                self.assertEqual(list(directory.glob("*x.csv")), [path])  # the orphan is not matched as an extract
        finally:
            os.umask(previous)

    def test_failure_before_publishing_leaves_nothing_and_retries_cleanly(self):
        archive = load_script("archive_spx_history")
        args = (["date", "close"], [["2024-01-02", "10.00"]], {}, RETRIEVED, REQUEST)
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            real, calls = archive_io.write_private, []

            def failing_sidecar(path, text):
                calls.append(path)
                if len(calls) == 2:
                    raise OSError("disk full")
                return real(path, text)

            with mock.patch.object(archive_io, "write_private", failing_sidecar), self.assertRaises(OSError):
                archive.write_extract(directory, "x", *args)
            self.assertEqual(list(directory.iterdir()), [])
            archive.write_extract(directory, "x", *args)
            self.assertEqual(sorted(p.name for p in directory.iterdir()), ["x.csv", "x.json"])

    def test_a_bar_on_a_known_closure_is_flagged(self):
        days = [date(2025, 1, 8), date(2025, 1, 9), date(2025, 1, 10)]
        self.assertEqual(history.calendar_gaps(days, date(2025, 1, 8), date(2025, 1, 10)), ([], [date(2025, 1, 9)], []))

    def test_coverage_is_checked_against_the_requested_window(self):
        meta = {"filename": "x.csv", "requested": {"start": "2024-07-02", "through": "2024-07-05"}}
        complete = [date(2024, 7, 2), date(2024, 7, 3), date(2024, 7, 5)]
        self.assertEqual(history.extract_coverage(complete, meta)[2:], ([], [], []))
        omitted_last = history.extract_coverage(complete[:-1], meta)
        self.assertEqual(omitted_last[2], [date(2024, 7, 5)])  # a provider that drops the latest requested session
        omitted_first = history.extract_coverage(complete[1:], meta)
        self.assertEqual(omitted_first[2], [date(2024, 7, 2)])
        self.assertEqual(history.extract_coverage(complete + [date(2024, 7, 8)], meta)[3], [date(2024, 7, 8)])  # outside the window
        legacy = {"filename": "y.csv", "coverage": {"start": "2024-07-02", "end": "2024-07-05"}}
        self.assertEqual(history.requested_coverage(legacy), (date(2024, 7, 2), date(2024, 7, 5)))
        with self.assertRaisesRegex(ValueError, "no requested coverage"):
            history.requested_coverage({"filename": "z.csv", "coverage": {"first": "2024-07-02", "last": "2024-07-05", "rows": 3}})

    def test_report_shows_a_source_that_omits_the_latest_requested_session(self):
        days = [date(2026, 11, 12), date(2026, 11, 13), date(2026, 11, 16)]
        prices = {day: bar(7123.45 + i, 7223.45 + i) for i, day in enumerate(days)}
        meta = {"provider": "P", "retrieved_at": "t", "csv_sha256": "a" * 64, "requested": {"start": "2026-11-12", "through": "2026-11-16"}}
        short = {day: values[3] for day, values in list(prices.items())[:-1]}
        text = history_report.render((prices, meta), (short, meta), (prices, meta))
        self.assertIn("| Close cross-check | 2026-11-12 to 2026-11-16 | 2026-11-16 | none |", text)
        self.assertIn("| Primary OHLC | 2026-11-12 to 2026-11-16 | none | none |", text)

    def test_check_script_refuses_a_primary_extract_that_does_not_cover_its_request(self):
        archive, check = load_script("archive_spx_history"), load_script("check_spx_history")
        rows = [["SPX", "2024-07-02", "10", "12", "9", "11"], ["SPX", "2024-07-03", "10", "12", "9", "11"]]  # 2024-07-05 omitted
        request = {"start": "2024-07-02", "through": "2024-07-05"}
        before = hashlib.sha256(check.REPORT.read_bytes()).hexdigest() if check.REPORT.exists() else None
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            archive.write_extract(directory, "2024-07-05-yahoo-spx-ohlc", "instrument date open high low close".split(), rows,
                                  {"provider": "P"}, "2024-07-05T21:00:00+00:00", request)
            archive.write_extract(directory, "2024-07-05-fred-sp500-close", ["date", "close"], [["2024-07-02", "11"]], {}, "2024-07-05T21:00:00+00:00", request)
            archive.write_extract(directory, "2024-07-05-chartexchange-spx-ohlc", "instrument date open high low close".split(), rows,
                                  {}, "2024-07-05T21:00:00+00:00", request)
            with mock.patch.object(sys, "argv", ["check", "--archive-dir", str(directory)]), self.assertLogs(level="ERROR") as logs:
                self.assertEqual(check.main(), 1)
        self.assertIn("does not cover its requested window cleanly", logs.output[0])
        self.assertEqual(hashlib.sha256(check.REPORT.read_bytes()).hexdigest() if check.REPORT.exists() else None, before)

    def test_retry_reuses_a_verified_archive_and_continues_with_the_missing_provider(self):
        archive = load_script("archive_spx_history")
        header = "instrument date open high low close".split()
        yahoo_rows = [["SPX", "2024-07-02", "10", "12", "9", "11"], ["SPX", "2024-07-03", "10", "12", "9", "11"],
                      ["SPX", "2024-07-05", "10", "12", "9", "11"]]
        fred_rows = [["2024-07-02", "11"], ["2024-07-03", "11"], ["2024-07-05", "11"]]
        calls = {"yahoo": 0, "fred": 0}
        outage = {"fred": True}

        def fake_yahoo(start, through):
            calls["yahoo"] += 1
            return header, yahoo_rows

        def fake_fred(start, through):
            calls["fred"] += 1
            if outage["fred"]:
                raise subprocess.CalledProcessError(22, "curl")
            return ["date", "close"], fred_rows

        def run(directory, start="2024-07-01"):
            argv = ["archive", "--archive-dir", str(directory), "--start", start]
            with mock.patch.object(sys, "argv", argv), mock.patch.object(archive, "fetch_yahoo", fake_yahoo), \
                    mock.patch.object(archive, "fetch_fred", fake_fred), \
                    mock.patch.object(archive.sessions, "completed_through", lambda as_of, now: date(2024, 7, 5)):
                return archive.main()

        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            yahoo = [directory / "2024-07-05-yahoo-spx-ohlc.csv", directory / "2024-07-05-yahoo-spx-ohlc.json"]
            fred = [directory / "2024-07-05-fred-sp500-close.csv", directory / "2024-07-05-fred-sp500-close.json"]
            self.assertEqual(run(directory), 1)  # a transient FRED outage after Yahoo succeeded
            self.assertTrue(all(p.exists() for p in yahoo) and not any(p.exists() for p in fred))
            first = [p.read_bytes() for p in yahoo]
            modes = [stat.S_IMODE(p.stat().st_mode) for p in yahoo]
            self.assertEqual(run(directory), 1)  # the outage persists: Yahoo is reused and FRED is tried again
            self.assertEqual(calls, {"yahoo": 1, "fred": 2})  # Yahoo was reused, not refetched
            self.assertEqual([p.read_bytes() for p in yahoo], first)
            outage["fred"] = False
            self.assertEqual(run(directory), 0)  # the full command, run again, completes the missing provider
            self.assertEqual(calls, {"yahoo": 1, "fred": 3})
            self.assertEqual([p.read_bytes() for p in yahoo], first)  # the first archive is byte-for-byte intact
            self.assertEqual([stat.S_IMODE(p.stat().st_mode) for p in yahoo], modes)
            for path in (yahoo[0], fred[0]):
                self.assertEqual(history.read_sidecar(path)["requested"], {"start": "2024-07-01", "through": "2024-07-05"})
            snapshot = {p.name: p.read_bytes() for p in directory.iterdir()}
            self.assertEqual(run(directory), 0)  # a third run changes nothing and fetches nothing
            self.assertEqual(calls, {"yahoo": 1, "fred": 3})
            self.assertEqual({p.name: p.read_bytes() for p in directory.iterdir()}, snapshot)
            self.assertEqual([p.name for p in directory.iterdir() if p.name.startswith(".tmp-") or "incomplete" in p.name], [])

    def test_retry_refuses_an_archive_for_a_different_window_or_with_a_bad_hash(self):
        archive = load_script("archive_spx_history")
        header = "instrument date open high low close".split()
        rows = [["SPX", "2024-07-02", "10", "12", "9", "11"], ["SPX", "2024-07-03", "10", "12", "9", "11"],
                ["SPX", "2024-07-05", "10", "12", "9", "11"]]
        fetched = []

        def fake_yahoo(start, through):
            fetched.append(start)
            return header, rows

        def run(directory, start):
            argv = ["archive", "--archive-dir", str(directory), "--start", start]
            with mock.patch.object(sys, "argv", argv), mock.patch.object(archive, "fetch_yahoo", fake_yahoo), \
                    mock.patch.object(archive, "fetch_fred", lambda s, t: (["date", "close"], [["2024-07-02", "11"]])), \
                    mock.patch.object(archive.sessions, "completed_through", lambda as_of, now: date(2024, 7, 5)):
                return archive.main()

        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            self.assertEqual(run(directory, "2024-07-01"), 0)
            before = {p.name: p.read_bytes() for p in directory.iterdir()}
            with self.assertLogs(level="ERROR") as logs:
                self.assertEqual(run(directory, "2024-06-03"), 1)  # same day, different requested window
            self.assertIn("immutable", logs.output[0])
            self.assertEqual({p.name: p.read_bytes() for p in directory.iterdir()}, before)
            csv_path = directory / "2024-07-05-yahoo-spx-ohlc.csv"
            csv_path.write_text(csv_path.read_text().replace("10,12,9,11", "10,12,9,99", 1))
            tampered = csv_path.read_bytes()
            with self.assertLogs(level="ERROR") as logs:
                self.assertEqual(run(directory, "2024-07-01"), 1)  # the archive no longer matches its sidecar hash
            self.assertIn("does not match", logs.output[0])
            self.assertEqual(csv_path.read_bytes(), tampered)  # nothing was overwritten
            self.assertEqual(len(fetched), 1)  # neither refused run refetched


HEADER = "instrument date open high low close".split()
THREE = [["SPX", "2024-07-02", "10", "12", "9", "11"], ["SPX", "2024-07-03", "10", "12", "9", "11"],
         ["SPX", "2024-07-05", "10", "12", "9", "11"]]
FRED_ROWS = [["2024-07-02", "11"], ["2024-07-03", "11"], ["2024-07-05", "11"]]


def run_archive(directory, flags, yahoo, fred, hour, archive=None):
    """Run the archive CLI for a fixed requested window at a fixed retrieval time."""
    archive = archive or load_script("archive_spx_history")
    moment = datetime(2024, 7, 5, hour, 30, 15, tzinfo=timezone.utc)

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment

    argv = ["archive", "--archive-dir", str(directory), "--start", "2024-07-02", *flags]
    with mock.patch.object(sys, "argv", argv), mock.patch.object(archive, "fetch_yahoo", yahoo), \
            mock.patch.object(archive, "fetch_fred", fred), mock.patch.object(archive, "datetime", Frozen), \
            mock.patch.object(archive.sessions, "completed_through", lambda as_of, now: date(2024, 7, 5)):
        return archive.main()


class TestNewRetrieval(unittest.TestCase):
    def fetchers(self, yahoo_rows, calls):
        def yahoo(start, through):
            calls["yahoo"] += 1
            return HEADER, yahoo_rows

        def fred(start, through):
            calls["fred"] += 1
            return ["date", "close"], FRED_ROWS

        return yahoo, fred

    def test_new_retrieval_saves_a_backfilled_snapshot_and_keeps_the_original(self):
        calls = {"yahoo": 0, "fred": 0}
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            yahoo, fred = self.fetchers(THREE[:-1], calls)  # the provider's first snapshot lacks the latest session
            self.assertEqual(run_archive(directory, [], yahoo, fred, 21), 0)
            original = directory / "2024-07-05-yahoo-spx-ohlc.csv"
            before = {p.name: p.read_bytes() for p in directory.iterdir()}
            backfilled, fred = self.fetchers(THREE, calls)
            self.assertEqual(run_archive(directory, [], backfilled, fred, 22), 0)  # without the flag the old extract is reused
            self.assertEqual(calls["yahoo"], 1)
            self.assertEqual(run_archive(directory, ["--new-retrieval", "backfill"], backfilled, fred, 23), 0)
            self.assertEqual(calls["yahoo"], 2)
            fresh = directory / "2024-07-05-backfill-yahoo-spx-ohlc.csv"
            self.assertTrue(fresh.exists() and (directory / "2024-07-05-backfill-fred-sp500-close.csv").exists())
            self.assertEqual({n: b for n, b in ((p.name, p.read_bytes()) for p in directory.iterdir()) if n in before}, before)
            self.assertEqual(history.read_sidecar(fresh)["retrieval_tag"], "backfill")
            self.assertEqual(history.read_sidecar(fresh)["requested"], history.read_sidecar(original)["requested"])
            self.assertEqual(len(history.read_ohlc(original)), 2)
            self.assertEqual(len(history.read_ohlc(fresh)), 3)
            self.assertEqual(sorted(p.name for p in directory.glob("*-yahoo-spx-ohlc.csv")), [fresh.name, original.name])

    def test_selection_uses_retrieval_time_not_the_filename(self):
        calls = {"yahoo": 0, "fred": 0}
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            old, fred = self.fetchers(THREE[:-1], calls)
            new, _ = self.fetchers(THREE, calls)
            run_archive(directory, [], old, fred, 21)
            run_archive(directory, ["--new-retrieval", "backfill"], new, fred, 23)
            names = sorted(p.name for p in directory.glob("*-yahoo-spx-ohlc.csv"))
            self.assertEqual(names[-1], "2024-07-05-yahoo-spx-ohlc.csv")  # the stale extract sorts last by name
            chosen, meta, older = history.select_extracts(directory, "*-yahoo-spx-ohlc.csv")
            self.assertEqual(chosen.name, "2024-07-05-backfill-yahoo-spx-ohlc.csv")
            self.assertEqual([m["filename"] for m in older], ["2024-07-05-yahoo-spx-ohlc.csv"])
            self.assertEqual(history.extract_coverage(history.read_ohlc(chosen), meta)[2], [])
            stale_meta = older[0]
            self.assertEqual(history.extract_coverage(history.read_ohlc(directory / stale_meta["filename"]), stale_meta)[2],
                             [date(2024, 7, 5)])
            with self.assertRaisesRegex(ValueError, "No archived extract"):
                history.select_extracts(directory, "*-missing.csv")
            sidecar = directory / "2024-07-05-yahoo-spx-ohlc.json"
            original = sidecar.read_text()
            stamp = history.read_sidecar(directory / "2024-07-05-yahoo-spx-ohlc.csv")["retrieved_at"]
            for bad, message in (("t", "must be an ISO timestamp with a timezone offset"),
                                 ("2024-07-05T21:00:00", "no timezone offset")):
                sidecar.write_text(original.replace(stamp, bad))
                with self.subTest(timestamp=bad):
                    for call in (lambda: history.select_extracts(directory, "*-yahoo-spx-ohlc.csv"),
                                 lambda: history.read_sidecar(directory / "2024-07-05-yahoo-spx-ohlc.csv")):
                        with self.assertRaisesRegex(ValueError, message):
                            call()
            sidecar.write_text(original)
            restored = history.retrieval_time(history.read_sidecar(directory / "2024-07-05-yahoo-spx-ohlc.csv"))
            self.assertIsNotNone(restored.utcoffset())  # a valid sidecar carries a timezone offset

    def test_the_same_tag_continues_a_partial_new_retrieval(self):
        calls = {"yahoo": 0, "fred": 0}
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            yahoo, fred = self.fetchers(THREE, calls)

            def failing_fred(start, through):
                calls["fred"] += 1
                raise subprocess.CalledProcessError(22, "curl")

            flags = ["--new-retrieval", "r2"]
            self.assertEqual(run_archive(directory, flags, yahoo, failing_fred, 21), 1)
            first = (directory / "2024-07-05-r2-yahoo-spx-ohlc.csv").read_bytes()
            self.assertEqual(run_archive(directory, flags, yahoo, fred, 22), 0)  # the same tag reuses Yahoo and adds FRED
            self.assertEqual(calls["yahoo"], 1)
            self.assertEqual((directory / "2024-07-05-r2-yahoo-spx-ohlc.csv").read_bytes(), first)
            self.assertTrue((directory / "2024-07-05-r2-fred-sp500-close.csv").exists())

    def test_an_automatic_tag_has_the_retrieval_time_and_a_unique_suffix(self):
        calls = {"yahoo": 0, "fred": 0}
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            yahoo, fred = self.fetchers(THREE, calls)
            archive = load_script("archive_spx_history")
            with mock.patch.object(archive.secrets, "token_hex", return_value="aaaaaa"), self.assertLogs(level="INFO") as logs:
                self.assertEqual(run_archive(directory, ["--new-retrieval"], yahoo, fred, 21, archive=archive), 0)
            self.assertTrue((directory / "2024-07-05-r20240705T213015Zaaaaaa-yahoo-spx-ohlc.csv").exists())
            self.assertTrue(any("re-run with --new-retrieval r20240705T213015Zaaaaaa" in line for line in logs.output))

    def test_two_bare_retrievals_in_one_second_make_separate_extracts(self):
        calls = {"yahoo": 0, "fred": 0}
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            yahoo, fred = self.fetchers(THREE, calls)
            archive = load_script("archive_spx_history")
            with mock.patch.object(archive.secrets, "token_hex", side_effect=["aaaaaa", "bbbbbb"]):
                self.assertEqual(run_archive(directory, ["--new-retrieval"], yahoo, fred, 21, archive=archive), 0)
                first = {p.name: p.read_bytes() for p in directory.iterdir()}
                self.assertEqual(run_archive(directory, ["--new-retrieval"], yahoo, fred, 21, archive=archive), 0)  # same clock second
            self.assertEqual(calls, {"yahoo": 2, "fred": 2})  # the second command fetched instead of reusing
            self.assertEqual(len(list(directory.glob("*-yahoo-spx-ohlc.csv"))), 2)
            self.assertEqual({n: b for n, b in ((p.name, p.read_bytes()) for p in directory.iterdir()) if n in first}, first)
            with mock.patch.object(archive.secrets, "token_hex", side_effect=["aaaaaa"]):
                with self.assertLogs(level="INFO") as logs:  # an explicit tag, unlike an automatic one, is a retry
                    self.assertEqual(run_archive(directory, ["--new-retrieval", "r20240705T213015Zaaaaaa"], yahoo, fred, 21, archive=archive), 0)
            self.assertEqual(calls, {"yahoo": 2, "fred": 2})
            self.assertTrue(any("reusing the verified archive" in line for line in logs.output))

    def test_selection_ranks_by_the_last_session_present_not_the_requested_window(self):
        calls = {"yahoo": 0, "fred": 0}
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            complete, fred = self.fetchers(THREE, calls)
            short, _ = self.fetchers(THREE[:-1], calls)
            run_archive(directory, [], complete, fred, 21)
            run_archive(directory, ["--new-retrieval", "late"], short, fred, 23)  # newer, same request, bars end a session early
            late = history.read_sidecar(directory / "2024-07-05-late-yahoo-spx-ohlc.csv")
            self.assertEqual(late["requested"]["through"], "2024-07-05")
            chosen, meta, older = history.select_extracts(directory, "*-yahoo-spx-ohlc.csv")
            self.assertEqual(chosen.name, "2024-07-05-yahoo-spx-ohlc.csv")  # the complete extract keeps its place
            self.assertEqual([m["filename"] for m in older], ["2024-07-05-late-yahoo-spx-ohlc.csv"])
            self.assertEqual(history.last_session(chosen), date(2024, 7, 5))
            # With equal last sessions the later retrieval wins.
            run_archive(directory, ["--new-retrieval", "again"], complete, fred, 23)
            self.assertEqual(history.select_extracts(directory, "*-yahoo-spx-ohlc.csv")[0].name, "2024-07-05-again-yahoo-spx-ohlc.csv")
            empty = directory / "x-empty-yahoo-spx-ohlc.csv"
            empty.write_text("instrument,date,open,high,low,close\n")
            archive = load_script("archive_spx_history")
            empty.with_suffix(".json").write_text(json.dumps({"filename": empty.name, "retrieved_at": RETRIEVED,
                                                              "csv_sha256": history.sha256_file(empty), "requested": REQUEST}))
            with self.assertRaisesRegex(ValueError, "holds no sessions"):
                history.select_extracts(directory, "*-yahoo-spx-ohlc.csv")

    def test_a_tag_must_be_a_plain_label(self):
        calls = {"yahoo": 0, "fred": 0}
        with tempfile.TemporaryDirectory() as directory:
            yahoo, fred = self.fetchers(THREE, calls)
            for bad in ("../escape", "a b", "x" * 33):
                with self.subTest(tag=bad), self.assertRaises(SystemExit):
                    run_archive(Path(directory), ["--new-retrieval", bad], yahoo, fred, 21)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_report_lists_superseded_extracts_and_is_unchanged_without_them(self):
        days = [date(2026, 11, 12), date(2026, 11, 13), date(2026, 11, 16)]
        prices = {day: bar(7123.45 + i, 7223.45 + i) for i, day in enumerate(days)}
        meta = {"provider": "P", "retrieved_at": "2026-12-08T09:00:00-05:00", "csv_sha256": "b" * 64,
                "requested": {"start": "2026-11-12", "through": "2026-11-16"}}
        older = {**meta, "retrieved_at": "2026-12-07T17:00:00-05:00", "csv_sha256": "c" * 64, "coverage": {"rows": 2}}
        plain = history_report.render((prices, meta), ({d: v[3] for d, v in prices.items()}, meta), (prices, meta))
        self.assertNotIn("Superseded extracts", plain)
        self.assertEqual(plain, history_report.render((prices, meta), ({d: v[3] for d, v in prices.items()}, meta), (prices, meta),
                                                      superseded={"Primary OHLC": []}))
        text = history_report.render((prices, meta), ({d: v[3] for d, v in prices.items()}, meta), (prices, meta),
                                     superseded={"Primary OHLC": [{**older, "retrieval_tag": "first"}]})
        self.assertIn("## Superseded extracts", text)
        self.assertIn("| Primary OHLC | first | 2026-12-07T17:00:00-05:00 | 2026-11-12 to 2026-11-16 | 2 | `" + "c" * 64 + "` |", text)
