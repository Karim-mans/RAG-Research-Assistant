import math
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

from scripts import gateway
from scripts.retrieval import rerank
from scripts.retrieval.rerank import RerankError, rerank_passages


class CohereRerankerTests(unittest.TestCase):
    """rerank_passages is the production reranker; a stub client stands in for Cohere's."""

    def client(self, positions, meta=None):
        response = SimpleNamespace(results=[SimpleNamespace(index=i, relevance_score=1.0) for i in positions], meta=meta)
        return SimpleNamespace(rerank=lambda **request: response)

    def test_returns_refs_in_cohere_order_and_the_billed_units(self):
        billed = SimpleNamespace(billed_units=SimpleNamespace(search_units=1))
        self.assertEqual(rerank_passages("q", {"A": "a", "B": "b"}, self.client([1, 0], billed), top_n=2), (["B", "A"], 1))
        self.assertEqual(rerank_passages("q", {"A": "a"}, self.client([0]), top_n=1), (["A"], None))

    def rerank_charges(self, meta, env=None):
        with patch.dict(os.environ, env or {}), gateway.metering([]) as calls:
            rerank_passages("q", {"A": "a"}, self.client([0], meta), top_n=1)
        return calls

    def test_without_a_gateway_a_rerank_is_charged_an_estimate_from_its_search_units(self):
        billed = SimpleNamespace(billed_units=SimpleNamespace(search_units=2))
        self.assertEqual(self.rerank_charges(billed), [{"kind": "rerank", "model": "rerank-v5.0-pro",
                                                        "cost_usd": 0.005, "cost_source": "estimate"}])

    def test_the_price_per_search_unit_is_a_setting(self):
        billed = SimpleNamespace(billed_units=SimpleNamespace(search_units=1))
        (call,) = self.rerank_charges(billed, {"RAG_RERANK_USD_PER_SEARCH": "0.002"})
        self.assertEqual(call["cost_usd"], 0.002)

    def test_a_bad_price_setting_stops_the_search_before_cohere_is_called(self):
        def never(**request):
            raise AssertionError("Cohere was called")
        with patch.dict(os.environ, {"RAG_RERANK_USD_PER_SEARCH": "$0.0025"}), self.assertRaisesRegex(ValueError, "RAG_RERANK"):
            rerank_passages("q", {"A": "a"}, SimpleNamespace(rerank=never), top_n=1)

    def test_a_rerank_billed_by_the_token_is_priced_from_its_tokens(self):
        # The reply in Cohere's own API reference for this model bills 192 tokens and names no search units.
        for units in (None, 1):
            with self.subTest(units):
                billed = SimpleNamespace(billed_units=SimpleNamespace(search_units=units, input_tokens=192.0))
                self.assertEqual(self.rerank_charges(billed), [{"kind": "rerank", "model": "rerank-v5.0-pro",
                                                                "cost_usd": 0.0000096, "cost_source": "estimate"}])

    def test_a_rerank_that_reports_nothing_is_charged_the_most_it_can_have_cost(self):
        # A call counted as free never reaches the spend cap.
        silent = SimpleNamespace(billed_units=SimpleNamespace(search_units=None, input_tokens=None))
        nothing = SimpleNamespace(billed_units=SimpleNamespace(search_units=0, input_tokens=0))
        # Nor does a count that cannot be right: it would lower the day's total, or make the question's no number at all.
        wrong = [SimpleNamespace(billed_units=SimpleNamespace(search_units=units, input_tokens=tokens))
                 for units, tokens in ((None, -5200), (None, 0.5), (None, math.nan), (None, math.inf), (None, "192"),
                                       (-1, None), (math.nan, None), (math.inf, None))]
        for meta in (None, silent, nothing, *wrong):
            with self.subTest(meta):
                self.assertEqual(self.rerank_charges(meta), [{"kind": "rerank", "model": "rerank-v5.0-pro",
                                                              "cost_usd": 0.0025, "cost_source": "estimate"}])
        passages = {f"P{n}": "a" for n in range(101)}  # one search holds up to 100 documents
        with gateway.metering([]) as calls:
            rerank_passages("q", passages, self.client(range(101)), top_n=101)
        self.assertEqual(calls[0]["cost_usd"], 0.005)
        one_token = SimpleNamespace(billed_units=SimpleNamespace(search_units=None, input_tokens=1))
        with gateway.metering([]) as calls:  # two passages cannot come to one token
            rerank_passages("q", {"A": "a", "B": "b"}, self.client([0, 1], one_token), top_n=2)
        self.assertEqual(calls[0]["cost_usd"], 0.0025)
        # Past what one search buys, a token for every byte: the query again with each passage, and 2 for each pair.
        with gateway.metering([]) as calls:
            rerank_passages("é" * 50, {"A": "a" * 60_000, "B": "é" * 20_000}, self.client([0, 1]), top_n=2)
        self.assertEqual(calls[0]["cost_usd"], round((60_000 + 40_000 + 2 * 100 + 2 * 2) * 0.05 / 1_000_000, 9))

    def test_an_invalid_ranking_is_a_rerank_error(self):
        with self.assertRaisesRegex(RerankError, "incomplete or invalid"):
            rerank_passages("q", {"A": "a", "B": "b"}, self.client([0, 0]), top_n=2)


class PriceSettingTests(unittest.TestCase):
    def test_the_server_default_matches_the_code_default(self):
        compose = yaml.safe_load((Path(__file__).resolve().parents[1] / "deploy/compose.yaml").read_text())
        setting = compose["services"]["api"]["environment"][rerank.PRICE_SETTING]
        self.assertEqual(float(setting.split(":-")[1].rstrip("}")), rerank.DEFAULT_USD_PER_SEARCH)
