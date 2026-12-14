"""The evidence gap line is asked for only when the gap changes how a visitor should read the answer.

The model learns when to fill `limitation` from two places: the system prompt and the finish_answer tool schema.
Both must say the same thing, and neither may name a publisher (the prompt describes how to answer, not where).
"""

from datetime import date
import re
import unittest

from scripts.rag_assistant.research_agent.utils.prompts import instructions
from scripts.rag_assistant.research_agent.utils.tools import finish_answer
from scripts.sources.publishers import SOURCE_IDS

# Publisher IDs and the names and acronyms a prompt could use for them.
NAMES = (*SOURCE_IDS, "EIA", "Today in Energy", "Short-Term Energy Outlook", "STEO", "BLS", "Bureau of Labor Statistics",
         "ONS", "Office for National Statistics", "Federal Reserve", "FOMC", "Bank of England", "BoE", "Ofgem",
         "Clean Energy Wire", "CLEW", "House of Commons")


def limitation_guidance():
    """What the model reads about limitation: the prompt and the tool's field description."""
    field = finish_answer.tool_call_schema.model_json_schema()["properties"]["limitation"]["description"]
    return {"prompt": instructions(date(2026, 12, 14)), "field": field}


class EvidenceGapGuidanceTest(unittest.TestCase):
    def test_a_complete_but_imperfect_answer_is_not_a_reason_for_a_gap_line(self):
        # The old rule ("null when the answer is complete") made the model add a gap line to half the answers.
        for where, text in limitation_guidance().items():
            with self.subTest(where):
                self.assertNotIn("null for limitation when the answer is complete", text.lower())
                self.assertNotIn("null when the answer is complete", text.lower())

    def test_both_name_the_gaps_that_change_how_the_answer_reads(self):
        for where, text in limitation_guidance().items():
            with self.subTest(where):
                lowered = " ".join(text.lower().split())
                self.assertIn("how the visitor should read the answer", lowered)
                self.assertIn("forecast", lowered)          # a forecast where the visitor asked for an outcome
                self.assertIn("assum", lowered)             # a place or period the visitor did not state
                self.assertIn("what is missing and why", lowered)

    def test_a_stated_gap_stays_even_when_a_claim_mentions_it(self):
        # "If you mean the UK" in a claim does not replace the gap line for an assumed place.
        for where, text in limitation_guidance().items():
            with self.subTest(where):
                self.assertIn("even when a claim already mentions it", " ".join(text.split()))

    def test_a_later_release_not_yet_out_is_not_a_gap(self):
        # Read against today's date, every "now" question had a source older than today, so the agent wrote
        # "no November edition" or "the December meeting is not indexed" on answers that were complete.
        for where, text in limitation_guidance().items():
            with self.subTest(where):
                lowered = " ".join(text.lower().split())
                self.assertIn("latest release the archive holds answers", lowered)
                self.assertIn("not yet published is not a gap", lowered)

    def test_an_old_source_is_a_gap_only_for_a_named_period_or_a_late_release(self):
        for where, text in limitation_guidance().items():
            with self.subTest(where):
                lowered = " ".join(text.lower().split())
                self.assertIn("predates a period the question names", lowered)
                self.assertIn("older than the publisher's usual schedule", lowered)

    def test_neither_names_a_publisher(self):
        for where, text in limitation_guidance().items():
            for name in NAMES:
                with self.subTest(where=where, name=name):
                    self.assertIsNone(re.search(rf"\b{re.escape(name)}\b", text))


if __name__ == "__main__":
    unittest.main()
