"""The briefing's $0.10 cap (scripts/briefing/money.py) on every night: reached at each stage, a night killed at each
stage and run again, reuse of what a night already paid for, and an unreadable record.

Picking and writing are fake models; research is a fake Research Assistant that returns a saved run citing the
picked document and, when asked to, meters its calls as the real metered clients would (reserve, then settle). None of
the fakes report a cost, so their steps cost what they planned, the most.
"""

from concurrent.futures.process import BrokenProcessPool
from dataclasses import replace
from datetime import date
import inspect
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

import cohere
import httpx
import openai

from scripts import gateway
from scripts.briefing import checking, money, night, nightly, picking, writing
from scripts.daily.explanations import metered_client
from scripts.daily.spend import CapReached
from scripts.retrieval.rerank import RERANK_MODEL, usd_per_search
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun
from tests import test_briefing_night
from tests.test_briefing_night import DAY, Checker, Model, document, items, listing, picks, repair


class Killed(BaseException):
    """The process being stopped in the middle of a call: no except Exception runs, as with a real kill."""


def cited_run(question, options, statement="Storage fell by 80 Bcf."):
    """A saved run whose one claim quotes the document the question names (picks() asks "What happened to ID?")."""
    snapshot = int(question.removeprefix("What happened to snapshot-").rstrip("?"))
    source = {"title": "Article", "date": "2026-12-13", "snapshot_id": snapshot, "locator": "paragraph 1",
              "url": f"https://example.org/{snapshot}"}
    claim = {"statement": statement, "citations": [{"ref": f"P{snapshot}.1", "quote": "fell by 80 Bcf"}]}
    return SavedRun(run_id=str(uuid4()), question=question, actual_answer=f"{statement} [P{snapshot}.1]",
                    outcome="cited_answer", cited={"claims": [claim], "gap": None, "sources": {f"P{snapshot}.1": source}},
                    tool_calls=[{"name": "finish_answer", "args": {"claims": [{"statement": statement}]}}],
                    as_of=options["as_of"], cutoff=options["filters"].published_through)


class Researcher:
    """A fake Research Assistant. `metered` is [(reserved, settled), ...] per answer: what its calls reserve from the
    night's spend and what they turn out to cost. `kill` stops the process during the answer."""

    def __init__(self, spend=None, metered=(), kill=False, statement="Storage fell by 80 Bcf."):
        self.spend, self.metered, self.kill, self.statement, self.asked = spend, metered, kill, statement, []

    def __call__(self, question, **options):
        self.asked.append(question)
        for reserved, settled in self.metered:
            self.spend.reserve("gpt-6-luna", reserved)
            self.spend.settle("gpt-6-luna", reserved, settled)
        if self.kill:
            raise Killed()
        return cited_run(question, options, self.statement)


class Killing(Model):
    def __call__(self, instructions, text):
        super().__call__(instructions, text)
        raise Killed()


FIVE = [f"snapshot-{n}" for n in range(41, 46)]


def five_documents():
    """Five new documents; only the first two are in the archive, so the others are from a publisher whose opening
    the labels do not read."""
    return listing(document(41, "eia_news", "Gas notice 41"), document(42, "ofgem", "Gas notice 42"),
                   *(document(n, "ofgem", f"Gas notice {n}") for n in range(43, 46)))


def five_items(count):
    return items(*((f"pick-{n}", [("Storage fell by 80 Bcf.", [f"claim-{n}-1"])]) for n in range(1, count + 1)))


