import importlib.util
import json
import re
import stat
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from cycle_research import history, history_report
from cycle_research.registry import ROOT

D = Decimal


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
                                               {"provider": "P", "source_url": "u"}, "2024-01-03T00:00:00-05:00")
            self.assertEqual(history.read_sidecar(path)["coverage"], {"first": "2024-01-02", "last": "2024-01-02", "rows": 1})
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.with_suffix(".json").stat().st_mode), 0o600)
            self.assertIn("Private archive only", meta["license"])
            with self.assertRaisesRegex(ValueError, "immutable"):
                archive.write_extract(directory, "x", ["date", "close"], [["2024-01-02", "11.00"]], {}, "t")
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
        meta = lambda name: {"provider": name, "retrieved_at": "2026-12-02T20:00:00-05:00", "csv_sha256": "a" * 64}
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
