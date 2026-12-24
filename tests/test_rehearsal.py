"""The failure and recovery rehearsal (docs/rehearsal.md): nights of December 2026 on a local copy, with every feature
on (headlines, published briefings, the news meter, approved events, the Economy pages), through a normal, a quiet and a
failed night, each daily source failing alone, a killed run, a restore of the archive from its backup and a rollback.

The run is the real one with fake collectors and a fake model (tests/test_daily_run.py, tests/test_section_status.py):
nothing leaves the machine. After every step the site is looked at as a visitor sees it: the pointer names one complete
publication, made from one installed bundle, whose every file answers by its address; the status file says what the
night did; the headlines, the briefings and the meter are there; and the public folder passes its check
(scripts/deploy/audit.py). The API failing to start is in tests/test_aws_start.py, and the pages through each of these
steps in a browser in web/e2e/rehearsal.spec.ts."""

from contextlib import closing, nullcontext
from datetime import date, timedelta
import json
import shutil
import sqlite3
import subprocess
import sys
from unittest.mock import patch

from scripts.briefing import publishing
from scripts.daily import run as daily
from scripts.daily.checks import RESTORED
from scripts.daily.sections import FED_PROJECTIONS, SECTIONS
from scripts.deploy import bundle
from scripts.deploy.audit import problems
from scripts.deploy.permitted import permitted
from scripts.deploy.publish import NOTICES, _read, publish
from scripts.headlines import strip
from scripts.news_attention import history, meter
from scripts.sources.permissions import permissions
from tests import test_section_status
from tests.fake_site import FEEDS, store_briefings, store_trials
from tests.test_api import forecast_file
from tests.test_daily_run import article, step
from tests.test_news_attention_meter import NOW, ordinary, weeks
from tests.test_section_status import ROOT

NIGHT = "2026-12-{day}T03:30:00Z"
# Each daily source alone, and the sections that rest on it (scripts/daily/sections.py).
TOUCHED = {source: {name for name, section in SECTIONS.items() if section.sources({source})}
           for source in daily.DAILY_SOURCES}


def unreachable(*args, **kwargs):
    raise OSError("offline rehearsal")


