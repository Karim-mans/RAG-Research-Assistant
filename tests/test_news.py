"""The site's news list (scripts/daily/news.py): what official publishers put out since the previous good night.

The nights are real daily runs with fake collectors (tests/test_daily_run.py), and the list is read where the web
server reads it. Each night starts at 03:30 UTC in December 2026."""

from contextlib import closing
from datetime import date, datetime, UTC
import json
import sqlite3
import unittest
from unittest.mock import patch

from scripts.daily import run as daily
from scripts.deploy.publish import publish
from scripts.ingestion.common import document
from scripts.ingestion.storage import store_article
from scripts.sources import economy_news, news_labels
from scripts.sources.permissions import switch
from scripts.sources.steo import readable_title
from tests import test_daily_run, test_section_status


class NewsTest(test_daily_run.DailyRunTest):
    night = test_section_status.SectionStatusTest.night
    section = test_section_status.SectionStatusTest.section
    status = test_section_status.SectionStatusTest.status

    def news(self):
        forecasts = self.paths.public / "forecasts"
        version = json.loads((forecasts / "current.json").read_text())["version"]
        return json.loads((forecasts / version / "news.json").read_text())

    def listed(self, part="new"):
        return [(item["title"], item["published_on"], item["class"]) for item in self.news()[part]]

    def archived(self, doc, day, hour=12):
        """Save a document as a collection outside the nightly run does (the Mac's, or a backfill)."""
        with closing(sqlite3.connect(self.paths.archive)) as db:
            store_article(db, doc, b"page", retrieved_at=datetime(2026, 12, day, hour, tzinfo=UTC).isoformat())

    def test_an_article_published_since_the_previous_night_is_new_and_a_quiet_night_keeps_it_with_its_date(self):
        self.night(13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        self.night(14)
        self.assertEqual(self.listed(), [("Article 1", "2026-12-13", "new")])
        item, = self.news()["new"]
        self.assertEqual(item, {"source_id": "eia_news", "publisher": "EIA · Today in Energy",
                                "title": "Article 1", "url": "https://www.eia.gov/todayinenergy/detail.php?id=1",
                                "published_on": "2026-12-13", "class": "new", "collected_on": "2026-12-14"})
        self.night(15)
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.listed("recent"), [("Article 1", "2026-12-13", "new")])

    def test_an_old_article_collected_today_is_not_news_and_keeps_its_own_date(self):
        self.night(13)
        self.archived(article(date(2026, 11, 2), "old", "Storage rose in October."), 13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        self.night(14)
        self.assertEqual(self.listed(), [("Article 1", "2026-12-13", "new")])
        self.assertEqual(self.listed("recent"), [("Article old", "2026-11-02", "collected_late")])

    def test_a_day_is_compared_with_the_day_of_the_previous_night(self):
        self.night(13)
        for day in (12, 13):
            self.archived(article(date(2026, 12, day), str(day), "Prices rose."), 13)
        self.night(14)
        self.assertEqual(self.listed(), [("Article 13", "2026-12-13", "new")])
        self.assertEqual(self.listed("recent"), [("Article 12", "2026-12-12", "collected_late")])

    def test_what_a_failed_night_collected_is_news_on_the_next_good_one_and_not_again_after_it(self):
        self.night(13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        with patch.object(daily, "check_index", side_effect=OSError("no disk space")):
            self.assertEqual(self.night(14)["status"], "failed")
        self.collectors.articles = [article(date(2026, 12, 14), "2", "Brent prices fell.")]
        self.night(15)
        self.assertEqual(self.listed(), [("Article 2", "2026-12-14", "new"), ("Article 1", "2026-12-13", "new")])
        self.night(16)
        self.assertEqual(self.listed(), [])

    def test_a_backfill_is_not_news_on_the_first_night_or_a_later_one(self):
        for day in range(1, 13):
            self.archived(article(date(2026, 11, day), f"a{day}", "Prices rose."), 12)
        self.night(13)  # with no earlier night there is nothing to be new since
        self.assertEqual(self.listed(), [])
        recent = self.listed("recent")
        self.assertEqual(len(recent), 10)
        self.assertEqual(recent[0], ("Article a12", "2026-11-12", "collected_late"))
        for day in range(13, 25):
            self.archived(article(date(2026, 11, day), f"b{day}", "Prices fell."), 13)
        self.night(14)
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.listed("recent")[0], ("Article b24", "2026-11-24", "collected_late"))

    def test_a_changed_text_is_a_revision_with_its_own_date_and_a_changed_link_is_not(self):
        first = article(date(2026, 11, 2), "1", "Storage rose by 10 Bcf.")
        other = article(date(2026, 11, 3), "2", "Brent prices fell.")
        self.archived(first, 12)
        self.archived(other, 12)
        self.night(13)
        self.archived({**first, "paragraphs": ["Storage rose by 12 Bcf."]}, 13)
        self.archived({**other, "links": [{"label": "More", "url": "https://www.eia.gov/more"}]}, 13)
        self.night(14)
        self.assertEqual(self.listed(), [("Article 1", "2026-11-02", "revised")])
        self.assertEqual(self.news()["new"][0]["collected_on"], "2026-12-13")
        self.night(15)
        self.assertEqual(self.listed(), [])
        self.assertIn(("Article 1", "2026-11-02", "revised"), self.listed("recent"))

    def test_a_text_changed_before_anyone_was_shown_the_document_is_no_revision(self):
        self.night(13)
        for day, slug in ((date(2026, 12, 13), "fresh"), (date(2026, 11, 2), "old")):
            self.archived(article(day, slug, "First text."), 13, hour=8)
            self.archived(article(day, slug, "Second text."), 13, hour=9)
        self.night(14)
        self.assertEqual(self.listed(), [("Article fresh", "2026-12-13", "new")])
        self.assertEqual(self.listed("recent"), [("Article old", "2026-11-02", "collected_late")])

    def test_a_source_that_could_not_be_read_keeps_its_own_point(self):
        self.night(13)
        self.collectors.fail = "eia_news"
        self.assertEqual(self.night(14)["status"], "partial")
        self.assertEqual(self.section("news")[0], "partly_checked")
        self.collectors.fail = None
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        # The Federal Reserve was read on the 14th, so a statement of the 13th was already out by then.
        self.archived(dated("fed", "statement", date(2026, 12, 13)), 14)
        self.night(15)
        self.assertEqual(self.listed(), [("Article 1", "2026-12-13", "new")])
        self.assertEqual(self.listed("recent"), [("statement", "2026-12-13", "collected_late")])

    def test_what_another_collection_adds_while_its_source_stays_unreadable_is_news_for_one_night(self):
        self.night(13)
        self.collectors.fail = "eia_steo"
        self.archived(dated("eia_steo", "dec26.pdf", date(2026, 12, 13)), 13)
        self.night(14)
        self.assertEqual(self.listed(), [("Short-Term Energy Outlook, December 2026", "2026-12-13", "new")])
        self.night(15)
        self.assertEqual(self.listed(), [])

    def test_a_document_with_no_date_of_its_publishers_is_not_listed(self):
        self.night(13)
        undated = dated("ons", "L55O", date(2026, 12, 13))
        undated["published_on"] = None
        self.archived(undated, 13)
        # The Bank's database gives no date: the collector writes the day it found the values.
        self.archived(dated("boe_database", "Bank Rate", date(2026, 12, 13)), 13)
        self.assertEqual(self.night(14)["status"], "succeeded")
        self.assertEqual((self.news()["new"], self.news()["recent"]), ([], []))
        self.assertEqual(self.section("news")[0], "nothing_new")

    def test_an_undated_ofgem_file_takes_the_date_it_states_and_a_replacement_at_its_address_is_a_revision(self):
        def letter(digest, text):
            return source_file("ofgem", "Summary of changes", digest, None, text)

        self.archived(letter("a", "Date: 27 November 2026\nThe cap falls."), 12)
        self.night(13)
        self.archived(letter("b", "Date: 13 December 2026\nThe cap rises."), 13)
        self.night(14)
        self.assertEqual(self.listed(), [("Summary of changes", "2026-12-13", "revised")])

    def test_an_undated_replacement_keeps_the_date_of_the_copy_before_it(self):
        self.archived(source_file("ofgem", "Cap levels", "a", date(2026, 11, 25), "The cap is 1,700 pounds."), 12)
        self.night(13)
        self.archived(source_file("ofgem", "Cap levels", "b", None, "The cap is 1,720 pounds."), 13)
        self.night(14)
        self.assertEqual(self.listed(), [("Cap levels", "2026-11-25", "revised")])

    def test_a_file_that_could_only_be_prepared_a_night_after_its_download_is_news_then(self):
        self.night(13)
        self.collectors.fail = "eia_steo"
        self.assertEqual(self.night(14)["status"], "partial")  # downloaded at 03:30, not readable yet
        self.collectors.fail = None
        self.archived(source_file("eia_steo", "dec26.pdf", "a", date(2026, 12, 13), "Prices rise."), 14, hour=3)
        self.night(15)
        self.assertEqual(self.listed(), [("Short-Term Energy Outlook, December 2026", "2026-12-13", "new")])
        self.night(16)
        self.assertEqual(self.listed(), [])

    def test_a_file_downloaded_on_a_failed_night_is_news_when_read_even_after_a_night_that_left_its_source_out(self):
        self.night(13)
        self.collectors.fail = "eia_steo"
        self.assertEqual(self.night(14)["status"], "partial")  # downloaded at 03:30, not readable yet
        self.collectors.fail = None
        ordinary = self.steps
        self.steps = lambda *args, **options: without(ordinary(*args, **options), "eia_steo")
        self.night(15)  # the source is left out, so its file is still not prepared
        self.steps = ordinary
        self.archived(source_file("eia_steo", "dec26.pdf", "a", date(2026, 12, 13), "Prices rise."), 14, hour=3)
        self.night(16)
        self.assertEqual(self.listed(), [("Short-Term Energy Outlook, December 2026", "2026-12-13", "new")])
        self.night(17)
        self.assertEqual(self.listed(), [])

    def test_a_backfill_of_a_source_that_later_nights_left_out_is_not_news(self):
        self.night(9)
        ordinary = self.steps
        self.steps = lambda *args, **options: without(ordinary(*args, **options), "bls")
        self.night(12)
        self.archived(dated("bls", "CPI", date(2026, 12, 10)), 12)
        self.night(13)
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.listed("recent"), [("CPI", "2026-12-10", "collected_late")])

    def test_a_night_for_another_source_alone_does_not_move_the_point_of_one_that_failed(self):
        self.night(12)
        self.collectors.fail = "eia_news"
        self.night(13)
        ordinary = self.steps
        self.steps = lambda *args, **options: without(ordinary(*args, **options), "eia_news")
        self.night(14)
        self.steps, self.collectors.fail = ordinary, None
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices rose.")]
        self.night(15)
        self.assertEqual(self.listed(), [("Article 1", "2026-12-12", "new")])

    def test_only_publishers_allowed_in_the_public_index_and_no_superseded_ons_edition_appear(self):
        self.night(13)
        self.archived(dated("boe", "Minutes", date(2026, 12, 13)), 13)
        corrected = dated("ons", "Bulletin before its correction", date(2026, 12, 13))
        corrected["url"] += "/previous/v1"
        self.archived(corrected, 13)
        self.archived(dated("fed", "Statement", date(2026, 12, 13)), 13)
        self.night(14)
        self.assertEqual(self.listed(), [("Statement", "2026-12-13", "new")])
        self.assertEqual(self.listed("recent"), [])

    def test_an_independent_outlet_in_the_public_index_is_no_official_publisher(self):
        self.night(13)
        self.archived(dated("clew", "Outlet story", date(2026, 12, 13)), 13)
        self.archived(dated("clew", "Older outlet story", date(2026, 11, 2)), 13)
        self.night(14)
        self.assertEqual((self.news()["new"], self.news()["recent"]), ([], []))
        forecasts = self.paths.public / "forecasts"
        version = json.loads((forecasts / "current.json").read_text())["version"]
        documents = json.loads((forecasts / version / "documents.json").read_text())
        self.assertEqual([(group["id"], len(group["documents"])) for group in documents["publishers"]], [("clew", 2)])

    def test_a_list_that_cannot_be_built_keeps_the_served_one_and_the_next_night_takes_over_its_news(self):
        self.night(12)
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices rose.")]
        self.night(13)
        before = self.news()
        self.collectors.articles = [article(date(2026, 12, 13), "2", "Brent prices fell.")]
        with patch("scripts.daily.news.open_catalog", side_effect=OSError("damaged")):
            record = self.night(14)
        self.assertEqual((record["status"], record["steps"][-1]["outcome"]), ("partial", "ok"))
        self.assertIn("news list was not rebuilt", test_daily_run.step(record, "forecasts")["error"])
        self.assertEqual(self.news(), before)
        self.assertEqual(self.section("news")[0], "failed")
        self.assertEqual(self.section("new_documents")[0], "updated")
        self.night(15)
        self.assertEqual(self.listed(), [("Article 2", "2026-12-13", "new")])

    def test_a_night_with_a_series_off_publishes_no_item_by_eia_and_compares_with_the_whole_list(self):
        bundled = self.paths.bundle_root / "current" / "forecasts" / "news.json"
        self.night(13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        self.night(14)
        switch(self.paths.bundle_root, ["RNGWHHD"], off=True)
        self.collectors.articles = [article(date(2026, 12, 14), "2", "Brent prices fell.")]
        self.night(15)
        self.assertEqual((self.news()["new"], self.news()["recent"], self.news()["withheld"]), ([], [], ["EIA"]))
        whole = json.loads(bundled.read_text())
        self.assertEqual([[item["title"] for item in whole[part]] for part in ("new", "recent")], [["Article 2"], ["Article 1"]])
        self.assertNotIn("withheld", whole)
        self.assertEqual(self.section("news"), ("updated", "2026-12-15T03:30:00Z", "2026-12-15T03:30:00Z"))
        # A quiet night compares with the list as it was built, so what the filter took out is no change.
        self.night(16)
        self.assertEqual(self.section("news"), ("nothing_new", "2026-12-16T03:30:00Z", "2026-12-15T03:30:00Z"))
        self.assertEqual(self.section("new_documents"), ("nothing_new", "2026-12-16T03:30:00Z", "2026-12-15T03:30:00Z"))
        # Nor is one whose list could not be built: it keeps the whole one, not the one visitors were given.
        with patch("scripts.daily.news.open_catalog", side_effect=OSError("damaged")):
            self.night(17)
        self.assertEqual(len(json.loads(bundled.read_text())["recent"]), 2)
        switch(self.paths.bundle_root, ["RNGWHHD"], off=False)
        publish(self.paths.bundle_root, self.paths.public)
        self.assertEqual(self.listed("recent"), [("Article 2", "2026-12-14", "new"), ("Article 1", "2026-12-13", "new")])

    def test_the_labels_are_off_so_the_file_is_as_it_was_before_there_were_any(self):
        self.assertIs(news_labels.SHOW_LABELS, False)
        self.archived(article(date(2026, 11, 2), "1", "Henry Hub prices rose."), 12)
        self.night(13)
        self.assertEqual(set(self.news()), {"format", "built_at", "new", "recent"})
        self.assertEqual(set(self.news()["recent"][0]),
                         {"source_id", "publisher", "title", "url", "published_on", "class", "collected_on"})

    @patch.object(news_labels, "SHOW_LABELS", True)
    def test_with_the_labels_on_each_item_has_its_topics_and_region(self):
        self.night(13)
        self.archived(dated("fed", "Statement", date(2026, 12, 13)), 13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Brazil burned more natural gas for electricity.")]
        self.night(14)
        self.assertIs(self.news()["labels"], True)
        self.assertEqual([(item["title"], item["topics"], item["region"]) for item in self.news()["new"]],
                         [("Article 1", ["gas", "electricity"], "global"), ("Statement", [], "us")])

    @patch.object(news_labels, "SHOW_LABELS", True)
    def test_with_the_labels_on_the_recent_items_hold_the_newest_of_all_and_of_each_topic(self):
        for day in range(1, 13):
            self.archived(article(date(2026, 11, day), f"g{day}", "Natural gas prices rose."), 12)
        for day in range(1, 12):
            self.archived(article(date(2026, 10, day), f"o{day}", "Crude oil prices rose."), 12)
        self.archived(article(date(2026, 1, 5), "wind", "Wind output rose."), 12)
        self.night(13)
        titles = [title for title, _, _ in self.listed("recent")]
        self.assertEqual(titles, [f"Article g{day}" for day in range(12, 2, -1)]
                         + [f"Article o{day}" for day in range(11, 1, -1)] + ["Article wind"])

    @patch.object(news_labels, "SHOW_LABELS", True)
    def test_the_off_switch_hides_eias_items_from_a_labelled_list_too(self):
        self.archived(article(date(2026, 11, 2), "1", "Natural gas prices rose."), 12)
        self.archived(dated("fed", "Statement", date(2026, 11, 3)), 12)
        self.night(13)
        switch(self.paths.bundle_root, ["RNGWHHD"], off=True)
        self.night(14)
        self.assertEqual(self.listed("recent"), [("Statement", "2026-11-03", "collected_late")])
        self.assertEqual((self.news()["withheld"], self.news()["labels"]), (["EIA"], True))

    @patch.object(news_labels, "SHOW_LABELS", True)
    def test_what_is_left_without_eias_items_is_still_the_newest_of_all_and_of_each_topic(self):
        for day in range(1, 13):
            self.archived(article(date(2026, 11, day), f"g{day}", "Natural gas prices rose."), 12)
        for source, title, day in (("fed", "Statement", date(2026, 10, 30)), ("ofgem", "Gas rules", date(2026, 10, 1)),
                                   ("ofgem", "Gas licence", date(2026, 9, 1))):
            self.archived(dated(source, title, day), 12)
        self.night(13)
        switch(self.paths.bundle_root, ["RNGWHHD"], off=True)
        self.night(14)
        self.assertEqual([title for title, _, _ in self.listed("recent")], ["Statement", "Gas rules", "Gas licence"])

    def test_with_economy_topics_on_each_item_has_them_and_a_quiet_night_keeps_the_newest_of_each(self):
        self.night(13)
        self.archived(dated("ons", "Consumer price inflation, UK: November 2026", date(2026, 12, 12)), 13)
        self.archived(dated("fed", "FOMC policy statement — 2026-12-09", date(2026, 12, 9)), 13)
        self.archived(dated("boe", "Monetary Policy Summary and minutes - December 2026", date(2026, 12, 13)), 13)
        self.archived(dated("ofgem", "Energy price cap will rise by 0.2% from January", date(2026, 12, 13)), 13)
        for n in range(12):  # newer items on other subjects, more than a quiet night shows
            self.archived(dated("ofgem", f"Price cap note {n}", date(2026, 12, 13)), 13)
        with patch.object(economy_news, "SHOW_ECONOMY_TOPICS", True):
            self.night(14)
            self.night(15)
        news = self.news()
        self.assertIs(news["economy_topics"], True)
        topics = {item["title"]: item["economy_topics"] for item in news["recent"]}
        # The ten newest are price cap items of the 13th; the older bulletin and statement are kept for their topics.
        # The Bank's minutes are never listed: its text is not in the public index.
        self.assertEqual(len(news["recent"]), 12)
        self.assertEqual(topics["Consumer price inflation, UK: November 2026"], ["inflation"])
        self.assertEqual(topics["FOMC policy statement — 2026-12-09"], ["interest_rates"])
        self.assertNotIn("Monetary Policy Summary and minutes - December 2026", topics)
        self.assertTrue(all(found == [] for title, found in topics.items() if "rice cap" in title))

    def test_without_economy_topics_the_list_is_as_before(self):
        self.night(13)
        self.archived(dated("ons", "Consumer price inflation, UK: November 2026", date(2026, 12, 13)), 13)
        self.night(14)
        self.assertNotIn("economy_topics", self.news())
        self.assertNotIn("economy_topics", self.news()["new"][0])

    @patch.object(news_labels, "SHOW_LABELS", True)
    @patch.object(economy_news, "SHOW_ECONOMY_TOPICS", True)
    def test_with_both_kinds_of_topic_on_each_item_has_both_and_a_quiet_night_keeps_the_newest_of_each(self):
        self.night(13)
        self.archived(dated("ons", "Consumer price inflation, UK: November 2026", date(2026, 12, 1)), 13)
        for n in range(12):  # newer gas articles, more than a quiet night shows
            self.archived(article(date(2026, 12, 12), f"g{n}", "Natural gas prices rose."), 13)
        self.night(14)
        self.night(15)
        news = self.news()
        self.assertEqual((news["labels"], news["economy_topics"]), (True, True))
        found = {item["title"]: (item["topics"], item["economy_topics"]) for item in news["recent"]}
        self.assertEqual(found["Consumer price inflation, UK: November 2026"][1], ["inflation"])
        self.assertEqual(found["Article g0"], (["gas"], []))

    def test_the_section_is_dated_by_its_last_news(self):
        self.night(13)
        self.assertEqual(self.section("news"), ("nothing_new", "2026-12-13T03:30:00Z", None))
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        self.night(14)
        self.night(15)
        self.assertEqual(self.section("news"), ("nothing_new", "2026-12-15T03:30:00Z", "2026-12-14T03:30:00Z"))


def article(day, slug, text):
    """An EIA article under its own number, as the real collector saves it."""
    doc = test_daily_run.article(day, slug, text)
    doc["metadata"]["document_id"] = f"eia_news:{slug}"
    return doc


def dated(source, title, day):
    doc = document(source, f"https://example.org/{source}/{title.replace(' ', '-')}", title, day, "release")
    doc["paragraphs"] = ["Henry Hub prices and interest rates."]
    return doc


def source_file(source, title, digest, day, text):
    """One downloaded revision of a file: each has a document ID of its own."""
    doc = dated(source, title, day or date(2026, 12, 1))
    doc.update(published_on=day and day.isoformat(), paragraphs=[text])
    doc["metadata"].update(document_type="source_file", document_id=f"file:{source}:{doc['url']}:{digest}")
    return doc


def without(steps, source):
    steps.sources = tuple(name for name in steps.sources if name != source)
    return steps


class SteoTitleTest(unittest.TestCase):
    def test_a_file_name_becomes_its_edition_and_other_titles_stay(self):
        for title, shown in {
            "nov26.pdf": "Short-Term Energy Outlook, November 2026",
            "nov26_base.xlsx": "Short-Term Energy Outlook, November 2026 (data tables)",
            "notice_data_12_18_2025.php": "Short-Term Energy Outlook, data notice of 18 December 2025",
            "other.pdf": "other.pdf",
        }.items():
            self.assertEqual(readable_title("eia_steo", title), shown)
        self.assertEqual(readable_title("ons", "nov26.pdf"), "nov26.pdf")

# Only this file's own tests, not the inherited ones again.
for _name in dir(test_daily_run.DailyRunTest):
    if _name.startswith("test_"):
        setattr(NewsTest, _name, None)
