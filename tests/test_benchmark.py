import unittest

from evals.benchmarks.cases import load_cases, retrieval_cases
from evals.benchmarks.draft import Draft, Evidence, candidate


class BenchmarkTests(unittest.TestCase):
    def test_pilot_is_part_of_development_only(self):
        pilot = {case["id"] for case in load_cases("pilot")}
        ids = [{c["id"] for c in load_cases(s)} for s in ("development", "validation", "release")]
        self.assertTrue(pilot <= ids[0])
        self.assertEqual([len(s) for s in ids], [40, 20, 20])
        self.assertEqual(len(set.union(*ids)), 80)

    def test_retrieval_and_answer_views(self):
        cases = {c["id"]: c for c in load_cases("development")}
        retrieval = {c["id"]: c for c in retrieval_cases("development")}
        trend = cases["us-early-inflation"]
        self.assertEqual(len(trend["anchors"]), 6)
        self.assertIn(trend["synthesis"], trend["expected_answer"])
        self.assertEqual(retrieval[trend["id"]]["facts"], trend["facts"])
        partial = cases["sep-oct-cpi-gap"]
        self.assertIn(partial["limitation"], partial["expected_answer"])
        self.assertIn(partial["id"], retrieval)
        self.assertNotIn("october-monthly-gap", retrieval)
        self.assertEqual(cases["october-monthly-gap"]["answerability"], "unanswerable")

    def test_visitor_questions_load_without_references_and_outside_the_splits(self):
        visitors = load_cases("visitor")
        kinds = [c["kind"] for c in visitors]
        self.assertTrue(25 <= len(visitors) <= 35)
        self.assertEqual(set(kinds), {"everyday", "analyst", "unanswerable"})
        self.assertGreater(kinds.count("everyday"), kinds.count("analyst"))
        self.assertTrue(2 <= kinds.count("unanswerable") <= 4)
        for case in visitors:
            self.assertEqual((case["facts"], case["anchors"], case["expected_answer"]), ({}, {}, ""))
            self.assertEqual(case["answerability"],
                             "unanswerable" if case["kind"] == "unanswerable" else "answerable")
        self.assertEqual(retrieval_cases("visitor"), [])
        ids = {c["id"] for c in visitors}
        self.assertEqual(len(ids), len(visitors))
        splits = set().union(*({c["id"] for c in load_cases(s)} for s in ("development", "validation", "release")))
        self.assertFalse(ids & splits)

    def test_drafts_require_distinct_document_support_and_verbatim_quotes(self):
        pack = {
            "S1": dict(key="first", document="oct", text="costs steady", original="costs steady"),
            "S2": dict(key="second", document="dec", text="colder weather", original="colder weather"),
        }
        draft = Draft(id="update", kind="revision", question="What changed?", synthesis="Higher costs.",
                      evidence=[Evidence(source="S1", fact="October was steady.", quote="steady")])
        with self.assertRaisesRegex(ValueError, "left out"):
            candidate(draft, pack, "winter")
        draft.evidence.append(Evidence(source="S2", fact="December was colder.", quote="hotter"))
        with self.assertRaisesRegex(ValueError, "unsupported"):
            candidate(draft, pack, "winter")
        draft.evidence[-1].quote = "colder weather"
        row = candidate(draft, pack, "winter")
        self.assertEqual([e["passage_id"] for e in row["evidence"]], ["first", "second"])


class SourcePackTest(unittest.TestCase):
    """Drafting picks its sources by ref from a tiny corpus written to a temporary folder."""

    def test_sources_are_refs_and_the_drafting_model_sees_no_summary_line(self):
        from contextlib import closing
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from evals.benchmarks.draft import source_pack
        from scripts.retrieval.corpus import Passage, open_corpus, save_corpus

        def passage(document, snapshot, position, text):
            meta = {"snapshot_id": snapshot, "source_id": document.split(":")[0], "document_id": document,
                    "title": f"Title {snapshot}", "published_on": "2026-05-01"}
            return Passage(f"{document}:{snapshot}:hash:{position}", text, meta)

        path = Path(self.enterContext(TemporaryDirectory())) / "eia.passages.sqlite3"
        save_corpus(path, [
            passage("eia_news:1", 33, "1", "Stocks\nEIA · 1 May 2026\nSummary: Stocks fell sharply.\n\nStocks fell 2 percent."),
            passage("bls:cpi", 2164, "page-1.3", "CPI\nBLS · 12 May 2026\n\nAll items rose 3.0 percent."),
        ])
        db = self.enterContext(closing(open_corpus(path)))

        pack = source_pack(db, ["P33.1", "P2164.page-1.3"])
        self.assertEqual({label: s["key"] for label, s in pack.items()},
                         {"S1": "eia_news:1:33:hash:1", "S2": "bls:cpi:2164:hash:page-1.3"})
        self.assertEqual(pack["S1"]["text"], "Stocks EIA · 1 May 2026 Stocks fell 2 percent.")
        self.assertNotIn("Summary", pack["S1"]["original"])
        # The old snapshot:suffix selector is refused with the ref it means.
        with self.assertRaisesRegex(ValueError, r"P33\.1"):
            source_pack(db, ["33:1", "P2164.page-1.3"])
        with self.assertRaisesRegex(ValueError, "No archived passage for P33.2"):
            source_pack(db, ["P33.2", "P2164.page-1.3"])
