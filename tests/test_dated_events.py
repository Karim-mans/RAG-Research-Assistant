"""Dated events: what the finder takes from EIA's own sentences, what a candidate shows, and what a yes or no does.

The sentences are EIA's, quoted from its outlooks and Today in Energy articles.
"""

from contextlib import closing, redirect_stdout
from datetime import date
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts.dated_events.__main__ import main
from scripts.dated_events.candidates import find_candidates
from scripts.dated_events.events_file import FILE as EVENTS, problems_in_events
from scripts.dated_events.finder import find_events
from scripts.dated_events.nightly import write_events
from scripts.dated_events.review import REVIEWED, approve, decline, read_reviewed, waiting
from scripts.deploy.permitted import permitted
from scripts.deploy.publish import is_public
from scripts.sources.permissions import Permissions, series_terms
from scripts.sources.publishers import PUBLISHERS
from scripts.sources.registry import public_publishers, publishers_besides_eia
from scripts.ingestion.storage import prepare_database, store_article
from scripts.retrieval.corpus import Passage, open_corpus, save_corpus
from scripts.retrieval.index import public_corpus_path

BRENT, GAS = "BREPUUS", "NGHHUUS"


def days(text, published):
    return [event.day.isoformat() for event in find_events(text, date.fromisoformat(published))]


