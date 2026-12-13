from types import SimpleNamespace
import unittest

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

    def test_an_invalid_ranking_is_a_rerank_error(self):
        with self.assertRaisesRegex(RerankError, "incomplete or invalid"):
            rerank_passages("q", {"A": "a", "B": "b"}, self.client([0, 0]), top_n=2)
