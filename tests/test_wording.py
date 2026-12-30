"""The free check of a statement's numbers, units and dates against the sources it cites."""

from time import perf_counter
import unittest

from scripts.indexing.summaries import with_summary
from scripts.rag_assistant.research_agent.utils.objects import CitedAnswer
from scripts.rag_assistant.research_agent.utils.wording import held_claims, problems, support

STORAGE = ("Net injections into storage totaled 53 Bcf for the week ending June 6, 2025. Working natural gas stocks totaled "
           "2,707 Bcf, which is 5% more than the five-year average and 9% lower than last year at this time. "
           "The average rate of injections was 24% higher than the five-year average.")
FED = ("The Committee decided to lower the target range for the federal funds rate by 1/4 percentage point to 3-1/2 to "
       "3-3/4 percent. Voting against this action were four members.")


def passage(text, day="2025-06-12", **meta):
    return {"text": f"EIA · Report\n\n{text}", "published_on": day, "evidence_type": "text", **meta}


EVIDENCE = {"P1.1": passage(STORAGE), "P2.1": passage(FED, "2025-12-10")}


class StatementTests(unittest.TestCase):
    def missing(self, statement, text=STORAGE, quote="totaled 53 Bcf", day="2025-06-12", today=None, **meta):
        quotes = [quote] if quote else []
        return problems(statement, quotes, support([passage(text, day, **meta)], quotes, today))

    def passes(self, statement, *args, **kwargs):
        self.assertEqual(self.missing(statement, *args, **kwargs), [], statement)

    def test_a_number_unit_or_date_the_source_does_not_give_is_named(self):
        for statement, missing in (
                ("Net injections totaled 58 Bcf.", ["58 billion cubic feet"]),
                ("Net injections totaled 53 Tcf.", ["53 trillion cubic feet"]),
                ("Net injections totaled 53 Bcf in the week ending July 6, 2025.", ["July 6, 2025"]),
                ("Net injections totaled 53 Bcf in May 2025.", ["May 2025"]),
                ("Net injections totaled 53 Bcf in the week ending June 6, 2023.", ["June 6, 2023"]),
                ("Net injections totaled 53 Bcf, 5 Bcf more than the five-year average.", ["5 billion cubic feet"])):
            with self.subTest(statement=statement):
                self.assertEqual(self.missing(statement), missing)

    def test_what_the_source_gives_passes_however_it_is_written(self):
        self.passes("Net injections totaled 53 Bcf in the week ending June 6, 2025.")
        self.passes("Injections were 53 billion cubic feet for the week ending 6 June.")
        self.passes("Stocks were 2,707 Bcf, or about 2.7 Tcf.", quote="stocks totaled 2,707 Bcf")
        self.passes("The Fed cut rates by 0.25 percentage points to 3.50%-3.75%, with 4 members against.", FED,
                    "3-1/2 to 3-3/4 percent")

    def test_the_other_ways_sources_and_answers_write_a_figure_or_date(self):
        for statement, source in (
                ("The Bank raised the rate by 25 basis points.", "increase Bank Rate by 0.25 percentage points"),
                ("A quarter-point cut.", "a 25-basis-point cut"),
                ("Inflation should reach 5% by mid-2025.", "expected to rise to 5% by the middle of this year, 2025"),
                ("Inflation should reach 5% by mid-2026.", "expected to rise to 5% by the middle of next year"),
                ("The 139,000-b/d refinery will close.", "its 139,000-barrel-per-day (b/d) Wilmington refinery"),
                ("Lower 48 output was 11.2 million b/d.", "bringing L48 crude oil production to 11.2 million b/d"),
                ("The last historical month is September 2024.", "A7 = Last Historical Month--- D7 = 202409"),
                ("VAT on electricity fell from 5% to 0%.", "has removed VAT from electricity bills. VAT was 5%"),
                ("The plan costs £2.5 billion.", "a £2.5bn plan"),
                ("In 2025 BP cut output by 25 bps of the total.", "BP cut output in 2025 by 0.25 percentage points"),
                ("Net exports were 92.3 TWh.", "The net export balance was 92.3 terawatt hours (TWh)"),
                ("Insurance fell 5.0% over the 12 months to June 2025.", "Motor vehicle insurance -5.0 percent"),
                ("Eight of nine members agreed.", "voted by a majority of 8-1 to increase Bank Rate"),
                ("As of 19 November 2025, nobody had recorded the 2027 average.", "the 2027 average is forecast")):
            with self.subTest(statement=statement):
                self.passes(statement, source, None)

    def test_figures_worked_out_from_the_quotes_pass(self):
        gasoline = "gasoline averaged $3.15 per gallon, 5% (or 17 cents/gal) lower than at the same time last year"
        self.passes("Gasoline was $3.15, down 17 cents from $3.32 a year earlier.", gasoline, gasoline)
        bill = "the price for a typical household will go down by 7% to £1,720 per year"
        self.passes("The typical bill is £1,720 a year, or about £143.33 a month.", bill, bill)
        self.assertEqual(self.missing("The typical bill is £1,720 a year, or about £153.33 a month.", bill, bill), ["£153.33"])

    def test_a_figure_of_the_passage_outside_the_quote_passes_beside_the_quotes_own(self):
        self.passes("Injections were 53 Bcf, 24% above the five-year average.")

    def test_a_statement_with_none_of_its_quotes_figures_does_not_pass(self):
        self.assertEqual(self.missing("Injections totaled 2,707 Bcf."), ["its figures, which its quotes do not give"])

    def test_a_difference_between_two_figures_passes(self):
        text = "The Henry Hub price averaged $3.50 in 2025, compared with $2.20 in 2024."
        quote = "averaged $3.50 in 2025, compared with $2.20 in 2024"
        self.passes("The price rose by $1.30, or 59%, from 2024 to 2025.", text, quote)
        self.assertEqual(self.missing("The price rose by $1.60 from 2024 to 2025.", text, quote), ["$1.60"])

    def test_a_long_list_of_numbers_is_checked_without_comparing_every_pair(self):
        given = ", ".join(f"${n}.25" for n in range(1, 200))
        started = perf_counter()
        # $2.00 is the difference between many of them.
        self.assertEqual(self.missing(f"Prices were {given} and $2.00.", f"Prices were {given}.", "Prices were"), ["$2.00"])
        self.assertLess(perf_counter() - started, 5)

    def test_a_tables_number_may_have_its_unit_in_the_heading_and_prose_may_not(self):
        row = "Table 1. Prices\n\nHenry Hub spot price | 3.46 | 4.31"
        self.passes("Henry Hub is forecast at $4.31.", row, "Henry Hub spot price | 3.46 | 4.31", evidence_type="pdf_table")
        self.assertEqual(self.missing("The measure passed with 9 percent.", "The vote was 9 to 3.", "The vote was 9 to 3"),
                         ["9 percent"])

    def test_a_month_without_its_year_takes_the_year_of_its_source(self):
        text = "In March, prices rose 2%."
        self.passes("Prices rose 2% in March 2025.", text, "prices rose 2%", day="2025-04-10")
        self.assertEqual(self.missing("Prices rose 2% in March 2023.", text, "prices rose 2%", day="2025-04-10"), ["March 2023"])

    def test_a_quarter_half_or_year_written_short_is_read_for_any_year(self):
        quarters, halves = ("first", "second", "third", "fourth"), ("first", "second")
        for year in range(1996, 2047):
            short, wrong = f"{year % 100:02d}", f"{(year + 1) % 100:02d}"
            # The source's own date is far from every year tried, so it holds none of them.
            for n, word in enumerate(quarters, 1):
                source = f"We expect $80 per barrel in the {word} quarter of {year}."
                for form in (f"{n}Q{{}}", f"{n}Q {{}}", f"Q{n} {{}}", f"Q{n}'{{}}", f"Q{n}/{{}}", f"{{}}Q{n}", f"{n}Q{{}}E"):
                    with self.subTest(form=form, year=year):
                        self.passes(f"Oil costs $80 per barrel in {form.format(short)}.", source, source, day="1990-01-10")
                        if " " in form and int(wrong) in (1, 10, 12):
                            continue  # "Q3 12" may be a number, and the date and the 12 of a year's months hold these
                        self.assertTrue(self.missing(f"Oil costs $80 per barrel in {form.format(wrong)}.", source, source,
                                                     day="1990-01-10"))
                # Another quarter's: published in that quarter, since a source's own date is one it gives.
                self.assertEqual(self.missing(f"Oil costs $80 per barrel in {n}Q{short}.", source.replace(word, quarters[n % 4]),
                                              None, day=f"1990-{3 * (n % 4) + 1:02d}-10"), [f"Q{n}"])
                self.passes(source, f"We expect $80 per barrel in {n}Q{short}.", None, day="1990-01-10")
            for n, word in enumerate(halves, 1):
                source = f"We expect $80 per barrel in the {word} half of {year}."
                for form in (f"{n}H{{}}", f"H{n}'{{}}", f"{{}}H{n}", f"{n}H {{}}"):
                    with self.subTest(form=form, year=year):
                        self.passes(f"Oil costs $80 per barrel in {form.format(short)}.", source, source, day="1990-01-10")
                        if " " in form and int(wrong) in (1, 10, 12):
                            continue  # "Q3 12" may be a number, and the date and the 12 of a year's months hold these
                        self.assertTrue(self.missing(f"Oil costs $80 per barrel in {form.format(wrong)}.", source, source,
                                                     day="1990-01-10"))
            source = f"We expect $80 per barrel in {year}."
            for form in ("FY{}", "FY {}", "CY{}", "the year '{}", "winter '{}"):
                with self.subTest(form=form, year=year):
                    self.passes(f"Oil costs $80 per barrel in {form.format(short)}.", source, source, day="1990-01-10")
                    self.assertTrue(self.missing(f"Oil costs $80 per barrel in {form.format(wrong)}.", source, source,
                                                 day="1990-01-10"))

    def test_the_wrong_years_that_a_short_form_used_to_hide_are_named(self):
        for statement, source, missing in (
                ("Output rises 5% in 2H27.", "Output rises 5% in the second half of 2026.", ["2027"]),
                ("Output rises 5% in FY28.", "Output rises 5% in fiscal year 2026.", ["2028"]),
                ("Output rises 5% in 2028Q3.", "Output rises 5% in the third quarter of 2026.", ["2028"]),
                ("Output rises 5% in 2028E.", "Output rises 5% in 2026.", ["2028"]),
                ("Output rises 5% in Jan '28.", "Output rises 5% in January 2026.", ["Jan 2028"]),
                ("Output rises 5% in winter 28/29.", "Output rises 5% in winter 2026-27.", ["2028-2029"])):
            with self.subTest(statement=statement):
                self.assertEqual(self.missing(statement, source, source), missing)

    def test_two_digits_that_are_no_year_are_still_numbers(self):
        self.passes("In Q3 26 projects started, up 5%.", "In the third quarter 26 projects started, up 5%", None)
        self.assertEqual(self.missing("In Q3 26 projects started, up 5%.", "In the third quarter 28 projects started, up 5%", None),
                         ["26"])
        for things in ("projects started", "countries joined"):  # not the year, though the source gives 2026
            self.assertEqual(self.missing(f"In Q3 26 {things}.", f"In Q3 2026, 31 {things}.", None), ["26"])
        self.assertEqual(self.missing("In Q3 26 GW was added.", "24 GW was added in the third quarter of 2026", None), ["26 GW"])
        self.passes("In FY 26 GW was added.", "In fiscal year 2030, 26 GW was added.", None)
        self.assertEqual(self.missing("It met on June 28-29.", "It met on June 26-27.", None), ["June 28-29"])
        self.passes("H2 demand rises 5%.", "Hydrogen demand rises 5%.", None)

    def test_a_range_after_fall_year_or_a_season_is_an_amount(self):
        units = ("cents", "percent", "GW", "Bcf", "TWh", "million barrels", "basis points", "points", "€/MWh", "%")
        for low in (10, 14, 25, 48, 77):
            for unit in units:
                for words in ("Prices fall", "Exports this year", "Output this winter", "Exports this season"):
                    with self.subTest(low=low, unit=unit, words=words):
                        space = "" if unit == "%" else " "
                        statement = f"{words} {low}-{low + 1}{space}{unit}."
                        self.passes(statement, f"{words} by {low} to {low + 1}{space}{unit}.", None, day="1990-01-10")
                        # The source also gives the two years the digits could be taken for.
                        other = f"{words} by 60 to 61{space}{unit} in {1900 + low + 100 * (low < 70)}-{low + 1}."
                        self.assertTrue(self.missing(statement, other, None, day="1990-01-10"))

    def test_a_period_that_runs_into_the_next_year_may_be_written_with_both(self):
        for named in ("winter", "gas year", "financial year", "heating season"):
            for written in ("26/27", "26-27", "'26/27"):
                with self.subTest(named=named, written=written):
                    self.passes(f"Prices rise 5% in the {named} {written}.", f"Prices rise 5% in the {named} 2026-27.", None)
                    self.assertTrue(self.missing(f"Prices rise 5% in the {named} {written}.",
                                                 f"Prices rise 5% in the {named} 2029-30.", None))

    def test_a_half_of_a_year_must_be_one_its_source_speaks_of(self):
        for year in (2003, 2028, 2041):
            for n, word, other, months in ((1, "first", 2, "January to June"), (2, "second", 1, "July to December")):
                for statement in (f"Output grew 5% in the {word} half of {year}.", f"Output grew 5% in {n}H{year % 100:02d}."):
                    with self.subTest(statement):
                        for source in (f"{n}H{year % 100:02d}", f"the {word} half of {year}", f"{months} {year}", f"Q{2 * n} {year}"):
                            self.passes(statement, f"Output grew 5% in {source}.", None)
                        # Published in that other half, since a source's own date is one it gives.
                        self.assertEqual(len(self.missing(statement, f"Output grew 5% in {other}H{year % 100:02d}.", None,
                                                          day=f"1990-{6 * other - 2:02d}-10")), 1)
        self.passes("The first half of the match was quiet.", "It was quiet.", None)

    def test_cents_and_percentage_points_are_read_as_sources_shorten_them(self):
        self.passes("The average bid was 5.05 cents/kWh.", "the previous round (5.05 ct/kWh)", "5.05 ct/kWh")
        self.passes("Prices fall by at least 5 euro cents per kWh.", "by at least five cents per kilowatt-hour", None)
        self.passes("The levy is €0.02 per kWh.", "a levy of 2 euro cents per kWh", None)
        self.passes("It moved from -0.33 to +0.18 percentage points.", "from negative 0.33pp to positive 0.18pp", None)
        self.assertEqual(self.missing("The levy is $0.02 per kWh.", "a levy of 2 euro cents per kWh", None), ["$0.02"])
        self.assertEqual(self.missing("The average bid was 5.15 cents/kWh.", "the previous round (5.05 ct/kWh)", None),
                         ["5.15 cents"])

    def test_a_statement_without_numbers_or_dates_passes(self):
        self.passes("Stocks rose because of mild weather.", quote="stocks totaled")  # a reason is not checked

    def test_the_day_of_the_run_may_be_named(self):
        self.passes("As of June 20, 2025, the latest report shows injections of 53 Bcf.", today="2025-06-20")

    def test_a_documents_model_written_summary_supports_nothing(self):
        text = with_summary("EIA\nReport\n\nInjections rose in the week.", "Injections were 99 Bcf.")
        self.assertIn("99 Bcf", text)
        source = {"text": text, "published_on": "2025-06-12", "evidence_type": "text"}
        self.assertEqual(problems("Injections were 99 Bcf.", ["Injections rose"], support([source])), ["99 billion cubic feet"])


