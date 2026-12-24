"""The meter on the Oil and Gas pages: each topic's latest complete week placed among its earlier complete weeks, and
the public file made from the private history. The worked cases are the spec's (.scratch/hype-meter/spec.md,
Refinements, Second and Third round)."""

from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.deploy import publish
from scripts.news_attention import history, meter
from scripts.sources import permissions
from tests import test_series_switch

FIRST = date(2026, 1, 5)  # a Monday
NOW = "2026-12-22T09:00:00+00:00"


def week(monday, attention, movement=2.0, direction="rose", last=70.0, *, complete=True):
    """A week as the history saves it, its last price on Friday and the week before's on the Friday before."""
    if not complete:
        return {"attention": attention, "movement": None, "complete": False}
    previous = last / (1 + movement / 100) if direction == "rose" else last / (1 - movement / 100)
    friday = monday + timedelta(days=4)
    return {"attention": attention, "complete": True, "stories": 98765, "topic_stories": 4321,
            "movement": {"percent": movement, "direction": direction,
                         "last": {"on": friday.isoformat(), "value": last},
                         "previous": {"on": (friday - timedelta(weeks=1)).isoformat(), "value": round(previous, 2)}}}


def weeks(*figures, first=FIRST):
    """Consecutive weeks from `first`, each a list of versions as the history keeps them; None is a missing week."""
    mondays = [first + timedelta(weeks=n) for n in range(len(figures))]
    return {monday.isoformat(): [week(monday, *each) if each else week(monday, None, complete=False)]
            for monday, each in zip(mondays, figures)}


def ordinary(count):
    """`count` complete weeks with attention 1, 2, ... and movement 1, 2, ... percent."""
    return [(float(n), float(n)) for n in range(1, count + 1)]


