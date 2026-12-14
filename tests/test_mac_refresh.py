"""The Mac's refresh of STEO and Ofgem: check the server's archive out, collect, check it back in.

The server is a LocalServer on a temp folder and the collectors are fakes, so nothing leaves the machine and no PDF
table extraction runs.
"""

from contextlib import closing, redirect_stdout
from datetime import date
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.daily import checkout
from scripts.ingestion.collectors import eia_steo, ofgem
from scripts.ingestion.common import document
from scripts.ingestion.storage import prepare_database
from scripts.mac_refresh import refresh as mac

TODAY = date(2026, 12, 14)


def documents(db):
    with closing(sqlite3.connect(db)) as archive:
        return sorted(row[0] for row in archive.execute("SELECT url FROM snapshots"))


class MacRefreshTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.server_archive = root / "server" / "eia.sqlite3"
        self.server_archive.parent.mkdir()
        with closing(sqlite3.connect(self.server_archive)) as db:
            prepare_database(db)
        self.server = checkout.LocalServer(self.server_archive)
        self.mac_archive = root / "mac" / "eia.sqlite3"
        self.windows = {}
        self.fail = None
        for name, module in {"eia_steo": eia_steo, "ofgem": ofgem}.items():
            self.enterContext(patch.object(module, "collect", self.collector(name)))
        self.extract = self.enterContext(patch("scripts.ingestion.cli.prepare_tables", return_value=(0, 0)))

    def collector(self, source):
        def collect(run):
            self.windows[source] = (run.since, run.until)
            if self.fail == source:
                raise OSError("publisher unreachable")
            doc = document(source, f"https://example.org/{source}/december", f"{source} December", TODAY, "report")
            doc["paragraphs"] = ["Prices rose in December."]
            run.save(doc, b"<html>saved page</html>")
        return collect

    def refresh(self):
        with redirect_stdout(io.StringIO()):
            return mac.refresh(self.server, self.mac_archive, holder="karims-mac", today=TODAY)

    def test_the_refresh_collects_steo_and_ofgem_and_checks_the_archive_back_in(self):
        result = self.refresh()

        self.assertEqual(set(self.windows), {"eia_steo", "ofgem"})
        self.assertEqual(documents(self.server_archive), ["https://example.org/eia_steo/december",
                                                          "https://example.org/ofgem/december"])
        self.assertIsNone(checkout.current_checkout(self.server_archive))
        self.assertEqual({call.kwargs["source"] for call in self.extract.call_args_list}, {"eia_steo", "ofgem"})
        # The archive the upload replaced is backed up, as it was before the check-out.
        self.assertEqual(documents(result["backup"]), [])
        self.assertTrue(result["backup"].name.endswith(checkout.CHECKIN_SUFFIX))

    def test_a_failed_collection_uploads_nothing_and_releases_the_archive(self):
        self.fail = "ofgem"
        with self.assertRaises(OSError):
            self.refresh()
        self.assertEqual(documents(self.server_archive), [])
        self.assertIsNone(checkout.current_checkout(self.server_archive))
        self.assertFalse((self.server_archive.parent / "backups").exists())

    def test_the_mac_cannot_check_out_an_archive_already_checked_out(self):
        self.server.check_out("another-mac", self.mac_archive.with_name("other.sqlite3"))
        with self.assertRaises(checkout.CheckedOut):
            self.refresh()
        self.assertEqual(self.windows, {})
        self.assertEqual(checkout.current_checkout(self.server_archive)["holder"], "another-mac")

    def test_the_mac_cannot_check_out_while_the_daily_run_is_writing(self):
        with checkout.archive_lock(self.server_archive):
            with self.assertRaises(checkout.Busy):
                self.refresh()
        self.assertIsNone(checkout.current_checkout(self.server_archive))

    def test_a_check_in_onto_a_changed_archive_is_refused_and_nothing_is_merged(self):
        held = self.server.check_out("karims-mac", self.mac_archive)
        with closing(sqlite3.connect(self.server_archive)) as db, db:
            db.execute("INSERT INTO source_refresh_state VALUES ('ons', '2026-12-13')")
        with closing(sqlite3.connect(self.mac_archive)) as db, db:
            db.execute("INSERT INTO source_refresh_state VALUES ('ofgem', '2026-12-14')")

        with self.assertRaises(checkout.Diverged):
            self.server.check_in(self.mac_archive, held)
        with closing(sqlite3.connect(self.server_archive)) as db:
            self.assertEqual(db.execute("SELECT source_id FROM source_refresh_state").fetchall(), [("ons",)])
        self.assertEqual(checkout.current_checkout(self.server_archive)["holder"], "karims-mac")

    def test_a_refresh_whose_check_in_is_refused_releases_the_archive_and_keeps_its_work_on_the_mac(self):
        def server_changes_meanwhile(run):
            with closing(sqlite3.connect(self.server_archive)) as db, db:
                db.execute("INSERT INTO source_refresh_state VALUES ('ons', '2026-12-13')")
        self.enterContext(patch.object(ofgem, "collect", server_changes_meanwhile))

        with self.assertRaises(checkout.Diverged):
            self.refresh()
        self.assertEqual(documents(self.server_archive), [])
        self.assertEqual(documents(self.mac_archive), ["https://example.org/eia_steo/december"])
        self.assertIsNone(checkout.current_checkout(self.server_archive))

    def test_a_check_in_needs_the_check_out_that_holds_the_archive(self):
        stale = self.server.check_out("karims-mac", self.mac_archive)
        self.server.release()
        self.server.check_out("another-mac", self.mac_archive.with_name("other.sqlite3"))
        with self.assertRaises(checkout.CheckedOut):
            self.server.check_in(self.mac_archive, stale)
        self.assertEqual(checkout.current_checkout(self.server_archive)["holder"], "another-mac")


if __name__ == "__main__":
    unittest.main()
