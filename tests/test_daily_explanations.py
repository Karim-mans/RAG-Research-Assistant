"""The nightly run prepares explanations for the newest edition's cards. Offline: the assistant is a fake that records
what it was given and spends through the reranker it was handed; collectors, embedder and summaries are the daily run
test's fakes."""

from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
import os
import sqlite3
import unittest
from unittest.mock import Mock, patch

import httpx
import openai

from scripts.daily import explanations, run as daily
from scripts.daily.spend import CapReached
from scripts.rag_assistant.research_agent.runner import run_question
from scripts.rag_assistant.research_agent.utils.nodes import CUT_SHORT
from scripts.retrieval.index import archive_index
from scripts.sources.permissions import TakenOff, switch
from scripts.sources.registry import REGISTRY
from tests import test_daily_run as nightly
from tests.test_api import citation_failure_run, cited_run, forecast_file, in_scope, refusal_run
from tests.test_daily_run import TODAY, article, step
from tests.test_forecast_changes import values
from tests.test_forecast_values import steo_workbook

SEARCH_USD = 0.0025  # one Cohere search unit at the default price
CHANGED = ["NGHHUUS", "BREPUUS", "WTIPUUS", "TSEOTWH", "RTEPGEN_US", "NGWGPUS", "ELCOTWH"]


class Assistant:
    """Stands in for run_question: records each call, pays for two searches and answers."""

    def __init__(self, answer=None, searches=2):
        self.answer, self.searches, self.calls = answer or in_scope(cited_run()), searches, []

    def __call__(self, question, **options):
        self.calls.append((question, options))
        for _ in range(self.searches):
            options["reranker"]("query", {"P1.1": "text"}, top_n=1)
        if isinstance(self.answer, Exception):
            raise self.answer
        return replace(self.answer, run_id=f"run-{len(self.calls)}", question=question,
                       cutoff=options["as_of"], as_of=options["as_of"])


