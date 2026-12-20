"""UK energy department announcements: what the collector takes from GOV.UK's real listing, and how the nightly run
treats them.

The listing and the named items are unedited GOV.UK replies saved on 2026-12-20 (fixtures/collectors/desnz/). The
listing holds every item tagged with the department since January 2025. Items it names that are not saved are made from
a saved one, with the listing's own title and time."""

from contextlib import closing, redirect_stdout
from datetime import date
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from scripts.daily import cli, run as daily
from scripts.deploy import bundle
from scripts.ingestion import cli as ingestion_cli
from scripts.ingestion.collectors import desnz
from scripts.ingestion.common import Collection
from scripts.ingestion.storage import prepare_database
from scripts.rag_assistant.research_agent.utils.objects import Search
from tests import test_daily_run, test_news

SAVED = Path(__file__).parent / "fixtures" / "collectors" / "desnz"
DEPARTMENT = "department-for-energy-security-and-net-zero"
GRID = "/government/news/clean-energy-projects-prioritised-for-grid-connections"
HOSPITALS = "/government/news/great-british-energy-to-cut-bills-for-hospitals-and-schools"
CALIFORNIA = "/government/news/uk-and-california-deepen-ties-on-clean-energy-to-boost-investment"
BUDGET = "/government/news/what-does-the-autumn-budget-mean-for-your-energy-bills"
JACKDAW = "/government/news/jackdaw-gas-field-gets-green-light"
collect_announcements = desnz.collect  # the real collector: the nightly tests' setup puts a fake in its place
LISTED = [result for start in (0, 100, 200)
          for result in json.loads((SAVED / f"listing-{start}.json").read_text())["results"]]


def saved_item(link):
    return json.loads((SAVED / f"{link.rsplit('/', 1)[1]}.json").read_text())


def listed_as(link, time, kind="press_release", title="An item"):
    """The listing's entry for one of the department's own items."""
    return {"title": title, "link": link, "public_timestamp": time, "format": kind,
            "primary_publishing_organisation": [DEPARTMENT]}


class GovUk:
    """GOV.UK's two APIs from the saved replies. Any other address fails, so nothing reaches the network."""

    def __init__(self, listed=LISTED):
        self.listed, self.items, self.requested, self.gone = listed, {}, [], set()
        self.largest_page = None  # a cap GOV.UK puts on a page, whatever count was asked for

    def __call__(self, url):
        self.requested.append(url)
        address = urlsplit(url)
        assert address.netloc == "www.gov.uk", url
        if address.path == "/api/search.json":
            return self.listing(parse_qs(address.query))
        link = address.path.removeprefix("/api/content")
        if link in self.gone:
            raise HTTPError(url, 410, "Gone", None, None)
        return json.dumps(self.items.get(link) or self.item(link)).encode()

    def listing(self, query):
        assert query["filter_organisations"] == [DEPARTMENT], query
        assert query["filter_format"] == ["news_story", "press_release"], query
        start, count = int(query["start"][0]), int(query["count"][0])
        since = query["filter_public_timestamp"][0].removeprefix("from:")
        found = [result for result in self.listed if result["public_timestamp"][:10] >= since]
        if self.largest_page is not None:
            count = min(count, self.largest_page)
        elif self.listed is LISTED and (start, count, since) in {(n, 100, "2024-12-25") for n in (0, 100, 200)}:
            return (SAVED / f"listing-{start}.json").read_bytes()
        return json.dumps({"results": found[start:start + count], "total": len(found), "start": start}).encode()

    def item(self, link):
        if (SAVED / f"{link.rsplit('/', 1)[1]}.json").is_file():
            return saved_item(link)
        result = next(result for result in self.listed if result["link"] == link)
        return {**saved_item(BUDGET), "title": result["title"], "base_path": link, "content_id": f"id-{link}",
                "document_type": result["format"], "first_published_at": result["public_timestamp"],
                "public_updated_at": result["public_timestamp"]}


