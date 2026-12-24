"""A download that cannot be read: a publisher that answers a file's address with a web page, a damaged workbook or PDF.
It fails its own source, by its address, and is asked for again; the other sources go on."""

from contextlib import closing, redirect_stdout
from datetime import date
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import Workbook

from scripts.daily import report
from scripts.ingestion import cli as ingestion_cli
from scripts.ingestion.collectors import eia_steo, ofgem
from scripts.ingestion.evidence import prepare_files, unprepared_files
from scripts.ingestion.storage import prepare_database, store_asset
from tests import test_daily_run
from tests.test_daily_run import article, step, two_page_report
from tests.test_forecast_files import edition

collect_steo, collect_ofgem = eia_steo.collect, ofgem.collect  # the real collectors, which the nightly tests replace
WORKBOOK = "https://www.eia.gov/outlooks/steo/archives/dec26_base.xlsx"
SORRY = b"<!DOCTYPE html><html><body><h1>We'll be right back</h1><p>EIA.gov is being updated.</p></body></html>"
OUTLOOK = b"""<table><tr><td>December 2026</td><td>12/08/2026</td><td><a href="archives/dec26.pdf">Report</a></td>
<td><a href="archives/dec26_base.xlsx">Tables</a></td></tr></table>"""


def damaged_workbook():
    """A whole zip file that openpyxl cannot open: its style sheet names a font family that does not exist."""
    book, saved, damaged = Workbook(), io.BytesIO(), io.BytesIO()
    book.active.append(["Standing charge", 42])
    book.save(saved)
    with ZipFile(saved) as source, ZipFile(damaged, "w") as target:
        for name in source.namelist():
            target.writestr(name, source.read(name).replace(b'<family val="2"', b'<family val="99"'))
    return damaged.getvalue()


