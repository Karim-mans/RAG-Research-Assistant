from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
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

    def test_a_changed_word_is_still_rejected(self):
        evidence = {"P1.1": source("Other biofuels include renewable naphtha and other emerging fuels that are in use.")}
        with self.assertRaisesRegex(ValueError, "exact supporting quote"):
            verified_source(Citation(ref="P1.1", quote="Other biofuels include renewable diesel"), "Biofuels.", evidence)

    def test_trailing_sentence_punctuation_does_not_change_a_quote(self):
        # A model ends a quote with a full stop where the passage's sentence goes on (", down from 3.8%").
        evidence = {"P1.1": source("CPIH rose by 3.6% in the 12 months to October 2025, down from 3.8% in September; "
                                   "prices rose 2.5 points in the U.S. economy.")}
        for quote in ("CPIH rose by 3.6% in the 12 months to October 2025.", "down from 3.8% in September:",
                      "in the 12 months to October 2025;", "in September!", "prices rose 2.5.", "in the U.S."):
            with self.subTest(quote):
                self.assertIs(verified_source(Citation(ref="P1.1", quote=quote), "CPIH.", evidence), evidence["P1.1"])
        # Without its full stop a quote still may not cut a number or a word short.
        for quote in ("prices rose 2.", "prices rose 2.5 point.", "down from 3.", "in the U."):
            with self.subTest(quote), self.assertRaisesRegex(ValueError, "exact supporting quote"):
                verified_source(Citation(ref="P1.1", quote=quote), "CPIH.", evidence)

    def test_a_quote_must_match_whole_numbers_and_words(self):
        evidence = {"P1.1": source("Prices rose 0.5% in March and fell 2.5 points in April, 1,250 rigs.")}
        for quote in ("5% in March", "fell 2", "250 rigs", "rices rose"):
            with self.subTest(quote), self.assertRaisesRegex(ValueError, "exact supporting quote"):
                verified_source(Citation(ref="P1.1", quote=quote), "Prices.", evidence)
        for quote in ("0.5% in March", "fell 2.5 points", "1,250 rigs.", "Prices rose"):
            with self.subTest(quote):
                self.assertIs(verified_source(Citation(ref="P1.1", quote=quote), "Prices.", evidence), evidence["P1.1"])

    def test_a_pdf_hyphen_reads_as_a_hyphen_or_a_line_break(self):
        # The PDF extractor left U+0002 for a printed hyphen, or where a word was split across a line.
        evidence = {"P1.1": source("Stocks were 4% below the five\x02year average for non\x02OPEC producers, "
                                   "weighted by relative impor\x02tance in pages 2\x025.")}
        for quote in ("below the five-year average", "non-OPEC producers", "relative importance",
                      "relative impor-tance", "pages 2-5."):
            with self.subTest(quote):
                self.assertIs(verified_source(Citation(ref="P1.1", quote=quote), "Stocks.", evidence), evidence["P1.1"])
        for quote in ("below the four-year average", "non-OECD producers", "relative importances",
                      "five-year averages", "pages 25", "pages 2-6"):
            with self.subTest(quote), self.assertRaisesRegex(ValueError, "exact supporting quote"):
                verified_source(Citation(ref="P1.1", quote=quote), "Stocks.", evidence)

    def test_page_markers_inside_an_expanded_passage_do_not_break_a_quote(self):
        # A reading around a PDF passage starts every printed line with its page.
        evidence = {"P1.1-context": source(
            "PDF p. 6 \u00b7 disruptions to oil supply, we\n\nPDF p. 6 \u00b7 forecast that strong growth in global oil "
            "production will result in high inventory builds over the\n\nPDF p. 6 \u00b7 forecast, causing prices to fall.")}
        for quote in ("we forecast that strong growth in global oil production",
                      "high inventory builds over the forecast, causing prices to fall."):
            with self.subTest(quote):
                self.assertIs(verified_source(Citation(ref="P1.1-context", quote=quote), "Prices.", evidence),
                              evidence["P1.1-context"])
        # The words across the line break must still be the passage's, and a page named in a sentence is text.
        for quote in ("we forecast that weak growth", "over the year, causing prices to fall"):
            with self.subTest(quote), self.assertRaisesRegex(ValueError, "exact supporting quote"):
                verified_source(Citation(ref="P1.1-context", quote=quote), "Prices.", evidence)
        named = {"P1.1": source("The table is on PDF p. 6 \u00b7 and shows prices.")}
        with self.assertRaisesRegex(ValueError, "exact supporting quote"):
            verified_source(Citation(ref="P1.1", quote="The table is on and shows prices."), "Prices.", named)

    def test_a_space_beside_a_dash_does_not_change_a_quote(self):
        evidence = {"P1.1": source("Iraq and the UAE \u2014shut in output (2019- 2024) while demand \u2013 mostly in Asia "
                                   "\u2013 fell. Rates were 3.0 -1.2 and 4 - 2.5 points, or 5-7 points; "
                                   "costs were 4 - $2.5 billion, with a gap - $9 billion; "
                                   "then 4 - US$3 billion and 4 - \u00a57 billion.")}
        for quote in ("the UAE\u2014shut in output", "the UAE \u2014 shut in output", "(2019\u20132024)",
                      "demand\u2014mostly in Asia\u2014fell"):
            with self.subTest(quote):
                self.assertIs(verified_source(Citation(ref="P1.1", quote=quote), "Output.", evidence), evidence["P1.1"])
        # A dash is still needed where the passage has one, and a minus sign is neither made nor lost.
        for quote in ("the UAE shut in output", "2019 2024", "Rates were 3.0-1.2", "Rates were 3.0 - 1.2", "-2.5 points",
                      "- 7 points", "-$2.5 billion", "gap -$9 billion", "-US$3 billion", "-\u00a57 billion"):
            with self.subTest(quote), self.assertRaisesRegex(ValueError, "exact supporting quote"):
                verified_source(Citation(ref="P1.1", quote=quote), "Output.", evidence)

    def test_the_case_of_a_quote_s_first_letter_does_not_matter(self):
        evidence = {"P1.1": source("We expect inventories to fall. In June, the US average rose.")}
        for quote in ("we expect inventories to fall", "The US average rose."):
            with self.subTest(quote):
                self.assertIs(verified_source(Citation(ref="P1.1", quote=quote), "Stocks.", evidence), evidence["P1.1"])
        for quote in ("we Expect inventories", "WE expect inventories", "the us average", "e expect inventories"):
            with self.subTest(quote), self.assertRaisesRegex(ValueError, "exact supporting quote"):
                verified_source(Citation(ref="P1.1", quote=quote), "Stocks.", evidence)

    def test_a_row_quote_keeps_the_case_of_its_label(self):
        # The label "Energy" is another row's than "Services less energy", whose end it would otherwise match.
        table = source("CPI table\n\nServices less energy services | Relative importance / 60.805 | 12-month / 3.0\n"
                       "Services less energy | Relative importance / 60.805 | 12-month / 3.0", evidence_type="pdf_table")
        page = source("All items less food and energy.................. 80.075 3.2\nServices less energy 60.805 3.0\n"
                      "All items less food and energy 3.0\nBrent crude oil spot price (dollars per barrel) $69 $97 $86\n"
                      "Brent crude oil spot price by month, January to December, in dollars per barrel as forecast $69 $97")
        for passage, quote in ((table, "Energy | Relative importance / 60.805 | 12-month / 3.0"),
                               (page, "Energy.................. 80.075 3.2"), (page, "Energy\u2026\u2026 80.075 3.2"),
                               (page, "Energy 60.805 3.0"), (page, "Energy 3.0"),
                               (page, "Crude oil spot price (dollars per barrel) $69 $97 $86"),
                               (page, "Crude oil spot price by month, January to December, in dollars per barrel as "
                                      "forecast $69 $97")):
            with self.subTest(quote), self.assertRaisesRegex(ValueError, "exact supporting quote"):
                verified_source(Citation(ref="P1.1", quote=quote), "Energy rose.", {"P1.1": passage})

    def test_a_minus_sign_belongs_to_the_number_after_it(self):
        evidence = {"P1.1": source("Real pay changed by \u22124.2 percent in March and the balance was -$2.5 billion (-US$3 billion "
                                   "with aid, $-7 billion without). Rates stayed in a 5.25%-5.50% range, or 5-6 points, "
                                   "for 2024-2025 \u2013 1.8 points higher.")}
        for quote in ("4.2 percent in March", "$2.5 billion", "2.5 billion", "US$3 billion", "$3 billion", "3 billion",
                      "7 billion"):
            with self.subTest(quote), self.assertRaisesRegex(ValueError, "exact supporting quote"):
                verified_source(Citation(ref="P1.1", quote=quote), "Pay.", evidence)
        # With its sign it is the passage's number, and the dash of a range or a sentence is no minus sign.
        for quote in ("-4.2 percent in March", "\u2212$2.5 billion", "-US$3 billion", "$-7 billion", "5.50% range",
                      "6 points", "2025 \u2013 1.8 points", "1.8 points higher"):
            with self.subTest(quote):
                self.assertIs(verified_source(Citation(ref="P1.1", quote=quote), "Pay.", evidence), evidence["P1.1"])

    def test_a_table_quote_names_its_whole_row(self):
        table = source("CPI table\n\n"
                       "Category / All items less food and energy....... | 1-month / 0.2 | C-CPI-U / 3.1 | CPI-U / 3.3\n"
                       "Category / Energy 2 ....... | 1-month / -4.2 | C-CPI-U / 1.5 r | CPI-U / -0.7\n"
                       "Fuels | Category / Motor fuel | 1-month / 0.6 | CPI-U / 2.0\n"
                       "Category / Crude oil production (a)....... | 2025 / 13.6 | 2026 / 13.5\n"
                       "Category / Consumption (million barrels per day) (a) (b) | 2025 / 20.6 | 2026 / 20.7",
                       evidence_type="pdf_table")
        for quote in ("All items | 3.1", "All items | 1-month / 0.2", "food and energy | 1-month / 0.2",
                      "food and energy....... | 1-month / 0.2", "items less food and energy | 3.1",
                      "Energy | 4.2", "Energy 2 | 1-month / 4.2", "Energy | 0.7", "4.2 | 1.5",
                      "All items less food and energy | CPI-U / 3.1", "Motor | 0.6", "fuel | CPI-U / 2.0",
                      "Crude oil | 13.6", "production | 13.6", "Crude oil production (b) | 13.6", "Consumption | 20.6"):
            with self.subTest(quote), self.assertRaisesRegex(ValueError, "exact supporting quote"):
                verified_source(Citation(ref="P1.1", quote=quote), "Prices.", {"P1.1": table})
        # The label may leave out what the table adds around it: its column heading, dotted leader and footnote marks.
        for quote in ("All items less food and energy | 3.1", "Category / All items less food and energy....... | 1-month / 0.2",
                      "All items less food and energy....... | 1-month / 0.2 | CPI-U / 3.3", "Energy | -4.2",
                      "Energy 2 | 1-month / -4.2 | 1.5", "Energy 2 ....... | C-CPI-U / 1.5 r", "Motor fuel | 0.6 | 2.0",
                      "Fuels | Motor fuel | 1-month / 0.6", "CPI-U / 3.3", "Crude oil production | 2025 / 13.6",
                      "Crude oil production (a) | 13.6 | 13.5", "Consumption (million barrels per day) | 2026 / 20.7",
                      "Category / Consumption (million barrels per day) (a) (b) | 20.6"):
            with self.subTest(quote):
                self.assertIs(verified_source(Citation(ref="P1.1", quote=quote), "Prices.", {"P1.1": table}), table)

    def test_a_row_of_a_web_page_or_workbook_is_quoted_from_the_start_of_a_cell(self):
        # These rows are quoted as one run of text, so a label cut at its start would name another row.
        web = source("Projections\n\nTable 1, row 3 \u00b7 Variable / Core PCE inflation | 2026 / 3.1 | 2027 / -2.4\n\n"
                     "Table 1, row 4 \u00b7 PCE inflation | 2026 / 2.8", evidence_type="html_table")
        workbook = source("A=Energy | B=-4.2 | C=1.5\nA=Services less Energy | B=3.0 | C=2.9", evidence_type="workbook_cells")
        for passage, quote in ((web, "PCE inflation | 2026 / 3.1"), (workbook, "Energy | B=3.0")):
            with self.subTest(quote), self.assertRaisesRegex(ValueError, "exact supporting quote"):
                verified_source(Citation(ref="P1.1", quote=quote), "Prices.", {"P1.1": passage})
        for passage, quote in ((web, "Core PCE inflation | 2026 / 3.1"), (web, "PCE inflation | 2026 / 2.8"),
                               (web, "Variable / Core PCE inflation | 2026 / 3.1 | 2027 / -2.4"), (web, "2026 / 3.1 | 2027 / -2.4"),
                               (workbook, "Energy | B=-4.2"), (workbook, "A=Services less Energy | B=3.0"),
                               (web, "| Core PCE inflation | 2026 / 3.1 |")):
            with self.subTest(quote):
                self.assertIs(verified_source(Citation(ref="P1.1", quote=quote), "Prices rose.", {"P1.1": passage}), passage)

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

    def test_a_table_quote_may_skip_cells_of_one_row(self):
        row = ("January 2026...... | 1-month change / C-CPI-U / 0.4 r | 1-month change / CPI-U / 0.4 | "
               "12-month change / C-CPI-U / 2.2 r | 12-month change / CPI-U / 2.4")
        evidence = {"P1.1": source("CPI table\n\n" + row + "\nFebruary 2026...... | 1-month change / CPI-U / 0.5 | "
                                   "12-month change / CPI-U / 2.6", evidence_type="pdf_table")}
        quote = "January 2026...... | 1-month change / CPI-U / 0.4 | 12-month change / CPI-U / 2.4"
        self.assertIs(verified_source(Citation(ref="P1.1", quote=quote), "CPI-U rose 2.4%.", evidence), evidence["P1.1"])
        # Cells from different rows, out of order, or with a changed figure are still rejected.
        for bad in ("January 2026...... | 12-month change / CPI-U / 2.6", "12-month change / CPI-U / 2.4 | January 2026",
                    "January 2026...... | 12-month change / CPI-U / 2.5", "January 2026...... | 1-month change / CPI-U / 0.5"):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "exact supporting quote"):
                verified_source(Citation(ref="P1.1", quote=bad), "CPI-U.", evidence)
        # Prose passages still need one continuous quote.
        prose = {"P1.2": source(row)}
        with self.assertRaisesRegex(ValueError, "exact supporting quote"):
            verified_source(Citation(ref="P1.2", quote=quote), "CPI-U rose 2.4%.", prose)


