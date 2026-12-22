"""The server's daily backup and its restore (deploy/aws/server/backup.sh, restore.sh) against a fake `aws`, `docker`,
`systemctl` and `chown`: a backup of the run store, taken while it is open, restores onto an empty data disk with
its runs and feedback, and the files a restore replaces are kept aside. The same for the archive
(restore-archive.sh). Nothing reaches AWS."""

from contextlib import closing
import fcntl
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest

from scripts.daily.checks import RESTORED

SERVER = Path(__file__).resolve().parents[1] / "deploy" / "aws" / "server"

# s3 cp copies between local paths and $FAKE/bucket/KEY; every other call is logged.
FAKE_AWS = r'''#!/bin/bash
set -euo pipefail
echo "$*" >> "$FAKE/log"
if [ "$1 $2" = "s3 cp" ]; then
  from=$4 to=$5
  [[ "$from" == s3://* ]] && from="$FAKE/bucket/${from#s3://*/}"
  [[ "$to" == s3://* ]] && { to="$FAKE/bucket/${to#s3://*/}"; mkdir -p "$(dirname "$to")"; }
  cp "$from" "$to"
fi
'''
FAKE_LOGGER = '#!/bin/bash\necho "$(basename "$0") $*" >> "$FAKE/log"\n'


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fake = self.root / "fake"
        (self.fake / "bin").mkdir(parents=True)
        for name, text in (("aws", FAKE_AWS), ("docker", FAKE_LOGGER), ("systemctl", FAKE_LOGGER),
                           ("chown", FAKE_LOGGER)):
            (self.fake / "bin" / name).write_text(text)
            (self.fake / "bin" / name).chmod(0o755)

    def disk(self, name):
        runs = self.root / name / "runs"
        runs.mkdir(parents=True)
        return runs

    def run_script(self, script, *args, data, check=True):
        env = {**os.environ, "PATH": f"{self.fake / 'bin'}:{os.environ['PATH']}", "FAKE": str(self.fake),
               "RAG_BUCKET": "site-bucket", "RAG_DATA": str(data), "RAG_DAILY_LOCK": str(self.root / "daily.lock")}
        result = subprocess.run(check=False, args=["bash", str(SERVER / script), *args], env=env, capture_output=True, text=True,
                                timeout=60)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def log(self):
        return (self.fake / "log").read_text().splitlines()

    def test_a_backup_taken_while_the_store_is_open_restores_onto_an_empty_disk(self):
        runs = self.disk("old")
        store = sqlite3.connect(runs / "runs.sqlite3")
        store.execute("PRAGMA journal_mode=WAL")
        store.execute("CREATE TABLE feedback (run TEXT, note TEXT)")
        store.execute("INSERT INTO feedback VALUES ('run-1', 'helpful')")
        store.commit()  # Left open, as the API leaves it; the row may sit only in the WAL file.
        sqlite3.connect(runs / "events.sqlite3").execute("CREATE TABLE events (at TEXT)").connection.commit()

        self.run_script("backup.sh", data=runs.parent)
        (day,) = [p.name for p in (self.fake / "bucket" / "backups").iterdir()]
        self.assertIn("cloudwatch put-metric-data --namespace RAGAssistant --metric-name BackedUp --value 1 --unit Count",
                      self.log())

        fresh = self.disk("new")
        self.run_script("restore.sh", day, data=fresh.parent)
        restored = sqlite3.connect(fresh / "runs.sqlite3")
        self.assertEqual(restored.execute("SELECT * FROM feedback").fetchall(), [("run-1", "helpful")])
        self.assertTrue((fresh / "events.sqlite3").exists())
        log = self.log()
        self.assertLess(log.index("docker compose --project-name rag-assistant stop api"),
                        log.index("systemctl restart rag-assistant"))
        store.close()

    def test_a_restore_keeps_the_files_it_replaces(self):
        runs = self.disk("data")
        sqlite3.connect(runs / "runs.sqlite3").execute("CREATE TABLE old (x)").connection.commit()
        self.run_script("backup.sh", data=runs.parent)
        (day,) = [p.name for p in (self.fake / "bucket" / "backups").iterdir()]
        sqlite3.connect(runs / "runs.sqlite3").execute("CREATE TABLE newer (x)").connection.commit()

        self.run_script("restore.sh", day, data=runs.parent)
        (aside,) = runs.glob("replaced-*")
        tables = sqlite3.connect(aside / "runs.sqlite3").execute("SELECT name FROM sqlite_master").fetchall()
        self.assertIn(("newer",), tables)

    def test_a_failed_upload_reports_no_backup(self):
        runs = self.disk("data")
        sqlite3.connect(runs / "runs.sqlite3").execute("CREATE TABLE runs (x)").connection.commit()
        (self.fake / "bucket").write_text("not a folder, so the upload fails")
        self.assertNotEqual(self.run_script("backup.sh", data=runs.parent, check=False).returncode, 0)
        self.assertFalse([line for line in self.log() if line.startswith("cloudwatch")])

    def test_no_run_store_yet_is_a_failed_backup_and_creates_nothing(self):
        runs = self.disk("data")
        self.assertNotEqual(self.run_script("backup.sh", data=runs.parent, check=False).returncode, 0)
        self.assertEqual(list(runs.iterdir()), [])
        self.assertFalse((self.fake / "log").exists())

    def test_the_published_briefings_are_backed_up_and_restored_beside_the_bundles(self):
        runs = self.disk("old")
        sqlite3.connect(runs / "runs.sqlite3").execute("CREATE TABLE runs (x)").connection.commit()
        self.run_script("backup.sh", data=runs.parent)  # before the first briefing: none, and still a backup
        (day,) = [p.name for p in (self.fake / "bucket" / "backups").iterdir()]
        self.assertEqual([p.name for p in (self.fake / "bucket" / "backups" / day).iterdir()], ["runs.tar.gz"])
        briefings = runs.parent / "index" / "briefings"
        briefings.mkdir(parents=True)
        (briefings / "2026-12-14.json").write_text('{"date": "2026-12-14"}')
        self.run_script("backup.sh", data=runs.parent)

        fresh = self.disk("new")
        (fresh.parent / "index" / "briefings").mkdir(parents=True)
        (fresh.parent / "index" / "briefings" / "2026-12-20.json").write_text("newer")
        self.run_script("restore.sh", day, data=fresh.parent)
        restored = fresh.parent / "index" / "briefings"
        self.assertEqual((restored / "2026-12-14.json").read_text(), '{"date": "2026-12-14"}')
        (aside,) = (fresh.parent / "index").glob("briefings-replaced-*")
        self.assertEqual((aside / "2026-12-20.json").read_text(), "newer")

    def test_a_backup_without_a_run_store_changes_nothing_on_restore(self):
        (self.fake / "bucket" / "backups" / "2026-01-01").mkdir(parents=True)
        empty = self.root / "empty"
        empty.mkdir()
        subprocess.run(["tar", "-czf", str(self.fake / "bucket" / "backups" / "2026-01-01" / "runs.tar.gz"), "-C",
                        str(empty), "."], check=True)
        runs = self.disk("data")
        (runs / "runs.sqlite3").write_text("live")
        self.assertNotEqual(self.run_script("restore.sh", "2026-01-01", data=runs.parent, check=False).returncode, 0)
        self.assertEqual((runs / "runs.sqlite3").read_text(), "live")
        self.assertFalse([line for line in self.log() if line.startswith(("docker", "systemctl"))])


