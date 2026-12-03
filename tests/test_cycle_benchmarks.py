import csv
import json
import random
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from cycle_research import benchmarks as bm
from cycle_research import history
from cycle_research import independent as ind
from cycle_research import turn_audit as ta

CAL = history.rule_sessions(date(2019, 1, 1), date(2021, 12, 31))
COHORT, COHORT_SHA = ind.load_config()
COHORT = {**COHORT, "holdout": {**COHORT["holdout"], "issuance_from": "2019-01-01", "issuance_through": CAL[-1].isoformat()}}
BASE, SHA = bm.load_config()
CONFIG = {**BASE, "benchmarks": {**BASE["benchmarks"], "seeded_draws": {**BASE["benchmarks"]["seeded_draws"], "replicates": 60}}}


def walk(seed=1, count=len(CAL)):
    rng, price, bars = random.Random(seed), 100.0, {}
    for day in CAL[:count]:
        move = price * rng.gauss(0, 0.01)
        open_, close = price, price + move
        high, low = max(open_, close) * (1 + rng.random() * 0.005), min(open_, close) * (1 - rng.random() * 0.005)
        bars[day] = tuple(Decimal(f"{value:.2f}") for value in (open_, high, low, close))
        price = close
    return bars


BARS = walk()
FROZEN, SCORED, _, _ = ind.run(BARS, CAL, COHORT, COHORT_SHA)


class TestConfig(unittest.TestCase):
    def write(self, config):
        directory = tempfile.mkdtemp()
        path = Path(directory) / "c.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        return path

    def test_a_draft_configuration_is_refused(self):
        with self.assertRaisesRegex(ValueError, "frozen"):
            bm.load_config(self.write({**BASE, "status": "draft"}))

    def test_an_empty_draw_range_is_refused(self):
        draws = {**BASE["benchmarks"]["seeded_draws"], "min_sessions": 63}
        with self.assertRaisesRegex(ValueError, "range"):
            bm.load_config(self.write({**BASE, "benchmarks": {**BASE["benchmarks"], "seeded_draws": draws}}))

    def test_the_frozen_parameters_are_the_agreed_ones(self):
        draws = BASE["benchmarks"]["seeded_draws"]
        self.assertEqual((draws["min_sessions"], draws["max_sessions"], draws["replicates"], draws["master_seed"]), (25, 62, 1000, 20261203))
        self.assertEqual([BASE["benchmarks"][n]["sessions"] for n in ("fixed_31", "fixed_51", "fixed_80", "fixed_82")], [31, 51, 80, 82])

    def test_full_cycle_references_are_never_paired(self):
        self.assertEqual(bm.paired_benchmarks(BASE), ["fixed_31", "fixed_51", "nominal_alternate"])
        self.assertEqual(bm.full_cycle(BASE), ["fixed_80", "fixed_82"])


class TestTargets(unittest.TestCase):
    def test_the_cohort_is_large_enough_to_test_with(self):
        self.assertGreater(len(FROZEN), 10)

    def test_the_reference_is_the_anchor_confirmed_at_issuance(self):
        row = FROZEN[0]
        self.assertEqual(bm.reference_position(row, CAL, COHORT), int(row["issuance_position"]) - 5)

    def test_a_row_whose_last_anchor_is_not_the_reference_is_refused(self):
        bad = {**FROZEN[0], "training_anchors": FROZEN[0]["training_anchors"] + ";2021-01-04:short"}
        with self.assertRaisesRegex(ValueError, "reference anchor"):
            bm.reference_position(bad, CAL, COHORT)

    def test_fixed_and_nominal_horizons(self):
        spec = BASE["benchmarks"]
        self.assertEqual(bm.horizon(spec["fixed_80"], FROZEN[0]), 80)
        self.assertEqual(bm.horizon(spec["nominal_alternate"], {"next_label": "short"}), 31)
        self.assertEqual(bm.horizon(spec["nominal_alternate"], {"next_label": "long"}), 51)

    def test_draw_horizons_stay_in_the_inclusive_range_and_reach_both_ends(self):
        rng = random.Random(7)
        seen = {bm.horizon(BASE["benchmarks"]["seeded_draws"], FROZEN[0], rng) for _ in range(5000)}
        self.assertEqual((min(seen), max(seen)), (25, 62))

    def test_a_draw_without_a_generator_is_refused(self):
        with self.assertRaises(ValueError):
            bm.horizon(BASE["benchmarks"]["seeded_draws"], FROZEN[0])