class ScoreTests(unittest.TestCase):
    def test_with_11_earlier_complete_weeks_the_topic_waits_and_says_how_many_it_has(self):
        scored = meter.score(weeks(*ordinary(11), (5.0, 5.0)))
        self.assertEqual(scored, {"state": "waiting", "complete_weeks": 12, "needed": 13})

    def test_with_12_earlier_complete_weeks_the_latest_is_placed(self):
        scored = meter.score(weeks(*ordinary(12), (12.5, 0.5)))
        self.assertEqual(scored["state"], "shown")
        self.assertEqual(scored["compared"], 12)
        self.assertEqual((scored["attention"], scored["movement"]), ({"percentile": 100, "level": "high"},
                                                                     {"percentile": 0, "level": "low"}))
        self.assertEqual(scored["week"], {"from": "2026-03-30", "to": "2026-04-05"})

    def test_with_13_earlier_weeks_all_count_and_the_week_itself_never_does(self):
        # 6 of 13 earlier weeks are lower: 6 / 13 = 46.15 -> 46
        scored = meter.score(weeks(*ordinary(13), (6.5, 13.5)))
        self.assertEqual(scored["compared"], 13)
        self.assertEqual(scored["attention"], {"percentile": 46, "level": "normal"})
        self.assertEqual(scored["movement"], {"percentile": 100, "level": "high"})

    def test_at_most_the_latest_104_earlier_weeks_are_compared(self):
        # the 106 earlier weeks have attention 1..106; the first two are left out, so 104 remain, none lower than 2.5
        scored = meter.score(weeks(*ordinary(106), (2.5, 1.0)))
        self.assertEqual(scored["compared"], 104)
        self.assertEqual(scored["attention"]["percentile"], 0)

    def test_a_tie_after_rounding_to_four_decimals_counts_half(self):
        # 12 earlier weeks: 3 lower, 2 equal to 4 decimals (5.00001 rounds to 5.0), 7 higher -> (3 + 1) / 12 = 33.3 -> 33
        earlier = [(1.0, 1), (2.0, 1), (3.0, 1), (5.0, 1), (5.00001, 1)] + [(9.0, 1)] * 7
        scored = meter.score(weeks(*earlier, (5.0, 1)))
        self.assertEqual(scored["attention"]["percentile"], 33)
        self.assertEqual(scored["movement"]["percentile"], 50)  # all 12 equal

    def test_both_marks_use_the_same_weeks_and_a_missing_week_is_left_out_and_counted_as_missing(self):
        figures = ordinary(13)
        figures[5] = None  # an incomplete week: attention but no movement
        scored = meter.score(weeks(*figures, (20.0, 20.0)))
        self.assertEqual(scored["compared"], 12)
        self.assertEqual(scored["missing_of_last_12"], 1)
        self.assertEqual((scored["attention"]["percentile"], scored["movement"]["percentile"]), (100, 100))

    def test_a_week_absent_from_the_history_counts_as_missing(self):
        saved = weeks(*ordinary(13), (20.0, 20.0))
        del saved[(FIRST + timedelta(weeks=10)).isoformat()]
        self.assertEqual(meter.score(saved)["missing_of_last_12"], 1)

    def test_the_latest_complete_week_is_shown_even_if_newer_weeks_wait_for_prices(self):
        scored = meter.score(weeks(*ordinary(13), (20.0, 20.0), None))
        self.assertEqual(scored["week"]["from"], (FIRST + timedelta(weeks=13)).isoformat())
        self.assertEqual(scored["missing_of_last_12"], 0)

    def test_weeks_that_never_arrived_after_the_one_shown_count_as_missing(self):
        # The week shown is 6 to 12 April. Five weeks later the files or the prices have still not come.
        saved = weeks(*ordinary(13), (20.0, 20.0), None, None)
        for checked_at, count in (
                ("2026-04-14T03:40:00+00:00", 0),   # the week after it
                ("2026-04-26T03:40:00+00:00", 0),   # the Sunday of the second: the week between may wait for its prices
                ("2026-04-27T03:40:00+00:00", 1),   # and on the Monday it should have had them
                ("2026-05-22T03:40:00+00:00", 4),
                ("2026-09-01T03:40:00+00:00", 12),
                (None, 0)):
            with self.subTest(checked_at=checked_at):
                scored = meter.score(saved, checked_at)
                self.assertEqual((scored["week"]["from"], scored["missing_of_last_12"]), ("2026-04-06", count))

    def test_a_fall_and_a_rise_of_the_same_size_score_the_same_and_keep_their_direction(self):
        earlier = ordinary(12)
        rise = meter.score(weeks(*earlier, (6.0, 6.5, "rose")))
        fall = meter.score(weeks(*earlier, (6.0, 6.5, "fell")))
        self.assertEqual(rise["movement"], fall["movement"])
        self.assertEqual((rise["price"]["direction"], fall["price"]["direction"]), ("rose", "fell"))
        self.assertEqual(rise["price"]["percent"], 6.5)

    def test_the_level_of_each_boundary(self):
        cases = {29: "low", 33: "low", 34: "normal", 66: "normal", 67: "high", 71: "high"}
        for percentile, level in cases.items():
            with self.subTest(percentile=percentile):
                self.assertEqual(meter.level(percentile), level)

    def test_the_boundaries_as_scored(self):
        # 12 earlier weeks of 1..12: 4 lower -> 33.33 -> 33 (low); 4 lower and 1 equal -> 37.5 -> 38 (normal);
        # 8 lower -> 66.67 -> 67 (high); 7 lower and 1 equal -> 62.5 -> 63 (normal)
        for attention, percentile, level in ((4.5, 33, "low"), (5.0, 38, "normal"), (8.5, 67, "high"),
                                             (8.0, 63, "normal")):
            with self.subTest(attention=attention):
                scored = meter.score(weeks(*ordinary(12), (attention, 1.0)))
                self.assertEqual(scored["attention"], {"percentile": percentile, "level": level})

    def test_half_a_percent_rounds_up(self):
        # 24 earlier weeks of 1..24, 3 lower -> 12.5 -> 13
        self.assertEqual(meter.percentile(3.5, [float(n) for n in range(1, 25)]), 13)


