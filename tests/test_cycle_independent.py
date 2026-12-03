import csv
import json
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from cycle_research import history
from cycle_research import independent as ind
from cycle_research import turn_audit as ta

CAL = history.rule_sessions(date(2021, 1, 1), date(2021, 12, 31))
BASE, SHA = ind.load_config()
CONFIG = {**BASE, "holdout": {"training_confirmed_through": "2021-01-01", "issuance_from": "2021-01-01",
                              "issuance_through": CAL[-1].isoformat()}}
D = Decimal


def flat(dips=(), skip=(), highs=None):
    """Every session sits at 100/110, so every window is tied. Only the dips are unique lows."""
    lows = {p: 100 for p in range(len(CAL))}
    lows.update(dict.fromkeys(dips, 90))
    return {day: (D(100), D((highs or {}).get(p, 110)), D(lows[p]), D(100)) for p, day in enumerate(CAL) if p not in skip}


def ramp(dips=None, spikes=None, skip=()):
    """Rising lows and highs, so no session is a turn except where a dip or spike is placed."""
    bars = {}
    for p, day in enumerate(CAL):
        if p not in skip:
            bars[day] = (D(100), D((spikes or {}).get(p, 110 + p)), D((dips or {}).get(p, 100 + p)), D(100))
    return bars


def stub(target, issued=50, sim="S"):
    return {"sim_id": sim, "target_position": str(target), "issuance_position": str(issued),
            "target_date": CAL[target].isoformat() if target < len(CAL) else ""}


EVEN = [10, 40, 70, 100, 130, 160, 190, 220]


class TestAnchors(unittest.TestCase):
    def test_eligible_lows_are_untied_with_complete_windows(self):
        self.assertEqual(ind.eligible_lows(flat([10, 40]), CAL, 5), [10, 40])
        self.assertEqual(ind.eligible_lows(flat([10, 40], skip={8}), CAL, 5), [40])  # a gap voids the window
        tied = flat([10]) | {CAL[13]: (D(100), D(110), D(90), D(100))}
        self.assertEqual(ind.eligible_lows(tied, CAL, 5), [])  # equal lows inside one window
        self.assertEqual(ind.eligible_lows(flat([3, len(CAL) - 3]), CAL, 5), [])  # windows run past the data

    def test_spacing_is_measured_from_the_last_accepted_anchor_and_a_rejected_low_never_returns(self):
        anchors = ind.accept_anchors([10, 35, 59, 84], CAL, CONFIG)
        self.assertEqual([a.position for a in anchors], [10, 35, 84])  # 25 accepted, 24 rejected, 59 never returns
        self.assertEqual([a.interval for a in anchors], [0, 25, 49])

    def test_label_threshold_is_41_short_and_42_long(self):
        anchors = ind.accept_anchors([10, 51, 93], CAL, CONFIG)
        self.assertEqual([a.label for a in anchors], ["start", "short", "long"])
        self.assertEqual([a.interval for a in anchors], [0, 41, 42])

    def test_confirmation_is_five_sessions_after_the_anchor(self):
        self.assertEqual(ind.accept_anchors([10], CAL, CONFIG)[0].confirmation, 15)


