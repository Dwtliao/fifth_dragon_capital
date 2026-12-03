import hashlib
import json
import unittest
from dataclasses import replace
from datetime import date, timedelta

from cycle_research import regression as rg
from cycle_research import walk_forward as wf
from cycle_research import walk_forward_report as report
from cycle_research.registry import ROOT, read_rows

CONFIG = {"protocol": "walk-v1", "cohort": "analyst_turns", "min_training_turns": 5, "confirmation_sessions": 5,
          "next_increment_rule": "alternate", "series": {"S": {"model_id": "spx_weekly_primary", "unit": "weeks"}}}
SHA = "0" * 64


def synthetic(count=9, slope=100.0, intercept=1000.0, first=date(2021, 3, 5), classes=None):
    """Turns that lie exactly on a line, with weekly dates consistent with the index."""
    classes = classes or ["start"] + ["long" if i % 2 else "short" for i in range(1, count)]
    turns, total = [], 0.0
    for index, name in enumerate(classes):
        total += rg.INCREMENTS[name]
        y = round(intercept + slope * total)
        steps = y - round(intercept)
        day = rg.offset_date("weekly", first, steps) if index else first
        confirmed, basis = wf.confirmation_date(day, 5)
        turns.append(wf.Turn("S", index + 1, f"S:{index + 1}", day, float(y), name, confirmed, basis, "SRC", "v1"))
    return turns


