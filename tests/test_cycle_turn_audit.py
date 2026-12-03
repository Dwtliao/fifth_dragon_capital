import csv
import hashlib
import json
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from cycle_research import history
from cycle_research import turn_audit as ta
from cycle_research import walk_forward as wf

CALENDAR = history.rule_sessions(date(2021, 3, 1), date(2021, 4, 30))
MID = CALENDAR[20]


def bars_with(lows, skip=()):
    """Bars for every calendar session. `lows` maps a session to its low, others sit at 100."""
    return {day: (Decimal(100), Decimal(110), Decimal(lows.get(day, 100)), Decimal(100)) for day in CALENDAR if day not in skip}


def flat_but(day, low):
    return {d: 100 for d in CALENDAR} | {day: low}


class TestClassify(unittest.TestCase):
    def test_unique_low_is_verified_and_confirms_on_the_fifth_following_session(self):
        bars = bars_with(flat_but(MID, 90))
        self.assertEqual(ta.classify(MID, bars, CALENDAR), (ta.VERIFIED, CALENDAR[25]))

    def test_confirmation_counts_sessions_not_calendar_days(self):
        day = date(2021, 3, 30)  # the sessions after it cross the Good Friday closure
        position = CALENDAR.index(day)
        self.assertNotIn(date(2021, 4, 2), CALENDAR)
        disposition, confirmed = ta.classify(day, bars_with(flat_but(day, 90)), CALENDAR)
        self.assertEqual((disposition, confirmed), (ta.VERIFIED, CALENDAR[position + 5]))
        self.assertEqual(confirmed, date(2021, 4, 7))

    def test_equal_lows_in_the_window_are_tied(self):
        lows = flat_but(MID, 90) | {CALENDAR[22]: 90}
        self.assertEqual(ta.classify(MID, bars_with(lows), CALENDAR), ("tied_low", None))

    def test_a_lower_low_inside_the_window_is_not_a_low(self):
        lows = flat_but(MID, 90) | {CALENDAR[15]: 89}
        self.assertEqual(ta.classify(MID, bars_with(lows), CALENDAR), ("not_a_low", None))

    def test_a_lower_low_just_outside_the_window_does_not_matter(self):
        lows = flat_but(MID, 90) | {CALENDAR[14]: 80, CALENDAR[26]: 80}
        self.assertEqual(ta.classify(MID, bars_with(lows), CALENDAR)[0], ta.VERIFIED)

    def test_a_weekend_is_not_a_session(self):
        self.assertEqual(ta.classify(date(2021, 3, 14), bars_with({}), CALENDAR), ("non_session", None))

    def test_a_missing_bar_in_the_window_is_incomplete_even_if_the_low_looks_right(self):
        bars = bars_with(flat_but(MID, 90), skip={CALENDAR[24]})
        self.assertEqual(ta.classify(MID, bars, CALENDAR), ("incomplete_coverage", None))

    def test_a_missing_bar_outside_the_window_is_ignored(self):
        bars = bars_with(flat_but(MID, 90), skip={CALENDAR[26]})
        self.assertEqual(ta.classify(MID, bars, CALENDAR)[0], ta.VERIFIED)

    def test_windows_that_run_past_either_end_of_the_data_are_incomplete(self):
        self.assertEqual(ta.classify(CALENDAR[4], bars_with({}), CALENDAR)[0], "incomplete_coverage")
        self.assertEqual(ta.classify(CALENDAR[-5], bars_with({}), CALENDAR)[0], "incomplete_coverage")
        self.assertEqual(ta.classify(CALENDAR[5], bars_with({}), CALENDAR)[0], "tied_low")
        self.assertEqual(ta.classify(CALENDAR[-6], bars_with({}), CALENDAR)[0], "tied_low")


class TestReplayImpact(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config, cls.sha = wf.load_config()
        cls.turns = wf.load_turns(cls.config)
        cls.same = [{"turn_id": t.turn_id, "observed_confirmation": t.confirmation.isoformat()}
                    for series in cls.turns.values() for t in series]

    def test_matching_observed_dates_change_nothing(self):
        count, changes = ta.replay_impact(self.config, self.sha, self.turns, self.same)
        self.assertEqual((count, changes), (13, []))

    def test_a_later_observed_confirmation_moves_the_next_issuance_and_the_evaluation(self):
        rows = [dict(row, observed_confirmation="2026-02-17") if row["turn_id"] == "SH-FIT-002:6" else row for row in self.same]
        _, changes = ta.replay_impact(self.config, self.sha, self.turns, rows)
        ids = dict(changes)
        self.assertEqual(set(ids), {"WF-SH-FIT-002-06", "WF-SH-FIT-002-07"})
        self.assertEqual(ids["WF-SH-FIT-002-06"], ["evaluation date"])
        self.assertEqual(ids["WF-SH-FIT-002-07"], ["issuance"])

    def test_turns_without_an_observed_date_keep_the_assumed_one(self):
        rows = [dict(row, observed_confirmation="") for row in self.same]
        self.assertEqual(ta.verified_turns(self.turns["SH-FIT-003"], rows), self.turns["SH-FIT-003"])


class TestSnapshot(unittest.TestCase):
    def archive(self, text, sha=None):
        directory = Path(tempfile.mkdtemp())
        path = directory / ta.SNAPSHOT_FILE
        path.write_text(text, encoding="utf-8")
        meta = {"filename": ta.SNAPSHOT_FILE, "csv_sha256": sha or hashlib.sha256(text.encode()).hexdigest(),
                "retrieved_at": "2026-12-02T19:50:57-05:00", "requested": {"start": "2019-01-01", "through": "2026-12-02"}}
        path.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
        return directory

    def test_a_file_that_is_not_the_pinned_snapshot_is_refused_even_with_a_matching_sidecar(self):
        directory = self.archive("instrument,date,open,high,low,close\nSPX,2019-01-02,1,2,1,2\n")
        with self.assertRaisesRegex(ValueError, "pinned snapshot"):
            ta.load_snapshot(directory)

    def test_a_file_that_fails_its_sidecar_hash_is_refused(self):
        directory = self.archive("instrument,date,open,high,low,close\n", sha="0" * 64)
        with self.assertRaisesRegex(ValueError, "hash does not match"):
            ta.load_snapshot(directory)


class TestCommittedAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with ta.AUDIT_CSV.open(encoding="utf-8", newline="") as file:
            cls.rows = list(csv.DictReader(file))

    def test_one_row_per_fitted_turn_of_the_walk_forward_cohort(self):
        config, _ = wf.load_config()
        expected = [t.turn_id for series in wf.load_turns(config).values() for t in series]
        self.assertEqual([row["turn_id"] for row in self.rows], expected)

    def test_the_sunday_turn_is_non_session_and_every_other_turn_is_verified_with_its_assumed_confirmation(self):
        for row in self.rows:
            if row["date"] == "2024-04-14":
                self.assertEqual((row["disposition"], row["observed_confirmation"]), ("non_session", ""))
            else:
                self.assertEqual(row["disposition"], ta.VERIFIED)
                self.assertEqual(row["observed_confirmation"], row["assumed_confirmation"])

    def test_committed_outputs_match_a_fresh_audit_when_the_private_archive_is_present(self):
        if not (history.DEFAULT_ARCHIVE / ta.SNAPSHOT_FILE).exists():
            self.skipTest("private archive not available")
        for path, text in ta.outputs(history.DEFAULT_ARCHIVE).items():
            self.assertEqual(path.read_text(encoding="utf-8"), text, path.name)
