"""The public folder: the files of the served bundle that the web server hands out itself, with no API.

The web server sees this folder and no other part of the data disk, so only what is copied here can be reached from
outside. The API reads the same copy, so an investigation is checked against what the visitor sees. Copying takes no
model or index, only files.

    forecasts/current.json      the pointer: {"version": ..., "previous": ...}
    forecasts/<version>/<name>  one publication, complete before the pointer names it and never changed after
    status.json                 how the last nightly run went for each section, written by the run itself
    headlines.json              other outlets' headlines (scripts/headlines/strip.py)
    news-attention.json         the news meter of the Oil and Gas pages (scripts/news_attention/meter.py)
    briefings/                  the published briefings and their list, none while publishing is off
                                (scripts/briefing/published.py)

A page reads the pointer once and takes every file from that version, so it never mixes two publications, whatever is
switched, rolled back or killed meanwhile.

Every call applies the permissions of each data series (scripts/sources/permissions.py) to every publication kept, not
only the newest. One that held more than it may is replaced by a copy under another name and deleted at once, and a page
open on it starts again from the current one. A release that only builds the files differently, with a new credit line
say, puts a copy in place too, but the one before it stays its 48 hours like any other.
"""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import time

from filelock import FileLock

from scripts.briefing import published as briefings
from scripts.dated_events.events_file import FILE as EVENTS
from scripts.forecasts import SERIES
from scripts.forecasts.file_format import OBSERVATION_FILES
from scripts.headlines import strip
from scripts.news_attention import meter
from scripts.sources.permissions import permissions
from scripts.sources.registry import REGISTRY, public_publishers

from . import bundle
from .permitted import ECONOMY, FORECASTERS, NOTICES, permitted

FORECASTS = "forecasts"
POINTER = "current.json"
DATES = "sections.json"  # when each section of the publication last changed (scripts/daily/sections.py)
NEWS = "news.json"  # what official publishers put out (scripts/daily/news.py)
STATUS = "status.json"  # how the last nightly run went for each section, beside the publications: no switch moves it
HEADLINES = strip.HEADLINES  # other outlets' headlines, beside the publications too
METER = meter.FILE  # the Oil and Gas pages' news meter, beside them too
# How long a publication stays after another took its place, for the pages still open on it.
KEPT_SECONDS = 48 * 3600
_NAMES = {"index.json", "cards.json", "documents.json", NEWS, *ECONOMY, FORECASTERS, NOTICES, DATES, EVENTS,
          *(f"{series.code}.json" for series in SERIES), *OBSERVATION_FILES}


def is_public(name):
    """Whether a bundle's forecast file may be read from outside, by its name (deploy/Caddyfile has the pattern)."""
    return name in _NAMES or re.fullmatch(r"report_[0-9]{4}_(0[1-9]|1[0-2])\.json", name) is not None


def publish(root, public, *, registry=REGISTRY):
    """Publish the files of the bundle served under root, and return their names.

    Killed at any moment, it leaves the pointer at one complete publication, and the next call finishes the job. A
    bundle without forecast files gives an empty publication, as does a registry that no longer lets the outlook's
    publisher on the public index.
    """
    forecasts = Path(public) / FORECASTS
    with publish_lock(root):
        # First, so publishing switched off takes the briefings down even if the forecast files then fail to copy.
        briefings.write_public(root, public, registry)
        source = bundle.served(root).archive.parent  # read here, like the decisions: both can change while this waits
        allowed = permissions(root, registry)
        outlook = "eia_steo" in public_publishers(registry)

        def allow(files):
            return permitted(files, allowed) if outlook else {}

        def files_of(folder):
            return allow(_read(folder))

        forecasts.mkdir(parents=True, exist_ok=True)
        for leftover in forecasts.glob(".*"):  # from a publish that was killed
            _delete(leftover)
        _permit_loose(forecasts, allow)
        renamed, barred = _permit_kept(root, forecasts, allow)
        files = files_of(source / FORECASTS)
        version = _put(forecasts, _slug(source.name), files)
        _point(forecasts, version, renamed)
        for name in barred:
            _delete(forecasts / name)
        _prune(forecasts)
        strip.publish(root, public, registry=registry)
        meter.publish(root, public, registry=registry)
    return sorted(files)


def withdraw(root, public):
    """Take every publication and every briefing out of reach until the next publish: the pages then say the forecasts
    are unavailable, and show no briefing. For when a series was switched off and its files could not all be replaced,
    so none stays public. Renaming needs no free space; each folder is then deleted. The briefings' own store beside
    the bundles is untouched."""
    with publish_lock(root):
        strip.withdraw(public)  # its headlines can state the series' figures too
        meter.withdraw(public)  # it states the daily prices
        for name in (FORECASTS, briefings.STORE):  # a briefing's sentences and figures state them too
            folder = Path(public) / name
            if folder.exists():
                withdrawn = folder.with_name(f".withdrawn-{name}-{time.time_ns()}")
                folder.rename(withdrawn)
                shutil.rmtree(withdrawn, ignore_errors=True)


def publish_lock(root):
    """Held while publishing, and while the decision a publication applies is changed."""
    return FileLock(str(Path(root) / ".publish.lock"))


def pointed(public):
    """The pointer's {"version", "previous"}; both None before the first publication."""
    try:
        pointer = json.loads((Path(public) / FORECASTS / POINTER).read_text(encoding="utf-8"))
        return {"version": pointer["version"], "previous": pointer["previous"]}
    except (OSError, ValueError, KeyError, TypeError):
        return {"version": None, "previous": None}