class CollectorTest(unittest.TestCase):
    def setUp(self):
        self.site = GovUk()
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def collect(self, since, until, *, reconcile_since=None):
        run = Collection(self.db, self.folder, since, until, self.site, reconcile_since=reconcile_since)
        self.printed = io.StringIO()
        with redirect_stdout(self.printed):
            desnz.collect(run)
        return run

    def saved(self):
        return [json.loads(row) for row, in self.db.execute("SELECT document_json FROM snapshots ORDER BY id")]

    def test_the_full_listing_gives_the_departments_own_items_and_nothing_else(self):
        run = self.collect(date(2025, 1, 1), date(2026, 12, 20))
        # Of 261 items, 60 were published by another body, such as the Treasury, and only tagged with the department.
        self.assertEqual((run.processed, run.added, run.files), (201, 201, 0))
        own = {result["link"] for result in LISTED if result["primary_publishing_organisation"] == [DEPARTMENT]}
        self.assertEqual({urlsplit(doc["url"]).path for doc in self.saved()}, own)
        # Three listing pages and one reply for each item it keeps: no attachment, picture or linked page.
        self.assertEqual(len(self.site.requested), 3 + 201)
        self.assertIn("60 not published by the department", self.printed.getvalue())

    def only(self, *links):
        """Let the listing hold these saved items alone, each under the time GOV.UK gives its last change."""
        self.site.listed = [listed_as(link, item["public_updated_at"], item["document_type"], item["title"])
                            for link in links for item in [self.site.items.get(link) or saved_item(link)]]

    def test_an_item_keeps_its_title_summary_text_tables_and_licence_and_no_picture_or_attachment(self):
        item = saved_item(CALIFORNIA)
        item["details"]["body"] = item["details"]["body"].replace(
            'alt=""></div>', 'alt="Signing"></div><figcaption>Image credit: A News Agency</figcaption>')
        self.site.items[CALIFORNIA] = item
        self.only(CALIFORNIA, HOSPITALS, BUDGET)
        self.assertEqual(self.collect(date(2025, 1, 1), date(2026, 12, 20)).files, 0)
        california, hospitals, budget = self.saved()
        self.assertEqual(california["title"], "UK and California deepen ties on clean energy to boost investment")
        self.assertEqual(california["published_on"], "2026-02-16")
        self.assertTrue(california["paragraphs"][0].startswith("Energy Secretary Ed Miliband and California Governor"))
        self.assertTrue(any("export opportunities" in text for text in california["paragraphs"]))
        self.assertEqual(california["metadata"]["document_id"], "desnz:a3cac46d-ef27-4f11-b6b6-38c3a2c67b07")
        self.assertEqual(california["metadata"]["document_type"], "news_story")
        self.assertEqual(california["metadata"]["license_url"],
                         "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/")
        # GOV.UK credits other people's pictures in captions. None is kept, and the hospitals' spreadsheet is only linked.
        self.assertEqual([doc["visuals"] for doc in self.saved()], [[], [], []])
        self.assertNotIn("News Agency", json.dumps(california))
        self.assertTrue(any(link["url"].endswith("gbe-nhs-solar-projects.csv") for link in hospitals["links"]))
        self.assertEqual(len(budget["tables"]), 1)

    def test_an_item_is_dated_by_the_london_day_it_was_first_published(self):
        self.only(GRID)  # first published at 00:00 in London on 15 April 2025, which is 23:00 the day before in UTC
        self.collect(date(2025, 1, 1), date(2026, 12, 20))
        doc, = self.saved()
        self.assertEqual(doc["published_on"], "2025-04-15")
        self.assertEqual(doc["metadata"]["published_at"], "2025-04-14T23:00:00+00:00")
        self.assertEqual(doc["metadata"]["updated_at"], "2025-05-01T08:14:53+00:00")

    def test_an_update_is_a_new_copy_of_the_same_document_under_its_first_date(self):
        start = date(2025, 1, 1)
        before = saved_item(JACKDAW)  # first published on 21 October 2026, with a footnote added on the 23rd
        before["public_updated_at"] = before["first_published_at"]
        before["details"]["body"] = before["details"]["body"].replace("£200bn", "£200 billion")
        self.site.items[JACKDAW] = before
        self.only(JACKDAW)
        self.collect(start, date(2026, 10, 21), reconcile_since=start)
        del self.site.items[JACKDAW]
        self.only(JACKDAW)
        run = self.collect(date(2026, 10, 23), date(2026, 10, 24), reconcile_since=start)
        self.assertEqual((run.processed, run.added), (1, 1))
        first, second = self.saved()
        self.assertEqual(first["metadata"]["document_id"], second["metadata"]["document_id"])
        self.assertEqual((first["published_on"], second["published_on"]), ("2026-10-21", "2026-10-21"))
        self.assertEqual(second["metadata"]["updated_at"], "2026-10-23T16:30:25+00:00")
        # Read again the next night, nothing has changed.
        self.assertEqual(self.collect(date(2026, 10, 23), date(2026, 10, 25), reconcile_since=start).added, 0)

    def test_a_window_asked_for_by_hand_or_before_coverage_starts_takes_no_older_item_changed_since(self):
        self.only(JACKDAW)
        self.assertEqual(self.collect(date(2026, 10, 23), date(2026, 10, 24)).processed, 0)
        self.assertEqual(self.collect(date(2026, 10, 23), date(2026, 10, 24),
                                      reconcile_since=date(2026, 10, 22)).processed, 0)
        # Published after the window ends.
        self.assertEqual(self.collect(date(2026, 10, 1), date(2026, 10, 20)).processed, 0)

    def test_an_item_whose_text_credits_another_copyright_holder_is_left_out_and_named(self):
        # No saved item carries such a notice, so these are made up. Crown copyright is the licence's own case.
        for notice, kept in (("© A News Agency 2026. All rights reserved.", False),
                             ("This text is copyright of A News Agency.", False),
                             ("Reproduced with the permission of A News Agency.", False),
                             ("© Crown copyright 2026", True),
                             ("The bill also covers copyright and AI.", True)):
            with self.subTest(notice):
                item = saved_item(BUDGET)
                item["content_id"] = notice
                item["details"]["body"] += f"<p>{notice}</p>"
                self.site.items[BUDGET] = item
                self.only(BUDGET)
                self.assertEqual(self.collect(date(2025, 1, 1), date(2026, 12, 20)).processed, int(kept))
                self.assertEqual(BUDGET in self.printed.getvalue(), not kept)

    def test_an_item_withdrawn_redirected_or_in_another_language_is_left_out_and_the_rest_is_collected(self):
        self.site.gone = {GRID}
        self.site.items[HOSPITALS] = {"document_type": "redirect", "base_path": HOSPITALS, "locale": "en"}
        self.site.items[CALIFORNIA] = {**saved_item(CALIFORNIA), "locale": "cy"}
        self.site.items[JACKDAW] = {**saved_item(JACKDAW), "withdrawn_notice": {
            "explanation": "<p>Out of date.</p>", "withdrawn_at": "2026-12-01T10:00:00Z"}}
        self.site.listed = [listed_as(link, "2026-12-01T10:00:00Z")
                            for link in (GRID, HOSPITALS, CALIFORNIA, JACKDAW, BUDGET)]
        self.assertEqual(self.collect(date(2025, 1, 1), date(2026, 12, 20)).processed, 1)
        for link in (GRID, HOSPITALS, CALIFORNIA, JACKDAW):
            self.assertIn(link, self.printed.getvalue())

    def test_pages_shorter_than_asked_for_lose_no_item_and_a_listing_that_ends_early_is_an_error(self):
        self.site.largest_page = 40
        self.assertEqual(self.collect(date(2025, 1, 1), date(2026, 12, 20)).processed, 201)
        self.site.largest_page = 0
        with self.assertRaisesRegex(ValueError, "ended at 0 of 261"):
            self.collect(date(2025, 1, 1), date(2026, 12, 20))

    def test_an_entry_that_names_no_publishing_body_is_left_out_and_named(self):
        nameless = listed_as(JACKDAW, "2026-10-23T16:30:25Z")
        del nameless["primary_publishing_organisation"]  # GOV.UK's search leaves out a field that a result lacks
        self.site.listed = [nameless, listed_as(BUDGET, "2025-11-27T17:03:03Z")]
        self.assertEqual(self.collect(date(2025, 1, 1), date(2026, 12, 20)).processed, 1)
        self.assertIn(JACKDAW, self.printed.getvalue())
        self.assertNotIn(f"https://www.gov.uk/api/content{JACKDAW}", self.site.requested)

    def test_a_listing_that_no_longer_keeps_to_what_was_asked_stops_the_collection(self):
        good = listed_as(BUDGET, "2026-12-01T10:00:00Z")
        for change in ({"format": "guidance"}, {"link": "https://example.org/government/news/item"}):
            with self.subTest(change):
                self.site.listed = [good, {**good, **change}]
                with self.assertRaisesRegex(ValueError, "listing"):
                    self.collect(date(2025, 1, 1), date(2026, 12, 20))
                self.assertEqual(self.saved(), [])
        self.site.listed = []  # a quiet night is no error
        self.assertEqual(self.collect(date(2026, 12, 1), date(2026, 12, 20)).processed, 0)


