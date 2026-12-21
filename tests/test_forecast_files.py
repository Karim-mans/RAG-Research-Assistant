"""The forecast data files the site serves, written from a test archive of tiny STEO workbooks and checked."""

from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from scripts.forecasts import build_forecast_values
from scripts.forecasts.__main__ import main
from scripts.forecasts.file_format import BUDGETS, check_files, problems_in_index, problems_in_series_file
from scripts.forecasts.files import write_files
from scripts.ingestion.storage import prepare_database
from tests import forecast_fixtures, test_forecast_values as reader
from tests.test_forecast_values import every_series, steo_workbook

BUILT_AT = "2026-12-17T03:30:00Z"


def edition(month, last_history, henry_hub, first="2025-12"):
    """A workbook whose columns run from `first`, one per Henry Hub value; every other series at 100."""
    values = {**{code: [100.0] * len(henry_hub) for code in every_series(0)}, "NGHHUUS": henry_hub}
    return steo_workbook(month, last_history, first=first, values=values, months=len(henry_hub))


class SeriesFileTests(unittest.TestCase):
    save = reader.ForecastValuesTests.save  # registers a workbook as the collector does

    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)
        self.snapshots = 0
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory())) / "forecasts"

    def three_editions(self):
        # Columns Dec 2025 to Apr 2026. January's edition forecasts January to April. February's records January
        # as history (4.0); March's corrects January to 5.0 and first records February (6.0).
        self.save("2026-01", "2026-01-13", edition("2026-01", "2025-12", [1.0, 2.0, 2.5, 3.0, 3.5]))
        self.save("2026-02", "2026-02-10", edition("2026-02", "2026-01", [1.0, 4.0, 4.5, 4.0, 4.0]))
        self.save("2026-03", "2026-03-10", edition("2026-03", "2026-02", [1.0, 5.0, 6.0, 4.0, 4.0]))
        build_forecast_values(self.db)

    def written(self, name="NGHHUUS.json"):
        write_files(self.db, self.out, built_at=BUILT_AT)
        return json.loads((self.out / name).read_text())

    def test_a_series_file_holds_every_editions_values_with_their_cells(self):
        self.three_editions()
        found = self.written()
        self.assertEqual(found["series"], {"id": "NGHHUUS", "label": "Henry Hub natural gas spot price",
                                           "unit": "dollars per million Btu", "sheet": "2tab", "yearly_rule": "mean",
                                           "yearly_label": "Calculated: mean of the twelve months"})
        self.assertEqual([e["edition"] for e in found["editions"]], ["2026-01", "2026-02", "2026-03"])
        january = found["editions"][0]
        self.assertEqual({k: v for k, v in january.items() if k not in ("values", "passages", "report_url")}, {
            "edition": "2026-01", "released_on": "2026-01-13", "file_name": "jan26_base.xlsx",
            "url": "https://www.eia.gov/outlooks/steo/archives/jan26_base.xlsx", "sheet": "2tab",
            "history_through": "2025-12"})
        self.assertEqual(january["values"][:2], [{"period": "2025-12", "value": 1.0, "cell": "C8"},
                                                 {"period": "2026-01", "value": 2.0, "cell": "D8"}])

    def test_an_edition_says_it_was_reissued_when_a_later_month_or_a_second_workbook_shows_it(self):
        self.save("2026-01", "2026-04-20", edition("2026-01", "2025-12", [1.0, 2.0, 2.5, 3.0]))  # after its own month
        self.save("2026-02", "2026-02-10", edition("2026-02", "2026-01", [1.0, 4.0, 4.5, 4.0]))
        self.save("2026-02", "2026-02-12", edition("2026-02", "2026-01", [1.0, 4.0, 4.6, 4.0]), name="feb26b_base.xlsx")
        self.save("2026-03", "2026-03-10", edition("2026-03", "2026-02", [1.0, 5.0, 6.0, 4.0]))
        build_forecast_values(self.db)
        found = {e["edition"]: e for e in self.written()["editions"]}
        self.assertEqual({name: e.get("reissued") for name, e in found.items()},
                         {"2026-01": True, "2026-02": True, "2026-03": None})
        self.assertEqual(found["2026-02"]["released_on"], "2026-02-12")  # the copy kept has its own date

    def test_outcomes_name_the_edition_and_value_of_the_latest_and_first_reported(self):
        self.three_editions()
        outcomes = {o["period"]: o for o in self.written()["outcomes"]}
        self.assertEqual(outcomes["2026-01"], {"period": "2026-01", "latest": {"edition": "2026-03", "value": 5.0},
                                               "first_reported": {"edition": "2026-02", "value": 4.0}})
        self.assertEqual(sorted(outcomes), ["2025-12", "2026-01", "2026-02"])  # March and April are never history

    def test_changes_list_each_kind_with_its_size_and_leave_out_unchanged_months(self):
        self.three_editions()
        changes = [(c["period"], c["from_edition"], c["to_edition"], c["kind"], c["size"])
                   for c in self.written()["changes"]]
        self.assertEqual(changes, [
            ("2026-01", "2026-01", "2026-02", "realisation", 2.0),
            ("2026-01", "2026-02", "2026-03", "correction", 1.0),
            ("2026-02", "2026-01", "2026-02", "revision", 2.0),
            ("2026-02", "2026-02", "2026-03", "realisation", 1.5),
            ("2026-03", "2026-01", "2026-02", "revision", 1.0),
            ("2026-04", "2026-01", "2026-02", "revision", 0.5)])  # December never changes; nor April after February

    def test_a_rounding_difference_in_the_workbook_digits_is_not_a_change(self):
        # EIA's workbooks sometimes differ in the eighth decimal of an unchanged value (351.05317197 to 351.053172).
        self.save("2026-01", "2026-01-13", edition("2026-01", "2026-01", [351.05317197, 2.0]))
        self.save("2026-02", "2026-02-10", edition("2026-02", "2026-01", [351.053172, 2.5]))
        build_forecast_values(self.db)
        self.assertEqual([(c["period"], c["size"]) for c in self.written()["changes"]], [("2026-01", 0.5)])

    def test_a_forecast_realised_unchanged_is_still_a_realisation(self):
        self.save("2026-01", "2026-01-13", edition("2026-01", "2025-12", [1.0, 2.0]))
        self.save("2026-02", "2026-02-10", edition("2026-02", "2026-01", [1.0, 2.0]))
        build_forecast_values(self.db)
        self.assertEqual([(c["period"], c["kind"], c["size"]) for c in self.written()["changes"]],
                         [("2026-01", "realisation", 0.0)])

    def test_a_blank_month_leaves_a_gap_rather_than_failing_the_build(self):
        self.save("2026-01", "2026-01-13", edition("2026-01", "2025-12", [1.0, None, 2.0]))
        build_forecast_values(self.db)
        values = self.written()["editions"][0]["values"]
        self.assertEqual([v["period"] for v in values], ["2025-12", "2026-02"])

    def test_latest_observations_cover_only_months_no_edition_records(self):
        self.three_editions()
        with self.db:
            self.db.executemany("INSERT INTO latest_observations VALUES (?, ?, 'daily', ?, 'q')", [
                ("NGHHUUS", "2026-02-27", 9.0),  # February is history in March's edition: an outcome exists
                ("NGHHUUS", "2026-03-02", 7.5), ("NGHHUUS", "2026-03-03", 7.25), ("BREPUUS", "2026-03-02", 70.0)])
        found = self.written()
        self.assertEqual(found["latest_observations"], [
            {"date": "2026-03-02", "frequency": "daily", "value": 7.5, "request": "q"},
            {"date": "2026-03-03", "frequency": "daily", "value": 7.25, "request": "q"}])

    def test_errors_name_the_forecast_and_both_outcomes_they_compare(self):
        self.three_editions()
        errors = self.written()["errors"]
        self.assertEqual([(e["edition"], e["period"]) for e in errors],
                         [("2026-01", "2026-01"), ("2026-01", "2026-02"), ("2026-02", "2026-02")])
        self.assertEqual(errors[0], {"edition": "2026-01", "period": "2026-01", "horizon": 0,
                                     "latest": {"edition": "2026-03", "error": -3.0, "percentage_error": -60.0},
                                     "first_reported": {"edition": "2026-02", "error": -2.0,
                                                        "percentage_error": -50.0}})

    def test_accuracy_bands_point_to_their_errors_instead_of_copying_cells(self):
        self.three_editions()
        accuracy = self.written()["accuracy"]
        self.assertEqual(list(accuracy), ["latest", "first_reported"])
        band = accuracy["latest"][0]
        means = ("mean_error", "mean_absolute_percentage_error")
        self.assertEqual({k: v for k, v in band.items() if k not in means}, {
            "band": "0-3", "count": 3, "editions": 2, "target_periods": 2,
            "evaluation_period": {"from": "2026-01", "through": "2026-02"},
            "percentage_count": 3,
            "thin": True, "min_target_periods": 12, "periods_differ_between_bands": False,
            "forecasts": [["2026-01", "2026-01"], ["2026-01", "2026-02"], ["2026-02", "2026-02"]]})
        self.assertAlmostEqual(band["mean_error"], (-3.0 - 3.5 - 1.5) / 3)
        self.assertAlmostEqual(band["mean_absolute_percentage_error"], (60.0 + 3.5 / 6 * 100 + 1.5 / 6 * 100) / 3)
        self.assertEqual([(b["band"], b["count"], b["mean_error"]) for b in accuracy["latest"][1:]],
                         [("4-6", 0, None), ("7-12", 0, None), ("13+", 0, None)])

    def test_yearly_figures_are_calculated_from_named_months_and_split_into_kinds(self):
        # January's edition forecasts all of 2026 at 3.0. February's records January as 6.0 and revises December
        # to 4.2. Storage counts December alone.
        self.save("2026-01", "2026-01-13", edition("2026-01", "2025-12", [2.0] + [3.0] * 12))
        self.save("2026-02", "2026-02-10", edition("2026-02", "2026-01", [2.0, 6.0] + [3.0] * 10 + [4.2]))
        build_forecast_values(self.db)
        found = self.written()
        yearly = {(y["edition"], y["year"]): y for y in found["yearly"]}
        self.assertEqual(list(yearly), [("2026-01", "2025"), ("2026-01", "2026"), ("2026-02", "2025"),
                                        ("2026-02", "2026")])
        february = yearly["2026-02", "2026"]
        self.assertEqual({k: v for k, v in february.items() if k != "value"}, {
            "edition": "2026-02", "year": "2026", "complete": True, "missing": [], "history_months": 1,
            "months": [f"2026-{m:02d}" for m in range(1, 13)], "reported": None})
        self.assertAlmostEqual(february["value"], 3.35)
        change = found["yearly_changes"][0]
        self.assertEqual({k: change[k] for k in ("year", "from_edition", "to_edition", "from_value")},
                         {"year": "2026", "from_edition": "2026-01", "to_edition": "2026-02", "from_value": 3.0})
        self.assertAlmostEqual(change["total"], 0.35)
        self.assertAlmostEqual(change["parts"]["realisation"], 0.25)
        self.assertAlmostEqual(change["parts"]["revision"], 0.1)
        self.assertEqual(change["parts"]["correction"], 0.0)
        storage = self.written_again("NGWGPUS.json")["yearly"][1]
        self.assertEqual((storage["months"], storage["value"]), (["2026-12"], 100.0))

    def test_a_yearly_change_from_rounding_differences_alone_is_left_out(self):
        self.save("2026-01", "2026-01-13", edition("2026-01", "2025-12", [2.0] + [351.05317197] * 12))
        self.save("2026-02", "2026-02-10", edition("2026-02", "2025-12", [2.0] + [351.053172] * 12))
        build_forecast_values(self.db)
        self.assertEqual(self.written()["yearly_changes"], [])

    def test_the_series_says_how_its_yearly_figures_are_calculated(self):
        self.three_editions()
        self.assertEqual(self.written()["series"]["yearly_label"], "Calculated: mean of the twelve months")
        self.assertEqual(self.written_again("NGWGPUS.json")["series"]["yearly_label"],
                         "Calculated: the December (end-of-year) value")

    def test_a_year_missing_months_has_no_figure_and_names_them(self):
        self.save("2026-01", "2026-01-13", edition("2026-01", "2025-12", [3.0] * 3, first="2025-12"))
        build_forecast_values(self.db)
        year = self.written()["yearly"][1]  # 2025 is only December
        self.assertEqual((year["year"], year["complete"], year["value"], year["months"]),
                         ("2026", False, None, ["2026-01", "2026-02"]))
        self.assertEqual(year["missing"], [f"2026-{m:02d}" for m in range(3, 13)])

    def test_the_index_lists_series_editions_and_the_build_time(self):
        self.three_editions()
        index = self.written("index.json")
        self.assertEqual((index["format"], index["built_at"], index["newest_edition"]),
                         ("steo-forecast-files/1", BUILT_AT, "2026-03"))
        self.assertEqual(index["editions"][0], {
            "edition": "2026-01", "released_on": "2026-01-13", "file_name": "jan26_base.xlsx",
            "url": "https://www.eia.gov/outlooks/steo/archives/jan26_base.xlsx"})
        self.assertEqual([s["id"] for s in index["series"]],
                         ["NGHHUUS", "BREPUUS", "WTIPUUS", "TSEOTWH", "RTEPGEN_US", "NGWGPUS", "ELCOTWH"])
        self.assertEqual(index["series"][0], {
            "id": "NGHHUUS", "label": "Henry Hub natural gas spot price", "unit": "dollars per million Btu",
            "file": "NGHHUUS.json", "updated": {"edition": "2026-03", "observed_through": None}})

    def test_each_series_file_says_which_edition_and_observation_it_is_updated_to(self):
        self.three_editions()
        with self.db:
            self.db.execute("INSERT INTO latest_observations VALUES ('NGHHUUS', '2026-03-04', 'daily', 7.0, 'q')")
        self.assertEqual(self.written()["updated"], {"edition": "2026-03", "observed_through": "2026-03-04"})

    def test_each_edition_lists_the_report_passages_found_for_the_series(self):
        self.three_editions()
        found = [{"ref": "P10.page-3.1", "locator": "PDF p. 3",
                  "url": "https://www.eia.gov/outlooks/steo/archives/jan26.pdf"}]
        write_files(self.db, self.out, built_at=BUILT_AT, passages={("2026-01", "NGHHUUS"): found},
                    reports={"2026-01": "https://www.eia.gov/outlooks/steo/archives/jan26.pdf", "2026-02": None})
        henry_hub = self.written_again("NGHHUUS.json")
        self.assertEqual([e["passages"] for e in henry_hub["editions"]], [found, [], []])
        self.assertEqual([e["report_url"] for e in henry_hub["editions"]],
                         ["https://www.eia.gov/outlooks/steo/archives/jan26.pdf", None, None])
        # Without passages found for it (none searched yet), an edition lists none.
        self.assertEqual({len(e["passages"]) for e in self.written_again("BREPUUS.json")["editions"]}, {0})

    def test_two_builds_of_the_same_archive_give_the_same_bytes(self):
        self.three_editions()
        write_files(self.db, self.out, built_at=BUILT_AT)
        again = self.out.with_name("again")
        write_files(self.db, again, built_at=BUILT_AT)
        names = sorted(p.name for p in self.out.iterdir())
        self.assertEqual(len(names), 8)
        self.assertEqual(names, sorted(p.name for p in again.iterdir()))
        for name in names:
            self.assertEqual((self.out / name).read_bytes(), (again / name).read_bytes(), name)

    def test_files_that_fail_the_check_are_not_kept(self):
        self.three_editions()
        with mock.patch.dict(BUDGETS["series"], bytes=100), self.assertRaisesRegex(ValueError, "over the budget"):
            write_files(self.db, self.out, built_at=BUILT_AT)
        self.assertEqual(list(self.out.parent.iterdir()), [])

    def test_an_existing_folder_is_never_overwritten(self):
        self.three_editions()
        self.out.mkdir()
        with self.assertRaises(FileExistsError):
            write_files(self.db, self.out, built_at=BUILT_AT)

    def written_again(self, name):
        return json.loads((self.out / name).read_text())