class SentenceTests(unittest.TestCase):
    def test_every_pair_of_levels_has_its_sentence_and_says_news_did_not_necessarily_cause_the_move(self):
        seen = set()
        for attention in ("low", "normal", "high"):
            for movement in ("low", "normal", "high"):
                for topic in ("oil", "gas"):
                    text = meter.sentence(topic, attention, movement)
                    self.assertTrue(text.endswith("news did not necessarily cause the move."), text)
                    self.assertEqual(text.count("."), 1, text)
                    seen.add(text)
        self.assertEqual(len(seen), 18)

    def test_the_wording(self):
        self.assertEqual(meter.sentence("oil", "high", "low"),
                         "There was more news than usual mentioning oil prices, but Brent moved less than usual; "
                         "news did not necessarily cause the move.")
        self.assertEqual(meter.sentence("gas", "normal", "normal"),
                         "There was a usual amount of news mentioning natural gas, and Henry Hub moved about as much "
                         "as usual; news did not necessarily cause the move.")


class PublicFileTests(unittest.TestCase):
    """The public file made from a private history beside the bundles."""

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root, self.public = folder / "index", folder / "public"
        self.saved = history.empty()
        stored = history.current(self.saved)
        stored["weeks"]["oil"] = weeks(*ordinary(12), (12.5, 8.0, "fell", 68.5))
        stored["weeks"]["gas"] = weeks(*ordinary(5))
        self.saved["checked_at"] = "2026-04-24T03:40:00+00:00"
        history.save(self.root / history.FILE, self.saved)
        meter.switch(self.root, on=True, now=NOW)

    def published(self):
        return json.loads((self.public / meter.FILE).read_text())

    def test_the_meter_shows_only_while_the_setting_is_on(self):
        # A history loaded onto the server shows nothing until news attention is switched on.
        (self.root / meter.DECISION).unlink()
        for decision, shown in ((None, []), ('{"on": false}', []), ('{"on": true}', ["gas", "oil"]),
                                ("not json", []), ('{"on": "yes"}', []), ('["on"]', [])):
            with self.subTest(decision=decision):
                if decision is not None:
                    (self.root / meter.DECISION).write_text(decision)
                meter.publish(self.root, self.public)
                self.assertEqual(list(self.published()["topics"]), shown)
                if not shown:
                    self.assertEqual(self.published(), {"format": "news-meter/1", "checked_at": None, "topics": {}})

    def test_the_setting_is_saved_with_when_it_changed_and_rewritten_only_when_it_changes(self):
        self.assertTrue(meter.switched_on(self.root))
        meter.switch(self.root, on=True, now="2026-12-23T03:30:00+00:00")
        self.assertEqual(json.loads((self.root / meter.DECISION).read_text()), {"on": True, "changed_at": NOW})
        meter.switch(self.root, on=False, now="2026-12-23T03:30:00+00:00")
        self.assertFalse(meter.switched_on(self.root))
        self.assertEqual(json.loads((self.root / meter.DECISION).read_text()),
                         {"on": False, "changed_at": "2026-12-23T03:30:00+00:00"})

    def test_oil_is_shown_while_gas_waits_with_only_what_the_page_shows(self):
        meter.publish(self.root, self.public)
        published = self.published()
        self.assertEqual((published["format"], published["checked_at"]), ("news-meter/1", "2026-04-24T03:40:00+00:00"))
        oil, gas = published["topics"]["oil"], published["topics"]["gas"]
        self.assertEqual(gas, {"series": "NGHHUUS", "state": "waiting", "complete_weeks": 5, "needed": 13})
        self.assertEqual(oil["series"], "BREPUUS")
        self.assertEqual(oil["week"], {"from": "2026-03-30", "to": "2026-04-05"})
        self.assertEqual((oil["attention"], oil["movement"]), ({"percentile": 100, "level": "high"},
                                                               {"percentile": 63, "level": "normal"}))
        self.assertEqual(oil["price"], {"name": "Brent", "unit": "dollars a barrel", "percent": 8.0, "direction": "fell",
                                        "previous": {"on": "2026-03-27", "value": 74.46},
                                        "last": {"on": "2026-04-03", "value": 68.5}})
        self.assertEqual((oil["compared"], oil["missing_of_last_12"]), (12, 1))  # 6 to 12 April never came
        self.assertEqual(oil["sentence"], "There was more news than usual mentioning oil prices, and Brent moved about as "
                                          "much as usual; news did not necessarily cause the move.")
        self.assertIn("among the 12 earlier complete weeks", oil["method"])
        self.assertEqual(oil["credit"], "Source: U.S. Energy Information Administration (EIA), daily values through "
                                        "3 April 2026")
        self.assertEqual(set(oil), {"series", "state", "week", "attention", "movement", "price", "compared",
                                    "missing_of_last_12", "sentence", "method", "credit"})
        # No count of stories leaves the private file (it holds no address or title to leave).
        text = (self.public / meter.FILE).read_text()
        self.assertNotIn("4321", text)
        self.assertNotIn("98765", text)

    def test_a_topic_whose_daily_prices_may_not_be_shown_is_left_out(self):
        for series, kept in (("RBRTE", ["gas"]), ("RNGWHHD", ["oil"]), ("BREPUUS", ["gas"])):
            with self.subTest(series=series):
                permissions.switch(self.root, [series], off=True)
                meter.publish(self.root, self.public)
                self.assertEqual(list(self.published()["topics"]), kept)
                permissions.switch(self.root, [series], off=False)
        meter.publish(self.root, self.public)
        self.assertEqual(list(self.published()["topics"]), ["gas", "oil"])

    def test_oil_and_gas_each_wait_with_11_earlier_weeks_and_are_shown_with_12_and_13(self):
        stored = history.current(self.saved)
        for topic, other in (("oil", "gas"), ("gas", "oil")):
            for earlier, state, compared in ((11, "waiting", None), (12, "shown", 12), (13, "shown", 13)):
                with self.subTest(topic=topic, earlier=earlier):
                    stored["weeks"][topic] = weeks(*ordinary(earlier), (20.0, 0.5))
                    stored["weeks"][other] = {}
                    history.save(self.root / history.FILE, self.saved)
                    meter.publish(self.root, self.public)
                    published = self.published()["topics"]
                    self.assertEqual((published[topic]["state"], published[topic].get("compared")), (state, compared))
                    self.assertEqual(published[other]["state"], "waiting")
                    if state == "shown":
                        self.assertEqual((published[topic]["attention"]["level"], published[topic]["movement"]["level"]),
                                         ("high", "low"))

    def test_a_topic_that_cannot_be_scored_is_left_out_and_the_other_stays(self):
        history.current(self.saved)["weeks"]["oil"]["2026-03-30"][-1]["movement"] = None  # complete, yet no movement
        history.save(self.root / history.FILE, self.saved)
        problem = meter.publish(self.root, self.public)
        self.assertEqual(list(self.published()["topics"]), ["gas"])
        self.assertTrue(problem.startswith("oil: TypeError"), problem)

    def test_with_no_history_or_one_that_cannot_be_read_the_file_holds_no_topic(self):
        # The file is always there, so a page that asks for it is never refused; it then shows no meter.
        for content in (None, "not json", '{"format": "other"}', '{"format": "news-attention/1", "histories": 3}'):
            with self.subTest(content=content):
                path = self.root / history.FILE
                if content is None:
                    path.unlink()
                else:
                    path.write_text(content)
                problem = meter.publish(self.root, self.public)
                self.assertEqual(self.published(), {"format": "news-meter/1", "checked_at": None, "topics": {}})
                self.assertEqual(problem is None, content is None)  # no history yet is no problem
                history.save(path, self.saved)
                meter.publish(self.root, self.public)
                self.assertEqual(list(self.published()["topics"]), ["gas", "oil"])

    def test_a_topic_switched_off_leaves_none_of_its_prices_or_figures_in_the_file(self):
        stored = history.current(self.saved)
        stored["weeks"]["gas"] = weeks(*ordinary(12), (3.75, 11.25, "rose", 4.85))
        history.save(self.root / history.FILE, self.saved)
        meter.publish(self.root, self.public)
        text = (self.public / meter.FILE).read_text()
        oil = ("Brent", "BREPUUS", "68.5", "74.46", "oil prices")
        gas = ("Henry Hub", "NGHHUUS", "4.85", "11.25", "natural gas")
        for each in (*oil, *gas):
            self.assertIn(each, text)
        for series, gone, kept in (("RBRTE", oil, gas), ("BREPUUS", oil, gas), ("RNGWHHD", gas, oil),
                                   ("NGHHUUS", gas, oil)):
            with self.subTest(series=series):
                permissions.switch(self.root, [series], off=True)
                meter.publish(self.root, self.public)
                text = (self.public / meter.FILE).read_text()
                for each in gone:
                    self.assertNotIn(each, text)
                for each in kept:
                    self.assertIn(each, text)
                permissions.switch(self.root, [series], off=False)
        permissions.switch(self.root, ["RBRTE", "RNGWHHD"], off=True)
        meter.publish(self.root, self.public)
        self.assertEqual(self.published()["topics"], {})

    def test_withdrawing_leaves_a_file_with_no_topic(self):
        meter.publish(self.root, self.public)
        meter.withdraw(self.public)
        self.assertEqual(self.published(), {"format": "news-meter/1", "checked_at": None, "topics": {}})

    def test_withdrawing_deletes_the_file_if_it_cannot_be_written(self):
        meter.publish(self.root, self.public)
        with patch("scripts.news_attention.history.save", side_effect=OSError("disk full")):
            meter.withdraw(self.public)
        self.assertFalse((self.public / meter.FILE).exists())


