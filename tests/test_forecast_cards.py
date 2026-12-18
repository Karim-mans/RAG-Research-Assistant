"""Number cards built from checked Explorer files, with no search or network."""
import json
from urllib.parse import parse_qs, urlsplit
import unittest

from scripts.forecasts import build_forecast_values
from scripts.forecasts.cards import investigation_key, link_explanations, write_cards
from scripts.forecasts.investigation import Change, prepare
from tests import test_forecast_files as fixtures
from tests.test_forecast_changes import values
from tests.test_forecast_values import steo_workbook


class CardTests(unittest.TestCase):
    setUp = fixtures.SeriesFileTests.setUp
    save = fixtures.SeriesFileTests.save
    written = fixtures.SeriesFileTests.written

    def test_only_advertise_investigation_when_the_endpoint_is_registered(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from api.forecasts import mount_forecasts

        self.out.mkdir(exist_ok=True)
        (self.out / "cards.json").write_text("{}")
        app = FastAPI()
        mount_forecasts(app, self.out)
        with TestClient(app) as client:
            path = "/api/forecasts/cards.json"
            self.assertNotIn("X-Investigations", client.get(path).headers)

            @app.post("/api/investigations")
            def investigate():
                return {}

            self.assertEqual(client.get(path).headers["X-Investigations"], "available")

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
