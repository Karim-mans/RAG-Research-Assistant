"""While a data series is off, no text of EIA's reports and articles reaches a reranker, a model or a visitor. The fixture
puts the series' value in an EIA passage about something else, since such a passage is what word matching would miss."""

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts.monitoring import AgentRun
from scripts.rag_assistant.research_agent.runner import run_question
from scripts.retrieval.corpus import SearchFilters
from scripts.retrieval.index import SearchIndex
from scripts.retrieval.search import SearchRequest, shown_passages
from scripts.sources.permissions import TakenOff, WithheldText, permissions, switch
from scripts.deploy.permitted import permitted
from scripts.sources.publishers import PUBLISHERS
from scripts.sources.registry import REGISTRY, is_eia, sources
from tests.offline_search import PretendReranker, passage, tiny_index
from tests.test_checked_figures import FIGURES
from tests.test_cutoff import response

VALUE = "3.8722"
EIA = frozenset({"eia_news", "eia_steo", "eia_weekly"})
PRICE = f"Gas-fired power plants then pay ${VALUE} per MMBtu for electricity generation."
OFGEM = "Electricity generation costs feed into the price cap."


def records():
    """Five EIA passages about electricity that hold the value, which fill a search, and three of other publishers."""
    return [*(passage("eia_news", 1, place, f"{PRICE} Part {place}.") for place in (1, 2)),
            *(passage("eia_steo", 2, place, f"{PRICE} Outlook {place}.", month="2025-03") for place in (1, 2, 3)),
            passage("ofgem", 3, 1, OFGEM), passage("clew", 4, 1, "Electricity generation from wind rose in Germany."),
            passage("bls", 5, 1, "Consumer electricity prices rose 0.2 percent.", month="2025-03")]


class Switch:
    """The publishers withheld now, as the API reads them at each step. With `after`, the series goes off once the
    decision has been read that many times."""

    def __init__(self, withheld=frozenset(), after=None):
        self.withheld, self.after, self.reads = withheld, after, 0

    def __call__(self):
        self.reads += 1
        return EIA if self.after is not None and self.reads > self.after else self.withheld