class FinderTests(unittest.TestCase):
    def test_a_sentence_naming_a_day_and_an_oil_or_gas_event_is_found(self):
        for text, published, day, commodities in (
                ("On January 10, 2025, the United States announced additional sanctions on several oil vessels "
                 "transporting crude oil from Russia.", "2025-02-11", "2025-01-10", (BRENT,)),
                ("The price increase followed Iran’s closure of the Strait of Hormuz on March 2.",
                 "2026-03-26", "2026-03-02", (BRENT,)),
                ("QatarEnergy declared force majeure on March 4, which has forced Asian buyers who import over 80% of "
                 "Qatari gas to compete for spot cargoes on global markets to replace lost contract volumes.",
                 "2026-04-28", "2026-03-04", (GAS,)),
                ("On April 22, 2026, Golden Pass LNG—the 9th liquefied natural gas (LNG) terminal in the United "
                 "States— shipped its first cargo from Train 1, according to the project developer.",
                 "2026-04-23", "2026-04-22", (GAS,))):
            with self.subTest(day):
                event, = find_events(text, date.fromisoformat(published))
                self.assertEqual((event.day.isoformat(), event.commodities, event.quote), (day, commodities, text))

    def test_a_sentence_that_names_a_day_but_no_event_is_left_out(self):
        for text, published in (
                # Page furniture and the outlook's own dates.
                ("Current forecast: June 9, 2026; previous forecast: May 12, 2026 2026 2027.", "2026-06-09"),
                ("EIA completed modeling and analysis for this report on June 4, 2026.", "2026-06-09"),
                # Levels, weeks and ranges of days.
                ("As of October 31, inventories are 4% above the five-year (2020–24) average after above-average "
                 "injections into storage throughout much of the injection season.", "2025-11-14"),
                ("Working natural gas stocks fell 360 billion cubic feet (Bcf) in the Lower 48 states for the week "
                 "ending January 30, 2026, amid Winter Storm Fern—the largest weekly net withdrawal reported in the "
                 "history of the Weekly Natural Gas Storage Report .", "2026-02-05"),
                ("No laden LNG vessels are known to have crossed the strait between March 1 and April 24, according to "
                 "Kpler data.", "2026-04-28"),
                ("The Marine Minerals Administration reports that as of Thursday, October 8, 130 production platforms and "
                 "rigs have been evacuated or moved resulting in production shut-ins of about 1.3 million barrels per day "
                 "of crude oil.", "2026-10-09"),
                # Prices and volatility, also beside an event word.
                ("The price of Brent crude oil surpassed $100/b on March 12 and continued to generally increase "
                 "throughout the month.", "2026-04-07"),
                ("The Brent crude oil spot price increased sharply in April, reaching a high of $138 per barrel (b) on "
                 "April 7 and averaging $117/b for the month, as the de facto closure of the Strait of Hormuz "
                 "tightened global oil supplies.", "2026-05-12"),
                ("Since the conflict began in late February, crude oil implied volatility has averaged 78%, with daily "
                 "Brent crude oil implied volatility reaching as high as 106% on March 12.", "2026-05-12"),
                ("The front-month futures price of a barrel of Brent crude oil began the quarter at $72 per barrel (b) on "
                 "July 1, the lowest since February 26, two days before the start of the war.", "2026-10-05"),
                # An event outside oil and gas.
                ("On August 3, the Texas governor announced a pause on new data center development.", "2026-08-11"),
                # Days still to come.
                ("We expect inventories will end the injection season on October 31 with 3,910 Bcf of natural gas in "
                 "storage.", "2025-07-08")):
            with self.subTest(text[:60]):
                self.assertEqual(days(text, published), [])

    def test_the_event_s_own_day_is_taken_among_several(self):
        self.assertEqual(days(
            "The Brent crude oil spot price rose from an average of $71 per barrel (b) on February 27 to $104/b on "
            "March 9 following the onset of military action in the Middle East that began on February 28.",
            "2026-03-10"), ["2026-02-28"])
        self.assertEqual(days(
            "Following U.S. strikes on Iran (June 21) and an Iranian response (June 23), a ceasefire between Iran and "
            "Israel was reached.", "2025-08-06"), ["2025-06-21", "2025-06-23"])
        # The next decision had not happened when the outlook came out.
        self.assertEqual(days(
            "On March 1, OPEC+ agreed to begin increasing production in April 2026 by a total of 206,000 b/d in response "
            "to estimated low oil inventories, with the next decision to come on April 5.", "2026-03-10"), ["2026-03-01"])

    def test_a_second_event_in_a_sentence_keeps_its_own_day(self):
        self.assertEqual(days(
            "The U.S. government announced plans for the release of crude oil from the Strategic Petroleum Reserve (SPR) "
            "on March 11 and announced a 60-day Jones Act waiver to allow foreign vessels to transport commodities "
            "between U.S. ports on March 17.", "2026-04-07"), ["2026-03-11", "2026-03-17"])

    def test_a_day_without_a_year_is_read_from_the_publication_date_or_an_older_month_the_sentence_names(self):
        event, = find_events("On November 30, OPEC+ reaffirmed plans to keep production flat in the first quarter.",
                             date(2026, 1, 13))
        self.assertEqual((event.day, event.year_stated), (date(2025, 11, 30), False))
        # Half a year back, when the nearer June is still to come.
        self.assertEqual(days(
            "Events such as Israel’s June 13 strikes on Iran and attacks between Russia and Ukraine targeting oil "
            "infrastructure periodically supported prices.", "2026-01-05"), ["2025-06-13"])
        # An earlier month of the same year does not pull December back a year; a month years ago does set the year.
        self.assertEqual(days("OPEC+ began raising output in February 2026, and on December 3 it agreed to stop.",
                              "2026-12-10"), ["2026-12-03"])
        self.assertEqual(days(
            "In April 2020 (the first full month following the March 13 declaration of the COVID-19 national emergency), "
            "refineries shut down units as crude oil demand fell.", "2025-08-27"), ["2020-03-13"])
        self.assertEqual(days("OPEC+ agreed on February 30, 2025, to raise output.", "2025-03-11"), [])

    def test_a_report_page_s_lines_are_joined_without_its_header_and_headings(self):
        page = """July 2026
U.S. Energy Information Administration | Short-Term Energy Outlook 4
Global Oil Markets
Global oil prices
On June 18, the United States and Iran signed a memorandum of understanding (MOU) to end the
conflict and open the Strait of Hormuz, which had been effectively closed since February 28 when the
conflict began. The sentence after it runs over the end of the page on June 20, after an attack on an oil
""".replace("\n", "\n\n")
        found = list(find_events(page, date(2026, 7, 7), wrapped=True))
        quote = ("On June 18, the United States and Iran signed a memorandum of understanding (MOU) to end the conflict "
                 "and open the Strait of Hormuz, which had been effectively closed since February 28 when the conflict "
                 "began.")
        self.assertEqual([(event.day, event.quote) for event in found],
                         [(date(2026, 6, 18), quote), (date(2026, 2, 28), quote)])
        # A link ends a line early without being a heading.
        linked = "We raised our forecast.\n\nOn May 31, OPEC+\n\nmembers agreed to a third month of planned increases in July."
        self.assertEqual([event.quote for event in find_events(linked, date(2025, 6, 10), wrapped=True)],
                         ["On May 31, OPEC+ members agreed to a third month of planned increases in July."])

    def test_an_article_s_paragraphs_are_read_apart(self):
        article = ("Export facilities (2016–2031)\n\nEnergia Costa Azul, the second LNG export facility in Mexico, shipped "
                   "its initial cargo from Phase 1 of the terminal on July 8, according to the project developer .")
        event, = find_events(article, date(2026, 7, 24))
        self.assertTrue(event.quote.startswith("Energia Costa Azul"))


