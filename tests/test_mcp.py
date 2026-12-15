from dataclasses import replace
from pathlib import Path
import json
import tempfile
import unittest

from mcp import Client

from api.mcp import SearchResults, archive_search, mcp_server, publisher_list
from scripts.indexing.summaries import SUMMARY_PREFIX
from scripts.monitoring import AgentRun
from scripts.retrieval.index import PUBLIC, SearchIndex
from scripts.sources.registry import missing_licence_fields, sources
from scripts.retrieval.search import SearchRequest, shown_passages
from tests.test_api import ApiCase, FakeAssistant
from tests.offline_search import PretendReranker, passage, tiny_index

ORDER = ["P10.3", "P10.1", "P10.2", "P11.1", "P12.1", "P12.2"]


class McpSearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        records = [*(passage("eia_news", 10, place, f"Natural gas storage report, paragraph {place}.") for place in (1, 2, 3)),
                   passage("eia_news", 11, 1, "Natural gas storage rose in the East.",
                           heading=f"eia_news document 11\nEIA · 2025\n{SUMMARY_PREFIX}Storage hit a record, says a model."),
                   *(passage("ofgem", 12, place, f"Gas price cap, paragraph {place}.") for place in (1, 2)),
                   passage("bls", 13, 1, "Consumer prices rose 0.2 percent in March.", month="2025-03")]
        self.keywords, self.collection = tiny_index(root, records)
        self.index = SearchIndex("public", root / "archive.sqlite3", self.keywords, "passages", root / "chroma",
                                 frozenset({"eia_news", "ofgem", "bls"}))
        self.search = archive_search(self.index, self.collection, reranker=PretendReranker(ORDER))

    def server(self):
        return mcp_server(self.search, lambda: publisher_list(self.index))

    async def call(self, tool="search_archive", **arguments):
        async with Client(self.server()) as client:
            return await client.call_tool(tool, arguments)

    async def test_the_server_lists_exactly_the_intended_tools(self):
        async with Client(self.server()) as client:
            listed = await client.list_tools()
        # Adding or removing a tool means updating this list on purpose.
        self.assertEqual([tool.name for tool in listed.tools], ["search_archive", "list_publishers"])

    async def test_a_search_returns_the_passages_the_search_module_shows(self):
        result = await self.call(query="natural gas storage")
        self.assertFalse(result.is_error)
        shown = shown_passages(self.collection, SearchRequest("natural gas storage"), self.keywords, question="",
                               multi_part=False, reranker=PretendReranker(ORDER), run=AgentRun("test"))
        passages = result.structured_content["passages"]
        # Two per document, as the agent is shown: P10.2 gives way to the other documents.
        self.assertEqual([p["ref"] for p in passages], list(shown.passages))
        self.assertEqual([p["ref"] for p in passages], ["P10.3", "P10.1", "P11.1", "P12.1", "P12.2"])
        self.assertEqual(passages[0]["text"], "eia_news document 10\n\nNatural gas storage report, paragraph 3.")

    async def test_no_result_carries_a_model_written_summary(self):
        passages = (await self.call(query="natural gas storage")).structured_content["passages"]
        east = next(p for p in passages if p["ref"] == "P11.1")
        self.assertEqual(east["text"], "eia_news document 11\nEIA · 2025\n\nNatural gas storage rose in the East.")
        self.assertNotIn("record", json.dumps(passages))

    async def test_every_result_carries_what_citing_and_crediting_it_needs(self):
        passages = (await self.call(query="natural gas storage")).structured_content["passages"]
        ofgem = next(p for p in passages if p["ref"] == "P12.1")
        self.assertEqual({key: ofgem[key] for key in ("source_id", "publisher", "title", "published_on", "url")},
                         {"source_id": "ofgem", "publisher": "Ofgem", "title": "ofgem document 12",
                          "published_on": "2025-03-01", "url": "https://example.org/12"})
        self.assertIn("Open Government Licence", ofgem["licence"])
        self.assertIn("Ofgem", ofgem["credit"])
        self.assertTrue(all(p["credit"] and p["licence"] for p in passages))

    async def test_a_tagged_edition_carries_its_reference_month(self):
        passages = (await self.call(query="consumer prices", source_id="bls",
                                    reference_months=["2025-03"])).structured_content["passages"]
        self.assertEqual([(p["ref"], p["reference_month"]) for p in passages], [("P13.1", "2025-03")])

    def test_the_public_index_leaves_out_bank_of_england_minutes_and_credits_every_publisher_it_serves(self):
        self.assertNotIn("boe", PUBLIC.publishers)
        entries = {entry["id"]: entry for entry in sources()}
        self.assertEqual([p for p in PUBLIC.publishers if missing_licence_fields(entries[p])], [])

    async def test_a_publisher_without_a_credit_line_fails_rather_than_returning_bare_text(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        registry = root / "sources.json"
        registry.write_text(json.dumps({"sources": [{"id": "eia_news", "licence": "Public domain", "credit": ""}]}))
        search = archive_search(replace(self.index, publishers=None), self.collection, reranker=PretendReranker(),
                                registry=registry)
        with self.assertRaisesRegex(ValueError, "no licence and credit line for eia_news"):
            search("natural gas storage", "eia_news")

    async def test_a_search_for_a_publisher_outside_the_index_replies_with_the_valid_ones(self):
        for publisher in ("boe", "not_a_publisher"):
            result = await self.call(query="bank rate decision", source_id=publisher)
            self.assertFalse(result.is_error)
            self.assertEqual(result.structured_content, {"passages": [], "notes": [
                f"This archive has no publisher {publisher!r}. Valid source_id values: eia_news, bls, ofgem."]})

    async def test_the_publisher_list_shows_what_each_publisher_in_the_index_covers_and_how_to_credit_it(self):
        result = await self.call("list_publishers")
        publishers = result.structured_content["publishers"]
        # Registry order, only the index's publishers.
        self.assertEqual([p["source_id"] for p in publishers], ["eia_news", "bls", "ofgem"])
        self.assertEqual(publishers[2], {
            "source_id": "ofgem", "publisher": "Ofgem",
            "coverage": "Great Britain default tariff cap, electricity and gas unit rates and daily standing charges.",
            "licence": "Open Government Licence v3.0 except where stated", "credit": publishers[2]["credit"],
            "latest_release": "2025-03-01"})
        self.assertIn("Ofgem", publishers[2]["credit"])


class McpOnTheApiTests(ApiCase):
    def rpc(self, client, method, params=None):
        response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                               headers={"Accept": "application/json, text/event-stream"})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["result"]

    def test_the_api_serves_the_server_at_its_own_path_and_searches_only_the_public_index(self):
        opened = []

        def search_over(index, collection):
            opened.append((index.name, collection))
            return lambda query, source_id, months: SearchResults(passages=[], notes=[f"searched {query}"])

        # A local API answers from the full index; its MCP server still searches the public one.
        client = self.client(FakeAssistant(), mcp_search=search_over)
        self.assertEqual([tool["name"] for tool in self.rpc(client, "tools/list")["tools"]],
                         ["search_archive", "list_publishers"])
        result = self.rpc(client, "tools/call", {"name": "search_archive", "arguments": {"query": "gas storage"}})
        self.assertEqual(result["structuredContent"], {"passages": [], "notes": ["searched gas storage"]})
        self.assertEqual(opened, [("public", "collection of public")])
