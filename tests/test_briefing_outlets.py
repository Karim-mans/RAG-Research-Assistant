"""Journalism in the briefing (scripts/briefing/outlets.py): an outlet is named, a roundup is called one, a number comes
from the official source when it states it, and a story told by both is one item."""

import contextlib
from contextlib import closing
from datetime import date
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.briefing import outlets, picking, published
from scripts.briefing.checking import code_problems, support_text, tonight_for
from scripts.briefing.night import item_labels
from scripts.briefing.writing import writer_input
from scripts.ingestion.cli import refresh
from scripts.ingestion.collectors.fed import release_page
from scripts.ingestion.storage import prepare_database

WIRE = "Clean Energy Wire"
SITE = "https://www.cleanenergywire.org/news/"


def said(statement, **origin):
    return {"id": "claim", "statement": statement, **origin}


def reported(statement, kind="original", **more):
    return said(statement, reported_by=WIRE, reporting=kind, **more)


class SentenceRules(unittest.TestCase):
    def test_a_sentence_on_an_outlet_alone_names_it(self):
        given = {"c1": reported("Grid fees will fall by 6%.")}
        self.assertEqual(outlets.problems("Grid fees will fall by 6%.", ["c1"], given),
                         [f"it rests on {WIRE}'s reporting and does not name it"])
        named = f"{WIRE} reported that grid fees will fall by 6%."
        self.assertEqual(outlets.problems(named, ["c1"], given), [])
        self.assertEqual(code_problems(named, support_text(["c1"], given)), [])  # the name itself is supported

    def test_a_roundup_is_called_one_unless_the_outlets_own_report_supports_it_too(self):
        given = {"c1": reported("Storage is at 7%.", "roundup"), "c2": reported("Storage is at 7%.")}
        text = f"{WIRE} said storage is at 7%."
        self.assertEqual(outlets.problems(text, ["c1"], given),
                         ["it rests on a roundup of other outlets' reports and does not say so"])
        self.assertEqual(outlets.problems(f"Storage is at 7%, according to a {WIRE} roundup.", ["c1"], given), [])
        self.assertEqual(outlets.problems(text, ["c1", "c2"], given), [])

    def test_a_second_hand_sentence_names_who_reported_it_first(self):
        given = {"c1": reported("Storage is at 7%.", "roundup", credits=["The Guardian"]),
                 "c2": reported("Gas supply is not assured.", "relayed", credits=["FT"]),
                 "c3": reported("Gas supply is not assured.", credits=["Die Zeit"])}
        self.assertEqual(outlets.problems(f"Storage is at 7%, according to a {WIRE} roundup.", ["c1"], given),
                         ["it is second-hand and does not name who reported it first: The Guardian"])
        named = f"The Guardian reported that storage is at 7%, according to a {WIRE} roundup."
        self.assertEqual(outlets.problems(named, ["c1"], given), [])
        self.assertEqual(code_problems(named, support_text(["c1"], given)), [])
        # "after" does not name the FT.
        self.assertEqual(len(outlets.problems(f"{WIRE} said after talks that gas supply is not assured.", ["c2"], given)), 1)
        self.assertEqual(outlets.problems(f"The FT reported that gas supply is not assured, {WIRE} said.", ["c2"], given), [])
        self.assertEqual(outlets.problems(f"{WIRE} reported that gas supply is not assured.", ["c3"], given), [])

    def test_a_number_the_official_source_states_is_taken_from_it(self):
        given = {"c1": reported("Demand reached 759,180 MW."), "c2": said("Demand reached 759,180 MW on 29 July.")}
        text = f"{WIRE} reported demand of 759,180 MW."
        self.assertEqual(outlets.problems(text, ["c1"], given),
                         ["the number 759180 is stated by the official source in c2, so rest it on that"])
        self.assertEqual(outlets.problems("Demand reached 759,180 MW.", ["c2"], given), [])
        self.assertEqual(outlets.problems("Demand reached 759,180 MW.", ["c1", "c2"], given), [])

    def test_a_number_only_the_outlet_has_names_it_beside_an_official_claim(self):
        given = {"c1": reported("The scheme costs 11.5 billion euros."), "c2": said("The scheme was approved.")}
        self.assertEqual(outlets.problems("The approved scheme costs 11.5 billion euros.", ["c1", "c2"], given),
                         [f"the number 11.5 comes from {WIRE} alone, which it does not name"])

    def test_an_outlets_rounded_number_is_the_official_figures_number(self):
        figure = {"id": "fig", "text": "Henry Hub spot price, 2027-01: 3.789360167 dollars per million Btu"}
        given = {"fig": figure, "c1": reported("Henry Hub is forecast at $3.79 in January.")}
        # True and resting on both: the outlet need not be named for EIA's number.
        self.assertEqual(outlets.problems("Henry Hub is forecast at $3.79 in January.", ["fig", "c1"], given), [])
        # Taken from the outlet alone though the official figure states it: rest it on that.
        self.assertEqual(outlets.problems(f"{WIRE} reported Henry Hub at $3.79 in January.", ["c1"], given),
                         ["the number 3.79 is stated by the official source in fig, so rest it on that"])
        # A number that really differs, a value at an exact half or one rounded to nothing is still the outlet's alone.
        for official, sentence, number in (("3.771 dollars", "$3.79", "3.79"), ("3.785 dollars", "$3.79", "3.79"),
                                           ("0.4%", "0%", "0"),
                                           # a whole number is no rounding: telling() drops units, so "4%" could be
                                           # read from 3.6% or $3.6
                                           ("3.6%", "4%", "4")):
            with self.subTest(official=official, sentence=sentence):
                differs = {"fig": {"id": "fig", "text": f"Henry Hub spot price, 2027-01: {official}"},
                           "c1": reported(f"Henry Hub is forecast at {sentence} in January.")}
                self.assertEqual(outlets.problems(f"Henry Hub is forecast at {sentence} in January.", ["fig", "c1"],
                                                  differs),
                                 [f"the number {number} comes from {WIRE} alone, which it does not name"])

    def test_years_and_days_are_not_numbers_that_need_a_primary_source(self):
        self.assertEqual(outlets.telling("On 9 October 2026 it fell 7% to 1,204 or 3.5, from 45."), {"7", "1204", "3.5", "45"})