class UnreadableNightTest(unittest.TestCase):
    """The nightly run with EIA's real outlook collector; the other sources are fakes."""

    setUp_run, steps, run_daily = (vars(test_daily_run.DailyRunTest)[name] for name in ("setUp", "steps", "run_daily"))
    checkpoint, no_waiting = (vars(test_daily_run.DailyRunTest)[name] for name in ("checkpoint", "no_waiting"))

    def setUp(self):
        self.setUp_run()
        self.enterContext(patch("scripts.daily.forecasts.rerank_passages",
                                side_effect=lambda q, texts, **kw: (list(texts), 1)))
        self.right = edition("2026-12", "2026-11", [2.] * 13)
        self.site = {"outlook.php": OUTLOOK, "dec26.pdf": two_page_report("We expect Henry Hub prices to rise."),
                     "dec26_base.xlsx": self.right}
        self.enterContext(patch.object(ingestion_cli, "fetch", lambda url: self.site[url.rsplit("/", 1)[-1]]))
        self.enterContext(patch.object(eia_steo, "collect", collect_steo))

    def night(self, day):
        self.collectors.articles = [article(date(2026, 12, day), str(day), f"Henry Hub prices rose on day {day}.")]
        return self.run_daily(date(2026, 12, day))

    def failed(self, record):
        return {source: added["error"] for source, added in record["added"].items() if "error" in added}

    def test_a_web_page_in_place_of_a_workbook_fails_one_source_for_one_night(self):
        self.site["dec26_base.xlsx"] = SORRY
        record = self.night(8)
        self.assertEqual(record["status"], "partial", record["steps"])
        self.assertEqual(list(self.failed(record)), ["eia_steo"])
        self.assertIn(WORKBOOK, self.failed(record)["eia_steo"])
        self.assertIn(WORKBOOK, report.alert(record)[1])
        self.assertEqual(record["added"]["eia_news"]["documents"], 1)
        self.assertIsNone(self.checkpoint("eia_steo"))  # so the next night asks for the file again

        self.site["dec26_base.xlsx"] = self.right
        record = self.night(9)
        self.assertEqual(record["status"], "succeeded", record["steps"])
        with closing(sqlite3.connect(self.paths.archive)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM source_assets WHERE url=?", (WORKBOOK,)).fetchone(), (1,))

    def test_a_file_that_cannot_be_prepared_fails_its_own_source_until_the_publisher_replaces_it(self):
        # As an archive holds one from before files were checked as they came.
        with closing(sqlite3.connect(self.paths.archive)) as db:
            for source, name, raw in (("eia_steo", "dec26_base.xlsx", SORRY), ("ofgem", "cap.xlsx", damaged_workbook())):
                store_asset(db, self.paths.archive.parent, source, "workbook", WORKBOOK.replace("dec26_base.xlsx", name), raw,
                            Path(source), name, {"edition": "2026-12", "released_on": "2026-12-08"})
            with db:
                db.execute("INSERT INTO source_refresh_state VALUES ('eia_steo', '2026-12-09')")
        self.site["dec26_base.xlsx"] = SORRY
        record = self.night(10)
        self.assertEqual(record["status"], "partial", record["steps"])
        self.assertEqual(set(self.failed(record)), {"eia_steo", "ofgem"})
        self.assertIn(WORKBOOK, self.failed(record)["eia_steo"])
        self.assertNotIn("cap.xlsx", self.failed(record)["eia_steo"])
        self.assertIn("cap.xlsx", self.failed(record)["ofgem"])
        self.assertEqual(step(record, "switch")["outcome"], "ok")

        # The edition is older than the checkpoint, but no copy of its workbook could ever be read.
        self.site["dec26_base.xlsx"] = self.right
        record = self.night(11)
        self.assertEqual(set(self.failed(record)), {"ofgem"})
        self.assertNotIn("not rebuilt", str(step(record, "forecasts").get("error")))


class UnreadableFileTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = self.folder / "archive.sqlite3"

    def refresh(self, source, site, day):
        with patch.object(ingestion_cli, "fetch", lambda url: site[url.rsplit("/", 1)[-1]]), \
                redirect_stdout(io.StringIO()) as printed:
            try:
                run = ingestion_cli.refresh(source, None, day, self.archive, server=True)
            finally:
                self.printed = printed.getvalue()
        return run

    def rows(self, query):
        with closing(sqlite3.connect(self.archive)) as db:
            return db.execute(query).fetchall()

    def test_the_other_files_are_prepared_when_one_cannot_be(self):
        with closing(sqlite3.connect(self.archive)) as db:
            prepare_database(db)
            files = {"a.json": b"{broken", "b.json": b'{"rate": 4.25}', "c.pdf": b"%PDF-1.7 cut", "d.xlsx": SORRY}
            for name, raw in files.items():
                store_asset(db, self.folder, "ons", "index_series", f"https://example.org/{name}", raw, Path("ons"), name, {})
            with self.assertRaises(ValueError) as raised:
                prepare_files(db, self.folder)
            for name in ("a.json", "c.pdf", "d.xlsx"):
                self.assertIn(f"https://example.org/{name}", str(raised.exception))
            self.assertNotIn("b.json", str(raised.exception))
            self.assertEqual(db.execute("SELECT url FROM snapshots").fetchall(), [("https://example.org/b.json",)])
            self.assertEqual(unprepared_files(db), 3)

            # A copy that could not be read no longer counts once a later one from the same address could.
            book = io.BytesIO()
            sheet = Workbook()
            sheet.active.append(["Rate", 4.25])
            sheet.save(book)
            for name, raw in (("a.json", b'{"rate": 4.5}'), ("c.pdf", two_page_report("The rate is 4.25%.")),
                              ("d.xlsx", book.getvalue())):
                store_asset(db, self.folder, "ons", "index_series", f"https://example.org/{name}", raw, Path("ons"), name, {})
            self.assertEqual(prepare_files(db, self.folder, native_only=("ons",)), 3)
            self.assertEqual(unprepared_files(db), 0)

    def test_an_outlook_notice_without_words_does_not_hold_up_the_edition(self):
        site = {"outlook.php": OUTLOOK.replace(b"</td></tr>", b"</td><td><a href='notice.php'>Notice</a></td></tr>"),
                "dec26.pdf": two_page_report("We expect prices to rise."), "notice.php": b"<html><body></body></html>",
                "dec26_base.xlsx": edition("2026-12", "2026-11", [2.] * 13)}
        self.assertEqual(self.refresh("eia_steo", site, date(2026, 12, 8)).processed, 2)
        self.assertIn("notice.php", self.printed)

    def test_ofgem_files_are_checked_before_they_are_saved_and_asked_for_again(self):
        self.enterContext(patch.object(ofgem, "collect", collect_ofgem))
        page = b"""<main><h1>Energy price cap</h1><time datetime="2026-12-15"></time>
                   <div class="c-wysiwyg"><p>New rates.</p></div></main>"""
        book = io.BytesIO()
        Workbook().save(book)
        for name, damaged in (("rates.xlsx", damaged_workbook()), ("rates.xlsx", SORRY), ("rates.pdf", b"%PDF-1.7 cut")):
            with self.subTest(name, damaged=damaged[:20]):
                site = {"energy-price-cap-default-tariff-levels": f"""<section><h2>1 January to 31 March 2027</h2>
                            <a href="/files/{name}">Energy price cap levels</a></section>""".encode(),
                        "changes-energy-price-cap-between-1-january-and-31-march-2027": page,
                        "sitemap.xml": b"<urlset></urlset>", name: damaged}
                with self.assertRaisesRegex(ValueError, f"https://www.ofgem.gov.uk/files/{name}"):
                    self.refresh("ofgem", site, date(2026, 12, 15))
                self.assertEqual(self.rows("SELECT url FROM source_assets"), [])
                self.assertEqual(self.rows("SELECT * FROM source_refresh_state"), [])


if __name__ == "__main__":
    unittest.main()
