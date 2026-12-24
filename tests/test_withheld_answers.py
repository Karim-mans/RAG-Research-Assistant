"""What visitors and other sites' assistants can open while a data series is off, through the API and the MCP server:
no saved, streamed, shared or example answer that was given text of EIA's reports, and no search or reading of it."""

import copy
from dataclasses import replace
from functools import partial
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from langchain.agents import create_agent
from langchain.agents.structured_output import ToolStrategy
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from mcp import Client
from pydantic import Field

from api.answer import NEVER_PUBLIC, may_show
from api.events import EventStore
from api.limits import utc_today
from api.mcp import archive_reading, archive_search, mcp_server, publisher_list
from api.progress import StopWhenTakenOff
from api.store import RunStore
from scripts.deploy.bundle import served_index
from scripts.monitoring import ModelCalls, ModelUsage
from scripts.rag_assistant.graph import pipeline
from scripts.rag_assistant.investigator_agent.utils.objects import Diagnosis
from scripts.rag_assistant.investigator_agent.utils.tools import TOOLS
from scripts.retrieval import refs
from scripts.retrieval.keyword import keyword_index_path
from scripts.sources.permissions import DECISIONS, TakenOff, WithheldText, switch
from scripts.sources.publishers import PUBLISHERS
from scripts.sources.registry import REGISTRY, public_publishers
from tests.offline_search import PretendReranker
from tests.test_api import ApiCase, FakeAssistant, in_scope, read_events, refusal_run
from tests.test_reader import archive_with_a_table
from tests.test_withheld_text import EIA, OFGEM, PRICE, VALUE, OfflineCase

NOT_AVAILABLE = "not available"
PUBLIC = public_publishers()
# Publishers the site showed once and no longer does (docs/aws.md, "Taking a publisher off the site").
TAKEN_OFF = frozenset()


def shown_run(run_id, *passages, cites=None, **fields):
    """A run whose model was shown these (ref, publisher, text) passages, and which cites one of them."""
    ref, _, text = next(p for p in passages if cites is None or p[0] == cites)
    return in_scope(replace(
        refusal_run(), run_id=run_id, question="What drives generation costs?", outcome="cited_answer",
        actual_answer=f"{text} [{ref}]", searches={}, model_contexts={"call-1": {"ordered_evidence": []},
                                                                     "call-2": {"ordered_evidence": [p[0] for p in passages]}},
        cited={"claims": [{"statement": text, "citations": [{"ref": ref, "quote": text}]}], "gap": None,
               "sources": {ref: {"title": "A report", "date": "2026-02-01", "snapshot_id": 1, "locator": "page 1",
                                 "url": "https://example.org/report"}}},
        context=[f"[{r}] {json.dumps({'text': body, 'source_id': source, 'title': 'A report'})}" for r, source, body in passages],
        tool_calls=[{"name": "finish_answer", "args": {}}], **fields))


EIA_PASSAGE, OFGEM_PASSAGE = ("P1.1", "eia_news", PRICE), ("P3.1", "ofgem", OFGEM)


def citing_eia(run_id="run-eia", **fields):
    return shown_run(run_id, EIA_PASSAGE, **fields)


def shown_but_not_cited(run_id="run-shown", **fields):
    return shown_run(run_id, EIA_PASSAGE, OFGEM_PASSAGE, cites="P3.1", **fields)


def without_eia(run_id="run-ofgem", **fields):
    return shown_run(run_id, OFGEM_PASSAGE, **fields)


