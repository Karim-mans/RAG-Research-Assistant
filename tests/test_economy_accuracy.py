"""How past economy forecasts did, by lead time: errors worked out by hand from small invented forecasts and outcomes."""

from contextlib import closing
import sqlite3
import unittest
from unittest.mock import patch

from scripts.economy import accuracy, inflation, rates
from scripts.economy.accuracy import bank_rate_outcomes, score, uk_cpi_outcomes
from scripts.economy.forecast_rules import (RULES, TREASURY_BANK_RATE_READINGS, TREASURY_CPI_READINGS,
                                           TREASURY_CPI_UNSETTLED)
from tests import forecast_fixtures as fixtures


def forecast(edition, period, value):
    return {"edition": edition, "period": period, "value": value}


def band(scored, name):
    return next(b for b in scored["bands"] if b["band"] == name)


class ScoreTests(unittest.TestCase):
    def test_equal_misses_high_and_low_give_no_bias_but_a_size(self):
        # Two December 2025 forecasts of 2026: one 0.5 above the outcome of 2.0, one 0.5 below.
        scored = score([forecast("2025-12", "2026-Q4", 2.5), forecast("2025-11", "2026-Q4", 1.5)],
                       {"2026-Q4": {"latest": 2.0}}, yearly=True, min_years=1)
        figures = band(scored, "12-23")
        self.assertEqual((figures["latest"]["bias"], figures["latest"]["size"]), (0.0, 0.5))

    def test_ten_editions_for_one_year_weigh_as_one(self):
        # 2024: ten editions all 1.0 too high. 2025 and 2026: one edition each, 0.2 too low. All in the 12-23 band.
        tens = [forecast(f"2023-{m:02d}", "2024-Q4", 3.0) for m in range(1, 11)]
        scored = score(tens + [forecast("2024-06", "2025-Q4", 1.8), forecast("2025-06", "2026-Q4", 1.8)],
                       {period: {"latest": 2.0} for period in ("2024-Q4", "2025-Q4", "2026-Q4")}, yearly=True)
        figures = band(scored, "12-23")
        # Pooled, the bias would be (10 × 1.0 − 2 × 0.2) / 12 = 0.8; by year it is (1.0 − 0.2 − 0.2) / 3 = 0.2.
        self.assertEqual(figures["latest"], {"bias": 0.2, "size": round((1.0 + 0.2 + 0.2) / 3, 10)})
        self.assertEqual((figures["forecasts"], figures["target_periods"], figures["years"]), (12, 3, ["2024", "2025", "2026"]))

    def test_each_boundary_month_falls_in_its_band(self):
        # Year-end targets: months from the edition to December of the target year.
        for edition, expected in (("2026-12", "0-5"), ("2026-07", "0-5"), ("2026-06", "6-11"), ("2026-01", "6-11"),
                                  ("2025-12", "12-23"), ("2025-01", "12-23"), ("2024-12", "24+"), ("2020-01", "24+")):
            with self.subTest(edition=edition):
                scored = score([forecast(edition, "2026-Q4", 3.0)], {"2026-Q4": {"latest": 2.0}}, yearly=True, min_years=1)
                self.assertEqual([b["band"] for b in scored["bands"] if b["forecasts"]], [expected])
        # Monthly targets: months from the edition to the target month, the energy pages' bands.
        for edition, expected in (("2026-06", "0-3"), ("2026-03", "0-3"), ("2026-02", "4-6"), ("2025-12", "4-6"),
                                  ("2025-11", "7-12"), ("2025-06", "7-12"), ("2025-05", "13+")):
            with self.subTest(edition=edition):
                scored = score([forecast(edition, "2026-06", 3.0)], {"2026-06": {"latest": 2.0}}, yearly=False)
                self.assertEqual([b["band"] for b in scored["bands"] if b["forecasts"]], [expected])

    def test_a_forecast_published_after_its_target_period_ended_is_left_out(self):
        yearly = score([forecast("2027-01", "2026-Q4", 3.0)], {"2026-Q4": {"latest": 2.0}}, yearly=True, min_years=1)
        monthly = score([forecast("2026-07", "2026-06", 3.0)], {"2026-06": {"latest": 2.0}}, yearly=False)
        self.assertEqual([sum(b["forecasts"] for b in s["bands"]) for s in (yearly, monthly)], [0, 0])

    def test_a_target_on_the_missing_october_2025_is_left_out_and_counted_missing(self):
        why = "BLS published no figure for October 2025"
        scored = score([forecast("2025-09", "2025-10", 3.0), forecast("2025-09", "2025-11", 3.0)],
                       {"2025-11": {"latest": 2.5}}, yearly=False, missing={"2025-10": why})
        figures = band(scored, "0-3")
        self.assertEqual((figures["forecasts"], figures["target_periods"], figures["missing"], figures["missing_why"]),
                         (1, 1, 1, [why]))
        self.assertEqual(figures["latest"], {"bias": 0.5, "size": 0.5})

    def test_few_years_are_marked_and_below_three_no_average_is_shown(self):
        def years(n):
            periods = [f"{2010 + k}-Q4" for k in range(n)]
            return score([forecast(f"{2010 + k}-06", p, 3.0) for k, p in enumerate(periods)],
                         {p: {"latest": 2.0} for p in periods}, yearly=True)["bands"][1]
        self.assertEqual([(years(n)["few"], years(n)["latest"]) for n in (2, 3, 4, 5)],
                         [(True, None), (True, {"bias": 1.0, "size": 1.0}), (True, {"bias": 1.0, "size": 1.0}),
                          (False, {"bias": 1.0, "size": 1.0})])

    def test_monthly_targets_keep_the_twelve_month_limit_and_always_show_their_average(self):
        months = [f"2025-{m:02d}" for m in range(1, 12)]
        scored = score([forecast(m, m, 2.1) for m in months], {m: {"latest": 2.0} for m in months}, yearly=False)
        self.assertEqual((band(scored, "0-3")["few"], band(scored, "0-3")["latest"]), (True, {"bias": 0.1, "size": 0.1}))

    def test_the_first_published_outcome_is_scored_beside_the_latest_only_where_given(self):
        scored = score([forecast("2025-06", "2025-Q4", 3.0)], {"2025-Q4": {"latest": 2.5, "first": 2.75}},
                       yearly=True, min_years=1)
        self.assertEqual((band(scored, "6-11")["latest"], band(scored, "6-11")["first"]),
                         ({"bias": 0.5, "size": 0.5}, {"bias": 0.25, "size": 0.25}))
        scored = score([forecast("2025-06", "2025-Q4", 3.0)], {"2025-Q4": {"latest": 2.5}}, yearly=True, min_years=1)
        self.assertIsNone(band(scored, "6-11")["first"])

    def test_hundredths_of_a_point_and_bands_resting_on_different_years_say_so(self):
        scored = score([forecast("2025-06", "2025", 3.875), forecast("2024-06", "2026", 3.0)],
                       {"2025": {"latest": 3.625}, "2026": {"latest": 3.5}}, yearly=True, scale=100, min_years=1)
        self.assertEqual((band(scored, "6-11")["latest"]["bias"], band(scored, "24+")["latest"]["bias"]), (25.0, -50.0))
        self.assertTrue(scored["years_differ"])