class MoneyTest(unittest.TestCase):
    setUp = test_briefing_night.NightTest.setUp  # the archive, store and offline index of the night tests

    def run_night(self, pick, write, researcher, listed=None, index=None, withheld=frozenset, check=None, fix=None):
        self.listed = listed or listing()
        self.pick, self.write, self.researcher = pick, write, researcher
        self.check, self.repair = check or Checker(), fix or Model()
        self.spend = money.NightSpend(self.store, self.listed["day"])
        researcher.spend = researcher.spend or self.spend
        models = night.Models("fake", pick, write, researcher, self.check, self.repair)
        return night.make_briefing(self.listed, archive=self.archive, store=self.store, models=models, day=DAY,
                                   index=index or self.index, spend=self.spend, withheld=withheld)

    def record(self):
        return json.loads((self.store / "spend" / f"{self.listed['day']}.json").read_text())

    def draft(self):
        return json.loads((self.store / "drafts" / f"{self.listed['version']}.json").read_text())

    def total(self):
        return money.NightSpend(self.store, self.listed["day"]).spent()

    def normal(self, researcher=None, **kwargs):
        return self.run_night(Model(picks(["snapshot-41"])), Model(five_items(1)), researcher or Researcher(), **kwargs)

    # The record

    def test_each_paid_step_is_on_record_at_its_most_before_it_starts(self):
        seen = []

        def look(*_):
            seen.append([(step["stage"], step["cost"]) for step in self.record()["steps"]])

        class Looking(Model):
            def __call__(self, instructions, text):
                look()
                return super().__call__(instructions, text)

        class LookingResearcher(Researcher):
            def __call__(self, question, **options):
                look()
                return super().__call__(question, **options)

        detail = self.run_night(Looking(picks(["snapshot-41"])), Looking(five_items(1)), LookingResearcher())
        self.assertEqual(detail["state"], "drafted")
        self.assertEqual(seen, [[("picking", None)],
                                [("picking", seen[1][0][1]), ("research", None)],
                                [("picking", seen[1][0][1]), ("research", money.QUESTION_MOST), ("writing", None)]])
        steps = self.record()["steps"]
        self.assertTrue(all(step["most"] > 0 and step["cost"] == step["most"] for step in steps))  # nothing metered
        self.assertAlmostEqual(self.record()["dollars"], sum(step["most"] for step in steps))
        self.assertEqual(detail["spend"]["dollars"], round(self.total(), 6))
        self.assertEqual(self.draft()["spend"]["record"], f"spend/{self.listed['day']}.json")

    def test_the_plan_for_a_question_counts_the_fifth_search(self):
        # One request per search, its unit never reported, five searches: the dearest of 21 replayed investigations
        # reserved at most $0.0247 at its peak, inside the plan, and two questions still fit research's share.
        self.assertEqual(money.QUESTION_MOST, 0.030)
        self.assertGreaterEqual(money.QUESTION_MOST, 0.0247)
        self.assertEqual(int(money.SHARES["research"] // money.QUESTION_MOST), 2)

    def test_a_metered_step_costs_what_its_calls_settled_at(self):
        self.normal(Researcher(metered=[(0.004, 0.003), (0.002, 0.0015)]))
        research = [step for step in self.record()["steps"] if step["stage"] == "research"]
        self.assertEqual([step["cost"] for step in research], [0.0045])

    def test_a_call_that_could_pass_its_steps_plan_is_refused(self):
        detail = self.normal(Researcher(metered=[(0.02, 0.02), (0.011, 0.011)]))
        [found] = self.draft()["research"]
        self.assertEqual(found["outcome"], "capped")
        self.assertIn("CapReached", found["error"])
        self.assertEqual((detail["state"], self.draft()["capped_in"]), ("capped", "research"))
        self.assertIn("the money ran out during research for pick-1", detail["problems"][0])
        self.assertIn("cap stopped the night in research", detail["problems"][-1])
        [step] = [step for step in self.record()["steps"] if step["stage"] == "research"]
        self.assertEqual(step["cost"], 0.02)  # the refused call was never sent
        self.assertLessEqual(self.total(), money.CAP)

    def test_a_night_whose_research_all_failed_fails_and_one_that_lost_a_question_still_drafts(self):
        waits = self.enterContext(patch.object(money, "sleep"))

        class Outage(Researcher):
            def __call__(self, question, **options):
                if len(self.asked) >= self.answers:
                    for reserved, _ in self.metered:
                        self.spend.reserve("gpt-6-luna", reserved)
                    raise lost()
                return super().__call__(question, **options)
        two = picks(["snapshot-41"], ["snapshot-42"])
        down, half = Outage(metered=[(0.005, 0.005)]), Outage()
        down.answers, half.answers = 0, 1
        with self.assertRaises(night.BriefingFailed) as raised:
            self.run_night(Model(two), Model(five_items(1)), down, listed=five_documents())
        self.assertEqual(raised.exception.stage, "research")
        for pick in ("pick-1", "pick-2"):
            self.assertIn(f"research for {pick} failed: APIConnectionError", str(raised.exception))
        self.assertEqual((self.draft()["state"], self.draft()["failed_in"]), ("failed", "research"))
        self.assertEqual((self.write.calls, waits.call_count), ([], 2))  # three tries of the first, one of the second
        down.spend = None  # the next run's own
        with self.assertRaises(night.BriefingFailed) as raised:  # run again, the outage goes on until the money is gone
            self.run_night(Model(two), Model(five_items(1)), down, listed=five_documents())
        self.assertIn("research for pick-1 failed", str(raised.exception))
        self.assertIn("could pass the briefing's $0.1 cap", str(raised.exception))
        # Capped, as money alone is in the way.
        self.assertEqual(self.run_night(Model(two), Model(five_items(1)), down, listed=five_documents())["state"], "capped")
        detail = self.run_night(Model(two), Model(five_items(1)), half,
                                listed={**five_documents(), "version": "daily-half", "day": "2026-12-01"})
        self.assertEqual((detail["state"], len(detail["problems"])), ("drafted", 1))

    def test_a_paid_call_outside_a_step_is_refused(self):
        with self.assertRaises(CapReached):
            money.NightSpend(self.store, "v").reserve("gpt-6-luna", 0.001)

    # The cap reached at each stage

    def test_the_cap_reached_in_picking_ends_the_night_before_any_call(self):
        self.prefill([{"stage": "picking", "for": "picking", "key": "earlier", "most": 0.0079, "cost": None}])
        detail = self.normal()
        self.assertEqual((detail["state"], self.draft()["capped_in"]), ("capped", "picking"))
        self.assertEqual((self.pick.calls, self.researcher.asked, self.write.calls), ([], [], []))
        self.assertIn("cap stopped the night in picking", detail["problems"][0])
        self.assertLessEqual(self.total(), money.CAP)

    def test_questions_the_research_share_no_longer_fits_are_skipped_and_writing_is_still_paid(self):
        detail = self.run_night(Model(picks(*([each] for each in FIVE))), Model(five_items(2)), Researcher(),
                                listed=five_documents())
        fits = int(money.SHARES["research"] // money.QUESTION_MOST)
        self.assertEqual(fits, 2)
        self.assertEqual(len(self.researcher.asked), fits)
        skipped = self.draft()["picking"]["skipped_for_money"]
        self.assertEqual([each["pick"] for each in skipped], ["pick-3", "pick-4", "pick-5"])
        self.assertEqual(skipped[0]["question"], "What happened to snapshot-43?")
        self.assertIn("could pass the briefing's $0.1 cap", skipped[0]["reason"])
        self.assertEqual((detail["state"], detail["skipped_for_money"], detail["items"]), ("drafted", 3, 2))
        spent = self.record()
        self.assertLessEqual(sum(s["cost"] for s in spent["steps"] if s["stage"] == "research"), money.SHARES["research"])
        # Checking spends only from its own share, which nothing before it touched.
        self.assertLessEqual(self.total() - self.spend.spent("checking"), money.CAP - money.SHARES["checking"])
        self.assertGreater(self.spend.spent("checking"), 0)
        self.assertLessEqual(self.spend.spent("checking"), money.SHARES["checking"])

    def test_cheap_answers_leave_room_for_more_questions(self):
        self.run_night(Model(picks(*([each] for each in FIVE))), Model(five_items(5)),
                       Researcher(metered=[(0.01, 0.007)]), listed=five_documents())
        self.assertEqual(len(self.researcher.asked), 5)
        self.assertEqual(self.draft()["picking"]["skipped_for_money"], [])

    def test_the_cap_reached_in_writing_leaves_no_draft(self):
        long = "Storage fell by 80 Bcf. " * 6000  # a writing input whose most is more than writing's share
        detail = self.normal(Researcher(statement=long))
        self.assertEqual((detail["state"], self.draft()["capped_in"], detail["items"]), ("capped", "writing", 0))
        self.assertEqual(self.write.calls, [])
        self.assertEqual([step["stage"] for step in self.record()["steps"]], ["picking", "research"])
        self.assertLessEqual(self.total(), money.CAP)

    # A night killed at each stage and run again

    def test_a_night_killed_at_each_stage_and_run_again_never_passes_the_cap(self):
        for n, stage in enumerate(("picking", "research", "writing", "checking")):
            with self.subTest(stage):
                listed = listing(version=f"daily-killed-in-{stage}", day=date(2026, 12, 1 + n))
                pick = Killing(picks(["snapshot-41"])) if stage == "picking" else Model(picks(["snapshot-41"]))
                write = Killing(five_items(1)) if stage == "writing" else Model(five_items(1))
                check = Killing("{}") if stage == "checking" else None
                with self.assertRaises(Killed):
                    self.run_night(pick, write, Researcher(kill=stage == "research"), listed=listed, check=check)
                killed = self.record()["steps"][-1]
                self.assertEqual((killed["stage"], killed["cost"]), (stage, None))  # counted at its most
                before = self.total()

                detail = self.run_night(Model(picks(["snapshot-41"])), Model(five_items(1)), Researcher(), listed=listed)
                self.assertEqual(detail["state"], "drafted")
                # What ended before the kill is reused, not bought again; the killed step is paid for again.
                self.assertEqual(len(self.pick.calls), 1 if stage == "picking" else 0)
                self.assertEqual(len(self.researcher.asked), 0 if stage in ("writing", "checking") else 1)
                self.assertEqual(len(self.write.calls), 0 if stage == "checking" else 1)
                self.assertEqual(len(self.check.calls), 1)
                self.assertGreater(self.total(), before)
                self.assertLessEqual(self.total(), money.CAP)

    def test_a_night_killed_in_research_again_and_again_skips_the_question_once_it_cannot_fit(self):
        listed = listing(version="daily-killed-often", day=date(2026, 12, 5))
        totals = []
        for _ in range(5):
            try:
                detail = self.run_night(Model(picks(["snapshot-41"])), Model(five_items(1)), Researcher(kill=True),
                                        listed=listed)
            except Killed:
                detail = None
            totals.append(self.total())
            self.assertLessEqual(self.total(), money.CAP)
        self.assertEqual((detail["state"], self.draft()["capped_in"]), ("capped", "research"))  # it could not be paid for
        self.assertEqual(len(self.draft()["picking"]["skipped_for_money"]), 1)
        self.assertLessEqual(sum(s["most"] for s in self.record()["steps"] if s["stage"] == "research"),
                             money.SHARES["research"])
        self.assertEqual(totals[-1], totals[-2])  # nothing more is spent once nothing fits

    def test_a_night_killed_in_its_own_process_is_counted_when_run_again(self):
        listed = listing(version="daily-killed-process", day=date(2026, 12, 6))
        nightly.save(self.store, listed)
        self.listed = listed
        options = {"make_models": killing_models, "store": self.store, "archive": self.archive, "index": self.index,
                   "day": DAY, "withheld": frozenset}
        with self.assertRaisesRegex(BrokenProcessPool, "out of memory"):
            night.in_own_process(listed, **options)  # the child exits in the middle of its research
        killed = self.record()["steps"][-1]
        self.assertEqual((killed["stage"], killed["cost"]), ("research", None))
        detail = night.in_own_process(listed, **options)
        self.assertEqual(detail["state"], "drafted")
        self.assertEqual([step["stage"] for step in self.record()["steps"]], ["picking", "research", "research", "writing", "checking"])
        self.assertAlmostEqual(detail["spend"]["by_stage"]["research"], round(2 * money.QUESTION_MOST, 6))
        self.assertLessEqual(self.total(), money.CAP)

    def test_a_night_that_does_not_end_is_stopped_and_what_it_started_counts_at_its_most(self):
        """The site answers no question while the run goes on, and a run past its four hours loses its index too."""
        listed = listing(version="daily-stuck-process", day=date(2026, 12, 7))
        nightly.save(self.store, listed)
        self.listed = listed
        with patch.object(night, "NIGHT_SECONDS", 2), self.assertRaisesRegex(BrokenProcessPool, "past its time"):
            night.in_own_process(listed, make_models=stuck_models, store=self.store, archive=self.archive,
                                 index=self.index, day=DAY, withheld=frozenset)
        stopped = self.record()["steps"][-1]
        self.assertEqual((stopped["stage"], stopped["cost"]), ("research", None))

    @unittest.skipUnless(Path("/proc/self/oom_score_adj").exists(), "Linux only")
    def test_a_server_out_of_memory_would_stop_the_briefing_and_not_the_run(self):
        listed = listing(version="daily-first-to-go", day=date(2026, 12, 8))
        nightly.save(self.store, listed)
        own = Path("/proc/self/oom_score_adj").read_text()
        night.in_own_process(listed, make_models=telling_models, store=self.store, archive=self.archive,
                             index=self.index, day=DAY, withheld=frozenset)
        self.assertEqual((Path(self.index.archive).parent / "oom-score").read_text().strip(), "1000")
        self.assertEqual(Path("/proc/self/oom_score_adj").read_text(), own)

    # Reuse

    def test_a_night_run_again_reuses_everything_it_paid_for(self):
        self.normal()
        first, spent = self.draft(), self.total()
        self.normal()
        self.assertEqual((self.pick.calls, self.researcher.asked, self.write.calls, self.check.calls), ([], [], [], []))
        self.assertEqual(self.total(), spent)
        again = self.draft()
        self.assertEqual(again["items"], first["items"])
        self.assertTrue(again["research"][0]["reused"])
        self.assertEqual(again["research"][0]["run_id"], first["research"][0]["run_id"])

    def test_research_with_changed_inputs_is_paid_for_again(self):
        cheap = [(0.01, 0.005)]
        self.normal(Researcher(metered=cheap))
        changed = listing()
        changed["cutoff"] = "2026-12-15T03:30:00+00:00"
        for listed, index in ((listing(), replace(self.index, name="another")), (changed, None)):
            with self.subTest(index=index and index.name, cutoff=listed["cutoff"]):
                self.run_night(Model(picks(["snapshot-41"])), Model(five_items(1)), Researcher(metered=cheap),
                               listed=listed, index=index)
                self.assertEqual(len(self.researcher.asked), 1)
        self.assertLessEqual(self.total(), money.CAP)

    def test_research_is_not_reused_once_a_publisher_is_switched_off(self):
        self.normal()
        self.run_night(Model(picks(["snapshot-41"])), Model(five_items(1)), Researcher(),
                       withheld=lambda: frozenset({"ofgem"}))
        self.assertEqual(len(self.researcher.asked), 1)

    def test_an_answer_that_cannot_be_read_is_paid_for_but_not_reused(self):
        for n, stage in enumerate(("picking", "writing")):
            with self.subTest(stage):
                listed = listing(version=f"daily-unreadable-{stage}", day=date(2026, 12, 7 + n))
                bad = Model("Sorry, I cannot help with that.")
                with self.assertRaises(night.BriefingFailed):
                    self.run_night(bad if stage == "picking" else Model(picks(["snapshot-41"])),
                                   bad if stage == "writing" else Model(five_items(1)), Researcher(), listed=listed)
                detail = self.run_night(Model(picks(["snapshot-41"])), Model(five_items(1)), Researcher(),
                                        listed=listed)
                self.assertEqual(detail["state"], "drafted")
                asked = self.pick if stage == "picking" else self.write
                self.assertEqual(len(asked.calls), 1)  # asked again, not given the unreadable answer back
                self.assertLessEqual(self.total(), money.CAP)

    # An unreadable record, the other caps and the cap itself

    def test_an_unreadable_record_counts_as_the_whole_cap_and_is_kept(self):
        path = self.store / "spend" / f"{DAY}.json"
        path.parent.mkdir(parents=True)
        path.write_text('{"steps": [{"stage": "picking", "most"')  # cut short by a kill
        detail = self.normal()
        self.assertEqual(detail["state"], "capped")
        self.assertEqual((self.pick.calls, self.researcher.asked, self.write.calls), ([], [], []))
        self.assertIn("cannot be read", detail["problems"][0])
        self.assertIsNone(detail["spend"]["dollars"])
        self.assertEqual(path.read_text(), '{"steps": [{"stage": "picking", "most"')

    def test_the_night_writes_only_its_own_record_and_no_other_cap(self):
        self.normal()
        root = self.archive.parent
        self.assertEqual(sorted(p.name for p in (self.store / "spend").iterdir()), [f"{self.listed['day']}.json"])
        self.assertEqual([p for p in root.rglob("*") if p.suffix == ".jsonl" or "spend" in p.name and p != self.store / "spend"],
                         [])
        self.assertFalse((root / "daily-runs").exists() or (root / "explanation-spend").exists())

    def test_the_cap_cannot_be_raised_by_a_setting_an_argument_or_a_record(self):
        self.assertEqual(money.CAP, 0.10)
        self.assertEqual(list(inspect.signature(money.NightSpend).parameters), ["store", "night"])
        self.assertNotIn("cap", inspect.signature(night.make_briefing).parameters)
        source = Path(money.__file__).read_text()
        self.assertNotIn("os.environ", source)
        self.assertNotIn("getenv", source)
        with self.assertRaises(TypeError):
            money.SHARES["research"] = 1.0
        self.prefill([{"stage": "research", "for": "pick-1", "key": "earlier", "most": 0.05, "cost": 0.05}], cap=5.0)
        with patch.dict(os.environ, {"BRIEFING_CAP_USD": "10", "RAG_BRIEFING_CAP": "10"}):
            self.run_night(Model(picks(*([each] for each in FIVE))), Model(five_items(5)), Researcher(),
                           listed=five_documents())
        self.assertEqual(len(self.researcher.asked), 0)  # $0.010 left of research's share fits no question
        self.assertEqual(self.record()["cap"], 0.10)
        self.assertLessEqual(self.total(), money.CAP)

    def prefill(self, steps, cap=money.CAP, night=None):
        """A record an earlier run of the night left."""
        night = night or DAY.isoformat()
        path = self.store / "spend" / f"{night}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"format": money.FORMAT, "night": night, "cap": cap, "steps": steps}))


REQUEST = httpx.Request("POST", "https://example.org")


def lost():
    return openai.APIConnectionError(request=REQUEST)


def refused(status):
    kinds = {400: openai.BadRequestError, 429: openai.RateLimitError, 503: openai.InternalServerError}
    return kinds[status]("no", response=httpx.Response(status, request=REQUEST), body=None)


class Failing:
    """A fake model that raises each of `errors` in turn, then answers as `model` does."""

    def __init__(self, model, *errors):
        self.model, self.errors, self.tries = model, list(errors), 0

    def __call__(self, *args, **options):
        self.tries += 1
        if self.errors:
            raise self.errors.pop(0)
        return self.model(*args, **options)


class TriedAgainTest(unittest.TestCase):
    """A call the provider fails is tried again (money.NightSpend.tried), each try paid for as a step of its own."""
    setUp = MoneyTest.setUp
    run_night, draft, record, prefill = MoneyTest.run_night, MoneyTest.draft, MoneyTest.record, MoneyTest.prefill

    def paying(self, stage="writing", most_tokens=4000):
        """(the waits before each new try, `ask(call)`: that call made as a paid call of the stage)."""
        waits = self.enterContext(patch.object(money, "sleep"))
        self.spend = money.NightSpend(self.store, DAY.isoformat())

        def ask(call, text="the input"):
            return self.spend.paid_call(stage, call, model="gpt-6-luna", max_output_tokens=most_tokens,
                                        usable=json.loads)("Do this.", text)
        return waits, ask

    def waited(self, waits):
        return [call.args[0] for call in waits.call_args_list]

    def test_a_call_the_provider_fails_is_tried_again_and_every_try_is_paid_for(self):
        for errors in ([lost()], [openai.APITimeoutError(REQUEST), refused(429)], [refused(503)]):
            with self.subTest(errors=errors):
                shutil.rmtree(self.store, ignore_errors=True)
                waits, ask = self.paying()
                self.assertEqual(ask(Failing(Model("{}"), *errors)), "{}")
                self.assertEqual(self.waited(waits), [5, 30][:len(errors)])
                steps = self.spend.steps
                self.assertEqual(len(steps), len(errors) + 1)
                self.assertEqual({step["cost"] for step in steps}, {steps[0]["most"]})  # a failed one keeps its most
                self.assertEqual(["bought" in step for step in steps], [False] * len(errors) + [True])

    def test_a_call_that_keeps_failing_ends_with_the_providers_error_and_later_calls_get_one_try(self):
        waits, ask = self.paying()
        down = Failing(None, *(lost() for _ in range(5)))
        with self.assertRaises(openai.APIConnectionError):
            ask(down)
        self.assertEqual((down.tries, self.waited(waits)), (3, [5, 30]))
        with self.assertRaises(openai.APIConnectionError):
            ask(down, "another input")
        self.assertEqual((down.tries, self.waited(waits)), (4, [5, 30]))

    def test_a_try_the_share_cannot_hold_is_not_made_and_the_providers_error_stands(self):
        waits, ask = self.paying("picking", most_tokens=10_000)  # over half of picking's share for one call
        down = Failing(None, lost(), lost())
        with self.assertRaises(openai.APIConnectionError):
            ask(down)
        self.assertEqual((down.tries, self.waited(waits), len(self.spend.steps)), (1, [], 1))

    def test_a_refusal_by_the_cap_and_any_error_of_our_own_are_never_tried_again(self):
        waits, ask = self.paying("checking")
        capped = lost()
        capped.__cause__ = CapReached("the step's plan could be passed")
        for error in (capped, refused(400), ValueError("not JSON"), CapReached("no room")):
            with self.subTest(error=error):
                call = Failing(None, error)
                with self.assertRaises(type(error)):
                    ask(call)
                self.assertEqual((call.tries, self.waited(waits)), (1, []))
        self.assertEqual(ask(Failing(Model("{}"), lost())), "{}")  # nor does one count as an outage

    def test_a_night_that_loses_a_connection_in_every_stage_still_drafts(self):
        waits = self.enterContext(patch.object(money, "sleep"))
        pick, write = Failing(Model(picks(["snapshot-41"])), lost()), Failing(Model(five_items(1)), lost())
        researcher = Researcher(metered=[(0.01, 0.005)])
        asked = Failing(researcher, lost())
        asked.spend = None
        check = Failing(Checker(**{"80 Bcf.": "the claim says by 80 Bcf"}), lost())
        fix = Failing(Model(repair("Storage fell by 80 Bcf in the week.")), lost())
        researcher.spend = self.spend = money.NightSpend(self.store, DAY.isoformat())
        self.listed = listing()
        detail = night.make_briefing(self.listed, archive=self.archive, store=self.store, day=DAY, index=self.index,
                                     spend=self.spend, models=night.Models("fake", pick, write, asked, check, fix))
        self.assertEqual((detail["state"], detail["items"], detail["problems"]), ("drafted", 1, []))
        self.assertEqual(self.waited(waits), [5] * 5)
        self.assertEqual([step["stage"] for step in self.record()["steps"]],
                         ["picking"] * 2 + ["research"] * 2 + ["writing"] * 2 + ["checking"] * 5)
        self.assertLessEqual(self.spend.spent(), money.CAP)

    def test_an_outage_costs_a_night_the_tries_of_one_call_and_one_of_each_later_one(self):
        waits = self.enterContext(patch.object(money, "sleep"))
        check = Failing(None, *(lost() for _ in range(9)))
        with self.assertRaises(night.BriefingFailed) as failed:
            self.run_night(Model(picks(["snapshot-41"], ["snapshot-42"])), Model(five_items(2)), Researcher(),
                           listed=five_documents(), check=check)
        self.assertEqual((check.tries, self.waited(waits)), (4, [5, 30]))
        self.assertIn("APIConnectionError", str(failed.exception))


class MeteredClientTest(unittest.TestCase):
    """The night's model calls through the metered client real models use (explanations.metered_client), answered by
    a mock transport: each step's plan must cover what the client reserves for the request it sends."""
    setUp = MoneyTest.setUp
    record, draft = MoneyTest.record, MoneyTest.draft

    def client(self, spend, fakes):
        """A metered client whose provider answers each call with the fake model for its instructions."""
        def reply(request):
            body = json.loads(request.content)
            self.sent.append((body["instructions"], len(request.content)))
            answer = fakes[body["instructions"]](body["instructions"], body["input"])
            usage = {"input_tokens": 500, "output_tokens": 100, "total_tokens": 600,
                     "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}
            message = {"type": "message", "id": "m", "role": "assistant", "status": "completed",
                       "content": [{"type": "output_text", "text": answer, "annotations": []}]}
            return httpx.Response(200, json={"id": "r", "object": "response", "created_at": 0, "model": body["model"],
                                             "status": "completed", "output": [message], "parallel_tool_calls": False,
                                             "tool_choice": "auto", "tools": [], "usage": usage})
        self.enterContext(patch.dict(os.environ, {"OPENAI_API_KEY": "offline"}))
        return metered_client(spend, transport=httpx.MockTransport(reply))

    def test_every_call_the_night_makes_is_sent_through_the_metered_client(self):
        self.sent = []
        # Quotes, dashes, a pound sign and an accent: the request escapes them, so its body grows past the text.
        self.listed = listing(document(41, "eia_news", 'Gas "storage" fell \u2014 \u201cby far\u201d, \u00a3 and caf\u00e9'),
                              document(42, "ofgem", "Price cap rises in January"))
        spend = money.NightSpend(self.store, self.listed["day"])
        fakes = {picking.INSTRUCTIONS: Model(picks(["snapshot-41"])),
                 writing.INSTRUCTIONS: Model(five_items(1)),
                 checking.CHECK_INSTRUCTIONS: Checker(**{"80 Bcf.": "the claim says by 80 Bcf"}),
                 checking.REPAIR_INSTRUCTIONS: Model(repair("Storage fell by 80 Bcf in the week."))}
        client = self.client(spend, fakes)

        def call(max_output_tokens):
            return lambda instructions, text: client.responses.create(
                model="gpt-6-luna", instructions=instructions, input=text, max_output_tokens=max_output_tokens
            ).output_text

        models = night.Models("gpt-6-luna", call(picking.MAX_OUTPUT_TOKENS), call(writing.MAX_OUTPUT_TOKENS),
                              Researcher(spend), call(checking.CHECK_MAX_OUTPUT_TOKENS),
                              call(checking.REPAIR_MAX_OUTPUT_TOKENS))
        detail = night.make_briefing(self.listed, archive=self.archive, store=self.store, models=models, day=DAY,
                                     index=self.index, spend=spend)
        self.assertEqual(detail["state"], "drafted", detail["problems"])
        self.assertEqual([instructions for instructions, _ in self.sent],
                         [picking.INSTRUCTIONS, writing.INSTRUCTIONS, checking.CHECK_INSTRUCTIONS,
                          checking.REPAIR_INSTRUCTIONS, checking.CHECK_INSTRUCTIONS])
        paid = [step for step in self.record()["steps"] if step["stage"] != "research"]
        for step in paid:  # metered at what the provider reported, within the plan
            self.assertEqual(set(step["metered"]), {"gpt-6-luna"})
            self.assertLessEqual(step["cost"], step["most"])
        self.assertLessEqual(spend.spent(), money.CAP)


    def test_a_call_the_meter_refuses_ends_the_night_capped_not_failed(self):
        """The OpenAI client wraps the meter's CapReached in APIConnectionError; the night still reads it as capped."""
        self.sent = []
        self.listed = listing(document(41, "eia_news", "Gas storage fell"))
        spend = money.NightSpend(self.store, self.listed["day"])
        client = self.client(spend, {picking.INSTRUCTIONS: Model(picks(["snapshot-41"]))})
        pick = lambda instructions, text: client.responses.create(
            model="gpt-6-luna", instructions=instructions, input=text, max_output_tokens=picking.MAX_OUTPUT_TOKENS
        ).output_text
        models = night.Models("gpt-6-luna", pick, None, Researcher(spend), None, None)
        with patch.object(money, "ENVELOPE_BYTES", -10_000):  # a plan smaller than the request, so the meter refuses
            detail = night.make_briefing(self.listed, archive=self.archive, store=self.store, models=models, day=DAY,
                                         index=self.index, spend=spend)
        self.assertEqual(detail["state"], "capped")
        self.assertEqual(self.sent, [])


class BriefingRerankerTest(unittest.TestCase):
    """The briefing's reranker: Cohere's real client over a mock transport, one request per search."""

    def setUp(self):
        self.store = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.store)
        self.spend = money.NightSpend(self.store, "2026-12-14")
        self.requests = []

    def client(self, status, **billed):
        meta = {"meta": {"billed_units": billed}} if billed else {}

        def reply(request):
            self.requests.append(request)
            if status != 200:
                return httpx.Response(status, json={"message": "unavailable"})
            return httpx.Response(200, json={"id": "r", "results": [{"index": 1, "relevance_score": 0.9},
                                                                     {"index": 0, "relevance_score": 0.1}], **meta})
        return cohere.ClientV2(api_key="offline", httpx_client=httpx.Client(transport=httpx.MockTransport(reply)))

    def search(self, status, **billed):
        rerank = money.briefing_reranker(self.spend, client=self.client(status, **billed))
        with self.spend.step("research", "k", money.QUESTION_MOST, "pick-1") as step:
            ranked = rerank("storage", {"a": "Storage fell.", "b": "Storage fell by 80 Bcf."}, top_n=2)
        return ranked, step

    def test_a_search_sends_one_request_and_reserves_one_unit(self):
        ranked, step = self.search(200)
        self.assertEqual(ranked, (["b", "a"], None))
        self.assertEqual(len(self.requests), 1)
        self.assertAlmostEqual(step["metered"][RERANK_MODEL], usd_per_search())  # no units reported: it stands

    def test_only_a_real_count_of_billed_units_replaces_the_reservation(self):
        """A search that was sent was billed, so a count under one is not what it cost."""
        for billed, units in (({"search_units": 0}, 1), ({"search_units": 0.4}, 1), ({"search_units": -2}, 1),
                              ({"input_tokens": 0}, 1), ({"search_units": 1}, 1), ({"search_units": 2}, 2)):
            with self.subTest(billed):
                (ranked, _), step = self.search(200, **billed)
                self.assertEqual(ranked, ["b", "a"])
                self.assertAlmostEqual(step["metered"][RERANK_MODEL], units * usd_per_search())

    def test_a_search_billed_by_the_token_costs_its_tokens_on_the_nights_record_and_the_runs(self):
        with gateway.metering([]) as run:
            _, step = self.search(200, input_tokens=12_000)
        self.assertAlmostEqual(step["metered"][RERANK_MODEL], 0.0006)
        self.assertEqual([(call["kind"], call["cost_usd"]) for call in run], [("rerank", 0.0006)])

    def test_a_search_whose_tokens_would_cost_more_than_its_reservation_keeps_it(self):
        """Such a count cannot be right (forty of the longest passages come to 22,000), and a step never passes its plan."""
        _, step = self.search(200, input_tokens=9_000_000)
        self.assertAlmostEqual(step["metered"][RERANK_MODEL], usd_per_search())

    def questions(self, **billed):
        """How many questions research's share pays for, each with five searches and $0.0075 of model calls."""
        spend = money.NightSpend(self.store, f"2026-12-{15 + len(billed)}")
        rerank, asked = money.briefing_reranker(spend, client=self.client(200, **billed)), 0
        while spend.why_not("research", money.QUESTION_MOST) is None:
            with spend.step("research", f"k{asked}", money.QUESTION_MOST, f"pick-{asked}"):
                spend.reserve("gpt-6-luna", 0.0075)
                for _ in range(5):
                    rerank("storage", {"a": "Storage fell.", "b": "Storage fell by 80 Bcf."}, top_n=2)
            asked += 1
        self.assertLessEqual(spend.spent("research"), money.SHARES["research"])
        return asked

    def test_reported_tokens_leave_room_for_a_third_question(self):
        self.assertEqual((self.questions(), self.questions(input_tokens=12_000)), (2, 3))

    def replies(self, *statuses):
        """A client answering each request with the next of `statuses` (an exception is raised), and then with 200."""
        def reply(request):
            self.requests.append(request)
            status = statuses[len(self.requests) - 1] if len(self.requests) <= len(statuses) else 200
            if isinstance(status, Exception):
                raise status
            return httpx.Response(status, json={"id": "r", "results": [
                {"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.1}],
                "meta": {"billed_units": {"input_tokens": 12_000}}} if status == 200 else {"message": "unavailable"})
        return cohere.ClientV2(api_key="offline", httpx_client=httpx.Client(transport=httpx.MockTransport(reply)))

    def searches(self, *statuses, times=1, most=money.QUESTION_MOST):
        """What `times` searches of one question ranked, against these replies, with the step and the waits."""
        self.requests.clear()
        rerank = money.briefing_reranker(self.spend, client=self.replies(*statuses))
        with patch.object(money, "sleep") as slept, \
                self.spend.step("research", f"k{len(self.spend.steps)}", most, "pick-1") as step:
            ranked = [rerank(f"storage {n}", {"a": "Storage fell.", "b": "Storage fell by 80 Bcf."}, top_n=2)[0]
                      for n in range(times)]
        return ranked, step, [each.args[0] for each in slept.call_args_list]

    def test_a_rerank_cohere_failed_is_sent_once_more_and_each_request_is_paid_for(self):
        for failure in (httpx.ReadTimeout("The read operation timed out"), httpx.ConnectError("lost"), 503, 500):
            with self.subTest(failure):
                self.spend = money.NightSpend(Path(tempfile.mkdtemp(dir=self.store)), "2026-12-14")
                ranked, step, waits = self.searches(failure)
                self.assertEqual((ranked, len(self.requests), waits), ([["b", "a"]], 2, [money.WAITS[0]]))
                self.assertEqual(self.requests[0].content, self.requests[1].content)
                self.assertAlmostEqual(step["metered"][RERANK_MODEL], usd_per_search() + 0.0006)

    def test_a_rerank_that_fails_twice_keeps_its_candidates_in_their_order_and_the_night_retries_no_other(self):
        ranked, step, waits = self.searches(503, 503, 503, 200, 503, times=4)
        # Two tries, then one each: the site's own reranker would have sent three for the first alone.
        self.assertEqual(ranked, [["a", "b"], ["a", "b"], ["b", "a"], ["a", "b"]])
        self.assertEqual((len(self.requests), waits), (5, [money.WAITS[0]]))
        self.assertAlmostEqual(step["metered"][RERANK_MODEL], 4 * usd_per_search() + 0.0006)

    def test_a_rerank_cohere_did_not_fail_is_not_sent_again(self):
        for status in (400, 422, 429):
            with self.subTest(status):
                ranked, _, waits = self.searches(status)
                self.assertEqual((ranked, len(self.requests), waits), ([["a", "b"]], 1, []))

    def test_a_second_try_the_plan_cannot_hold_costs_the_search_its_ranking_and_not_the_night(self):
        ranked, step, _ = self.searches(503, most=1.5 * usd_per_search())
        self.assertEqual((ranked, len(self.requests)), ([["a", "b"]], 1))
        self.assertAlmostEqual(step["metered"][RERANK_MODEL], usd_per_search())
        with self.assertRaises(CapReached):  # a first try that does not fit still stops the question
            self.searches(most=0.5 * usd_per_search())

    def test_a_price_setting_that_cannot_be_read_stops_the_search_unsent(self):
        with patch.dict("os.environ", {"RAG_RERANK_USD_PER_SEARCH": "free"}), \
                self.assertRaisesRegex(ValueError, "RAG_RERANK_USD_PER_SEARCH"):
            self.searches()
        self.assertEqual(self.requests, [])

    def test_a_question_whose_every_rerank_is_sent_twice_fits_its_plan_beside_the_dearest_models(self):
        """The dearest saved investigation reserved $0.0247 at its peak, its reranks at one unit each (QUESTION_MOST)."""
        rerank = money.briefing_reranker(self.spend, client=self.replies(*[503, 200] * 5))
        with patch.object(money, "sleep"), \
                self.spend.step("research", "k", money.QUESTION_MOST, "pick-1") as step:
            self.spend.reserve("gpt-6-luna", 0.0247 - 5 * usd_per_search())
            ranked = [rerank("storage", {"a": "Storage fell.", "b": "Storage fell by 80 Bcf."}, top_n=2)[0]
                      for _ in range(5)]
        self.assertEqual((ranked, len(self.requests)), ([["b", "a"]] * 5, 10))
        self.assertLessEqual(sum(step["metered"].values()), money.QUESTION_MOST)

    def test_five_searches_with_no_units_fit_one_questions_plan(self):
        rerank = money.briefing_reranker(self.spend, client=self.client(200))
        with self.spend.step("research", "k", money.QUESTION_MOST, "pick-1") as step:
            self.spend.reserve("gpt-6-luna", money.QUESTION_MOST - 5 * usd_per_search())
            for _ in range(5):
                rerank("storage", {"a": "Storage fell.", "b": "Storage fell by 80 Bcf."}, top_n=2)
        self.assertLessEqual(sum(step["metered"].values()), money.QUESTION_MOST + money.MARGIN)

def stuck_models(index, withheld, spend):
    """Made in the night's own process: its research never ends."""
    return night.Models("fake", Model(picks(["snapshot-41"])), Model(five_items(1)),
                        lambda question, **options: time.sleep(600), Checker(), Model())


def telling_models(index, withheld, spend):
    """Made in the night's own process: it leaves how readily the kernel would stop that process."""
    (Path(index.archive).parent / "oom-score").write_text(Path("/proc/self/oom_score_adj").read_text())
    return night.Models("fake", Model(picks(["snapshot-41"])), Model(five_items(1)),
                        lambda question, **options: cited_run(question, options), Checker(), Model())


def killing_models(index, withheld, spend):
    """Made in the night's own process: its research exits the process the first time, as a kill would."""
    marker = Path(index.archive).parent / "killed-once"

    def ask(question, **options):
        if not marker.exists():
            marker.touch()
            os._exit(9)
        return cited_run(question, options)

    return night.Models("fake", Model(picks(["snapshot-41"])), Model(five_items(1)), ask, Checker(), Model())


if __name__ == "__main__":
    unittest.main()
