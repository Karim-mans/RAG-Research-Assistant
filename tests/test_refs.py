import unittest

from scripts.retrieval import refs

HASH = "958febb4eaafdaad761c16acc756b4ea72ea118f77d418af61bf523a41cd6bf7"
# One passage ID of each shape in the corpus, with the passage ref the answer model sees for it.
PASSAGES = {
    "plain text": (f"eia_news:68485:1:{HASH}:1", "P1.1"),
    "PDF page": (f"bls:cpi_11102026.htm:2164:{HASH}:page-1.3", "P2164.page-1.3"),
    "PDF table": (f"bls:cpi_11102026.htm:2164:{HASH}:page-10-table-1.1", "P2164.page-10-table-1.1"),
    "HTML table": (f"ons:cpi:2024-12:311:{HASH}:table-2.4", "P311.table-2.4"),
    "figure": (f"eia_news:70001:88:{HASH}:figure-1.2", "P88.figure-1.2"),
    # A workbook file ID holds a URL, so its document ID contains colons of its own.
    "workbook": (f"file:eia_steo:https://www.eia.gov/outlooks/steo/archives/nov26_base.xlsx:{HASH}:2194:{HASH}:1",
                 "P2194.1"),
}


class BuildTests(unittest.TestCase):
    def test_a_passage_ref_names_the_snapshot_and_the_position(self):
        for shape, (passage_id, ref) in PASSAGES.items():
            with self.subTest(shape):
                self.assertEqual(refs.passage_ref(passage_id), ref)

    def test_an_expansion_ref_is_the_passage_ref_with_its_suffix(self):
        self.assertEqual(refs.expansion_ref("P1.4", refs.CONTEXT), "P1.4-context")
        self.assertEqual(refs.expansion_ref("P2164.page-10-table-1.1", refs.TABLE), "P2164.page-10-table-1.1-table")
        self.assertEqual(refs.expansion_ref("P2194.1", refs.CELLS, 2), "P2194.1-cells2")

    def test_an_expansion_ref_parses_back_into_the_parts_it_was_built_from(self):
        for shape, (_, ref) in PASSAGES.items():
            for expansion, reading in ((refs.CONTEXT, None), (refs.TABLE, None), (refs.CELLS, 3)):
                with self.subTest(shape=shape, expansion=expansion):
                    parsed = refs.parse(refs.expansion_ref(ref, expansion, reading))
                    self.assertEqual((parsed.passage_ref, parsed.expansion, parsed.reading), (ref, expansion, reading))

    def test_a_cells_expansion_needs_a_reading_number_and_others_take_none(self):
        with self.assertRaises(ValueError):
            refs.expansion_ref("P2194.1", refs.CELLS)
        with self.assertRaises(ValueError):
            refs.expansion_ref("P1.4", refs.CONTEXT, 1)
        with self.assertRaises(ValueError):
            refs.expansion_ref("P1.4", "summary")


class ParseTests(unittest.TestCase):
    def test_a_passage_ref_parses_into_snapshot_position_and_section(self):
        # The section is the position before its last dot; a plain text passage's position has none: "body".
        expected = {
            "P1.1": (1, "1", "body"),
            "P2164.page-1.3": (2164, "page-1.3", "page-1"),
            "P2164.page-10-table-1.1": (2164, "page-10-table-1.1", "page-10-table-1"),
            "P311.table-2.4": (311, "table-2.4", "table-2"),
            "P88.figure-1.2": (88, "figure-1.2", "figure-1"),
            "P2194.1": (2194, "1", "body"),
        }
        for ref, (snapshot_id, position, section) in expected.items():
            with self.subTest(ref):
                self.assertEqual(refs.parse(ref), refs.Ref(snapshot_id, position, section, ref))

    def test_an_expansion_ref_parses_into_its_passage_ref_and_expansion(self):
        expected = {
            "P1.4-context": ("P1.4", "body", refs.CONTEXT, None),
            "P2164.page-1.3-context": ("P2164.page-1.3", "page-1", refs.CONTEXT, None),
            "P2164.page-10-table-1.1-table": ("P2164.page-10-table-1.1", "page-10-table-1", refs.TABLE, None),
            "P311.table-2.4-table": ("P311.table-2.4", "table-2", refs.TABLE, None),
            # The reading number keeps several cells expansions of one workbook passage apart.
            "P2194.1-cells2": ("P2194.1", "body", refs.CELLS, 2),
            "P2194.1-cells0": ("P2194.1", "body", refs.CELLS, 0),
        }
        for ref, (base, section, expansion, reading) in expected.items():
            with self.subTest(ref):
                parsed = refs.parse(ref)
                self.assertEqual((parsed.passage_ref, parsed.section, parsed.expansion, parsed.reading),
                                 (base, section, expansion, reading))

    def test_a_passage_ref_has_no_expansion(self):
        parsed = refs.parse("P2194.1")
        self.assertEqual((parsed.expansion, parsed.reading), (None, None))

    def test_text_that_is_not_a_ref_parses_to_none(self):
        # The old investigator location form, a passage ID, a ref with an unknown expansion, and loose text.
        for text in ("2164:page-1:3", PASSAGES["plain text"][0], "P1.1-summary", "P2194.1-cells", "P2194.1-cells02", "P1.1-context-table",
                     "P1", "P1.", "p1.1", "P1.1 ", ""):
            with self.subTest(text):
                self.assertIsNone(refs.parse(text))