RELEASE = {"id": "snapshot-1", "url": "https://www.eia.gov/todayinenergy/detail.php?id=65864",
           "title": "U.S. electricity peak demand set new records twice in July", "published_on": "2025-08-05"}


class SameStory(unittest.TestCase):
    def match(self, title, *links, published="2025-08-05"):
        found = outlets.official_match(title, [{"label": "", "url": url} for url in links], published, [RELEASE])
        return found and found["id"]

    def test_a_report_matches_the_release_it_links_to_and_shares_words_with(self):
        link = "https://eia.gov/todayinenergy/detail.php?id=65864&utm_source=x#chart"
        self.assertEqual(self.match("US electricity demand hits record", link), "snapshot-1")
        self.assertIsNone(self.match("German coalition agrees grid reform", link))  # a background link
        self.assertIsNone(self.match("US electricity demand hits record"))  # like it, but neither linked nor nearly the same
        self.assertIsNone(self.match("US electricity demand hits record", link, published="2025-08-20"))
        self.assertIsNone(self.match("US electricity demand hits record", link, published="2025-08-04"))
        self.assertIsNone(self.match("US electricity demand hits record", link.replace("65864", "65001")))

    def test_a_number_years_and_stray_letters_in_common_tie_nothing(self):
        """Two pairs from the archive that a rule on shared numbers tied wrongly."""
        for ours, text, theirs, opening in (
                ("Number of sunshine hours in Germany up significantly", "Germany's sun shone 121 hours in 2024.",
                 "China's solar capacity installations grew rapidly in 2024", "China added 121 gigawatts."),
                ("German businesses want solutions for rising short power outages", "Outages hit 16 percent in 2024.",
                 "Spot Henry Hub natural gas prices hit a historic low in 2024", "Prices fell 16%.")):
            release = {**RELEASE, "title": theirs, "opening": opening}
            for story in (False, True):
                self.assertIsNone(outlets.official_match(f"{ours} {text}", [], "2025-08-05", [release], story=story), ours)
        self.assertEqual(outlets.words("China's solar boom of 2024"), {"china", "solar", "boom"})

    def test_a_roundups_story_matches_by_its_link_alone(self):
        def match(story):
            return outlets.official_match("Record", [{"url": RELEASE["url"]}], "2025-08-05", [RELEASE], story=story) is not None
        self.assertEqual((match(True), match(False)), (True, False))

    def test_a_pick_of_a_roundups_line_on_a_release_gives_way_to_the_pick_of_that_release(self):
        by_id = {each["id"]: each for each in self.listing()["documents"]}
        by_id["snapshot-3"]["tells"] = [{"release": "snapshot-1", "text": "EIA: Peak demand It was a record."}]
        picks = [{"id": "pick-1", "development": "Heat", "rests_on": ["snapshot-3"]},
                 {"id": "pick-2", "development": "Demand", "rests_on": ["snapshot-1"]}]

        def kept(quote):
            claim = {"id": "claim-1-1", "statement": "s", "on_new": True, "citations": [{"entry": "snapshot-3", "quote": quote}]}
            return len(outlets.repeats(picks, {"pick-1": {"claims": [claim]}, "pick-2": {"claims": []}}, by_id)[0])
        self.assertEqual((kept("It was a record."), kept("Another story of the roundup.")), (1, 2))

    def test_nearly_the_same_title_matches_without_a_link(self):
        self.assertEqual(self.match("US electricity peak demand sets new records twice in July"), "snapshot-1")

    def listing(self):
        wire = {"kind": "document", "class": "new", "publisher": WIRE, "published_on": "2025-08-05", "source_id": "clew"}
        return {"documents": [
            {**wire, "id": "snapshot-1", "publisher": "EIA", "source_id": "eia_news", "title": "Peak demand", "snapshot_id": 1},
            {**wire, "id": "snapshot-2", "title": "Demand", "reporting": "original", "opening": "x", "reports_on": "snapshot-1",
             "snapshot_id": 2},
            {**wire, "id": "snapshot-3", "title": "In brief", "reporting": "roundup", "opening": "x", "snapshot_id": 3}],
            "figures": [], "outlook_changes": []}

    def picked(self, *chosen):
        listing = self.listing()
        payload, _ = picking.model_list(listing, {})
        answer = [{"development": "d", "rests_on": ids, "question": "q"} for ids in chosen]
        accepted, _, merged = picking.checked_picks(answer, payload, listing)
        return [pick["rests_on"] for pick in accepted], len(merged)

    def test_picks_of_a_release_and_of_its_report_are_one_and_two_stories_of_a_roundup_are_two(self):
        self.assertEqual(self.picked(["snapshot-1"], ["snapshot-2"]), ([["snapshot-1", "snapshot-2"]], 1))
        self.assertEqual(self.picked(["snapshot-3"], ["snapshot-3"]), ([["snapshot-3"], ["snapshot-3"]], 0))

    def repeats(self, statement, *also, development="Heat wave demand record", entry="snapshot-3",
                official="US heat wave sets a demand record"):
        by_id = {each["id"]: each for each in self.listing()["documents"]}
        picks = [{"id": "pick-1", "development": development, "rests_on": [entry]},
                 {"id": "pick-2", "development": official, "rests_on": ["snapshot-1"]}]
        claim = {"id": "claim-1-1", "statement": statement, "on_new": True,
                 "citations": [{"entry": each} for each in (entry, *also)]}
        research = {"pick-1": {"claims": [claim]},
                    "pick-2": {"claims": [{"id": "claim-2-1", "statement": "Demand hit 759,180 MW, up 1.9%.",
                                           "citations": [{"entry": "snapshot-1"}]}]}}
        kept, dropped = outlets.repeats(picks, research, by_id)
        return [pick["id"] for pick in kept], [each["pick"] for each in dropped]

    def test_after_research_the_outlets_pick_gives_way_to_the_official_one_with_the_same_story(self):
        self.assertEqual(self.repeats("Demand reached 759,180 MW, 1.9% more."), (["pick-2"], ["pick-1"]))
        self.assertEqual(self.repeats("It was a record.", "snapshot-1"), (["pick-2"], ["pick-1"]))
        self.assertEqual(self.repeats("Aid of 11.5 billion euros was approved.", development="French aid"),
                         (["pick-1", "pick-2"], []))
        # Numbers in common are chance unless the two are named alike, and months and generic words name no story.
        for ours, theirs in (("Dispatch from Italy | November '26", "Short-Term Energy Outlook, November 2026"),
                             ("Italian gas and power prices rise", "US gas and power prices rise"),
                             ("Italian heat pumps", "US heat record")):
            self.assertEqual(self.repeats("It reached 759,180 and 1.9%.", development=ours, official=theirs),
                             (["pick-1", "pick-2"], []), ours)
        self.assertEqual(self.repeats("Aid rose 1.9%.", development="French aid"), (["pick-1", "pick-2"], []))


    def test_two_official_picks_that_quote_one_line_for_different_numbers_are_two_stories(self):
        by_id = {"snapshot-1": {"id": "snapshot-1"}}
        picks = [{"id": f"pick-{n}", "development": "Outlook", "rests_on": ["snapshot-1"]} for n in (1, 2)]
        line = "We raise our Brent forecast to $95 a barrel and cut Henry Hub to $3.50."

        def kept(*statements):
            research = {f"pick-{n}": {"claims": [{"id": f"claim-{n}-1", "statement": statement, "on_new": True,
                                                  "citations": [{"entry": "snapshot-1", "quote": line}]}]}
                        for n, statement in enumerate(statements, 1)}
            return [pick["id"] for pick in outlets.repeats(picks, research, by_id)[0]]
        self.assertEqual(kept("Brent is forecast at $95.", "Henry Hub is forecast at $3.50."), ["pick-1", "pick-2"])
        self.assertEqual(kept("Brent is forecast at $95.", "EIA sees Brent at $95."), ["pick-1"])


