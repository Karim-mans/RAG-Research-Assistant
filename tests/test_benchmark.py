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
