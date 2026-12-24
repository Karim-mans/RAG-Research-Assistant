"""The night's real models (scripts/briefing/models.py: make_models), answered offline: the provider is an httpx mock
transport and Cohere a client over one, so every request the models send is seen here, and none leaves the machine.
"""

import json
import os
import unittest
from unittest.mock import patch

import cohere
import httpx
import openai

from scripts.briefing import checking, models, money, picking, writing
from scripts.briefing.screening import UnreadableAnswer
from scripts.daily.spend import CapReached, price
from scripts.indexing.embeddings import MODEL as EMBEDDING_MODEL
from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL, llm
from scripts.retrieval.rerank import RERANK_MODEL, usd_per_search
from tests import test_briefing_night
from tests.test_briefing_night import finish

USAGE = {"input_tokens": 500, "output_tokens": 100, "total_tokens": 600,
         "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}


class Provider:
    """OpenAI's Responses API as a mock transport: answers every request with `answer`, and records each body. A
    reply that reached its output limit has the status "incomplete"."""

    def __init__(self, answer="{}", status="completed"):
        self.answer, self.status, self.sent = answer, status, []

    def __call__(self, request):
        body = json.loads(request.content)
        self.sent.append(body)
        message = {"type": "message", "id": "m", "role": "assistant", "status": "completed",
                   "content": [{"type": "output_text", "text": self.answer, "annotations": []}]}
        return httpx.Response(200, json={"id": "r", "object": "response", "created_at": 0,
                                         "model": f"{body['model']}-2026-11-01", "status": self.status,
                                         "output": [message], "parallel_tool_calls": False, "tool_choice": "auto",
                                         "tools": [], "usage": USAGE})


class Cohere:
    """Cohere's rerank endpoint as a mock transport: keeps the passages in their order, reports no billed units."""

    def __init__(self):
        self.sent = []

    def __call__(self, request):
        body = json.loads(request.content)
        self.sent.append(body)
        return httpx.Response(200, json={"id": "r", "results": [{"index": n, "relevance_score": 1 - n / 100}
                                                                for n in range(body["top_n"])]})

    def client(self):
        return cohere.ClientV2(api_key="offline", httpx_client=httpx.Client(transport=httpx.MockTransport(self)))


class MakeModelsTest(unittest.TestCase):
    setUp = test_briefing_night.NightTest.setUp  # the archive, store and offline index of the night tests

    def make(self, provider, **options):
        self.spend, self.asked_withheld = money.NightSpend(self.store, "2026-12-14"), []

        def withheld():
            self.asked_withheld.append(True)
            return frozenset()
        return models.make_models(self.index, withheld, self.spend,
                                  transport=httpx.MockTransport(provider), **options)

    def test_each_stage_asks_the_answer_model_for_at_most_its_own_output_and_returns_the_text(self):
        provider = Provider("the answer")
        made = self.make(provider)
        self.assertEqual((made.name, made.priced_as), (ANSWER_MODEL, ANSWER_MODEL))
        stages = [(made.pick, picking.MAX_OUTPUT_TOKENS), (made.write, writing.MAX_OUTPUT_TOKENS),
                  (made.check, checking.CHECK_MAX_OUTPUT_TOKENS), (made.repair, checking.REPAIR_MAX_OUTPUT_TOKENS)]
        for call, most in stages:
            with self.spend.step("checking", "k", money.call_most(ANSWER_MODEL, "Do this.", "the input", most), "test"):
                self.assertEqual(call("Do this.", "the input"), "the answer")
        self.assertEqual([body["max_output_tokens"] for body in provider.sent], [most for _, most in stages])
        for body in provider.sent:
            self.assertEqual((body["model"], body["instructions"], body["input"], body["store"]),
                             (ANSWER_MODEL, "Do this.", "the input", False))

    def test_an_answer_cut_off_at_its_output_limit_says_so_and_is_paid_for_but_not_kept(self):
        provider = Provider('{"picks": [{"develo', status="incomplete")
        made = self.make(provider)
        ask = self.spend.paid_call("picking", made.pick, model=ANSWER_MODEL,
                                   max_output_tokens=picking.MAX_OUTPUT_TOKENS, usable=picking.answered_picks)
        with self.assertRaisesRegex(UnreadableAnswer, rf"incomplete .*at most {picking.MAX_OUTPUT_TOKENS} output "
                                                      r"tokens.*develo"):
            ask("Do this.", "the input")
        [step] = self.spend.steps
        self.assertAlmostEqual(step["cost"], price(ANSWER_MODEL, 500, 100))
        self.assertNotIn("bought", step)

    def test_every_stage_may_write_as_much_as_research_whose_reasoning_alone_can_pass_1800_tokens(self):
        for most in (picking.MAX_OUTPUT_TOKENS, writing.MAX_OUTPUT_TOKENS, checking.CHECK_MAX_OUTPUT_TOKENS,
                     checking.REPAIR_MAX_OUTPUT_TOKENS):
            self.assertEqual(most, llm.max_tokens)

    def test_every_call_waits_at_most_the_briefings_timeout(self):
        timeouts = []

        def provider(request):
            timeouts.append(request.extensions["timeout"]["read"])
            return Provider("the answer")(request)
        made = self.make(provider)
        with self.spend.step("picking", "k", money.call_most(ANSWER_MODEL, "Do this.", "x", picking.MAX_OUTPUT_TOKENS),
                             "test"):
            made.pick("Do this.", "x")
        self.assertEqual(timeouts, [120])

    def test_a_call_that_times_out_is_sent_once_and_its_step_counts_at_its_most(self):
        sent = []

        def provider(request):
            sent.append(request)
            raise httpx.ReadTimeout("no answer in time", request=request)
        made = self.make(provider)
        most = money.call_most(ANSWER_MODEL, "Do this.", "x", picking.MAX_OUTPUT_TOKENS)
        with self.assertRaises(openai.APITimeoutError):
            with self.spend.step("picking", "k", most, "test"):
                made.pick("Do this.", "x")
        self.assertEqual(len(sent), 1)
        [step] = money.NightSpend(self.store, "2026-12-14").steps
        reserved = price(ANSWER_MODEL, len(sent[0].content), picking.MAX_OUTPUT_TOKENS)
        self.assertAlmostEqual(step["cost"], reserved)  # kept at what was reserved, never released
        self.assertGreater(step["cost"], 0)

    def test_the_model_each_reply_reports_is_passed_to_seen(self):
        seen = []
        made = self.make(Provider("the answer"), seen=seen.append)
        planned = money.call_most(ANSWER_MODEL, "Do this.", "the input", picking.MAX_OUTPUT_TOKENS)
        with self.spend.step("picking", "k", planned, "test"):
            made.pick("Do this.", "the input")
        self.assertEqual(seen, [f"{ANSWER_MODEL}-2026-11-01"])  # the reply's own model, not the one asked for

    def test_a_call_that_could_pass_its_steps_plan_is_refused_before_it_is_sent(self):
        provider = Provider()
        made = self.make(provider)
        planned = money.call_most(ANSWER_MODEL, "Do this.", "the input", picking.MAX_OUTPUT_TOKENS)
        with self.assertRaises(Exception) as raised, self.spend.step("picking", "k", planned / 2, "test"):
            made.pick("Do this.", "the input")
        self.assertIsInstance(money.cap_reached_inside(raised.exception), CapReached)  # as the night reads it
        self.assertEqual(provider.sent, [])

    def test_a_call_outside_a_planned_step_is_refused_before_it_is_sent(self):
        provider = Provider()
        with self.assertRaises(Exception) as raised:
            self.make(provider).write("Do this.", "the input")
        self.assertIsInstance(money.cap_reached_inside(raised.exception), CapReached)
        self.assertEqual(provider.sent, [])

    def test_the_usage_the_reply_reports_settles_the_step(self):
        made = self.make(Provider())
        planned = money.call_most(ANSWER_MODEL, "Do this.", "the input", writing.MAX_OUTPUT_TOKENS)
        with self.spend.step("writing", "k", planned, "test") as step:
            made.write("Do this.", "the input")
        # 500 input and 100 output tokens at the answer model's price, far below the most the request could cost.
        self.assertAlmostEqual(step["cost"], price(ANSWER_MODEL, 500, 100))
        self.assertLess(step["cost"], planned)

    def test_research_answers_from_the_nights_index_through_its_metered_client_reranker_and_collection(self):
        provider, reranks = Provider(), Cohere()
        with patch.object(models, "metered_client", wraps=models.metered_client) as clients:
            # The index's own collection, opened by name where the index keeps it (Chroma allows one client per
            # folder in a process, so the test's own client stands in for the one make_models opens).
            chroma = self.enterContext(patch.object(models.chromadb, "PersistentClient"))
            chroma.return_value.get_collection.return_value = self.collection
            made = self.make(provider, rerank_client=reranks.client())
            # The research agent's answer model is scripted (the night tests' patched llm), so the run's own model
            # calls are not sent here; the client it is given is.
            llm = self.enterContext(patch("scripts.rag_assistant.research_agent.utils.nodes.llm"))
            llm.model_copy.return_value.bind_tools.return_value.invoke.side_effect = finish(
                {"statement": "Storage fell by 80 Bcf.", "ref": "P41.1", "quote": "fell by 80 Bcf"})
            # Another model set for the site's assistant is not the briefing's, whose cap is planned at ANSWER_MODEL.
            with patch.dict(os.environ, RAG_ANSWER_MODEL="another-model"), \
                    self.spend.step("research", "k", money.QUESTION_MOST, "pick-1") as step:
                saved = made.research("What happened to natural gas storage?")
        self.assertEqual(clients.call_count, 1)
        chroma.assert_called_once_with(path=str(self.index.chroma))
        self.assertEqual(chroma.return_value.get_collection.call_args.args, (self.index.collection,))
        self.assertEqual((saved.outcome, saved.answer_model), ("cited_answer", ANSWER_MODEL))
        self.assertEqual(saved.index, self.index.name)
        self.assertTrue(self.asked_withheld)  # the night's switch is read while it runs
        root_client = llm.model_copy.call_args.kwargs["update"]["root_client"]
        with self.spend.step("research", "k2", money.QUESTION_MOST, "pick-2"):
            root_client.responses.create(model=ANSWER_MODEL, input="x", max_output_tokens=16)
        self.assertEqual(len(provider.sent), 1)  # through the night's provider, metered against its spend
        # One rerank request per search, reserved at one unit (no units reported, so it stands), and the query's
        # embedding reserved before Chroma embeds it.
        self.assertEqual(len(reranks.sent), 1)
        self.assertAlmostEqual(step["metered"][RERANK_MODEL], usd_per_search())
        self.assertGreater(step["metered"][EMBEDDING_MODEL], 0)


if __name__ == "__main__":
    unittest.main()
