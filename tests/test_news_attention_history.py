"""The weekly news history: weeks assembled from saved days, with the price movement read from a temporary archive.
The worked cases are the spec's (.scratch/hype-meter/spec.md, Refinements and Third round)."""

from contextlib import closing
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.news_attention import history

MONDAY = date(2026, 11, 2)  # weeks of the tests start here
NOW = "2026-12-21T03:40:00+00:00"


def counts(stories=1000, oil=10, gas=5):
    return {"stories": stories, "oil": oil, "gas": gas, "articles": stories + stories // 2, "rows": stories,
            "bad_rows": 0, "read_to_end": True}


def full_week(saved, monday, **figures):
    for n in range(7):
        history.record_day(saved, monday + timedelta(days=n), counts(**figures), at=NOW)


def daily_prices(monday, values):
    """One price a weekday from Monday, as EIA publishes them."""
    return {monday + timedelta(days=n): value for n, value in enumerate(values)}


class Archive:
    """A temporary archive with the latest_observations table and a few daily prices."""

    def __init__(self, folder):
        self.path = Path(folder) / "eia.sqlite3"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE latest_observations (series_id TEXT, observed_on TEXT, frequency TEXT, "
                       "value REAL, request TEXT, PRIMARY KEY(series_id, frequency, observed_on))")

    def add(self, series, prices, frequency="daily"):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("INSERT OR REPLACE INTO latest_observations VALUES (?, ?, ?, ?, 'r')",
                           [(series, day.isoformat(), frequency, float(value)) for day, value in prices.items()])


