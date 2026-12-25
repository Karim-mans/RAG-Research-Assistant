"""The 20 past days the daily briefing is judged on, frozen before it ever ran, and eight older ones kept apart.

`development.json` holds the 12 days changes are made on, `held_out.json` the eight that are run once the design is
fixed. `older.json` holds eight earlier held-out days from before the answer model's knowledge cutoff: they are scored
and reported on their own, never in the main score, because the model may remember their news. `versions.json` holds
every version of the files with its fingerprint, so a changed list is noticed and a result can name the lists it was
scored on. Each part loads on its own: development never opens the held-out or older lists. `model.json` names the
answer model the days were chosen for and its knowledge cutoff: another model may know the held-out news, so changing
it is a new version too.
"""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEVELOPMENT, HELD_OUT, OLDER = "development.json", "held_out.json", "older.json"
PARTS = {"development": DEVELOPMENT, "held_out": HELD_OUT, "older": OLDER}
MODEL = "model.json"
FILES = (*PARTS.values(), MODEL)
VERSIONS = "versions.json"


class ReferenceChanged(ValueError):
    """A file differs from its recorded fingerprint, or the days are used with another model."""


class Refused(Exception):
    """The days are not scored as things are."""


def load_development(folder=HERE):
    """The 12 development days and the version they belong to."""
    return _load(DEVELOPMENT, folder)


def load_held_out(folder=HERE):
    """The eight held-out days and their version. Only for the held-out pass, once the design is frozen at a
    commit."""
    return _load(HELD_OUT, folder)


def load_older(folder=HERE):
    """The eight older days and their version, for a pass reported apart from the main score: the model may know
    their news."""
    return _load(OLDER, folder)


def load_model(used, folder=HERE):
    """The answer model the days were chosen for, with its knowledge cutoff. Refused for a run that uses another one."""
    model, _ = _read(MODEL, folder)
    if used != model["model"]:
        raise ReferenceChanged(f"The test days are for {model['model']}, not {used}, which may know the held-out news. "
                               "Check its knowledge cutoff and record a new version.")
    return model


def read_model(folder=HERE):
    """The answer model as it is, recorded or not."""
    return json.loads((folder / MODEL).read_bytes())


def read_days(folder=HERE):
    """Every list as it is, recorded or not, for checking them before a version is recorded."""
    return {part: json.loads((folder / name).read_bytes())["days"]
            for part, name in PARTS.items()}


def current_version(folder=HERE):
    return _versions(folder)[-1]


def changed_files(folder=HERE):
    """The names of the files that differ from the current version. Their contents are hashed, never parsed or shown."""
    recorded = current_version(folder)["files"]
    return [name for name in FILES
            if not (folder / name).exists() or _digest((folder / name).read_bytes()) != recorded.get(name)]


def record_version(note, folder=HERE):
    """Add the files as they are now as the next version. A list that did not change keeps its approval."""
    versions = _versions(folder) if (folder / VERSIONS).exists() else []
    files = {name: _digest((folder / name).read_bytes()) for name in FILES}
    last = versions[-1] if versions else {"files": {}}
    checked = {part: last["checked"].get(part) if last["files"].get(name) == files[name] else None
               for part, name in PARTS.items()}
    versions.append({"version": len(versions) + 1, "recorded_on": _today(), "note": note, "files": files,
                     "fingerprint": _digest("".join(files.values()).encode()),
                     "checked": checked})
    return _save(versions, folder)


def approve(part, name, folder=HERE):
    """Record who checked one list of the current version. The run that scores the briefing on a list must refuse it
    while nobody has."""
    if changed := changed_files(folder):
        raise ReferenceChanged(f"{' and '.join(changed)} changed since the last version was recorded.")
    versions = _versions(folder)
    versions[-1]["checked"][part] = {"by": name, "on": _today()}
    return _save(versions, folder)


def _versions(folder):
    return json.loads((folder / VERSIONS).read_text())


def _save(versions, folder):
    (folder / VERSIONS).write_text(json.dumps(versions, indent=2) + "\n")
    return versions[-1]


def _load(name, folder):
    content, version = _read(name, folder)
    return content["days"], version


def _read(name, folder):
    version, content = current_version(folder), (folder / name).read_bytes()
    if _digest(content) != version["files"].get(name):
        raise ReferenceChanged(f"{name} differs from version {version['version']} of the test days. Undo the change, "
                               "or record it as a new version.")
    return json.loads(content), version


def _digest(content):
    return hashlib.sha256(content).hexdigest()


def _today():
    return datetime.now(timezone.utc).date().isoformat()