class TestFreeze(unittest.TestCase):
    def row(self, bars, position, calendar=CAL):
        return ind.freeze(bars, calendar, position, CONFIG, SHA)

    def test_target_follows_the_fit_and_the_opposite_label(self):
        row, skip = self.row(flat(EVEN), 135)
        self.assertIsNone(skip)
        self.assertEqual((row["training_anchor_count"], row["last_label"], row["next_label"], row["target_position"]),
                         ("5", "short", "long", "179"))  # 130 + 30 * (1/phi) / (1 - 1/phi) = 178.54, rounded half up
        self.assertEqual(row["issuance_date"], CAL[135].isoformat())
        self.assertEqual(row["target_date"], CAL[179].isoformat())

    def test_a_long_last_interval_forecasts_a_short_next_interval(self):
        row, _ = self.row(flat([10, 40, 70, 100, 150]), 155)  # intervals 30, 30, 30, 50
        self.assertEqual((row["last_label"], row["next_label"]), ("long", "short"))
        self.assertEqual(row["training_anchors"].split(";")[-1], f"{CAL[150].isoformat()}:long")

    def test_a_low_trains_only_from_its_confirmation_session(self):
        _, skip = self.row(flat(EVEN), 134)
        self.assertEqual((skip["reason"], skip["anchor_count"]), ("insufficient_training", "4"))
        row, _ = self.row(flat(EVEN), 135)
        self.assertEqual(row["training_anchor_count"], "5")

    def test_bars_after_the_issuance_session_cannot_change_the_forecast(self):
        bars = flat(EVEN)
        original, _ = self.row(bars, 135)
        altered = {day: (D(1), D(2000), D(0), D(5)) if p > 135 else bar for p, (day, bar) in enumerate(bars.items())}
        removed = {day: bar for p, (day, bar) in enumerate(bars.items()) if p <= 135}
        self.assertEqual(self.row(altered, 135)[0], original)
        self.assertEqual(self.row(removed, 135)[0], original)

    def test_a_forecast_does_change_when_a_bar_before_issuance_changes(self):
        bars = flat(EVEN)
        original, _ = self.row(bars, 165)
        earlier = dict(bars)
        earlier[CAL[10]] = (D(100), D(110), D(100), D(100))  # removes the first anchor
        changed, _ = self.row(earlier, 165)
        self.assertEqual((original["training_anchor_count"], changed["training_anchor_count"]), ("6", "5"))
        self.assertNotEqual(changed["frozen_sha256"], original["frozen_sha256"])

    def test_a_tied_low_supplies_no_anchor(self):
        bars = flat(EVEN)
        bars[CAL[133]] = (D(100), D(110), D(90), D(100))  # equal to the low at 130 within five sessions
        _, skip = self.row(bars, 135)
        self.assertEqual((skip["reason"], skip["anchor_count"]), ("insufficient_training", "4"))

    def test_a_missing_bar_voids_the_window_but_the_schedule_does_not_close_up(self):
        bars = flat(EVEN, skip={128})
        row, skip = self.row(bars, 165)
        self.assertIsNone(skip)
        self.assertEqual(row["training_anchors"].split(";")[-1], f"{CAL[160].isoformat()}:long")  # 160 - 100 = 60 sessions, not 30
        self.assertEqual(row["training_anchor_count"], "5")

    def test_too_few_anchors_is_a_recorded_skip(self):
        _, skip = self.row(flat(EVEN), 75)
        self.assertEqual((skip["reason"], skip["anchor_count"], skip["issuance_date"]), ("insufficient_training", "3", CAL[75].isoformat()))

    def test_a_target_that_does_not_follow_the_issuance_is_a_recorded_skip(self):
        self.assertEqual(ind.skip_reason(5, 135, 135, CONFIG), "target_not_after_issuance")
        self.assertEqual(ind.skip_reason(5, 136, 135, CONFIG), None)
        self.assertEqual(ind.skip_reason(4, None, 135, CONFIG), "insufficient_training")

    def test_a_target_past_the_schedule_has_no_date(self):
        row, _ = self.row(flat(EVEN), 225)
        self.assertGreaterEqual(int(row["target_position"]), len(CAL))
        self.assertEqual(row["target_date"], "")


class TestRun(unittest.TestCase):
    def test_every_anchor_after_the_fifth_issues_one_forecast_and_the_rest_are_skips(self):
        frozen, scored, skipped, anchors = ind.run(flat(EVEN), CAL, CONFIG, SHA)
        self.assertEqual([a.position for a in anchors], EVEN)
        self.assertEqual((len(frozen), len(scored)), (4, 4))
        self.assertEqual([r["anchor_count"] for r in skipped], ["1", "2", "3", "4"])
        self.assertEqual(len(frozen) + len(skipped), len(EVEN))

    def test_the_holdout_limits_which_issuances_forecast(self):
        late = {**CONFIG, "holdout": {**CONFIG["holdout"], "issuance_from": CAL[200].isoformat()}}
        frozen, _, skipped, _ = ind.run(flat(EVEN), CAL, late, SHA)
        self.assertEqual([r["issuance_date"] for r in frozen], [CAL[225].isoformat()])
        self.assertEqual(skipped, [])

    def test_later_bars_leave_earlier_forecasts_identical(self):
        bars = flat(EVEN)
        altered = {day: (D(3), D(999), D(1), D(4)) if p > 165 else bar for p, (day, bar) in enumerate(bars.items())}
        first, _, _, _ = ind.run(bars, CAL, CONFIG, SHA)
        second, _, _, _ = ind.run(altered, CAL, CONFIG, SHA)
        kept = [r for r in first if int(r["issuance_position"]) <= 165]
        self.assertTrue(kept)
        self.assertEqual(kept, [r for r in second if int(r["issuance_position"]) <= 165])


