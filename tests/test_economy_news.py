"""Which news items are about inflation or interest rates (scripts/sources/economy_news.py).

The sample is titles and opening sentences as the collectors saved them (EIA, Federal Reserve, ONS, BLS, Ofgem). Items
marked "made up" are invented, and so are the two ONS openings, which the rules never read. Several items mention
inflation or interest rates only in passing, as nearly every economic or energy release does."""

from datetime import date
import unittest

from scripts.ingestion.common import document
from scripts.sources import economy_news

# (publisher, title, opening, topics)
SAMPLE = [
    # About them, and the title says so.
    ("ons", "Consumer price inflation, UK: November 2026",
     "The Consumer Prices Index including owner occupiers' housing costs (CPIH) rose by 3.4% in the 12 months to "
     "November 2026.", ["inflation"]),
    ("bls", "Consumer Price Index — November 2026", "", ["inflation"]),
    ("fed", "FOMC policy statement — 2026-04-29",
     "Recent indicators suggest that economic activity has been expanding at a solid pace. Job gains have remained low, "
     "on average, and the unemployment rate has been little changed in recent months. Inflation is elevated, in part "
     "reflecting the recent increase in global energy prices.", ["interest_rates"]),
    ("fed", "Minutes of the Federal Open Market Committee — 2026-10-28", "", ["interest_rates"]),
    ("eia_news", "Fed holds interest rates as inflation eases (made up)", "", ["inflation", "interest_rates"]),
    # In passing only: the title names an energy subject, so the opening is not read.
    ("eia_news", "U.S. oil companies spent less on interest over the last decade despite higher rates",
     "Higher oil prices, increased drilling efficiency, and structurally lower debt needs have contributed to lower "
     "interest expenses for some publicly traded U.S. oil companies over the past decade, despite the level of "
     "interest rates across the economy being relatively high.", []),
    ("eia_news", "U.S. retail gasoline prices fall below $3 per gallon, the lowest since 2021",
     "On December 1, 2025, the U.S. average retail price of regular gasoline fell below $3.00 per gallon (gal) to "
     "$2.98/gal. When adjusted for inflation, the December 1 price is the lowest average U.S. gasoline price since "
     "February 2021.", []),
    ("eia_news", "U.S. electricity prices continue steady increase",
     "Retail electricity prices have increased faster than the rate of inflation since 2022, and we expect them to "
     "continue increasing through 2026.", []),
    ("ofgem", "Energy price cap will rise by 0.2% from January",
     "Energy regulator Ofgem has today (Friday 21 November) announced a 0.2% rise of the energy price cap for the "
     "period covering January to March 2026.", []),
    ("ons", "GDP monthly estimate, UK: October 2026",
     "Monthly real gross domestic product (GDP) is estimated to have grown by 0.1% in October 2026, as interest rates "
     "and inflation weighed on spending.", []),
    # The title names no subject: the opening counts, but only from a publisher whose opening is the news.
    ("eia_news", "What our survey found this quarter (made up)",
     "Higher interest rates slowed new projects in the third quarter, our survey found.", ["interest_rates"]),
    ("ofgem", "Statement on supplier finances (made up)",
     "Higher interest rates have raised suppliers' borrowing costs, Ofgem said today.", []),
]


class EconomyNewsTest(unittest.TestCase):
    def test_the_sample_gets_the_topics_its_title_gives_and_nothing_from_passing_mentions(self):
        for source, title, opening, expected in SAMPLE:
            with self.subTest(title):
                doc = document(source, "https://example.org/item", title, date(2026, 12, 1), "release")
                doc["paragraphs"] = [opening]
                self.assertEqual(economy_news.topics(title, economy_news.opening_words(doc)), expected)

    def test_the_opening_is_the_first_paragraph_that_is_not_a_note_about_the_article_cut_at_a_word(self):
        doc = document("eia_news", "https://example.org/item", "A title", date(2026, 12, 1), "article")
        doc["paragraphs"] = ["", "This article was updated on December 2 to correct a figure.", "Prices " * 100]
        opening = economy_news.opening_words(doc)
        self.assertTrue(opening.startswith("Prices Prices") and opening.endswith(" …"))
        self.assertLessEqual(len(opening), economy_news.OPENING_LENGTH)

    def test_the_switch_is_off_until_the_rules_are_checked_by_hand(self):
        self.assertFalse(economy_news.SHOW_ECONOMY_TOPICS)


if __name__ == "__main__":
    unittest.main()
