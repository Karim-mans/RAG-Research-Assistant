"""Where model calls go: the provider by default, the self-hosted gateway when one is configured."""

import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import httpx
import yaml
from langchain_core.messages import AIMessage

from api import spend
from scripts import gateway
from scripts.indexing import embeddings
from scripts.rag_assistant.research_agent.utils import models
from scripts.rag_assistant.research_agent.runner import run_question
from scripts.rag_assistant.research_agent.utils.run_figures import run_cost
from scripts.retrieval.index import archive_index

NO_ARCHIVE = archive_index(Path("missing.sqlite3"))
CLAIM = {"ref": "P2.1", "quote": "stocks increased", "statement": "Stocks increased."}


class EndpointTests(unittest.TestCase):
    def test_without_a_gateway_calls_go_to_the_providers_with_their_own_keys(self):
        self.assertEqual(gateway.openai_endpoint({}), ("https://api.openai.com/v1", "OPENAI_API_KEY"))
        self.assertEqual(gateway.cohere_endpoint({}), (None, "COHERE_API_KEY"))

    def test_with_a_gateway_every_call_goes_through_it_with_the_gateway_key(self):
        env = {"RAG_GATEWAY_URL": "http://gateway:4000/"}
        self.assertEqual(gateway.openai_endpoint(env), ("http://gateway:4000/v1", "RAG_GATEWAY_KEY"))
        self.assertEqual(gateway.cohere_endpoint(env), ("http://gateway:4000", "RAG_GATEWAY_KEY"))

    def test_an_empty_setting_means_no_gateway(self):
        self.assertEqual(gateway.openai_endpoint({"RAG_GATEWAY_URL": " "})[1], "OPENAI_API_KEY")


class ClientTests(unittest.TestCase):
    def test_the_chat_model_and_embedder_use_the_configured_endpoint(self):
        env = {"RAG_GATEWAY_URL": "http://gateway:4000", "RAG_GATEWAY_KEY": "offline"}
        with patch.dict(os.environ, {**env, "OPENAI_API_KEY": ""}):
            chat, embedder = models.chat_model(env), embeddings.article_embedder(env)
        self.assertEqual(chat.openai_api_base, "http://gateway:4000/v1")
        self.assertTrue(chat.include_response_headers)  # the cost header reaches the run
        self.assertEqual((embedder.api_base, embedder.api_key_env_var), ("http://gateway:4000/v1", "RAG_GATEWAY_KEY"))

    def test_without_a_gateway_the_embedder_keeps_the_settings_the_index_was_built_with(self):
        with patch.dict(os.environ, OPENAI_API_KEY="offline"):
            embedder = embeddings.article_embedder({"OPENAI_API_KEY": "offline"})
            # What article_embedder returned before the gateway, and what the live collection records.
            before = embeddings.OpenAIEmbeddingFunction(model_name=embeddings.MODEL, api_key_env_var="OPENAI_API_KEY",
                                                        api_base="https://api.openai.com/v1")
        self.assertEqual(embedder.get_config(), before.get_config())
        self.assertEqual(embedder.name(), before.name())

    def test_an_embedding_is_charged_from_the_gateway_or_else_from_the_reported_tokens(self):
        def reply(headers):
            return httpx.Response(200, headers=headers, json={"data": [], "usage": {"prompt_tokens": 50}},
                                  request=httpx.Request("POST", "http://gateway:4000/v1/embeddings"))

        calls = []
        with gateway.metering(calls):
            embeddings.charge_embedding(reply({gateway.COST_HEADER: "0.0000013"}))
            embeddings.charge_embedding(reply({}))
        # text-embedding-3-small at $0.02 per million tokens: 50 tokens is $0.000001.
        self.assertEqual([(c["kind"], c["cost_usd"], c["cost_source"]) for c in calls],
                         [("embedding", 0.0000013, "gateway"), ("embedding", 0.000001, "estimate")])


