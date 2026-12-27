"""Taking a data series off the site: one command, for every publication kept, that a nightly run, a start, a deploy or a
rollback does not undo. The files are the pages' fixtures, published from bundles as the server does, and each check
fetches what a visitor can: every file of every publication, by its address."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from scripts.deploy import bundle
from scripts.deploy.cli import main
from scripts.deploy.publish import POINTER, is_public
from scripts.economy import fed_projections, rates
from scripts.economy.forecast_rules import RULES
from scripts.economy.inflation import UK_CPI, UK_FORECASTS, US_CPI, US_OUTLOOK, US_PCE, US_PCE_CORE
from scripts.forecasters.registry import FORECASTERS
from scripts.forecasts.cards import write_cards
from scripts.forecasts.file_format import problems_in_index, problems_in_series_file
from scripts.forecasts.series import SERIES
from scripts.ingestion.collectors.eia_api import FEEDS
from scripts.sources.permissions import DECISIONS, permissions
from scripts.sources.registry import REGISTRY
from tests.test_entered_forecasts import APPROVED
from tests.test_withheld_text import registry_with_another_publishers_series

FIXTURES = Path(__file__).resolve().parents[1] / "web" / "src" / "forecast" / "fixtures"
# Values put into the bundles that no other series holds: two daily Henry Hub prices, and a monthly forecast of it.
UK_RATE, UK_AVERAGE = "3.1417", "2.7183"  # UK inflation in one month, and an average forecast of it
DAILY, MONTHLY = ("3.1877", "3.0655"), "3.8722"
REPORT = {"P1.page-1": "The Henry Hub spot price averages $3.8722 this year.", "P1.page-2": "Brent averages $70 a barrel.",
          "P1.page-3": "Gas-fired plants then pay $3.8722/MMBtu by winter."}  # about generation, yet it holds the price
NEWS = {"title": "Gas in April", "url": "https://www.eia.gov/a", "published_on": None, "summary": "It costs $3.8722."}


def listed(source, title, kind="new"):
    """An item of the news list (scripts/daily/news.py)."""
    return {"source_id": source, "publisher": source, "title": title, "url": f"https://example.org/{source}/{title[:5]}",
            "published_on": "2026-04-02", "class": kind, "collected_on": "2026-04-03"}


# The two lists of what publishers put out, with titles that state a figure, and what is left of them without EIA's.
NEWS_LIST = {"new": [listed("eia_news", "U.S. gas falls to $3.8722"), listed("ofgem", "Price cap rises to £1,900")],
             "recent": [listed("eia_steo", "Outlook: $3.8722 by June", "collected_late"), listed("fed", "FOMC statement", "collected_late")]}
OTHER_NEWS = {"new": NEWS_LIST["new"][1:], "recent": NEWS_LIST["recent"][1:], "withheld": ["EIA"]}
OFGEM = {"id": "ofgem", "documents": [{**NEWS, "title": "Price cap rises to £1,900", "summary": None}]}
DOCUMENTS = {"publishers": [{"id": "eia_news", "documents": [{**NEWS, "title": "U.S. gas falls to $3.8722"}]}, OFGEM]}
OTHER_DOCUMENTS = {"publishers": [OFGEM], "withheld": ["EIA"]}


def steo(files):
    return json.loads(files["NGHHUUS.json"])


class SeriesCase(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root, self.public = folder / "index", folder / "public"
        self.forecasts = self.public / "forecasts"
        for version in ("one", "two"):
            self.install(version)
        self.run_command("switch", "one")
        self.run_command("switch", "two")

    def install(self, version):
        directory = self.root / "bundles" / version
        files = directory / "forecasts"
        shutil.copytree(FIXTURES, files)
        (directory / "manifest.json").write_text(bundle.Manifest(version, "passages", 0, "", "", ()).to_json())
        henry_hub = files / "NGHHUUS.json"
        data = json.loads(henry_hub.read_text())
        # One value to search for in its series file, its card and its report text, and a passage that names no series.
        next(v for v in data["editions"][-1]["values"] if v["period"] == "2027-06")["value"] = float(MONTHLY)
        for observation, value in zip(data["latest_observations"], DAILY, strict=True):
            observation["value"] = float(value)
        data["editions"][-1]["passages"] = [{"ref": "P1.page-3", "locator": "page 3", "url": "https://www.eia.gov/r"}]
        henry_hub.write_text(json.dumps(data))
        inflation = files / "inflation.json"
        data = json.loads(inflation.read_text())
        data["parts"][0]["figures"]["values"][-1]["value"] = float(UK_RATE)
        data["parts"][0]["forecasts"]["targets"][0]["average"]["value"] = float(UK_AVERAGE)
        inflation.write_text(json.dumps(data))
        history = json.loads((files / "RNGWHHD.json").read_text())
        for observation, value in zip(history["values"][-2:], DAILY, strict=True):
            observation["value"] = float(value)
        (files / "RNGWHHD.json").write_text(json.dumps(history))
        (files / "report_2026_04.json").write_text(json.dumps(REPORT))
        write_cards(files, directory / "none")
        (files / "documents.json").write_text(json.dumps(
            {"format": "new-documents/1", "collected_on": f"2026-04-0{len(version)}", **DOCUMENTS, "from": version}))
        (files / "news.json").write_text(json.dumps({"format": "news/1", "built_at": f"2026-04-0{len(version)}T04:00:00Z", **NEWS_LIST}))

    def run_command(self, *arguments, registry=REGISTRY):
        said = io.StringIO()
        with redirect_stdout(said):
            main([*arguments, "--root", str(self.root), "--public", str(self.public), "--registry", str(registry)])
        return said.getvalue()

    def pointer(self):
        return json.loads((self.forecasts / POINTER).read_text())

    def published(self, version=None):
        folder = self.forecasts / (version or self.pointer()["version"])
        return {path.name: path.read_text() for path in folder.iterdir()}

    def everywhere(self, value):
        """The files, of any publication, in which a visitor can find a value."""
        return sorted({path.name for path in self.forecasts.rglob("*.json") if value in path.read_text()})

    def lists(self, version=None):
        """What the news list and the new documents of a publication hold, without their dates."""
        files = self.published(version)
        return tuple({part: content[part] for part in ("new", "recent", "publishers", "withheld") if part in content}
                     for content in (json.loads(files[name]) for name in ("news.json", "documents.json")))

    def notice(self, series_id):
        return next(s for s in json.loads(self.published()["series.json"])["series"] if s["id"] == series_id)


class SwitchOffTests(SeriesCase):
    def test_daily_prices_leave_every_file_of_the_current_and_the_previous_publication(self):
        self.assertEqual([self.everywhere(value) for value in DAILY], [["NGHHUUS.json", "RNGWHHD.json"]] * 2)
        self.run_command("series", "off", "RNGWHHD")
        self.assertEqual([self.everywhere(value) for value in DAILY], [[], []])
        self.assertIsNotNone(self.pointer()["previous"])
        for version in self.pointer().values():
            files = self.published(version)
            index = json.loads(files["index.json"])
            self.assertEqual(problems_in_index(index), [])
            self.assertEqual(steo(files)["latest_observations"], [])
            self.assertIsNone(steo(files)["updated"]["observed_through"])
            self.assertIsNone(next(s for s in index["series"] if s["id"] == "NGHHUUS")["updated"]["observed_through"])
            self.assertNotEqual(steo(files)["editions"], [])
            self.assertNotIn("RNGWHHD.json", files)
            self.assertIn("NW2_EPG0_SWO_R48_BCF.json", files)
            self.assertNotEqual(json.loads(files["BREPUUS.json"])["latest_observations"], [])
        self.assertFalse(self.notice("RNGWHHD")["shown"])

    def test_an_outlook_series_leaves_its_own_file_the_cards_and_the_report_text_about_it(self):
        self.assertEqual(self.everywhere(MONTHLY), ["NGHHUUS.json", "cards.json", "documents.json", "news.json",
                                                    "report_2026_04.json"])
        self.run_command("series", "off", "NGHHUUS")
        self.assertEqual([self.everywhere(value) for value in (MONTHLY, *DAILY)], [[], [], []])
        files = self.published()
        self.assertTrue({"NGHHUUS.json", "RNGWHHD.json"}.isdisjoint(files))  # its daily prices have no chart without it
        self.assertEqual(json.loads(files["report_2026_04.json"]), {})
        self.assertEqual(self.lists(), (OTHER_NEWS, OTHER_DOCUMENTS))
        cards = json.loads(files["cards.json"])
        self.assertEqual(cards["withheld"], ["Henry Hub natural gas spot price"])
        self.assertNotIn("NGHHUUS", {card["series_id"] for card in cards["cards"]})
        self.assertNotEqual(cards["cards"], [])
        self.assertEqual(problems_in_index(json.loads(files["index.json"])), [])

    def test_a_uk_inflation_series_leaves_the_inflation_file_and_takes_no_energy_content_with_it(self):
        def uk():
            return json.loads(self.published()["inflation.json"])["parts"][0]

        everything = self.published()
        self.assertEqual(self.everywhere(UK_RATE), ["inflation.json"])
        self.assertEqual(self.everywhere(UK_AVERAGE), ["inflation.json"])
        self.run_command("series", "off", "HMT_CPI_Q4")
        self.assertEqual((self.everywhere(UK_AVERAGE), self.everywhere(UK_RATE)), ([], ["inflation.json"]))
        self.assertIsNone(uk()["forecasts"])
        self.assertFalse(self.notice("HMT_CPI_Q4")["shown"])
        self.run_command("series", "off", "D7G7")
        self.assertEqual(self.everywhere(UK_RATE), [])
        self.assertEqual(uk(), {"country": "uk", "figures": None, "forecasts": None})
        files = self.published()
        for name in set(everything) - {"inflation.json", "series.json"}:  # EIA's report text and summaries among them
            self.assertEqual(files[name], everything[name], name)

    def us(self):
        return next(part for part in json.loads(self.published()["inflation.json"])["parts"] if part["country"] == "us")

    def test_the_official_us_series_leaves_alone_and_takes_no_eia_text_with_it(self):
        before = self.published()
        outlook, pce, core = self.us()["outlook"], self.us()["pce"], self.us()["pce_core"]
        projections = self.us()["projections"]
        self.run_command("series", "off", "CUUR0000SA0")
        self.assertEqual(self.us(), {"country": "us", "figures": None, "outlook": outlook, "pce": pce, "pce_core": core,
                                     "projections": projections})
        self.assertFalse(self.notice("CUUR0000SA0")["shown"])
        files = self.published()
        for name in set(before) - {"inflation.json", "series.json"}:
            self.assertEqual(files[name], before[name], name)

    def test_eias_price_index_leaves_the_inflation_file_and_its_report_text_goes_as_for_any_eia_series(self):
        figures, pce, core = self.us()["figures"], self.us()["pce"], self.us()["pce_core"]
        projections = self.us()["projections"]
        self.run_command("series", "off", "CICPIUS")
        self.assertEqual(self.us(), {"country": "us", "figures": figures, "outlook": None, "pce": pce, "pce_core": core,
                                     "projections": projections})
        self.assertFalse(self.notice("CICPIUS")["shown"])
        self.assertEqual(json.loads(self.published()["report_2026_04.json"]), {})
        self.assertIn("NGHHUUS.json", self.published())

    def test_the_us_credits_name_the_last_month_with_a_figure_and_the_outlooks_release(self):
        path = self.root / "bundles" / "two" / "forecasts" / "inflation.json"
        data = json.loads(path.read_text())
        data["parts"][1]["figures"]["values"][-1].update(value=None, missing="the site holds no figure")
        path.write_text(json.dumps(data))
        self.run_command("publish")
        self.assertIn("values through January 2026", self.notice("CUUR0000SA0")["credit"])
        self.assertIn("BLS.gov cannot vouch for the data", self.notice("CUUR0000SA0")["credit"])
        self.assertIn("Short-Term Energy Outlook (7 April 2026)", self.notice("CICPIUS")["credit"])

    def test_nothing_the_us_part_comes_to_hold_is_published_before_it_is_named(self):
        path = self.root / "bundles" / "two" / "forecasts" / "inflation.json"
        data = json.loads(path.read_text())
        us = data["parts"][1]
        pce_month = next(month for month in us["pce"]["values"] if month["first"])
        core_month = next(month for month in us["pce_core"]["values"] if month["first"])
        scored = us["outlook"]["accuracy"]
        for held in (us, us["figures"], us["figures"]["values"][0], us["outlook"], us["outlook"]["values"][0],
                     us["outlook"]["values"][0]["index"], us["pce"], pce_month, pce_month["index"], pce_month["first"],
                     us["pce"]["years"][0], us["pce_core"], core_month, core_month["index"], core_month["first"],
                     us["pce_core"]["years"][0], scored, scored["outcomes"], scored["bands"][0], scored["bands"][0]["latest"],
                     us["projections"]["accuracy"], data["parts"][0]["forecasts"]["accuracy"]):
            held["later"] = 98.7654
        path.write_text(json.dumps(data))
        self.run_command("publish")
        self.assertEqual(self.everywhere("98.7654"), [])
        self.assertIsNotNone(self.us()["outlook"])
        self.assertIsNotNone(self.us()["pce"])
        self.assertIsNotNone(self.us()["pce_core"])

    def test_pce_leaves_alone_and_its_credit_carries_beas_notice_and_last_month(self):
        notice = self.notice("DPCERG")
        self.assertIn("values through February 2026", notice["credit"])
        self.assertIn("This product uses the Bureau of Economic Analysis (BEA) Data API but is not endorsed or certified "
                      "by BEA.", notice["credit"])
        before = self.published()
        figures, outlook, core = self.us()["figures"], self.us()["outlook"], self.us()["pce_core"]
        projections = self.us()["projections"]
        self.run_command("series", "off", "DPCERG")
        # The projections stay, but not how far off they were: that would show what PCE turned out to be.
        self.assertEqual(self.us(), {"country": "us", "figures": figures, "outlook": outlook, "pce": None, "pce_core": core,
                                     "projections": {**projections, "accuracy": None}})
        self.assertTrue(projections["accuracy"]["scored"])
        self.assertEqual((self.notice("DPCERG")["shown"], self.notice("DPCERG")["credit"]), (False, None))
        files = self.published()
        for name in set(before) - {"inflation.json", "series.json"}:  # EIA's text stays: PCE is not EIA's
            self.assertEqual(files[name], before[name], name)

    def test_pce_without_food_and_energy_leaves_alone_with_its_own_credit(self):
        notice = self.notice("DPCCRG")
        self.assertEqual(notice["label"], "US PCE inflation excluding food and energy")
        self.assertIn("(DPCCRG), values through February 2026", notice["credit"])
        self.assertIn("This product uses the Bureau of Economic Analysis (BEA) Data API but is not endorsed or certified "
                      "by BEA.", notice["credit"])
        before = self.published()
        kept = {key: value for key, value in self.us().items() if key != "pce_core"}
        self.assertEqual(self.us()["pce_core"]["series_id"], "DPCCRG")
        self.run_command("series", "off", "DPCCRG")
        self.assertEqual(self.us(), {**kept, "pce_core": None})
        self.assertEqual((self.notice("DPCCRG")["shown"], self.notice("DPCCRG")["credit"]), (False, None))
        self.assertTrue(self.notice("DPCERG")["shown"])
        files = self.published()
        for name in set(before) - {"inflation.json", "series.json"}:
            self.assertEqual(files[name], before[name], name)

    def test_an_inflation_file_without_months_does_not_stop_the_energy_files(self):
        path = self.root / "bundles" / "two" / "forecasts" / "inflation.json"
        data = json.loads(path.read_text())
        data["parts"][0]["figures"]["values"] = []
        path.write_text(json.dumps(data))
        self.run_command("publish")
        self.assertIn("index.json", self.published())

    def test_the_inflation_series_credits_say_how_far_they_go(self):
        self.assertIn("values through March 2026", self.notice("D7G7")["credit"])
        self.assertIn("March 2026 edition", self.notice("HMT_CPI_Q4")["credit"])

    def test_a_part_of_the_inflation_file_that_no_series_vouches_for_is_not_published(self):
        path = self.root / "bundles" / "two" / "forecasts" / "inflation.json"
        data = json.loads(path.read_text())
        data["parts"][0]["figures"]["series_id"] = "UNREGISTERED"
        data["parts"][0]["later"] = {"value": 98.7654}
        data["parts"][0]["forecasts"]["named"] = [{"Example Bank": 98.7654}]
        data["parts"][0]["forecasts"]["targets"][0]["named"] = 98.7654
        path.write_text(json.dumps(data))
        self.run_command("publish")
        self.assertEqual(self.everywhere("98.7654"), [])
        self.assertIsNone(json.loads(self.published()["inflation.json"])["parts"][0]["figures"])

    def test_bank_rate_and_its_forecasts_each_leave_the_rates_file_alone(self):
        def uk():
            return json.loads(self.published()["rates.json"])["parts"][0]

        self.assertIn("as read on 7 April 2026", self.notice("IUDBEDR")["credit"])
        self.assertIn("March 2026 edition", self.notice("HMT_BANK_RATE_Q4")["credit"])
        self.run_command("series", "off", "HMT_BANK_RATE_Q4")
        self.assertIsNone(uk()["forecasts"])
        self.assertIsNotNone(uk()["rate"])
        self.assertIsNotNone(json.loads(self.published()["inflation.json"])["parts"][0]["forecasts"])
        self.run_command("series", "off", "IUDBEDR")
        self.assertEqual(uk(), {"country": "uk", "rate": None, "forecasts": None})
        self.assertFalse(self.notice("IUDBEDR")["shown"])

    def test_a_part_or_field_of_the_rates_file_that_no_series_vouches_for_is_not_published(self):
        path = self.root / "bundles" / "two" / "forecasts" / "rates.json"
        data = json.loads(path.read_text())
        data["parts"][0]["minutes"] = {"value": 98.7654}
        data["parts"][0]["rate"]["values"][0]["projection"] = 98.7654
        data["parts"][0]["forecasts"]["rule"]["named"] = 98.7654
        path.write_text(json.dumps(data))
        self.run_command("publish")
        self.assertEqual(self.everywhere("98.7654"), [])
        data["parts"].append({"country": "ca", "rate": {"series_id": "FEDFUNDS", "value": 98.7654}})
        path.write_text(json.dumps(data))
        said = self.run_command("publish")
        self.assertIn("rates.json cannot be read", said)
        self.assertNotIn("rates.json", self.published())
        self.assertIn("index.json", self.published())

    def forecasters(self):
        """{price: (whether its real price is given, its forecasters)} as a visitor gets them."""
        return {price["id"]: (price["real"] is not None, [f["series_id"] for f in price["forecasters"]])
                for price in json.loads(self.published()["forecasters.json"])["prices"]}

    def test_each_forecaster_leaves_the_comparison_alone_and_eias_takes_the_real_price_with_it(self):
        others = ["AU_REQ_BRENT", "IMF_WEO_OIL"]
        everyone = {"brent": (True, ["BREPUUS", "WB_BRENT", "ECB_SPF_BRENT", *others]),
                    "us_gas": (True, ["NGHHUUS", "WB_US_GAS"])}
        self.assertEqual(self.forecasters(), everyone)
        self.assertEqual(self.notice("WB_BRENT")["credit"], "Source: World Bank, Commodity Markets Outlook, October 2025 "
                                                            "edition. Licensed under CC BY 3.0 IGO.")
        # The newest round by the fixtures' day, as the ECB names it.
        self.assertEqual(self.notice("ECB_SPF_BRENT")["credit"],
                         "Source: ECB Survey of Professional Forecasters (First quarter of 2026 round)")
        for series, left in {"WB_BRENT": {"brent": (True, ["BREPUUS", "ECB_SPF_BRENT", *others])},
                             "ECB_SPF_BRENT": {"brent": (True, ["BREPUUS", "WB_BRENT", *others])},
                             "WB_US_GAS": {"us_gas": (True, ["NGHHUUS"])},
                             "BREPUUS": {"brent": (False, ["WB_BRENT", "ECB_SPF_BRENT", *others])},
                             "NGHHUUS": {"us_gas": (False, ["WB_US_GAS"])},
                             "AU_REQ_BRENT": {"brent": (True, ["BREPUUS", "WB_BRENT", "ECB_SPF_BRENT", "IMF_WEO_OIL"])},
                             "IMF_WEO_OIL": {"brent": (True, ["BREPUUS", "WB_BRENT", "ECB_SPF_BRENT", "AU_REQ_BRENT"])}}.items():
            with self.subTest(series):
                self.run_command("series", "off", series)
                self.assertEqual(self.forecasters(), {**everyone, **left})
                self.assertEqual((self.notice(series)["shown"], self.notice(series)["credit"]), (False, None))
                self.run_command("series", "on", series)
                self.assertEqual(self.forecasters(), everyone)

    def test_the_figures_entered_by_hand_are_published_as_approved_with_a_dated_credit(self):
        brent, = (price for price in json.loads(self.published()["forecasters.json"])["prices"] if price["id"] == "brent")
        lines = {f["series_id"]: f for f in brent["forecasters"]}
        for series, approved in APPROVED.items():
            with self.subTest(series):
                self.assertEqual(sorted((e["edition"], e["published_on"], g["year"], g["value"])
                                        for e in lines[series]["editions"] for g in e["figures"]), sorted(approved))
        imf = lines["IMF_WEO_OIL"]
        self.assertEqual((imf["counted"], imf["note"]),
                         (False, "The average of several crude oils, not Brent alone, so it is shown but not counted."))
        self.assertTrue(lines["AU_REQ_BRENT"]["counted"])
        self.assertEqual(self.notice("AU_REQ_BRENT")["credit"],
                         "Source: Department of Industry, Science and Resources, Office of the Chief Economist, Resources "
                         "and Energy Quarterly (December 2026). Licensed under CC BY 4.0.")
        self.assertEqual(self.notice("IMF_WEO_OIL")["credit"],
                         "Source: International Monetary Fund, World Economic Outlook (October 2026).")

    def test_a_field_of_the_comparison_that_is_not_in_its_format_or_a_forecaster_nobody_vouches_for_is_not_published(self):
        path = self.root / "bundles" / "two" / "forecasts" / "forecasters.json"
        good = json.loads(path.read_text())
        stranger = json.loads(path.read_text())
        stranger["prices"][0]["forecasters"][1]["series_id"] = "EXAMPLE_BANK"
        path.write_text(json.dumps(stranger))
        self.run_command("publish")
        self.assertEqual(self.forecasters()["brent"], (True, ["BREPUUS", "ECB_SPF_BRENT", "AU_REQ_BRENT", "IMF_WEO_OIL"]))
        good["prices"][0]["forecasters"][1]["editions"][0]["figures"][0]["named"] = 98.7654
        path.write_text(json.dumps(good))
        self.assertIn("forecasters.json cannot be read", self.run_command("publish"))
        self.assertNotIn("forecasters.json", self.published())
        self.assertIn("index.json", self.published())

    def us_rates(self):
        return next(part for part in json.loads(self.published()["rates.json"])["parts"] if part["country"] == "us")

    def test_the_us_rate_and_each_fed_projection_leave_their_own_block_alone(self):
        self.assertIn("to the statement of 18 March 2026", self.notice("FED_TARGET_RANGE")["credit"])
        self.assertIn("to the meeting of 18 March 2026", self.notice("FED_RATE_YEAR_END")["credit"])
        self.assertIn("to the meeting of 18 March 2026", self.notice("FED_PCE_Q4")["credit"])
        uk_before, us_before = (json.loads(self.published()["rates.json"])["parts"][0], self.us_rates())
        self.run_command("series", "off", "FED_RATE_YEAR_END")
        self.assertEqual(self.us_rates(), {**us_before, "projections": None})
        self.assertEqual(json.loads(self.published()["rates.json"])["parts"][0], uk_before)
        self.assertIsNotNone(self.us()["projections"])  # the PCE projections are another series
        self.run_command("series", "off", "FED_PCE_Q4")
        self.assertIsNone(self.us()["projections"])
        self.assertIsNotNone(self.us()["figures"])
        self.run_command("series", "off", "FED_TARGET_RANGE")
        self.assertEqual(self.us_rates(), {"country": "us", "rate": None, "projections": None})
        self.assertFalse(self.notice("FED_TARGET_RANGE")["shown"])
        self.assertEqual(json.loads(self.published()["report_2026_04.json"]), REPORT)  # not EIA's: its text stays

    def test_how_past_forecasts_did_goes_when_the_series_they_are_compared_with_is_off(self):
        projections, uk = self.us_rates()["projections"], json.loads(self.published()["rates.json"])["parts"][0]
        self.assertTrue(projections["accuracy"]["scored"])
        self.assertEqual(uk["forecasts"]["accuracy"]["why_not_scored"], RULES["HMT_BANK_RATE_Q4"].why_not_scored)
        self.run_command("series", "off", "FED_TARGET_RANGE")
        self.assertEqual(self.us_rates()["projections"], {**projections, "accuracy": None})
        self.run_command("series", "off", "IUDBEDR")
        self.assertIsNone(json.loads(self.published()["rates.json"])["parts"][0]["forecasts"]["accuracy"])
        outlook = self.us()["outlook"]
        self.assertTrue(outlook["accuracy"]["scored"])  # EIA's forecasts are compared with EIA's own later outlooks

    def test_nothing_the_us_rates_part_comes_to_hold_is_published_before_it_is_named(self):
        for name, blocks in (("rates.json", lambda us: (us, us["rate"], us["rate"]["values"][0], us["rate"]["year_ends"][0],
                                                        *self.projection_parts(us["projections"]))),
                             ("inflation.json", lambda us: self.projection_parts(us["projections"]))):
            path = self.root / "bundles" / "two" / "forecasts" / name
            data = json.loads(path.read_text())
            us = next(part for part in data["parts"] if part["country"] == "us")
            for held in blocks(us):
                held["later"] = 98.7654
            path.write_text(json.dumps(data))
        self.run_command("publish")
        self.assertEqual(self.everywhere("98.7654"), [])
        self.assertIsNotNone(self.us_rates()["projections"])
        self.assertIsNotNone(self.us()["projections"])

    def test_an_inflation_file_from_before_the_feds_projections_is_still_published(self):
        path = self.root / "bundles" / "two" / "forecasts" / "inflation.json"
        data = json.loads(path.read_text())
        del next(part for part in data["parts"] if part["country"] == "us")["projections"]
        path.write_text(json.dumps(data))
        self.run_command("publish")
        self.assertIsNone(self.us()["projections"])
        self.assertIsNotNone(self.us()["figures"])

    @staticmethod
    def projection_parts(projections):
        meeting, scored = projections["meetings"][0], projections["accuracy"]
        return (projections, projections["rule"], meeting, meeting["targets"][0], meeting["targets"][0]["median"], scored,
                scored["bands"][0])

    def test_switching_on_again_restores_every_file_as_it_was(self):
        before = self.pointer()
        files = [self.published(version) for version in before.values()]
        self.run_command("series", "off", "NGHHUUS", "RNGWHHD")
        self.assertTrue(set(before.values()).isdisjoint(self.pointer().values()))
        self.run_command("series", "on", "NGHHUUS", "RNGWHHD")
        self.assertEqual(self.pointer(), before)
        self.assertEqual([self.published(version) for version in before.values()], files)

    def test_a_publication_whose_bundle_is_gone_loses_the_values_too(self):
        previous = self.pointer()["previous"]
        shutil.rmtree(self.root / "bundles" / "one")
        os.utime(self.forecasts / previous, (1_000, 1_000))
        self.run_command("series", "off", "RNGWHHD")
        self.assertEqual([self.everywhere(value) for value in DAILY], [[], []])
        renamed = self.pointer()["previous"]
        self.assertEqual(json.loads(self.published(renamed)["documents.json"])["from"], "one")
        # Its 48 hours still count from when it was replaced, not from this command.
        self.assertEqual((self.forecasts / renamed).stat().st_mtime, 1_000)

    def test_with_a_damaged_pointer_an_old_publication_loses_the_values_too(self):
        previous = self.pointer()["previous"]
        os.utime(self.forecasts / previous, (1_000, 1_000))  # replaced long ago, yet a page may still be reading it
        (self.forecasts / POINTER).write_text("")
        self.run_command("series", "off", "RNGWHHD")
        self.assertEqual([self.everywhere(value) for value in DAILY], [[], []])

    def test_with_no_pointer_at_all_an_old_publication_loses_the_values_too(self):
        previous = self.pointer()["previous"]
        os.utime(self.forecasts / previous, (1_000, 1_000))  # replaced long ago, yet a page may still be reading it
        (self.forecasts / POINTER).unlink()
        self.run_command("series", "off", "RNGWHHD")
        self.assertEqual([self.everywhere(value) for value in DAILY], [[], []])

    def test_the_files_of_a_release_from_before_versions_lose_the_values_too(self):
        for name, content in self.published().items():  # as the release before versions left them, until cleared
            (self.forecasts / name).write_text(content)
        self.run_command("series", "off", "RNGWHHD")
        self.assertEqual([self.everywhere(value) for value in DAILY], [[], []])

    def test_a_release_that_takes_a_right_away_removes_the_publications_that_offered_it(self):
        before = self.pointer()
        for right in ("download", "show"):
            sources = json.loads(REGISTRY.read_text())
            next(series for source in sources["sources"] for series in source.get("series", ()) if series["id"] == "NGHHUUS")[right] = False
            registry = self.root / "sources.json"
            registry.write_text(json.dumps(sources))
            self.run_command("publish", registry=registry)
            with self.subTest(right):
                self.assertTrue(set(before.values()).isdisjoint(path.name for path in self.forecasts.iterdir()))
            self.run_command("publish")
            self.assertEqual(self.pointer(), before)

    def test_an_unknown_name_changes_nothing_and_lists_the_names_there_are(self):
        before = self.pointer()
        with self.assertRaises(SystemExit) as stopped, redirect_stderr(io.StringIO()) as said:
            self.run_command("series", "off", "RNGWHHD", "HENRYHUB")
        self.assertNotEqual(stopped.exception.code, 0)
        self.assertIn("HENRYHUB", said.getvalue())
        self.assertIn("RNGWHHD", said.getvalue())
        self.assertEqual(self.pointer(), before)
        self.assertFalse((self.root / DECISIONS).exists())

    def test_a_decision_whose_files_could_not_be_published_is_kept_and_reported(self):
        with patch("scripts.deploy.publish._write", side_effect=OSError("no disk space")), \
                self.assertRaises(SystemExit) as stopped, redirect_stderr(io.StringIO()) as said:
            self.run_command("series", "off", "RNGWHHD")
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("taken down until a publish succeeds", said.getvalue())
        self.assertEqual([self.everywhere(value) for value in DAILY], [[], []])  # fails closed
        self.run_command("publish")
        self.assertEqual(self.everywhere(DAILY[0]), [])

    def test_the_state_of_every_series_can_be_listed(self):
        self.run_command("series", "off", "RNGWHHD")
        said = self.run_command("series", "status")
        self.assertRegex(said, r"RNGWHHD +off")
        self.assertRegex(said, r"NGHHUUS +shown")


class ItHoldsTests(SeriesCase):
    def test_a_rollback_to_an_older_bundle_that_holds_the_values_does_not_bring_them_back(self):
        self.run_command("series", "off", "RNGWHHD")
        self.assertIn(DAILY[0], (self.root / "bundles/one/forecasts/NGHHUUS.json").read_text())
        self.run_command("rollback")
        self.assertEqual(json.loads(self.published()["documents.json"])["from"], "one")
        self.assertEqual(self.everywhere(DAILY[0]), [])
        self.assertEqual(permissions(self.root).withheld_publishers(), {"eia_news", "eia_steo", "eia_gas_storage", "eia_petroleum"})  # for the Assistant

    def test_each_daily_oil_price_leaves_every_publication_alone_and_a_rollback_does_not_bring_it_back(self):
        for daily, outlook, other in (("RBRTE", "BREPUUS", "RWTC"), ("RWTC", "WTIPUUS", "RBRTE")):
            with self.subTest(daily=daily):
                self.assertTrue(all(f"{daily}.json" in self.published(version) for version in self.pointer().values()))
                self.assertRegex(self.notice(daily)["credit"], "daily values through 1 April 2026$")
                self.run_command("series", "off", daily)
                for command in ("publish", "rollback"):
                    self.run_command(command)
                    self.assertEqual(list(self.public.rglob(f"{daily}.json")), [])
                    self.assertEqual(len(list(self.public.rglob(f"{other}.json"))), 2)
                    self.assertEqual(json.loads(self.published()[f"{outlook}.json"])["latest_observations"], [])
                self.run_command("switch", "two")
                self.run_command("series", "on", daily)

    def test_weekly_storage_leaves_the_estimated_months_too_and_the_outlooks_figures_stay(self):
        def storage():
            return json.loads(self.published()["NGWGPUS.json"])
        shown = storage()
        self.assertLess(shown["latest_observations"][0]["date"], "2026-03")  # a month EIA only estimates so far
        self.run_command("series", "off", "NW2_EPG0_SWO_R48_BCF")
        self.assertEqual(list(self.public.rglob("NW2_EPG0_SWO_R48_BCF.json")), [])
        self.assertEqual(storage(), {**shown, "latest_observations": [], "updated": {**shown["updated"], "observed_through": None}})

    def test_wti_is_published_before_its_daily_prices_are_collected_and_a_bundle_from_before_it_still_is(self):
        for version in ("one", "two"):
            files = self.root / "bundles" / version / "forecasts"
            (files / "RWTC.json").unlink()
            index, wti = (json.loads((files / name).read_text()) for name in ("index.json", "WTIPUUS.json"))
            wti["latest_observations"], wti["updated"]["observed_through"] = [], None
            (files / "WTIPUUS.json").write_text(json.dumps(wti))
            next(s for s in index["series"] if s["id"] == "WTIPUUS")["updated"]["observed_through"] = None
            if version == "one":  # built before WTI was tracked
                (files / "WTIPUUS.json").unlink()
                index["series"] = [s for s in index["series"] if s["id"] != "WTIPUUS"]
            (files / "index.json").write_text(json.dumps(index))
            write_cards(files, files.parent / "none")
        self.run_command("publish")
        self.assertIn("WTIPUUS.json", self.published())
        self.assertEqual((self.notice("RWTC")["shown"], self.notice("RWTC")["credit"]), (True, None))
        self.assertIn("(7 April 2026)", self.notice("WTIPUUS")["credit"])
        self.run_command("rollback")
        files = self.published()
        self.assertNotIn("WTIPUUS.json", files)
        self.assertNotIn("WTI", files["cards.json"])
        self.assertIn("BREPUUS", {card["series_id"] for card in json.loads(files["cards.json"])["cards"]})
        self.assertIsNone(self.notice("WTIPUUS")["credit"])

    def test_neither_do_a_new_bundle_nor_a_start_with_an_empty_public_folder(self):
        self.run_command("series", "off", "RNGWHHD")
        self.install("three")
        self.run_command("switch", "three")  # what a nightly run and a new bundle from the Mac both end with
        self.assertEqual(self.everywhere(DAILY[0]), [])
        shutil.rmtree(self.public)
        self.run_command("publish")  # every start of the server, so every deploy and restart
        self.assertEqual(self.everywhere(DAILY[0]), [])
        self.assertEqual(permissions(self.root).withheld_publishers(), {"eia_news", "eia_steo", "eia_gas_storage", "eia_petroleum"})

    def test_a_decision_that_cannot_be_read_counts_as_off_for_every_series(self):
        for damaged in ("", "{", "[]", "{}", '{"off": ["RNGWHHD"]}', '{"off": null}'):
            with self.subTest(damaged=damaged):
                (self.root / DECISIONS).write_text(damaged)
                self.run_command("publish")
                self.assertEqual([self.everywhere(value) for value in (MONTHLY, *DAILY)], [[], [], []])
                self.assertFalse([name for name in self.published() if name.startswith("NG")])
        # Switching one on again settles the others as off, rather than showing them all.
        self.run_command("series", "on", "BREPUUS")
        self.assertIn("BREPUUS.json", self.published())
        self.assertNotIn("NGHHUUS.json", self.published())

    def test_a_decision_the_server_may_not_open_counts_as_off(self):
        (self.root / DECISIONS).mkdir()
        self.run_command("publish")
        self.assertEqual(self.everywhere(MONTHLY), [])


class ListsOfPublicationsTests(SeriesCase):
    """A title can state a figure in words no rule would catch, so while any series is off neither the news list nor the
    new documents hold an item by EIA. The other publishers' stay."""

    def rebuild(self, name, **content):
        path = self.root / "bundles/two/forecasts" / name
        path.write_text(json.dumps({**json.loads(path.read_text()), **content}))
        return path

    def test_eias_items_leave_every_publication_at_once_and_come_back(self):
        before = self.pointer()
        files = [self.published(version) for version in before.values()]
        self.assertEqual(self.lists(), (NEWS_LIST, DOCUMENTS))
        self.run_command("series", "off", "RBRTE")  # no title is about Brent: it does not matter which series it is
        self.assertTrue(all(self.pointer().values()))
        for version in self.pointer().values():
            self.assertEqual(self.lists(version), (OTHER_NEWS, OTHER_DOCUMENTS))
        self.run_command("series", "on", "RBRTE")
        self.assertEqual([self.published(version) for version in before.values()], files)

    def test_they_stay_out_through_a_rollback_a_new_bundle_and_a_start(self):
        self.run_command("series", "off", "RNGWHHD")
        self.run_command("rollback")
        self.assertEqual(json.loads(self.published()["documents.json"])["from"], "one")
        self.assertEqual(self.lists(), (OTHER_NEWS, OTHER_DOCUMENTS))
        self.install("three")
        self.run_command("switch", "three")  # what a nightly run and a new bundle from the Mac both end with
        self.assertEqual(json.loads(self.published()["documents.json"])["from"], "three")
        self.assertEqual(self.lists(), (OTHER_NEWS, OTHER_DOCUMENTS))
        shutil.rmtree(self.public)
        self.run_command("publish")  # every start of the server, so every deploy and restart
        self.assertEqual(self.lists(), (OTHER_NEWS, OTHER_DOCUMENTS))

    def test_a_publication_whose_bundle_is_gone_goes_on_saying_what_was_left_out(self):
        shutil.rmtree(self.root / "bundles" / "one")
        self.run_command("series", "off", "RNGWHHD")
        self.run_command("series", "off", "RBRTE")  # reads the lists it left the time before
        self.assertEqual(self.lists(self.pointer()["previous"]), (OTHER_NEWS, OTHER_DOCUMENTS))

    def test_a_decision_that_cannot_be_read_leaves_them_out(self):
        (self.root / DECISIONS).write_text("{")
        self.run_command("publish")
        self.assertEqual(self.lists(), (OTHER_NEWS, OTHER_DOCUMENTS))

    def test_a_list_without_eias_items_is_published_as_it_was_built(self):
        files = [self.rebuild("news.json", new=[], recent=OTHER_NEWS["recent"]), self.rebuild("documents.json", publishers=[])]
        self.run_command("series", "off", "RNGWHHD")
        for path in files:
            self.assertEqual(self.published()[path.name], path.read_text())

    def test_a_list_that_cannot_be_read_is_not_published(self):
        folder = self.root / "bundles/two/forecasts"
        for name, other, shapes in (
                ("news.json", "documents.json", ("[", "[]", '{"new": []}', '{"new": [{"title": "$3"}], "recent": []}',
                                                 '{"new": [null], "recent": []}', '{"new": {"a": 1}, "recent": []}')),
                ("documents.json", "news.json", ("[", "[]", "{}", '{"publishers": [{"documents": []}]}', '{"publishers": null}'))):
            good = (folder / name).read_text()
            for damaged in shapes:
                with self.subTest(name=name, damaged=damaged):
                    (folder / name).write_text(damaged)
                    self.run_command("series", "off", "RNGWHHD")
                    self.assertNotIn(name, self.published())
                    self.assertIn(other, self.published())
            (folder / name).write_text(good)

    def registry_without(self, *publishers):
        """The registry of a release in which these publishers are no longer public."""
        data = json.loads(REGISTRY.read_text())
        for source in data["sources"]:
            if source["id"] in publishers:
                source["public_index"] = False
        registry = self.root / "sources.json"
        registry.write_text(json.dumps(data))
        return registry

    def test_a_publisher_that_is_no_longer_public_leaves_every_publication_at_once(self):
        before = self.pointer()
        files = [self.published(version) for version in before.values()]
        self.run_command("publish", registry=self.registry_without("ofgem"))
        self.assertTrue(all(self.pointer().values()))
        for version in self.pointer().values():  # nothing says EIA's were left out: they are there
            self.assertEqual(self.lists(version), ({"new": NEWS_LIST["new"][:1], "recent": NEWS_LIST["recent"]},
                                                   {"publishers": DOCUMENTS["publishers"][:1]}))
        self.assertEqual(self.everywhere("Price cap rises"), [])
        self.assertTrue(set(before.values()).isdisjoint(path.name for path in self.forecasts.iterdir()))
        self.run_command("publish")
        self.assertEqual([self.published(version) for version in before.values()], files)

    def test_a_publisher_that_is_no_longer_public_stays_out_while_eias_items_are_left_out_too(self):
        self.run_command("series", "off", "RNGWHHD", registry=self.registry_without("ofgem"))
        self.assertEqual(self.lists(), ({**OTHER_NEWS, "new": []}, {**OTHER_DOCUMENTS, "publishers": []}))

    def test_an_eia_source_added_later_is_recognised_and_one_nobody_can_place_counts_as_eias(self):
        data = json.loads(REGISTRY.read_text())
        news = next(source for source in data["sources"] if source["id"] == "eia_news")
        # Nothing in its names or credit says EIA. Its address does, which its collector could not work without.
        data["sources"].append({**news, "id": "weekly", "publisher": "Weekly storage report", "credit": "Source: the agency",
                                "terms_url": "", "access": [{"role": "Report", "url": "https://ir.eia.gov/ngs/ngs.html"}]})
        data["sources"].append({**news, "id": "no_address", "terms_url": None, "access": []})
        data["sources"].append({**news, "id": "no_host", "terms_url": "www.eia.gov/about", "access": []})
        registry = self.root / "sources.json"
        registry.write_text(json.dumps(data))
        sources = ("weekly", "no_address", "no_host", "unregistered")
        items, groups = [listed(each, "Stocks fell") for each in sources], [{"id": each, "documents": [NEWS]} for each in sources]
        known = [{"id": each, "documents": [NEWS]} for each in sources[:-1]]  # no entry says the last may be shown
        self.rebuild("news.json", new=items)
        self.rebuild("documents.json", publishers=[*groups, OFGEM])
        self.run_command("publish", registry=registry)
        self.assertEqual([self.lists()[0]["new"], self.lists()[1]["publishers"]], [items[:-1], [*known, OFGEM]])
        self.run_command("series", "off", "RNGWHHD", registry=registry)
        self.assertEqual(self.lists(), ({**OTHER_NEWS, "new": []}, OTHER_DOCUMENTS))

    def test_the_registrys_own_sources_are_told_apart(self):
        known = {source["id"] for source in json.loads(REGISTRY.read_text())["sources"]}
        self.assertEqual(known - permissions().not_eia, {each for each in known if each.startswith("eia_")})