class AnswerTests(unittest.TestCase):
    def answer(self, *claims):
        cited = [{"statement": statement, "citations": [{"ref": ref, "quote": quote}]} for statement, ref, quote in claims]
        return CitedAnswer(cited, "No figure for July.", {ref: {"title": ref} for _, ref, _ in claims})

    def test_only_the_failing_statement_and_its_source_are_left_out(self):
        cited, left_out = held_claims(self.answer(
            ("Injections were 53 Bcf.", "P1.1", "totaled 53 Bcf"),
            ("The Fed lowered rates by 0.5 percentage points.", "P2.1", "by 1/4 percentage point")), EVIDENCE)
        self.assertEqual([claim["statement"] for claim in cited.claims], ["Injections were 53 Bcf."])
        self.assertEqual((list(cited.sources), cited.gap), (["P1.1"], "No figure for July."))
        self.assertEqual(left_out, [{"statement": "The Fed lowered rates by 0.5 percentage points.",
                                     "missing": ["0.5 percentage points"]}])

    def test_a_figure_from_another_source_does_not_pass_as_this_ones(self):
        _, left_out = held_claims(self.answer(
            ("Injections were 53 Bcf.", "P1.1", "totaled 53 Bcf"),
            ("Injections of 53 Bcf followed a cut of 1/4 percentage point.", "P2.1", "by 1/4 percentage point")), EVIDENCE)
        self.assertEqual([each["missing"] for each in left_out], [["53 billion cubic feet"]])

    def test_a_statement_that_quotes_no_figure_may_repeat_one_that_passed(self):
        claims = [("No later figure is given to compare with the 53 Bcf.", "P2.1", "The Committee decided"),
                  ("Injections were 53 Bcf.", "P1.1", "totaled 53 Bcf")]
        self.assertEqual(held_claims(self.answer(*claims), EVIDENCE)[1], [])
        # What it repeats must have passed itself.
        claims[1] = ("Injections were 58 Bcf.", "P1.1", "totaled 53 Bcf")
        self.assertEqual(len(held_claims(self.answer(*claims), EVIDENCE)[1]), 2)

    def test_text_read_around_a_cited_passage_counts_as_its_source(self):
        answer = self.answer(("Injections were 53 Bcf, 11 Bcf more than a week earlier.", "P1.1", "totaled 53 Bcf"))
        self.assertEqual(len(held_claims(answer, EVIDENCE)[1]), 1)
        around = {**EVIDENCE, "P1.1-context": passage("That was 11 Bcf more than a week earlier.")}
        self.assertEqual(held_claims(answer, around)[1], [])

    def test_the_runs_checked_figures_support_every_statement(self):
        answer = self.answer(("The forecast of $4.31 came with higher demand.", "P1.1", "stocks totaled"))
        self.assertEqual(len(held_claims(answer, EVIDENCE)[1]), 1)
        figure = {"text": "Henry Hub spot price for June 2026, dollars per million Btu: 4.31", "evidence_type": "checked_figure"}
        self.assertEqual(held_claims(answer, {**EVIDENCE, "figure-1": figure})[1], [])


if __name__ == "__main__":
    unittest.main()
