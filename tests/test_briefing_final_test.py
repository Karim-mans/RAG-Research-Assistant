"""The final test counts once (evals/briefing/final_test.py), and is completed rather than run again (kept.py): on
invented days, with fake models and a fake judge. Nothing here reads the real test days, and nothing is paid for."""

from contextlib import redirect_stdout
from dataclasses import replace
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
import unittest.mock

import openai

from evals.briefing import judge as judging, kept, publishing_record, reference
from evals.briefing.demo import ScriptedJudge
from evals.briefing.reference import Refused, approve
from evals.briefing.run import PassStopped, checksums, saved_nights
from evals.briefing.score import counting
from evals.briefing.final_test import LEDGER, FinalTests
from scripts.deploy import briefing_ready
from tests import test_briefing_scoring as scoring_tests
from tests.test_briefing_scoring import NIGHTLY_IN_TESTS, REQUEST, an_entry

ITEMS = [{"number": 1, "sentences": ["Stocks fell."], "claims": [], "figures": []},
         {"number": 2, "sentences": ["Prices rose."], "claims": [], "figures": []}]
FINISHED = [{"number": 1, "text": "Stocks fell."}, {"number": 2, "text": "Prices rose."}]


class Answering:
    """A judge that gives these answers, one a call, and keeps what it was asked."""

    name = "a judge"

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def facts(self, items, entry):
        return self.answer([fact["fact"] for fact in entry["facts"]])

    def items(self, items):
        return self.answer("items")

    def outcome(self, items, listed):
        return self.answer("outcome")

    def source(self, item, fact, words):
        return self.answer(fact)

    def answer(self, asked):
        self.asked.append(asked)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def verdict(name, *items, words=("Stocks fell",)):
    return {"verdict": name, "items": list(items), "excerpts": list(words), "why": "said"}


