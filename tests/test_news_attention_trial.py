"""The news-attention trial (python -m scripts.news_attention) against a fake GDELT that answers with saved replies:
one request a night, at most two spaced retries, every answer and refusal recorded, and the seven nights' verdict.

tests/fixtures/gdelt/ holds real replies of 2026-12-20, unchanged but for a person's email
address removed from the refusal. No test reaches GDELT or waits.
"""

from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from scripts.news_attention import gdelt, trial

REPLIES = Path(__file__).parent / "fixtures" / "gdelt"
REFUSED = (429, (REPLIES / "refused-2026-12-20.txt").read_bytes())
ABSENT_DAYS = (200, (REPLIES / "oil-two-days-absent-2026-12-20.json").read_bytes())
FIRST_NIGHT = datetime(2026, 12, 21, 1, 30, tzinfo=timezone.utc)  # a Monday: the last complete week is 14 to 20 December


def reply_with(**days):
    """The saved reply with these days' (matching, monitored) counts added, as GDELT would list them."""
    reply = json.loads(ABSENT_DAYS[1])
    data = reply["timeline"][0]["data"]
    data += [{"date": f"{day[1:]}T000000Z", "value": value, "norm": norm} for day, (value, norm) in days.items()]
    data.sort(key=lambda row: row["date"])
    return 200, json.dumps(reply).encode()


COMPLETE = reply_with(d20261218=(21, 4100), d20261220=(9, 1900))


class FakeGdelt:
    """Answers each request with the next of its replies, as urlopen would."""

    def __init__(self):
        self.replies, self.queries = [], []

    def __call__(self, request, timeout):
        self.queries.append(parse_qs(urlsplit(request.full_url).query))
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        status, body = reply
        if status != 200:
            raise HTTPError(request.full_url, status, "", None, io.BytesIO(body))
        response = io.BytesIO(body)
        response.status = status
        return response