class RehearsalTest(test_section_status.SectionStatusTest):
    def setUp(self):
        super().setUp()
        root = self.paths.bundle_root
        root.mkdir(parents=True, exist_ok=True)
        publishing.switch(root, on=True)
        store_briefings(root)
        store_trials(self.paths.briefings)  # so the check has trials to look for, as on the server
        strip.switch(root, strip.outlets(), on=True, now=NOW)
        saved = history.empty()
        history.current(saved)["weeks"]["oil"] = weeks(*ordinary(12), (12.5, 8.0, "fell", 68.5))
        history.save(root / history.FILE, saved)
        self.feeds = {outlet.feed: (FEEDS / f"{outlet.id}.xml").read_bytes() for outlet in strip.outlets().values()}

    def night(self, day, **options):
        """A night with every feature on: the outlets' feeds read from the fixtures, and GDELT's files unreachable, so
        the meter is published from the history it has."""
        options = {"read_feed": self.feeds.__getitem__, "reads_news_attention": True, "fetch_news_file": unreachable,
                   "news_sleep": lambda seconds: None, **options}
        return super().night(day, **options)

    def good_nights(self):
        """Two good nights, so a previous bundle and publication exist."""
        self.workbook("2026-11", "2026-11-10", [1.] * 13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        self.assertEqual(self.night(14)["status"], "succeeded", self.problems)
        self.workbook("2026-12", "2026-12-08", [2.] * 13)
        self.collectors.articles = [article(date(2026, 12, 15), "2", "Brent prices fell.")]
        self.assertEqual(self.night(15)["status"], "succeeded", self.problems)
        self.collectors.articles = []

    # What a visitor sees

    def served_from(self):
        """The installed bundle whose files the publication a page opens now holds, exactly; None if none."""
        forecasts = self.paths.public / "forecasts"
        version = json.loads((forecasts / "current.json").read_text())["version"]
        shown = {path.name: path.read_bytes() for path in (forecasts / version).iterdir()}
        shown.pop(NOTICES)  # written afresh for each publication
        allowed = permissions(self.paths.bundle_root)
        for installed in (self.paths.bundle_root / "bundles").iterdir():
            made = permitted(_read(installed / "forecasts"), allowed)
            made.pop(NOTICES, None)
            if made == shown:
                return installed.name
        return None

    def assert_site(self, bundle_name):
        """One complete publication, of that bundle, every file of it answering; the files beside it there; the
        folder passing its check."""
        self.assertEqual(self.served_from(), bundle_name)
        client = self.api()
        version = client.get("/api/forecasts/current.json").json()["version"]
        for path in (self.paths.public / "forecasts" / version).iterdir():
            self.assertEqual(forecast_file(client, path.name).status_code, 200, path.name)
        for name in ("status.json", strip.HEADLINES, meter.FILE, "briefings/index.json", "briefings/2026-04-08.json"):
            self.assertTrue((self.paths.public / name).is_file(), name)
        self.assertTrue(json.loads((self.paths.public / strip.HEADLINES).read_text())["outlets"])
        self.assertTrue(json.loads((self.paths.public / meter.FILE).read_text())["topics"])
        self.assertEqual(problems(self.paths.public, self.paths.bundle_root, private=self.paths.briefings), [])

    def current_bundle(self):
        return bundle.status(self.paths.bundle_root)["current"]

    def states(self):
        return {name: entry["state"] for name, entry in self.status()["sections"].items()}

    # The rehearsal

    def test_a_normal_night_updates_its_sections_and_serves_the_new_bundle(self):
        self.good_nights()
        self.assert_site(self.current_bundle())
        for name in ("explorer", "forecast_changes", "new_documents"):
            self.assertEqual(self.section(name)[0], "updated", name)
        self.assertEqual(self.states()["briefing"], "held")  # no briefing models are switched on

    def test_a_quiet_night_says_nothing_new_and_keeps_the_dates_of_the_last_change(self):
        self.good_nights()
        record = self.night(16)
        self.assertEqual(record["status"], "succeeded", self.problems)
        self.assert_site(self.current_bundle())
        for name in ("explorer", "forecast_changes", "new_documents"):
            self.assertEqual(self.section(name), ("nothing_new", NIGHT.format(day=16), NIGHT.format(day=15)), name)

    def test_a_failed_night_keeps_the_last_good_publication_and_the_next_night_recovers(self):
        self.good_nights()
        served = self.current_bundle()
        self.workbook("2027-01", "2026-12-16", [3.] * 13)
        with self.subTest("failed"), \
                patch.object(bundle, "stage", side_effect=OSError("no disk space")):
            self.assertEqual(self.night(16)["status"], "failed")
        self.assertEqual(self.current_bundle(), served)
        self.assert_site(served)
        for name in ("explorer", "forecast_changes", "new_documents"):
            self.assertEqual(self.section(name), ("failed", NIGHT.format(day=16), NIGHT.format(day=15)), name)
        self.assertEqual(self.night(17)["status"], "succeeded", self.problems)
        self.assertNotEqual(self.current_bundle(), served)
        self.assert_site(self.current_bundle())
        self.assertEqual(self.section("explorer")[0], "updated")

    @staticmethod
    def failing_projections():
        """The Fed's projections are read from pages already held, not collected, so the fake collectors can't fail them."""
        return patch.object(daily.fed_projections, "save", side_effect=ValueError("Table 1 is missing"))

    def test_each_source_failing_alone_marks_only_its_own_sections_and_the_rest_are_served(self):
        self.good_nights()
        for n, source in enumerate(daily.DAILY_SOURCES):
            day = 16 + n
            with self.subTest(source=source):
                self.collectors.fail = source
                self.collectors.articles = [article(date(2026, 12, 1) + timedelta(days=day - 1), f"s{n}", f"Story {n} about Henry Hub.")]
                with self.failing_projections() if source == FED_PROJECTIONS else nullcontext():
                    record = self.night(day)
                self.assertEqual(record["status"], "partial", self.problems)
                self.assertIn(f"Collecting {source} failed", step(record, "collect")["error"])
                self.assert_site(self.current_bundle())
                for name, state in self.states().items():
                    if name == "briefing":
                        # Held while no briefing models are switched on, once its list has something new: the fakes
                        # collect only EIA's news, so without it the list is quiet and the state follows its sources.
                        self.assertEqual(state, "partly_checked" if source == "eia_news" else "held")
                    elif name in TOUCHED[source]:
                        self.assertIn(state, ("failed", "partly_updated", "partly_checked"), name)
                    else:
                        self.assertIn(state, ("updated", "nothing_new"), name)
        self.collectors.fail = None
        self.assertEqual(self.night(16 + len(daily.DAILY_SOURCES))["status"], "succeeded", self.problems)

    def kill(self, script):
        """Run part of the night in a process of its own, ended as the kernel ends one: no cleanup runs."""
        paths = [str(self.paths.bundle_root), str(self.paths.public)]
        ended = subprocess.run([sys.executable, "-c", script, *paths], check=False, cwd=ROOT, capture_output=True)
        self.assertEqual(ended.returncode, 137, ended.stderr)

    def test_a_run_killed_before_its_switch_changes_nothing_a_visitor_sees(self):
        self.good_nights()
        served, status = self.current_bundle(), (self.paths.public / "status.json").read_bytes()
        script = """
import os, sys
from datetime import date
from pathlib import Path
from scripts.daily import run as daily
archive = Path(sys.argv[1]).parent / "data" / "eia.sqlite3"
steps = daily.Steps(daily.Paths(archive, archive.parent / "chroma", *map(Path, sys.argv[1:])), today=date(2026, 12, 16),
                    spend_cap=1.0)
steps.backup = lambda: os._exit(137)
daily.run(steps)
"""
        self.kill(script)
        self.assertEqual((self.paths.public / "status.json").read_bytes(), status)  # a page calls it late after 36 h
        self.assert_site(served)

    def test_a_run_killed_between_its_switch_and_its_publish_serves_the_old_publication_until_the_next_start(self):
        self.good_nights()
        before, other = bundle.status(self.paths.bundle_root).values()
        self.kill(f"""
import os, sys
from scripts.deploy import bundle
bundle.switch(sys.argv[1], "{other}")
os._exit(137)
""")
        self.assertEqual(self.current_bundle(), other)
        self.assert_site(before)  # the earlier publication keeps serving
        publish(self.paths.bundle_root, self.paths.public)  # as the next start does
        self.assert_site(other)

    def test_a_run_killed_while_publishing_leaves_one_complete_publication_and_the_next_start_finishes(self):
        self.good_nights()
        before = self.current_bundle()
        self.workbook("2027-01", "2026-12-16", [3.] * 13)
        with patch.object(daily, "publish", lambda *args, **kwargs: []):
            self.assertIn(self.night(16)["status"], ("succeeded", "partial"))  # switched; its files are not published
        tonight = self.current_bundle()
        self.kill("""
import os, sys
from scripts.deploy import publish
written, write = [], publish._write
def dying(path, content):
    written.append(path)
    if len(written) == 3:
        os._exit(137)
    write(path, content)
publish._write = dying
publish.publish(*sys.argv[1:])
""")
        self.assertTrue(list((self.paths.public / "forecasts").glob(".*")))  # the half-written copy no address reaches
        self.assert_site(before)
        publish(self.paths.bundle_root, self.paths.public)
        self.assertFalse(list((self.paths.public / "forecasts").glob(".*")))
        self.assert_site(tonight)

    def test_a_restore_of_the_archive_from_its_backup_serves_the_same_pages_and_the_next_night_closes_the_gap(self):
        self.good_nights()
        backup = step(self.night(16), "backup")["detail"]["file"]
        shutil.copy(self.paths.backups / backup, self.paths.archive)  # as deploy/aws/server/restore-archive.sh does
        (self.paths.bundle_root / RESTORED).write_text("2026-12-16\n")
        publish(self.paths.bundle_root, self.paths.public)  # the restart after it
        self.assert_site(self.current_bundle())
        record = self.night(17)
        self.assertEqual(record["status"], "succeeded", self.problems)
        self.assertFalse((self.paths.bundle_root / RESTORED).exists())
        self.assert_site(self.current_bundle())
        with closing(sqlite3.connect(self.paths.archive)) as db:
            self.assertGreater(db.execute("SELECT count(*) FROM snapshots").fetchone()[0], 0)

    def test_a_rollback_serves_the_previous_bundle_and_leaves_the_status_and_the_briefings_as_they_are(self):
        self.good_nights()
        current, previous = bundle.status(self.paths.bundle_root).values()
        status = (self.paths.public / "status.json").read_bytes()
        briefings = (self.paths.public / "briefings" / "index.json").read_bytes()
        bundle.rollback(self.paths.bundle_root)
        publish(self.paths.bundle_root, self.paths.public)
        self.assert_site(previous)
        self.assertEqual((self.paths.public / "status.json").read_bytes(), status)
        self.assertEqual((self.paths.public / "briefings" / "index.json").read_bytes(), briefings)
        bundle.rollback(self.paths.bundle_root)  # undone by running it again
        publish(self.paths.bundle_root, self.paths.public)
        self.assert_site(current)


# Only this file's own tests, not the inherited ones again.
for _name in dir(test_section_status.SectionStatusTest):
    if _name.startswith("test_"):
        setattr(RehearsalTest, _name, None)