@unittest.skipUnless(shutil.which("flock"), "restore-archive.sh runs on the server and needs flock, which macOS lacks")
class ArchiveRestoreTests(BackupTests):
    def setUp(self):
        super().setUp()
        self.data = self.root / "data"
        for folder in ("archive", "index"):
            (self.data / folder).mkdir(parents=True)
        self.archive = self.data / "archive" / "eia.sqlite3"
        self.save(self.archive, "damaged")
        (self.data / "archive" / "eia.sqlite3-wal").write_text("of the damaged one")
        self.copy = self.fake / "bucket" / "backups" / "2026-12-15" / "eia.sqlite3"
        self.copy.parent.mkdir(parents=True)
        self.save(self.copy, "good")

    def save(self, path, text):
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE snapshots (text TEXT)")
            db.execute("INSERT INTO snapshots VALUES (?)", (text,))

    def held(self, path):
        with closing(sqlite3.connect(path)) as db:
            return db.execute("SELECT text FROM snapshots").fetchone()[0]

    def restore(self, day="2026-12-15"):
        return self.run_script("restore-archive.sh", day, data=self.data, check=False)

    def assert_nothing_changed(self, result):
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.held(self.archive), "damaged")
        self.assertEqual({path.name for path in (self.data / "archive").iterdir()} - {"eia.sqlite3-wal"},
                         {"eia.sqlite3"} | ({"eia.sqlite3.checkout.json"} if "Mac" in result.stderr else set()))
        self.assertFalse((self.data / "index" / "archive-restored").exists())
        log = self.log() if (self.fake / "log").exists() else []
        self.assertFalse([line for line in log if line.startswith(("docker", "systemctl"))])

    def test_a_nights_copy_replaces_the_archive_which_is_kept_and_the_next_run_is_told(self):
        result = self.restore()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.held(self.archive), "good")
        self.assertFalse((self.data / "archive" / "eia.sqlite3-wal").exists())
        (aside,) = (self.data / "archive").glob("replaced-*")
        self.assertEqual({path.name for path in aside.iterdir()}, {"eia.sqlite3", "eia.sqlite3-wal"})
        self.assertTrue((self.data / "index" / RESTORED).exists())
        log = self.log()
        self.assertLess(log.index("docker compose --project-name rag-assistant stop api"),
                        log.index("systemctl restart rag-assistant"))

    def test_a_copy_that_is_missing_or_damaged_changes_nothing(self):
        self.assert_nothing_changed(self.restore("2026-12-01"))
        self.copy.write_text("cut off")
        self.assert_nothing_changed(self.restore())

    def test_nothing_changes_while_the_daily_run_or_the_mac_holds_the_archive(self):
        with open(self.root / "daily.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assert_nothing_changed(self.restore())
        (self.data / "archive" / "eia.sqlite3.checkout.json").write_text("{}")
        self.assert_nothing_changed(self.restore())


# The runs' own tests are BackupTests' alone; the archive's borrow only its fakes.
for _name in dir(BackupTests):
    if _name.startswith("test_"):
        setattr(ArchiveRestoreTests, _name, None)


if __name__ == "__main__":
    unittest.main()