OPEC = "On November 30, OPEC+ reaffirmed plans to keep production flat in the first quarter."
CLOSURE = "The price increase followed Iran’s closure of the Strait of Hormuz on March 2."


class ArchiveCase(unittest.TestCase):
    """A small archive and its public passages: documents collected long after they were published, as the real ones."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = self.folder / "eia.sqlite3"
        with closing(sqlite3.connect(self.archive)) as db:
            prepare_database(db)
        self.passages = []

    def save(self, number, published, *texts, source="eia_news", collected="2026-11-19", url=None, **meta):
        """Save one document and its passages; returns its snapshot ID."""
        name = f"{source}:{number}"
        url = url or f"https://www.eia.gov/todayinenergy/detail.php?id={number}"
        doc = {"source": source, "url": url, "title": f"Article {number}", "published_on": published,
               "paragraphs": list(texts),
               "metadata": {"document_id": name, "document_type": "article", "updated_at": meta.pop("updated_at", None),
                            "published_at": None, "published_at_source": None}}
        with closing(sqlite3.connect(self.archive)) as db:
            store_article(db, doc, b"<html>", retrieved_at=f"{collected}T19:20:00+00:00")
            snapshot, = db.execute("SELECT max(id) FROM snapshots").fetchone()
        section = f"page-{meta['pdf_page']}." if "pdf_page" in meta else ""
        self.passages += [Passage(f"{name}:{snapshot}:hash:{section}{n}", f"Article {number}\nEIA\n\n{text}", {
            "document_id": name, "source_id": source, "snapshot_id": snapshot, "title": doc["title"],
            "canonical_url": url, "published_on": published, "retrieved_at": f"{collected}T19:20:00+00:00", **meta})
            for n, text in enumerate(texts, 1)]
        return snapshot

    def find(self):
        save_corpus(public_corpus_path(self.archive), self.passages)
        with closing(open_corpus(self.archive)) as db, closing(open_corpus(public_corpus_path(self.archive))) as corpus:
            return find_candidates(db, corpus)


class CandidateTests(ArchiveCase):
    def test_a_candidate_shows_its_day_sentence_document_date_level_and_link(self):
        snapshot = self.save(7, "2026-03-26", "Tankers waited.", CLOSURE)
        candidate, = self.find()["candidates"]
        self.assertRegex(candidate.pop("id"), r"^[0-9a-f]{10}$")
        self.assertEqual(candidate, {
            "day": "2026-03-02", "year_stated": False, "commodities": ["BREPUUS"],
            "quote": CLOSURE, "passage_ref": f"P{snapshot}.2", "source_id": "eia_news",
            "publisher": "U.S. Energy Information Administration (EIA), Today in Energy", "title": "Article 7",
            "url": "https://www.eia.gov/todayinenergy/detail.php?id=7", "published_on": "2026-03-26",
            "collected_on": "2026-11-19", "availability": "estimated"})

    def test_an_outlook_s_report_is_named_by_its_month_and_linked_at_its_page(self):
        self.save("jan26", "2026-01-13", OPEC, source="eia_steo", evidence_type="pdf_text", pdf_page=6,
                  reference_period="2026-01", url="https://www.eia.gov/outlooks/steo/archives/jan26.pdf")
        candidate, = self.find()["candidates"]
        self.assertEqual((candidate["title"], candidate["url"], candidate["day"]),
                         ("Short-Term Energy Outlook, January 2026",
                          "https://www.eia.gov/outlooks/steo/archives/jan26.pdf#page=6", "2025-11-30"))

    def test_the_level_is_the_copy_s_on_the_day_the_document_is_dated(self):
        self.save(1, "2026-11-18", "On November 3, OPEC+ agreed to raise output.", collected="2026-11-18")
        self.save(2, "2026-11-10", "On November 2, OPEC+ agreed to raise output.")
        self.save(3, "2026-11-10", "On November 1, OPEC+ agreed to raise output.", updated_at="2026-11-12T09:00:00Z")
        # These say so only in their own words: a line in the article, and a notice beside the outlook's report.
        self.save(4, "2026-10-30", "On October 30, OPEC+ agreed to raise output.",
                  "This TIE was updated on November 4 to clarify language.")
        self.save(5, "2026-10-29", "On October 29, OPEC+ agreed to raise output.",
                  "This article was updated on NOVEMBER 4, 2026.")
        # A notice that gives no day: the change may have come after the article's date.
        for number, notice in enumerate(("The TIE was reposted to correct a data point.",
                                         "This TIE has been updated to correct data and sources.",
                                         "The article has been corrected to fix a data error"), 6):
            self.save(number, f"2026-09-{number:02}", f"On September {number}, OPEC+ agreed to raise output.", notice)
        steo = dict(source="eia_steo", reference_period="2025-02")
        self.save("feb25", "2025-02-11", "The January 10 announcement of sanctions on Russia's oil raised prices.",
                  evidence_type="pdf_text", pdf_page=5, **steo)
        self.save("notice", "2025-02-11", "Paragraph 24 · Notice: We reposted the February STEO report on Wednesday, "
                  "February 12, at 10:00 a.m. to correct for an error in Table 3a.", **steo)
        self.assertEqual({c["day"]: c["availability"] for c in self.find()["candidates"]}, {
            "2026-11-03": "confirmed", "2026-11-02": "estimated", "2026-11-01": "unknown", "2026-10-30": "unknown",
            "2026-10-29": "unknown", "2026-09-06": "unknown", "2026-09-07": "unknown", "2026-09-08": "unknown",
            "2025-01-10": "unknown"})

    def test_only_the_text_of_outlooks_and_articles_is_read_and_events_before_2025_are_left_out(self):
        self.save(1, "2026-03-26", CLOSURE, source="ofgem")
        self.save("xlsx", "2026-03-26", CLOSURE, source="eia_steo", evidence_type="workbook")
        self.save("table", "2026-03-26", CLOSURE, source="eia_steo", evidence_type="pdf_table")
        self.save(2, "2025-01-13", "On December 26, 2024, Plaquemines LNG shipped its first cargo.")
        self.assertEqual(self.find(), {"candidates": [], "unverified": 0})

    def test_a_quote_its_passage_does_not_hold_is_not_listed_but_counted(self):
        self.save(1, "2026-03-26", CLOSURE)
        with patch("scripts.dated_events.candidates.quoted_in", return_value=False):
            self.assertEqual(self.find(), {"candidates": [], "unverified": 1})

    def test_a_sentence_repeated_in_one_document_is_listed_once(self):
        self.save(1, "2026-03-26", CLOSURE, CLOSURE)
        self.assertEqual(len(self.find()["candidates"]), 1)


class ReviewTests(ArchiveCase):
    def setUp(self):
        super().setUp()
        self.save(1, "2026-03-26", CLOSURE)
        self.save(2, "2026-01-13", OPEC)
        self.reviewed = self.folder / "reviewed.json"
        self.reviewed.write_text(json.dumps({"format": "dated-events/1", "approved": [], "declined": []}))

    def test_karim_s_answers_are_whole_and_given_once(self):
        reviewed = read_reviewed(REVIEWED)
        answered = [event["id"] for event in (*reviewed["approved"], *reviewed["declined"])]
        self.assertEqual(len(answered), len(set(answered)))

    def test_a_yes_keeps_the_event_and_a_no_stops_it_waiting(self):
        opec, closure = candidates = self.find()["candidates"]
        self.assertEqual(waiting(candidates, read_reviewed(self.reviewed)), candidates)
        approve(self.reviewed, closure, label="Strait of Hormuz closed", importance="major")
        decline(self.reviewed, opec)
        reviewed = read_reviewed(self.reviewed)
        self.assertEqual(reviewed["approved"], [{**closure, "label": "Strait of Hormuz closed", "importance": "major"}])
        self.assertEqual(reviewed["declined"], [{key: opec[key] for key in ("id", "day", "quote")}])
        self.assertEqual(waiting(candidates, reviewed), [])
        # Changing his mind moves it.
        decline(self.reviewed, closure)
        self.assertEqual(read_reviewed(self.reviewed)["approved"], [])

    def test_a_file_edited_into_something_else_is_refused(self):
        _, closure = self.find()["candidates"]
        approve(self.reviewed, closure, label="Strait of Hormuz closed", importance="major")
        good = json.loads(self.reviewed.read_text())
        for problem, change in (("no quote", {"quote": ""}), ("a bad day", {"day": "March 2"}),
                                ("an unknown level", {"availability": "sure"}), ("another field", {"cause": "war"}),
                                ("an unknown series", {"commodities": ["WTI"]}),
                                ("another level", {"importance": "critical"}), ("a level in capitals", {"importance": "Major"}),
                                ("a blank label", {"label": " "}),
                                ("no label", {"label": None}), ("no level", {"importance": None})):
            with self.subTest(problem), self.assertRaisesRegex(ValueError, closure["id"]):
                self.reviewed.write_text(json.dumps({**good, "approved": [{**good["approved"][0], **change}]}))
                read_reviewed(self.reviewed)

    def test_the_command_lists_what_waits_and_records_the_answers_without_touching_the_archive(self):
        opec, closure = self.find()["candidates"]
        before = self.archive.read_bytes()
        out = self.folder / "list.md"

        def command(*args):
            with redirect_stdout(io.StringIO()) as printed:
                main(["--archive", str(self.archive), "--reviewed", str(self.reviewed), *args])
            return printed.getvalue()

        command("--out", str(out))
        text = out.read_text()
        for shown in (CLOSURE, OPEC, "2 March 2026", "26 March 2026", "estimated", closure["url"], closure["id"]):
            self.assertIn(shown, text)
        # A yes comes with Karim's own label and level: neither is ever filled in.
        for missing in ((), ("--label", "Strait of Hormuz closed"), ("--importance", "major"),
                        ("--label", "Strait of Hormuz closed", "--importance", "critical"),
                        ("--label", " ", "--importance", "major")):
            with self.subTest(missing), patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                command("--approve", closure["id"], *missing)
        self.assertEqual(read_reviewed(self.reviewed)["approved"], [])
        command("--approve", closure["id"], "--label", "Strait of Hormuz closed", "--importance", "major",
                "--decline", opec["id"])
        self.assertEqual(read_reviewed(self.reviewed)["approved"],
                         [{**closure, "label": "Strait of Hormuz closed", "importance": "major"}])
        command("--out", str(out))
        self.assertNotIn(CLOSURE, out.read_text())
        with self.assertRaises(SystemExit):
            command("--approve", "0123456789", "--label", "Name", "--importance", "major")
        self.assertEqual(self.archive.read_bytes(), before)


ROOT = Path(__file__).resolve().parents[1]
# Made-up events in the published format, for tests only. They sit beside the replay, whose page tests read them too:
# the web image is built from web/ alone.
INVENTED = ROOT / "web/src/replay/fixtures/invented-events.json"


class PublishedEventsTests(ArchiveCase):
    """events.json: what the nightly run writes of Karim's approved events, each checked again in tonight's archive."""

    def setUp(self):
        super().setUp()
        self.reviewed = self.folder / "reviewed.json"
        self.reviewed.write_text(json.dumps({"format": "dated-events/1", "approved": [], "declined": []}))
        self.out = self.folder / "forecasts"
        self.out.mkdir()

    def approve_all(self, *labels):
        """Approve every candidate, oldest first, with the labels given and the level significant."""
        for candidate, label in zip(self.find()["candidates"], labels, strict=True):
            approve(self.reviewed, candidate, label=label, importance="significant")
        return read_reviewed(self.reviewed)

    def answers(self, *approved):
        """Another answers file holding these approved events."""
        path = self.folder / "other-answers.json"
        path.write_text(json.dumps({"format": "dated-events/1", "approved": list(approved), "declined": []}))
        return path

    def publish(self, reviewed=None):
        save_corpus(public_corpus_path(self.archive), self.passages)
        counts, dropped = write_events(self.archive, public_corpus_path(self.archive), self.out, reviewed or self.reviewed)
        return counts, dropped, json.loads((self.out / EVENTS).read_text())

    def test_an_approved_event_is_published_as_approved_with_the_day_it_counts_from(self):
        snapshot = self.save(7, "2026-03-26", "Tankers waited.", CLOSURE)
        approved, = self.approve_all("Strait of Hormuz closed")["approved"]
        counts, dropped, published = self.publish()
        self.assertEqual((counts, dropped), ({"published": 1, "not_in_archive": 0, "left_out": 0}, []))
        self.assertEqual(problems_in_events(published), [])
        event, = published["events"]
        # The label and level are Karim's, unchanged; no reason is ever read from a quote.
        self.assertEqual({key: event[key] for key in ("id", "label", "importance", "quote", "day", "availability")},
                         {key: approved[key] for key in ("id", "label", "importance", "quote", "day", "availability")})
        self.assertEqual((event["published_on"], event["available_on"], event["passage_ref"], event["reasons"]),
                         ("2026-03-26", "2026-03-26", f"P{snapshot}.2", []))

    def test_a_quote_no_longer_in_its_document_is_left_out_and_reported_and_the_rest_stay(self):
        self.save(7, "2026-03-26", CLOSURE)
        self.save(2, "2026-01-13", OPEC)
        self.approve_all("OPEC+ holds output", "Strait of Hormuz closed")
        # The article is edited: its new copy no longer holds the sentence, and the corpus holds the new copy.
        self.passages = [p for p in self.passages if not p.metadata["document_id"].endswith(":7")]
        self.save(7, "2026-03-26", "The price increase followed a closure of the strait.", collected="2026-11-25")
        counts, dropped, published = self.publish()
        self.assertEqual(counts, {"published": 1, "not_in_archive": 0, "left_out": 1})
        self.assertEqual([event["label"] for event in published["events"]], ["OPEC+ holds output"])
        message, = dropped
        self.assertIn("Strait of Hormuz closed", message)
        self.assertIn("quote is no longer in its document", message)

    def test_a_changed_publication_date_or_availability_leaves_the_event_out(self):
        self.save(7, "2026-03-26", CLOSURE)
        approved, = self.approve_all("Strait of Hormuz closed")["approved"]
        for name, value, words in (("published_on", "2026-03-20", "publication date is now 2026-03-26"),
                                   ("availability", "confirmed", "availability is now estimated")):
            with self.subTest(name):
                counts, dropped, published = self.publish(self.answers(approved | {name: value}))
                self.assertEqual((counts["left_out"], published["events"]), (1, []))
                self.assertIn(words, dropped[0])

    def test_a_quote_only_in_an_edited_copy_counts_from_the_day_that_copy_was_first_seen(self):
        self.save(7, "2026-03-26", "Tankers waited.")
        self.passages = []  # the corpus holds the newest copy alone
        self.save(7, "2026-03-26", "Tankers waited.", CLOSURE, collected="2026-11-25")
        approved, = self.approve_all("Strait of Hormuz closed")["approved"]
        self.assertEqual(approved["availability"], "unknown")
        _, _, published = self.publish()
        event, = published["events"]
        self.assertEqual((event["published_on"], event["available_on"], event["availability"]),
                         ("2026-03-26", "2026-11-25", "unknown"))

    def test_an_event_whose_document_this_archive_lacks_is_counted_not_reported(self):
        self.save(7, "2026-03-26", CLOSURE)
        approved, = self.approve_all("Strait of Hormuz closed")["approved"]
        elsewhere = {**approved, "id": "0123456789", "url": "https://www.eia.gov/todayinenergy/detail.php?id=99"}
        counts, dropped, _ = self.publish(self.answers(approved, elsewhere))
        self.assertEqual((counts, dropped), ({"published": 1, "not_in_archive": 1, "left_out": 0}, []))

    def test_an_answers_file_that_is_not_whole_publishes_nothing_and_leaves_no_earlier_file(self):
        self.save(7, "2026-03-26", CLOSURE)
        self.approve_all("Strait of Hormuz closed")
        self.publish()
        answers = json.loads(self.reviewed.read_text())
        answers["approved"][0]["label"] = None  # the nightly run never fills one in
        self.reviewed.write_text(json.dumps(answers))
        with self.assertRaisesRegex(ValueError, "no label"):
            write_events(self.archive, public_corpus_path(self.archive), self.out, self.reviewed)
        self.assertFalse((self.out / EVENTS).exists())


def invented_file():
    return INVENTED.read_bytes()


def allowed(off=(), not_eia=None, private=None):
    """The registry's terms; by default the registry's other publishers too, as on the server."""
    return Permissions(series_terms(), frozenset(off), publishers_besides_eia() if not_eia is None else frozenset(not_eia),
                       public_publishers() - {private})


class EventsFilePermissionsTests(unittest.TestCase):
    """What publishing lets through of an events file, whatever a bundle holds."""

    def published(self, raw=None, approved=None, **permissions):
        raw = invented_file() if raw is None else raw
        approved = json.loads(invented_file())["events"] if approved is None else approved
        files = permitted({EVENTS: raw}, allowed(**permissions), approved=approved)
        return json.loads(files[EVENTS]) if EVENTS in files else None

    def test_the_file_is_public_and_kept_byte_for_byte_when_nothing_is_withheld(self):
        self.assertTrue(is_public(EVENTS))
        caddy = (ROOT / "deploy/Caddyfile").read_text()
        pattern = re.search(r"@public path_regexp (\S+)", caddy)[1]
        self.assertRegex("/v1-0123456789ab/" + EVENTS, pattern)
        files = permitted({EVENTS: invented_file()}, allowed(), approved=json.loads(invented_file())["events"])
        self.assertEqual(files[EVENTS], invented_file())

    def test_only_events_approved_exactly_as_published_get_through(self):
        events = json.loads(invented_file())["events"]
        relabelled = [{**event, "label": "Another name"} if event["id"] == "inv-quota" else event for event in events]
        shown = self.published(approved=relabelled[:-1])
        self.assertEqual([event["id"] for event in shown["events"]],
                         [event["id"] for event in events[:-1] if event["id"] != "inv-quota"])

    def test_a_reason_karim_did_not_approve_keeps_its_event_off_the_site(self):
        events = json.loads(invented_file())["events"]
        without_reasons = [{key: value for key, value in event.items() if key != "reasons"} for event in events]
        shown = self.published(approved=without_reasons)
        self.assertNotIn("inv-strait", [event["id"] for event in shown["events"]])
        self.assertEqual(len(shown["events"]), len(events) - 1)
        # Nor does a sentence taken out by hand pass as already withheld.
        bare = {**json.loads(invented_file()), "events": [{**events[0], "quote": None}]}
        self.assertEqual(self.published(json.dumps(bare).encode())["events"], [])

    def test_a_series_taken_off_takes_its_events_and_eia_s_words_with_it(self):
        shown = self.published(off=("NGHHUUS",))
        self.assertNotIn("inv-gas", [event["id"] for event in shown["events"]])
        self.assertEqual(shown["withheld"], ["EIA"])
        for event in shown["events"]:
            self.assertEqual((event["quote"], event["title"], event["reasons"]), (None, None, []))
            self.assertTrue(event["label"])
        self.assertEqual(problems_in_events(shown), [])

    def test_a_publisher_that_is_no_longer_public_takes_its_events_with_it(self):
        events = json.loads(invented_file())["events"]
        events[0]["publisher"] = PUBLISHERS["ons"]
        raw = json.dumps({**json.loads(invented_file()), "events": events}).encode()
        self.assertEqual(self.published(raw, events)["events"], events)
        self.assertEqual(self.published(raw, events, private="ons")["events"], events[1:])

    def test_a_file_that_fails_its_check_is_not_published(self):
        data = json.loads(invented_file())
        data["events"][0]["importance"] = "critical"
        with redirect_stdout(io.StringIO()):
            self.assertIsNone(self.published(json.dumps(data).encode()))

    def test_the_check_refuses_an_event_shown_before_its_document_or_a_reason_without_its_sentence(self):
        data = json.loads(invented_file())
        early = {**data["events"][0], "available_on": "2025-09-19"}
        bare = {**data["events"][5], "quote": None}
        self.assertTrue(problems_in_events({**data, "events": [early]}))
        self.assertTrue(problems_in_events({**data, "events": [bare]}))
        self.assertTrue(problems_in_events({**data, "events": [data["events"][0]] * 2}))


class InventedEventsTests(unittest.TestCase):
    """The made-up events of the tests can reach no public file."""

    def test_none_is_among_karim_s_answers(self):
        invented = json.loads(invented_file())["events"]
        answered = read_reviewed(REVIEWED)
        known = {event["id"] for event in (*answered["approved"], *answered["declined"])}
        self.assertFalse(known & {event["id"] for event in invented})
        self.assertFalse({event["label"] for event in answered["approved"]} & {event["label"] for event in invented})

    def test_publishing_drops_them_from_any_bundle_against_the_committed_answers(self):
        files = permitted({EVENTS: invented_file()}, allowed())
        self.assertEqual(json.loads(files[EVENTS])["events"], [])

    def test_no_code_that_builds_or_serves_files_reads_them(self):
        readers = [path for folder in ("scripts", "api", "deploy", "web/src")
                   for path in (ROOT / folder).rglob("*") if path.is_file() and path.suffix in (".py", ".ts", ".tsx")
                   and ".test." not in path.name and "invented-events" in path.read_text(encoding="utf-8")]
        self.assertEqual(readers, [])


if __name__ == "__main__":
    unittest.main()