def own(steps, *names):
    """The run, collecting these sources alone."""
    steps.sources = names
    return steps


class NightlyTest(test_daily_run.DailyRunTest):
    """The nightly run with the real collector on saved replies, and fake collectors for every other source. Nights
    are in December 2026. The source is switched on for a night by naming it."""

    night = test_news.NewsTest.night
    news, listed, section = test_news.NewsTest.news, test_news.NewsTest.listed, test_news.NewsTest.section
    status = test_news.NewsTest.status

    def setUp(self):
        super().setUp()
        self.site = GovUk([])
        self.enterContext(patch.object(desnz, "collect", collect_announcements))
        self.enterContext(patch.object(ingestion_cli, "fetch", lambda url: self.site(url)))
        self.enterContext(patch.object(ingestion_cli, "paced", lambda read, seconds: read))
        self.collectors.articles = [test_news.article(date(2026, 12, 12), "1", "Henry Hub prices rose.")]

    def nights_without_it(self, *days):
        ordinary, self.steps = self.steps, lambda *args: own(ordinary(*args), "eia_news", "fed")
        for day in days:
            self.assertEqual(self.night(day)["status"], "succeeded")
        self.steps = ordinary

    def publish(self, link, published, updated=None, body=None):
        """Put an item on GOV.UK, or change it: a saved one with these times."""
        item = {**saved_item(BUDGET), "base_path": link, "content_id": link, "title": link.rsplit("/", 1)[1],
                "document_type": "press_release", "first_published_at": published,
                "public_updated_at": updated or published}
        if body:
            item["details"] = {**item["details"], "body": f"<p>{body}</p>"}
        self.site.items[link] = item
        self.site.listed = [listed_as(link, updated or published, title=item["title"]),
                            *(result for result in self.site.listed if result["link"] != link)]

    def passages(self):
        """Each passage in the served index by publisher: its ID and text."""
        with closing(sqlite3.connect(bundle.served(self.paths.bundle_root).corpus)) as db:
            found = {}
            for key, text, source in db.execute("SELECT id, text, metadata ->> '$.source_id' FROM passages"):
                found.setdefault(source, {})[key] = text
        return found

    def test_the_command_leaves_it_out_until_it_is_named(self):
        archive = self.paths.archive
        for extra, collected in (([], False), (["--sources", "desnz"], True)):
            with patch.dict("os.environ", {"OPENAI_API_KEY": "test", cli.CAP_SETTING: "0.20",
                                           cli.EVENT_STORE_SETTING: str(archive.parent / "events.sqlite3")}), \
                    patch.object(cli, "load_dotenv"), patch.object(cli, "Steps") as steps, \
                    patch.object(cli, "run", return_value={"version": "1", "status": "succeeded", "steps": []}), \
                    redirect_stdout(io.StringIO()):
                cli.main(["--bundle-root", str(self.paths.bundle_root), "--db", str(archive), *extra])
            self.assertEqual("desnz" in steps.call_args.kwargs["sources"], collected)

    def test_nights_without_it_publish_as_before_and_say_it_is_not_collected(self):
        searches = json.loads((Path(daily.__file__).parent / "sanity_searches.json").read_text())
        ordinary, self.steps = self.steps, lambda *args: own(ordinary(*args), "eia_news")
        record = self.night(14, sanity_searches=[s for s in searches if s["publisher"] in ("eia_news", "desnz")])
        self.assertEqual(record["status"], "succeeded")
        found = test_daily_run.step(record, "check")["detail"]["sanity_searches"]
        self.assertEqual((list(found["top_passage"]), found["not_collected"]), (["eia_news"], ["desnz"]))
        self.collectors.articles = [test_news.article(date(2026, 12, 14), "2", "Brent prices fell.")]
        self.assertEqual(self.night(15)["status"], "succeeded")
        self.assertEqual((self.listed(), self.section("news")[0]), ([("Article 2", "2026-12-14", "new")], "updated"))
        self.assertEqual(self.site.requested, [])

    def test_the_first_collection_lists_only_what_was_published_since_the_previous_night(self):
        self.nights_without_it(12, 13)
        self.publish("/government/news/old", "2025-03-01T09:00:00+00:00")
        self.publish("/government/news/changed", "2026-05-01T09:00:00+01:00", "2026-12-13T09:00:00+00:00")
        self.publish("/government/news/fresh", "2026-12-13T09:00:00+00:00")
        record = self.night(14)
        self.assertEqual(record["added"]["desnz"], {"documents": 3, "checked": 3, "files": 0})
        self.assertEqual(self.listed(), [("fresh", "2026-12-13", "new")])
        recent = [item for item in self.listed("recent") if not item[0].startswith("Article")]
        self.assertEqual(recent, [("changed", "2026-05-01", "collected_late"), ("old", "2025-03-01", "collected_late")])
        item, = self.news()["new"]
        self.assertEqual((item["publisher"], item["url"]),
                         ("UK Department for Energy Security and Net Zero", "https://www.gov.uk/government/news/fresh"))

    def test_a_later_change_to_an_old_item_is_a_revision_under_its_first_date_for_one_night(self):
        self.nights_without_it(12)
        self.publish("/government/news/item", "2026-05-01T09:00:00+01:00", body="The scheme opens in June.")
        self.night(13)
        self.assertEqual(self.listed(), [])
        self.publish("/government/news/item", "2026-05-01T09:00:00+01:00", "2026-12-13T15:00:00+00:00",
                     "The scheme opens in July.")
        self.assertEqual(self.night(14)["status"], "succeeded")
        self.assertEqual(self.listed(), [("item", "2026-05-01", "revised")])
        # A new time with the same words, as when a translation is added, is no revision.
        self.publish("/government/news/item", "2026-05-01T09:00:00+01:00", "2026-12-14T15:00:00+00:00",
                     "The scheme opens in July.")
        self.night(15)
        self.assertEqual(self.listed(), [])

    def test_an_item_that_appears_under_a_time_some_days_past_is_still_collected_and_is_not_new(self):
        self.nights_without_it(12)
        self.night(13)
        self.publish("/government/news/backdated", "2026-12-09T00:00:00+00:00")
        self.assertEqual(self.night(14)["added"]["desnz"]["documents"], 1)
        self.assertEqual(self.listed(), [])
        self.assertIn(("backdated", "2026-12-09", "collected_late"), self.listed("recent"))

    def test_a_refusal_leaves_the_other_sources_and_the_last_good_items_and_the_next_night_catches_up(self):
        self.nights_without_it(12)
        self.publish("/government/news/first", "2026-12-12T09:00:00+00:00")
        self.night(13)
        before, through = self.passages()["desnz"], self.checkpoint("desnz")
        self.publish("/government/news/second", "2026-12-13T09:00:00+00:00")
        self.collectors.articles = [test_news.article(date(2026, 12, 13), "2", "Brent prices fell.")]
        working, self.site = self.site, lambda url: (_ for _ in ()).throw(HTTPError(url, 403, "Forbidden", None, None))
        record = self.night(14)
        self.assertEqual(record["status"], "partial")
        self.assertIn("403", record["added"]["desnz"]["error"])
        self.assertEqual(record["added"]["eia_news"]["documents"], 1)
        self.assertEqual((self.passages()["desnz"], self.checkpoint("desnz")), (before, through))
        self.assertEqual(self.listed(), [("Article 2", "2026-12-13", "new")])
        self.assertIn(("first", "2026-12-12", "new"), self.listed("recent"))
        self.site = working
        self.night(15)
        self.assertEqual(self.listed(), [("second", "2026-12-13", "new")])

    def test_without_its_credit_line_the_licence_gate_refuses_it_before_any_request(self):
        registry = json.loads(daily.REGISTRY.read_text())
        next(entry for entry in registry["sources"] if entry["id"] == "desnz").pop("credit")
        path = self.paths.archive.parent / "sources.json"
        path.write_text(json.dumps(registry))
        record = self.night(14, registry=path)
        self.assertIn("LicenceError", record["added"]["desnz"]["error"])
        self.assertEqual(self.site.requested, [])

    def test_the_growth_limits_and_the_spend_cap_hold_for_it(self):
        self.nights_without_it(12)
        for number in range(3):
            self.publish(f"/government/news/item-{number}", "2026-12-12T09:00:00+00:00")
        served = bundle.status(self.paths.bundle_root)["current"]
        with patch.multiple("scripts.daily.growth", ALERT_PASSAGES=1, PAUSE_PASSAGES=2):
            paused = self.night(13)
        error = test_daily_run.step(paused, "export")["error"]
        self.assertIn("GrowthPaused", error)
        self.assertIn("https://www.gov.uk/government/news/item-", error)
        self.assertEqual(test_daily_run.step(paused, "embed")["outcome"], "not run")
        capped = self.night(14, spend_cap=0.000001)
        self.assertEqual((capped["status"], test_daily_run.step(capped, "embed")["outcome"]), ("capped", "capped"))
        self.assertEqual(bundle.status(self.paths.bundle_root)["current"], served)

    def test_its_items_can_be_searched_and_cited_and_other_passages_stay_as_they_were(self):
        self.nights_without_it(12)
        before = self.passages()
        self.publish("/government/news/item", "2026-12-12T09:00:00+00:00", body="Offshore wind contracts were signed.")
        self.night(13)
        after = self.passages()
        self.assertEqual(after["eia_news"], before["eia_news"])
        text, = after["desnz"].values()
        self.assertIn("UK Department for Energy Security and Net Zero (DESNZ)", text)
        self.assertIn("published 12 December 2026", text)
        self.assertIn("Offshore wind contracts were signed.", text)
        offered = Search.model_json_schema()["properties"]["source_id"]
        self.assertIn("desnz", json.dumps(offered))
        self.assertIn("UK energy department", offered["description"])
        entry, = (entry for entry in self.api().get("/api/sources").json()["sources"] if entry["id"] == "desnz")
        self.assertEqual(entry["latest_release"], "2026-12-12")
        self.assertIn("Open Government Licence v3.0", entry["credit"])


# Only this file's own tests, not the inherited ones again.
for _name in dir(test_daily_run.DailyRunTest):
    if _name.startswith("test_"):
        setattr(NightlyTest, _name, None)


if __name__ == "__main__":
    unittest.main()
