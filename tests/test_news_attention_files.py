"""GDELT's daily knowledge graph files: one day's file counted as it streams, and the free dry run of a backfill
against a copy of GDELT's real list of files. Nothing reaches the network."""

from datetime import date
from pathlib import Path
import tempfile
import unittest
import zipfile

from scripts.news_attention import daily_files

FIXTURES = Path(__file__).parent / "fixtures" / "gdelt" / "daily"
HEADER = "DATE\tNUMARTS\tCOUNTS\tTHEMES\tLOCATIONS\tPERSONS\tORGANIZATIONS\tTONE\tCAMEOEVENTIDS\tSOURCES\tSOURCEURLS\n"


def row(themes, *urls):
    return f"20261209\t1\t\t{';'.join(themes)};\t\t\t\t0\t\tx.com\t{'<UDIV>'.join(urls)}\n"


def day_file(folder, *rows):
    path = Path(folder) / "day.gkg.csv.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("day.gkg.csv", HEADER + "".join(rows))
    return path


class CountDayTests(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())

    def test_a_real_excerpt_counts_as_the_checks_of_21_december_did(self):
        # Expected figures from the analysis script of the 21 December checks (.scratch/hype-meter/daily-files),
        # run on the same excerpt: 181 rows of GDELT's file for 9 December 2026.
        counts = daily_files.count_day(FIXTURES / "20261209-excerpt.gkg.csv.zip")
        self.assertEqual(counts, {"stories": 170, "oil": 42, "gas": 23, "articles": 189, "rows": 181,
                                  "bad_rows": 0, "read_to_end": True})

    def test_syndicated_copies_and_one_rows_articles_count_as_one_story(self):
        path = day_file(self.folder,
                        row(["ECON_OILPRICE"], "https://a.com/news/oil-prices-climb-as-opec-cuts-output"),
                        row(["ECON_OILPRICE"], "https://b.org/2026/12/09/oil-prices-climb-as-opec-cuts-output.html"),
                        row(["TAX_FNCACT"], "https://c.com/x/1", "https://d.com/y/2"),
                        row(["TAX_FNCACT"], "https://www.c.com/x/1"))  # the same article again
        counts = daily_files.count_day(path)
        self.assertEqual((counts["stories"], counts["oil"], counts["articles"]), (2, 1, 4))

    def test_rows_that_share_an_article_are_one_story_about_every_topic_tagged_in_them(self):
        path = day_file(self.folder,
                        row(["TAX_FNCACT"], "https://a.com/1", "https://b.com/2"),
                        row(["ECON_OILPRICE"], "https://b.com/2", "https://c.com/3"),  # b.com/2 again
                        row(["ECON_OILPRICE"], "https://a.com/1"))  # nothing new, still the same story
        counts = daily_files.count_day(path)
        self.assertEqual((counts["stories"], counts["oil"], counts["articles"]), (1, 1, 3))

    def test_natural_gas_counts_only_with_an_oil_and_gas_market_tag(self):
        path = day_file(self.folder,
                        row(["ENV_NATURALGAS"], "https://a.com/1"),
                        row(["ENV_NATURALGAS", "WB_1751_LIQUEFIED_NATURAL_GAS"], "https://a.com/2"),
                        row(["ECON_NATGASPRICE"], "https://a.com/3"))
        self.assertEqual(daily_files.count_day(path)["gas"], 1)

    def test_a_file_cut_short_is_not_read_to_its_end(self):
        whole = (FIXTURES / "20261209-excerpt.gkg.csv.zip").read_bytes()
        cut = Path(self.folder) / "cut.zip"
        cut.write_bytes(whole[:len(whole) // 2])
        with self.assertRaisesRegex(daily_files.Unreadable, "ended before"):
            daily_files.count_day(cut)


class AddressTests(unittest.TestCase):
    def test_only_the_list_of_files_and_daily_knowledge_graph_files_are_requested(self):
        self.assertTrue(daily_files.allowed("https://data.gdeltproject.org/gkg/filesizes"))
        self.assertTrue(daily_files.allowed("https://data.gdeltproject.org/gkg/20261209.gkg.csv.zip"))
        for other in ("https://data.gdeltproject.org/gkg/20261209.gkgcounts.csv.zip",
                      "https://data.gdeltproject.org/gkg/../events/20261209.export.CSV.zip",
                      "https://api.gdeltproject.org/api/v2/doc/doc?query=oil",
                      "http://data.gdeltproject.org/gkg/20261209.gkg.csv.zip"):
            with self.subTest(other=other):
                self.assertFalse(daily_files.allowed(other))
                with self.assertRaisesRegex(ValueError, "Not an address"):
                    daily_files.download(other, "/nonexistent/never-written.zip")

    def test_the_list_keeps_only_daily_knowledge_graph_files(self):
        files = daily_files.listing((FIXTURES / "filesizes").read_text())
        self.assertEqual(len(files), 4989)  # 4,990 lines name a .gkg.csv.zip, one of them twice
        self.assertEqual(files[date(2026, 12, 9)], 31235160)
        self.assertNotIn(date(2025, 6, 20), files)


if __name__ == "__main__":
    unittest.main()
