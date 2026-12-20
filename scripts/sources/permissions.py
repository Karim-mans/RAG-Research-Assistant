"""What may be done with each data series, and which are switched off.

The registry (sources.json) lists a source's series under `series`. An entry holds the series' `id` and `label`, the
`credit` line to show beside it ({date} stands for how far its values go), and four permissions, each true or false:
`show` it on the pages, offer it for `download`, `quote` the report text about it, and give it to the `model`. An entry
with a field missing counts as no entry, and a series with no entry is not published. `explorer_series` names the outlook
series whose Explorer file carries the values, for a series with no file of its own.

Karim switches a series off with `python -m scripts.deploy series off ID`. That decision is kept in a file beside the
bundles, on the data disk, so no bundle, rollback, nightly run or deploy replaces it, and every publication applies it
(scripts/deploy/publish.py). No file means nothing was switched off. A file that cannot be read means everything is off,
since it may have named any series.
"""

from dataclasses import dataclass
from datetime import datetime, UTC
import json
import os
from pathlib import Path

from .registry import REGISTRY, public_publishers, publishers_besides_eia, sources

DECISIONS = "series-off.json"
PERMISSIONS = ("show", "download", "quote", "model")


@dataclass(frozen=True)
class Terms:
    id: str
    label: str
    credit: str
    show: bool
    download: bool
    quote: bool
    model: bool
    explorer_series: str | None = None


@dataclass(frozen=True)
class Permissions:
    terms: dict[str, Terms]
    off: frozenset[str]
    not_eia: frozenset[str] = frozenset()  # the sources known to be another publisher's

    def may(self, permission, series_id):
        """Whether a series is on the site and the registry allows this use of it."""
        terms = self.terms.get(series_id)
        return bool(terms and terms.show and series_id not in self.off and getattr(terms, permission))


    def shows_observations(self, series_id):
        """Whether the latest observations in an outlook series' Explorer file may be shown."""
        carried = [terms.id for terms in self.terms.values() if terms.explorer_series == series_id]
        return self.may("show", series_id) and bool(carried) and all(self.may("show", each) for each in carried)


def permissions(root=None, registry=REGISTRY):
    """The registry's terms and, where the bundles are served from `root`, the series switched off there."""
    terms = series_terms(registry)
    return Permissions(terms, frozenset(_decisions(root, terms) if root else ()), publishers_besides_eia(registry))


def series_terms(registry=REGISTRY):
    public = public_publishers(registry)
    found = {}
    for source in sources(registry):
        for entry in source.get("series", ()) if source["id"] in public else ():
            texts = [entry.get(field) for field in ("id", "label", "credit")]
            uses = [entry.get(use) for use in PERMISSIONS]
            if all(isinstance(t, str) and t.strip() for t in texts) and all(isinstance(u, bool) for u in uses):
                found[entry["id"]] = Terms(*texts, *uses, entry.get("explorer_series"))
    return found


def switch(root, series_ids, *, off, registry=REGISTRY):
    """Save that these series are off, or on again. The caller holds the publish lock."""
    terms = series_terms(registry)
    decisions = _decisions(root, terms)
    for series_id in series_ids:
        if off:
            decisions.setdefault(series_id, datetime.now(UTC).isoformat(timespec="seconds"))
        else:
            decisions.pop(series_id, None)
    path = Path(root) / DECISIONS
    partial = path.with_suffix(".partial")
    with partial.open("w", encoding="utf-8") as file:
        file.write(json.dumps({"off": decisions}, indent=1) + "\n")
        file.flush()
        os.fsync(file.fileno())  # a power cut must not leave the decision behind the files published from it
    partial.replace(path)


def _decisions(root, terms):
    """Each series switched off, with when."""
    try:
        off = json.loads((Path(root) / DECISIONS).read_text(encoding="utf-8"))["off"]
        if isinstance(off, dict):
            return off
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return dict.fromkeys(terms, "the file of decisions cannot be read")
