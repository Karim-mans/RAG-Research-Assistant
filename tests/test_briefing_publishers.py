"""When a sentence may name who published its claims' source, and the day that source came out (publishers.py), read
through the whole code check as a night reads it. Offline."""

import unittest

from scripts.briefing import checking, writing
from scripts.sources.registry import official_publishers, public_publishers, sources

WIRE = "Clean Energy Wire"
OUTLOOK = {"date": "2026-02-10", "publisher": "EIA", "publication": "Short-Term Energy Outlook"}
ARTICLE = {"date": "2026-02-10", "publisher": "EIA", "publication": "Today in Energy"}
BLS = {"date": "2026-02-12", "publisher": "US Bureau of Labor Statistics"}
BANK = {"date": "2026-02-05", "publisher": "Bank of England"}
STORY = {"date": "2026-02-09", "publisher": WIRE}
STATEMENT = {"date": "2026-02-18", "publisher": "Federal Reserve Board"}
MINUTES = {**STATEMENT, "meeting_ended": "2026-01-28"}


class SourceTest(unittest.TestCase):
    """Each claim is (its statement, its sources...); a sentence rests on all of them."""

    def problems(self, sentence, *claims, tonight="2026-02-19"):
        given = {f"claim-1-{n}": {"new": True, "statement": statement, "sources": list(found)}
                 for n, (statement, *found) in enumerate(claims, 1)}
        return checking.code_problems(sentence, checking.support_text(given, given),
                                      checking.tonight_for(given, given, tonight))

    def passes(self, claims, *sentences):
        for sentence in sentences:
            with self.subTest(sentence):
                self.assertEqual(self.problems(sentence, *claims), [])

    def fails(self, claims, *sentences, on=""):
        for sentence in sentences:
            with self.subTest(sentence):
                self.assertIn(on, " ".join(self.problems(sentence, *claims) or ["passed"]))
                self.assertNotEqual(self.problems(sentence, *claims), [])