class TestScore(unittest.TestCase):
    def label(self, bars, target=100, issued=50):
        return ind.score(stub(target, issued), bars, CAL, CONFIG)

    def test_unique_low_inside_the_primary_window_is_a_hit_with_signed_error(self):
        out = self.label(ramp({102: 0}))
        self.assertEqual((out["label"], out["actual_type"], out["session_error"], out["within_primary_window"]), ("hit", "low", "2", "true"))
        self.assertEqual(self.label(ramp({97: 0}))["session_error"], "-3")

    def test_primary_and_secondary_boundaries(self):
        self.assertEqual(self.label(ramp({103: 0}))["label"], "hit")
        for dip in (104, 105, 95):
            self.assertEqual(self.label(ramp({dip: 0}))["label"], "near_miss", dip)
        self.assertEqual(self.label(ramp({106: 0}))["label"], "miss")  # outside the secondary window

    def test_a_closest_high_is_direction_incorrect_even_with_a_farther_low(self):
        out = self.label(ramp({104: 0}, {101: 5000}))
        self.assertEqual((out["label"], out["actual_type"]), ("direction_incorrect", "high"))

    def test_equal_closest_distance_on_both_sides_is_ambiguous(self):
        self.assertEqual(self.label(ramp({97: 0, 103: 0}))["label"], "ambiguous")

    def test_a_high_and_a_low_on_the_same_session_are_ambiguous(self):
        self.assertEqual(self.label(ramp({100: 0}, {100: 5000}))["label"], "ambiguous")

    def test_a_sole_closest_candidate_flagged_tied_is_ambiguous(self):
        bars = ramp({100: 0, 104: 0})  # a plateau, only the first is closest
        self.assertEqual(ind.turns_at(100, bars, CAL, 5), [("low", True)])
        self.assertEqual(self.label(bars)["label"], "ambiguous")

    def test_a_tied_candidate_that_is_not_closest_does_not_make_the_result_ambiguous_by_itself(self):
        out = self.label(ramp({101: 0}))
        self.assertEqual(out["label"], "hit")

    def test_candidates_must_follow_the_issuance_session(self):
        self.assertEqual(self.label(ramp({97: 0}), issued=50)["label"], "hit")
        self.assertEqual(self.label(ramp({97: 0}), issued=98)["label"], "miss")

    def test_a_window_needing_sessions_after_the_cutoff_is_open_even_with_a_candidate_in_view(self):
        last = len(CAL) - 1
        out = self.label(ramp({last - 6: 0}), target=last - 5)
        self.assertEqual(out["label"], "open")
        self.assertEqual(self.label(ramp(), target=last + 10)["label"], "open")

    def test_a_window_is_final_exactly_when_the_fifth_session_after_it_exists(self):
        last = len(CAL) - 1
        self.assertEqual(self.label(ramp(), target=last - 10)["label"], "miss")
        self.assertEqual(self.label(ramp(), target=last - 9)["label"], "open")
        self.assertEqual(self.label(ramp(), target=last - 10)["required_through"], CAL[last].isoformat())

    def test_a_missing_required_bar_is_incomplete_data_and_takes_precedence_over_open(self):
        self.assertEqual(self.label(ramp(skip={98}))["label"], "incomplete_data")
        self.assertEqual(self.label(ramp(skip={len(CAL) - 12}), target=len(CAL) - 3)["label"], "incomplete_data")
        self.assertEqual(self.label(ramp(skip={110}))["label"], "incomplete_data")  # the last required session
        self.assertEqual(self.label(ramp(skip={90}))["label"], "incomplete_data")  # the first required session
        for outside in (89, 111):
            self.assertEqual(self.label(ramp(skip={outside}))["label"], "miss", outside)


class TestConfigAndOutputs(unittest.TestCase):
    def test_a_draft_configuration_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "c.json"
            path.write_text(json.dumps({**BASE, "status": "draft"}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "frozen"):
                ind.load_config(path)

    def test_a_configuration_that_does_not_pin_the_audited_snapshot_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "c.json"
            path.write_text(json.dumps({**BASE, "snapshot": {**BASE["snapshot"], "sha256": "0" * 64}}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "pin"):
                ind.load_config(path)

    def test_a_different_schedule_start_is_refused_under_the_same_version(self):
        for start in ("2020-01-01", "2018-12-31"):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "c.json"
                path.write_text(json.dumps({**BASE, "schedule": {**BASE["schedule"], "start": start}}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "audited schedule"):
                    ind.load_config(path)

    def test_committed_rows_are_internally_consistent(self):
        def read(name):
            with (ind.SIM_DIR / name).open(encoding="utf-8", newline="") as file:
                return list(csv.DictReader(file))
        forecasts, outcomes = read("indep_v1_forecasts.csv"), read("indep_v1_outcomes.csv")
        self.assertEqual([r["sim_id"] for r in forecasts], [r["sim_id"] for r in outcomes])
        self.assertTrue(all(r["issuance_date"] >= "2023-01-01" for r in forecasts))
        self.assertTrue(all(r["label"] in BASE["labels"] for r in outcomes))
        for row in forecasts:
            body = {k: v for k, v in row.items() if k != "frozen_sha256"}
            self.assertEqual(ind.digest(body), row["frozen_sha256"])
            self.assertEqual((row["snapshot_sha256"], row["config_sha256"]), (BASE["snapshot"]["sha256"], SHA))

    def test_committed_outputs_match_a_fresh_run_when_the_private_archive_is_present(self):
        from cycle_research import independent_report
        if not (history.DEFAULT_ARCHIVE / ta.SNAPSHOT_FILE).exists():
            self.skipTest("private archive not available")
        for path, text in independent_report.outputs(history.DEFAULT_ARCHIVE).items():
            self.assertEqual(path.read_text(encoding="utf-8"), text, path.name)


if __name__ == "__main__":
    unittest.main()