class OfflineCase(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.keywords, self.collection = tiny_index(root, records())
        sqlite3.connect(root / "archive.sqlite3").close()
        self.index = SearchIndex("test", root / "archive.sqlite3", self.keywords, "passages", root / "chroma")


# Another publisher's series, which neither answers nor the model may use.
NOT_EIAS = {"id": "UK_FORECAST", "label": "UK forecasts", "credit": "Source: ONS", "show": True, "download": True,
            "quote": False, "model": False}


def registry_with_another_publishers_series(folder):
    """A copy of the registry in which the ONS also has the series above."""
    data = json.loads(REGISTRY.read_text())
    ons = next(source for source in data["sources"] if source["id"] == "ons")
    ons["series"] = [*ons.get("series", ()), NOT_EIAS]
    path = Path(folder) / "sources.json"
    path.write_text(json.dumps(data))
    return path


def eia_sources():
    """EIA's entries in the registry, told by the address each is collected from."""
    return [entry for entry in sources() if "eia.gov" in json.dumps(entry["access"])]


class WhatIsWithheldTests(unittest.TestCase):
    def test_eias_text_is_withheld_while_any_of_its_series_is_off_and_never_otherwise(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(permissions(root).withheld_publishers(), frozenset())
            eias = [series["id"] for source in eia_sources() for series in source.get("series", ())]
            self.assertIn("RNGWHHD", eias)  # a daily price, whose source holds no documents
            for series_id in eias:
                switch(root, [series_id], off=True)
                self.assertEqual(permissions(root).withheld_publishers(), EIA, series_id)
                switch(root, [series_id], off=False)
            self.assertEqual(permissions(root).withheld_publishers(), frozenset())
            (Path(root) / "series-off.json").write_text("{")
            self.assertEqual(permissions(root).withheld_publishers(), EIA)

    def test_another_publishers_series_withholds_nothing_of_eias_whether_it_is_on_or_off(self):
        with tempfile.TemporaryDirectory() as root:
            registry = registry_with_another_publishers_series(root)
            self.assertFalse(permissions(root, registry).may("quote", "UK_FORECAST"))
            self.assertEqual(permissions(root, registry).withheld_publishers(), frozenset())
            switch(root, ["UK_FORECAST"], off=True, registry=registry)
            self.assertFalse(permissions(root, registry).may("show", "UK_FORECAST"))
            self.assertEqual(permissions(root, registry).withheld_publishers(), frozenset())
            switch(root, ["RNGWHHD"], off=True, registry=registry)
            self.assertEqual(permissions(root, registry).withheld_publishers(), EIA)
            (Path(root) / "series-off.json").write_text("{")
            self.assertEqual(permissions(root, registry).withheld_publishers(), EIA)

    def test_every_eia_source_in_the_registry_is_told_by_the_one_rule(self):
        # Its series would otherwise not count, so switching one off would withhold nothing.
        self.assertEqual([entry["id"] for entry in eia_sources() if not is_eia(entry)], [])

    def test_the_news_lists_the_assistant_and_the_mcp_server_withhold_the_same_publishers(self):
        # Sources added later that only one of the old rules would have caught: one at EIA's address under another
        # name, one named as EIA's but collected elsewhere, and one that records no address at all.
        data = json.loads(REGISTRY.read_text())
        added = {"weekly_reports": ("Weekly petroleum reports", "https://www.eia.gov/petroleum/supply/weekly/"),
                 "gas_storage": ("U.S. Energy Information Administration (EIA), gas storage", "https://ir.example.org/ngs"),
                 "unplaced": ("Energy briefings", None)}
        for source_id, (publisher, url) in added.items():
            data["sources"].append({"id": source_id, "publisher": publisher, "access": [{"url": url}] if url else [],
                                    "licence": "Public domain", "credit": f"Source: {publisher}", "public_index": True})
        names = {source_id: publisher for source_id, (publisher, _) in added.items()}
        with tempfile.TemporaryDirectory() as root, patch.dict(PUBLISHERS, names):
            registry = Path(root) / "sources.json"
            registry.write_text(json.dumps(data))
            switch(root, ["RNGWHHD"], off=True, registry=registry)
            allowed = permissions(root, registry)
            withheld = allowed.withheld_publishers()  # what the Assistant and the MCP server leave out
            self.assertEqual(withheld, EIA | set(added))
            items = [{"source_id": source_id, "title": source_id} for source_id in sorted(PUBLISHERS)]
            news = {"format": "news/1", "built_at": "2026-12-21T03:30:00Z", "new": items, "recent": []}
            shown = json.loads(permitted({"news.json": json.dumps(news).encode()}, allowed)["news.json"])
            listed = {item["source_id"] for item in shown["new"]}  # what the news list keeps
            self.assertEqual(listed, set(PUBLISHERS) - withheld - {"boe"})  # never public

    def test_an_eia_publisher_added_later_is_withheld_with_no_list_to_edit_and_others_stay_readable(self):
        added = {"eia_weekly": "Weekly petroleum status and gas storage reports",
                 "gas_storage": "U.S. Energy Information Administration (EIA), Weekly Natural Gas Storage Report",
                 "desnz": "UK Department for Energy Security and Net Zero (DESNZ)"}
        with tempfile.TemporaryDirectory() as root, patch.dict(PUBLISHERS, added):
            self.assertEqual(permissions(root).withheld_publishers(), frozenset())
            switch(root, ["BREPUUS"], off=True)
            self.assertEqual(permissions(root).withheld_publishers(), EIA | {"eia_weekly", "gas_storage"})

    def test_every_eia_source_in_the_registry_but_its_data_api_is_withheld(self):
        # A source with documents but no name in PUBLISHERS would be searched without being withheld.
        eias = {entry["id"] for entry in eia_sources()}
        self.assertLessEqual(EIA, eias)
        with tempfile.TemporaryDirectory() as root:
            switch(root, ["BREPUUS"], off=True)
            self.assertEqual(permissions(root).withheld_publishers(), eias - {"eia_api"})  # it holds no documents

    def test_it_is_withheld_while_a_series_may_not_be_quoted_or_given_to_the_model_or_has_no_entry(self):
        for change in ({"quote": False}, {"model": False}, None):
            data = json.loads(REGISTRY.read_text())
            for source in data["sources"]:
                source["series"] = [{**entry, **(change or {})} if entry["id"] == "NGHHUUS" else entry
                                    for entry in source.get("series", ()) if change or entry["id"] != "NGHHUUS"]
            with tempfile.NamedTemporaryFile("w", suffix=".json") as registry:
                registry.write(json.dumps(data))
                registry.flush()
                self.assertEqual(permissions(registry=registry.name).withheld_publishers(), EIA, change)


class SearchTests(OfflineCase):
    def shown(self, query="electricity generation", source_id=None, months=(), withheld=frozenset(EIA), keywords=True):
        self.reranker = PretendReranker()
        decided = withheld if callable(withheld) else lambda: withheld
        return shown_passages(self.collection, SearchRequest(query, source_id, tuple(months)),
                              self.keywords if keywords else None, question="", multi_part=False,
                              reranker=self.reranker, run=AgentRun("test"), withheld=decided)

    def sent(self):
        return str(self.reranker.calls)

    def publishers(self, shown):
        return {source["source_id"] for source in shown.passages.values()}

    def test_withheld_passages_give_way_to_other_publishers_before_the_reranker(self):
        self.assertIn("eia_news", self.publishers(self.shown(withheld=frozenset())))
        self.assertIn(VALUE, self.sent())
        for keywords in (True, False):
            shown = self.shown(keywords=keywords)
            self.assertEqual(self.publishers(shown), {"ofgem", "clew", "bls"})
            self.assertNotIn(VALUE, self.sent() + str(shown))
            self.assertIn("not available", " ".join(shown.notes))

    def test_a_search_of_a_withheld_publisher_says_why_it_is_empty_and_sends_nothing(self):
        shown = self.shown(source_id="eia_steo")
        self.assertEqual((shown.passages, self.reranker.calls, shown.declined), ({}, [], None))
        self.assertIn("eia_steo", " ".join(shown.notes))
        self.assertIn("not available", " ".join(shown.notes))

    def test_a_search_by_month_shows_the_other_publishers_editions_and_no_withheld_opening(self):
        shown = self.shown(months=["2025-03"])
        self.assertEqual(self.publishers(shown), {"bls"})
        self.assertNotIn(VALUE, self.sent() + str(shown))

    def test_a_series_switched_off_while_a_search_runs_stops_its_text_at_the_reranker_and_at_the_result(self):
        before_reranking = self.shown(withheld=Switch(after=1))
        self.assertNotIn(VALUE, self.sent() + str(before_reranking))
        self.assertNotEqual(before_reranking.passages, {})
        after_reranking = self.shown(withheld=Switch(after=2))
        self.assertIn(VALUE, self.sent())  # sent while it was still on
        self.assertNotIn(VALUE, str(after_reranking))

    def test_with_every_series_on_a_search_is_as_it_was(self):
        plain = shown_passages(self.collection, SearchRequest("electricity generation"), self.keywords, question="",
                               multi_part=False, reranker=PretendReranker(), run=AgentRun("test"))
        shown = self.shown(withheld=frozenset())
        self.assertEqual((shown.passages, shown.notes, shown.log.keys()), (plain.passages, plain.notes, plain.log.keys()))
        self.assertEqual(plain.notes, [])


class ResearchRunTests(OfflineCase):
    """A run answered by a scripted model over the tiny index."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, OPENAI_API_KEY="offline", RAG_SCOPE_CHECK="off"))
        self.model = self.enterContext(patch("scripts.rag_assistant.research_agent.utils.nodes.llm")).bind_tools.return_value.invoke
        self.reranker = PretendReranker()

    def ask(self, *replies, **options):
        self.model.side_effect = replies
        return run_question("What drives electricity generation costs?", index=self.index, collection=self.collection,
                            reranker=self.reranker, as_of="2025-12-01", **options)

    def seen(self):
        return str([call.args for call in self.model.call_args_list]) + str(self.reranker.calls)

    search = response("search_articles", parts=[{"query": "electricity generation"}])
    finish = response("finish_answer", limitation=None, claims=[
        {"statement": "Generation feeds into the cap.", "ref": "P3.1", "quote": "Electricity generation costs feed into"}])

    def test_no_withheld_text_reaches_the_models_and_the_run_records_what_it_could_not_read(self):
        saved = self.ask(self.search, self.finish, withheld=lambda: EIA)
        self.assertEqual(saved.outcome, "cited_answer")
        self.assertNotIn(VALUE, self.seen() + str(saved.to_row()))
        self.assertIn(OFGEM, self.seen())
        self.assertIn("eia_news, eia_steo, eia_weekly is not available", self.seen())
        self.assertNotIn("eia_steo 2025-03", self.seen())  # nor does the prompt send it to the latest outlook
        self.assertEqual(saved.to_row()["withheld"], ["eia_news", "eia_steo", "eia_weekly"])

    def test_with_every_series_on_the_prompt_and_the_saved_run_are_as_they_were(self):
        rows, prompts = [], []
        for options in ({}, {"withheld": frozenset}):
            row = self.ask(self.search, self.finish, **options).to_row()
            rows.append({key: value for key, value in row.items() if key in ("context", "cited", "trace", "tool_calls")} | {"keys": sorted(row)})
            prompts.append(self.model.call_args_list[0].args[0][0].content)
            self.model.reset_mock()
        self.assertEqual(rows[0], rows[1])
        self.assertEqual(prompts[0], prompts[1])
        self.assertNotIn("withheld", rows[0]["keys"])
        self.assertNotIn("not available", prompts[0])

    def test_a_run_that_has_read_withheld_text_stops_before_the_next_model_call(self):
        with self.assertRaises(TakenOff):
            # Off after the first search has returned EIA's passages: the decisions read until then are counted below.
            self.ask(self.search, self.finish, withheld=self.off_once_the_search_is_done())
        self.assertIn(VALUE, str(self.reranker.calls))
        self.assertNotIn(VALUE, str([call.args for call in self.model.call_args_list]))

    def off_once_the_search_is_done(self):
        return lambda: EIA if self.reranker.calls and self.searched() else frozenset()

    def searched(self):
        # The second reading after the reranker's call: the first is the search's own last look.
        self.looks = getattr(self, "looks", 0) + 1
        return self.looks > 1

    def test_a_run_that_has_read_none_of_it_carries_on_without_it(self):
        bls = response("search_articles", parts=[{"query": "consumer electricity prices", "source_id": "bls"}])
        eia = response("search_articles", query="electricity generation", source_id="eia_news", reference_months=[])
        claim = {"statement": "Prices rose.", "ref": "P5.1", "quote": "prices rose 0.2 percent"}
        saved = self.ask(bls, eia, response("finish_answer", limitation=None, claims=[claim]),
                         withheld=self.off_once_the_search_is_done())
        self.assertEqual(saved.outcome, "cited_answer")
        self.assertNotIn(VALUE, self.seen())
        self.assertEqual(saved.withheld, ["eia_news", "eia_steo", "eia_weekly"])

    def test_a_passage_read_before_the_switch_cannot_be_expanded_after_it(self):
        with self.assertRaises(TakenOff):
            self.ask(self.search, response("read_context", ref="P1.1"), self.finish, withheld=self.off_at_the_read())
        self.assertEqual(self.model.call_count, 2)

    def off_at_the_read(self):
        return lambda: EIA if self.model.call_count >= 2 else frozenset()

    def test_an_investigation_with_its_outlook_figures_stops_before_any_call(self):
        with self.assertRaises(TakenOff):
            self.ask(withheld=lambda: EIA, figures=FIGURES, filters=SearchFilters(published_through="2026-11-30"),
                     scope_check=self.fail)
        self.assertEqual((self.model.call_count, self.reranker.calls), (0, []))

    def test_work_that_must_stay_steady_stops_at_a_later_switch(self):
        decided = [frozenset()]
        steady = WithheldText(lambda: decided[0], steady=True)
        self.assertEqual(steady(), frozenset())
        decided[0] = EIA
        with self.assertRaises(TakenOff):
            steady()


if __name__ == "__main__":
    unittest.main()