# An ONS copy of D7G7 cut to what the readings use: October to December 2025 and the ONS's own figure for the quarter.
ONS = {"months": [{"year": "2025", "month": month, "value": value}
                  for month, value in (("September", "3.8"), ("October", "2.0"), ("November", "2.3"), ("December", "2.9"))],
       "quarters": [{"year": "2025", "quarter": "Q3", "value": "3.8"}, {"year": "2025", "quarter": "Q4", "value": "2.5"}]}
# Bank Rate 4% from 7 August 2025, cut to 3.75% on 6 November: 36 days of the quarter at 4% and 56 at 3.75%.
BANK_RATE = [{"day": "2025-08-07", "value": 4.0}, {"day": "2025-11-06", "value": 3.75}]


class SpanTests(unittest.TestCase):
    def test_monthly_bands_on_different_months_of_one_year_say_so(self):
        scored = score([forecast("2026-01", "2026-02", 3.0), forecast("2025-01", "2026-11", 3.0)],
                       {"2026-02": {"latest": 2.0}, "2026-11": {"latest": 2.0}}, yearly=False)
        self.assertTrue(scored["years_differ"])
        same = score([forecast("2026-01", "2026-02", 3.0), forecast("2025-01", "2026-02", 3.0)],
                     {"2026-02": {"latest": 2.0}}, yearly=False)
        self.assertFalse(same["years_differ"])


