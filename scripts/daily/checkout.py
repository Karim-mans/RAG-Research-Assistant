"""One writer of the server's archive at a time: the daily run, or the Mac while it refreshes STEO and Ofgem.

Two locks, both beside the archive:
- `<archive>.writer.lock` (archive_lock) is held by a process while it writes, and freed when that process exits;
- `<archive>.checkout.json` is the Mac's check-out. It outlives any process, because the Mac holds the archive for
  hours from another machine, so it is a file that only a check-in or a deliberate release removes.

The daily run takes the writer lock and then looks for a check-out; check-out takes the writer lock before writing
its file. So the daily run never starts while the archive is checked out, and a check-out never starts mid-run.

Check-in replaces the server's archive only if it is unchanged since the check-out (same SHA-256), after backing it
up. Two diverged archives are never merged: a check-in onto a changed archive is refused.
"""

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, UTC
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from typing import Protocol
import uuid

from filelock import FileLock, Timeout

# A refresh that has not checked in after this long probably crashed; the daily run then stops and reports it.
STALE_AFTER = timedelta(hours=24)
KEEP_CHECKIN_BACKUPS = 4
CHECKIN_SUFFIX = "-before-checkin.sqlite3"


class Busy(Exception):
    """Another run holds the archive."""


class CheckedOut(Exception):
    """The archive is checked out, so it cannot be checked out again."""


class Diverged(Exception):
    """The server's archive changed after the check-out, so the upload would lose those changes."""


class Damaged(Exception):
    """The archive to upload failed SQLite's integrity check."""


class StaleCheckout(Exception):
    def __init__(self, held):
        super().__init__(f"The archive is {describe(held)} without a check-in. If that refresh is no longer "
                         "running, release it with uv run python -m scripts.mac_refresh --release.")
        self.held = held


def writer_lock(archive):
    return FileLock(f"{archive}.writer.lock")


def take_writer_lock(lock, archive):
    """Take the writer lock now or raise Busy: a process that finds it taken stops rather than waits."""
    try:
        lock.acquire(timeout=0)
    except Timeout as error:
        raise Busy(f"Another run is writing {archive}; try again once it ends.") from error


@contextmanager
def archive_lock(archive):
    """One writing process at a time."""
    lock = writer_lock(archive)
    take_writer_lock(lock, archive)
    try:
        yield
    finally:
        lock.release()


def lock_path(archive):
    return Path(f"{archive}.checkout.json")


def current_checkout(archive):
    """The check-out holding the archive, or None."""
    path = lock_path(archive)
    return json.loads(path.read_text()) if path.is_file() else None


def write_checkout(archive, held):
    """Write the check-out file whole or not at all (written beside it, then renamed into place), so the daily run
    and --release never read half of one. A new check-out is written only under the writer lock, after checking
    that none exists."""
    path = lock_path(archive)
    partial = path.with_name(f".{path.name}.{held['token']}.partial")
    try:
        with open(partial, "w") as file:
            json.dump(held, file, indent=2)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def describe(held):
    return f"checked out by {held['holder']} since {held['checked_out_at']}"


def stamp():
    """A sortable UTC time for backup names."""
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def age(held, now=None):
    return (now or datetime.now(UTC)) - datetime.fromisoformat(held["checked_out_at"])


def is_stale(held, now=None):
    return age(held, now) > STALE_AFTER


def digest(path):
    hash = sha256()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            hash.update(block)
    return hash.hexdigest()


def copy_archive(source, target):
    """A consistent copy through SQLite's backup, written beside the target and renamed into place."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f".{target.name}.partial")
    # A copy cut off halfway leaves a malformed partial that SQLite refuses to back up onto, so start afresh.
    for leftover in (partial, partial.with_name(f"{partial.name}-journal")):
        leftover.unlink(missing_ok=True)
    with closing(sqlite3.connect(source)) as db, closing(sqlite3.connect(partial)) as copy:
        db.backup(copy)
    os.replace(partial, target)


def back_up(archive, label, suffix, keep):
    """Copy the archive to backups/<stem>-<label><suffix> and keep the newest `keep` copies with that suffix.

    Labels start with a sortable time, so the oldest come first. Backups with other suffixes are left alone.
    """
    archive = Path(archive)
    backups = archive.parent / "backups"
    target = backups / f"{archive.stem}-{label}{suffix}"
    copy_archive(archive, target)
    for old in sorted(backups.glob(f"{archive.stem}-*{suffix}"))[:-keep]:
        old.unlink()
    return target


class Server(Protocol):
    """Where the server's archive lives, as the Mac sees it.

    LocalServer reaches it on a filesystem (the tests, or a mounted disk). Once the server exists (spec 3), a remote
    implementation of these three methods, over SSH or S3, goes beside it; the refresh needs nothing else. It must
    do on the server what LocalServer does: stamp checked_out_at with the server's clock (the daily run judges
    staleness by it), hold the writer lock while it writes the check-out file or replaces the archive, and back up
    before replacing.
    """

    def check_out(self, holder, destination): ...

    def check_in(self, source, held): ...

    def release(self, held=None): ...


class LocalServer:
    """The server's archive at a path this machine can write."""

    def __init__(self, archive):
        self.archive = Path(archive)

    def check_out(self, holder, destination):
        """Take the check-out and copy the archive to destination. Returns the check-out, needed to check in.

        The writer lock is held only while the check-out file is written; from then on the file keeps writers out,
        so the hash and the copy (seconds to minutes) do not make a daily run starting meanwhile give up as Busy.
        """
        held = {"holder": holder, "checked_out_at": datetime.now(UTC).isoformat(), "token": uuid.uuid4().hex}
        with archive_lock(self.archive):
            current = current_checkout(self.archive)
            if current:
                raise CheckedOut(f"{self.archive} is {describe(current)}.")
            write_checkout(self.archive, held)
        try:
            held["archive_sha256"] = digest(self.archive)
            write_checkout(self.archive, held)
            copy_archive(self.archive, destination)
        except BaseException:
            self.release(held)
            raise
        return held

    def check_in(self, source, held):
        """Back up the server's archive, replace it with source and release the check-out.

        Refused, with nothing changed, if the check-out is not this one or the server's archive changed since.
        """
        self._confirm(held)
        with closing(sqlite3.connect(source)) as db:
            result = db.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise Damaged(f"{source} failed SQLite's integrity check: {result}")
        # The check-out file stays until the archive is replaced, so a daily run that finds the writer lock taken
        # meanwhile keeps waiting; the lock itself guards against a check-out released by hand during the upload.
        with archive_lock(self.archive):
            self._confirm(held)
            if digest(self.archive) != held["archive_sha256"]:
                raise Diverged(f"{self.archive} changed after the check-out at {held['checked_out_at']}; "
                               "nothing was uploaded. Merging diverged archives is not attempted.")
            backup = back_up(self.archive, stamp(), CHECKIN_SUFFIX, KEEP_CHECKIN_BACKUPS)
            copy_archive(source, self.archive)
            lock_path(self.archive).unlink()
        return backup

    def release(self, held=None):
        """Drop the check-out without uploading: the given one if it still holds the archive, or with none given,
        whichever is held (a crashed refresh)."""
        current = current_checkout(self.archive)
        if current and (held is None or current["token"] == held["token"]):
            lock_path(self.archive).unlink()

    def _confirm(self, held):
        current = current_checkout(self.archive)
        if not current or current["token"] != held["token"]:
            raise CheckedOut(f"{self.archive} is not checked out by this check-out "
                             f"({'nobody holds it' if not current else 'it is ' + describe(current)}).")
