"""The strip of other outlets' headlines: read by the nightly run, kept in a file of its own and published beside the
pages' other files. Two feeds are the outlets' own as read on 2026-12-20, cut down to title, link and time; EIA's is
invented (tests/fixtures/headlines). The nightly run is the real one with fake collectors (tests/test_daily_run.py)."""

from contextlib import redirect_stderr
from datetime import UTC, date, datetime
from email.message import Message
import io
import json
from pathlib import Path
import re
import threading
import unittest
from unittest.mock import patch
from urllib.request import HTTPSHandler
from urllib.response import addinfourl

from scripts.daily import report
from scripts.headlines import feeds, strip
from scripts.indexing import chroma_store
from tests import test_daily_run, test_series_switch
from tests.test_daily_run import article, step

ROOT = Path(__file__).resolve().parents[1]
FEEDS = {path.stem: path.read_bytes() for path in (Path(__file__).parent / "fixtures" / "headlines").glob("*.xml")}
FIRST_NIGHT, SECOND_NIGHT = "2026-12-20T03:31:00Z", "2026-12-21T03:31:00Z"


class HeadlineNights(test_daily_run.DailyRunTest):
    """Nights whose feeds are these files; an outlet set to an error refuses the reader."""

    def setUp(self):
        super().setUp()
        self.feeds = dict(FEEDS)
        self.asked = []

    def read_feed(self, url):
        outlet = next(o.id for o in strip.outlets().values() if o.feed == url)
        self.asked.append(outlet)
        if isinstance(self.feeds[outlet], Exception):
            raise self.feeds[outlet]
        return self.feeds[outlet]

    def switch(self, *outlets, on=True):
        self.paths.bundle_root.mkdir(exist_ok=True)
        strip.switch(self.paths.bundle_root, outlets, on=on, now=FIRST_NIGHT)

    def night(self, at=FIRST_NIGHT, **options):
        with patch("scripts.daily.run.timestamp", lambda: at):
            return self.run_daily(date(2026, 12, 20), read_feed=self.read_feed, **options)

    def published(self):
        """What a visitor's page reads, by outlet."""
        data = json.loads((self.paths.public / "headlines.json").read_text())
        return {outlet["id"]: outlet for outlet in data["outlets"]}

    def test_a_night_publishes_title_outlet_time_and_link_and_nothing_else_of_an_article(self):
        self.switch("carbon", "desnz", "eia_news")
        record = self.night()
        self.assertEqual(step(record, "headlines")["outcome"], "ok")
        found = self.published()
        self.assertEqual({id_: outlet["outlet"] for id_, outlet in found.items()},
                         {"carbon": "Carbon Brief", "eia_news": "EIA", "desnz": "GOV.UK"})
        self.assertEqual({outlet["refreshed_at"] for outlet in found.values()}, {FIRST_NIGHT})
        self.assertEqual(found["carbon"]["headlines"][0], {
            "title": "What the Democratic Republic of the Congo’s 2035 climate pledge means for forests",
            "url": "https://www.carbonbrief.org/what-the-democratic-republic-of-the-congos-2035-climate-pledge-means-for-forests",
            "at": "2026-12-18T12:10:52Z"})
        # GOV.UK's feed gives the time of the last change. What counts is the folder of the link, not the kind in the
        # title: guidance published under /government/publications/ is a headline, pages under /guidance/ or
        # /government/statistics/ are not.
        self.assertEqual([h["title"] for h in found["desnz"]["headlines"]], [
            "Energy reforms to restore public control to bring down bills",
            "Correspondence: Open letter on Connections Reform Gate 2 Phase 2 reset",
            "Guidance: Carbon Capture, Usage, and Storage decommissioning fund guidance"])
        self.assertEqual([found[id_]["time"] for id_ in ("carbon", "desnz")], ["published", "updated"])
        # An entry without a working link or a full date is left out.
        self.assertEqual([(h["title"], h["at"]) for h in found["eia_news"]["headlines"]], [
            ("Invented: US gas storage ended the week above average", "2026-12-18T14:00:00Z"),
            ("Invented: solar made up most new capacity", "2026-12-15T14:00:00Z")])

    def test_with_no_outlet_switched_on_nobody_is_asked(self):
        record = self.night()
        self.assertEqual(step(record, "headlines")["detail"], {"skipped": "no outlet is switched on"})
        self.assertEqual(self.asked, [])
        self.assertEqual(self.published(), {})
        # A decision that cannot be read may have switched any outlet off.
        self.switch("carbon")
        (self.paths.bundle_root / strip.DECISIONS).write_text("{")
        self.night()
        self.assertEqual(self.asked, [])

    def test_a_feed_that_fails_leaves_the_others_the_night_and_its_own_last_headlines(self):
        self.switch("carbon", "desnz", "eia_news")
        self.night()
        before = self.published()
        self.feeds.update(carbon=OSError("timed out"), eia_news=b"<html><p>Access denied</html>")
        record = self.night(SECOND_NIGHT)
        self.assertEqual((record["status"], step(record, "headlines")["outcome"]), ("succeeded", "ok"))
        after = self.published()
        self.assertEqual((after["carbon"], after["eia_news"]), (before["carbon"], before["eia_news"]))
        self.assertEqual(after["desnz"]["refreshed_at"], SECOND_NIGHT)
        subject, body = report.alert(record)
        self.assertIn("succeeded with a notice", subject)
        self.assertIn("carbon (OSError: timed out)", body)
        self.assertIn("eia_news (FeedError: it is not well-formed XML", body)

    def test_what_a_feed_wrote_fills_no_email(self):
        self.switch("carbon")
        self.feeds["carbon"] = b"<" + b"a" * 40_000 + b"></b>"
        self.assertLess(len(step(self.night(), "headlines")["detail"]["notice"]), 500)

    def test_a_strip_that_cannot_be_written_does_not_stop_the_night(self):
        self.switch("carbon")
        with patch("scripts.headlines.strip.save", side_effect=OSError("disk full")):
            record = self.night()
        self.assertEqual(record["status"], "succeeded")
        self.assertIn("disk full", step(record, "headlines")["detail"]["notice"])

    def test_a_night_that_fails_later_has_refreshed_the_headlines(self):
        self.switch("carbon")
        with patch("scripts.daily.run.export_corpus", side_effect=OSError("disk full")):
            self.assertEqual(self.night()["status"], "failed")
        self.assertEqual(self.published()["carbon"]["refreshed_at"], FIRST_NIGHT)

    def test_headlines_reach_neither_the_archive_nor_an_index_nor_a_model(self):
        self.switch("carbon", "desnz", "eia_news")
        self.collectors.articles = [article(date(2026, 12, 12), "1", "Henry Hub prices rose.")]
        sent = []

        class Listening(test_daily_run.FixedVectors):
            def __call__(self, input):
                sent.extend(input)
                return super().__call__(input)

        client = test_daily_run.summary_client(test_daily_run.SUMMARY_USAGE)
        answer = client.responses.create
        client.responses.create = lambda **kwargs: (sent.append(repr(kwargs)), answer(**kwargs))[1]
        self.assertEqual(self.night(embedder=Listening(), summary_client=client)["status"], "succeeded")
        titles = [h["title"] for outlet in self.published().values() for h in outlet["headlines"]]
        self.assertEqual(len(titles), 8)
        self.assertTrue(any("Henry Hub prices rose." in text for text in sent))  # the check would see one
        root = self.paths.bundle_root.parent
        # Chroma leaves this process's memory, titles included, in the unused space of the private vector files. The
        # published copy has it blanked (scripts/deploy/bundle.py), so that one is read as it is.
        for header in (root / "data" / "chroma").glob("*/header.bin"):
            chroma_store.zero_unused(header.parent)
        holding = set()
        for path in root.rglob("*"):
            if path.is_file() and any(title.encode() in path.read_bytes() for title in titles):
                holding.add(str(path.relative_to(root)))
        self.assertEqual(holding, {"served/headlines.json", "public/headlines.json"})
        self.assertEqual([text for text in sent if any(title in text for title in titles)], [])

    def test_only_the_nightly_run_and_the_publish_step_use_the_headlines(self):
        # No module that builds an index, searches or answers mentions them, so none can hand one to a model.
        # The Sources page's list (api/sources.py) asks only which outlets are shown, and gets no headline. The public
        # folder's check (scripts/deploy/audit.py) reads which outlets are switched on, to fail headlines still public.
        users = {str(path.relative_to(ROOT)) for folder in ("scripts", "api", "evals") for path in (ROOT / folder).rglob("*.py")
                 if re.search(r"scripts\.headlines|from scripts import .*headlines|headlines\.json", path.read_text())}
        self.assertLessEqual({each for each in users if not each.startswith("scripts/headlines/")},
                             {"scripts/daily/run.py", "scripts/deploy/publish.py", "scripts/deploy/cli.py", "api/sources.py",
                              "scripts/deploy/audit.py"})


