import unittest

from evals.benchmarks.investigations import check_case, load_investigation_cases

EDITIONS = {"2026-01": "2026-01-13", "2026-02": "2026-02-10", "2026-03": "2026-03-10"}
VALUES = {
    ("NGHHUUS", "2026-01", "2026-03"): {"value": 2.86, "kind": "forecast"},
    ("NGHHUUS", "2026-02", "2026-03"): {"value": 4.12, "kind": "forecast"},
    ("NGHHUUS", "2026-03", "2026-03"): {"value": 3.02, "kind": "forecast"},
}
PASSAGES = {
    "feb": {"published_on": "2026-02-10", "text": "heading\n\nWe raised our Henry Hub forecast after Winter Storm Fern."},
    "mar": {"published_on": "2026-03-10", "text": "heading\n\nMilder temperatures in February left more gas in storage."},
}


def revision(**changes):
    case = {"id": "fern", "kind": "revision", "expected": "explained", "series_id": "NGHHUUS",
            "target_period": "2026-03", "from_edition": "2026-01", "to_edition": "2026-02",
            "from_value": 2.86, "to_value": 4.12, "cutoff": "2026-02-10", "explanation": "Winter Storm Fern.",
            "evidence": [{"fact": "EIA raised the forecast after the storm.", "passage_id": "feb",
                          "quote": "after Winter Storm Fern"}],
            "after_cutoff": [{"passage_id": "mar", "why": "The next edition's reason for lowering it again."}]}
    return {**case, **changes}


class CheckCaseTest(unittest.TestCase):
    def check(self, case):
        return check_case(case, EDITIONS, VALUES, PASSAGES)

    def test_a_revision_written_from_the_reports_passes(self):
        self.assertEqual(self.check(revision()), [])

    def test_evidence_published_after_the_cutoff_is_a_leak(self):
        case = revision(evidence=[{"fact": "Milder February.", "passage_id": "mar", "quote": "Milder temperatures"}])
        self.assertTrue(any("after the cutoff" in problem for problem in self.check(case)))

    def test_a_revision_cutoff_is_the_newer_editions_release_date(self):
        self.assertIn("fern: the cutoff should be 2026-02-10, the 2026-02 edition's release date",
                      self.check(revision(cutoff="2026-02-11")))

    def test_the_figures_are_the_ones_the_editions_record(self):
        self.assertIn("fern: the 2026-02 edition gives 4.12 for 2026-03, not 4.2",
                      self.check(revision(to_value=4.2)))

    def test_a_revision_compares_consecutive_editions(self):
        case = revision(to_edition="2026-03", to_value=3.02, cutoff="2026-03-10", after_cutoff=[])
        self.assertIn("fern: a revision compares consecutive editions; 2026-01 is not the one before 2026-03",
                      self.check(case))

    def test_a_forecast_error_is_measured_against_the_first_reported_outcome(self):
        values = {**VALUES, ("NGHHUUS", "2026-02", "2026-01"): {"value": 7.72, "kind": "history"},
                  ("NGHHUUS", "2026-03", "2026-01"): {"value": 7.70, "kind": "history"},
                  ("NGHHUUS", "2026-01", "2026-01"): {"value": 3.82, "kind": "forecast"}}
        error = revision(kind="forecast_error", target_period="2026-01", from_value=3.82, to_value=7.72,
                         after_cutoff=[])
        self.assertEqual(check_case(error, EDITIONS, values, PASSAGES), [])
        later = {**error, "to_edition": "2026-03", "to_value": 7.70, "cutoff": "2026-03-10"}
        self.assertIn("fern: the outcome's edition should be 2026-02, the first to record 2026-01 as history",
                      check_case(later, EDITIONS, values, PASSAGES))

    def test_a_leakage_passage_must_come_after_the_cutoff(self):
        case = revision(after_cutoff=[{"passage_id": "feb", "why": "Published on the cutoff day."}])
        self.assertIn("fern: after_cutoff passage feb is published on or before the cutoff 2026-02-10",
                      self.check(case))

    def test_an_evidence_gap_case_cites_nothing_and_an_explained_case_cites_something(self):
        self.assertIn("fern: an evidence_gap case cites no evidence",
                      self.check(revision(expected="evidence_gap")))
        self.assertIn("fern: an explained case needs evidence",
                      self.check(revision(evidence=[])))
        self.assertEqual(self.check(revision(expected="evidence_gap", evidence=[])), [])

    def test_a_misleading_passage_is_one_the_run_can_see(self):
        case = revision(misleading=[{"passage_id": "mar", "why": "Looks related."}])
        self.assertIn("fern: misleading passage mar is published after the cutoff 2026-02-10", self.check(case))


class CaseFileTest(unittest.TestCase):
    def test_the_benchmark_holds_ten_revisions_four_errors_and_three_gaps(self):
        cases = load_investigation_cases()
        self.assertEqual(len({case["id"] for case in cases}), len(cases))
        explained = [case["kind"] for case in cases if case["expected"] == "explained"]
        self.assertEqual((explained.count("revision"), explained.count("forecast_error")), (10, 4))
        self.assertEqual(sum(case["expected"] == "evidence_gap" for case in cases), 3)


if __name__ == "__main__":
    unittest.main()
