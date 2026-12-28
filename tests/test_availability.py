"""What the archive held, or could have held, on a past day: confirmed, estimated or unknown."""

from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import sqlite3
import unittest
from unittest.mock import patch

from scripts.ingestion.availability import availability, document_at, observations_at, snapshot_availability
from scripts.ingestion.collectors import eia_api
from scripts.ingestion.storage import prepare_database, store_article


class RuleTests(unittest.TestCase):
    def test_the_three_levels(self):
        day = date(2026, 11, 10)
        for expected, evidence in (
                ("confirmed", dict(first_seen="2026-11-10T23:59:00+00:00")),
                ("confirmed", dict(first_seen="2026-11-09T03:30:00+00:00", published_on="2026-11-12", edited=True)),
                ("estimated", dict(first_seen="2026-11-19T17:38:33+00:00", published_on="2026-11-10")),
                ("unknown", dict(first_seen="2026-11-19T17:38:33+00:00", published_on="2026-11-11")),
                ("unknown", dict(first_seen="2026-11-19T17:38:33+00:00")),
                ("unknown", dict(first_seen="2026-11-19T17:38:33+00:00", published_on="2026-11-01", edited=True)),
                # 23:30 in New York on the 10th is already the 11th in UTC, the clock the archive keeps.
                ("unknown", dict(first_seen="2026-11-10T23:30:00-05:00"))):
            with self.subTest(expected=expected, **evidence):
                self.assertEqual(availability(day, **evidence), expected)


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)

    def save(self, text, collected, published="2026-11-03", document_id="eia_news:1", url="https://eia.gov/1",
             document_type="article", updated_at=None, **fields):
        """Save a copy collected on a day and return its snapshot ID."""
        document = {"source": "eia_news", "url": url, "title": "Gas", "published_on": published, "paragraphs": [text],
                    "metadata": {"document_id": document_id, "document_type": document_type, "published_at": None,
                                 "published_at_source": None, "updated_at": updated_at}, **fields}
        self.assertTrue(store_article(self.db, document, b"<html>", retrieved_at=f"{collected}T03:30:00+00:00"))
        return self.db.execute("SELECT max(id) FROM snapshots").fetchone()[0]

    def at(self, *day, document_id="eia_news:1"):
        return document_at(self.db, document_id, date(*day) if day else None)

    def test_a_changed_copy_counts_from_the_day_it_was_first_seen_whatever_date_it_carries(self):
        first, changed = self.save("Prices rose.", "2026-11-19"), self.save("Prices fell.", "2026-12-01")
        self.assertEqual(self.at(2026, 11, 10), {"snapshot_id": first, "availability": "estimated"})
        self.assertEqual(self.at(2026, 11, 30), {"snapshot_id": first, "availability": "confirmed"})
        self.assertEqual(self.at(2026, 12, 1), {"snapshot_id": changed, "availability": "confirmed"})
        levels = [snapshot_availability(self.db, changed, date(2026, *day)) for day in ((11, 10), (11, 30), (12, 1))]
        self.assertEqual(levels, ["unknown", "unknown", "confirmed"])

    def test_without_a_day_the_newest_copy_is_returned(self):
        self.save("Prices rose.", "2026-11-19")
        newest = self.save("Prices fell.", "2026-12-01")
        self.assertEqual(self.at(), {"snapshot_id": newest})

    def test_a_document_dated_after_the_day_or_never_collected_is_not_there(self):
        self.save("Prices rose.", "2026-11-19")
        self.assertIsNone(self.at(2026, 11, 2))
        self.assertIsNone(self.at(2026, 11, 2, document_id="eia_news:2"))
        self.assertIsNone(self.at(document_id="eia_news:2"))

    def test_a_first_copy_without_a_date_or_edited_before_it_was_collected_is_unknown(self):
        def notices(*dates):
            return dict(correction_notices=[{"date_as_displayed": day, "text": "An error.", "links": []} for day in dates])

        for name, fields in (("undated", dict(published=None)),
                             ("corrected", notices("12 November 2026 07:00", "4 November 2026 09:30")),
                             ("notice undated", notices("4 November 2026 09:30", "Correction")),
                             ("updated", dict(updated_at="2026-11-12T09:00:00Z"))):
            with self.subTest(name):
                snapshot = self.save("Prices rose.", "2026-11-19", document_id=name, **fields)
                self.assertEqual(self.at(2026, 11, 10, document_id=name),
                                 {"snapshot_id": snapshot, "availability": "unknown"})
                self.assertEqual(self.at(2026, 11, 19, document_id=name)["availability"], "confirmed")
        # A change the publisher dates on or before the day was already in the copy readers saw then.
        for name, level in (("updated", "estimated"), ("corrected", "estimated"), ("notice undated", "unknown")):
            self.assertEqual(self.at(2026, 11, 12, document_id=name)["availability"], level, name)

    def test_a_file_replaced_at_the_same_address_is_a_changed_copy(self):
        # Each file revision has an ID of its own, which ends with the file's digest.
        url = "https://ofgem.gov.uk/model.xlsx"
        first, replaced = (self.save(text, collected, url=url, document_id=f"file:ofgem:{url}:{digest}",
                                     document_type="source_file")
                           for text, collected, digest in (("v1", "2026-11-19", "aa"), ("v2", "2026-12-01", "bb")))
        self.assertEqual(snapshot_availability(self.db, replaced, date(2026, 11, 10)), "unknown")
        self.assertEqual(self.at(2026, 11, 30, document_id=f"file:ofgem:{url}:bb"),
                         {"snapshot_id": first, "availability": "confirmed"})

    def test_a_replaced_pdf_is_a_changed_copy_of_one_attached_to_its_release(self):
        # A BLS release's PDF belongs to the release's own snapshot, under the release's address and ID.
        pdf = "https://bls.gov/cpi.pdf"
        release = self.save("CPI rose.", "2026-11-19", document_id="bls:cpi", url="https://bls.gov/cpi")
        with self.db:
            self.db.execute("UPDATE snapshots SET document_json = json_set(document_json, '$.metadata.pdf_url', ?, "
                            "'$.metadata.attachment_id', ?)", (pdf, f"file:bls:{pdf}:aa"))
        replaced = self.save("CPI fell.", "2026-12-10", document_id=f"file:bls:{pdf}:bb", url=pdf,
                             document_type="source_file")
        self.assertEqual(snapshot_availability(self.db, replaced, date(2026, 12, 1)), "unknown")
        self.assertEqual(self.at(2026, 12, 1, document_id=f"file:bls:{pdf}:bb"),
                         {"snapshot_id": release, "availability": "confirmed"})

    def test_before_a_correction_the_superseded_edition_is_the_one_readers_had(self):
        # The ONS keeps a corrected bulletin's earlier editions, which the archive saves after the corrected one.
        def notice(day):
            return dict(correction_notices=[{"date_as_displayed": day, "text": "An error.", "links": []}])

        current = self.save("3.5%", "2026-11-19", document_id="ons:cpi", **notice("12 November 2026 07:00"))
        second = self.save("3.4%", "2026-11-19", document_id="ons:cpi:previous/v2", **notice("8 November 2026 07:00"))
        first = self.save("3.3%", "2026-11-19", document_id="ons:cpi:previous/v1")
        for day, snapshot in ((5, first), (9, second), (12, current)):
            self.assertEqual(self.at(2026, 11, day, document_id="ons:cpi"),
                             {"snapshot_id": snapshot, "availability": "estimated"})
        self.assertEqual(self.at(document_id="ons:cpi"), {"snapshot_id": current})

    def test_a_copy_saved_again_with_the_same_text_is_not_a_changed_copy(self):
        self.save("Prices rose.", "2026-11-19")
        again = self.save("Prices rose.", "2026-12-01", updated_at="2026-11-04T09:00:00Z")
        self.assertEqual(snapshot_availability(self.db, again, date(2026, 11, 10)), "estimated")