class DeployedGatewayTests(unittest.TestCase):
    """The gateway's own settings keep message contents out of its logs and database, and serve only the app's models."""

    root = Path(__file__).resolve().parents[1] / "deploy"

    def test_the_gateway_stores_and_logs_no_prompt_or_evidence_text(self):
        config = yaml.safe_load((self.root / "gateway" / "config.yaml").read_text())
        self.assertIs(config["litellm_settings"]["turn_off_message_logging"], True)
        self.assertNotIn("callbacks", config["litellm_settings"])
        self.assertNotIn("success_callback", config["litellm_settings"])
        self.assertIs(config["general_settings"]["store_prompts_in_spend_logs"], False)
        self.assertIs(config["general_settings"]["disable_error_logs"], True)

    def test_it_serves_the_models_the_app_asks_for_and_no_other(self):
        config = yaml.safe_load((self.root / "gateway" / "config.yaml").read_text())
        self.assertEqual({m["model_name"] for m in config["model_list"]},
                         {models.ANSWER_MODEL, embeddings.MODEL, "rerank-v5.0-pro"})
        for entry in config["model_list"]:
            self.assertTrue(entry["litellm_params"]["api_key"].startswith("os.environ/"))  # no key in the file

    def test_the_gateways_daily_budget_equals_the_spend_cap_and_resets_each_day(self):
        settings = yaml.safe_load((self.root / "gateway" / "config.yaml").read_text())["litellm_settings"]
        compose = yaml.safe_load((self.root / "compose.yaml").read_text())["services"]["api"]["environment"]
        self.assertEqual(settings["max_budget"], spend.DAILY_SPEND_CAP_USD)
        self.assertEqual(compose["RAG_API_SPEND_CAP_USD"], f"${{RAG_API_SPEND_CAP_USD:-{spend.DAILY_SPEND_CAP_USD:g}}}")
        self.assertEqual(settings["budget_duration"], "1d")

    def test_a_fallback_route_has_its_place_but_none_is_configured(self):
        text = (self.root / "gateway" / "config.yaml").read_text()
        self.assertNotIn("fallbacks", yaml.safe_load(text)["router_settings"])
        self.assertIn("# fallbacks:", text)

    def test_compose_pins_the_gateway_image_publishes_no_port_and_holds_no_secret(self):
        services = yaml.safe_load((self.root / "compose.yaml").read_text())["services"]
        gateway_service = services["gateway"]
        self.assertRegex(gateway_service["image"], r"^ghcr\.io/berriai/litellm:v\d+\.\d+\.\d+@sha256:[0-9a-f]{64}$")
        self.assertNotIn("ports", gateway_service)
        self.assertNotIn("ports", services["gateway-db"])
        self.assertEqual(gateway_service["profiles"], ["gateway"])  # off unless switched on
        for name in ("LITELLM_MASTER_KEY", "LITELLM_SALT_KEY", "OPENAI_API_KEY", "COHERE_API_KEY"):
            self.assertIsNone(gateway_service["environment"][name])  # passed through, never given a value
        self.assertIsNone(services["api"]["environment"]["RAG_GATEWAY_KEY"])


class ReportedCostTests(unittest.TestCase):
    def test_the_gateway_cost_header_is_read_as_dollars(self):
        self.assertEqual(gateway.reported_cost({"x-litellm-response-cost": "0.00042"}), 0.00042)

    def test_a_missing_or_unreadable_header_is_no_cost(self):
        for headers in (None, {}, {"x-litellm-response-cost": "None"}, {"x-litellm-response-cost": "-1"}):
            self.assertIsNone(gateway.reported_cost(headers))


class MeterTests(unittest.TestCase):
    def test_charges_inside_a_meter_are_kept_and_outside_dropped(self):
        gateway.charge("rerank", "rerank-v5.0-pro", 0.001, "gateway")
        calls = []
        with gateway.metering(calls):
            gateway.charge("embedding", "text-embedding-3-small", None, None)
        gateway.charge("rerank", "rerank-v5.0-pro", 0.002, "gateway")
        self.assertEqual(calls, [{"kind": "embedding", "model": "text-embedding-3-small", "cost_usd": None,
                                  "cost_source": None}])