class PublisherNamedTest(SourceTest):
    UNNAMED = "no claim it names mentions"

    def test_what_a_source_tells_of_another_body_is_not_its_publishers_doing(self):
        cut = [("The Fed cut its policy rate by 25 basis points.", BANK)]
        self.passes(cut, "The Fed cut its policy rate by 25 basis points, the Bank of England said.",
                    "According to the Bank of England, the Fed cut its policy rate by 25 basis points.",
                    "On 5 February, the Bank of England reported that the Fed had cut its policy rate by 25 basis points.")
        self.fails(cut, "The Bank of England cut its policy rate by 25 basis points.",
                   "The Bank of England said it cut its policy rate by 25 basis points.",
                   "The Bank of England's cut in its policy rate was 25 basis points.",
                   # the Fed is left out
                   "The policy rate was cut by 25 basis points, the Bank of England said.",
                   "The Bank of England reported a policy rate cut of 25 basis points.", on=self.UNNAMED)
        for who, said in (("Norges Bank", "Norges Bank raised its policy rate by 25 basis points."),
                          ("Goldman Sachs", "Brent will average $68 per barrel, according to Goldman Sachs."),
                          ("Saudi Arabia", "Saudi Arabia will cut its output by 1 million b/d."),
                          ("Germany", "Germany's gas use fell by 4%.")):
            with self.subTest(who):
                self.passes([(said, ARTICLE)], f"EIA said: {said}")
                self.fails([(said, ARTICLE)], "EIA said: " + {
                    "Norges Bank": "the policy rate was raised by 25 basis points.",
                    "Goldman Sachs": "Brent will average $68 per barrel.",
                    "Saudi Arabia": "output will be cut by 1 million b/d.", "Germany": "gas use fell by 4%."}[who],
                    on=self.UNNAMED)

    def test_a_publisher_is_named_only_for_the_claims_its_own_sources_back(self):
        both = [("Brent will average $68 per barrel in 2026.", OUTLOOK), ("Gasoline prices fell 3% in January.", BLS)]
        self.passes(both, "Gasoline prices fell 3% in January, and Brent will average $68 per barrel in 2026.")
        self.passes(both[:1], "EIA said Brent will average $68 per barrel in 2026.")
        self.passes(both[1:], "BLS said gasoline prices fell 3% in January.")
        self.passes([(both[0][0], OUTLOOK), (both[1][0], BLS, ARTICLE)],
                    "EIA said gasoline prices fell 3% in January and Brent will average $68 per barrel in 2026.")
        self.fails(both, "EIA said gasoline prices fell 3% in January.",
                   "According to EIA, gasoline prices fell 3% in January.",
                   "EIA's outlook says gasoline prices fell 3% in January.",
                   "On 10 February, EIA said gasoline prices fell 3% in January.",
                   "The Short-Term Energy Outlook says gasoline prices fell 3% in January.",
                   "BLS said Brent will average $68 per barrel in 2026.", on=self.UNNAMED)
        # Where a claim names EIA, a sentence may too, but not over the other publisher's numbers.
        both[0] = "EIA forecasts that Brent will average $68 per barrel in 2026.", OUTLOOK
        self.passes(both, "EIA forecasts that Brent will average $68 per barrel in 2026.",
                    "Gasoline prices fell 3% in January, and EIA forecasts that Brent will average $68 per barrel in 2026.")
        self.fails(both, "EIA said gasoline prices fell 3% in January.",
                   on="its numbers are from a claim of BLS's, not EIA's: say whose they are")
        both = [("EIA forecasts lower oil prices.", OUTLOOK), ("BLS said gasoline prices fell 3% in January.", BLS)]
        self.passes(both, "BLS said gasoline prices fell 3% in January, and EIA forecasts lower oil prices.")
        self.fails(both, "EIA said gasoline prices fell 3% in January.", on="not EIA's")

    def test_a_publisher_is_named_as_the_one_that_reports(self):
        rose = [("Gas output rose by 4%.", ARTICLE)]
        self.passes(rose, "EIA said gas output rose by 4%.", "Gas output rose by 4%, EIA reported.",
                    "According to EIA, gas output rose by 4%.", "EIA data show gas output rose by 4%.",
                    "Gas output rose by 4%, according to figures from EIA.",
                    "EIA, in a new report, said gas output rose by 4%.", "EIA's latest article said gas output rose by 4%.",
                    "The US Energy Information Administration (EIA) said gas output rose by 4%.")
        self.fails(rose, "EIA's gas output rose by 4%.", "EIA raised gas output by 4%.", "EIA forecast gas output up 4%.",
                   "Gas output released by EIA rose by 4%.", on=self.UNNAMED)
        # The name of a publisher is no word on a place.
        self.assertEqual(self.problems("Inflation in England was 3.6%.", ("Inflation was 3.6%.", BANK)),
                         ["the name England is not in the claims or figures it names"])

    def test_the_outlook_is_eias_own_forecast(self):
        price = [("The 2026 Brent price forecast was raised to $68 per barrel.", OUTLOOK)]
        self.passes(price, "EIA forecast a Brent price of $68 per barrel in 2026.",
                    "EIA raised its 2026 Brent price forecast to $68 per barrel.",
                    "The Short-Term Energy Outlook puts the 2026 Brent price at $68 per barrel.",
                    "EIA's STEO puts the 2026 Brent price at $68 per barrel.")
        self.passes([("EIA forecasts that Brent will average $68 per barrel.", OUTLOOK)],
                    "The Short-Term Energy Outlook forecasts that Brent will average $68 per barrel.")
        self.fails(price, "EIA raised the 2026 Brent price to $68 per barrel.", on=self.UNNAMED)
        self.fails([(price[0][0], ARTICLE)], "The Short-Term Energy Outlook puts the 2026 Brent price at $68 per barrel.")
        held = [("OPEC+ will hold its output at 30 million b/d.", OUTLOOK)]
        self.passes(held, "OPEC+ will hold its output at 30 million b/d, EIA said.")
        self.fails(held, "EIA forecast output of 30 million b/d.", on=self.UNNAMED)

    def test_the_models_are_told_whose_a_statement_is_and_what_a_sources_day_is(self):
        for instructions in (writing.INSTRUCTIONS, checking.CHECK_INSTRUCTIONS, checking.REPAIR_INSTRUCTIONS):
            self.assertIn(writing.SOURCES, instructions)
        self.assertIn("credits a statement, a forecast or an action to another body", checking.CHECK_INSTRUCTIONS)

    def test_every_official_publisher_may_be_named_with_its_day(self):
        def said(written, name):
            return self.problems(f"On 9 February 2026, {written} said output rose by 4%.",
                                 ("Output rose by 4%.", {"date": "2026-02-09", "publisher": name}))
        for entry in sources():
            if entry["id"] in official_publishers() & public_publishers():
                name = entry["publisher"].split(" · ")[0]
                with self.subTest(name):
                    self.assertEqual(said(name, name), [])
        for name, written in (("Federal Reserve Board", "the Federal Reserve"), ("Federal Reserve Board", "the FOMC"),
                              ("US Bureau of Economic Analysis", "the BEA"), ("HM Treasury", "the Treasury"),
                              ("Bank of England Database", "the Bank of England"),
                              ("UK Department for Energy Security and Net Zero", "DESNZ")):
            with self.subTest(written):
                self.assertEqual(said(written, name), [])
        self.assertNotEqual(said("the US Treasury", "HM Treasury"), [])