class KeptAnswersTests(unittest.TestCase):
    """A judge's answer that could be read is never asked for again, and only the rest of one that could not."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.entry = {**an_entry(quotes=("a", "b", "c")), "id": "draw"}

    def asked(self, call, *answers, name="a judge"):
        """What `call` gives a new pass whose judge has these answers, and what that judge was asked."""
        judge = Answering(*answers)
        judge.name = name
        return call(kept.KeptJudge(judge, self.folder)), judge.asked

    def facts(self, *answers, **options):
        return self.asked(lambda judge: judge.facts(FINISHED, self.entry), *answers, **options)

    def items(self, *answers):
        return self.asked(lambda judge: judge.items(ITEMS), *answers)

    def test_a_readable_answer_is_kept_and_nothing_is_asked(self):
        whole = {"facts": [verdict("missing")] * 3}
        self.assertEqual(self.facts(whole), (whole, [["Fact 1.", "Fact 2.", "Fact 3."]]))
        self.assertEqual(self.facts(), (whole, []))
        self.assertEqual(kept.asked_again(self.folder), 0)

    def test_only_the_facts_that_could_not_be_read_are_asked_about_and_a_verdict_given_stands(self):
        first = {"facts": [verdict("missing"), {"verdict": "perhaps"}, verdict("covered", 9)]}  # there is no item 9
        self.facts(first)
        second = {"facts": [verdict("covered", 1), {"verdict": "perhaps"}]}
        self.assertEqual(self.facts(second), ({"facts": [verdict("missing"), verdict("covered", 1), {"verdict": "perhaps"}]},
                                              [["Fact 2.", "Fact 3."]]))
        third = {"facts": [verdict("wrong", 2)]}
        self.assertEqual(self.facts(third)[1], [["Fact 3."]])
        answer, asked = self.facts()
        self.assertEqual(([each["verdict"] for each in answer["facts"]], asked), (["missing", "covered", "wrong"], []))
        self.assertEqual(kept.asked_again(self.folder), 1)

    def test_a_credit_whose_words_are_not_in_its_item_is_asked_again_alone(self):
        unfound = verdict("covered", 1, words=["Stocks rose"])
        wrong = verdict("wrong", 1, words=["Stocks rose"])  # an error whatever its words, so never asked again
        self.facts({"facts": [verdict("covered", 1), unfound, wrong]})
        elsewhere = {"facts": [verdict("covered", 1, words=["Prices rose"])]}  # it is in item 2, which it does not name
        self.assertEqual(self.facts(elsewhere)[1], [["Fact 2."]])
        answer, asked = self.facts({"facts": [verdict("covered", 2, words=["Prices rose"])]})
        self.assertEqual(asked, [["Fact 2."]])
        self.assertEqual([each["verdict"] for each in judging.checked_facts(answer, self.entry, FINISHED)],
                         ["covered", "covered", "wrong"])
        self.assertEqual(self.facts()[1], [])

    def test_an_unreadable_answer_is_asked_for_whole_and_another_one_takes_nothing_from_a_partial_one(self):
        self.facts({"unreadable": "not JSON"})
        half = {"facts": [verdict("missing"), verdict("missing"), {}]}
        self.assertEqual(self.facts(half), (half, [["Fact 1.", "Fact 2.", "Fact 3."]]))
        for unread in ({"unreadable": "cut off"}, {"facts": []}, {"facts": "none"}):
            with self.subTest(unread):
                self.assertEqual(self.facts(unread), (half, [["Fact 3."]]))

    def test_an_answer_lost_to_the_provider_leaves_what_was_given_before(self):
        half = {"facts": [verdict("missing"), verdict("missing"), {}]}
        self.facts(half)
        with self.assertRaises(PassStopped):
            self.facts(PassStopped("the judge's facts call failed 3 times"))
        self.assertEqual(self.facts({"facts": [verdict("missing")]})[1], [["Fact 3."]])

    def test_a_check_of_an_item_stands_and_only_what_could_not_be_read_is_filled_in(self):
        flagged = {"item": 1, "unsupported": ["a cause"], "wrong_figures": [], "repeats": "none"}
        clean = [{"item": n, "unsupported": [], "wrong_figures": [], "repeats": None} for n in (1, 2)]
        self.items({"items": [flagged]})
        answer, asked = self.items({"items": clean})
        checked, unread = judging.checked_items(answer, ITEMS)
        self.assertEqual((asked, unread), (["items"], []))
        self.assertEqual([each["unsupported"] for each in checked], [["a cause"], []])
        self.assertEqual(self.items()[1], [])

    def test_an_outcome_is_one_verdict(self):
        listed = {"entry": "draw", "what": "x", "outcomes": [{"grade": "pass"}, {"grade": "fail"}]}

        def outcome(*answers):
            return self.asked(lambda judge: judge.outcome(FINISHED, listed), *answers)
        outcome({"unreadable": "cut off"})
        self.assertEqual(outcome({"response": 7})[1], ["outcome"])
        failed, unfounded = {"response": 1, "excerpts": ["Prices rose"]}, {"response": 1, "excerpts": ["Prices fell"]}
        self.assertEqual(outcome(unfounded), (unfounded, ["outcome"]))
        self.assertEqual(outcome(failed), (failed, ["outcome"]))  # a fail without words of an item is asked again
        self.assertEqual(outcome(), (failed, []))

    def test_a_source_answer_is_kept_for_its_item_fact_and_words_and_asked_for_again_only_when_unreadable(self):
        item = {"number": 1, "text": "Stocks fell.", "claims": [], "figures": []}

        def source(*answers, fact="Fact 1.", words=("Stocks fell",), **changed):
            return self.asked(lambda judge: judge.source({**item, **changed}, fact, list(words)), *answers)
        source({"as_in_source": "perhaps"})
        self.assertEqual(source({"as_in_source": False}), ({"as_in_source": False}, ["Fact 1."]))
        self.assertEqual(source(), ({"as_in_source": False}, []))
        self.assertEqual(source({"as_in_source": True}, fact="Fact 2.")[1], ["Fact 2."])
        self.assertEqual(source({"as_in_source": True}, text="Stocks rose.")[1], ["Fact 1."])
        self.assertEqual(source({"as_in_source": True}, words=())[1], ["Fact 1."])
        self.assertEqual(kept.asked_again(self.folder), 1)

    def test_another_judge_other_instructions_or_a_changed_entry_are_asked_anew(self):
        whole = {"facts": [verdict("missing")] * 3}
        self.facts(whole)
        self.assertEqual(len(self.facts(whole, name="another")[1]), 1)
        with unittest.mock.patch.object(judging, "PROMPT_VERSION", "0123"):
            self.assertEqual(len(self.facts(whole, name="another")[1]), 1)
        self.facts(whole)
        self.entry["what"] = "Another draw."
        self.assertEqual(len(self.facts(whole)[1]), 1)


class FinalTestTests(unittest.TestCase):
    """The held-out part run twice, stopped partway, and completed."""

    Runner = scoring_tests.RunnerTests
    write_days, models, score = Runner.write_days, Runner.models, Runner.score
    approve_scoring = Runner.approve_scoring
    failing_models = scoring_tests.ProviderFailureTests.failing_models

    def setUp(self):
        self.Runner.setUp(self)
        self.approve_scoring()
        later = {**self.news, "cutoff": "2026-06-17", "items": [
            {**an_entry(document_id="eia_news:2", quotes=("Minor.",)), "id": "minor"}]}
        self.write_days([self.news], held_out=[self.news, later])
        for part in ("development", "held_out"):
            approve(part, "Karim", folder=self.days)
        (self.days / "frozen.json").write_text(json.dumps({"commit": "c0ffee"}))
        self.passed = self.score()

    def final(self, earlier=None, **changed):
        return self.score("held_out", saved=self.saved(earlier) if earlier else None, **changed)

    def saved(self, folder):
        days = json.loads((self.days / "held_out.json").read_text())["days"]
        return saved_nights(folder, "held_out", days, model_name="fake-model", repo=self.repo, nightly=NIGHTLY_IN_TESTS,
                            fingerprint=reference.current_version(self.days)["fingerprint"],
                            read=checksums(self.archive, self.corpus))

    @staticmethod
    def manifest(result):
        return json.loads((result / "result.json").read_text())

    def recorded(self, result):
        said = io.StringIO()
        with redirect_stdout(said):
            code = publishing_record.main([str(result)], path=self.root / "written.json")
        return code, said.getvalue()

    def spoiled(self, *runs):
        """Models whose writing the provider fails on these (day, kind) runs."""
        failing = self.failing_models(openai.APIConnectionError(request=REQUEST))
        return lambda day, kind, withheld: (failing if (day.isoformat(), kind) in runs else self.models)(
            day, kind, withheld)

    def failing_judge(self, after):
        """A judge the provider fails for good after this many answers."""
        test = self
        test.answers = 0

        class Failing(ScriptedJudge):
            def facts(self, items, entry):
                test.answers += 1
                if test.answers > after:
                    raise PassStopped("the judge's facts call failed 3 times")
                return super().facts(items, entry)
        return Failing()

    def test_a_repeat_saved_with_another_out_is_noticed_and_never_recorded(self):
        first = self.final()
        elsewhere = self.root / "elsewhere"
        shutil.copytree(self.passed, elsewhere / self.passed.name)
        second = self.final(out=elsewhere)
        self.assertEqual(self.manifest(second)["repeat_of"], [first.name])
        self.assertIn("repeat", second.name)
        self.assertIn(f"a repeat of {first.name}, which never counts for publishing", (second / "report.md").read_text())
        code, said = self.recorded(second)
        self.assertEqual(code, 2)
        self.assertIn(f"repeats {first.name}, and only the first final test counts", said)
        self.assertEqual(self.recorded(first)[0], 0)  # a repeat takes nothing from the one that counts
        # Completing a repeat does not make it count.
        self.assertEqual(self.manifest(self.final(second, out=elsewhere))["repeat_of"], [first.name])
        shutil.rmtree(first)  # its files are gone, but not what the checkout wrote down
        self.assertEqual(self.manifest(self.final())["repeat_of"], [first.name])

    def test_the_test_recorded_for_publishing_is_noticed_in_a_checkout_that_never_ran_one(self):
        briefing_ready.TEST.write_text(json.dumps({"result": "held_out-20261230T080000Z"}))
        self.assertEqual(self.manifest(self.final())["repeat_of"], ["held_out-20261230T080000Z"])

    def test_nothing_is_run_when_the_earlier_tests_cannot_be_read(self):
        for path in (self.root / LEDGER, briefing_ready.TEST):
            with self.subTest(path.name), self.assertRaisesRegex(Refused, "cannot be read"):
                path.write_text("{half a fi")
                self.final()
            path.unlink()
        self.assertEqual(list(self.out.glob("held_out-*")), [])

    def test_a_pass_is_written_down_before_anything_of_it_runs_and_one_killed_at_once_can_be_completed(self):
        with unittest.mock.patch("evals.briefing.run.brief_day", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.final()
        [killed] = self.out.glob("held_out-*")
        self.assertEqual(self.manifest(killed)["state"], "in progress")
        self.assertEqual(json.loads((self.root / LEDGER).read_text()), [{"result": killed.name, "repeat_of": []}])
        finished = self.manifest(self.final(killed))
        self.assertEqual((finished["state"], finished["repeat_of"]), ("complete", []))
        self.assertEqual(finished["nights_from"]["nights_made_later"], 4)

    def test_a_pass_the_judge_stopped_is_completed_with_every_verdict_it_gave(self):
        stopped = self.final(judge=self.failing_judge(after=1))
        self.assertEqual(self.manifest(stopped)["stopped"]["when"], "during")
        asked = Answering()

        class Contrary(ScriptedJudge):  # it would say otherwise of what was already judged
            def facts(self, items, entry):
                asked.asked.append(entry["id"])
                return super().facts(items, entry)

            def items(self, items):
                asked.asked.append("items")
                return super().items(items)
        finished = self.final(stopped, judge=Contrary(wrong={"Fact 1.": "Stocks"}))
        day = json.loads((finished / "days/2026-06-16/archive/day.json").read_text())
        self.assertEqual([each["verdict"] for each in day["entries"][0]["facts"]], ["covered", "missing"])
        self.assertEqual(asked.asked.count("storage-draw"), 1)  # the production run's, which was never answered
        manifest = self.manifest(finished)
        self.assertEqual((manifest["state"], manifest["repeat_of"]), ("complete", []))
        self.assertEqual({key: manifest["nights_from"][key] for key in briefing_ready.COMPLETED},
                         {"nights_made_again": 0, "nights_made_later": 2, "answers_asked_again": 0})
        code, said = self.recorded(finished)
        self.assertEqual(code, 0, said)
        record = json.loads((self.root / "written.json").read_text())
        self.assertEqual(record["nights_from"], {"results": [stopped.name], "commits": ["c0ffee"],
                                                 "nights_made_again": 0, "nights_made_later": 2, "answers_asked_again": 0})
        self.assertNotIn("2026-06-1", (self.root / "written.json").read_text())  # no held-out day is named
        self.assertIn(f"completed with --from ({stopped.name})", (finished / "report.md").read_text())

    def test_a_pass_that_ended_with_unreadable_verdicts_is_completed_by_asking_for_those_alone(self):
        class Halting(ScriptedJudge):
            def facts(self, items, entry):
                read = {"verdict": "covered", "items": [1], "excerpts": ["80 billion"]}
                return {"facts": [read, {}][:len(entry["facts"])]}
        first = self.final(judge=Halting())
        self.assertEqual(self.recorded(first)[0], 0)
        with unittest.mock.patch("evals.briefing.run.brief_day") as made:
            finished = self.final(first)
        made.assert_not_called()
        self.assertEqual(self.manifest(finished)["nights_from"]["answers_asked_again"], 2)
        day = json.loads((finished / "days/2026-06-16/archive/day.json").read_text())
        self.assertEqual([each["verdict"] for each in day["entries"][0]["facts"]], ["covered", "missing"])

    def test_only_one_pass_completes_another_and_a_new_pass_is_a_repeat_even_of_one_that_stopped(self):
        stopped = self.final(judge=self.failing_judge(after=1))
        self.assertEqual(self.manifest(self.final())["repeat_of"], [stopped.name])
        again = self.final(stopped, judge=self.failing_judge(after=1))
        self.assertEqual(self.manifest(again)["repeat_of"], [])
        self.assertEqual(self.manifest(self.final(stopped))["repeat_of"], [again.name])  # it asks for the same ones twice
        finished = self.manifest(self.final(again))
        self.assertEqual((finished["repeat_of"], finished["nights_from"]["results"]), ([], [stopped.name, again.name]))

    def test_a_completing_pass_that_stops_early_leaves_every_night_to_the_next_one(self):
        first = self.final(models_for=self.spoiled(("2026-06-16", "archive")))
        self.assertEqual(self.manifest(first)["state"], "complete")
        self.assertEqual(self.saved(first).runs, {("2026-06-16", "production"), ("2026-06-17", "archive"),
                                                  ("2026-06-17", "production")})
        stopped = self.final(first, judge=self.failing_judge(after=0))
        self.assertEqual(self.manifest(stopped)["runs"]["scored"], 0)
        with unittest.mock.patch("evals.briefing.run.brief_day") as made:
            finished = self.manifest(self.final(stopped))
        made.assert_not_called()  # the lost night was made in `stopped`, and the others are the first pass's
        self.assertEqual((finished["state"], finished["nights_from"]["nights_made_again"],
                          finished["nights_from"]["nights_made_later"]), ("complete", 1, 0))

    def test_it_is_completed_only_by_the_same_code_on_the_same_lists(self):
        stopped = self.final(judge=self.failing_judge(after=1))
        self.repo.at = "0ther"  # a commit that changed nothing the test rests on
        self.assertEqual(self.manifest(self.final(stopped))["nights_from"]["commits"], ["c0ffee"])
        self.repo.since = {"c0ffee": ["evals/briefing/scoring.py"]}
        with self.assertRaisesRegex(Refused, f"{stopped.name} ran at c0ffee, and since .*evals/briefing/scoring.py"):
            self.final(stopped)
        self.repo.since = {}
        self.write_days([self.news], held_out=[self.news])
        with self.assertRaisesRegex(Refused, f"{stopped.name} was scored on lists of the fingerprint"):
            self.final(stopped)

    def test_a_readable_miss_stands_though_its_night_had_a_failed_rerank(self):
        first = self.final(models_for=lambda *args: replace(self.models(*args), pick=lambda *asked: '{"picks": []}'))
        self.assertEqual(self.manifest(first)["state"], "complete")
        for night in first.glob("days/*/*/night.json"):
            night.write_text(json.dumps(json.loads(night.read_text()) | {
                "reranking": {"searches": 3, "failed": 1, "errors": ["503"]}}))
        with unittest.mock.patch("evals.briefing.run.brief_day") as made:
            finished = self.final(first)  # with models that would tell the story
        made.assert_not_called()
        for result in (first, finished):
            own = json.loads((result / "scores.json").read_text())["runs"]["archive"]["recall"]["own"]
            self.assertEqual((own["hit"], own["of"]), (0, 2))

    def test_a_story_the_provider_lost_in_a_night_nobody_judged_is_found_by_judging_it(self):
        stopped = self.final(models_for=self.spoiled(("2026-06-16", "archive")))
        (stopped / "days/2026-06-16/archive/day.json").unlink()  # killed before it was graded
        self.assertEqual(len(self.saved(stopped).runs), 4)
        judged = self.final(stopped)
        self.assertEqual(len(self.saved(judged).runs), 3)
        self.assertEqual(self.manifest(self.final(judged))["nights_from"]["nights_made_again"], 1)

    def test_the_dry_run_says_whether_the_pass_would_count(self):
        def said(earlier=None):
            return counting(FinalTests(self.repo, self.out), self.saved(earlier) if earlier else None)
        self.assertIn("It is the final test, which counts once", said())
        stopped = self.final(judge=self.failing_judge(after=1))
        with self.assertRaisesRegex(Refused, f"counts once, and this would repeat {stopped.name}; to complete the one"):
            said()
        self.assertEqual(said(stopped), f"It completes the final test begun in {stopped.name}, and counts.")


class ChangedVersionTests(unittest.TestCase):
    """The judge's reported version, over a paid pass and the one that completes it."""

    Paid = scoring_tests.PaidPassTests
    write_days, score_paid, cohere = Paid.write_days, Paid.score_paid, Paid.cohere

    def setUp(self):
        self.Paid.setUp(self)

    def provider(self, *reported):
        """OpenAI's judge, whose replies report these versions in turn, the last one from then on."""
        versions, answered = list(reported), scoring_tests.FakeProvider()

        def reply(request):
            body = json.loads(request.content)
            answered.reported = versions.pop(0) if len(versions) > 1 else versions[0]
            answered.answers = ['{"facts": [{"verdict": "covered", "items": [1], "excerpts": ["80 billion"]}, '
                                '{"verdict": "missing"}]}'
                                if '"entry"' in json.dumps(body["input"]).replace("\\", "") else
                                '{"items": [{"item": 1, "repeats": null}]}']
            return answered(request)
        answered.transport = lambda: scoring_tests.httpx.MockTransport(reply)
        return answered

    def test_answers_of_another_version_are_not_kept_and_their_night_is_not_made_again(self):
        first = self.score_paid(transport=self.provider("luna-1", "luna-1", "luna-2").transport())
        stopped = json.loads((first / "result.json").read_text())["stopped"]
        self.assertEqual((stopped["run"], stopped["when"], stopped["changed"]), ("production", "after", "judge"))
        self.asked.clear()
        judge = self.provider("luna-1")
        finished = self.score_paid(earlier=first, transport=judge.transport())
        self.assertEqual((self.asked, len(judge.sent)), ([], 2))  # the production run's two calls alone
        self.assertEqual(json.loads((finished / "result.json").read_text())["state"], "complete")
        # The version that gave the kept answers must give the rest too.
        other = json.loads((self.score_paid(earlier=first, transport=self.provider("luna-2").transport())
                            / "result.json").read_text())
        self.assertIn("its replies reported luna-1, then luna-2", other["stopped"]["why"])

    def test_a_version_that_changed_in_a_run_the_judge_then_failed_is_noticed_as_well(self):
        judge = self.provider("luna-1", "luna-1", "luna-2")
        answering, failed = judge.transport().handler, scoring_tests.httpx.Response(400, json={"error": {}})
        first = self.score_paid(transport=scoring_tests.httpx.MockTransport(
            lambda request: answering(request) if len(judge.sent) < 3 else failed))
        stopped = json.loads((first / "result.json").read_text())["stopped"]
        self.assertEqual((stopped["when"], stopped["changed"]), ("during", "judge"))
        self.assertIsNone(kept.saved_answers(first / "days/2026-06-16/production"))
        self.assertIsNotNone(kept.saved_answers(first / "days/2026-06-16/archive"))


if __name__ == "__main__":
    unittest.main()
