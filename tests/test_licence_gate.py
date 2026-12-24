"""The licence gate: the registry's licence fields decide which sources run on the server and appear publicly."""

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from scripts.ingestion.cli import SOURCES, main, refresh
from scripts.sources.registry import LicenceError, briefing_outlets, briefing_publishers, official_publishers, public_publishers, sources


ROOT = Path(__file__).resolve().parents[1]


def write_registry(root, *sources):
    path = Path(root) / "sources.json"
    path.write_text(json.dumps({"sources": list(sources)}))
    return path


def licensed(source_id, public=True):
    return {"id": source_id, "licence": "Public domain", "credit": f"Source: {source_id}", "public_index": public}


class RegistryTests(unittest.TestCase):
    def test_every_collected_source_records_its_licence_credit_and_public_display(self):
        sources = {source["id"]: source for source in json.loads((ROOT / "sources.json").read_text())["sources"]}
        for source_id in SOURCES:
            entry = sources[source_id]
            self.assertTrue(entry.get("licence", "").strip(), source_id)
            self.assertTrue(entry.get("credit", "").strip(), source_id)
            self.assertIsInstance(entry.get("public_index"), bool, source_id)

    def test_every_source_says_whether_its_publisher_is_official_and_one_that_does_not_is_not(self):
        for entry in sources():
            self.assertIsInstance(entry.get("official"), bool, entry["id"])
        self.assertEqual({entry["id"] for entry in sources()} - official_publishers(),
                         {"clew", "eco", "carbon", "gdelt", "guardian", "reuters"})

    def test_a_briefing_may_draw_on_a_marked_outlet_without_making_it_official(self):
        self.assertEqual(briefing_outlets(), {"clew"})
        self.assertNotIn("clew", official_publishers())
        self.assertEqual(briefing_publishers(), (official_publishers() & public_publishers()) | {"clew"})
        with tempfile.TemporaryDirectory() as tmp:
            path = write_registry(tmp, {**licensed("a"), "official": True}, {**licensed("b"), "official": False},
                                  licensed("c"), {**licensed("d"), "official": "yes"})
            self.assertEqual(official_publishers(path), {"a"})

    def test_the_bank_of_england_is_kept_out_by_its_registry_entry(self):
        self.assertNotIn("boe", public_publishers(ROOT / "sources.json"))

    def test_carbon_briefs_licence_is_recorded_and_its_text_stays_out_of_the_public_index(self):
        carbon = next(s for s in json.loads((ROOT / "sources.json").read_text())["sources"] if s["id"] == "carbon")
        self.assertEqual(carbon["licence"], "CC BY-NC-ND 4.0")
        self.assertNotIn("carbon", public_publishers(ROOT / "sources.json"))

    def test_the_commons_library_briefings_may_be_shown_publicly(self):
        self.assertIn("commons_library", public_publishers(ROOT / "sources.json"))

    def test_a_source_marked_not_allowed_or_missing_a_licence_field_is_not_public(self):
        with tempfile.TemporaryDirectory() as tmp:
            no_credit = licensed("c")
            del no_credit["credit"]
            path = write_registry(tmp, licensed("a"), licensed("b", public=False), no_credit,
                                  {"id": "d", "licence": "OGL", "credit": "   ", "public_index": True})
            self.assertEqual(public_publishers(path), {"a"})


class ServerRefreshTests(unittest.TestCase):
    def refresh_on_server(self, registry, source="fed"):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "archive.sqlite3"
            with mock.patch("scripts.ingestion.collectors.fed.collect") as collect:
                refresh(source, date(2025, 1, 1), date(2025, 1, 2), db, server=True, registry=registry)
            return collect

    def test_a_source_without_licence_fields_is_refused_before_anything_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = write_registry(tmp, {"id": "fed", "public_index": True})
            db = Path(tmp) / "archive.sqlite3"
            with mock.patch("scripts.ingestion.collectors.fed.collect") as collect:
                with self.assertRaisesRegex(LicenceError, "fed.*licence.*credit"):
                    refresh("fed", date(2025, 1, 1), date(2025, 1, 2), db, server=True, registry=registry)
            collect.assert_not_called()
            self.assertFalse(db.exists())

    def test_a_source_not_allowed_in_public_is_refused_on_the_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = write_registry(tmp, licensed("fed", public=False))
            with self.assertRaisesRegex(LicenceError, "not allowed"):
                refresh("fed", date(2025, 1, 1), date(2025, 1, 2), Path(tmp) / "a.sqlite3", server=True,
                        registry=registry)

    def test_a_licensed_public_source_runs_on_the_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = write_registry(tmp, licensed("fed"))
            self.refresh_on_server(registry).assert_called_once()

    def test_locally_the_registry_is_not_consulted(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = write_registry(tmp, {"id": "fed"})
            db = Path(tmp) / "archive.sqlite3"
            with mock.patch("scripts.ingestion.collectors.fed.collect") as collect:
                refresh("fed", date(2025, 1, 1), date(2025, 1, 2), db, registry=registry)
            collect.assert_called_once()

    def test_server_is_refused_for_modes_that_cover_every_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "archive.sqlite3"
            db.touch()
            for mode in ("--prepare-only", "--extract-tables", "--migrate-metadata"):
                argv = ["scripts.ingestion", mode, "--server", "--db", str(db)]
                with self.subTest(mode=mode), mock.patch("sys.argv", argv), \
                        mock.patch("sys.stderr"), self.assertRaises(SystemExit) as exit:
                    main()
                self.assertEqual(exit.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