class MayShowTests(unittest.TestCase):
    def test_only_a_run_whose_record_shows_it_was_given_none_of_the_text_may_be_shown(self):
        for run in (citing_eia(), shown_but_not_cited(), replace(without_eia(), model_contexts=None),
                    replace(without_eia(), context=[]), shown_run("no-publisher", ("P3.1", None, OFGEM)),
                    replace(refusal_run(), model_contexts={"call-1": {"ordered_evidence": ["P1.1"]}})):
            self.assertFalse(may_show(run, EIA), run.run_id)
            self.assertTrue(may_show(run, frozenset()), run.run_id)
        self.assertTrue(may_show(without_eia(), EIA))
        self.assertTrue(may_show(replace(refusal_run(), model_contexts={}), EIA))

    def test_a_retry_may_be_shown_only_if_its_investigator_could_not_read_the_text_either(self):
        self.assertFalse(may_show(without_eia(retry_hint="Look at gas costs."), EIA))
        self.assertTrue(may_show(without_eia(retry_hint="Look at gas costs.", withheld=sorted(EIA)), EIA))


    def test_a_run_given_text_of_a_publisher_the_index_no_longer_serves_may_not_be_shown(self):
        without_ofgem = PUBLIC - {"ofgem"}
        for run in (without_eia(), shown_but_not_cited(), shown_run("other-cited", EIA_PASSAGE, OFGEM_PASSAGE)):
            self.assertFalse(may_show(run, frozenset(), without_ofgem), run.run_id)
            self.assertTrue(may_show(run, frozenset(), without_ofgem | {"ofgem"}), run.run_id)
            self.assertTrue(may_show(run, frozenset(), None), run.run_id)  # the full index, on a developer's machine
        self.assertTrue(may_show(citing_eia(), frozenset(), without_ofgem))
        self.assertTrue(may_show(replace(refusal_run(), model_contexts={}), frozenset(), without_ofgem))

    def test_once_a_publisher_is_no_longer_public_a_retry_is_shown_only_if_its_investigator_could_not_read_it(self):
        retry = citing_eia(retry_hint="Look at the cap.")
        self.assertTrue(may_show(retry, frozenset(), PUBLIC))
        self.assertFalse(may_show(retry, frozenset(), PUBLIC - {"ofgem"}))
        # A run records which publishers it could read, so a retry made since the change is shown.
        since = replace(retry, publishers=sorted(PUBLIC - {"ofgem"}))
        self.assertTrue(may_show(since, frozenset(), PUBLIC - {"ofgem"}))
        self.assertFalse(may_show(since, frozenset(), PUBLIC - {"ofgem", "ons"}))

    def test_once_a_publisher_is_no_longer_public_a_run_given_a_passage_that_names_none_may_not_be_shown(self):
        unnamed = shown_run("no-publisher", ("P1.1", None, PRICE))
        self.assertTrue(may_show(unnamed, frozenset(), PUBLIC))
        self.assertFalse(may_show(unnamed, frozenset(), PUBLIC - {"ofgem"}))

    def test_once_a_publisher_is_no_longer_public_a_run_that_lacks_a_passage_it_was_given_may_not_be_shown(self):
        for run in (replace(citing_eia(), context=[]), replace(citing_eia(), model_contexts=None)):
            self.assertTrue(may_show(run, frozenset(), PUBLIC))
            self.assertFalse(may_show(run, frozenset(), PUBLIC - {"ofgem"}))

    def test_every_publisher_that_is_not_public_is_recorded_as_never_public_or_as_taken_off(self):
        unrecorded = set(PUBLISHERS) - PUBLIC - NEVER_PUBLIC - TAKEN_OFF
        self.assertEqual(unrecorded, set(), (
            "Not public, and not recorded as either kind. If the site has never shown it, add it to NEVER_PUBLIC in "
            "api/answer.py: until then every older retried answer is hidden, as if it might rest on it. If the site "
            "showed it once, add it to TAKEN_OFF in this file and never to NEVER_PUBLIC, which would show old answers "
            "that rest on it."))
        self.assertEqual(NEVER_PUBLIC & TAKEN_OFF, set())

    def test_an_older_retry_is_shown_while_no_publisher_has_been_taken_off(self):
        retry = citing_eia(retry_hint="Look at the cap.")
        self.assertIsNone(retry.publishers)  # saved before runs recorded them
        self.assertEqual(may_show(retry, frozenset(), PUBLIC), not TAKEN_OFF)


