import unittest
from unittest.mock import MagicMock

from scripts.retrieval.dense import DenseHit, passage_count
from scripts.retrieval.hybrid import Hit, fuse
from scripts.retrieval.keyword import KeywordHit


def meta(snapshot, start, end=None):
    return {"snapshot_id": snapshot, "paragraph_start": start, "paragraph_end": end or start}


class PassageCountTests(unittest.TestCase):
    def test_a_collection_is_counted_once_and_an_empty_one_again(self):
        collection = MagicMock()
        collection.count.side_effect = [0, 7, 9]
        self.assertEqual([passage_count(collection) for _ in range(3)], [0, 7, 7])
        self.assertEqual(collection.count.call_count, 2)


class FuseTests(unittest.TestCase):
    def test_a_passage_found_by_both_branches_keeps_both_ranks(self):
        keyword = [KeywordHit("a", "T\n\nalpha", meta(1, 1), keyword_rank=1, bm25=9.0),
                   KeywordHit("b", "T\n\nbeta", meta(2, 1), keyword_rank=2, bm25=5.0)]
        dense = [DenseHit("b", "T\n\nbeta", meta(2, 1), vector_rank=1, cosine=0.8),
                 DenseHit("c", "T\n\ngamma", meta(3, 1), vector_rank=2, cosine=0.7)]
        fused = fuse(keyword, dense, 3)
        self.assertEqual([h.id for h in fused], ["b", "a", "c"])
        self.assertTrue(all(isinstance(h, Hit) for h in fused))
        self.assertEqual((fused[0].keyword_rank, fused[0].vector_rank, fused[0].bm25, fused[0].cosine), (2, 1, 5.0, 0.8))
        self.assertEqual((fused[2].keyword_rank, fused[2].vector_rank), (None, 2))
        self.assertAlmostEqual(fused[0].rrf, 1 / 62 + 1 / 61)

    def test_overlapping_passages_from_one_section_are_collapsed(self):
        words = "one two three four five six seven eight"
        keyword = [KeywordHit("a", f"T\n\n{words}", meta(1, 1, 2), keyword_rank=1, bm25=2.0),
                   KeywordHit("b", f"T\n\n{words} nine", meta(1, 2, 3), keyword_rank=2, bm25=1.0),
                   KeywordHit("c", f"T\n\n{words}", meta(2, 1, 2), keyword_rank=3, bm25=0.5)]
        self.assertEqual([h.id for h in fuse(keyword, [], 5)], ["a", "c"])