PAGE = ("Consumer Price Index · PDF p. 36\n\nMotor vehicle repair4\n\n.................. 0.543 7.2 0.037 3.09 S-Sep.2024 6.0\n\n"
        "Motor vehicle insurance.............. 3.015 11.3 0.316 1.11 S-Sep.2022 10.3")
ROWS = {"P9.page-36-table-1.25": "Expenditure category / Motor vehicle repair 4 ....... | Relative importance / 0.543 | "
                                 "Unadjusted percent change / 7.2 | Effect / 0.037",
        "P9.page-36-table-1.26": "Expenditure category / Motor vehicle insurance....... | Relative importance / 3.015 | "
                                 "Unadjusted percent change / 11.3 | Effect / 0.316"}


class PageRowTests(unittest.TestCase):
    """A table value quoted from a PDF page's dotted row cites the table passage that holds the same row."""

    def setUp(self):
        self.evidence = {"P9.page-36.5": source(PAGE, evidence_type="pdf_text", pdf_page=36, section="page-36")}
        self.looked_up = []

    def page_tables(self, ref, page):
        self.looked_up.append(ref)
        return {key: source("CPI table\n\n" + text, evidence_type="pdf_table", pdf_page=36, table=1,
                            locator=f"PDF p. 36, detected table 1, row {key[-2:]}") for key, text in ROWS.items()}

    def verify(self, quote, table_value=True, page_tables=None):
        citation = Citation(ref="P9.page-36.5", quote=quote, table_value=table_value)
        source = verified_source(citation, "Insurance rose 11.3%.", self.evidence, page_tables or self.page_tables)
        return citation, source

    def test_a_dotted_page_row_moves_to_its_table_row(self):
        for quote, ref, cells in (
                ("Motor vehicle insurance.............. 3.015 11.3", "P9.page-36-table-1.26",
                 "Motor vehicle insurance | 3.015 | 11.3"),
                ("Motor vehicle repair4\n\n.................. 0.543 7.2", "P9.page-36-table-1.25",
                 "Motor vehicle repair 4 | 0.543 | 7.2")):
            with self.subTest(quote):
                citation, found = self.verify(quote)
                self.assertEqual((citation.ref, citation.quote), (ref, cells))
                self.assertEqual(found["evidence_type"], "pdf_table")
                self.assertIs(verified_source(citation, "Insurance rose 11.3%.", {ref: found}), found)

    def test_the_cited_answer_lists_the_table_row(self):
        claim = Claim(statement="Insurance rose 11.3%.", ref="P9.page-36.5", table_value=True,
                      quote="Motor vehicle insurance.............. 3.015 11.3")
        answer = cited_answer(Finish(claims=[claim], limitation=None), self.evidence, self.page_tables)
        self.assertIn("Insurance rose 11.3%. [P9.page-36-table-1.26]", answer)
        self.assertIn("detected table 1, row 26", answer)

    def test_no_table_row_with_those_cells_no_acceptance(self):
        # The page holds the row, but no table passage has the label with these figures in order.
        for quote, page_tables in (("Motor vehicle insurance.............. 3.015 11.3", lambda ref, page: {}),
                                   ("Motor vehicle insurance.............. 3.015 11.3 0.316 1.11", None),
                                   ("3.015 11.3", None)):
            with self.subTest(quote), self.assertRaisesRegex(ValueError, "verified table row"):
                self.verify(quote, page_tables=page_tables)
        # The figures must fill the columns right after the label, as the page prints them.
        skipped = {"P9.page-36-table-1.26": source("Motor vehicle insurance | Weight / 3.015 | Monthly / 9.9 | "
                                                   "Annual / 11.3", evidence_type="pdf_table")}
        with self.assertRaisesRegex(ValueError, "verified table row"):
            self.verify("Motor vehicle insurance.............. 3.015 11.3", page_tables=lambda ref, page: skipped)
        self.evidence["P9.page-36.5"]["text"] = PAGE.replace("11.3 0.316", "11.4 0.316")
        with self.assertRaisesRegex(ValueError, "verified table row"):
            self.verify("Motor vehicle insurance.............. 3.015 11.4")

    def test_a_page_row_moves_only_to_the_row_with_its_whole_label(self):
        # The page's own row was read into no table; another row holds the same figures under a longer label.
        self.evidence["P9.page-36.5"]["text"] = PAGE + "\n\nAll items.............. 100.0 3.1"
        longer = {"P9.page-36-table-1.2": source("Category / All items less shelter....... | Weight / 100.0 | Annual / 3.1",
                                                 evidence_type="pdf_table")}
        with self.assertRaisesRegex(ValueError, "verified table row"):
            self.verify("All items.............. 100.0 3.1", page_tables=lambda ref, page: longer)

    def test_a_quote_missing_from_the_page_is_not_looked_up(self):
        with self.assertRaisesRegex(ValueError, "exact supporting quote"):
            self.verify("Motor vehicle insurance.............. 3.015 11.4")
        citation, _ = self.verify("Motor vehicle insurance", table_value=False)
        self.assertEqual((citation.ref, self.looked_up), ("P9.page-36.5", []))