class SwitchableApi(ApiCase):
    """An API that reads the switch from a folder of its own."""

    def setUp(self):
        super().setUp()
        self.settings = self.public()
        self.root = self.settings["bundle_root"]

    def switch(self, off=True, series="BREPUUS"):
        switch(self.root, [series], off=off)

    def answered(self, *runs, **settings):
        self.assistant = FakeAssistant(*runs)
        client = self.client(self.assistant, **self.settings, **settings)
        ids = []
        for _ in runs:
            ids.append(self.ask(client))
            self.stream(client, ids[-1])  # to its end, so the test's folder is not removed under a run
        return client, ids


class AnswerTests(SwitchableApi):
    def pages(self, ask_id, ref):
        return [f"/api/runs/{ask_id}", f"/api/runs/{ask_id}/events", f"/api/answers/{ask_id}",
                f"/api/runs/{ask_id}/citations/{ref}"]

    def test_a_saved_answer_given_the_text_is_hidden_cited_or_not_and_the_others_stay(self):
        client, (cited, shown, other) = self.answered(citing_eia(), shown_but_not_cited(), without_eia())
        addresses = [*self.pages(cited, "P1.1"), *self.pages(shown, "P3.1"), *self.pages(other, "P3.1"), "/api/answers"]
        before = {address: client.get(address) for address in addresses}
        self.assertEqual({reply.status_code for reply in before.values()}, {200})
        self.assertIn(VALUE, before[f"/api/answers/{cited}"].text)
        self.switch()
        for address in (*self.pages(cited, "P1.1")[:3], *self.pages(shown, "P3.1")[:3]):
            reply = client.get(address)
            self.assertEqual((reply.status_code, reply.json()["status"]), (404, "not_shown"), address)
            self.assertIn("not shown at present", reply.json()["message"])
        self.assertFalse([address for address in addresses if VALUE in client.get(address).text])
        for address in self.pages(other, "P3.1"):
            self.assertEqual(client.get(address).text, before[address].text)
        self.assertEqual([a["id"] for a in client.get("/api/answers").json()["answers"]], [other])
        self.switch(off=False)
        self.assertEqual({address: client.get(address).text for address in addresses},
                         {address: reply.text for address, reply in before.items()})

    def test_answers_given_text_of_a_publisher_that_is_no_longer_public_are_hidden_after_the_deploy(self):
        _, (eia, both, ofgem) = self.answered(citing_eia(), shown_but_not_cited(), without_eia())
        data = json.loads(REGISTRY.read_text())
        next(source for source in data["sources"] if source["id"] == "ofgem")["public_index"] = False
        registry = self.root / "sources.json"
        registry.write_text(json.dumps(data))
        with patch("api.app.served_index", partial(served_index, registry=registry)):
            client = self.client(FakeAssistant(), **self.settings, example_answer=ofgem)
        for address in (*self.pages(both, "P3.1")[:3], *self.pages(ofgem, "P3.1")[:3], "/api/example"):
            reply = client.get(address)
            self.assertEqual((reply.status_code, reply.json()["status"]), (404, "not_shown"), address)
        self.assertEqual([a["id"] for a in client.get("/api/answers").json()["answers"]], [eia])

    def test_an_unreadable_decision_hides_them_too(self):
        client, (cited,) = self.answered(citing_eia())
        (self.root / DECISIONS).write_text("{")
        self.assertEqual(client.get(f"/api/answers/{cited}").json()["status"], "not_shown")

    def test_it_holds_after_a_restart(self):
        _, (cited,) = self.answered(citing_eia())
        self.switch()
        self.assertEqual(self.client(FakeAssistant(), **self.settings).get(f"/api/runs/{cited}").status_code, 404)

    def test_a_clarifying_question_is_answered_while_a_series_is_off_unless_its_run_was_given_the_text(self):
        asking = replace(refusal_run(), outcome="needs_detail", detail_kind="place", model_contexts={}, cited=None)
        given = replace(citing_eia(), outcome="needs_detail", detail_kind="place", cited=None)
        client, (plain, hidden) = self.answered(replace(asking, run_id="run-plain"), given)
        self.switch()
        reply = client.post(f"/api/runs/{hidden}/reply", json={"reply": "The UK"})
        self.assertEqual((reply.status_code, reply.json()["status"]), (404, "not_shown"))
        self.assertEqual(len(self.assistant.calls), 2)
        self.assistant.runs.append(without_eia())
        self.assertEqual(client.post(f"/api/runs/{plain}/reply", json={"reply": "The UK"}).status_code, 202)
        self.assertEqual(self.stream(client, plain)[-1][1]["status"], "finished")

    def test_an_unknown_id_is_still_unknown(self):
        client, _ = self.answered(citing_eia())
        self.switch()
        self.assertEqual(client.get("/api/answers/nothing").json()["status"], "not_found")

    def test_the_example_answer_is_hidden_too(self):
        _, (cited,) = self.answered(citing_eia())
        client = self.client(FakeAssistant(), **self.settings, example_answer=cited)
        self.assertIn(VALUE, client.get("/api/example").text)
        self.switch()
        reply = client.get("/api/example")
        self.assertEqual((reply.status_code, reply.json()["status"]), (404, "not_shown"))

    def test_a_run_saved_just_after_the_switch_is_not_streamed(self):
        def answer(question, **options):
            self.assertEqual(options["withheld"](), frozenset())
            self.switch()
            self.assertEqual(options["withheld"](), EIA)  # the running process sees it
            return citing_eia()
        client = self.client(answer, **self.settings)
        events = client.get(f"/api/runs/{self.ask(client)}/events")
        self.assertNotIn(VALUE, events.text)
        self.assertNotIn("event: answer", events.text)

    def test_an_answer_being_streamed_at_the_switch_ends_before_its_next_claim(self):
        run = citing_eia()
        claims = [{**run.cited["claims"][0], "statement": f"{n}: {PRICE}"} for n in (1, 2)]
        client, (ask_id,) = self.answered(replace(run, cited={**run.cited, "claims": claims}))
        looks = []

        def shown(run, withheld, served):  # off once two lookups, the answer and its first claim have passed
            looks.append(withheld)
            return len(looks) <= 4
        with patch("api.app.may_show", shown):
            events = read_events(client.get(f"/api/runs/{ask_id}/events").text)
        self.assertEqual([name for name, _ in events], ["answer", "claim", "end"])
        self.assertEqual(events[-1][1]["status"], "failed")

    def test_a_run_stopped_by_the_switch_says_why_and_is_not_counted(self):
        def stopped(question, **options):
            raise TakenOff("Text from eia_news is not available.")
        client = self.client(stopped, **self.settings)
        with patch("api.app.logger"):
            ask_id = self.ask(client)
            self.stream(client, ask_id)
            reply = client.get(f"/api/runs/{ask_id}").json()
        self.assertEqual(reply["status"], "failed")
        self.assertIn("taken off this site", reply["message"])
        self.assertIn("not counted", reply["message"])

    def test_the_assistant_page_is_told_what_is_unavailable_only_while_it_is(self):
        client, _ = self.answered(without_eia())
        self.assertEqual(client.get("/api/notice").json(), {"message": None})
        self.switch()
        self.assertIn("EIA's reports are not available", client.get("/api/notice").json()["message"])