class TestScoringIsTheModels(unittest.TestCase):
    def test_a_benchmark_at_the_models_own_target_gets_the_models_outcome(self):
        for row, out in zip(FROZEN, SCORED):
            self.assertEqual(bm.score_target(row, int(row["target_position"]), BARS, CAL, COHORT), out)

    def test_every_benchmark_row_carries_the_same_scoring_fields(self):
        rows = bm.deterministic_rows("fixed_51", BASE["benchmarks"]["fixed_51"], FROZEN, BARS, CAL, COHORT, SHA, COHORT_SHA)
        for record, row in zip(rows, FROZEN):
            expected = bm.score_target(row, int(record["target_position"]), BARS, CAL, COHORT)
            self.assertEqual((record["label"], record["actual_date"], record["session_error"]),
                             (expected["label"], expected["actual_date"], expected["session_error"]))
            self.assertEqual(int(record["target_position"]) - int(record["reference_position"]), 51)

    def test_targets_cannot_depend_on_bars_after_issuance(self):
        cut = int(FROZEN[len(FROZEN) // 2]["issuance_position"])
        altered = {day: (Decimal(1), Decimal(900), Decimal(0), Decimal(2)) if p > cut else bar
                   for p, (day, bar) in enumerate(BARS.items())}
        frozen_b, _, _, _ = ind.run(altered, CAL, COHORT, COHORT_SHA)
        for name in ("fixed_31", "nominal_alternate", "fixed_82"):
            first = bm.deterministic_rows(name, BASE["benchmarks"][name], FROZEN, BARS, CAL, COHORT, SHA, COHORT_SHA)
            second = bm.deterministic_rows(name, BASE["benchmarks"][name], frozen_b, altered, CAL, COHORT, SHA, COHORT_SHA)
            kept = [r["target_position"] for r in first if int(r["issuance_position"]) <= cut]
            self.assertTrue(kept)
            self.assertEqual(kept, [r["target_position"] for r in second if int(r["issuance_position"]) <= cut], name)


class TestScoreTargetOnRampBars(unittest.TestCase):
    """Rising bars, so the only turns are the dips placed here and the cached result must not leak across issuances."""
    RAMP = {day: (Decimal(100), Decimal(110 + p), Decimal(0 if p == 97 else 100 + p) if p != 103 else Decimal(0), Decimal(100))
            for p, day in enumerate(CAL)}

    def row(self, issued):
        return {"sim_id": "S", "issuance_position": str(issued), "target_position": "100", "target_date": CAL[100].isoformat()}

    def test_a_distance_of_three_is_a_hit_under_the_cohort_tolerances(self):
        bars = {day: (Decimal(100), Decimal(110 + p), Decimal(0) if p == 103 else Decimal(100 + p), Decimal(100)) for p, day in enumerate(CAL)}
        out = bm.score_target(self.row(50), 100, bars, CAL, COHORT)
        self.assertEqual((out["label"], out["session_error"]), ("hit", "3"))
        self.assertEqual(out, ind.score(self.row(50), bars, CAL, COHORT))

    def test_the_cache_is_keyed_by_issuance_so_a_later_issuance_does_not_inherit_an_earlier_result(self):
        bars = {day: (Decimal(100), Decimal(110 + p), Decimal(0) if p == 97 else Decimal(100 + p), Decimal(100)) for p, day in enumerate(CAL)}
        cache = {}
        self.assertEqual(bm.score_target(self.row(50), 100, bars, CAL, COHORT, cache)["label"], "hit")
        self.assertEqual(bm.score_target(self.row(98), 100, bars, CAL, COHORT, cache)["label"], "miss")  # the dip precedes this issuance


class TestDraws(unittest.TestCase):
    def test_the_same_seed_reproduces_the_same_replicates(self):
        a = bm.replicates(FROZEN, SCORED, BARS, CAL, COHORT, CONFIG)
        b = bm.replicates(FROZEN, SCORED, BARS, CAL, COHORT, CONFIG)
        self.assertEqual(a, b)

    def test_a_different_master_seed_changes_the_draws(self):
        other = {**CONFIG, "benchmarks": {**CONFIG["benchmarks"], "seeded_draws": {**CONFIG["benchmarks"]["seeded_draws"], "master_seed": 1}}}
        a, _ = bm.replicates(FROZEN, SCORED, BARS, CAL, COHORT, CONFIG)
        b, _ = bm.replicates(FROZEN, SCORED, BARS, CAL, COHORT, other)
        self.assertNotEqual([r["seed_text"] for r in a], [r["seed_text"] for r in b])
        self.assertNotEqual([(r["draw_hits"], r["hit"], r["miss"]) for r in a], [(r["draw_hits"], r["hit"], r["miss"]) for r in b])

    def test_a_replicate_is_reproducible_from_its_seed_text(self):
        spec = CONFIG["benchmarks"]["seeded_draws"]
        row = bm.replicates(FROZEN, SCORED, BARS, CAL, COHORT, CONFIG)[0][3]
        self.assertEqual(row["seed_text"], f"{spec['master_seed']}:3")
        rng = random.Random(row["seed_text"])
        labels = [bm.score_target(r, bm.reference_position(r, CAL, COHORT) + rng.randint(25, 62), BARS, CAL, COHORT)["label"] for r in FROZEN]
        paired = bm.pair([o["label"] for o in SCORED], labels)
        self.assertEqual((int(row["pairs"]), int(row["draw_hits"]), int(row["model_hits"])),
                         (len(paired), sum(labels[i] == "hit" for i in paired), sum(SCORED[i]["label"] == "hit" for i in paired)))
        self.assertEqual([int(row[label]) for label in bm.LABELS], [labels.count(label) for label in bm.LABELS])

    def test_each_difference_reproduces_from_the_saved_counts(self):
        for row in bm.replicates(FROZEN, SCORED, BARS, CAL, COHORT, CONFIG)[0]:
            self.assertLessEqual(int(row["model_hits"]), int(row["pairs"]))
            self.assertLessEqual(int(row["draw_hits"]), int(row["pairs"]))
            if int(row["pairs"]):
                self.assertAlmostEqual(float(row["difference"]), (int(row["model_hits"]) - int(row["draw_hits"])) / int(row["pairs"]), places=6)
            else:
                self.assertEqual(row["difference"], "")


class TestDrawDrops(unittest.TestCase):
    ROWS, DROPS = bm.replicates(FROZEN, SCORED, BARS, CAL, COHORT, CONFIG)

    def test_every_issuance_is_accounted_for_in_every_replicate(self):
        self.assertEqual(len(self.DROPS), len(FROZEN))
        for drop, row, out in zip(self.DROPS, FROZEN, SCORED):
            self.assertEqual((drop["sim_id"], drop["model_label"]), (row["sim_id"], out["label"]))
            self.assertEqual(sum(v for k, v in drop.items() if k not in ("sim_id", "model_label")), len(self.ROWS))

    def test_the_paired_counts_reproduce_each_replicates_denominator(self):
        self.assertEqual(sum(d["paired"] for d in self.DROPS), sum(int(r["pairs"]) for r in self.ROWS))

    def test_an_unfinished_model_window_drops_the_issuance_in_every_replicate(self):
        for drop in self.DROPS:
            if drop["model_label"] in bm.UNFINISHED:
                self.assertEqual((drop["paired"], drop[f"model_{drop['model_label']}"]), (0, len(self.ROWS)))
            else:
                self.assertFalse(any(k.startswith("model_") and k != "model_label" for k in drop))


class TestPairing(unittest.TestCase):
    def test_pairing_keeps_exactly_the_issuances_finalized_for_both(self):
        model = ["hit", "open", "miss", "hit", "incomplete_data", "ambiguous"]
        other = ["miss", "hit", "open", "direction_incorrect", "hit", "near_miss"]
        self.assertEqual(bm.pair(model, other), [0, 3, 5])

    def test_hits_are_counted_only_on_paired_issuances(self):
        model = ["hit", "hit", "miss", "hit", "open"]
        other = ["hit", "open", "hit", "miss", "hit"]
        self.assertEqual(bm.paired_hits(model, other), (3, 2, 2))  # a model hit unpaired by an open draw is not counted
        self.assertEqual(bm.paired_hits(["open"], ["open"]), (0, 0, 0))

    def test_the_paired_table_counts_only_paired_issuances_and_lists_the_dropped(self):
        model = [{"label": "hit", "session_error": "1"}, {"label": "open", "session_error": ""}, {"label": "miss", "session_error": ""}]
        other = [{"label": "near_miss", "session_error": "-4", "sim_id": "A"}, {"label": "hit", "session_error": "0", "sim_id": "B"},
                 {"label": "open", "session_error": "", "sim_id": "C"}]
        out = bm.paired_table(model, other)
        self.assertEqual((out["pairs"], out["model"]["hit"], out["benchmark"]["near_miss"], out["model_errors"], out["benchmark_errors"]), (1, 1, 1, [1], [-4]))  # signed: a low before the target stays negative
        self.assertEqual((out["model"]["miss"], out["benchmark"]["hit"]), (0, 0))  # unpaired issuances are not counted
        self.assertEqual(out["dropped"], [("B", "open", ""), ("C", "", "open")])

    def test_the_drop_reason_names_the_model_first_then_the_benchmark(self):
        self.assertIsNone(bm.drop_reason("hit", "miss"))
        self.assertEqual(bm.drop_reason("open", "hit"), "model_open")
        self.assertEqual(bm.drop_reason("incomplete_data", "open"), "model_incomplete_data")
        self.assertEqual(bm.drop_reason("miss", "open"), "draw_open")
        self.assertEqual(bm.drop_reason("ambiguous", "incomplete_data"), "draw_incomplete_data")

    def test_signed_errors_show_direction_and_the_summary_keeps_the_absolute_mean(self):
        out = bm.error_summary([-3, -1, 0, 2, 4, 5])
        self.assertEqual((out["matched"], out["before"], out["on"], out["after"]), (6, 2, 1, 3))
        self.assertAlmostEqual(out["mean_signed"], 7 / 6)
        self.assertAlmostEqual(out["mean_abs"], 15 / 6)
        self.assertEqual(bm.error_summary([-2, -4])["mean_signed"], -3)  # late-only forecasts are not averaged to zero
        self.assertEqual(bm.error_summary([]), {"matched": 0, "mean_signed": None, "mean_abs": None, "before": 0, "on": 0, "after": 0})

    def test_a_replicate_with_no_pairs_is_counted_and_omitted_from_the_rates(self):
        rows = [{"pairs": "0", "model_hits": "0", "draw_hits": "0"}, {"pairs": "4", "model_hits": "3", "draw_hits": "1"},
                {"pairs": "5", "model_hits": "1", "draw_hits": "1"}, {"pairs": "5", "model_hits": "0", "draw_hits": "2"}]
        summary = bm.primary_summary(rows)
        self.assertEqual((summary["replicates"], summary["with_pairs"], summary["without_pairs"]), (4, 3, 1))
        self.assertEqual((summary["below_zero"], summary["equal_zero"], summary["above_zero"]), (1, 1, 1))
        self.assertAlmostEqual(summary["at_or_below_zero"], 2 / 3)
        self.assertAlmostEqual(summary["median"], 0.0)
        self.assertEqual((summary["denominator_min"], summary["denominator_max"]), (4, 5))

    def test_no_replicate_with_pairs_gives_a_summary_without_rates(self):
        summary = bm.primary_summary([{"pairs": "0", "model_hits": "0", "draw_hits": "0"}])
        self.assertEqual((summary["with_pairs"], summary["without_pairs"], "median" in summary), (0, 1, False))

    def test_percentiles_interpolate_linearly(self):
        values = [0, 1, 2, 3, 4]
        self.assertEqual([bm.percentile(values, q) for q in (0, 25, 50, 100)], [0, 1, 2, 4])
        self.assertAlmostEqual(bm.percentile(values, 5), 0.2)
        self.assertAlmostEqual(bm.percentile([0, 10], 95), 9.5)


class TestCommittedOutputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def read(name):
            with (ind.SIM_DIR / name).open(encoding="utf-8", newline="") as file:
                return list(csv.DictReader(file))
        cls.deterministic, cls.replicates = read("bench_v1_deterministic.csv"), read("bench_v1_replicates.csv")
        cls.forecasts = read("indep_v1_forecasts.csv")

    def test_every_benchmark_scores_every_issuance_of_the_cohort(self):
        names = {r["benchmark"] for r in self.deterministic}
        self.assertEqual(names, {"fixed_31", "fixed_51", "nominal_alternate", "fixed_80", "fixed_82"})
        for name in names:
            self.assertEqual([r["sim_id"] for r in self.deterministic if r["benchmark"] == name], [f["sim_id"] for f in self.forecasts])

    def test_horizons_follow_the_frozen_rules_and_rows_carry_valid_digests(self):
        expected = {"fixed_31": 31, "fixed_51": 51, "fixed_80": 80, "fixed_82": 82}
        nxt = {f["sim_id"]: f["next_label"] for f in self.forecasts}
        for r in self.deterministic:
            self.assertEqual(int(r["target_position"]) - int(r["reference_position"]), int(r["horizon"]))
            self.assertEqual(int(r["reference_position"]), int(r["issuance_position"]) - 5)
            if r["benchmark"] in expected:
                self.assertEqual(int(r["horizon"]), expected[r["benchmark"]])
            else:
                self.assertEqual(int(r["horizon"]), 31 if nxt[r["sim_id"]] == "short" else 51)
            body = {k: v for k, v in r.items() if k != "row_sha256"}
            self.assertEqual(ind.digest(body), r["row_sha256"])
            self.assertEqual((r["config_sha256"], r["protocol_version"]), (SHA, "bench-v1"))
            self.assertEqual(r["role"], "full_cycle_reference" if r["benchmark"] in ("fixed_80", "fixed_82") else "single_interval")

    def test_replicates_are_complete_and_consistent(self):
        spec = BASE["benchmarks"]["seeded_draws"]
        self.assertEqual([int(r["replicate"]) for r in self.replicates], list(range(spec["replicates"])))
        for r in self.replicates:
            self.assertEqual(r["seed_text"], f"{spec['master_seed']}:{r['replicate']}")
            self.assertEqual(sum(int(r[label]) for label in bm.LABELS), len(self.forecasts))

    def test_committed_outputs_match_a_fresh_run_when_the_private_archive_is_present(self):
        from cycle_research import benchmark_report
        if not (history.DEFAULT_ARCHIVE / ta.SNAPSHOT_FILE).exists():
            self.skipTest("private archive not available")
        for path, text in benchmark_report.outputs(history.DEFAULT_ARCHIVE).items():
            self.assertEqual(path.read_text(encoding="utf-8"), text, path.name)


if __name__ == "__main__":
    unittest.main()