class SwitchTests(test_series_switch.SeriesCase):
    """The owner's command, over published bundles and a strip read earlier."""

    def setUp(self):
        super().setUp()
        self.run_command("headlines", "on", "carbon", "desnz", "eia_news")
        found, failed = strip.refresh(FEEDS, FIRST_NIGHT, read=lambda url: FEEDS[
            next(o.id for o in strip.outlets().values() if o.feed == url)])
        self.assertEqual(failed, {})
        strip.save(self.root, found)
        self.run_command("publish")

    def shown(self):
        return [outlet["id"] for outlet in json.loads((self.public / "headlines.json").read_text())["outlets"]]

    def test_an_outlet_leaves_the_strip_at_once_and_stays_off_through_a_switch_a_rollback_and_a_publish(self):
        self.assertEqual(self.shown(), ["eia_news", "desnz", "carbon"])
        pointer = self.pointer()
        self.assertRegex(self.run_command("headlines", "off", "carbon"), r"carbon +off +Carbon Brief")
        self.assertEqual(self.shown(), ["eia_news", "desnz"])
        self.assertEqual(self.pointer(), pointer)  # no page has to start again
        for command in (["switch", "one"], ["rollback"], ["publish"]):
            self.run_command(*command)
            self.assertEqual(self.shown(), ["eia_news", "desnz"])
        self.run_command("headlines", "on", "carbon")
        self.assertEqual(self.shown(), ["eia_news", "desnz", "carbon"])

    def test_headlines_are_withheld_while_a_series_may_not_be_quoted(self):
        # A headline can state the price in words no rule would catch, like the report text that is withheld then.
        self.run_command("series", "off", "RNGWHHD")
        self.assertEqual(self.shown(), [])
        self.run_command("headlines", "on", "carbon")
        self.assertEqual(self.shown(), [])
        self.run_command("series", "on", "RNGWHHD")
        self.assertEqual(self.shown(), ["eia_news", "desnz", "carbon"])

    def test_an_outlet_that_is_not_in_the_registry_is_refused(self):
        with redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit):
            self.run_command("headlines", "off", "carbonbrief")
        self.assertIn("The outlets are eia_news, desnz, carbon.", said.getvalue())

    def test_switching_off_takes_the_strip_down_when_it_cannot_be_written(self):
        with patch("scripts.headlines.strip.publish", side_effect=OSError("disk full")), \
                redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit):
            self.run_command("headlines", "off", "carbon")
        self.assertIn("Run this again", said.getvalue())
        self.assertFalse((self.public / "headlines.json").exists())
        self.run_command("publish")
        self.assertEqual(self.shown(), ["eia_news", "desnz"])

    def test_a_series_whose_files_cannot_be_replaced_takes_the_headlines_down_too(self):
        with patch("scripts.deploy.publish._write", side_effect=OSError("disk full")), \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_command("series", "off", "RNGWHHD")
        self.assertFalse((self.public / "headlines.json").exists())


