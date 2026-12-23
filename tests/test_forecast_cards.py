"""Number cards built from checked Explorer files, with no search or network."""
import json
from urllib.parse import parse_qs, urlsplit
import unittest

from scripts.forecasts import build_forecast_values
from scripts.deploy.permitted import permitted
from scripts.forecasts.cards import investigation_key, link_explanations, write_cards
from scripts.forecasts.investigation import Change, prepare
from scripts.sources.permissions import Permissions, series_terms
from scripts.sources.registry import publishers_besides_eia
from tests import test_forecast_files as fixtures
from tests.test_forecast_changes import values
from tests.test_forecast_values import steo_workbook


class CardTests(unittest.TestCase):
    setUp = fixtures.SeriesFileTests.setUp
    save = fixtures.SeriesFileTests.save
    written = fixtures.SeriesFileTests.written

    def add(self, month, day, **overrides):
        rows = values(NGHHUUS=overrides.pop("NGHHUUS", [100.] * 36), **overrides)
        raw = steo_workbook(month, "2025-12", first="2025-12", months=37,
                            values={code: [1.] + row for code, row in rows.items()})
        self.save(month, day, raw)

    def build(self):
        build_forecast_values(self.db)
        self.written("index.json")
        return write_cards(self.out, self.out.parent / "current")

    def test_rank_absolute_moves_link_to_the_cells_and_keep_only_two_years(self):
        self.add("2026-01", "2026-01-10", ELCOTWH=[100.] * 36, NGWGPUS=[100.] * 36)
        self.add("2026-02", "2026-02-10", NGHHUUS=[102.] * 12 + [96.] * 12 + [500.] * 12,
                 ELCOTWH=[103.] * 12 + [100.] * 24, NGWGPUS=[100.] * 11 + [90.] + [100.] * 24)
        cards = self.build()
        self.assertEqual([(c["series_id"], c["year"], c["percent"]) for c in cards],
                         [("NGWGPUS", "2026", -10), ("NGHHUUS", "2027", -4), ("ELCOTWH", "2026", 3)])
        self.assertEqual(cards[2]["to_value"], 1236)
        investigation = dict(cards[0]["investigation"])
        shown = investigation.pop("expected_cells")
        self.assertEqual(investigation, {"series_id": "NGWGPUS", "target_period": "2026-12",
                                         "from_edition": "2026-01", "to_edition": "2026-02",
                                         "kind": "revision", "expected_cutoff": "2026-02-10"})
        # The card carries the same two cells the investigation API checks, so a current card is never turned away.
        checked = prepare(self.db, Change(**{k: v for k, v in investigation.items() if k != "expected_cutoff"}))
        self.assertEqual(shown, [{k: getattr(f, k) for k in ("released_on", "file_name", "sheet", "cell", "value")}
                                 for f in checked.figures])
        self.assertEqual(investigation["expected_cutoff"], checked.cutoff)
        self.assertEqual(cards[1]["investigation"]["target_period"], "2027-01")
        card = cards[1]
        self.assertEqual(card["released_on"], "2026-02-10")
        self.assertEqual(card["parts"]["revision"], -4)
        self.assertEqual(parse_qs(urlsplit(card["explorer"]).query),
                         {"series": ["NGHHUUS"], "edition": ["2026-02"], "overlays": ["2026-01"],
                          "from": ["2027"], "to": ["2027"]})
        self.assertEqual(len(card["chart"]), 2)
        self.assertEqual(len(card["chart"][0]["points"]), 12)
        self.assertTrue(card["chart"][0]["points"][0]["cell"])
        self.assertIsNone(card["explanation_ref"])
        first = (self.out / "cards.json").read_bytes()
        write_cards(self.out, self.out.parent / "current")
        self.assertEqual(first, (self.out / "cards.json").read_bytes())

    def published(self, *off):
        """The cards.json a visitor gets with these series switched off."""
        files = permitted({"cards.json": (self.out / "cards.json").read_bytes()}, Permissions(series_terms(), frozenset(off), publishers_besides_eia()))
        return json.loads(files["cards.json"])

    def oil(self, brent, wti):
        """Brent and WTI at 100 in January's edition, then at these values for 2026 and 2027."""
        self.add("2026-01", "2026-01-10", BREPUUS=[100.] * 36, WTIPUUS=[100.] * 36)
        self.add("2026-02", "2026-02-10", BREPUUS=[brent[0]] * 12 + [brent[1]] * 24, WTIPUUS=[wti[0]] * 12 + [wti[1]] * 24)
        self.build()

    def oil_cards(self, *off):
        return [(c["headline"], c.get("pair", {}).get("headline")) for c in self.published(*off)["cards"]]

    def test_the_two_oil_prices_take_one_place_a_year_the_larger_move_naming_the_other(self):
        self.oil(brent=(110., 95.), wti=(105., 92.))
        self.assertEqual(self.oil_cards(), [
            ("Brent crude oil spot price 2026 average up 10.0%", "WTI 2026 average up 5.0%"),
            ("WTI crude oil spot price 2027 average down 8.0%", "Brent 2027 average down 5.0%")])

    def test_the_other_is_named_in_its_own_direction_and_below_the_size_a_card_needs(self):
        self.oil(brent=(110., 100.03), wti=(99.95, 104.))
        self.assertEqual(self.oil_cards(), [
            ("Brent crude oil spot price 2026 average up 10.0%", "WTI 2026 average down less than 0.1%"),
            ("WTI crude oil spot price 2027 average up 4.0%", "Brent 2027 average up less than 0.1%")])

    def test_equal_moves_show_brent(self):
        self.oil(brent=(110., 100.), wti=(90., 100.))
        self.assertEqual(self.oil_cards(), [("Brent crude oil spot price 2026 average up 10.0%", "WTI 2026 average down 10.0%")])

    def test_a_price_whose_other_is_unchanged_or_missing_stands_alone(self):
        self.add("2026-01", "2026-01-10", BREPUUS=[100.] * 36, WTIPUUS=[None] * 36)
        self.add("2026-02", "2026-02-10", BREPUUS=[110.] * 36, WTIPUUS=[130.] * 36)
        self.add("2026-03", "2026-03-10", BREPUUS=[110.] * 36, WTIPUUS=[150.] * 36)
        self.build()
        self.assertEqual({headline for headline, _ in self.oil_cards()}, {
            "WTI crude oil spot price 2026 average up 15.4%", "WTI crude oil spot price 2027 average up 15.4%"})
        self.assertNotIn("pair", self.published()["cards"][0])
        self.db.execute("DELETE FROM source_assets WHERE url LIKE '%mar26%'")  # February is the newest: no WTI before it
        self.out = self.out.with_name("february")
        self.build()
        self.assertEqual([c["series_id"] for c in self.published()["cards"]], ["BREPUUS"] * 2)
        self.assertNotIn("pair", self.published()["cards"][0])

    def test_switched_off_the_shown_one_gives_its_place_to_the_other_if_that_moved_enough(self):
        self.oil(brent=(110., 110.), wti=(105., 101.))
        shown = self.published("BREPUUS")
        self.assertEqual([c["headline"] for c in shown["cards"]], ["WTI crude oil spot price 2026 average up 5.0%"])
        self.assertEqual(shown["withheld"], ["Brent crude oil spot price"])
        self.assertNotIn("Brent", json.dumps(shown["cards"]))

    def test_switched_off_the_named_one_leaves_no_trace_in_the_card(self):
        self.oil(brent=(110., 110.), wti=(105., 101.))
        cards = self.published("WTIPUUS")["cards"]
        self.assertEqual([c["series_id"] for c in cards], ["BREPUUS"] * 2)
        self.assertNotIn("WTI", json.dumps(cards))
        # Its own 5% card would not have been shown beside Brent's, so nothing is said to be left out.
        self.assertNotIn("withheld", self.published("WTIPUUS"))
        self.assertEqual(self.published("BREPUUS", "WTIPUUS")["withheld"],
                         ["Brent crude oil spot price", "WTI crude oil spot price"])
        # The bundle keeps both, so that switching it on again restores them.
        self.assertEqual([c["pair"]["headline"] for c in self.published()["cards"]],
                         ["WTI 2026 average up 5.0%", "WTI 2027 average up 1.0%"])

    def test_cards_written_before_there_were_pairs_are_published_as_they_are(self):
        self.oil(brent=(110., 110.), wti=(100., 100.))
        before = (self.out / "cards.json").read_bytes()
        self.assertNotIn(b"pair", before)
        self.assertEqual(permitted({"cards.json": before}, Permissions(series_terms(), frozenset(), publishers_besides_eia()))["cards.json"], before)

    def test_an_explanation_is_linked_only_to_the_month_and_cells_it_explains(self):
        self.add("2026-01", "2026-01-10")
        self.add("2026-02", "2026-02-10", NGHHUUS=[110.] * 36)
        first, second = [c["investigation"] for c in self.build()]
        self.assertEqual((first["target_period"], second["target_period"]), ("2026-01", "2027-01"))
        cards_file = self.out / "cards.json"
        unlinked = cards_file.read_bytes()
        # The same annual card, another month or a re-read cell: not what the saved answer explains.
        other_month = {**first, "target_period": "2026-02"}
        other_cell = {**first, "expected_cells": [first["expected_cells"][0], {**first["expected_cells"][1], "value": 111.}]}
        link_explanations(self.out, {investigation_key(other_month): "wrong", investigation_key(other_cell): "wrong"})
        self.assertEqual(cards_file.read_bytes(), unlinked)
        link_explanations(self.out, {investigation_key(first): "saved-id"})
        self.assertEqual([c["explanation_ref"] for c in json.loads(cards_file.read_text())["cards"]], ["saved-id", None])

    def test_exact_decimal_boundary_and_zero_denominator(self):
        self.add("2026-01", "2026-01-10", NGHHUUS=[3.5] * 24 + [0.] * 12, BREPUUS=[0.] * 36)
        self.add("2026-02", "2026-02-10", NGHHUUS=[3.43] * 12 + [3.570001] * 24)
        self.assertEqual([(c["series_id"], c["year"]) for c in self.build()], [("NGHHUUS", "2027")])

    def test_reissue_uses_publication_order(self):
        self.add("2026-01", "2026-01-10")
        self.add("2026-02", "2026-04-10", NGHHUUS=[110.] * 36)
        self.add("2026-03", "2026-03-10", NGHHUUS=[140.] * 36)
        cards = self.build()
        self.assertEqual([(c["from_edition"], c["to_edition"]) for c in cards], [("2026-01", "2026-02")] * 2)

    def test_missing_series_never_bridges_a_gap(self):
        self.add("2026-01", "2026-01-10")
        self.add("2026-02", "2026-02-10", NGHHUUS=[110.] * 36)
        self.add("2026-03", "2026-03-10", NGHHUUS=[140.] * 36)
        build_forecast_values(self.db)
        self.db.execute("DELETE FROM forecast_values WHERE series_id='NGHHUUS' AND edition='2026-02'")
        self.written("index.json")
        self.assertEqual(write_cards(self.out, self.out.parent / "current"), [])

    def test_first_build_and_repeat_are_not_new(self):
        self.add("2026-01", "2026-01-10")
        self.add("2026-02", "2026-02-10", NGHHUUS=[110.] * 36)
        cards = self.build()
        self.assertFalse(cards[0]["new_today"])
        current = self.out.parent / "current"
        current.mkdir()
        index = json.loads((self.out / "index.json").read_text())
        (current / "index.json").write_text(json.dumps({"editions": index["editions"][:1]}))
        self.assertTrue(write_cards(self.out, current)[0]["new_today"])
        (current / "index.json").write_text(json.dumps(index))
        self.assertFalse(write_cards(self.out, current)[0]["new_today"])