class WeekTests(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.archive = Archive(self.folder)
        self.saved = history.empty()

    def weeks(self, topic="oil", through=None):
        prices = history.read_prices(self.archive.path)
        history.build_weeks(self.saved, prices, through or MONDAY + timedelta(weeks=4, days=-1), now=NOW)
        return {monday: versions[-1] for monday, versions in history.current(self.saved)["weeks"][topic].items()}

    def test_attention_adds_up_the_week_before_dividing(self):
        full_week(self.saved, MONDAY, stories=1000, oil=10)
        history.record_day(self.saved, MONDAY + timedelta(days=6), counts(stories=500, oil=20), at=NOW)  # Sunday
        week = self.weeks(through=MONDAY + timedelta(days=6))[MONDAY.isoformat()]
        self.assertEqual(week["stories"], 6500)
        self.assertEqual(week["topic_stories"], 80)
        self.assertEqual(week["attention"], 1.2308)  # 80 / 6,500 x 100, not the mean of the daily shares
        self.assertIsNone(week["attention_missing"])

    def test_a_week_with_six_days_is_missing_and_names_the_absent_day(self):
        for n in range(6):
            history.record_day(self.saved, MONDAY + timedelta(days=n), counts(), at=NOW)
        week = self.weeks(through=MONDAY + timedelta(days=6))[MONDAY.isoformat()]
        self.assertIsNone(week["attention"])
        self.assertIn("2026-11-08: no file read", week["attention_missing"])
        self.assertFalse(week["complete"])

    def test_a_file_cut_short_makes_its_week_missing_and_is_never_zero(self):
        full_week(self.saved, MONDAY)
        history.record_day(self.saved, MONDAY + timedelta(days=2), {"read_to_end": False,
                                                                    "error": "the download ended early"}, at=NOW)
        week = self.weeks(through=MONDAY + timedelta(days=6))[MONDAY.isoformat()]
        self.assertIsNone(week["attention"])
        self.assertIn("2026-11-04: the download ended early", week["attention_missing"])

    def test_a_day_under_40_percent_of_its_weekdays_usual_stories_makes_its_week_missing(self):
        for week in range(3):
            full_week(self.saved, MONDAY + timedelta(weeks=week), stories=1000)
        low = MONDAY + timedelta(weeks=3, days=1)  # a Tuesday
        full_week(self.saved, MONDAY + timedelta(weeks=3), stories=1000)
        history.record_day(self.saved, low, counts(stories=399), at=NOW)
        weeks = self.weeks()
        self.assertIn("2026-11-24 held 399 stories, under 40% of the 1,000 usual for a Tuesday",
                      weeks["2026-11-23"]["attention_missing"])
        history.record_day(self.saved, low, counts(stories=400), at=NOW)
        self.assertIsNotNone(self.weeks()["2026-11-23"]["attention"])

    def test_the_first_week_has_no_usual_volume_to_compare_with_and_is_accepted(self):
        full_week(self.saved, MONDAY, stories=10, oil=5)
        self.assertEqual(self.weeks(through=MONDAY + timedelta(days=6))[MONDAY.isoformat()]["attention"], 50.0)

    def test_movement_is_the_absolute_change_between_the_two_weeks_last_prices(self):
        full_week(self.saved, MONDAY)
        full_week(self.saved, MONDAY + timedelta(weeks=1))
        self.archive.add("BREPUUS", daily_prices(MONDAY, [70, 71, 72, 73, 80]))
        self.archive.add("BREPUUS", daily_prices(MONDAY + timedelta(weeks=1), [80, 79, 78, 77, 72]))
        week = self.weeks(through=MONDAY + timedelta(weeks=2, days=-1))["2026-11-09"]
        self.assertEqual(week["movement"]["percent"], 10.0)
        self.assertEqual(week["movement"]["direction"], "fell")
        self.assertEqual((week["movement"]["last"], week["movement"]["previous"]),
                         ({"on": "2026-11-13", "value": 72.0}, {"on": "2026-11-06", "value": 80.0}))
        self.assertTrue(week["complete"])

    def test_a_fall_and_a_rise_of_the_same_size_give_the_same_movement(self):
        for n in range(3):
            full_week(self.saved, MONDAY + timedelta(weeks=n))
        self.archive.add("BREPUUS", daily_prices(MONDAY, [100, 100, 100]))
        self.archive.add("BREPUUS", daily_prices(MONDAY + timedelta(weeks=1), [100, 100, 90]))
        self.archive.add("BREPUUS", daily_prices(MONDAY + timedelta(weeks=2), [90, 90, 99]))
        weeks = self.weeks(through=MONDAY + timedelta(weeks=3, days=-1))
        fall, rise = weeks["2026-11-09"]["movement"], weeks["2026-11-16"]["movement"]
        self.assertEqual((fall["percent"], fall["direction"]), (10.0, "fell"))
        self.assertEqual((rise["percent"], rise["direction"]), (10.0, "rose"))

    def test_a_holiday_week_with_two_prices_has_no_movement_nor_has_the_week_after(self):
        for n in range(3):
            full_week(self.saved, MONDAY + timedelta(weeks=n))
        self.archive.add("NGHHUUS", daily_prices(MONDAY, [3, 3, 3, 3, 3]))
        self.archive.add("NGHHUUS", daily_prices(MONDAY + timedelta(weeks=1), [3.1, 3.2]))
        self.archive.add("NGHHUUS", daily_prices(MONDAY + timedelta(weeks=2), [3, 3, 3, 3, 3]))
        weeks = self.weeks("gas", through=MONDAY + timedelta(weeks=3, days=-1))
        self.assertIn("2 daily prices", weeks["2026-11-09"]["movement_missing"])
        self.assertIn("the week before", weeks["2026-11-16"]["movement_missing"])
        self.assertIsNotNone(weeks["2026-11-16"]["attention"])  # its news figure stands; the week does not count
        self.assertFalse(weeks["2026-11-16"]["complete"])

    def test_after_a_missing_week_the_next_full_week_is_missing_too_then_the_one_after_counts(self):
        full_week(self.saved, MONDAY)
        full_week(self.saved, MONDAY + timedelta(weeks=2))
        full_week(self.saved, MONDAY + timedelta(weeks=3))
        for n in range(4):
            self.archive.add("BREPUUS", daily_prices(MONDAY + timedelta(weeks=n), [60, 61, 62, 63, 64]))
        weeks = self.weeks()
        self.assertIsNone(weeks["2026-11-09"]["attention"])
        self.assertIn("the week before", weeks["2026-11-16"]["movement_missing"])
        self.assertFalse(weeks["2026-11-16"]["complete"])
        self.assertTrue(weeks["2026-11-23"]["complete"])

    def test_a_zero_or_negative_price_leaves_the_movement_missing(self):
        full_week(self.saved, MONDAY)
        full_week(self.saved, MONDAY + timedelta(weeks=1))
        self.archive.add("BREPUUS", daily_prices(MONDAY, [60, 61, 62, 63, 64]))
        self.archive.add("BREPUUS", daily_prices(MONDAY + timedelta(weeks=1), [60, 61, 62, 63, 0]))
        week = self.weeks(through=MONDAY + timedelta(weeks=2, days=-1))["2026-11-09"]
        self.assertIsNone(week["movement"])
        self.assertIn("zero or negative price on 2026-11-13", week["movement_missing"])

    def test_weekly_values_are_not_daily_prices(self):
        full_week(self.saved, MONDAY)
        self.archive.add("BREPUUS", daily_prices(MONDAY, [60, 61, 62, 63, 64]), frequency="weekly")
        week = self.weeks(through=MONDAY + timedelta(days=6))[MONDAY.isoformat()]
        self.assertIn("0 daily prices", week["movement_missing"])

    def test_a_revised_price_adds_a_version_and_keeps_the_earlier_one(self):
        full_week(self.saved, MONDAY)
        full_week(self.saved, MONDAY + timedelta(weeks=1))
        self.archive.add("BREPUUS", daily_prices(MONDAY, [60, 61, 62, 63, 64]))
        self.archive.add("BREPUUS", daily_prices(MONDAY + timedelta(weeks=1), [60, 61, 62, 63, 70.4]))
        self.weeks(through=MONDAY + timedelta(weeks=2, days=-1))
        self.weeks(through=MONDAY + timedelta(weeks=2, days=-1))  # unchanged: no new version
        self.archive.add("BREPUUS", {MONDAY + timedelta(weeks=1, days=4): 72.0})  # EIA revises the Friday
        self.weeks(through=MONDAY + timedelta(weeks=2, days=-1))
        versions = history.current(self.saved)["weeks"]["oil"]["2026-11-09"]
        self.assertEqual([v["movement"]["percent"] for v in versions], [10.0, 12.5])
        self.assertEqual([v["revised"] for v in versions], [False, True])

    def test_a_price_that_arrives_late_updates_the_week_without_marking_it_revised(self):
        full_week(self.saved, MONDAY)
        full_week(self.saved, MONDAY + timedelta(weeks=1))
        self.archive.add("BREPUUS", daily_prices(MONDAY, [60, 61, 62, 63, 64]))
        self.archive.add("BREPUUS", daily_prices(MONDAY + timedelta(weeks=1), [60, 61, 70.4]))  # Thursday on: not yet
        self.weeks(through=MONDAY + timedelta(weeks=2, days=-1))
        self.archive.add("BREPUUS", {MONDAY + timedelta(weeks=1, days=4): 72.0})  # Friday's price arrives
        self.weeks(through=MONDAY + timedelta(weeks=2, days=-1))
        versions = history.current(self.saved)["weeks"]["oil"]["2026-11-09"]
        self.assertEqual([(v["movement"]["percent"], v["revised"]) for v in versions], [(12.5, False)])

    def test_the_usual_volume_comes_from_the_last_eight_saved_weekdays_however_far_back(self):
        full_week(self.saved, MONDAY, stories=1000)
        # The nine weeks between were never read; the Tuesday ten weeks on is compared with the first week's.
        full_week(self.saved, MONDAY + timedelta(weeks=10), stories=1000)
        history.record_day(self.saved, MONDAY + timedelta(weeks=10, days=1), counts(stories=300), at=NOW)
        weeks = self.weeks(through=MONDAY + timedelta(weeks=11, days=-1))
        self.assertIn("under 40% of the 1,000 usual", weeks["2027-01-11"]["attention_missing"])

    def test_a_week_that_becomes_complete_replaces_its_missing_entry(self):
        for n in range(6):
            history.record_day(self.saved, MONDAY + timedelta(days=n), counts(), at=NOW)
        self.weeks(through=MONDAY + timedelta(days=6))
        history.record_day(self.saved, MONDAY + timedelta(days=6), counts(), at=NOW)
        self.weeks(through=MONDAY + timedelta(days=6))
        versions = history.current(self.saved)["weeks"]["oil"][MONDAY.isoformat()]
        self.assertEqual(len(versions), 1)
        self.assertIsNotNone(versions[0]["attention"])

    def test_a_week_filled_by_the_backfill_is_marked_backfilled(self):
        for n in range(7):
            history.record_day(self.saved, MONDAY + timedelta(days=n), counts(), at=NOW, backfilled=True)
        self.assertTrue(self.weeks(through=MONDAY + timedelta(days=6))[MONDAY.isoformat()]["backfilled"])

    def test_the_method_is_saved_with_the_history_and_a_changed_method_starts_a_new_one(self):
        full_week(self.saved, MONDAY)
        stored = history.current(self.saved)
        self.assertEqual(stored["method"]["oil"], {"all_of": ["ECON_OILPRICE"]})
        changed = {**history.METHOD, "version": "stories-v2", "oil": {"all_of": ["ENV_OIL"]}}
        self.assertEqual(history.current(self.saved, changed)["days"], {})
        self.assertIn("stories-v1", self.saved["histories"])
        with self.assertRaisesRegex(ValueError, "differs"):
            history.current(self.saved, {**history.METHOD, "oil": {"all_of": ["ENV_OIL"]}})

    def test_no_price_table_leaves_every_movement_missing(self):
        empty = Path(self.folder) / "empty.sqlite3"
        sqlite3.connect(empty).close()
        self.assertEqual(history.read_prices(empty), {"oil": {}, "gas": {}})


class FileTests(unittest.TestCase):
    def test_the_file_is_written_whole_and_read_back(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        saved = history.empty()
        full_week(saved, MONDAY)
        history.save(folder / "news-attention.json", saved)
        self.assertEqual(json.loads((folder / "news-attention.json").read_text())["format"], "news-attention/1")
        self.assertEqual(history.load(folder / "news-attention.json"), saved)
        self.assertEqual(history.load(folder / "absent.json"), history.empty())
        self.assertEqual(list(folder.iterdir()), [folder / "news-attention.json"])


if __name__ == "__main__":
    unittest.main()