LINK = r"https://(www|interactive)\.example\.org/[!-\[\]-~]+"
NOW = datetime(2026, 12, 20, 3, 31, tzinfo=UTC)


def rss(*entries):
    """A feed of (title, link, date), each put in as it is."""
    items = "".join(f"<item><title>{t}</title><link>{u}</link><pubDate>{d}</pubDate></item>" for t, u, d in entries)
    return f"<rss><channel>{items}</channel></rss>".encode()


class HostileFeedTests(unittest.TestCase):
    GOOD = ("Good", "https://www.example.org/a", "Fri, 18 Dec 2026 09:00:00 +0000")

    def shown(self, *entries):
        return [(h.title, h.url) for h in feeds.headlines(rss(self.GOOD, *entries), LINK, NOW)]

    def test_a_link_that_does_not_open_the_outlets_own_site_is_left_out(self):
        for link in ("http://www.example.org/b", "javascript:alert(1)", "https://evil.test/b", "//www.example.org/b",
                     "https://www.example.org.evil.test/b", "https://www.example.org@evil.test/b",
                     "https://evil.test\\@www.example.org/b", "https://www.example.org:8443/b", "https://wwwxexample.org/b",
                     "https://www.example.org/b\nhttps://evil.test/", "https://www.example.org/" + "b" * 500, "", "/b"):
            with self.subTest(link=link):
                self.assertEqual(self.shown(("Bad", link, "Sat, 19 Dec 2026 09:00:00 +0000")), [self.GOOD[:2]])

    def test_an_entry_without_a_usable_time_or_title_is_left_out(self):
        link, day = "https://www.example.org/b", "Sat, 19 Dec 2026 09:00:00 +0000"
        for title, when in (("Bad", "Sat, 19 Dec 2027 09:00:00 +0000"), ("Bad", "yesterday"), ("Bad", ""),
                            ("Bad", "2026-12-19T09:00:00"), ("", day), ("&#x200b;", day), ("long " * 100, day)):
            with self.subTest(title=title, when=when):
                self.assertEqual(self.shown((title, link, when)), [self.GOOD[:2]])

    def test_a_title_is_one_line_of_visible_text(self):
        title = "<![CDATA[Gas &#038; oil\n\u202e up\u200b <b>today</b>]]>"
        self.assertEqual(self.shown((title, "https://www.example.org/b", "Sat, 19 Dec 2026 09:00:00 +0000"))[0][0],
                         "Gas & oil up <b>today</b>")  # the page writes it as text, never as markup

    def test_a_document_type_is_refused_before_its_entities_are_used(self):
        for declared in ('<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">', '<!ENTITY b SYSTEM "file:///etc/passwd">'):
            raw = f"<!DOCTYPE rss [{declared}]>".encode() + rss(("&b;", *self.GOOD[1:]))
            for encoded in (raw, '<?xml version="1.0" encoding="UTF-16"?>'.encode("utf-16") + raw.decode().encode("utf-16-le")):
                with self.assertRaisesRegex(feeds.FeedError, "document type"):
                    feeds.headlines(encoded, LINK, NOW)

    def test_a_page_that_is_no_feed_or_has_no_headline_says_so(self):
        for raw, reason in ((b"", "well-formed"), (b"<html/>", "none of its 0 entries"),
                            (rss(("Bad", "https://evil.test/", self.GOOD[2])), "none of its 1 entries")):
            with self.assertRaisesRegex(feeds.FeedError, reason):
                feeds.headlines(raw, LINK, NOW)


