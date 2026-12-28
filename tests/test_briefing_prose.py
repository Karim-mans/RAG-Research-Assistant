"""How an official document opens (scripts/briefing/prose.py): its first whole sentences, never its cover page, tables
or lists of names."""

import unittest
from io import BytesIO

from openpyxl import Workbook

from scripts.briefing import prose
from scripts.ingestion.evidence import file_blocks

RISE = "The regulator raised its tariff for the northern region by 4% from the first of May."
FALL = "Demand for heating fell again as the mild weather went on into a third week."


def html(*paragraphs, **more):
    return {"source": "ofgem", "title": "Tariff notice", "paragraphs": list(paragraphs), **more}


def pdf(*pages):
    return {"source": "eia_steo", "title": "Outlook", "paragraphs": list(pages),
            "metadata": {"pdf_text_version": "1", "pdf_pages": list(pages)}}


def saved_file(raw, name):
    """A downloaded file other than a PDF, as its blocks are saved (evidence.file_blocks)."""
    locations, paragraphs = zip(*file_blocks(raw, f"https://example.org/{name}"))
    return {"source": "ofgem", "title": name, "paragraphs": list(paragraphs), "locations": list(locations)}


class OpeningTest(unittest.TestCase):
    def test_a_page_opens_with_its_whole_sentences_and_nothing_else(self):
        doc = html("Published 3 May 2031", "Tariffs and charges", RISE, "Press office: 5550 1234", FALL)
        self.assertEqual(prose.opening(doc), f"{RISE} {FALL}")

    def test_the_wrapped_lines_of_a_pdf_page_are_joined_before_they_are_read(self):
        text = "The regulator raised its tariff for the\nnorthern region by 4% from the\nfirst of May. Demand for heating " \
               "fell again\nas the mild weather went on into a third week."
        self.assertEqual(prose.opening(pdf("Quarterly outlook\nMay 2031", text)), f"{RISE} {FALL}")

    def test_the_hyphens_a_pdf_lost_are_put_back(self):
        page = "Stocks ended the week 4% above their five\x02\nyear average, a well\x02known measure of supply."
        self.assertEqual(prose.opening(pdf(page)),
                         "Stocks ended the week 4% above their five-year average, a well-known measure of supply.")

    def test_a_bullet_starts_a_sentence_of_its_own(self):
        self.assertEqual(prose.opening(pdf(f"Overview\n• {RISE}\n• {FALL}")), f"{RISE} {FALL}")

    def test_cover_pages_contents_tables_names_and_contacts_are_no_prose(self):
        for name, page in {
                "contents": "Contents\n1 How demand for heating has changed over the last five winters ........ 3\n"
                            "2 What the northern region pays for its electricity and why it rose . . . . . . . 12",
                "table": "Table 1. Prices by region 2029 2030 2031 North 4.10 4.32 4.55 South 3.98 4.01 4.20.",
                "names": "Present: Ann Example, Chair\nBen Sample\nCara Instance\nDan Specimen",
                "contact": "Press office\n020 5550 1234\npress@example.org",
                "a short line": "Tariffs rose by 4% in May."}.items():
            with self.subTest(name):
                self.assertEqual(prose.opening(pdf(page)), "")

    def test_a_table_does_not_take_the_sentence_after_it_with_it(self):
        self.assertEqual(prose.opening(pdf(f"Prices by region\nNorth 4.10 4.32 4.55\nSouth 3.98 4.01 4.20\n{RISE}")), RISE)

    def test_a_sentence_with_a_few_figures_or_an_abbreviation_is_kept_whole(self):
        for sentence in ("Stocks in the U.S. Midwest rose by 3.5% to 41.2 million barrels in the week to 2 May 2031.",
                         "“Demand for heating fell again as the mild weather went on for a week.”"):
            with self.subTest(sentence):
                self.assertEqual(prose.opening(html(sentence)), sentence)

    def test_a_saved_files_paragraphs_are_read_but_no_row_of_a_workbook_data_file_or_table(self):
        book = Workbook()
        for row in (["Region", 2030, 2031], [RISE], ["Note 1", FALL]):
            book.active.append(row)
        raw = BytesIO()
        book.save(raw)
        self.assertEqual(prose.opening(saved_file(raw.getvalue(), "tariffs.xlsx")), "")
        self.assertEqual(prose.opening(saved_file(f'{{"note": "{RISE}"}}'.encode(), "tariffs.json")), "")
        page = f"<main><h1>Tariffs</h1><p>{RISE}</p><table><tr><td>Note</td><td>{FALL}</td></tr></table></main>"
        self.assertEqual(prose.opening(saved_file(page.encode(), "tariffs.html")), RISE)

    def test_tables_and_figures_are_left_out(self):
        table = {"rows": [[{"text": "Region"}, {"text": RISE}]], "caption": FALL}
        visual = {"description": FALL, "caption_and_credit": None}
        self.assertEqual(prose.opening(html(RISE, tables=[], visuals=[visual])), RISE)
        self.assertEqual(prose.opening(html(tables=[table])), "")

    def test_a_long_document_is_cut_at_a_word_within_2000_characters(self):
        for extra in range(20):  # wherever the limit falls: in a word, at its end or after a space
            opening = prose.opening(html("x" * extra + RISE, *[FALL] * 60))
            self.assertLessEqual(len(opening), 2000)
            self.assertGreater(len(opening), 1900)
            self.assertTrue(opening.endswith(" …"))
            self.assertIn(opening.removesuffix(" …").split()[-1], FALL.split())
        self.assertEqual(prose.cut(f"{RISE} {FALL}", 20), "The regulator …")
        self.assertEqual(prose.cut(RISE, len(RISE)), RISE)

    def test_a_long_report_shows_its_overview_and_any_other_document_2000_characters(self):
        stories = [f"The price of fuel number {n} is expected to rise by {n}% over the coming winter." for n in range(1, 71)]
        rest = [FALL] * 400
        long = prose.opening(pdf(" ".join(stories), " ".join(rest)))
        self.assertGreater(len(long), 5000)
        self.assertLessEqual(len(long), 7000)
        self.assertTrue(long.startswith(" ".join(stories)))  # every story of the overview, the last one too
        shorter = " ".join([*stories, *rest])[:prose.LONG - 100]
        for doc in (pdf(shorter), html(" ".join(stories)),
                    # Figures do not make a report long: a table read as text is no prose.
                    pdf(" ".join(stories), "North 4.10 4.32 4.55 South 3.98 4.01 4.20 " * 1000)):
            self.assertLessEqual(len(prose.opening(doc)), 2000)


if __name__ == "__main__":
    unittest.main()