def _slug(bundle_version):
    """A bundle's name as publications of it begin."""
    return re.sub("[^A-Za-z0-9]+", "-", bundle_version)


def _read(folder):
    """A folder's public files, name to bytes. The notices are written afresh for each publication."""
    if not folder.is_dir() or folder.is_symlink():
        return {}
    return {path.name: path.read_bytes() for path in sorted(folder.iterdir())
            if is_public(path.name) and path.name != NOTICES and path.is_file() and not path.is_symlink()}


def _permit_kept(root, forecasts, allow):
    """Put every publication still kept under the permissions of now. Return each one's name and its new one, which is
    the same when nothing changed, and the names of those that hold more than they may, to be deleted. A publication is
    made again from its bundle, so a series switched on comes back; once that bundle is gone, from its own files."""
    bundles = {_slug(path.name): path / FORECASTS for path in (Path(root) / "bundles").iterdir()}
    kept = [path for path in forecasts.iterdir() if path.is_dir() and not _expired(path)]
    names, named = {path.name for path in kept}, pointed(forecasts.parent).values()
    renamed, barred = {}, []
    for path in kept:
        harmless = _holds_only_what_it_may(path, allow)
        if harmless and path.name not in named:  # only pages already open on it read it, so a copy would serve nobody
            continue
        slug = path.name.rpartition("-")[0] or path.name
        replaced_at = path.stat()
        new = renamed[path.name] = _put(forecasts, slug, allow(_read(bundles.get(slug, path))))
        if new == path.name:
            continue
        if new not in names:  # its 48 hours go on counting
            os.utime(forecasts / new, (replaced_at.st_atime, replaced_at.st_mtime))
        if not harmless:
            barred.append(path.name)
    return renamed, barred


def _holds_only_what_it_may(folder, allow):
    """Whether the permissions of now would take nothing out of a publication's own files, nor a right its notices give.
    The wording of a notice does not count."""
    try:
        held = {path.name: path.read_bytes() for path in folder.iterdir()}
        allowed = allow(_read(folder))
        rights = _rights(held.pop(NOTICES, None)) <= _rights(allowed.pop(NOTICES, None))
    except (AttributeError, KeyError, OSError, TypeError, ValueError):  # damaged: nobody can tell what it says
        return False
    return rights and held == allowed


def _rights(notices):
    return {(series["id"], right) for series in (json.loads(notices)["series"] if notices else ())
            for right in ("shown", "download") if series[right]}


def _permit_loose(forecasts, allow):
    """Put the files of a release from before there were versions under the permissions of now too: its web server
    reads them until they are cleared, 48 hours after the first publication. Each is replaced in one step."""
    loose = {path.name: path.read_bytes() for path in forecasts.iterdir()
             if path.is_file() and path.name != POINTER and not path.name.startswith(".")}
    if not loose:
        return
    kept = allow(loose)
    for name, content in loose.items():
        path = forecasts / name
        if name not in kept:
            path.unlink()
        elif kept[name] != content:
            staged = forecasts / f".loose-{name}"
            _write(staged, kept[name])
            shutil.copystat(path, staged)  # its 48 hours go on counting
            os.replace(staged, path)


def _digest(files):
    lines = [f"{name} {sha256(files[name]).hexdigest()}" for name in sorted(files)]
    return sha256("\n".join(lines).encode()).hexdigest()


def _put(forecasts, slug, files):
    """Make sure these files are published, and return their version. It is named after its content too: the same files
    are the same version, and other files never reuse a name."""
    version = f"{slug}-{_digest(files)[:12]}"
    target = forecasts / version
    if target.is_dir():
        if {path.name: path.read_bytes() for path in target.iterdir()} == files:
            return version
        _delete(target)  # damaged since, by a power cut say
    staged = forecasts / ".new"
    staged.mkdir()
    for name, content in files.items():
        _write(staged / name, content)
    staged.rename(target)
    return version


def _write(path, content):  # apart so a test can make the disk fail
    path.write_bytes(content)


def _point(forecasts, version, renamed):
    """Name the version in the pointer, in one step. The publications it named may have new names."""
    before = pointed(forecasts.parent)
    served, previous = (renamed.get(name, name) for name in before.values())
    if before["version"] != version:
        for path in forecasts.iterdir():
            # Its 48 hours count from now. If the pointer cannot say which it was, every publication's do.
            if path.is_dir() and (served is None or path.name in (before["version"], served)):
                os.utime(path)
    if served != version:
        previous = served
    pointer = {"version": version, "previous": previous}
    if pointer == before:
        return
    staged = forecasts / ".pointer"
    staged.write_text(json.dumps(pointer))
    os.replace(staged, forecasts / POINTER)


def _expired(path):
    """Whether nobody can have needed a publication for 48 hours: it is neither current nor previous. While a pointer is
    missing or cannot be read, no publication is: it cannot say which a page may still be reading, so each is kept and
    put under the permissions of now."""
    pointer = pointed(path.parent.parent)
    if pointer["version"] is None and path.is_dir():
        return False
    return path.name not in pointer.values() and path.stat().st_mtime < time.time() - KEPT_SECONDS


def _prune(forecasts):
    """Delete the publications whose time is over. That includes the files of a release from before there were versions,
    which its web server reads until a deploy has replaced it."""
    for path in list(forecasts.iterdir()):
        if path.name != POINTER and _expired(path):
            _delete(path)


def _delete(path):
    """Take a folder out of reach in one step before deleting it, so no page finds half of one."""
    if path.is_dir() and not path.name.startswith("."):
        hidden = path.with_name(f".old-{path.name}")
        path.rename(hidden)
        path = hidden
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()