class FigureTests(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)

    def collect(self, day, **values):
        """Save Henry Hub prices (given as d11=4.05 for 11 December) as a run on that day of December does."""
        with patch.object(eia_api, "datetime") as clock:
            clock.now.return_value = datetime(2026, 12, day, 3, 30, tzinfo=timezone.utc)
            eia_api.save(self.db, eia_api.FEEDS[0], [(date(2026, 12, int(d[1:])), v) for d, v in values.items()], "r")

    def test_a_past_day_gives_the_value_as_it_was_then_and_no_day_gives_todays(self):
        self.collect(12, d10=4.12, d11=4.05)
        self.collect(15, d11=4.07, d14=3.98)

        def seen(*day):
            return [(o["date"], o["value"], o.get("availability"), o.get("first_seen", "")[:10])
                    for o in observations_at(self.db, "NGHHUUS", date(2026, 12, *day) if day else None)]

        self.assertEqual(seen(14), [("2026-12-10", 4.12, "confirmed", "2026-12-12"),
                                    ("2026-12-11", 4.05, "confirmed", "2026-12-12"),
                                    ("2026-12-14", 3.98, "unknown", "2026-12-15")])
        self.assertEqual(seen(15)[1:], [("2026-12-11", 4.07, "confirmed", "2026-12-15"),
                                        ("2026-12-14", 3.98, "confirmed", "2026-12-15")])
        self.assertEqual(observations_at(self.db, "NGHHUUS"), [
            {"date": "2026-12-10", "frequency": "daily", "value": 4.12, "request": "r"},
            {"date": "2026-12-11", "frequency": "daily", "value": 4.07, "request": "r"},
            {"date": "2026-12-14", "frequency": "daily", "value": 3.98, "request": "r"}])

    def test_a_value_is_unknown_before_it_was_collected_since_its_source_gives_no_release_date(self):
        self.collect(12, d10=4.12, d11=4.05)
        self.collect(15, d10=4.2)
        # The first version, never the later one, stands for a day before either was collected.
        self.assertEqual([(o["date"], o["value"], o["availability"])
                          for o in observations_at(self.db, "NGHHUUS", date(2026, 12, 10))],
                         [("2026-12-10", 4.12, "unknown")])

    def test_values_saved_before_versions_were_kept_are_never_confirmed_for_an_earlier_day(self):
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            with db:
                db.execute("DROP TABLE forecaster_figures")
                db.execute("DROP TABLE yearly_forecasts")
                db.execute("DROP TABLE observation_versions")
                db.execute("PRAGMA user_version = 6")
                db.execute("INSERT INTO latest_observations VALUES ('NGHHUUS','2020-01-02','daily',4.12,'r')")
            prepare_database(db)
            upgraded = datetime.now(timezone.utc).date()
            for day, level in ((upgraded, "confirmed"), (upgraded - timedelta(days=1), "unknown")):
                self.assertEqual([o["availability"] for o in observations_at(db, "NGHHUUS", day)],
                                 [level])


if __name__ == "__main__":
    unittest.main()