class FakeInvestigator(FakeMessagesListChatModel):
    """A scripted model for the real investigator agent, which records every prompt it is sent."""

    prompts: list = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, *args, **kwargs):
        self.prompts.append(str(messages))
        return super()._generate(messages, *args, **kwargs)


def call(name, **args):
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"call-{name}", "type": "tool_call"}])


DIAGNOSIS = call("Diagnosis", stage="retrieval", evidence="The cap was not searched.", retry_hint="Search Ofgem.")


class FeedbackTests(SwitchableApi):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"RAG_LIVE_RUN_DIR": self.enterContext(TemporaryDirectory())}))
        self.diagnose = self.enterContext(patch("scripts.rag_assistant.investigator_agent.agent.investigate"))
        self.diagnose.return_value = Diagnosis(stage="retrieval", evidence="Not searched.", retry_hint="Search Ofgem.")

    def give(self, client, ask_id):
        return client.post(f"/api/runs/{ask_id}/feedback", json={"reason": "It missed the cap."})

    def events(self, client, ask_id):
        reply = self.give(client, ask_id)
        self.assertEqual(reply.status_code, 202, reply.text)
        self.address = f"/api/feedback/{reply.json()['id']}/events"
        return client.get(self.address).text

    def test_a_hidden_answer_takes_no_feedback(self):
        client, (ask_id,) = self.answered(citing_eia())
        self.switch()
        self.assertEqual(self.give(client, ask_id).json()["status"], "not_shown")
        self.diagnose.assert_not_called()

    def test_while_a_series_is_off_the_investigator_and_the_retry_may_not_read_the_text_and_their_answer_is_shown(self):
        retry = without_eia("run-retry", withheld=sorted(EIA))
        client, (ask_id,) = self.answered(without_eia())
        self.switch()
        self.assistant.runs.append(retry)
        events = read_events(self.events(client, ask_id))
        self.assertEqual(events[-1], ("end", {"status": "finished", "outcome": "retried"}))
        index = self.diagnose.call_args.kwargs["index"]
        self.assertEqual(index.withheld, EIA)
        self.assertTrue(index.publishers.isdisjoint(EIA))
        self.assertEqual(self.assistant.calls[1][1]["withheld"](), EIA)

    def test_a_retry_given_the_text_is_not_streamed_after_the_switch_nor_is_one_with_a_hint_from_before_it(self):
        for n, retry in enumerate((citing_eia("retry-0"), without_eia("retry-1"))):
            client, (ask_id,) = self.answered(without_eia(f"first-{n}"))
            self.assistant.runs.append(retry)
            self.assertIn("event: answer", self.events(client, ask_id))
            self.switch()
            events = read_events(client.get(self.address).text)
            self.assertEqual([name for name, _ in events], ["end"])
            self.assertIn("not shown", events[0][1]["message"])
            self.switch(off=False)

    def test_feedback_stopped_by_the_switch_says_why(self):
        client, (ask_id,) = self.answered(without_eia())
        self.diagnose.side_effect = TakenOff("Text from eia_news is not available.")
        with patch("api.app.logger"):
            events = read_events(self.events(client, ask_id))
        self.assertEqual(events[-1][1]["status"], "failed")
        self.assertIn("taken off this site", events[-1][1]["message"])

    def test_a_switch_during_the_investigation_stops_the_retry_and_keeps_the_first_answer(self):
        client, (ask_id,) = self.answered(without_eia())

        def investigate(*args, **options):
            self.switch()
            return Diagnosis(stage="retrieval", evidence="Not searched.", retry_hint=f"Look for {VALUE}.")

        self.diagnose.side_effect = investigate
        retries = []
        self.assistant.runs.append(None)

        def retry(question, **options):
            retries.append(question)
            options["withheld"]()  # as run_question does before any model call
        with patch.object(FakeAssistant, "__call__", lambda _, question, **options: retry(question, **options)), \
                patch("scripts.rag_assistant.graph.logger"):
            text = self.events(client, ask_id)
        self.assertNotIn(VALUE, text)
        self.assertEqual(read_events(text)[-1][1], {"status": "finished", "outcome": "retry_failed"})


