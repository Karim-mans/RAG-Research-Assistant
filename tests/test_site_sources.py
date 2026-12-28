"""The Sources page's list (api/sources.py): every publisher whose figures, headlines or documents the site shows, what
the Research Assistant can search, and what is not shown at the moment. The figures are the web fixtures and the
headlines those of tests/fixtures/headlines; the index is the fixture bundle's, which holds EIA articles and ONS
bulletins only."""

import json
from pathlib import Path
import shutil

from scripts.deploy.publish import publish, withdraw
from scripts.headlines import strip
from scripts.news_attention import history, meter
from scripts.sources.permissions import DECISIONS, switch
from scripts.sources.registry import sources
from tests.fake_site import read_headlines
from tests.test_api import ApiCase, FakeAssistant
from tests.test_news_attention_meter import ordinary, weeks

FIXTURES = Path(__file__).parents[1] / "web/src/forecast/fixtures"
NOW = "2026-12-21T03:40:00Z"


class SiteSourcesTests(ApiCase):
    def setUp(self):
        super().setUp()
        self.settings = {**self.public(), "public_dir": self.folder / "public"}
        self.root = self.settings["bundle_root"]
        self.forecasts = self.root / "current" / "forecasts"

    def add_figures(self):
        shutil.copytree(FIXTURES, self.forecasts)

    def change(self, name, change):
        path = self.forecasts / name
        data = json.loads(path.read_text())
        change(data)
        path.write_text(json.dumps(data))

    def switch(self, series, *, off):
        """As the owner's command does: the decision, then every public file again."""
        switch(self.root, series, off=off)
        self.publish()

    def publish(self):
        publish(self.root, self.settings["public_dir"])

    def listed(self, client=None):
        client = client or self.client(FakeAssistant(), **self.settings)
        return {entry["id"]: entry for entry in client.get("/api/sources").json()["sources"]}

    def test_every_publisher_with_something_to_show_is_listed_with_its_credit_and_terms(self):
        self.add_figures()
        read_headlines(self.root)
        self.publish()
        found = self.listed()
        self.assertEqual({id_: (entry["search"], entry["shown"]) for id_, entry in found.items()}, {
            "eia_news": ("yes", ["headlines"]),
            "desnz": ("no", ["headlines"]),  # its announcements are not collected yet, its headlines are read
            "eia_steo": ("no", ["figures"]),  # in this fixture the index holds none of its reports
            "eia_api": ("no", ["figures"]),
            "fed": ("no", ["figures"]),
            "ons": ("yes", ["figures"]),
            "hmt_forecasts": ("no", ["figures"]),
            "world_bank": ("no", ["figures"]),
            "ecb_spf": ("no", ["figures"]),
            "australia_req": ("no", ["figures"]),  # entered by hand, so never searched
            "imf_weo": ("no", ["figures"]),
            "boe_database": ("no", ["figures"]),
            "bls": ("no", ["figures"]),
            "bea": ("no", ["figures"]),
            "carbon": ("no", ["headlines"]),
        })
        registered = {entry["id"]: entry for entry in sources()}
        self.assertEqual([id_ for id_ in registered if id_ in found], list(found))  # the registry's order
        for id_, entry in found.items():
            self.assertEqual(entry["not_shown"], [], id_)
            for field in ("publisher", "licence", "terms_url"):
                self.assertEqual(entry[field], registered[id_][field], id_)
            # An outlet shown for its headlines alone has the credit the strip shows.
            self.assertEqual(entry["credit"], registered[id_].get("credit") or registered[id_]["headlines"]["credit"])

    def test_a_publisher_with_nothing_to_show_yet_is_not_listed(self):
        # The bundle has no figures, no outlet is switched on, and the index holds two publishers.
        self.assertEqual(set(self.listed()), {"eia_news", "ons"})
        # Switched on, but not read yet: still nothing to show.
        strip.switch(self.root, ["carbon"], on=True, now=NOW)
        self.assertEqual(set(self.listed()), {"eia_news", "ons"})
        # Pages from before BEA's figures were collected have the other publishers' only.
        self.add_figures()

        def without_pce(data):
            for part in data["parts"]:
                part.pop("pce", None)
                part.pop("pce_core", None)

        self.change("inflation.json", without_pce)
        found = self.listed()
        self.assertNotIn("bea", found)
        self.assertIn("hmt_forecasts", found)

    def test_a_publisher_stays_listed_while_its_series_are_off_and_says_which(self):
        self.add_figures()
        client = self.client(FakeAssistant(), **self.settings)
        self.assertEqual(self.listed(client)["bea"]["not_shown"], [])
        self.switch(["DPCERG"], off=True)
        self.assertEqual((self.listed(client)["bea"]["shown"], self.listed(client)["bea"]["not_shown"]),
                         (["figures"], ["US PCE inflation"]))
        self.switch(["DPCCRG"], off=True)
        bea = self.listed(client)["bea"]
        self.assertEqual((bea["shown"], bea["not_shown"]),
                         ([], ["US PCE inflation", "US PCE inflation excluding food and energy"]))
        self.assertTrue(bea["credit"] and bea["terms_url"])
        # Another publisher's series says nothing of EIA's: its text can still be searched.
        self.assertEqual(self.listed(client)["eia_news"]["search"], "yes")
        self.switch(["DPCERG", "DPCCRG"], off=False)
        self.assertEqual((self.listed(client)["bea"]["shown"], self.listed(client)["bea"]["not_shown"]), (["figures"], []))

    def test_the_world_bank_is_listed_for_its_forecasts_and_names_the_one_switched_off(self):
        self.add_figures()
        client = self.client(FakeAssistant(), **self.settings)
        self.assertEqual(self.listed(client)["world_bank"]["figures"],
                         ["World Bank forecast of the Brent price", "World Bank forecast of the US natural gas price"])
        self.assertEqual(self.listed(client)["eia_news"]["figures"], [])
        self.switch(["WB_BRENT"], off=True)
        bank = self.listed(client)["world_bank"]
        self.assertEqual((bank["shown"], bank["not_shown"]), (["figures"], ["World Bank forecast of the Brent price"]))
        self.assertEqual(bank["figures"], ["World Bank forecast of the US natural gas price"])
        self.switch(["WB_US_GAS"], off=True)
        self.assertEqual(self.listed(client)["world_bank"]["shown"], [])
        # Before its first collection the file holds EIA's figures alone.
        (self.forecasts / "forecasters.json").unlink()
        self.assertNotIn("world_bank", self.listed())

    def test_with_one_of_eias_series_off_its_text_is_not_searched_and_no_headline_is_shown(self):
        self.add_figures()
        read_headlines(self.root)
        self.publish()
        client = self.client(FakeAssistant(), **self.settings)
        self.switch(["NGHHUUS"], off=True)
        found = self.listed(client)
        self.assertEqual((found["eia_news"]["search"], found["eia_news"]["shown"], found["eia_news"]["not_shown"]),
                         ("paused", [], ["Headlines"]))
        self.assertEqual((found["carbon"]["shown"], found["carbon"]["not_shown"]), ([], ["Headlines"]))
        self.assertEqual(found["ons"]["search"], "yes")
        self.assertEqual(found["eia_steo"]["not_shown"], ["Henry Hub natural gas spot price"])
        # The daily price is drawn with the outlook's, so it goes with it.
        self.assertEqual(found["eia_api"]["not_shown"], ["Daily Henry Hub natural gas spot price"])
        self.assertEqual(found["eia_api"]["shown"], ["figures"])

    def test_with_the_decisions_unreadable_everything_is_listed_as_not_shown(self):
        self.add_figures()
        before = set(self.listed())
        (self.root / DECISIONS).write_text("{")
        found = self.listed()
        self.assertEqual(set(found), before)
        self.assertEqual({id_ for id_, entry in found.items() if entry["shown"]}, set())

    def test_an_outlet_goes_when_it_is_switched_off_and_is_not_shown_once_its_headlines_are_old(self):
        read_headlines(self.root)
        self.publish()
        client = self.client(FakeAssistant(), **self.settings)
        path = self.root / strip.HEADLINES
        saved = json.loads(path.read_text())
        saved["outlets"]["carbon"]["refreshed_at"] = "2026-01-01T03:30:00Z"  # its feed has failed since
        path.write_text(json.dumps(saved))
        self.publish()
        found = self.listed(client)
        self.assertEqual((found["carbon"]["shown"], found["carbon"]["not_shown"]), ([], ["Headlines"]))
        self.assertEqual(found["desnz"]["shown"], ["headlines"])
        del saved["outlets"]["carbon"]["refreshed_at"]  # damaged by hand: the list still opens
        path.write_text(json.dumps(saved))
        self.publish()
        self.assertEqual(self.listed(client)["carbon"]["not_shown"], ["Headlines"])
        strip.switch(self.root, ["carbon"], on=False, now=NOW)
        self.publish()
        self.assertNotIn("carbon", self.listed(client))

    def test_what_was_taken_down_or_is_not_published_is_not_said_to_be_shown(self):
        read_headlines(self.root)
        self.publish()
        withdraw(self.root, self.settings["public_dir"])  # after a switch that could not finish
        carbon = self.listed()["carbon"]
        self.assertEqual((carbon["shown"], carbon["not_shown"]), ([], ["Headlines"]))
        # With no public folder (local use) the pages have no headlines at all.
        self.settings["public_dir"] = None
        self.assertNotIn("carbon", self.listed())

    def test_gdelt_is_listed_while_the_news_meter_is_on(self):
        self.add_figures()
        saved = history.empty()
        kept = history.current(saved)["weeks"]
        kept.update(oil=weeks(*ordinary(13)), gas=weeks(*ordinary(3)))
        history.save(self.root / history.FILE, saved)
        self.publish()
        client = self.client(FakeAssistant(), **self.settings)
        self.assertNotIn("gdelt", self.listed(client))  # the meter is off
        meter.switch(self.root, on=True, now=NOW)
        self.publish()
        gdelt = self.listed(client)["gdelt"]
        self.assertEqual((gdelt["publisher"], gdelt["search"], gdelt["shown"], gdelt["not_shown"], gdelt["terms_url"]),
                         ("The GDELT Project", "no", ["figures"], [], "https://www.gdeltproject.org/about.html"))
        self.switch(["RBRTE"], off=True)  # the price the oil meter sets the news against; gas waits for more weeks
        self.assertEqual(self.listed(client)["gdelt"]["shown"], ["figures"])
        self.switch(["RNGWHHD"], off=True)
        gdelt = self.listed(client)["gdelt"]
        self.assertEqual((gdelt["shown"], gdelt["not_shown"]), ([], ["News meter"]))
        self.switch(["RBRTE", "RNGWHHD"], off=False)
        # One topic's damaged week takes down that topic alone, on the page and here.
        for week in kept["oil"].values():
            del week[-1]["attention"]
        history.save(self.root / history.FILE, saved)
        self.publish()
        self.assertEqual(self.listed(client)["gdelt"]["shown"], ["figures"])
        (self.root / history.FILE).write_text("{")
        self.publish()
        self.assertNotIn("gdelt", self.listed(client))