class ExplanationsTest(unittest.TestCase):
    api = nightly.DailyRunTest.api

    def setUp(self):
        nightly.DailyRunTest.setUp(self)
        self.store = self.paths.bundle_root.parent / "api" / "runs.sqlite3"
        self.rerank = self.enterContext(patch("scripts.daily.explanations.rerank_passages",
                                              side_effect=lambda q, texts, **kw: (list(texts), 1)))
        # Nothing is sent with this key: the assistant is a fake, or its requests go to a pretend transport.
        self.enterContext(patch.dict(os.environ, {"OPENAI_API_KEY": "offline"}))
        self.collectors.articles = [article(TODAY, "1", "Henry Hub prices rose.")]
        self.workbook("2026-01", "2026-01-13", [100.] * 36)

    def workbook(self, month, day, forecast, codes=CHANGED, **others):
        rows = values(**{code: [100.] * 36 for code in CHANGED} | {code: forecast for code in codes} | others)
        rows["NGHHUUS"] = [value / 20 for value in rows["NGHHUUS"]]  # a gas price that could be true
        raw = steo_workbook(month, "2025-12", first="2025-12", months=37,
                            values={code: [1.] + row for code, row in rows.items()})
        name = {"2026-01": "jan", "2026-02": "feb", "2026-03": "mar"}[month] + "26_base.xlsx"
        (self.paths.archive.parent / name).write_bytes(raw)
        with closing(sqlite3.connect(self.paths.archive)) as db, db:
            db.execute("INSERT INTO source_assets VALUES ('eia_steo','workbook',?,?,?,?,?)",
                       (f"https://www.eia.gov/outlooks/steo/archives/{name}", sha256(raw).hexdigest(), f"data/{name}",
                        f"{day}T00:00:00+00:00", json.dumps({"edition": month, "released_on": day})))

    def night(self, assistant, **options):
        steps = daily.Steps(self.paths, today=TODAY, embedder=nightly.FixedVectors(), spend_cap=1.0,
                            summary_client=nightly.summary_client(nightly.SUMMARY_USAGE),
                            sanity_searches=nightly.SANITY_SEARCHES, run_store=self.store, assistant=assistant, **options)
        with nightly.redirect_stdout(nightly.io.StringIO()):
            return daily.run(steps)

    def cards(self):
        return forecast_file(self.api(), "cards.json").json()["cards"]

    def test_a_new_editions_five_largest_changes_open_prepared_shared_answers(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 12 + [105.] * 24)
        assistant = Assistant()
        record = self.night(assistant)
        self.assertEqual(record["status"], "succeeded", step(record, "explanations"))
        self.assertEqual(len(assistant.calls), 5)
        cards = self.cards()
        self.assertEqual(len(cards), 12)  # two years for each series, the two oil prices sharing theirs
        self.assertTrue(all(c["explanation_ref"] for c in cards[:5]))
        self.assertFalse(any(c["explanation_ref"] for c in cards[5:]))
        # Each run explains its own card's month, from the two cells the card shows, searching up to the cutoff.
        for card, (question, options) in zip(cards, assistant.calls):
            shown = card["investigation"]
            self.assertEqual((options["filters"].published_through, options["as_of"]), ("2026-02-10", "2026-02-10"))
            self.assertEqual([(f.series_id, f.target_period, f.value, f.cell) for f in options["figures"]],
                             [(shown["series_id"], shown["target_period"], cell["value"], cell["cell"])
                              for cell in shown["expected_cells"]])
            self.assertIn("10 February 2026", question)
            self.assertEqual(options["scope_check"](question)["verdict"], "in_scope")
        # The answers are public, listed, and what the Investigate button returns for the same change.
        client = self.api()
        self.assertEqual({a["id"] for a in client.get("/api/answers").json()["answers"]},
                         {c["explanation_ref"] for c in cards[:5]})
        reused = client.post("/api/investigations", json=cards[0]["investigation"])
        self.assertEqual((reused.status_code, reused.json()), (200, {"id": cards[0]["explanation_ref"], "reused": True}))
        # The record shows what each cost, apart from ingestion's own spend.
        detail = step(record, "explanations")["detail"]
        self.assertEqual([c["dollars"] for c in detail["cards"]], [2 * SEARCH_USD] * 5)
        self.assertAlmostEqual(detail["dollars"], 0.025)
        self.assertNotIn(explanations.RERANK_MODEL, record["spend"]["by_model"])

    def test_the_next_night_reuses_every_explanation_and_spends_nothing(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        self.night(Assistant())
        refs = [c["explanation_ref"] for c in self.cards()]
        self.collectors.articles.append(article(TODAY, "2", "Published after the cutoff."))
        again = Assistant()
        detail = step(self.night(again), "explanations")["detail"]
        self.assertEqual(again.calls, [])
        self.assertEqual([c["outcome"] for c in detail["cards"]], ["reused", "reused"])
        self.assertEqual((detail["dollars"], detail["spent_earlier"]), (0, 0.01))
        self.assertEqual([c["explanation_ref"] for c in self.cards()], refs)

    def switch(self, off):
        self.paths.bundle_root.mkdir(parents=True, exist_ok=True)
        switch(self.paths.bundle_root, ["NGHHUUS"], off=off)

    def test_none_is_prepared_or_paid_for_while_any_series_is_off_and_the_night_after_prepares_them(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS", "BREPUUS"])
        self.switch(off=True)
        paused, after = Assistant(), Assistant()
        record = self.night(paused)
        detail = step(record, "explanations")["detail"]
        self.assertEqual((record["status"], paused.calls, detail["dollars"]), ("succeeded", [], 0))
        self.assertEqual({card["outcome"] for card in detail["cards"]}, {explanations.PAUSED})
        self.assertTrue(all(card["explanation_ref"] is None and card["investigation"] is None for card in self.cards()))
        self.switch(off=False)
        self.night(after)
        self.assertTrue(after.calls)
        self.assertTrue(any(card["explanation_ref"] for card in self.cards()))

    def test_a_saved_explanation_is_linked_again_after_a_night_with_a_series_off(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        self.night(Assistant())
        refs = [card["explanation_ref"] for card in self.cards()]
        self.assertTrue(all(refs))
        self.switch(off=True)
        self.night(Assistant())
        self.assertEqual([card for card in self.cards() if card["explanation_ref"]], [])
        self.switch(off=False)
        again = Assistant()
        self.night(again)
        self.assertEqual((again.calls, [card["explanation_ref"] for card in self.cards()]), ([], refs))

    def test_a_switch_while_one_is_prepared_stops_it_and_counts_no_failure(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])

        def stopped(question, **options):
            self.assertEqual(options["withheld"](), frozenset())
            self.switch(off=True)
            self.assertEqual(options["withheld"](), {"eia_news", "eia_steo", "eia_gas_storage", "eia_petroleum"})
            raise TakenOff("Text from eia_news is not available.")

        detail = step(self.night(stopped), "explanations")["detail"]
        self.assertEqual({card["outcome"] for card in detail["cards"]}, {explanations.PAUSED})
        self.switch(off=False)
        again = Assistant()
        self.night(again)
        self.assertTrue(again.calls)

    def test_an_answer_made_without_eias_text_is_never_kept_as_the_explanation(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        self.night(Assistant(replace(in_scope(cited_run()), withheld=["eia_news", "eia_steo", "eia_gas_storage", "eia_petroleum"])))
        again = Assistant()
        self.night(again)
        self.assertTrue(again.calls)  # not reused

    def explained(self, assistant):
        return [(figures[0].series_id, figures[0].target_period[:4])
                for figures in (options["figures"] for _, options in assistant.calls)]

    def test_the_two_oil_prices_take_one_of_the_five_places_and_the_answer_opens_from_the_card_shown(self):
        self.workbook("2026-02", "2026-02-10", [130.] * 12 + [120.] * 24, ["WTIPUUS"], BREPUUS=[125.] * 36,
                      NGHHUUS=[110.] * 36, TSEOTWH=[105.] * 36)
        assistant = Assistant()
        self.night(assistant)
        self.assertEqual(self.explained(assistant), [("WTIPUUS", "2026"), ("BREPUUS", "2027"), ("NGHHUUS", "2026"),
                                                     ("NGHHUUS", "2027"), ("TSEOTWH", "2026")])
        cards = self.cards()
        self.assertEqual([(c["series_id"], c["year"], bool(c["explanation_ref"])) for c in cards],
                         [("WTIPUUS", "2026", True), ("BREPUUS", "2027", True), ("NGHHUUS", "2026", True),
                          ("NGHHUUS", "2027", True), ("TSEOTWH", "2026", True), ("TSEOTWH", "2027", False)])

    def test_the_smaller_oil_move_is_explained_only_where_it_is_the_card_shown(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["WTIPUUS"], BREPUUS=[125.] * 36)
        # Brent is on the page but may not go to the model, so EIA's text is withheld: no card is explained.
        registry = json.loads(REGISTRY.read_text())
        for source in registry["sources"]:
            for entry in source.get("series", ()):
                entry["model"] = entry["id"] != "BREPUUS"
        changed = self.paths.archive.parent / "sources.json"
        changed.write_text(json.dumps(registry))
        kept_from_model = Assistant()
        self.night(kept_from_model, registry=changed)
        self.assertEqual(self.explained(kept_from_model), [])
        self.assertEqual({(c["series_id"], c["explanation_ref"]) for c in self.cards()}, {("BREPUUS", None)})
        # Brent is switched off: WTI's card takes its place, and nothing is explained while EIA's text is withheld.
        switch(self.paths.bundle_root, ["BREPUUS"], off=True)
        off = Assistant()
        self.night(off)
        self.assertEqual(self.explained(off), [])
        self.assertEqual([(c["series_id"], c["explanation_ref"]) for c in self.cards()], [("WTIPUUS", None)] * 2)
        # Back on: the card shown is Brent's again, and it alone is explained.
        switch(self.paths.bundle_root, ["BREPUUS"], off=False)
        on = Assistant()
        self.night(on)
        self.assertEqual({series for series, _ in self.explained(on)}, {"BREPUUS"})

    def test_the_editions_cap_holds_across_nights_and_the_index_still_switches(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 12 + [105.] * 24)
        # Each search reserves three attempts (0.0075) and settles at one unit, so three searches fit: one
        # explanation, and the second stops at its second search.
        record = self.night(Assistant(), explanations_cap=0.0125)
        self.assertEqual((record["status"], record["steps"][-1]["outcome"]), ("partial", "ok"))
        self.assertEqual(self.rerank.call_count, 3)
        detail = step(record, "explanations")["detail"]
        self.assertEqual([c["outcome"] for c in detail["cards"]],
                         ["prepared", "cap reached", "cap reached", "cap reached", "cap reached"])
        self.assertEqual([bool(c["explanation_ref"]) for c in self.cards()[:5]], [True, False, False, False, False])
        # Once reached it stays reached, even with room for a small call: no nightly half-run, no second alert.
        explanations.spend_path(self.paths.archive, "2026-02").write_text('{"dollars": 0.0099, "capped": true}')
        # Another night, or the same one again: nothing more is sent, and no second alert.
        record = self.night(Assistant(), explanations_cap=0.0125)
        self.assertEqual(self.rerank.call_count, 3)
        self.assertEqual(record["status"], "succeeded")
        self.assertEqual([bool(c["explanation_ref"]) for c in self.cards()[:5]], [True, False, False, False, False])
        # A new edition has a cap of its own.
        self.workbook("2026-03", "2026-03-10", [130.] * 36)
        self.night(Assistant(), explanations_cap=0.0125)
        self.assertEqual(self.rerank.call_count, 6)

    def test_a_run_killed_mid_call_has_that_call_counted_by_the_next(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        self.rerank.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.night(Assistant())
        # The next night counts that call, and switches without starting what may get it killed again.
        again = Assistant()
        record = self.night(again)
        detail = step(record, "explanations")["detail"]
        # The killed search was never settled, so all three attempts it could have made stay counted.
        self.assertEqual((record["status"], detail["spent_earlier"], again.calls),
                         ("succeeded", 3 * SEARCH_USD, []))
        self.assertEqual({c["outcome"] for c in detail["cards"]}, {"an earlier run was killed"})

    def test_a_failed_investigation_is_recorded_retried_and_never_stops_the_switch(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        record = self.night(Assistant(RuntimeError("provider down")))
        self.assertEqual((record["status"], record["steps"][-1]["outcome"]), ("partial", "ok"))
        found = step(record, "explanations")
        self.assertIn("provider down", found["error"])
        self.assertEqual([(c["outcome"], c["dollars"]) for c in found["detail"]["cards"]], [("failed", 0.005)] * 2)
        self.assertEqual([c["explanation_ref"] for c in self.cards()], [None, None])
        self.assertEqual(self.night(Assistant())["status"], "succeeded")
        self.assertTrue(all(c["explanation_ref"] for c in self.cards()))

    def test_a_change_that_keeps_failing_is_tried_three_nights_and_no_more(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        failing = Assistant(citation_failure_run())
        for _ in range(4):
            record = self.night(failing)
        self.assertEqual(len(failing.calls), 2 * 3)
        self.assertEqual([c["outcome"] for c in step(record, "explanations")["detail"]["cards"]], ["given up"] * 2)

    def test_a_draft_returned_because_a_later_call_failed_is_not_kept(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        self.night(Assistant(replace(in_scope(refusal_run()), trace=[CUT_SHORT])))
        second = Assistant()
        self.night(second)
        self.assertEqual(len(second.calls), 2)

    def test_the_costs_are_recorded_even_when_the_cards_cannot_be_linked(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        with patch("scripts.daily.explanations.link_explanations", side_effect=OSError("disk full")):
            record = self.night(Assistant())
        self.assertEqual((record["status"], record["steps"][-1]["outcome"]), ("partial", "ok"))
        self.assertEqual(step(record, "explanations")["detail"]["dollars"], 0.01)

    def test_a_spend_record_that_cannot_be_read_stops_paid_work_not_the_switch(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        self.night(Assistant())
        refs = [c["explanation_ref"] for c in self.cards()]
        record_file = explanations.spend_path(self.paths.archive, "2026-02")
        record_file.write_text("{")
        assistant = Assistant()
        record = self.night(assistant)
        self.assertEqual((record["status"], record["steps"][-1]["outcome"], assistant.calls), ("partial", "ok", []))
        self.assertEqual([c["explanation_ref"] for c in self.cards()], refs)  # what was already paid for stays

    def test_a_refusal_is_kept_but_never_linked_and_a_citation_failure_is_tried_again(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        self.night(Assistant(citation_failure_run()))
        self.assertEqual([c["explanation_ref"] for c in self.cards()], [None, None])
        second = Assistant(in_scope(refusal_run()))
        self.night(second)
        self.assertEqual(len(second.calls), 2)
        self.assertEqual([c["explanation_ref"] for c in self.cards()], [None, None])
        third = Assistant()
        self.night(third)
        self.assertEqual(third.calls, [])

    def test_a_cited_draft_returned_because_a_later_call_failed_is_never_linked_or_listed(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        record = self.night(Assistant(replace(in_scope(cited_run()), trace=[CUT_SHORT])))
        self.assertEqual([c["outcome"] for c in step(record, "explanations")["detail"]["cards"]], ["cut short"] * 2)
        self.assertEqual([c["explanation_ref"] for c in self.cards()], [None, None])
        self.assertEqual(self.api().get("/api/answers").json()["answers"], [])
        # Not kept for reuse either: the next night pays for a whole run.
        second = Assistant()
        self.night(second)
        self.assertEqual(len(second.calls), 2)
        self.assertTrue(all(c["explanation_ref"] for c in self.cards()))

    def test_an_edition_never_pays_for_more_than_five_changes_across_nights(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        # Five other changes of this edition were paid for on earlier nights (the cards can change as history
        # arrives); tonight's two new ones are not bought.
        explanations.spend_path(self.paths.archive, "2026-02").parent.mkdir(parents=True, exist_ok=True)
        explanations.spend_path(self.paths.archive, "2026-02").write_text(json.dumps(
            {"dollars": 0.05, "capped": False, "running": False, "failures": {},
             "explained": [f"earlier-{n}" for n in range(5)]}))
        assistant = Assistant()
        record = self.night(assistant)
        self.assertEqual(assistant.calls, [])
        self.assertEqual([c["outcome"] for c in step(record, "explanations")["detail"]["cards"]],
                         ["limit reached"] * 2)
        self.assertEqual(record["status"], "succeeded")

    def test_a_change_already_paid_for_may_be_paid_for_again_within_the_five(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        self.night(Assistant(citation_failure_run()))
        saved = json.loads(explanations.spend_path(self.paths.archive, "2026-02").read_text())
        self.assertEqual(len(saved["explained"]), 2)
        saved["explained"] += [f"earlier-{n}" for n in range(3)]
        explanations.spend_path(self.paths.archive, "2026-02").write_text(json.dumps(saved))
        again = Assistant()
        self.night(again)
        self.assertEqual(len(again.calls), 2)  # the same two changes, tried again, are still among the five

    def test_explanations_can_be_switched_off_apart_from_ingestion(self):
        self.workbook("2026-02", "2026-02-10", [110.] * 36, ["NGHHUUS"])
        assistant = Assistant()
        record = self.night(assistant, explanations=False)
        self.assertEqual(record["status"], "succeeded")
        self.assertEqual(assistant.calls, [])
        self.assertIn("switched off", step(record, "explanations")["detail"]["skipped"])
        self.assertEqual(record["steps"][-1]["outcome"], "ok")


class MeteredCallsTest(unittest.TestCase):
    """The clients an investigation pays through: refused before sending once a call could pass the cap."""

    def setUp(self):
        self.folder = self.enterContext(nightly.tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"OPENAI_API_KEY": "offline"}))
        self.sent = []

    def spend(self, cap):
        return explanations.EditionSpend(nightly.Path(self.folder) / "2026-02.json", cap)

    def client(self, spend, status=200):
        def reply(request):
            self.sent.append(request)
            usage = {"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100,
                     "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}
            return httpx.Response(status, json={"id": "r", "object": "response", "created_at": 0, "model": "gpt-6-luna",
                                                "output": [], "usage": usage, "status": "completed"})
        return explanations.metered_client(spend, transport=httpx.MockTransport(reply))

    def ask(self, client):
        return client.responses.create(model="gpt-6-luna", input="Why?", max_output_tokens=4000)

    def test_a_model_call_costs_its_reported_tokens(self):
        spend = self.spend(0.25)
        self.ask(self.client(spend))
        self.assertAlmostEqual(spend.spent, 0.00015)  # 1,000 in at $0.10 and 100 out at $0.50 per million
        self.assertAlmostEqual(self.spend(0.25).earlier, 0.00015)

    def test_a_model_call_that_could_pass_the_cap_is_not_sent(self):
        spend = self.spend(0.002)  # 4,000 output tokens alone could cost this
        with self.assertRaises(openai.APIConnectionError) as raised:
            self.ask(self.client(spend))
        self.assertIsInstance(raised.exception.__cause__, CapReached)
        self.assertEqual((self.sent, spend.spent, spend.capped), ([], 0, True))

    def test_a_failed_model_call_is_sent_once_and_counted_at_its_most(self):
        spend = self.spend(0.25)
        with self.assertRaises(openai.InternalServerError):
            self.ask(self.client(spend, status=500))
        self.assertEqual(len(self.sent), 1)
        self.assertGreater(spend.spent, 0.002)

    def test_the_sites_explanations_keep_the_clients_default_timeout(self):
        self.ask(self.client(self.spend(0.25)))
        self.assertEqual(self.sent[0].extensions["timeout"]["read"], 600)  # the OpenAI client's ten minutes

    def test_the_real_assistant_sends_nothing_once_the_cap_is_reached(self):
        spend = self.spend(0.002)
        collection = Mock()
        collection.count.return_value = 1
        with self.assertRaises(openai.APIConnectionError):
            run_question("Why did EIA raise its gas price forecast?", index=archive_index(nightly.Path("missing.sqlite3")),
                         collection=collection, client=self.client(spend), reranker=explanations.metered_reranker(spend),
                         scope_check=explanations.own_question)
        self.assertEqual((self.sent, spend.spent, spend.capped), ([], 0, True))
        collection.query.assert_not_called()

    def test_a_model_call_reserves_at_least_one_token_for_every_byte_it_sends(self):
        spend = self.spend(0.25)
        reserved = []
        original = spend.reserve
        spend.reserve = lambda model, most: (reserved.append(most), original(model, most))[1]
        self.ask(self.client(spend))
        # A byte-level tokenizer never makes more tokens than bytes, so this is never below the real count.
        self.assertEqual(reserved, [explanations.price("gpt-6-luna", len(self.sent[0].content), 4000)])

    def test_a_search_reserves_every_attempt_its_client_may_retry(self):
        unit = explanations.usd_per_search()
        spend = self.spend(2 * unit)  # room for two attempts, but Cohere's client may make three
        with patch("scripts.daily.explanations.rerank_passages", return_value=(["P1.1"], 1)) as rerank:
            with self.assertRaises(CapReached):
                explanations.metered_reranker(spend)("query", {"P1.1": "text"}, top_n=1)
        rerank.assert_not_called()
        spend = self.spend(3 * unit)
        with patch("scripts.daily.explanations.rerank_passages", return_value=(["P1.1"], 1)):
            explanations.metered_reranker(spend)("query", {"P1.1": "text"}, top_n=1)
        self.assertAlmostEqual(spend.spent, unit)  # settled at what was billed

    def test_a_search_keeps_its_reservation_unless_a_real_count_was_billed(self):
        """A search that was sent was billed, so a count under one, or none, or no number, is not what it cost."""
        unit = explanations.usd_per_search()
        for units in (None, 0, 0.4, -1, float("nan"), float("inf"), "1"):
            spend = self.spend(0.25)
            with self.subTest(units), patch("scripts.daily.explanations.rerank_passages", return_value=(["P1.1"], units)):
                explanations.metered_reranker(spend)("query", {"P1.1": "text"}, top_n=1)
                self.assertAlmostEqual(spend.spent, 3 * unit)

    def test_a_query_embedding_reserves_every_attempt_its_client_may_retry(self):
        spend = self.spend(0.25)
        reserved = []
        original = spend.reserve
        spend.reserve = lambda model, most: (reserved.append(most), original(model, most))[1]
        explanations.MeteredCollection(Mock(), spend).query(query_texts=["Henry Hub"], n_results=5)
        self.assertEqual(reserved, [explanations.ATTEMPTS * explanations.price(explanations.MODEL, len(b"Henry Hub"))])
