"""Whether briefings are published, or kept private as trials.

The setting is a file beside the bundles (on the data disk, like the series switched off), so no bundle, rollback,
nightly run or deploy changes it. Publishing is on only when the file says exactly {"on": true}. A missing file, one
that cannot be read, or anything else means off: a briefing is never made public by accident. Only Karim's explicit
command turns it on (`python -m scripts.deploy briefings on`, refused until the final test, the nightly source coverage
and ten trial nights allow it: scripts/deploy/briefing_ready.py), and only for the nights after it: a trial made while
it was off is never published. Turning it off stops new briefings; those already published stay.
"""

import json
import os
from pathlib import Path

SETTING = "briefing-publishing.json"


def is_on(root):
    """Whether briefings may be published from the bundles served at `root`."""
    try:
        setting = json.loads((Path(root) / SETTING).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # UnicodeDecodeError is a ValueError
        return False
    return setting == {"on": True} and setting["on"] is True  # exactly this, nothing more (1 == True)


def described(root):
    return "on" if is_on(root) else "off"


def switch(root, *, on):
    """Save Karim's decision: on publishes the next nights' briefings, off keeps them as private trials. Published
    briefings stay as they are either way. Written in one step, so a reader never finds half a setting (which would
    read as off). The caller holds the publish lock (scripts.deploy.publish)."""
    path = Path(root) / SETTING
    partial = path.with_name(f".{SETTING}")
    partial.write_text(json.dumps({"on": bool(on)}), encoding="utf-8")
    os.replace(partial, path)
