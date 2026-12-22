"""The server's daily backup and its restore (deploy/aws/server/backup.sh, restore.sh) against a fake `aws`, `docker`,
`systemctl` and `chown`: a backup of the run store, taken while it is open, restores onto an empty data disk with
its runs and feedback, and the files a restore replaces are kept aside. The same for the archive
(restore-archive.sh). Nothing reaches AWS."""

from contextlib import closing
import fcntl
import io
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import unittest

from scripts.daily.checks import RESTORED

SERVER = Path(__file__).resolve().parents[1] / "deploy" / "aws" / "server"

# s3 cp copies between local paths and $FAKE/bucket/KEY, except a file named in $FAKE/fails, whose download breaks off;
# s3api list-objects-v2 names the keys under a prefix as `--output text` does. Every call is logged.
FAKE_AWS = r'''#!/bin/bash
set -euo pipefail
echo "$*" >> "$FAKE/log"
if [ "$1 $2" = "s3 cp" ]; then
  from=$4 to=$5
  if [[ "$from" == s3://* ]]; then
    if grep -qsx "$(basename "$from")" "$FAKE/fails"; then echo "download failed: Connection reset" >&2; exit 1; fi
    from="$FAKE/bucket/${from#s3://*/}"
  fi
  [[ "$to" == s3://* ]] && { to="$FAKE/bucket/${to#s3://*/}"; mkdir -p "$(dirname "$to")"; }
  cp "$from" "$to"
elif [ "$1 $2" = "s3api list-objects-v2" ]; then
  if [ -e "$FAKE/no-listing" ]; then echo "listing failed: Connection reset" >&2; exit 254; fi
  prefix=$(sed 's/.*--prefix \([^ ]*\).*/\1/' <<<"$*")
  cd "$FAKE/bucket"
  keys=$(find . -type f | sed 's|^\./||' | { grep "^$prefix" || [ $? = 1 ]; } | sort | paste -s -)  # 1: none
  echo "${keys:-None}"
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
        (briefings / "history").mkdir()  # a corrected briefing's earlier versions (scripts/briefing/corrections.py)
        (briefings / "history" / "2026-12-14.v1.json").write_text('{"version": 1}')
        self.run_script("backup.sh", data=runs.parent)

        fresh = self.disk("new")
        (fresh.parent / "index" / "briefings").mkdir(parents=True)
        (fresh.parent / "index" / "briefings" / "2026-12-20.json").write_text("newer")
        self.run_script("restore.sh", day, data=fresh.parent)
        restored = fresh.parent / "index" / "briefings"
        self.assertEqual((restored / "2026-12-14.json").read_text(), '{"date": "2026-12-14"}')
        self.assertEqual((restored / "history" / "2026-12-14.v1.json").read_text(), '{"version": 1}')
        (aside,) = (fresh.parent / "index").glob("briefings-replaced-*")
        self.assertEqual((aside / "2026-12-20.json").read_text(), "newer")

    def store(self, data):
        sqlite3.connect(data / "runs" / "runs.sqlite3").execute("CREATE TABLE runs (x)").connection.commit()

    def test_the_private_briefing_store_is_backed_up_apart_and_restored_only_beside_the_archive(self):
        old = self.disk("old").parent
        self.store(old)
        trials = old / "archive" / "briefings"  # Paths.briefings: beside the archive, /srv/rag/archive in the container
        for name in ("drafts", "nights", "runs", "spend", "marks"):
            (trials / name).mkdir(parents=True)
            (trials / name / "daily-20261214T033000Z.json").write_text(f'{{"{name}": "PRIVATE"}}')
        self.run_script("backup.sh", data=old)
        (day,) = [p.name for p in (self.fake / "bucket" / "backups").iterdir()]
        self.assertEqual(sorted(p.name for p in (self.fake / "bucket" / "backups" / day).iterdir()),
                         ["briefing-trials.tar.gz", "runs.tar.gz"])

        fresh = self.disk("new").parent
        (fresh / "archive" / "briefings" / "drafts").mkdir(parents=True)
        (fresh / "archive" / "briefings" / "drafts" / "newer.json").write_text("newer")
        self.run_script("restore.sh", day, data=fresh)
        restored = fresh / "archive" / "briefings"
        self.assertEqual((restored / "marks" / "daily-20261214T033000Z.json").read_text(), '{"marks": "PRIVATE"}')
        (aside,) = (fresh / "archive").glob("briefings-replaced-*")
        self.assertEqual((aside / "drafts" / "newer.json").read_text(), "newer")
        # Never where anything is served or published from.
        self.assertFalse((fresh / "index").exists())
        self.assertFalse([path for path in fresh.rglob("*") if path.is_file() and b"PRIVATE" in path.read_bytes()
                          and restored not in path.parents and aside not in path.parents])

    def test_a_crafted_briefing_archive_is_refused_before_anything_changes(self):
        data = self.disk("data").parent
        self.store(data)
        self.run_script("backup.sh", data=data)
        (day,) = [p.name for p in (self.fake / "bucket" / "backups").iterdir()]
        (data / "runs" / "runs.sqlite3").write_text("live")
        outside = self.root / "outside"
        cases = {"parent": lambda tar, info: (setattr(info, "name", "../../index/briefings/2026-12-14.json"), info),
                 "absolute": lambda tar, info: (setattr(info, "name", f"{data}/public/drafts.json"), info),
                 "symlink": lambda tar, info: (setattr(info, "type", tarfile.SYMTYPE),
                                               setattr(info, "linkname", str(outside)), info),
                 "device": lambda tar, info: (setattr(info, "type", tarfile.CHRTYPE), info)}
        for archive in ("briefing-trials.tar.gz", "briefings.tar.gz"):
            for case, change in cases.items():
                with self.subTest(archive=archive, case=case):
                    self.craft(self.fake / "bucket" / "backups" / day / archive, change)
                    result = self.run_script("restore.sh", day, data=data, check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("refused", result.stderr)
                    self.assertEqual((data / "runs" / "runs.sqlite3").read_text(), "live")
                    self.assertEqual(sorted(p.name for p in data.iterdir()), ["runs"])
                    self.assertFalse(outside.exists())
                    self.assertFalse([line for line in self.log() if line.startswith(("docker", "systemctl"))])
            (self.fake / "bucket" / "backups" / day / archive).unlink()

    def test_a_restore_that_cannot_download_the_briefings_says_which_and_changes_nothing(self):
        data = self.disk("data").parent
        self.store(data)
        for folder in ("index", "archive"):
            (data / folder / "briefings").mkdir(parents=True)
            (data / folder / "briefings" / "kept.json").write_text("live")
        self.run_script("backup.sh", data=data)
        (day,) = [p.name for p in (self.fake / "bucket" / "backups").iterdir()]
        (data / "runs" / "runs.sqlite3").write_text("live")
        published, private = "the published briefings (briefings.tar.gz)", "the private briefing store (briefing-trials.tar.gz)"
        for fails, missing in (("briefings.tar.gz", [published]), ("briefing-trials.tar.gz", [private]),
                               ("briefings.tar.gz\nbriefing-trials.tar.gz", [published, private]), (None, [])):
            with self.subTest(fails=fails or "the listing"):
                (self.fake / "fails").write_text(fails or "")
                if not fails:
                    (self.fake / "no-listing").touch()
                result = self.run_script("restore.sh", day, data=data, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Restored", result.stdout)
                self.assertIn("nothing changed", result.stderr)
                self.assertEqual([name for name in (published, private) if name in result.stderr], missing)
                self.assertEqual((data / "runs" / "runs.sqlite3").read_text(), "live")
                self.assertEqual([p.name for p in (data / "runs").iterdir()], ["runs.sqlite3"])
                self.assertEqual([p.name for folder in ("index", "archive") for p in (data / folder).iterdir()],
                                 ["briefings", "briefings"])
                self.assertFalse([line for line in self.log() if line.startswith(("docker", "systemctl"))])

    @staticmethod
    def craft(path, change):
        """A tar.gz holding one ordinary member and one changed by `change(tar, info)`."""
        with tarfile.open(path, "w:gz") as tar:
            for name, body in (("drafts/daily-20261214T033000Z.json", b"{}"), ("drafts/evil.json", b"EVIL")):
                info = tarfile.TarInfo(name)
                info.size = len(body)
                if name.endswith("evil.json"):
                    info = change(tar, info)[-1]
                tar.addfile(info, io.BytesIO(body) if info.isfile() else None)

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
