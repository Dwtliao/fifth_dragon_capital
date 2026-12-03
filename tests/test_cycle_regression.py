import hashlib
import math
import shutil
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path

from cycle_research import regression as rg
from cycle_research import regression_report
from cycle_research.registry import FORECAST_FIELDS, OBSERVATION_FIELDS, ROOT, iso_date, read_rows


class TestRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs, cls.reported = rg.load_inputs()
        cls.results = {fit_id: rg.reproduce(fit_id, rows) for fit_id, rows in cls.inputs.items()}

    def test_known_coefficients_and_perfect_fit(self):
        fit = rg.ols([0, 1, 2, 3], [3, 5, 7, 9])
        self.assertAlmostEqual(fit.slope, 2)
        self.assertAlmostEqual(fit.intercept, 3)
        self.assertAlmostEqual(fit.residual_se, 0, places=12)
        self.assertAlmostEqual(fit.r_squared, 1)
        self.assertEqual((fit.n, fit.df), (4, 2))

    def test_duplicate_printed_statistic_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "data"
            data.mkdir()
            for filename in ("cycle_regression_inputs.csv", "cycle_regression_reported.csv"):
                shutil.copyfile(ROOT / "data" / filename, data / filename)
            path = data / "cycle_regression_reported.csv"
            header, body = path.read_text(encoding="utf-8").split("\n", 1)
            path.write_text(f"{header}\nSH-FIT-001,SH-SRC-001,constant,0.00,Conflicting input\n{body}",
                            encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "SH-FIT-001: duplicate printed statistic constant"):
                rg.load_inputs(root)

    def test_hand_computed_residuals_and_statistics(self):
        fit = rg.ols([0, 1, 2], [0, 2, 1])
        self.assertAlmostEqual(fit.slope, 0.5)
        self.assertAlmostEqual(fit.intercept, 0.5)
        self.assertEqual([round(r, 6) for r in fit.residuals], [0.5, -1.0, 0.5])  # predicted minus actual
        self.assertAlmostEqual(fit.residual_se, math.sqrt(1.5))
        self.assertAlmostEqual(fit.slope_se, math.sqrt(1.5) / math.sqrt(2))
        self.assertAlmostEqual(fit.r_squared, 1 - 1.5 / 2)

    def test_insufficient_sample_and_constant_x_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "at least three"):
            rg.ols([0, 1], [0, 1])
        with self.assertRaisesRegex(ValueError, "constant"):
            rg.ols([1, 1, 1], [1, 2, 3])

    def test_student_t_quantiles_match_published_values(self):
        for df, level, expected in ((1, 0.975, 12.7062), (3, 0.975, 3.18245), (8, 0.975, 2.30600),
                                    (11, 0.975, 2.20099), (3, 0.9, 1.63774), (8, 0.9, 1.39682)):
            with self.subTest(df=df, level=level):
                self.assertAlmostEqual(rg.t_quantile(level, df), expected, places=4)
        with self.assertRaises(ValueError):
            rg.t_quantile(0.4, 5)

    def test_prediction_interval_formula_and_levels(self):
        fit = self.results["SH-FIT-001"].fit
        low, high = rg.prediction_interval(fit, 5, 0.80)
        half = rg.t_quantile(0.9, 3) * fit.residual_se * math.sqrt(1 + 1 / 5 + (5 - 2) ** 2 / 10)
        self.assertAlmostEqual(high - low, 2 * half)
        self.assertAlmostEqual((low + high) / 2, fit.predict(5))
        wide = rg.prediction_interval(fit, 5, 0.95)
        self.assertLess(wide[0], low)
        self.assertGreater(wide[1], high)
        near = rg.prediction_interval(fit, fit.mean_x, 0.95)
        self.assertLess(near[1] - near[0], wide[1] - wide[0])

    def test_all_three_fits_reproduce_every_printed_statistic(self):
        for fit_id, result in self.results.items():
            for name, printed, value, ok in rg.compare_statistics(result, self.reported[fit_id]):
                with self.subTest(fit=fit_id, statistic=name):
                    self.assertTrue(ok, f"{name}: printed {printed}, reproduced {value}")

    def test_fitted_values_residuals_and_cumulative_index_reproduce(self):
        for fit_id, result in self.results.items():
            for entry in rg.compare_rows(result):
                for field in ("fitted", "residual", "cumulative"):
                    if field in entry:
                        with self.subTest(fit=fit_id, row=entry["row"], field=field):
                            self.assertTrue(rg.within(*entry[field]), entry[field])

    def test_displayed_x_matches_daily_but_misses_eight_weekly_entries(self):
        for fit_id, expected_mismatches in (("SH-FIT-001", 0), ("SH-FIT-002", 0), ("SH-FIT-003", 8)):
            result = self.results[fit_id]
            displayed = replace(result, x=[float(row["x_printed"]) for row in result.rows], fit=result.printed_fit)
            mismatches = sum(not rg.within(*comparison) for row in rg.compare_rows(displayed)
                             for field, comparison in row.items() if field != "row")
            with self.subTest(fit=fit_id):
                self.assertTrue(all(ok for *_, ok in rg.compare_statistics(displayed, self.reported[fit_id])))
                self.assertEqual(mismatches, expected_mismatches)

    def test_weekly_fit_differs_with_displayed_x(self):
        weekly = self.results["SH-FIT-003"]
        self.assertNotEqual(weekly.fit.slope, weekly.printed_fit.slope)
        self.assertLess(abs(weekly.fit.slope - weekly.printed_fit.slope), 1e-5)
        worst = max(abs(a - b) for a, b in zip(weekly.fit.residuals, weekly.printed_fit.residuals))
        self.assertLess(worst, 5e-4)
        self.assertEqual(rg.round_half_up(2.5), 3)

    def test_first_increment_preserves_blank_and_printed_zero(self):
        self.assertEqual([rows[0]["increment_printed"] for rows in self.inputs.values()], ["", "0", "0"])

    def test_daily_gaps_match_exchange_sessions_and_holidays_matter(self):
        for fit_id in ("SH-FIT-001", "SH-FIT-002"):
            gaps = rg.gap_conventions(self.results[fit_id])
            self.assertEqual(gaps["exchange sessions"], [])
            self.assertNotEqual(gaps["weekdays, no holidays"], [])

    def test_weekly_gaps_isolate_the_sunday_start_week_convention(self):
        gaps = rg.gap_conventions(self.results["SH-FIT-003"])
        self.assertEqual(gaps["Sunday-start week index"], [])
        self.assertEqual(gaps["Monday-start week index"], [9, 10])
        self.assertNotEqual(gaps["calendar days / 7, rounded"], [])
        self.assertNotEqual(gaps["calendar days / 7, floored"], [])

    def test_projected_dates_use_nearest_offset(self):
        expected = {"SH-FIT-001": ["2026-11-20"], "SH-FIT-002": ["2026-11-20", "2027-02-05", "2027-03-23"],
                    "SH-FIT-003": ["2026-11-20", "2027-04-09", "2027-11-26"]}
        for fit_id, dates in expected.items():
            projections = rg.project_dates(self.results[fit_id])
            with self.subTest(fit=fit_id):
                self.assertEqual([p["dates"]["nearest"].isoformat() for p in projections], dates)
                self.assertEqual([rg.printed_date(p["printed"]).isoformat() for p in projections], dates)
        daily = rg.project_dates(self.results["SH-FIT-001"])[0]
        self.assertNotEqual(daily["dates"]["floor"], daily["dates"]["nearest"])  # 408.7 sessions

    def test_registered_forecast_dates_equal_the_sheet_projections(self):
        forecasts = {row["forecast_id"]: row for row in read_rows(ROOT / "data" / "cycle_forecasts.csv", FORECAST_FIELDS)}
        projected = {fit_id: [p["dates"]["nearest"].isoformat() for p in rg.project_dates(result)]
                     for fit_id, result in self.results.items()}
        self.assertEqual(forecasts["SH-008"]["projected_date"], projected["SH-FIT-002"][1])
        self.assertEqual(forecasts["SH-009"]["projected_date"], projected["SH-FIT-002"][2])
        self.assertEqual(forecasts["SH-003"]["projected_date"], projected["SH-FIT-003"][1])
        self.assertEqual(forecasts["SH-004"]["projected_date"], projected["SH-FIT-003"][2])
        self.assertEqual(forecasts["SH-001"]["projected_date"], projected["SH-FIT-001"][0])

    def test_inputs_agree_with_the_phase_1_observation_register(self):
        observations = read_rows(ROOT / "data" / "cycle_observations.csv", OBSERVATION_FIELDS)
        daily = [row for row in observations if row["model_id"] == "spx_trading_day"]
        weekly = [row for row in observations if row["model_id"] == "spx_weekly_primary"]
        for fit_id, register in (("SH-FIT-001", daily), ("SH-FIT-003", weekly)):
            rows = self.results[fit_id].fitted_rows
            with self.subTest(fit=fit_id):
                self.assertEqual([row["turning_point_date"] for row in rows], [row["turning_point_date"] for row in register])
                self.assertEqual([row["reported_interval"] for row in rows[1:]], [row["elapsed_from_previous"] for row in register[1:]])

    def test_printed_intervals_equal_y_gaps(self):
        for result in self.results.values():
            printed = [int(row["reported_interval"]) for row in result.fitted_rows[1:]]
            self.assertEqual(printed, [int(b - a) for a, b in zip(result.y, result.y[1:])])

    def test_sunday_observation_is_preserved_as_printed(self):
        row = self.results["SH-FIT-003"].fitted_rows[8]
        self.assertEqual((row["turning_point_printed"], row["turning_point_date"]), ("14-Apr-24", "2024-04-14"))
        self.assertEqual(iso_date(row["turning_point_date"]).weekday(), 6)
        self.assertIn("Sunday as printed", row["notes"])
        observation = next(r for r in read_rows(ROOT / "data" / "cycle_observations.csv", OBSERVATION_FIELDS)
                           if r["observation_id"] == "SH-H-014")
        self.assertEqual(observation["verification_status"], "needs_date_verification")

    def test_phase_1_parameter_register_agrees_with_the_reproduction(self):
        for parameter, fit_id, statistic, value, reproduced, ok in rg.compare_register(ROOT, self.results):
            with self.subTest(parameter=parameter):
                self.assertTrue(ok, f"{statistic}: register {value}, reproduced {reproduced}")

    def test_malformed_inputs_are_rejected(self):
        rows = [dict(row) for row in self.inputs["SH-FIT-001"]]
        rg.validate_rows("SH-FIT-001", rows)
        bad_x = [dict(row) for row in rows]
        bad_x[2]["x_printed"] = "2.5"
        with self.assertRaisesRegex(ValueError, "printed X disagrees"):
            rg.validate_rows("SH-FIT-001", bad_x)
        bad_order = [dict(row) for row in rows]
        bad_order[0], bad_order[1] = bad_order[1], bad_order[0]
        with self.assertRaisesRegex(ValueError, "out of order"):
            rg.validate_rows("SH-FIT-001", bad_order)
        projection_first = [dict(row) for row in rows]
        projection_first[1]["row_type"] = "projection"
        with self.assertRaisesRegex(ValueError, "fitted rows must precede"):
            rg.validate_rows("SH-FIT-001", projection_first)

    def test_report_is_deterministic_and_current(self):
        first = regression_report.render()
        self.assertEqual(first, regression_report.render())
        committed = (ROOT / "reports" / "regression_reproduction.md").read_text(encoding="utf-8")
        self.assertEqual(committed, first)
        self.assertIn("supplies no evidence of predictive skill", first)
        self.assertIn("X uses unit increments (0, 1, 2, ...).", first)
        self.assertEqual(first.count("The reconstruction uses unrounded increments of 1/φ"), 2)
        self.assertIn("Printed row entries that displayed X misses, by fit: SH-FIT-002: 0 of 36; SH-FIT-003: 8 of 45.", first)
        self.assertIn("Where displayed X misses none (SH-FIT-002), the printed output does not distinguish the two inputs.", first)
        self.assertIn("SH-FIT-001 uses unit increments, so displayed and exact X are identical.", first)
        self.assertNotIn("eight row comparisons", first)
        self.assertNotIn("The two fractional sheets compute with unrounded", first)
        self.assertIn("conditional on the fitted model", first)
        self.assertIn("omit uncertainty from choosing the turning points", first)
        self.assertNotIn("narrower than the true uncertainty", first)

    def test_reproduction_leaves_frozen_ledgers_intact(self):
        names = ("cycle_forecasts.csv", "cycle_forecast_outcomes.csv", "cycle_forecast_provenance.csv",
                 "cycle_forecast_evidence.csv", "cycle_observations.csv", "cycle_model_parameters.csv")
        before = {name: hashlib.sha256((ROOT / "data" / name).read_bytes()).hexdigest() for name in names}
        regression_report.render()
        after = {name: hashlib.sha256((ROOT / "data" / name).read_bytes()).hexdigest() for name in names}
        self.assertEqual(before, after)