class DamagedFileTests(SeriesCase):
    def test_a_damaged_file_is_left_out_and_does_not_stop_the_switch(self):
        files = self.root / "bundles/two/forecasts"
        for name, damaged in (("index.json", '{"series": [{"label": "no id"}]}'), ("cards.json", '{"cards": [1]}'),
                              ("documents.json", "[")):
            (files / name).write_text(damaged)
        said = self.run_command("series", "off", "RNGWHHD")
        self.assertIn("cards.json cannot be read", said)
        self.assertEqual([self.everywhere(value) for value in DAILY], [[], []])
        self.assertTrue({"index.json", "cards.json", "documents.json"}.isdisjoint(self.published()))

    def test_a_damaged_file_of_daily_values_is_left_out_and_the_rest_is_published(self):
        path = self.root / "bundles/two/forecasts/RNGWHHD.json"
        good = json.loads(path.read_text())
        for damaged in ({k: v for k, v in good.items() if k != "values"}, {**good, "values": []},
                        {**good, "series": {**good["series"], "id": "RBRTE"}}, {**good, "observed_through": "2026-02-31"}):
            path.write_text(json.dumps(damaged))
            self.assertIn("RNGWHHD.json cannot be read", self.run_command("publish"))
            self.assertNotIn("RNGWHHD.json", self.published())
            self.assertIn("NGHHUUS.json", self.published())