class Answers(HTTPSHandler):
    """Stands in for the network: (status, headers, body) by address, and the requests it was sent."""

    def __init__(self, answers):
        super().__init__()
        self.answers, self.sent = answers, []

    def https_open(self, request):
        self.sent.append(request)
        status, headers, body = self.answers[request.full_url]
        message = Message()
        for name, value in headers.items():
            message[name] = value
        reply = addinfourl(io.BytesIO(body), message, request.full_url, status)
        reply.msg = "said so"
        return reply


class ReadTests(unittest.TestCase):
    FEED = "https://www.example.org/feed/"

    def read(self, **answers):
        self.network = Answers({self.FEED: answers["feed"], "https://www.example.org/feed": (200, {}, b"moved here")})
        return feeds.read(self.FEED, self.network)

    def test_the_reader_names_the_project_and_follows_a_redirect_on_the_outlets_own_host_only(self):
        self.assertEqual(self.read(feed=(301, {"Location": "/feed"}, b"")), b"moved here")
        self.assertEqual({r.get_header("User-agent") for r in self.network.sent}, {"MacroEnergyResearchAssistant/0.1"})
        for elsewhere in ("https://evil.test/", "http://www.example.org/feed", "https://www.example.org:444/"):
            with self.assertRaisesRegex(feeds.FeedError, "redirects to another site"):
                self.read(feed=(302, {"Location": elsewhere}, b""))

    def test_a_refusal_is_not_asked_again(self):
        with self.assertRaisesRegex(feeds.FeedError, "answered 403"):
            self.read(feed=(403, {}, b"no"))
        self.assertEqual(len(self.network.sent), 1)

    def test_an_oversize_reply_is_dropped(self):
        with self.assertRaisesRegex(feeds.FeedError, "larger than 3,000,000 bytes"):
            self.read(feed=(200, {}, b"x" * 3_000_001))

    def test_a_server_that_trickles_its_answer_is_given_up_on(self):
        # Each byte starts the socket's own time limit again, also before the body, so the whole reading has one.
        released = threading.Event()
        self.addCleanup(released.set)
        with patch.object(Answers, "https_open", lambda handler, request: released.wait(20)), \
                patch("scripts.headlines.feeds.MAX_SECONDS", 0.1), self.assertRaisesRegex(feeds.FeedError, "longer than"):
            self.read(feed=None)


# Only the headline tests: the run itself is tested in tests/test_daily_run.py.
for _name in dir(test_daily_run.DailyRunTest):
    if _name.startswith("test_"):
        setattr(HeadlineNights, _name, None)
