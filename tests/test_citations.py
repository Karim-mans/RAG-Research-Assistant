import unittest

from scripts.rag_assistant.research_agent.utils.citations import cited_answer, comparable, verified_source
from scripts.rag_assistant.research_agent.utils.objects import Citation, Claim, Finish


def source(text, **meta):
    return {"text": text, "title": "Report", "snapshot_id": 1, "canonical_url": "https://example.org/report",
            "published_on": "2025-06-01", "paragraph_start": 1, "paragraph_end": 1, **meta}


class QuoteCheckTests(unittest.TestCase):
    def test_spacing_and_typography_do_not_change_a_quote(self):
        # Web extraction leaves a space where a link ended before a comma; the model quotes the sentence as read.
        passage = source("Passenger volumes, as measured by the Transportation Security Administration , declined "
                         "in the second quarter ( compared with 2024 ) and producers’ margins fell 3 %.")
        quote = ("Transportation Security Administration, declined in the second quarter (compared with 2024) "
                 "and producers' margins fell 3%.")
        self.assertIs(verified_source(Citation(ref="P1.1", quote=quote), "Passengers declined.", {"P1.1": passage}),
                      passage)
        self.assertEqual(comparable("a – b  ,c"), "a - b,c")

    def test_a_changed_word_or_an_added_full_stop_is_still_rejected(self):
        evidence = {"P1.1": source("Other biofuels include renewable naphtha and other emerging fuels that are in use.")}
        for quote in ("Other biofuels include renewable diesel", "Other biofuels include renewable naphtha and other emerging."):
            with self.assertRaisesRegex(ValueError, "exact supporting quote"):
                verified_source(Citation(ref="P1.1", quote=quote), "Biofuels.", evidence)

    def test_a_quote_must_match_whole_numbers_and_words(self):
        evidence = {"P1.1": source("Prices rose 0.5% in March and fell 2.5 points in April, 1,250 rigs.")}
        for quote in ("5% in March", "fell 2", "250 rigs", "rices rose"):
            with self.subTest(quote), self.assertRaisesRegex(ValueError, "exact supporting quote"):
                verified_source(Citation(ref="P1.1", quote=quote), "Prices.", evidence)
        for quote in ("0.5% in March", "fell 2.5 points", "1,250 rigs.", "Prices rose"):
            with self.subTest(quote):
                self.assertIs(verified_source(Citation(ref="P1.1", quote=quote), "Prices.", evidence), evidence["P1.1"])

    def test_a_quote_from_the_expanded_passage_cites_that_passage(self):
        evidence = {"P1.2": source("Refinery closures present risk."),
                    "P1.2-context": source("Refinery closures present risk. If realized, the closures are likely to "
                                           "add to price volatility.", paragraph_end=2)}
        claim = Claim(statement="Closures may add volatility.", ref="P1.2",
                      quote="the closures are likely to add to price volatility.")
        answer = cited_answer(Finish(claims=[claim], limitation=None), evidence)
        self.assertIn("Closures may add volatility. [P1.2-context]", answer)
        self.assertIn("[P1.2-context] Report", answer)
        self.assertNotIn("[P1.2] ", answer)