class FindTests(unittest.TestCase):
    """Finding a ref's passage in a tiny corpus written to a temporary folder."""

    def setUp(self):
        from contextlib import closing
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from scripts.retrieval.corpus import Passage, open_corpus, save_corpus

        path = Path(self.enterContext(TemporaryDirectory())) / "eia.passages.sqlite3"
        workbook = "file:eia_steo:https://www.eia.gov/outlooks/steo/archives/nov26_base.xlsx:hash"
        rows = [("eia_news:68485:1", 1, "1", "Stocks\nEIA · 1 May 2026\nSummary: Stocks fell.\n\nStocks fell."),
                ("eia_news:68485:1", 1, "11", "Stocks\n\nPrices rose."),
                ("bls:cpi", 2164, "page-10-table-1.1", "Table 1\n\nAll items | 3.0"),
                (workbook, 2194, "1", "Sheet 2tab\n\nHenry Hub spot price")]
        save_corpus(path, [Passage(f"{document}:{snapshot}:hash:{position}", text,
                                   {"snapshot_id": snapshot, "source_id": document.split(":")[0]})
                           for document, snapshot, position, text in rows])
        self.db = self.enterContext(closing(open_corpus(path)))

    def test_a_passage_ref_finds_its_stored_passage(self):
        found = refs.find_passage(self.db, "P1.1")
        # The stored row, summary line included: stripping it is the caller's choice.
        self.assertEqual(found.id, "eia_news:68485:1:1:hash:1")
        self.assertEqual(found.text, "Stocks\nEIA · 1 May 2026\nSummary: Stocks fell.\n\nStocks fell.")
        self.assertEqual(found.metadata, {"snapshot_id": 1, "source_id": "eia_news"})
        self.assertEqual(refs.find_passage(self.db, "P1.11").text, "Stocks\n\nPrices rose.")

    def test_an_expansion_ref_finds_the_passage_it_expands(self):
        expected = {"P1.1-context": "eia_news:68485:1:1:hash:1",
                    "P2164.page-10-table-1.1-table": "bls:cpi:2164:hash:page-10-table-1.1",
                    "P2194.1-cells2": "file:eia_steo:https://www.eia.gov/outlooks/steo/archives/nov26_base.xlsx:hash:2194:hash:1"}
        for ref, passage_id in expected.items():
            with self.subTest(ref):
                self.assertEqual(refs.find_passage(self.db, ref).id, passage_id)

    def test_a_ref_with_no_passage_or_text_that_is_not_a_ref_finds_nothing(self):
        for text in ("P1.2", "P3.1", "P2164.page-1.1", "P1.1-summary", "33:1", ""):
            with self.subTest(text):
                self.assertIsNone(refs.find_passage(self.db, text))


class InTextTests(unittest.TestCase):
    def test_every_ref_in_free_text_is_found_whole(self):
        text = ("The answer cited [P1.4] and P2164.page-1.3-context; the table P2164.page-10-table-1.1-table "
                "agrees, and the workbook reading is P2194.1-cells2. See also P311.table-2.4.")
        self.assertEqual(refs.REF_IN_TEXT.findall(text),
                         ["P1.4", "P2164.page-1.3-context", "P2164.page-10-table-1.1-table", "P2194.1-cells2",
                          "P311.table-2.4"])

    def test_text_that_only_resembles_a_ref_is_not_found(self):
        for text in ("AP1.4", "P1.4.5", "P1.4x", "P1.4-summary", "2164:page-1:3", "PDF p. 3"):
            with self.subTest(text):
                self.assertEqual(refs.REF_IN_TEXT.findall(text), [])


if __name__ == "__main__":
    unittest.main()