class NewsAttentionTrialTest(unittest.TestCase):
    def setUp(self):
        self.log = Path(self.enterContext(tempfile.TemporaryDirectory())) / "trial.jsonl"
        self.gdelt, self.waits, self.time = FakeGdelt(), [], FIRST_NIGHT
        self.enterContext(patch.object(gdelt, "urlopen", self.gdelt))
        self.enterContext(patch.object(trial, "sleep", self.wait))
        self.enterContext(patch.object(trial, "now", lambda: self.time))

    def wait(self, seconds):
        self.waits.append(seconds)
        self.time += timedelta(seconds=seconds)

    def run_command(self, *arguments):
        with redirect_stdout(io.StringIO()) as printed:
            trial.main([*arguments, "--log", str(self.log)])
        return printed.getvalue()

    def night(self, *replies, after=0):
        self.time = FIRST_NIGHT + timedelta(days=after)
        self.gdelt.replies = list(replies)
        return self.run_command("night")

    def records(self):
        """Each request's record, as the trial reads them back."""
        return [record for records in trial.saved_nights(self.log).values() for record in records]

    def test_a_refused_night_is_asked_again_twice_spaced_apart_and_every_refusal_is_recorded(self):
        self.night(REFUSED, REFUSED, REFUSED)
        self.assertEqual([record["outcome"] for record in self.records()], ["refused"] * 3)
        self.assertEqual(self.waits, [1200, 1200])
        self.assertEqual([record["asked_at"] for record in self.records()],
                         ["2026-12-21T01:30:00+00:00", "2026-12-21T01:50:00+00:00", "2026-12-21T02:10:00+00:00"])
        self.assertIn("Please limit requests to one every 5 seconds", self.records()[0]["reply"])

    def test_a_usable_answer_ends_the_night_and_its_daily_counts_are_kept(self):
        self.night(REFUSED, COMPLETE)
        refused, usable = self.records()
        self.assertEqual((refused["outcome"], usable["outcome"]), ("refused", "usable"))
        self.assertEqual(usable["days"]["2026-12-16"], [61, 8983])
        self.assertEqual(len(usable["days"]), 15)

    def test_the_night_asks_for_oil_over_the_fourteen_days_before_it(self):
        self.night(COMPLETE)
        query, = self.gdelt.queries
        self.assertEqual(query["query"], ['("crude oil" OR "oil price" OR "oil prices")'])
        self.assertEqual((query["startdatetime"], query["enddatetime"]), (["20261207000000"], ["20261220235959"]))

    def test_an_answer_that_leaves_out_days_of_the_last_complete_week_is_partial_and_names_them(self):
        self.night(ABSENT_DAYS, ABSENT_DAYS, ABSENT_DAYS)
        self.assertEqual({record["outcome"] for record in self.records()}, {"partial"})
        self.assertIn("2026-12-18, 2026-12-20", self.records()[0]["reason"])

    def test_a_day_without_monitored_articles_is_absent_and_a_day_without_matches_is_not(self):
        self.night(reply_with(d20261218=(0, 4100), d20261220=(0, 0)), COMPLETE)
        self.assertEqual(self.records()[0]["reason"], "no figures for 2026-12-20")

    def test_empty_unreadable_and_unanswered_requests_are_told_apart(self):
        for reply, outcome in [((200, b"{}"), "empty"), ((200, b""), "empty"),
                               ((200, b'{"timeline": []}'), "empty"),
                               ((200, b"The specified phrase is too short."), "failed"),
                               ((200, b'{"timeline": [{"data": [{"date": "20261220T000000Z"}]}]}'), "failed"),
                               ((200, ABSENT_DAYS[1].replace(b'"day"', b'"hour"')), "failed"),
                               (reply_with(d20261218=(None, 4100), d20261220=(9, 1900)), "failed"),
                               ((503, b"Service Unavailable"), "failed"), (TimeoutError("timed out"), "failed")]:
            with self.subTest(reply=reply):
                self.log.unlink(missing_ok=True)
                self.night(reply, COMPLETE)
                self.assertEqual([record["outcome"] for record in self.records()], [outcome, "usable"])
                self.assertTrue(self.records()[0]["reason"])

    def nights(self, *outcomes):
        """One night each: True got a usable answer, False was refused three times. The window moves a day a night."""
        for after, usable in enumerate(outcomes):
            days = {f"d{day:%Y%m%d}": (20, 4000) for day in
                    (FIRST_NIGHT + timedelta(days=offset) for offset in range(-7, after))}
            self.night(*([reply_with(**days)] if usable else [REFUSED] * 3), after=after)

    def test_a_night_is_asked_once_even_if_started_again(self):
        self.night(REFUSED, REFUSED, REFUSED)
        self.assertIn("already asked", self.night())
        self.assertEqual(len(self.records()), 3)

    def test_a_night_cut_short_is_finished_with_the_requests_it_has_left(self):
        self.gdelt.replies = [REFUSED]
        with patch.object(trial, "sleep", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_command("night")
        self.gdelt.replies = [REFUSED, REFUSED, REFUSED]
        self.run_command("night")
        self.assertEqual(len(self.records()), 3)
        self.assertEqual(self.waits, [1200, 1200])

    def test_a_request_killed_before_its_answer_still_counts_as_one_of_the_night_s_three(self):
        for _ in range(trial.ATTEMPTS):
            self.gdelt.replies = [KeyboardInterrupt()]  # killed while waiting for GDELT's answer
            with self.assertRaises(KeyboardInterrupt):
                self.run_command("night")
        self.assertIn("already asked", self.night(COMPLETE))
        self.assertEqual(len(self.gdelt.queries), trial.ATTEMPTS)
        self.assertEqual([record["outcome"] for record in self.records()], ["interrupted"] * trial.ATTEMPTS)
        self.assertIn("1 of 7 nights so far, 0 usable", self.run_command("report"))

    def test_a_record_cut_off_while_it_was_written_does_not_stop_the_trial(self):
        self.night(COMPLETE)
        self.log.write_text(self.log.read_text() + '\n{"night": "2026-12-22", "outc')
        self.night(COMPLETE, after=1)
        self.assertIn("2 of 7 nights so far, 2 usable", self.run_command("report"))

    def test_the_trial_asks_nothing_after_its_seventh_night(self):
        self.nights(*[True] * 7)
        self.assertIn("7 nights are done", self.night(after=7))
        self.assertEqual(len(self.records()), 7)

    def test_six_usable_nights_of_seven_pass_and_five_fail(self):
        self.nights(True, True, False, True, True, True, True)
        self.assertIn("PASS: 6 of 7 nights", self.run_command("report"))
        self.log.unlink()
        self.nights(True, False, False, True, True, True, True)
        self.assertIn("FAIL: 5 of 7 nights", self.run_command("report"))

    def test_a_report_before_the_seventh_night_gives_no_verdict_and_shows_each_night(self):
        self.nights(True, False)
        report = self.run_command("report")
        self.assertIn("2026-12-21  usable  1 request", report)
        self.assertIn("2026-12-22  refused  3 requests", report)
        self.assertIn("2 of 7 nights so far", report)
        self.assertNotIn("PASS", report)
        self.assertNotIn("FAIL", report)

    def test_the_report_counts_days_whose_figures_changed_when_asked_again(self):
        self.night(COMPLETE)
        self.night(reply_with(d20261218=(25, 4100), d20261220=(9, 1900)), after=1)
        self.assertIn("15 days were answered on more than one night, 1 of them with different figures",
                      self.run_command("report"))

    def test_the_plan_shows_the_request_without_sending_it(self):
        plan = self.run_command("plan")
        self.assertIn("startdatetime=20261207000000", plan)
        self.assertIn("at most 3 requests", plan)
        self.assertEqual(self.gdelt.queries, [])
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