def costed(name, cost, **args):
    """A fake answer-model reply whose headers carry the gateway's cost, as LangChain passes them on."""
    headers = {} if cost is None else {gateway.COST_HEADER: str(cost)}
    return AIMessage(content=[], tool_calls=[{"name": name, "args": args, "id": name}],
                     usage_metadata={"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100},
                     response_metadata={"status": "completed", "headers": headers})


class RunThroughGatewayTests(unittest.TestCase):
    """A run whose calls go through a (fake) gateway saves each call's reported cost, and its figures sum them."""

    def setUp(self):
        self.enterContext(patch.dict(os.environ, RAG_GATEWAY_URL="http://gateway.test:4000", RAG_GATEWAY_KEY="offline",
                                     OPENAI_API_KEY="", COHERE_API_KEY=""))
        self.cohere = self.enterContext(patch("scripts.retrieval.rerank.cohere_client")).return_value
        self.cohere.with_raw_response.rerank.side_effect = lambda **kw: SimpleNamespace(
            headers={gateway.COST_HEADER: "0.0004"},
            data=SimpleNamespace(results=[SimpleNamespace(index=i, relevance_score=1.0) for i in range(kw["top_n"])]))
        self.collection = Mock()
        self.collection.count.return_value = 1
        meta = dict(snapshot_id=2, content_hash="abc", canonical_url="https://example.com/gas", title="Gas storage",
                    published_on="2026-11-18", retrieved_at="2026-11-18", paragraph_start=2, paragraph_end=2)
        self.collection.query.return_value = {"ids": [["doc:2:abc:1"]], "documents": [["Working gas stocks increased."]],
                                              "metadatas": [[meta]], "distances": [[0.25]]}
        llm = self.enterContext(patch("scripts.rag_assistant.research_agent.utils.nodes.llm"))
        self.invoke = llm.bind_tools.return_value.invoke

    def ask(self):
        return run_question("How did gas stocks change?", collection=self.collection, index=NO_ARCHIVE)

    def test_each_call_keeps_the_gateways_cost_and_the_run_cost_is_their_sum(self):
        self.invoke.side_effect = [costed("search_articles", 0.0021, parts=[{"query": "gas stocks"}]),
                                   costed("finish_answer", 0.0013, claims=[CLAIM], limitation=None)]
        saved = self.ask()
        self.assertEqual(saved.outcome, "cited_answer")
        self.assertEqual([c["cost_usd"] for c in saved.model_call_log], [0.0021, 0.0013])
        self.assertEqual(saved.service_call_log, [{"kind": "rerank", "model": "rerank-v5.0-pro", "cost_usd": 0.0004,
                                                   "cost_source": "gateway"}])
        self.cohere.rerank.assert_not_called()  # the raw call is the one that carries the header
        figures = run_cost(saved)
        self.assertAlmostEqual(figures["total"], 0.0038)
        self.assertEqual(figures["unpriced_calls"], 0)
        self.assertAlmostEqual(figures["by_model"]["gpt-6-luna"], 0.0034)
        self.assertAlmostEqual(figures["by_model"]["rerank-v5.0-pro"], 0.0004)

    def test_a_call_the_gateway_did_not_cost_is_estimated_from_its_tokens(self):
        # gpt-6-luna at $0.10 in and $0.50 out per million: 1,000 in and 100 out is $0.00015.
        self.invoke.side_effect = [costed("search_articles", None, parts=[{"query": "gas stocks"}]),
                                   costed("finish_answer", 0.0013, claims=[CLAIM], limitation=None)]
        figures = run_cost(self.ask())
        self.assertAlmostEqual(figures["total"], 0.00015 + 0.0013 + 0.0004)


if __name__ == "__main__":
    unittest.main()
