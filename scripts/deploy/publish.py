"""The public folder: the files of the served bundle that the web server hands out itself, with no API.

The web server sees this folder and no other part of the data disk, so only what is copied here can be reached from
outside. The API reads the same copy, so an investigation is checked against what the visitor sees. Copying takes no
model or index, only files.

    forecasts/current.json      the pointer: {"version": ..., "previous": ...}
    forecasts/<version>/<name>  one publication, complete before the pointer names it and never changed after
    status.json                 how the last nightly run went for each section, written by the run itself

A page reads the pointer once and takes every file from that version, so it never mixes two publications, whatever is
switched, rolled back or killed meanwhile.
"""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import time

from filelock import FileLock

from scripts.forecasts import SERIES
from scripts.sources.registry import REGISTRY, public_publishers

from . import bundle

FORECASTS = "forecasts"
POINTER = "current.json"
DATES = "sections.json"  # when each section of the publication last changed (scripts/daily/sections.py)
NEWS = "news.json"  # what official publishers put out (scripts/daily/news.py)
STATUS = "status.json"  # how the last nightly run went for each section, beside the publications: no switch moves it
# How long a publication stays after another took its place, for the pages still open on it.
KEPT_SECONDS = 48 * 3600
_NAMES = {"index.json", "cards.json", "documents.json", NEWS, DATES, *(f"{series.code}.json" for series in SERIES)}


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
    with FileLock(str(Path(root) / ".publish.lock")):
        source = bundle.served(root).archive.parent / FORECASTS  # read here: it can change while this waits
        forecasts.mkdir(parents=True, exist_ok=True)
        for leftover in forecasts.glob(".*"):  # from a publish that was killed
            _delete(leftover)
        names = []
        if "eia_steo" in public_publishers(registry) and source.is_dir() and not source.is_symlink():
            names = sorted(path.name for path in source.iterdir()
                           if is_public(path.name) and path.is_file() and not path.is_symlink())
        staged = forecasts / ".new"
        staged.mkdir()
        for name in names:
            shutil.copyfile(source / name, staged / name)
        # Named after its content too: the same files are the same version, and other files never reuse a name.
        version = f"{re.sub('[^A-Za-z0-9]+', '-', source.parent.name)}-{_digest(staged)[:12]}"
        _put(staged, forecasts / version)
        _point(forecasts, version)
        _prune(forecasts)
    return names


def pointed(public):
    """The pointer's {"version", "previous"}; both None before the first publication."""
    try:
        pointer = json.loads((Path(public) / FORECASTS / POINTER).read_text(encoding="utf-8"))
        return {"version": pointer["version"], "previous": pointer["previous"]}
    except (OSError, ValueError, KeyError, TypeError):
        return {"version": None, "previous": None}


def _digest(directory):
    files = sorted(path for path in directory.iterdir())
    return sha256("\n".join(f"{path.name} {sha256(path.read_bytes()).hexdigest()}" for path in files).encode()).hexdigest()


def _put(staged, target):
    """Move a complete copy to its version's folder, unless that holds the same files already."""
    if target.is_dir():
        if _digest(target) == _digest(staged):
            return _delete(staged)
        _delete(target)  # damaged since, by a power cut say
    staged.rename(target)


def _point(forecasts, version):
    """Name the version in the pointer, in one step."""
    pointer = pointed(forecasts.parent)
    served = pointer["version"]
    if served == version:
        return
    for path in forecasts.iterdir():
        # Its 48 hours count from now. If the pointer cannot say which it was, every publication's do.
        if path.is_dir() and path.name == (served or path.name):
            os.utime(path)
    staged = forecasts / ".pointer"
    staged.write_text(json.dumps({"version": version, "previous": served}))
    os.replace(staged, forecasts / POINTER)


def _prune(forecasts):
    """Delete what is neither current nor previous once nobody can have needed it for 48 hours. That includes the files
    of a release from before there were versions, which its web server reads until a deploy has replaced it."""
    keep = {POINTER, *pointed(forecasts.parent).values()}
    for path in list(forecasts.iterdir()):
        if path.name not in keep and path.stat().st_mtime < time.time() - KEPT_SECONDS:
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