# As the site's roundups are laid out: a name, a colon and a linked headline, then a summary.
ROUNDUP = {"links": [{"label": "EU storage at a record low", "url": "https://example.org/1"},
                     {"label": "Firm bids for Uniper", "url": "https://example.org/2"}], "source_labels": [],
           "paragraphs": ["IEEFA: EU storage at a record low", "Heat pumps offer a way out: a report says so.",
                          "Reuters: Firm bids for Uniper", "The sale could bring 10 billion euros."]}


class Origins(unittest.TestCase):
    def setUp(self):
        self.archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "archive.sqlite3"
        with closing(sqlite3.connect(self.archive)) as db, db:
            prepare_database(db)
            for id_, source, url in ((1, "eia_news", "https://www.eia.gov/x"), (2, "clew", SITE + "german-grid-fees"),
                                     (3, "clew", SITE + "brief-9-october-26")):
                doc = {"source": source, "title": f"T{id_}", "published_on": "2026-10-09",
                       "metadata": {"byline": "Ada Writer" if source == "clew" else None}, **(ROUNDUP if id_ == 3 else {})}
                db.execute("INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?)",
                           (id_, url, "2026-10-09T10:00:00+00:00", f"h{id_}", json.dumps(doc), b""))

    def test_a_claim_says_who_reported_it_only_when_no_official_source_supports_it(self):
        found = outlets.origins(self.archive, {1, 2, 3})
        self.assertEqual({key: each["reporting"] for key, each in found.items()},
                         {"snapshot-2": "original", "snapshot-3": "roundup"})

        def origin(*entries):
            return outlets.claim_origin({"citations": [{"entry": each} for each in entries]}, found).get("reporting")
        self.assertEqual([origin("snapshot-2"), origin("snapshot-3"), origin("snapshot-3", "snapshot-2")],
                         ["original", "roundup", "original"])
        self.assertEqual([origin("snapshot-1"), origin("snapshot-3", "snapshot-1"), origin("figure"), origin(None)], [None] * 4)

    def test_the_writer_is_told_which_claims_are_an_outlets(self):
        claims = [{"id": f"claim-1-{n}", "statement": "s", "citations": [{"title": "t", "date": "d", "entry": f"snapshot-{n}"}]}
                  for n in (1, 2)]
        payload, _ = writer_input([{"id": "pick-1", "development": "d", "question": "q"}],
                                  {"pick-1": {"claims": claims, "figures": {}}}, {},
                                  outlets.origins(self.archive, {1, 2}), day=date(2026, 12, 14))
        official, outlet = payload["developments"][0]["claims"]
        self.assertNotIn("reported_by", official)
        self.assertEqual((outlet["reported_by"], outlet["reporting"]), (WIRE, "original"))

    def test_the_writer_is_told_who_published_each_source_and_which_only_records_an_earlier_meeting(self):
        """The Fed's documents as its collector makes them: the minutes come out three weeks after the meeting."""
        page = b"<div id='article'><p>The Committee kept the target range. Minutes of the meeting.</p></div>"
        with closing(sqlite3.connect(self.archive)) as db, db:
            for id_, kind, day in ((4, "meeting_minutes", date(2026, 2, 18)), (5, "policy_statement", date(2026, 1, 28))):
                doc = release_page(page, f"https://www.federalreserve.gov/{id_}.htm", "Title", day, kind, date(2026, 1, 28))
                db.execute("INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?)",
                           (id_, doc["url"], "2026-02-19T10:00:00+00:00", f"h{id_}", json.dumps(doc), b""))
        publishers = outlets.publishers(self.archive, {1, 2, 4, 5})
        self.assertEqual(publishers, {
            "snapshot-1": {"publisher": "EIA", "publication": "Today in Energy"}, "snapshot-2": {"publisher": WIRE},
            "snapshot-4": {"publisher": "Federal Reserve Board", "meeting_ended": "2026-01-28"},
            "snapshot-5": {"publisher": "Federal Reserve Board"}})
        self.assertEqual(outlets.publishers(self.archive, set()), {})
        citations = [{"title": "Minutes", "date": "2026-02-18", "entry": "snapshot-4"},
                     {"title": None, "date": None, "entry": "observed-RNGWHHD-2026-12-12-v1"}]  # a quoted figure
        claims = [{"id": "claim-1-1", "statement": "The Fed kept the rate.", "citations": citations, "on_new": True}]
        payload, _ = writer_input([{"id": "pick-1", "development": "d", "question": "q"}],
                                  {"pick-1": {"claims": claims, "figures": {}}}, {},
                                  publishers=publishers, day=date(2026, 2, 19))
        [claim] = payload["developments"][0]["claims"]
        self.assertEqual(claim["sources"], [{"title": "Minutes", "date": "2026-02-18", "publisher": "Federal Reserve Board",
                                             "meeting_ended": "2026-01-28"}, {"title": None, "date": None}])
        tonight = tonight_for(["claim-1-1"], {"claim-1-1": claim}, "2026-02-19")
        for sentence, passes in (("The Fed announced on 18 February that it kept the rate.", False),
                                 ("The Fed kept the rate, according to its minutes released on 18 February.", True),
                                 ("The Fed kept the rate, according to ECB minutes released on 18 February.", False),
                                 ("The Fed kept the rate, according to Fed minutes released on 18 February.", True)):
            with self.subTest(sentence):
                self.assertEqual(code_problems(sentence, "The Fed kept the rate.", tonight) == [], passes)

    def test_a_published_copy_carries_what_the_licence_asks_for(self):
        copies = published.document_copies(self.archive, {1, 3})
        self.assertNotIn("licence", copies["snapshot-1"])
        self.assertEqual({key: copies["snapshot-3"][key] for key in ("reporting", "byline", "licence", "licence_url")},
                         {"reporting": "roundup", "byline": "Ada Writer", "licence": "CC BY 4.0",
                          "licence_url": "https://creativecommons.org/licenses/by/4.0/"})

    def test_a_roundup_item_is_labelled_from_the_words_quoted_from_it(self):
        by_id = {"snapshot-3": {"id": "snapshot-3", "kind": "document", "source_id": "clew", "title": "In brief | 9 October",
                                "reporting": "roundup"}}
        claims = [{"citations": [{"entry": "snapshot-3", "quote": "EU gas storage was at a record low"}]}]
        self.assertEqual(item_labels({"rests_on": ["snapshot-3"]}, by_id, {}, claims), {"topics": ["gas"], "region": "global"})

    def test_a_roundups_claim_credits_the_outlet_above_the_quoted_words(self):
        found = outlets.origins(self.archive, {3})

        def credits(quote):
            return outlets.claim_origin({"citations": [{"entry": "snapshot-3", "quote": quote}]}, found).get("credits")
        self.assertEqual(credits("could bring 10 billion"), ["Reuters"])
        self.assertEqual(credits("Heat pumps offer a way out: a report"), ["IEEFA"])
        self.assertEqual(credits("EU storage at a record low"), ["IEEFA"])
        self.assertIsNone(credits("words that are not there"))

    def test_the_credit_line_tells_a_relayed_report_from_the_outlets_own(self):
        def kind(first, *labels):
            return outlets.reporting("clew", SITE + "x", {"paragraphs": [first, "Text."], "source_labels": labels}, WIRE)
        self.assertEqual(kind("Handelsblatt", "Handelsblatt"), "relayed")
        self.assertEqual(kind("dpa / Tagesspiegel", "dpa / Tagesspiegel"), "relayed")
        self.assertEqual(kind(f"{WIRE} / Die Zeit", f"{WIRE} / Die Zeit"), "original")
        self.assertEqual(kind("Germany will do it.", "A later heading"), "original")

    def test_the_sites_own_pages_give_their_credits(self):
        """Real pages of 1 December 2026, cut to their first paragraphs, through the collector."""
        pages = Path(__file__).parent / "fixtures/collectors/clew"

        def read(url):
            name = "roundup" if "brief-" in url else "relayed" if "gas-supply" in url else "listing"
            return (pages / f"{name}.html").read_bytes()
        archive, day = self.archive.with_name("collected.sqlite3"), date(2026, 12, 1)
        with contextlib.redirect_stdout(io.StringIO()):
            refresh("clew", day, day, archive, read=read)
        report, roundup = (outlets.origins(archive, {1, 2})[f"snapshot-{n}"] for n in (1, 2))
        self.assertEqual((report["reporting"], report["credits"]), ("relayed", ["Handelsblatt"]))
        self.assertEqual((roundup["reporting"], [story["credit"] for story in roundup["stories"]]), ("roundup", ["Bloomberg", "Reuters"]))
        self.assertIn("agreement expected later today", roundup["stories"][0]["text"])
        self.assertEqual(published.document_copies(archive, {1})["snapshot-1"]["credits"], ["Handelsblatt"])

    def test_the_kind_is_read_from_the_address(self):
        for slug, kind in (("brief-5-august-25", "roundup"), ("brief-19-december-25", "roundup"),
                           ("brief-history-german-coal", "original"), ("german-grid-fees", "original")):
            self.assertEqual(outlets.reporting("clew", SITE + slug, {}, WIRE), kind, slug)


if __name__ == "__main__":
    unittest.main()