class PublicationDayTest(SourceTest):
    def test_the_day_a_source_was_published_may_be_given_as_such(self):
        self.passes([(f"{WIRE} reported that gas prices rose by 4%.", STORY)],
                    "On 9 February 2026, Clean Energy Wire reported that gas prices rose by 4%.",
                    "On February 9 Clean Energy Wire's roundup said gas prices rose by 4%.",
                    "On Monday, 9 February, Clean Energy Wire said gas prices rose by 4%.",
                    "On 9 February, Clean Energy Wire reported, citing other outlets, that gas prices rose by 4%.",
                    "Clean Energy Wire reported on 9 February 2026 that gas prices rose by 4%.",
                    "Gas prices rose by 4%, Clean Energy Wire reported on February 9.",
                    "In its 9 February 2026 story, Clean Energy Wire said gas prices rose by 4%.",
                    "Gas prices rose by 4%, according to Clean Energy Wire's 9 February 2026 roundup.",
                    "Gas prices rose by 4%, according to the 9 February Clean Energy Wire roundup.",
                    "Gas prices rose by 4%, according to Clean Energy Wire's report of 9 February.",
                    "Gas prices rose by 4%, according to a Clean Energy Wire roundup published on 9 February 2026.",
                    "Gas prices rose by 4%, according to a Clean Energy Wire article dated 2026-02-09.",
                    "Clean Energy Wire published a report on 9 February 2026: gas prices rose by 4%.")

    def test_the_day_an_outlook_came_out_may_be_given_in_ordinary_wording(self):
        output = [("Output will average 110 Bcf per day in 2026.", OUTLOOK)]
        self.passes(output, *(each + " output will average 110 Bcf per day in 2026." for each in (
            "EIA's latest outlook, released on 10 February, says", "EIA's outlook of 10 February says",
            "On Tuesday, 10 February, EIA said", "On Tuesday, February 10, 2026, EIA said",
            "As of 10 February, EIA forecast that", "EIA forecast on 10 February that",
            "The US Energy Information Administration (EIA) said on 10 February that",
            "EIA's February 10 Short-Term Energy Outlook forecasts that", "EIA's February outlook says",
            "In its February 2026 Short-Term Energy Outlook, EIA said",
            "In its Short-Term Energy Outlook of 10 February, EIA said", "In a forecast released on 10 February, EIA said",
            "The Short-Term Energy Outlook, published on Tuesday, 10 February, says",
            "EIA released its Short-Term Energy Outlook on 10 February:", "In the outlook it published on 10 February, EIA said",
            "On 10 February, EIA's outlook said")))
        self.fails(output, "On Monday, 10 February, EIA said output will average 110 Bcf per day in 2026.",
                   "As of 10 February, output will average 110 Bcf per day in 2026, EIA said.",
                   "EIA's outlook of 10 February prices says output will average 110 Bcf per day in 2026.",
                   "EIA's January outlook says output will average 110 Bcf per day in 2026.",
                   "EIA's outlook, released on 9 February, says output will average 110 Bcf per day in 2026.")
        self.fails([(output[0][0], ARTICLE)],  # an article came out that day, not the outlook
                   "EIA's latest outlook, released on 10 February, says output will average 110 Bcf per day in 2026.")

    def test_the_day_a_source_was_published_is_not_the_day_a_thing_happened(self):
        rose = [(f"Gas prices rose by 4%, Norway said. Oil reserves were released, {WIRE} reported.", STORY)]
        self.fails(rose, "Gas prices rose by 4% on 9 February 2026.",
                   "Clean Energy Wire reported that gas prices rose by 4% on 9 February.",
                   "Gas prices rose by 4% on 9 February, Clean Energy Wire reported.",
                   "On 9 February gas prices rose by 4%, Clean Energy Wire reported.",
                   "On 9 February, Clean Energy Wire reported, gas prices rose by 4%.",
                   "On 9 February 2026, Norway said gas prices rose by 4%.",
                   "Norway said on 9 February 2026 that gas prices rose by 4%.",
                   "Clean Energy Wire reported on the 9 February 2026 release of oil reserves.",
                   "Clean Energy Wire said oil reserves were released on 9 February.",
                   "Clean Energy Wire reported in February that gas prices rose by 4%.",
                   "Clean Energy Wire announced on 9 February that gas prices rose by 4%.",
                   "Clean Energy Wire released on 9 February oil reserves.",
                   # no publisher is named with the day
                   "The report, published on 9 February, said gas prices rose by 4%.",
                   "Norway said in a report published on 9 February that gas prices rose by 4%.", on="February")
        for sentence, wrong in (("Clean Energy Wire reported on 8 February that gas prices rose by 4%.", "February 8"),
                                ("Clean Energy Wire reported on 9 February 2025 that gas prices rose by 4%.", "9 2025"),
                                ("Clean Energy Wire reported on 9 February that gas prices rose by 4% in May.", "May"),
                                # the day given as the source's does not cover the same day given to an event
                                ("Clean Energy Wire reported on 9 February that gas prices rose by 4% on 9 February.",
                                 "February 9")):
            with self.subTest(sentence):
                self.assertIn(wrong, self.problems(sentence, *rose)[0])
        # A day without a year is this year's, so last year's source needs its year.
        old = rose[0][0], {**STORY, "date": "2025-02-09"}
        said = "Clean Energy Wire reported on 9 February{} that gas prices rose by 4%."
        self.assertEqual(self.problems(said.format(" 2025"), old), [])
        self.assertNotEqual(self.problems(said.format(""), old), [])

    def test_a_day_a_source_was_published_is_only_its_own_publishers(self):
        both = [("US gas prices rose by 4%, EIA said.", ARTICLE), ("US consumer prices rose by 3%, BLS said.", BLS)]
        self.passes(both, "On 10 February, EIA said gas prices rose by 4%.",
                    "On 12 February, the US Bureau of Labor Statistics said prices rose by 3%.",
                    "BLS reported on 12 February that prices rose by 3%, while EIA's 10 February report said gas prices "
                    "rose by 4%.")
        inflation = [("CPI inflation was 3.6%, the ONS reported (Monetary Policy Report).", BANK)]
        self.passes(inflation, "The ONS put CPI inflation at 3.6%, the Bank of England said on 5 February.",
                    "The Bank of England's 5 February Monetary Policy Report said the ONS put CPI inflation at 3.6%.")
        for day, claims, sentences in (
                (12, both, ("On 12 February, EIA said gas prices rose by 4%.",
                            "BLS and EIA's 12 February report said gas prices rose by 4%.",
                            "EIA said in its report published on 12 February that gas prices rose by 4%.",
                            "In its 12 February report, EIA said gas prices rose by 4%, BLS said.")),
                (10, both, ("BLS reported on 10 February that prices rose by 3%.",)),
                (5, inflation, ("On 5 February, the ONS reported that CPI inflation was 3.6%.",
                                "The ONS said in a report published on 5 February that CPI inflation was 3.6%.")),
                (5, [("CPI inflation was 3.6%, the ONS said.", {"date": "2026-02-05"})],  # not told whose source it is
                 ("On 5 February, the ONS reported that CPI inflation was 3.6%.",))):
            self.fails(claims, *sentences, on=f"the date February {day} is not in the claims or figures it names")

    def test_the_day_minutes_came_out_is_not_the_day_of_what_they_record(self):
        kept = "The Fed kept the rate at 4%, FOMC minutes show."
        self.passes([(kept, MINUTES)],
                    "The Fed kept the rate at 4%, according to FOMC minutes released on 18 February.",
                    "On 18 February, the Fed released the minutes of its last meeting: it kept the rate at 4%.",
                    "The Fed's 18 February minutes show that it kept the rate at 4%.",
                    "The minutes of the Fed's last meeting, published on 18 February, show it kept the rate at 4%.",
                    "The minutes of the Fed's January meeting, published on 18 February, show it kept the rate at 4%.",
                    "Minutes of the FOMC's 28 January meeting, released on 18 February, show the Fed kept the rate at 4%.",
                    "The Fed kept the rate at 4% at its January 2026 meeting, minutes published on 18 February show.",
                    "In minutes released on 18 February, the Fed said it kept the rate at 4%.")
        said = "The Fed said on 18 February that it kept the rate at 4%."
        self.passes([(kept, STATEMENT)], said)
        self.fails([(kept, MINUTES)], said, "The Fed announced on 18 February that it kept the rate at 4%.",
                   "On 18 February, the Fed said it kept the rate at 4%.",
                   "On 18 February, the Fed kept the rate at 4%, its minutes show.",
                   "The Fed's 18 February statement said it kept the rate at 4%.",
                   on="the date February 18 is not in the claims or figures it names")
        self.fails([(kept, MINUTES)], "The Fed kept the rate at 4% at its February meeting.",
                   "The Fed kept the rate at 4% at its January 2025 meeting.",
                   "The Fed kept the rate at 4% at its 27 January meeting.", "The Fed kept the rate at 4% in January.")
        self.fails([("The ECB cut its rate to 2%, the Fed's minutes say.", MINUTES)],  # whose January meeting?
                   "The ECB cut its rate to 2% at its January meeting, the Fed's minutes say.", on="January")


if __name__ == "__main__":
    unittest.main()