class PricedInvestigator(FakeInvestigator):
    """The scripted model under the answer model's name, so its calls have a price; past its script it fails."""

    @property
    def _identifying_params(self):
        return {"model": "gpt-6-luna"}

    def _generate(self, messages, *args, **kwargs):
        if len(self.prompts) == len(self.responses):
            raise ConnectionError("The provider is down.")
        return super()._generate(messages, *args, **kwargs)


def priced(message):
    """A reply that reports 1,000,000 tokens in and 200,000 out: $0.20 at gpt-6-luna's prices."""
    message.usage_metadata = {"input_tokens": 1_000_000, "output_tokens": 200_000, "total_tokens": 1_200_000}
    return message


class FeedbackSpendTests(SwitchableApi):
    """What a piece of feedback costs counts towards the day's spend: the real investigator on a scripted model, and
    the retry's own calls."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"RAG_LIVE_RUN_DIR": self.enterContext(TemporaryDirectory())}))

    def spent_on(self, retry, *replies):
        """The day's spend once one free answer's feedback has ended; `retry` answers or raises the second question."""
        model = PricedInvestigator(responses=[priced(reply) for reply in replies], prompts=[])
        agent = create_agent(model=model, tools=TOOLS, response_format=ToolStrategy(Diagnosis))
        client, (ask_id,) = self.answered(without_eia())
        first = FakeAssistant.__call__
        store = EventStore(self.folder / "events.sqlite3")
        with patch("api.app.investigator", agent), patch("scripts.rag_assistant.graph.logger"), patch("api.app.logger"), \
                patch.object(FakeAssistant, "__call__",
                             lambda fake, question, **options: retry() if options.get("hint")
                             else first(fake, question, **options)):
            reply = client.post(f"/api/runs/{ask_id}/feedback", json={"reason": "It missed the cap."})
            client.get(f"/api/feedback/{reply.json()['id']}/events")
            for _ in range(200):  # the event is written just after the outcome the page waits for
                with sqlite3.connect(store.path) as db:
                    if db.execute("SELECT count(*) FROM feedback").fetchone()[0]:
                        break
                time.sleep(0.01)
        return store.spent(utc_today())

    def paid(self):
        return {"model_call_log": [{"model": "gpt-6-luna", "seconds": 1, "input_tokens": 0, "output_tokens": 0,
                                    "cached_tokens": None, "cost_usd": 0.5}],
                "service_call_log": [{"kind": "rerank", "model": "rerank", "cost_usd": 0.25, "cost_source": "estimate"}]}

    def test_the_investigators_calls_and_the_retrys_count_each_once(self):
        look = call("browse_catalog", publisher="ofgem")
        retry = replace(without_eia("run-retry"), **self.paid())
        self.assertAlmostEqual(self.spent_on(lambda: retry, look, copy.deepcopy(DIAGNOSIS)), 0.2 + 0.2 + 0.75)

    def test_a_retry_that_fails_counts_what_it_spent(self):
        def fails():
            error = RuntimeError("timed out")
            error.usage = ModelUsage(calls=self.paid()["model_call_log"], service_calls=self.paid()["service_call_log"])
            raise error

        self.assertAlmostEqual(self.spent_on(fails, copy.deepcopy(DIAGNOSIS)), 0.2 + 0.75)

    def test_an_investigation_that_fails_counts_what_it_spent(self):
        spent = self.spent_on(lambda: self.fail("no retry"), call("browse_catalog", publisher="ofgem"))
        self.assertAlmostEqual(spent, 0.2)


class InvestigatorTests(OfflineCase):
    """The real investigator agent and its lookups, on a scripted model."""

    def setUp(self):
        super().setUp()
        self.store = RunStore(Path(self.enterContext(TemporaryDirectory())) / "runs.sqlite3")
        self.store.start("ask", "What drives generation costs?")
        self.store.finish("ask", without_eia())

    def investigate(self, *replies, index=None, withheld=frozenset):
        self.model = FakeInvestigator(responses=list(replies), prompts=[])
        agent = create_agent(model=self.model, tools=TOOLS, response_format=ToolStrategy(Diagnosis))
        agent = agent.with_config(callbacks=[ModelCalls([])])  # as the API counts its calls
        reading = WithheldText(withheld, steady=True)
        graph = pipeline(Mock(), agent, (index or self.index).without(reading.publishers), runs=self.store, limits={},
                         ask=Mock(return_value=without_eia("run-retry")))
        return graph.invoke({"run_id": "run-ofgem", "reason": "It missed the cap."},
                            {"callbacks": [StopWhenTakenOff(reading)]})

    def test_its_lookups_find_only_the_other_publishers_and_say_what_is_not_available(self):
        lookups = [call("search_archive", query="electricity generation costs"),
                   call("search_archive", query="electricity generation", publisher="eia_news"),
                   call("browse_catalog", publisher="eia_steo"), call("inspect_chunk", ref="P1.1", run_id="run-ofgem")]
        self.investigate(*lookups, DIAGNOSIS, withheld=lambda: EIA)
        prompts = "".join(self.model.prompts)
        self.assertEqual(len(self.model.prompts), 5)
        self.assertNotIn(VALUE, prompts)
        self.assertIn("ofgem", prompts)
        self.assertIn(NOT_AVAILABLE, prompts)

    def test_a_switch_while_it_works_stops_it_before_its_next_model_call(self):
        search = call("search_archive", query="electricity generation costs")
        with self.assertRaises(TakenOff):
            self.investigate(search, DIAGNOSIS, withheld=lambda: EIA if getattr(self, "model", None) and self.model.prompts else frozenset())
        self.assertEqual(len(self.model.prompts), 1)
        self.assertNotIn(VALUE, "".join(self.model.prompts))

    def test_with_every_series_on_its_lookups_are_as_they_were(self):
        self.investigate(call("search_archive", query="electricity generation costs"), DIAGNOSIS)
        prompts = "".join(self.model.prompts)
        self.assertIn(VALUE, prompts)
        self.assertNotIn(NOT_AVAILABLE, prompts)


class McpTests(OfflineCase, unittest.IsolatedAsyncioTestCase):
    """The MCP tools on the tiny index, and reading by ref on a small archive, with a switch that can change."""

    def setUp(self):
        super().setUp()
        self.off = frozenset()
        self.archive, self.records = archive_with_a_table(Path(self.enterContext(TemporaryDirectory())))

    async def call(self, tool, **arguments):
        reading = replace(self.index, archive=self.archive, keywords=keyword_index_path(self.archive))
        self.reranker = PretendReranker()
        server = mcp_server(
            archive_search(self.index, self.collection, reranker=self.reranker, withheld=lambda: self.off),
            lambda: publisher_list(self.index, withheld=lambda: self.off),
            read=archive_reading(reading, withheld=lambda: self.off))
        async with Client(server) as client:
            result = await client.call_tool(tool, arguments)
        self.assertFalse(result.is_error)
        return result.structured_content

    async def test_a_search_gives_the_other_publishers_passages_and_says_what_is_missing(self):
        before = await self.call("search_archive", query="electricity generation")
        self.assertIn(VALUE, str(before))
        self.off = EIA
        found = await self.call("search_archive", query="electricity generation")
        self.assertNotIn(VALUE, str(found) + str(self.reranker.calls))
        self.assertIn("ofgem", {p["source_id"] for p in found["passages"]})
        self.assertIn(NOT_AVAILABLE, " ".join(found["notes"]))
        empty = await self.call("search_archive", query="electricity generation", source_id="eia_steo")
        self.assertEqual((empty["passages"], self.reranker.calls), ([], []))
        self.assertIn("eia_steo is not available", " ".join(empty["notes"]))
        self.off = frozenset()
        self.assertEqual(await self.call("search_archive", query="electricity generation"), before)

    async def test_the_publisher_list_leaves_them_out_and_says_so(self):
        before = await self.call("list_publishers")
        self.assertEqual(before["notes"], [])
        self.off = EIA
        listed = await self.call("list_publishers")
        self.assertEqual({p["source_id"] for p in before["publishers"]} - {p["source_id"] for p in listed["publishers"]}, EIA)
        self.assertIn(NOT_AVAILABLE, listed["notes"][0])

    async def test_a_ref_kept_from_before_the_switch_can_no_longer_be_read(self):
        ref = refs.passage_ref(next(r.id for r in self.records if "Paragraph 1" in r.text))
        before = await self.call("read_around_passage", ref=ref)
        self.assertIn("Paragraph 2", str(before))
        self.off = EIA
        self.assertEqual(await self.call("read_around_passage", ref=ref),
                         {"passages": [], "notes": ["Text from eia_news is not available on this site at present, so none "
                                                    "of it is shown."]})
        self.off = frozenset()
        self.assertEqual(await self.call("read_around_passage", ref=ref), before)


if __name__ == "__main__":
    unittest.main()
