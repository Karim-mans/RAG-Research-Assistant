"""The strip's files and the switch of each outlet.

The registry (sources.json) names an outlet's feed under `headlines`: the `outlet` as shown, the `feed`, a pattern its
links must match whole (`link`, which starts with the outlet's own https address), what the feed's times mean (`time`:
"published" or "updated") and the `credit`. Beside the bundles, on the data disk, are two private files:

    headlines-on.json  the outlets Karim switched on. Only those are read and shown. No file, or one that cannot be
                       read, means none.
    headlines.json     what was last read from each outlet, and when

The public folder's headlines.json holds what may be shown of it. It is in no publication, so no bundle or rollback
moves it, and it is written again whenever an outlet or a data series is switched. A page hides an outlet that was last
read more than three days ago (web/src/topic/Headlines.tsx).
"""

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
import json
import os
from pathlib import Path

from scripts.deploy.permitted import may_quote
from scripts.sources.permissions import permissions
from scripts.sources.registry import REGISTRY, sources

from . import feeds

DECISIONS = "headlines-on.json"
HEADLINES = "headlines.json"
FORMAT = "headlines/1"
SHOWN_FOR = timedelta(days=3)  # since an outlet was last read; STALE_MS in web/src/topic/Headlines.tsx


@dataclass(frozen=True)
class Outlet:
    id: str
    outlet: str
    feed: str
    link: str
    time: str
    credit: str


def outlets(registry=REGISTRY):
    return {source["id"]: Outlet(source["id"], **source["headlines"])
            for source in sources(registry) if "headlines" in source}


def switched_on(root):
    """Each outlet switched on, with when."""
    on = _read(Path(root) / DECISIONS).get("on")
    return on if isinstance(on, dict) else {}


def switch(root, ids, *, on, now):
    """Save that these outlets are on or off. The caller holds the publish lock."""
    decisions = switched_on(root)
    for outlet in ids:
        if on:
            decisions.setdefault(outlet, now)
        else:
            decisions.pop(outlet, None)
    _write(Path(root) / DECISIONS, {"on": decisions})


def refresh(ids, now, *, read=feeds.read, registry=REGISTRY):
    """Read these outlets' feeds. Returns what was read, by outlet, and why each of the others was not."""
    found, failed = {}, {}
    moment, known = datetime.fromisoformat(now), outlets(registry)
    for id_ in ids:
        outlet = known[id_]
        try:
            headlines = feeds.headlines(read(outlet.feed), outlet.link, moment)
            found[id_] = {"refreshed_at": now, "headlines": [asdict(each) for each in headlines]}
        except Exception as error:  # whatever one feed does, the others are read
            failed[id_] = f"{type(error).__name__}: {error}"[:200]  # it can quote the feed
    return found, failed


def save(root, found):
    """Keep what was read; an outlet that was not read keeps what it had. The caller holds the publish lock."""
    path = Path(root) / HEADLINES
    _write(path, {"format": FORMAT, "outlets": {**_saved(path), **found}})


def publish(root, public, *, registry=REGISTRY):
    """Write the public file. The caller holds the publish lock.

    It is empty while any data series may not be quoted: like report text, a headline can state a price in words."""
    saved = _saved(Path(root) / HEADLINES)
    on = switched_on(root) if may_quote(permissions(root, registry)) else {}
    shown = [{"id": each.id, "outlet": each.outlet, "time": each.time, "credit": each.credit, **saved[each.id]}
             for each in outlets(registry).values() if each.id in on and each.id in saved]
    _write(Path(public) / HEADLINES, {"format": FORMAT, "outlets": shown})


def held(root, *, registry=REGISTRY):
    """The outlets switched on that have headlines, whether or not they may be shown now."""
    saved, on = _saved(Path(root) / HEADLINES), switched_on(root)
    return frozenset(id_ for id_ in outlets(registry) if id_ in on and saved.get(id_, {}).get("headlines"))


def shown(public, now):
    """The outlets whose headlines the pages show, by the public file: the page hides one last read too long ago."""
    found = _read(Path(public) / HEADLINES).get("outlets") or []
    return frozenset(each["id"] for each in found if _is_recent(each.get("refreshed_at"), now))


def _is_recent(read_at, now):
    try:
        return now - datetime.fromisoformat(read_at) <= SHOWN_FOR
    except (TypeError, ValueError):
        return False


def withdraw(public):
    """Take the strip down, for when it cannot be written again without what was switched off."""
    (Path(public) / HEADLINES).unlink(missing_ok=True)


def _saved(path):
    found = _read(path).get("outlets")
    return found if isinstance(found, dict) else {}


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path, content):
    """In one step, and on the disk before anything is published from it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}")
    with partial.open("w", encoding="utf-8") as file:
        file.write(json.dumps(content, ensure_ascii=False, indent=1) + "\n")
        file.flush()
        os.fsync(file.fileno())
    os.replace(partial, path)
