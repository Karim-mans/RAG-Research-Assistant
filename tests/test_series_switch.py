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
from scripts.economy.inflation import UK_CPI, UK_FORECASTS, US_CPI, US_OUTLOOK
from scripts.forecasts.cards import write_cards
from scripts.forecasts.file_format import problems_in_index, problems_in_series_file
from scripts.forecasts.series import SERIES
from scripts.ingestion.collectors.eia_api import FEEDS
from scripts.sources.permissions import DECISIONS, permissions
from scripts.sources.registry import REGISTRY

FIXTURES = Path(__file__).resolve().parents[1] / "web" / "src" / "forecast" / "fixtures"
# Values put into the bundles that no other series holds: two daily Henry Hub prices, and a monthly forecast of it.
UK_RATE, UK_AVERAGE = "3.1417", "2.7183"  # UK inflation in one month, and an average forecast of it
DAILY, MONTHLY = ("3.1877", "3.0655"), "3.8722"
REPORT = {"P1.page-1": "The Henry Hub spot price averages $3.8722 this year.", "P1.page-2": "Brent averages $70 a barrel.",
          "P1.page-3": "Gas-fired plants then pay $3.8722/MMBtu by winter."}  # about generation, yet it holds the price
NEWS = {"title": "Gas in April", "url": "https://www.eia.gov/a", "published_on": None, "summary": "It costs $3.8722."}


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
        (files / "report_2026_04.json").write_text(json.dumps(REPORT))
        write_cards(files, directory / "none")
        (files / "documents.json").write_text(json.dumps(
            {"format": "new-documents/1", "collected_on": f"2026-04-0{len(version)}", "publishers": [{"id": "eia_news", "documents": [NEWS]}],
             "from": version}))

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

    def notice(self, series_id):
        return next(s for s in json.loads(self.published()["series.json"])["series"] if s["id"] == series_id)


class SwitchOffTests(SeriesCase):
    def test_daily_prices_leave_the_explorers_files_of_the_current_and_the_previous_publication(self):
        self.assertEqual([self.everywhere(value) for value in DAILY], [["NGHHUUS.json"]] * 2)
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
            self.assertNotEqual(json.loads(files["BREPUUS.json"])["latest_observations"], [])
        self.assertFalse(self.notice("RNGWHHD")["shown"])

    def test_an_outlook_series_leaves_its_own_file_the_cards_and_the_report_text_about_it(self):
        self.assertEqual(self.everywhere(MONTHLY), ["NGHHUUS.json", "cards.json", "documents.json", "report_2026_04.json"])
        self.run_command("series", "off", "NGHHUUS")
        self.assertEqual([self.everywhere(value) for value in (MONTHLY, *DAILY)], [[], [], []])
        files = self.published()
        self.assertNotIn("NGHHUUS.json", files)
        self.assertEqual(json.loads(files["report_2026_04.json"]), {})
        self.assertEqual(json.loads(files["documents.json"])["publishers"][0]["documents"], [{**NEWS, "summary": None}])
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
        outlook = self.us()["outlook"]
        self.run_command("series", "off", "CUUR0000SA0")
        self.assertEqual(self.us(), {"country": "us", "figures": None, "outlook": outlook})
        self.assertFalse(self.notice("CUUR0000SA0")["shown"])
        files = self.published()
        for name in set(before) - {"inflation.json", "series.json"}:
            self.assertEqual(files[name], before[name], name)

    def test_eias_price_index_leaves_the_inflation_file_and_its_report_text_goes_as_for_any_eia_series(self):
        figures = self.us()["figures"]
        self.run_command("series", "off", "CICPIUS")
        self.assertEqual(self.us(), {"country": "us", "figures": figures, "outlook": None})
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
        for held in (us, us["figures"], us["figures"]["values"][0], us["outlook"], us["outlook"]["values"][0],
                     us["outlook"]["values"][0]["index"]):
            held["later"] = 98.7654
        path.write_text(json.dumps(data))
        self.run_command("publish")
        self.assertEqual(self.everywhere("98.7654"), [])
        self.assertIsNotNone(self.us()["outlook"])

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

    def test_neither_do_a_new_bundle_nor_a_start_with_an_empty_public_folder(self):
        self.run_command("series", "off", "RNGWHHD")
        self.install("three")
        self.run_command("switch", "three")  # what a nightly run and a new bundle from the Mac both end with
        self.assertEqual(self.everywhere(DAILY[0]), [])
        shutil.rmtree(self.public)
        self.run_command("publish")  # every start of the server, so every deploy and restart
        self.assertEqual(self.everywhere(DAILY[0]), [])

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
                         | {UK_CPI, UK_FORECASTS[1], US_CPI, US_OUTLOOK})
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

    def test_a_card_offers_no_investigation_of_a_series_the_model_may_not_be_given(self):
        self.run_command("publish", registry=self.registry(lambda e: {**e, "model": e["id"] != "NGHHUUS"}))
        for card in json.loads(self.published()["cards.json"])["cards"]:
            self.assertEqual(card["investigation"] is None, card["series_id"] == "NGHHUUS")

    def test_the_daily_prices_carry_the_dated_credit_and_the_registry_names_refinitiv(self):
        self.assertEqual(self.notice("RNGWHHD"), {
            "id": "RNGWHHD", "label": "Daily Henry Hub natural gas spot price", "explorer_series": "NGHHUUS",
            "shown": True, "download": False,
            "credit": "Source: U.S. Energy Information Administration (EIA), daily values through 2 April 2026"})
        self.assertIn("Short-Term Energy Outlook (7 April 2026)", self.notice("NGHHUUS")["credit"])
        entries = {e["id"]: e for s in json.loads(REGISTRY.read_text())["sources"] for e in s.get("series", ())}
        for price in ("RNGWHHD", "RBRTE"):
            self.assertIn("Refinitiv", entries[price]["note"])

    def test_what_is_not_withheld_is_published_exactly_as_it_was_built(self):
        built = self.root / "bundles/two/forecasts"
        for name, text in self.published().items():
            self.assertTrue(is_public(name))
            if name != "series.json":
                self.assertEqual(text, (built / name).read_text())
        self.assertEqual(problems_in_series_file(json.loads((FIXTURES / "BREPUUS.json").read_text()),
                                                 json.loads(self.published()["index.json"])), [])


if __name__ == "__main__":
    unittest.main()
