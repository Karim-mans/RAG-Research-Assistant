"""The public folder: the files of the served bundle that the web server hands out itself, with no API.

The web server sees this folder and no other part of the data disk, so only what is copied here can be reached from
outside. The API reads the same copy, so an investigation is checked against what the visitor sees. Copying takes no
model or index, only files.
"""

from pathlib import Path
import re
import shutil

from scripts.forecasts import SERIES
from scripts.sources.registry import REGISTRY, public_publishers

from . import bundle

FORECASTS = "forecasts"
_NAMES = {"index.json", "cards.json", "documents.json", *(f"{series.code}.json" for series in SERIES)}


def is_public(name):
    """Whether a bundle's forecast file may be read from outside, by its name (deploy/Caddyfile has the pattern)."""
    return name in _NAMES or re.fullmatch(r"report_[0-9]{4}_(0[1-9]|1[0-2])\.json", name) is not None


def publish(root, public, *, registry=REGISTRY):
    """Replace the published files with those of the bundle served under root, and return their names.

    The copy is complete before it takes the old one's place. A bundle without forecast files leaves none published,
    as does a registry that no longer lets the outlook's publisher on the public index.
    """
    source, public = bundle.served(root).archive.parent / FORECASTS, Path(public)
    target, staged, old = public / FORECASTS, public / ".forecasts-new", public / ".forecasts-old"
    if old.exists() and not target.exists():  # a publish was killed between its two renames
        old.rename(target)
    for leftover in (staged, old):  # from a publish that was killed
        shutil.rmtree(leftover, ignore_errors=True)
    staged.mkdir(parents=True)
    names = []
    if "eia_steo" in public_publishers(registry) and source.is_dir() and not source.is_symlink():
        names = sorted(path.name for path in source.iterdir()
                       if is_public(path.name) and path.is_file() and not path.is_symlink())
    for name in names:
        shutil.copyfile(source / name, staged / name)
    if target.exists():
        target.rename(old)
    staged.rename(target)
    shutil.rmtree(old, ignore_errors=True)
    return names