class TreasuryReadingTests(unittest.TestCase):
    def test_inflation_as_the_quarters_own_figure_or_as_the_average_of_its_three_months(self):
        self.assertEqual(uk_cpi_outcomes(ONS, "quarter_index"), {"2025-Q4": {"latest": 2.5}})
        self.assertEqual(uk_cpi_outcomes(ONS, "monthly_average"), {"2025-Q4": {"latest": 2.4}})  # (2.0 + 2.3 + 2.9) / 3

    def test_a_quarter_without_all_three_months_has_no_average(self):
        cut = {**ONS, "months": ONS["months"][:-1]}
        self.assertEqual(uk_cpi_outcomes(cut, "monthly_average"), {})

    def test_bank_rate_at_the_quarters_end_or_averaged_over_its_days(self):
        self.assertEqual(bank_rate_outcomes(BANK_RATE, "2026-01-05", "quarter_end"), {"2025-Q4": {"latest": 3.75}})
        # (36 × 4 + 56 × 3.75) / 92 = 354 / 92
        self.assertEqual(bank_rate_outcomes(BANK_RATE, "2026-01-05", "quarter_average"), {"2025-Q4": {"latest": 3.847826087}})

    def test_a_quarter_not_yet_over_or_not_wholly_held_has_no_outcome(self):
        self.assertEqual(bank_rate_outcomes(BANK_RATE, "2025-12-30", "quarter_end"), {})
        late = [{"day": "2025-10-02", "value": 4.0}]  # the first day held is after the quarter began
        self.assertEqual(bank_rate_outcomes(late, "2026-01-05", "quarter_average"), {})
        self.assertEqual(bank_rate_outcomes(late, "2026-01-05", "quarter_end"), {"2025-Q4": {"latest": 4.0}})

    def test_no_reading_is_refused(self):
        for reading in (None, "quarter_mean"):
            with self.subTest(reading=reading), self.assertRaises(ValueError):
                bank_rate_outcomes(BANK_RATE, "2026-01-05", reading)
            with self.subTest(reading=reading), self.assertRaises(ValueError):
                uk_cpi_outcomes(ONS, reading)