class RegistryTests(SeriesCase):
    def registry(self, change):
        """A copy of the registry with every series entry passed to `change`, which may return None to drop it."""
        data = json.loads(REGISTRY.read_text())
        for source in data["sources"]:
            if "series" in source:
                source["series"] = [kept for entry in source["series"] if (kept := change(entry))]
        path = self.root / "sources.json"
        path.write_text(json.dumps(data))
        return path

    def test_every_series_the_site_publishes_has_an_entry_with_its_credit_and_permissions(self):
        allowed = permissions()
        self.assertEqual(set(allowed.terms), {s.code for s in SERIES} | {f.api_series for f in FEEDS}
                         | {f.series for f in FORECASTERS if f.source in {t.source for t in allowed.terms.values()}}
                         | {UK_CPI, UK_FORECASTS[1], US_CPI, US_OUTLOOK, US_PCE, US_PCE_CORE, rates.BANK_RATE, rates.UK_FORECASTS[1],
                            rates.US_RATE, fed_projections.RATE, fed_projections.PCE})
        self.assertEqual({t.explorer_series: t.id for t in allowed.terms.values() if t.explorer_series},
                         {f.series_id: f.api_series for f in FEEDS})
        for series in SERIES:
            self.assertEqual(allowed.terms[series.code].label, series.label)

    def test_a_series_with_no_entry_or_an_incomplete_one_is_not_published(self):
        for change in (lambda e: None if e["id"] == "RNGWHHD" else e,
                       lambda e: {**e, "credit": " "} if e["id"] == "RNGWHHD" else e,
                       lambda e: {**e, "show": "yes"} if e["id"] == "RNGWHHD" else e,
                       lambda e: {k: v for k, v in e.items() if e["id"] != "RNGWHHD" or k != "model"}):
            self.run_command("publish", registry=self.registry(change))
            self.assertEqual(self.everywhere(DAILY[0]), [])
            self.assertIn("NGHHUUS.json", self.published())
        self.run_command("publish", registry=self.registry(lambda e: None if e["id"] == "NGHHUUS" else e))
        self.assertEqual(self.everywhere(MONTHLY), [])

    def test_no_report_text_is_published_while_a_series_may_not_be_quoted(self):
        self.run_command("publish", registry=self.registry(lambda e: {**e, "quote": e["id"] != "NGHHUUS"}))
        self.assertEqual(json.loads(self.published()["report_2026_04.json"]), {})
        self.assertIn("NGHHUUS.json", self.published())

    def offered(self):
        """Which cards offer an investigation or link a prepared explanation."""
        return [(card["series_id"], card["investigation"] is not None, card.get("explanation_ref"))
                for card in json.loads(self.published()["cards.json"])["cards"]]

    def test_no_card_offers_an_investigation_or_explanation_while_a_series_may_not_be_given_to_the_model(self):
        path = self.root / "bundles/two/forecasts/cards.json"
        cards = json.loads(path.read_text())
        path.write_text(json.dumps({**cards, "cards": [{**card, "explanation_ref": "saved"} for card in cards["cards"]]}))
        self.run_command("publish")
        before = self.offered()
        self.assertTrue(all(investigation and ref for _, investigation, ref in before))
        self.run_command("publish", registry=self.registry(lambda e: {**e, "model": e["id"] != "NGHHUUS"}))
        # Its numbers may still be shown, so its card stays, as every other series' does.
        self.assertEqual(self.offered(), [(series, False, None) for series, _, _ in before])
        self.run_command("series", "off", "BREPUUS")
        # WTI's cards take the places of Brent's, which shared them.
        offered = self.offered()
        self.assertEqual(sorted(series for series, _, _ in offered),
                         sorted("WTIPUUS" if series == "BREPUUS" else series for series, _, _ in before))
        self.assertTrue(all((investigation, ref) == (False, None) for _, investigation, ref in offered))
        self.run_command("series", "on", "BREPUUS")
        self.assertEqual(self.offered(), before)

    def test_another_publishers_series_leaves_eias_report_text_and_the_investigations_whether_it_is_on_or_off(self):
        before = self.published()
        registry = registry_with_another_publishers_series(self.root)
        for arguments in (["publish"], ["series", "off", "UK_FORECAST"]):
            self.run_command(*arguments, registry=registry)
            files = self.published()
            for name in ("report_2026_04.json", "documents.json", "cards.json"):
                self.assertEqual(files[name], before[name], (arguments, name))
        self.run_command("series", "off", "RNGWHHD", registry=registry)
        self.assertEqual(json.loads(self.published()["report_2026_04.json"]), {})

    def test_the_daily_prices_carry_the_dated_credit_and_the_registry_names_refinitiv(self):
        self.assertEqual(self.notice("RNGWHHD"), {
            "id": "RNGWHHD", "label": "Daily Henry Hub natural gas spot price", "explorer_series": "NGHHUUS",
            "shown": True, "download": False,
            "credit": "Source: U.S. Energy Information Administration (EIA), daily values through 2 April 2026"})
        self.assertIn("Short-Term Energy Outlook (7 April 2026)", self.notice("NGHHUUS")["credit"])
        entries = {e["id"]: e for s in json.loads(REGISTRY.read_text())["sources"] for e in s.get("series", ())}
        for price in ("RNGWHHD", "RBRTE"):
            self.assertIn("Refinitiv", entries[price]["note"])

    def test_the_credit_is_dated_by_the_daily_file_when_an_edition_already_records_the_newest_days_month(self):
        files = self.root / "bundles/two/forecasts"
        index = json.loads((files / "index.json").read_text())
        for series in index["series"]:
            series["updated"]["observed_through"] = None
        (files / "index.json").write_text(json.dumps(index))
        self.run_command("publish")
        self.assertRegex(self.notice("RNGWHHD")["credit"], "daily values through 2 April 2026$")

    def test_what_is_not_withheld_is_published_exactly_as_it_was_built(self):
        built = self.root / "bundles/two/forecasts"
        for name, text in self.published().items():
            self.assertTrue(is_public(name))
            if name not in ("series.json", "cards.json"):  # the cards keep one oil price a year
                self.assertEqual(text, (built / name).read_text())
        self.assertEqual(problems_in_series_file(json.loads((FIXTURES / "BREPUUS.json").read_text()),
                                                 json.loads(self.published()["index.json"])), [])


if __name__ == "__main__":
    unittest.main()
