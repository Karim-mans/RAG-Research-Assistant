"""Every registered data series switched off in turn, and a value of its own searched for in every file a visitor can
fetch: the current, the previous and an older publication still kept, the published briefings with their earlier
versions, and the news meter's weeks. Each series gets a value no other holds, in each place the fixtures carry it, so
a value found after the switch can only be that series'. Then a rollback to a bundle that holds the value, and the
series switched on again. After each step the public folder passes its check (scripts/deploy/audit.py)."""

from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from scripts.briefing import corrections, publishing
from scripts.deploy import bundle
from scripts.deploy.audit import problems
from scripts.deploy.permitted import ECONOMY, FORECASTERS
from scripts.deploy.publish import pointed
from scripts.forecasts.cards import write_cards
from scripts.forecasts.file_format import OBSERVATION_FILES
from scripts.forecasts.series import SERIES
from scripts.news_attention import history, meter
from scripts.sources.permissions import permissions
from tests.fake_site import BRIEFING_FIXTURES
from tests.test_news_attention_meter import NOW, ordinary, weeks
from tests.test_series_switch import FIXTURES, SeriesCase

SERIES_IDS = sorted(permissions().terms)
# A value for each series that no fixture holds, two decimals so no file rounds it.
VALUES = {series: f"90{n:02d}.37" for n, series in enumerate(SERIES_IDS)}
BUNDLES = ("one", "two", "three")


def plant(files):
    """Put each series' value into the fixture files of one bundle, wherever its values are."""
    for series in SERIES:
        data = json.loads((files / f"{series.code}.json").read_text())
        values = data["editions"][-1]["values"]
        next(v for v in values if v["value"] is not None)["value"] = float(VALUES[series.code])
        (files / f"{series.code}.json").write_text(json.dumps(data))
    for name, feed in OBSERVATION_FILES.items():
        data = json.loads((files / name).read_text())
        data["values"][-1]["value"] = float(VALUES[feed.api_series])
        (files / name).write_text(json.dumps(data))
        # The outlook series' file carries the same daily or weekly values as its latest observations.
        outlook = json.loads((files / f"{feed.series_id}.json").read_text())
        for observation in outlook.get("latest_observations", ())[-1:]:
            observation["value"] = float(VALUES[feed.api_series])
        (files / f"{feed.series_id}.json").write_text(json.dumps(outlook))
    for name in (*ECONOMY, FORECASTERS):
        data = json.loads((files / name).read_text())
        _plant_blocks(data)
        (files / name).write_text(json.dumps(data))


def _plant_blocks(value):
    """Each block named by a series_id gets that series' value in its first figure."""
    if isinstance(value, dict):
        planted = VALUES.get(value.get("series_id"))
        if planted and (_first_figure(value, planted, {"value"}) or _first_figure(value, planted, None)):
            return
        for inner in value.values():
            _plant_blocks(inner)
    elif isinstance(value, list):
        for inner in value:
            _plant_blocks(inner)


def _first_figure(block, planted, keys):
    """Replace the first number under one of these keys (any, for None), depth first; whether one was found. A block
    of another series inside it is left alone."""
    for key, inner in block.items():
        if (keys is None or key in keys) and isinstance(inner, (int, float)) and not isinstance(inner, bool):
            block[key] = float(planted)
            return True
        if isinstance(inner, dict) and "series_id" not in inner and _first_figure(inner, planted, keys):
            return True
        if isinstance(inner, list):
            for each in inner:
                if isinstance(each, dict) and "series_id" not in each and _first_figure(each, planted, keys):
                    return True
    return False


class SweepTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root, self.public = folder / "index", folder / "public"
        for version in BUNDLES:
            directory = self.root / "bundles" / version
            shutil.copytree(FIXTURES, directory / "forecasts")
            plant(directory / "forecasts")
            write_cards(directory / "forecasts", directory / "none")
            (directory / "manifest.json").write_text(bundle.Manifest(version, "passages", 0, "", "", ()).to_json())
        self.publish_briefings()
        self.meter_weeks()
        for version in BUNDLES:
            self.run_command("switch", version)
        self.assertEqual(len([p for p in (self.public / "forecasts").iterdir() if p.is_dir()]), 3)

    run_command = SeriesCase.run_command

    def publish_briefings(self):
        """The invented briefings, the daily Henry Hub price in one's figure, and that one corrected once, so its first
        version is an older published briefing."""
        publishing.switch(self.root, on=True)
        store = self.root / "briefings"
        store.mkdir()
        for path in BRIEFING_FIXTURES.glob("*.json"):
            (store / path.name).write_text(path.read_text().replace(": 3.05 $/MMBTU", f": {VALUES['RNGWHHD']} $/MMBTU"))
        items = corrections.current(self.root, "2026-04-08")["items"]
        items[0]["sentences"][0]["text"] += " Corrected."
        corrections.correct(self.root, "2026-04-08", items, note="A word added.", at="2026-04-09T09:00:00Z")

    def meter_weeks(self):
        """Thirteen weeks of each topic, the last ending on the daily price's value."""
        saved = history.empty()
        for topic, series in (("oil", "RBRTE"), ("gas", "RNGWHHD")):
            history.current(saved)["weeks"][topic] = weeks(*ordinary(12), (12.5, 8.0, "fell", float(VALUES[series])))
        history.save(self.root / history.FILE, saved)
        meter.switch(self.root, on=True, now=NOW)

    def everywhere(self, value):
        """Every file under the public folder that holds a value, hidden ones included."""
        return sorted(str(path.relative_to(self.public)) for path in self.public.rglob("*")
                      if path.is_file() and value in path.read_text(errors="replace"))

    def in_use(self, paths):
        """Those of these files that are in the current or the previous publication, or in none."""
        named = {f"forecasts/{version}" for version in pointed(self.public).values()}
        return [path for path in paths if not path.startswith("forecasts/") or path.rpartition("/")[0] in named]

    def test_every_series_has_a_value_planted_in_the_files_that_carry_it(self):
        for series in SERIES_IDS:
            self.assertTrue(self.everywhere(VALUES[series]), series)
        for name in ("briefings/2026-04-08.json", "briefings/2026-04-08.v1.json", meter.FILE):
            self.assertIn(name, self.everywhere(VALUES["RNGWHHD"]))
        self.assertIn(meter.FILE, self.everywhere(VALUES["RBRTE"]))
        self.assertEqual(problems(self.public, self.root), [])

    def test_a_series_switched_off_on_a_full_disk_leaves_every_file_briefings_included(self):
        value, full = VALUES["RNGWHHD"], OSError("No space left on device")
        self.assertIn("briefings/2026-04-08.json", self.everywhere(value))
        with patch("scripts.deploy.publish._write", side_effect=full), \
                patch("scripts.briefing.published.write", side_effect=full), \
                patch("scripts.news_attention.history.save", side_effect=full), \
                self.assertRaises(SystemExit) as stopped, redirect_stderr(io.StringIO()) as said:
            self.run_command("series", "off", "RNGWHHD")
        self.assertEqual(stopped.exception.code, 1)
        self.assertEqual(self.everywhere(value), [])
        self.assertIn("briefings", said.getvalue())  # says what is down until it is run again
        self.run_command("series", "off", "RNGWHHD")
        self.assertEqual(self.everywhere(value), [])
        self.assertTrue((self.public / "briefings" / "2026-04-08.json").is_file())  # back, without the item

    def test_each_series_switched_off_leaves_every_file_and_a_rollback_does_not_bring_it_back(self):
        for series in SERIES_IDS:
            with self.subTest(series=series):
                value = VALUES[series]
                before = self.in_use(self.everywhere(value))
                self.assertTrue(before)
                self.run_command("series", "off", series)
                self.assertEqual(self.everywhere(value), [])
                self.assertEqual(problems(self.public, self.root), [])
                self.run_command("rollback")
                self.assertEqual(self.everywhere(value), [])
                self.run_command("rollback")
                self.run_command("series", "on", series)
                # An older publication stays as it is for the pages still open on it.
                self.assertEqual(self.in_use(self.everywhere(value)), before)
                self.assertEqual(problems(self.public, self.root), [])


if __name__ == "__main__":
    unittest.main()