class SwitchTests(test_series_switch.SeriesCase):
    """The owner's command over published bundles: the meter follows the daily prices' switch through every publish."""

    def setUp(self):
        super().setUp()
        saved = history.empty()
        stored = history.current(saved)
        stored["weeks"]["oil"] = weeks(*ordinary(13))
        stored["weeks"]["gas"] = weeks(*ordinary(13))
        history.save(self.root / history.FILE, saved)
        self.run_command("news-meter", "on")

    def shown(self):
        return list(json.loads((self.public / meter.FILE).read_text())["topics"])

    def test_switching_the_daily_prices_off_removes_the_meter_at_once_and_on_brings_it_back(self):
        self.assertEqual(self.shown(), ["gas", "oil"])
        self.run_command("series", "off", "RNGWHHD")
        self.assertEqual(self.shown(), ["oil"])
        for command in (["switch", "one"], ["rollback"], ["publish"]):
            self.run_command(*command)
            self.assertEqual(self.shown(), ["oil"])
        self.run_command("series", "on", "RNGWHHD")
        self.assertEqual(self.shown(), ["gas", "oil"])

    def test_the_setting_holds_through_a_switch_a_rollback_and_a_start_and_on_again_shows_it(self):
        self.assertEqual(self.shown(), ["gas", "oil"])
        self.assertRegex(self.run_command("news-meter", "off"), r"The news meter is off")
        self.assertEqual(self.shown(), [])
        for command in (["switch", "one"], ["rollback"], ["publish"]):  # publish is what every start of the site runs
            self.run_command(*command)
            self.assertEqual(self.shown(), [])
        self.assertRegex(self.run_command("news-meter", "status"), r"The news meter is off")
        self.assertRegex(self.run_command("news-meter", "on"), r"The news meter is on")
        self.assertEqual(self.shown(), ["gas", "oil"])
        self.run_command("rollback")
        self.assertEqual(self.shown(), ["gas", "oil"])

    def test_taking_the_publications_down_takes_the_meter_down(self):
        publish.withdraw(self.root, self.public)
        self.assertEqual(json.loads((self.public / meter.FILE).read_text())["topics"], {})


if __name__ == "__main__":
    unittest.main()
