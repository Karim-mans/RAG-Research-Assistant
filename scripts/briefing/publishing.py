"""Whether briefings are published, or kept private as trials.

The setting is a file beside the bundles (on the data disk, like the series switched off), so no bundle, rollback,
nightly run or deploy changes it. Publishing is on only when the file says exactly {"on": true}. A missing file, one
that cannot be read, or anything else means off: a briefing is never made public by accident. Only Karim's explicit
command turns it on.
"""

import json
from pathlib import Path

SETTING = "briefing-publishing.json"


def is_on(root):
    """Whether briefings may be published from the bundles served at `root`."""
    try:
        setting = json.loads((Path(root) / SETTING).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # UnicodeDecodeError is a ValueError
        return False
    return isinstance(setting, dict) and setting.get("on") is True


def described(root):
    return "on" if is_on(root) else "off"