class PageFileTests(unittest.TestCase):
    """The accuracy blocks the Inflation and Interest rates files carry, built from the fixture archive of the site's own
    web fixtures (tests/forecast_fixtures.py): the Fed's real projections to March 2026 and BEA's real PCE figures."""

    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        fixtures.fixture_archive(self.db)
        for build in (fixtures.uk_inflation, fixtures.treasury_forecasts, fixtures.us_inflation, fixtures.bank_rate,
                      fixtures.federal_reserve):
            build(self.db)

    def test_the_feds_pce_projections_are_scored_against_beas_fourth_quarters_latest_and_first(self):
        fixtures.us_pce(self.db)
        scored = inflation.us_part(self.db)["projections"]["accuracy"]
        self.assertEqual((scored["scored"], scored["outcome_series"], scored["outcomes"]),
                         (True, "DPCERG", {"latest": "BEA's latest figures", "first": "the first figures this site held"}))
        # The four 2025 meetings' medians for 2025, 2.7 3.0 3.0 2.9, against BEA's 2.7: one year, so counts and no average.
        self.assertEqual([(b["band"], b["forecasts"], b["target_periods"], b["years"], b["few"], b["latest"])
                          for b in scored["bands"]],
                         [("0-5", 2, 1, ["2025"], True, None), ("6-11", 2, 1, ["2025"], True, None),
                          ("12-23", 0, 0, [], True, None), ("24+", 0, 0, [], True, None)])

    def test_without_pce_figures_the_feds_inflation_part_says_why_it_has_no_score(self):
        scored = inflation.us_part(self.db)["projections"]["accuracy"]
        self.assertEqual((scored["scored"], scored["bands"]), (False, []))
        self.assertEqual(scored["why_not_scored"],
                         "This site holds no published PCE figures, so the projections cannot be compared with what followed.")

    def test_eias_forecasts_needing_october_2025_are_counted_missing(self):
        scored = inflation.us_part(self.db)["outlook"]["accuracy"]
        self.assertEqual({b["band"]: b["missing"] for b in scored["bands"]}, {"0-3": 0, "4-6": 1, "7-12": 1, "13+": 0})
        self.assertIn("published no figure for October 2025", scored["bands"][1]["missing_why"][0])
        self.assertTrue(scored["bands"][0]["few"])  # fewer than twelve target months

    def test_the_treasurys_inflation_forecasts_are_scored_against_the_onss_fourth_quarter_and_bank_rate_is_not(self):
        uk, rates_uk = inflation.uk_part(self.db)["forecasts"]["accuracy"], rates.uk_part(self.db)["forecasts"]["accuracy"]
        rule = RULES["HMT_CPI_Q4"]
        self.assertEqual((rule.outcome, rule.why_not_scored), (TREASURY_CPI_READINGS["quarter_index"], None))
        self.assertTrue(rule.outcome.startswith("The ONS's official figure for UK consumer price inflation in the fourth quarter"))
        self.assertEqual((uk["scored"], uk["why_not_scored"], uk["outcome"]), (True, None, rule.outcome))
        # Bank Rate stays unscored, saying why.
        self.assertEqual((rates_uk["scored"], rates_uk["why_not_scored"]), (False, RULES["HMT_BANK_RATE_Q4"].why_not_scored))
        self.assertIsNone(RULES["HMT_BANK_RATE_Q4"].outcome)
        self.assertIn("Until that is settled no forecast is compared", RULES["HMT_BANK_RATE_Q4"].why_not_scored)

    def test_without_a_reading_the_treasurys_inflation_forecasts_are_not_scored_and_say_why(self):
        series = {"months": ONS["months"], "quarters": ONS["quarters"]}
        unread = accuracy.treasury_cpi(self.db, series, reading=None)
        self.assertEqual((unread["scored"], unread["bands"]), (False, []))
        self.assertEqual(unread["why_not_scored"], TREASURY_CPI_UNSETTLED)
        self.assertIn("is to be settled before any comparison", TREASURY_CPI_UNSETTLED)

    def test_either_treasury_reading_scores_when_given(self):
        with self.db:
            self.db.execute("INSERT INTO yearly_forecasts VALUES ('hmt_forecasts', 'HMT_CPI_Q4', '2025-06', '2025-Q4', "
                            "'average', 3.0, 'u', 'f', 'row 2', '2025-06-01')")
        series = {"months": ONS["months"], "quarters": ONS["quarters"]}
        bands = {reading: accuracy.treasury_cpi(self.db, series, reading)["bands"][1] for reading in TREASURY_CPI_READINGS}
        self.assertEqual({reading: b["latest"] for reading, b in bands.items()},
                         {"quarter_index": None, "monthly_average": None})  # one year: counted, no average
        self.assertEqual({reading: b["forecasts"] for reading, b in bands.items()},
                         {"quarter_index": 1, "monthly_average": 1})
        few = {reading: score([{"edition": "2025-06", "period": "2025-Q4", "value": 3.0}], uk_cpi_outcomes(series, reading),
                              yearly=True, min_years=1)["bands"][1]["latest"] for reading in TREASURY_CPI_READINGS}
        self.assertEqual(few, {"quarter_index": {"bias": 0.5, "size": 0.5}, "monthly_average": {"bias": 0.6, "size": 0.6}})
        rate = {"values": BANK_RATE, "read_on": "2026-01-05"}
        for reading, expected in (("quarter_end", 25.0), ("quarter_average", 15.2173913)):
            with self.subTest(reading=reading):
                scored = score([{"edition": "2025-06", "period": "2025-Q4", "value": 4.0}],
                               bank_rate_outcomes(rate["values"], rate["read_on"], reading), yearly=True, scale=100,
                               min_years=1)
                self.assertAlmostEqual(scored["bands"][1]["latest"]["bias"], expected)
                scored = accuracy.treasury_bank_rate(self.db, rate, reading)
                self.assertEqual((scored["why_not_scored"], scored["outcome"]),
                                 (None, TREASURY_BANK_RATE_READINGS[reading]))

    def test_the_feds_year_end_medians_are_scored_in_hundredths_against_the_middle_of_the_range(self):
        # 2025's medians: March and June 3.9 (6-11 months ahead), September and December 3.6 (0-5), against the middle
        # of 3-1/2 to 3-3/4, 3.625, set by the statement of 10 December 2025.
        with patch.object(accuracy, "MIN_YEARS", 1):
            scored = rates.us_part(self.db)["projections"]["accuracy"]
        self.assertEqual((scored["outcome_series"], scored["error_in"]),
                         ("FED_TARGET_RANGE", "hundredths of a percentage point"))
        self.assertEqual([(b["band"], b["forecasts"], b["years"], b["latest"]) for b in scored["bands"][:2]],
                         [("0-5", 2, ["2025"], {"bias": -2.5, "size": 2.5}), ("6-11", 2, ["2025"], {"bias": 27.5, "size": 27.5})])
