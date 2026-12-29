"""The trial of the picking call alone (evals/briefing/picking_trial.py), on invented days and an invented archive. The
provider is an httpx mock transport, so nothing leaves the machine and nothing is paid for."""

from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import httpx

from evals.briefing import picking_trial
from evals.briefing.demo import add_passages, new_archive, new_corpus, save_copy, save_value
from evals.briefing.reference import approve, record_version
from scripts.briefing import money, night, picking
from scripts.daily.checkout import archive_lock
from scripts.daily.spend import price
from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL
from scripts.retrieval.corpus import corpus_path
from tests.test_briefing_models import USAGE, Provider
from tests.test_briefing_scoring import DAY, NIGHTLY_IN_TESTS, STORY, a_figure_entry, an_entry

QUIET = "2026-07-20"


def picks(*ids):
    return json.dumps({"picks": [{"development": f"About {each}", "rests_on": [each], "question": "Why?"}
                                 for each in ids]})


class Answers(Provider):
    """A provider giving each of `answers` in turn, the last one again and again: a list of picks, an HTTP status or an
    error to raise."""

    def __init__(self, *answers, model=None):
        super().__init__()
        self.answers, self.model = list(answers), model

    def __call__(self, request):
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            self.sent.append(json.loads(request.content))
            raise answer
        if isinstance(answer, int):
            self.sent.append(json.loads(request.content))
            return httpx.Response(answer, json={"error": {"message": "no"}})
        self.answer = answer
        response = super().__call__(request)
        return httpx.Response(200, json={**response.json(), "model": self.model}) if self.model else response


class PickingTrialTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = new_archive(self.root / "archive.sqlite3")
        corpus = new_corpus(corpus_path(self.archive))
        for snapshot, source, day in ((1, "eia_news", DAY.isoformat()), (2, "clew", DAY.isoformat()),
                                      (3, "eia_news", QUIET)):
            save_copy(self.archive, snapshot, source, f"{source}:{snapshot}", day, f"{day}T20:00:00+00:00", [STORY])
            add_passages(corpus, snapshot, f"{source}:{snapshot}", [STORY])
        self.days = self.root / "days"
        self.days.mkdir()
        self.write_days([{"cutoff": DAY.isoformat(), "kinds": ["storage_surprise"], "why": "A draw.", "items": [
                             an_entry(), {**an_entry("clew", "clew:2"), "id": "outlets-story"},
                             {**an_entry(document_id="eia_news:9"), "id": "never-collected"},
                             {**an_entry(), "id": "optional", "required": False}]},
                         {"cutoff": QUIET, "kinds": ["quiet"], "why": "Little.", "items": [], "quiet_test": "restraint"},
                         {"cutoff": "2026-08-20", "kinds": ["quiet"], "why": "None.", "items": [], "quiet_test": "empty"}])
        self.waits = self.enterContext(patch.object(money, "sleep"))
        self.enterContext(patch.dict(os.environ, OPENAI_API_KEY="offline"))

    def write_days(self, days):
        for part in ("development", "held_out", "older"):
            listed = days if part == "development" else []
            (self.days / f"{part}.json").write_text(json.dumps({"part": part, "days": listed}))
        (self.days / "model.json").write_text(json.dumps({"model": ANSWER_MODEL}))
        record_version("Invented days", folder=self.days)
        approve("development", "Karim", folder=self.days)
        for closed in ("held_out", "older"):  # neither is there to be opened
            (self.days / f"{closed}.json").unlink()

    def run_main(self, *argv, provider=None):
        """(exit status, what it printed). A call without a provider to answer it fails."""
        self.provider = provider or Answers(AssertionError("nothing may be called"))
        printed = io.StringIO()
        with redirect_stdout(printed):
            code = picking_trial.main([str(self.archive), *argv], folder=self.days, nightly=NIGHTLY_IN_TESTS,
                                      transport=httpx.MockTransport(self.provider))
        return code, printed.getvalue()

    def paid(self, *answers, most="0.10", more=(), **options):
        code, printed = self.run_main("--most", most, "--yes", *more, provider=Answers(*answers, **options))
        [self.result] = (self.root / "briefing-eval").iterdir()
        return code, printed, json.loads((self.result / "trial.json").read_text())

    def most_of_each(self):
        """What the dry run says each run could cost, in order."""
        return [float(line.rpartition("$")[2]) for line in self.run_main()[1].splitlines() if " at most $" in line]

    def test_without_yes_and_a_cap_it_says_what_each_call_would_see_and_the_most_it_could_cost(self):
        for argv, missing in (((), "--most USD and --yes"), (("--most", "1"), "--yes"), (("--yes",), "--most USD")):
            with self.subTest(argv):
                code, printed = self.run_main(*argv)
                self.assertEqual((code, self.provider.sent), (2, []))
                self.assertIn(f"Not run: it needs {missing}. Nothing was called.", printed)
        self.assertIn(f"{DAY} archive: 2 documents (2 with a summary or opening words), 0 figures, 2 of 3 stories on the "
                      "list; at most $0.00", printed)
        self.assertIn(f"{DAY} production: 1 documents (1 with a summary or opening words), 0 figures, 1 of 2 stories", printed)
        self.assertIn("2026-08-20 archive: 0 documents (0 with a summary or opening words), 0 figures, 0 of 0 stories on the "
                      "list; at most $0.0000", printed)
        total = float(printed.partition("At most $")[2].split()[0])
        self.assertAlmostEqual(total, sum(self.most_of_each()), places=3)
        self.assertLess(total, 4 * money.SHARES["picking"])  # four of the six runs list anything
        self.assertFalse((self.root / "briefing-eval").exists())

    def test_the_trial_asks_each_list_once_and_says_which_stories_were_picked(self):
        code, printed, done = self.paid(picks("snapshot-1"), picks(), picks("snapshot-3"), picks())
        self.assertEqual((code, len(self.provider.sent), done["state"], len(done["runs"])), (0, 4, "complete", 6))
        self.assertIn("archive, round 1: picked 1 of 3 stories; 1 picks on days without news, where none is right.", printed)
        self.assertIn("production, round 1: picked 0 of 2 stories; 0 picks on days without news", printed)
        for line in ("  picked: storage-draw", "  not picked: outlets-story", "  not on its list: never-collected",
                     "    pick-1: About snapshot-1 [Document eia_news:1]", f"{QUIET} archive, a day without news",
                     "  round 1: 1 picks"):
            self.assertIn(line, printed.splitlines())
        self.assertNotIn("optional", printed)
        self.assertEqual(done["spent"], round(4 * price(ANSWER_MODEL, USAGE["input_tokens"], USAGE["output_tokens"]), 9))
        self.assertIn(printed.partition("Picking trial")[2].strip(), (self.result / "report.txt").read_text())
        self.assertTrue((self.result / "round-1" / str(DAY) / "archive/store/spend" / f"{DAY}.json").is_file())

    def test_more_rounds_ask_every_list_afresh_and_are_counted_apart(self):
        once = float(self.run_main()[1].partition("At most $")[2].split()[0])
        most, _, said = self.run_main("--times", "3")[1].partition("At most $")[2].partition(" ")
        self.assertAlmostEqual(float(most), 3 * once, places=3)
        self.assertIn("over 3 rounds.", said)
        code, printed, done = self.paid(picks("snapshot-1"), picks(), picks(), picks(), picks("snapshot-2"),
                                        picks("snapshot-1"), picks("snapshot-3"), picks(), more=("--times", "2"))
        self.assertEqual((code, len(self.provider.sent), done["state"], len(done["runs"])), (0, 8, "complete", 12))
        for line in ("  picked, not picked: storage-draw", "  not picked, picked: outlets-story",
                     "  not picked, picked: storage-draw", "  round 2: 1 picks"):
            self.assertIn(line, printed.splitlines())
        for counted in ("archive, round 1: picked 1 of 3 stories; 0 picks on", "archive, round 2: picked 1 of 3 stories; 1 picks on",
                        "production, round 1: picked 0 of 2 stories; 0", "production, round 2: picked 1 of 2 stories; 0"):
            self.assertIn(counted, printed)

    def test_the_cap_holds_over_all_the_rounds(self):
        each = self.most_of_each()
        one = price(ANSWER_MODEL, USAGE["input_tokens"], USAGE["output_tokens"])
        code, printed, done = self.paid(picks(), most=str(max(each) + 3.5 * one), more=("--times", "5"))
        self.assertEqual((code, done["state"]), (1, "stopped"))
        self.assertIn(f"It stopped before {DAY} archive of round 2: ", printed)
        self.assertLessEqual(done["spent"], done["most"])

    def test_a_value_counts_as_picked_by_its_own_id(self):
        save_value(self.archive, "NGHHUUS", "2026-06-15", 3.12, "2026-06-16T12:00:00+00:00")
        self.write_days([{"cutoff": DAY.isoformat(), "kinds": ["price_move"], "why": "A price.",
                          "items": [a_figure_entry()]}])
        listed, = [each["id"] for each in self.listing("production")["figures"]]
        self.assertIn("production, round 1: picked 1 of 1 stories", self.paid(picks(listed))[1])

    def listing(self, kind):
        day, = [day for day in json.loads((self.days / "development.json").read_text())["days"]
                if day["cutoff"] == str(DAY)]
        [listing] = [each[2] for each in picking_trial.replayed([day], self.archive, corpus_path(self.archive),
                                                                NIGHTLY_IN_TESTS) if each[1] == kind]
        return listing

    def test_its_call_is_the_one_a_real_night_makes(self):
        self.paid(picks())
        [asked] = json.loads((self.result / "round-1" / str(DAY) / "archive/store/spend" / f"{DAY}.json").read_text())["steps"]
        store = self.root / "night"
        spend, sent = money.NightSpend(store, str(DAY)), []

        def pick(*texts):
            sent.append(texts)
            return picks()
        night.make_briefing(self.listing("archive"), archive=self.archive, store=store, day=DAY, spend=spend,
                            models=night.Models(ANSWER_MODEL, pick, None, None))
        self.assertEqual((asked["key"], asked["most"]), (spend.steps[0]["key"], spend.steps[0]["most"]))
        first = self.provider.sent[0]
        self.assertEqual([(first["instructions"], first["input"])], sent)
        self.assertEqual((first["model"], first["max_output_tokens"]), (ANSWER_MODEL, picking.MAX_OUTPUT_TOKENS))

    def test_no_call_starts_that_could_take_the_trial_past_its_cap(self):
        first, second, *_ = self.most_of_each()
        code, printed, done = self.paid(httpx.ConnectError("lost"), most=str(first + second - 0.001))
        self.assertEqual((code, len(self.provider.sent), len(done["runs"]), done["state"]), (1, 3, 1, "stopped"))
        self.assertIn(f"It stopped before {DAY} production: $", printed)
        self.assertLessEqual(done["spent"], done["most"])

    def test_calls_that_all_fail_stay_within_the_most_the_dry_run_gave(self):
        first, second, *_ = self.most_of_each()
        code, printed, done = self.paid(httpx.ConnectError("lost"))
        self.assertEqual((code, len(done["runs"])), (1, 2))
        self.assertEqual(len(self.provider.sent), 6)  # three tries each, within picking's share
        self.assertAlmostEqual(done["spent"], first + second, places=3)
        self.assertIn(f"It stopped after {DAY} production: 2 calls in a row failed: APIConnectionError", printed)
        self.assertIn("  no answer: storage-draw", printed.splitlines())

    def test_one_failed_call_does_not_end_the_trial(self):
        code, printed, done = self.paid("not JSON", picks("snapshot-1"))
        self.assertEqual((code, done["state"], len(self.provider.sent)), (0, "complete", 4))
        self.assertIn("archive, round 1: picked 0 of 3 stories", printed)
        self.assertIn("  round 1: no answer (", printed)

    def test_a_refused_key_or_another_model_stops_it_at_once(self):
        for answer, options, why in ((401, {}, "the OpenAI key was refused in picking"),
                                     (picks(), {"model": "gpt-9"}, "a briefing reply reported gpt-9")):
            with self.subTest(why):
                code, _, done = self.paid(answer, **options)
                self.assertEqual((code, len(self.provider.sent)), (1, 1))
                self.assertIn(why, done["stopped"])
                self.result.rename(self.root / f"kept-{answer}")

    def test_an_earlier_passs_picks_are_shown_beside_it(self):
        earlier = self.root / "development-1"
        for kind, picked in (("archive", ["snapshot-2"]), ("production", None)):
            store = earlier / "days" / str(DAY) / kind / "store"
            (store / "drafts").mkdir(parents=True)
            listing = self.listing(kind)
            (store.parent / "list.json").write_text(json.dumps(listing))
            draft = {"picking": {"accepted": [{"id": "pick-1", "rests_on": picked}]}} if picked else {"error": "lost"}
            (store / "drafts" / f"{listing['version']}.json").write_text(json.dumps(draft))
        printed = self.paid(picks("snapshot-1"), more=("--against", str(earlier)))[1]
        self.assertIn("archive, round 1: picked 1 of 3 stories (1 in development-1); ", printed)
        self.assertIn("  picked: storage-draw (before: not picked)", printed)
        self.assertIn("  not picked: outlets-story (before: picked)", printed)
        self.assertIn("  picked: storage-draw (before: no answer)", printed)

    def test_what_it_cannot_run_on_is_refused_before_anything_is_called(self):
        with patch.dict(os.environ, OPENAI_API_KEY=""):
            self.assertIn("Not run: OPENAI_API_KEY is not set.", self.run_main("--most", "1", "--yes")[1])
        with archive_lock(self.archive):
            code, printed = self.run_main("--most", "1", "--yes")
        self.assertEqual(code, 2)
        self.assertIn("Nothing was called.", printed)
        self.assertIn("there is no result at", self.run_main("--against", str(self.root / "nowhere"))[1])
        inside = Path(picking_trial.ROOT) / "data" / "briefing-eval"
        self.assertIn("nothing may be written under", self.run_main("--out", str(inside))[1])
        with closing(sqlite3.connect(self.archive)) as db:
            db.execute("PRAGMA user_version = 1")
        self.assertIn("the archive is at version 1", self.run_main()[1])
        corpus_path(self.archive).unlink()
        self.assertEqual(self.provider.sent, [])
        self.assertFalse((self.root / "briefing-eval").exists())


if __name__ == "__main__":
    unittest.main()