class FixtureTests(unittest.TestCase):
    def test_the_frontend_fixtures_are_what_the_builder_writes_and_pass_the_check(self):
        out = Path(self.enterContext(tempfile.TemporaryDirectory())) / "fixtures"
        forecast_fixtures.write_fixtures(out)
        names = sorted(p.name for p in out.iterdir())
        self.assertEqual(names, sorted(p.name for p in forecast_fixtures.FIXTURES.iterdir()))
        for name in names:
            self.assertEqual((forecast_fixtures.FIXTURES / name).read_bytes(), (out / name).read_bytes(),
                             f"{name} is out of date: python -m tests.forecast_fixtures")
        self.assertEqual(check_files(forecast_fixtures.FIXTURES), [])


class CommandTests(unittest.TestCase):
    def test_the_command_rebuilds_the_table_writes_the_files_and_checks_them(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        tests = SeriesFileTests("three_editions")
        tests.setUp()
        tests.three_editions()
        tests.db.execute(f"VACUUM INTO '{folder / 'archive.sqlite3'}'")
        tests.doCleanups()
        out = folder / "files"
        main(["--db", str(folder / "archive.sqlite3"), "--files", str(out), "--built-at", BUILT_AT])
        self.assertEqual(json.loads((out / "index.json").read_text())["built_at"], BUILT_AT)
        main(["--check", str(out)])  # passes quietly
        broken = json.loads((out / "BREPUUS.json").read_text())
        broken["series"]["unit"] = "pounds per barrel"
        (out / "BREPUUS.json").write_text(json.dumps(broken))
        with self.assertRaisesRegex(SystemExit, "BREPUUS.json: series: BREPUUS is in 'pounds per barrel'"):
            main(["--check", str(out)])


class OlderFilesTests(unittest.TestCase):
    def test_an_index_from_before_a_series_was_tracked_can_be_read_but_no_build_may_leave_one_out(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "older"
        shutil.copytree(forecast_fixtures.FIXTURES, folder)
        index = json.loads((folder / "index.json").read_text())
        index["series"] = [s for s in index["series"] if s["id"] != "WTIPUUS"]
        self.assertEqual(problems_in_index(index), [])
        (folder / "index.json").write_text(json.dumps(index))
        self.assertEqual(check_files(folder), ["index.json: series: lacks WTIPUUS"])
        for wrong in (index["series"][::-1], [{**index["series"][0], "label": "Gas"}], [{**index["series"][0], "id": "OTHER"}]):
            self.assertTrue(problems_in_index({**index, "series": wrong}))


class FileCheckTests(unittest.TestCase):
    """The check every build runs on its files before they are moved into place."""

    @classmethod
    def setUpClass(cls):
        cls.tests = SeriesFileTests("three_editions")
        cls.tests.setUp()
        cls.tests.three_editions()
        with cls.tests.db:
            cls.tests.db.execute("INSERT INTO latest_observations VALUES ('NGHHUUS', '2026-03-04', 'daily', 7.0, 'q')")
        write_files(cls.tests.db, cls.tests.out, built_at=BUILT_AT)
        cls.index = json.loads((cls.tests.out / "index.json").read_text())

    @classmethod
    def tearDownClass(cls):
        cls.tests.doCleanups()

    def henry_hub(self):
        return json.loads((self.tests.out / "NGHHUUS.json").read_text())

    def problems(self, data):
        return problems_in_series_file(data, self.index)

    def test_a_build_passes_its_own_check(self):
        self.assertEqual(check_files(self.tests.out), [])

    def test_newest_must_follow_publication_order_even_for_a_reissue(self):
        first, second, last = self.index["editions"]
        older = {**self.index, "newest_edition": second["edition"]}
        self.assertTrue(problems_in_index(older))
        tied = [first, dict(second, released_on=last["released_on"]), last]
        self.assertEqual(problems_in_index(dict(self.index, editions=tied)), [])
        self.assertTrue(problems_in_index(dict(older, editions=tied)))
        reissued = [first, dict(second, released_on="2026-04-10"), last]
        self.assertEqual(problems_in_index(dict(older, editions=reissued)), [])

    def test_an_impossible_release_date_cannot_make_an_edition_newest(self):
        entries = self.index["editions"]
        bad = [dict(entries[0], released_on="2026-02-30"), *entries[1:]]
        self.assertTrue(problems_in_index(dict(self.index, editions=bad)))

    def test_a_value_without_its_cell_fails(self):
        data = self.henry_hub()
        del data["editions"][0]["values"][1]["cell"]
        self.assertIn("editions[0].values[1]: lacks cell", self.problems(data))
        data["editions"][0]["values"][2]["cell"] = "row 8"
        self.assertIn("editions[0].values[2].cell: 'row 8' is not a cell", self.problems(data))

    def test_a_passage_that_is_not_a_report_passage_ref_fails(self):
        data = self.henry_hub()
        data["editions"][0]["passages"] = [{"ref": "jan26.pdf p. 3", "locator": "PDF p. 3",
                                            "url": "https://www.eia.gov/outlooks/steo/archives/jan26.pdf"}]
        self.assertIn("editions[0].passages[0].ref: 'jan26.pdf p. 3' is not a passage ref", self.problems(data))
        data["editions"][0]["passages"] = [{"ref": "P10.page-3.1-context", "locator": "PDF p. 3",
                                            "url": "https://www.eia.gov/outlooks/steo/archives/jan26.pdf"}]
        self.assertIn("editions[0].passages[0].ref: 'P10.page-3.1-context' is not a passage ref", self.problems(data))

    def test_an_unexpected_unit_fails(self):
        data = self.henry_hub()
        data["series"]["unit"] = "dollars per thousand cubic feet"
        self.assertIn("series: NGHHUUS is in 'dollars per thousand cubic feet', expected 'dollars per million Btu'",
                      self.problems(data))

    def test_a_null_where_a_value_is_required_fails(self):
        data = self.henry_hub()
        data["editions"][1]["values"][0]["value"] = None
        data["errors"][0]["latest"]["error"] = None
        data["latest_observations"][0]["value"] = float("nan")
        found = self.problems(data)
        self.assertIn("editions[1].values[0].value: None is not a number", found)
        self.assertIn("errors[0].latest.error: None is not a number", found)
        self.assertIn("latest_observations[0].value: nan is not a number", found)

    def test_a_null_allowed_by_the_format_passes(self):
        data = self.henry_hub()
        band = data["accuracy"]["latest"][-1]
        self.assertEqual((band["count"], band["mean_error"]), (0, None))  # a band with no forecasts
        self.assertEqual(self.problems(data), [])

    def test_files_from_before_reissues_were_marked_pass_and_a_mark_must_be_true(self):
        data = self.henry_hub()
        self.assertFalse(any("reissued" in e for e in data["editions"]))
        self.assertEqual(self.problems(data), [])
        data["editions"][0]["reissued"] = True
        self.assertEqual(self.problems(data), [])
        for wrong in (False, None, "yes"):
            data["editions"][0]["reissued"] = wrong
            self.assertTrue(self.problems(data), wrong)

    def test_a_reference_to_a_value_the_file_lacks_fails(self):
        data = self.henry_hub()
        data["outcomes"][1]["latest"]["edition"] = "2025-11"
        data["accuracy"]["latest"][0]["forecasts"].append(["2026-03", "2026-04"])
        found = self.problems(data)
        self.assertIn("outcomes[1].latest: no history value for 2026-01 in the 2025-11 edition", found)
        self.assertIn("accuracy.latest[0].forecasts[3]: no error for 2026-04 in the 2026-03 edition", found)

    def test_a_calculated_number_that_disagrees_with_its_cells_fails(self):
        data = self.henry_hub()
        data["changes"][0]["size"] = 2.5
        data["errors"][0]["latest"]["error"] = -2.0
        found = self.problems(data)
        self.assertIn("changes[0].size: 2.5, but the cells give 2.0", found)
        self.assertIn("errors[0].latest.error: -2.0, but the cells give -3.0", found)

    def test_a_latest_observation_for_a_month_with_an_outcome_fails(self):
        data = self.henry_hub()
        data["latest_observations"][0]["date"] = "2026-02-27"
        self.assertIn("latest_observations[0]: 2026-02 has an outcome", self.problems(data))

    def test_months_out_of_order_fail(self):
        data = self.henry_hub()
        values = data["editions"][0]["values"]
        values[1], values[2] = values[2], values[1]
        self.assertIn("editions[0].values[2]: 2026-01 does not come after 2026-02", self.problems(data))

    def test_accuracy_figures_that_disagree_with_their_errors_fail(self):
        data = self.henry_hub()
        band = data["accuracy"]["latest"][0]
        band["mean_absolute_percentage_error"] = 1.0
        band["evaluation_period"] = {"from": "2025-12", "through": "2026-02"}
        band["editions"] = 3
        found = self.problems(data)
        self.assertIn("accuracy.latest[0].mean_absolute_percentage_error: 1.0 does not match its errors", found)
        self.assertIn("accuracy.latest[0].evaluation_period: not the first and last month of its forecasts", found)
        self.assertIn("accuracy.latest[0].editions: not the number of editions its forecasts come from", found)

    def test_a_file_over_the_size_budget_fails(self):
        data = self.henry_hub()
        data["editions"] *= 2000  # far more editions than the format is budgeted for
        self.assertTrue(any("over the budget" in p for p in self.problems(data)))


if __name__ == "__main__":
    unittest.main()