class TestWalkForward(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config, cls.sha = wf.load_config()
        cls.turns = wf.load_turns(cls.config)
        cls.frozen, cls.scored, cls.training_only = wf.run(cls.config, cls.sha, cls.turns)

    def test_confirmation_is_the_fifth_session_strictly_after_the_turn(self):
        self.assertEqual(wf.confirmation_date(date(2025, 4, 7), 5), (date(2025, 4, 14), "nyse-2025-2028-v1"))
        self.assertEqual(wf.confirmation_date(date(2025, 11, 21), 5)[0], date(2025, 12, 1))  # Thanksgiving closure
        sunday, basis = wf.confirmation_date(date(2024, 4, 14), 5)
        self.assertEqual(sunday, date(2024, 4, 19))
        self.assertIn("unverified", basis)

    def test_series_sizes_and_issuance_equal_last_training_confirmation(self):
        counts = {}
        for row in self.frozen:
            counts[row["series_id"]] = counts.get(row["series_id"], 0) + 1
            self.assertEqual(row["issuance_date"], row["training_last_confirmation"])
            self.assertLess(date.fromisoformat(row["issuance_date"]), date.fromisoformat(row["target_date"]))
            self.assertGreaterEqual(int(row["training_turn_count"]), 5)
            self.assertEqual(row["protocol_version"], "walk-v1")
        self.assertEqual(counts, {"SH-FIT-002": 5, "SH-FIT-003": 8})
        self.assertEqual(len(self.training_only), 10)

    def test_turn_enters_training_only_on_its_confirmation_date(self):
        turns = synthetic()
        fifth = turns[4].confirmation
        with self.assertRaises(wf.InsufficientTraining):
            wf.freeze(turns, fifth - timedelta(days=1), CONFIG, SHA, "S")
        row = wf.freeze(turns, fifth, CONFIG, SHA, "S")
        self.assertEqual(row["training_turn_count"], "5")
        self.assertEqual(row["training_turn_ids"], "S:1;S:2;S:3;S:4;S:5")

    def test_insufficient_training_produces_no_forecast(self):
        turns = synthetic()
        with self.assertRaisesRegex(wf.InsufficientTraining, "4 confirmed turns"):
            wf.freeze(turns, turns[3].confirmation, CONFIG, SHA, "S")
        self.assertEqual(wf.run(CONFIG, SHA, {"S": turns[:5]})[0], [])

    def test_frozen_forecast_ignores_turns_after_issuance(self):
        turns = synthetic()
        as_of = turns[5].confirmation
        baseline = wf.freeze(turns, as_of, CONFIG, SHA, "S")
        altered = turns[:6] + [replace(turn, y=turn.y + 999, day=turn.day + timedelta(days=200),
                                        confirmation=turn.confirmation + timedelta(days=200)) for turn in turns[6:]]
        self.assertEqual(wf.freeze(altered, as_of, CONFIG, SHA, "S"), baseline)
        self.assertEqual(wf.freeze(turns[:6], as_of, CONFIG, SHA, "S"), baseline)
        later_label = turns[:6] + [replace(turns[6], increment_class="long")] + turns[7:]
        self.assertEqual(wf.freeze(later_label, as_of, CONFIG, SHA, "S"), baseline)

    def test_digest_binds_training_inputs(self):
        turns = synthetic()
        as_of = turns[5].confirmation
        baseline = wf.freeze(turns, as_of, CONFIG, SHA, "S")
        changed = [replace(turns[0], y=turns[0].y + 1)] + turns[1:]
        self.assertNotEqual(wf.freeze(changed, as_of, CONFIG, SHA, "S")["frozen_sha256"], baseline["frozen_sha256"])
        self.assertEqual(wf.freeze(turns, as_of, CONFIG, SHA, "S"), baseline)

    def test_digest_distinguishes_training_series_that_share_a_fit(self):
        turns = synthetic()
        as_of = turns[5].confirmation
        baseline = wf.freeze(turns, as_of, CONFIG, SHA, "S")
        # Moving the middle turns' dates leaves the fit, ids, cutoff and target unchanged.
        moved = [turns[0]] + [replace(turn, day=turn.day + timedelta(days=3), confirmation=turn.confirmation + timedelta(days=3))
                              for turn in turns[1:4]] + turns[4:]
        other = wf.freeze(moved, as_of, CONFIG, SHA, "S")
        shared = [k for k in baseline if k not in ("training_sha256", "frozen_sha256")]
        self.assertEqual({k: baseline[k] for k in shared}, {k: other[k] for k in shared})
        self.assertNotEqual(baseline["training_sha256"], other["training_sha256"])
        self.assertNotEqual(baseline["frozen_sha256"], other["frozen_sha256"])
        # A different training value or increment label also changes the digests.
        for change in ({"y": turns[2].y + 0.5}, {"increment_class": "long"}):
            with self.subTest(change=change):
                altered = turns[:2] + [replace(turns[2], **change)] + turns[3:]
                self.assertNotEqual(wf.freeze(altered, as_of, CONFIG, SHA, "S")["training_sha256"], baseline["training_sha256"])
        # A turn confirmed later does not enter the training digest.
        self.assertEqual(wf.freeze(turns[:6], as_of, CONFIG, SHA, "S")["training_sha256"], baseline["training_sha256"])

    def test_committed_training_digest_matches_the_turns(self):
        for row in self.frozen:
            eligible = [t for t in self.turns[row["series_id"]] if t.turn_id in row["training_turn_ids"].split(";")]
            self.assertEqual(row["training_sha256"], wf.training_digest(eligible))

    def test_next_increment_alternates_from_the_last_training_turn(self):
        turns = synthetic()
        for index in range(4, len(turns) - 1):
            row = wf.freeze(turns, turns[index].confirmation, CONFIG, SHA, "S")
            self.assertEqual(row["next_increment_class"], "short" if turns[index].increment_class == "long" else "long")
        unit = [replace(turn, increment_class="unit") for turn in turns]
        with self.assertRaisesRegex(ValueError, "short or long"):
            wf.freeze(unit, unit[5].confirmation, CONFIG, SHA, "S")

    def test_exact_cycle_is_frozen_on_the_target_and_scores_a_hit(self):
        turns = synthetic()
        for index in range(5, len(turns)):
            forecast = wf.freeze(turns[:index], turns[index - 1].confirmation, CONFIG, SHA, "S")
            self.assertEqual(forecast["target_date"], turns[index].day.isoformat())
            result = wf.score(forecast, turns[index])
            self.assertEqual((result["calendar_day_error"], result["label"]), ("0", "hit"))

    def test_window_boundaries_and_labels(self):
        turns = synthetic()
        forecast = wf.freeze(turns[:5], turns[4].confirmation, CONFIG, SHA, "S")
        target = date.fromisoformat(forecast["target_date"])
        for days, label in ((14, "hit"), (-14, "hit"), (15, "near_miss"), (28, "near_miss"), (-28, "near_miss"), (29, "miss"), (-60, "miss")):
            actual = replace(turns[5], day=target + timedelta(days=days))
            with self.subTest(days=days):
                self.assertEqual(wf.score(forecast, actual)["label"], label)
        with self.assertRaisesRegex(ValueError, "does not follow issuance"):
            wf.score(forecast, replace(turns[5], day=date.fromisoformat(forecast["issuance_date"])))

    def test_daily_errors_use_exchange_sessions(self):
        row = next(r for r in self.frozen if r["sim_id"] == "WF-SH-FIT-002-07")
        result = next(r for r in self.scored if r["sim_id"] == "WF-SH-FIT-002-07")
        self.assertEqual((result["calendar_day_error"], result["session_error"]), ("10", "6"))
        self.assertEqual(result["label"], "miss")  # six sessions is outside the +/-5 secondary window
        self.assertEqual(row["target_unit"], "sessions")

    def test_repeated_increments_are_missed_by_the_alternation_rule(self):
        by_id = {row["sim_id"]: row for row in self.frozen}
        # Row 10 of the weekly series repeats a short increment, so the alternate rule picks long.
        self.assertEqual(by_id["WF-SH-FIT-003-10"]["next_increment_class"], "long")
        self.assertEqual(self.turns["SH-FIT-003"][9].increment_class, "short")

    def test_outputs_are_deterministic_and_match_committed_files(self):
        first = report.outputs()
        self.assertEqual(first, report.outputs())
        for path, text in first.items():
            with self.subTest(path=path.name):
                self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_report_withholds_aggregates_and_labels_limits(self):
        text = report.outputs()[ROOT / "reports" / "walk_forward_walk_v1.md"]
        self.assertIn("Aggregate hit rates are withheld", text)
        self.assertIn("rule-assumed", text)
        self.assertIn("hindsight selections", text)
        self.assertIn("5 daily and 8 weekly forecasts", text)
        self.assertNotRegex(text.lower(), r"hit rate:|accuracy:|\d+%")

    def test_config_digest_and_production_ledgers_are_untouched(self):
        self.assertEqual(self.sha, hashlib.sha256(wf.CONFIG_PATH.read_bytes()).hexdigest())
        self.assertEqual({row["config_sha256"] for row in self.frozen}, {self.sha})
        names = ("cycle_forecasts.csv", "cycle_forecast_outcomes.csv", "cycle_forecast_provenance.csv",
                 "cycle_forecast_evidence.csv", "cycle_regression_inputs.csv")
        before = {n: hashlib.sha256((ROOT / "data" / n).read_bytes()).hexdigest() for n in names}
        report.outputs()
        self.assertEqual(before, {n: hashlib.sha256((ROOT / "data" / n).read_bytes()).hexdigest() for n in names})
        self.assertEqual(json.loads(wf.CONFIG_PATH.read_text())["protocol"], "walk-v1")
        self.assertTrue(all(path.parent.name != "data" for path in report.outputs()))

    def test_frozen_csv_schema_round_trips(self):
        rows = read_rows(wf.SIM_DIR / "walk_v1_forecasts.csv", wf.FORECAST_FIELDS)
        self.assertEqual(len(rows), 13)
        outcomes = read_rows(wf.SIM_DIR / "walk_v1_outcomes.csv", wf.OUTCOME_FIELDS)
        self.assertEqual([r["sim_id"] for r in rows], [r["sim_id"] for r in outcomes])