class FinishToolPageRowTests(unittest.TestCase):
    """The finish tool finds a cited page's table passages in the index's keyword catalog."""

    def setUp(self):
        from scripts import monitoring
        from scripts.rag_assistant.research_agent.utils.states import AgentContext
        from scripts.retrieval.corpus import Passage, save_corpus
        from scripts.retrieval.keyword import build_keyword_index

        root = Path(self.enterContext(TemporaryDirectory()))
        meta = {"snapshot_id": 9, "source_id": "bls", "content_hash": "h", "title": "CPI", "published_on": "2025-01-15",
                "canonical_url": "https://example.org/cpi", "retrieved_at": "2026-11-19", "paragraph_start": 36,
                "paragraph_end": 36, "pdf_page": 36}
        page = {**meta, "section": "page-36", "evidence_type": "pdf_text", "locator": "PDF p. 36"}
        passages = [Passage("bls:cpi:9:h:page-36.5", PAGE, page)]
        passages += [Passage(f"bls:cpi:9:h:{ref.removeprefix('P9.')}", "CPI · PDF p. 36, table 1\n\n" + text,
                             {**meta, "section": "page-36-table-1", "table": 1, "evidence_type": "pdf_table",
                              "locator": f"PDF p. 36, detected table 1, row {ref[-2:]}"}) for ref, text in ROWS.items()]
        # Another page's table holds the same row; only the cited page's tables are read.
        passages.append(Passage("bls:cpi:9:h:page-37-table-1.1", "CPI · PDF p. 37\n\n" + ROWS["P9.page-36-table-1.26"],
                                {**meta, "section": "page-37-table-1", "pdf_page": 37, "evidence_type": "pdf_table"}))
        save_corpus(root / "c.sqlite3", passages)
        keywords = root / "c.bm25s" / "CURRENT"
        build_keyword_index(keywords, root / "c.sqlite3")
        self.ctx = AgentContext(collection=None, db_path=root / "a.sqlite3", client=None, run=monitoring.AgentRun("t"),
                                keywords=keywords, filters=None, reranker=None)
        self.evidence = {"P9.page-36.5": {**page, "text": PAGE}}

    def finish(self, ctx):
        from scripts.rag_assistant.research_agent.utils.tools import finish_answer

        claim = {"ref": "P9.page-36.5", "quote": "Motor vehicle insurance.............. 3.015 11.3", "table_value": True,
                 "statement": "Insurance rose 11.3%."}
        config = {"configurable": {"research_state": {"evidence": self.evidence}, "research_context": ctx}}
        return finish_answer.invoke({"claims": [claim], "limitation": None}, config=config)[1]

    def test_a_page_row_cites_the_table_passage_from_the_catalog(self):
        cited = self.finish(self.ctx)
        self.assertEqual(cited.claims[0]["citations"],
                         [{"ref": "P9.page-36-table-1.26", "quote": "Motor vehicle insurance | 3.015 | 11.3"}])
        self.assertEqual(cited.sources["P9.page-36-table-1.26"]["locator"], "PDF p. 36, detected table 1, row 26")

    def test_no_catalog_or_an_unserved_publisher_finds_no_table(self):
        for ctx in (replace(self.ctx, keywords=None), replace(self.ctx, keywords=Path("missing") / "CURRENT"),
                    replace(self.ctx, publishers=frozenset({"eia_news"}))):
            with self.subTest(ctx.keywords), self.assertRaisesRegex(ValueError, "verified table row"):
                self.finish(ctx)
