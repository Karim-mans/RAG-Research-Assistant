"""The Sources page's list: each publisher the served index holds, with its licence, credit line and terms, the
date of its latest release in that index and the date collection has reached.
"""

from scripts.retrieval.index import SearchIndex, serves
from scripts.retrieval.keyword import open_catalog
from scripts.sources.publishers import PUBLISHERS
from scripts.sources.registry import REGISTRY, sources


def source_list(index: SearchIndex, registry=REGISTRY, *, collected: dict[str, str] | None = None) -> list[dict]:
    """Registry entries for the publishers in the archive (PUBLISHERS) that this index may show, in registry order.

    The registry also records sources that are never collected, which the site cannot serve, and the public index
    leaves out publishers marked "public_index": false. `collected` is each publisher's collection date from the last
    successful daily run (api/events.py); a publisher it lacks has none yet. The two dates differ on purpose: a quiet
    publisher's latest release stays old while collection, the date the site last checked it, moves on.
    """
    latest = latest_releases(index)
    collected = collected or {}
    return [{**{field: entry.get(field) for field in ("id", "publisher", "licence", "credit", "terms_url")},
             "latest_release": latest.get(entry["id"]), "collected_through": collected.get(entry["id"])}
            for entry in sources(registry)
            if entry["id"] in PUBLISHERS and serves(index.publishers, entry["id"])]


def latest_releases(index: SearchIndex) -> dict[str, str]:
    """Each publisher's latest release date in the keyword index being searched, read on every request.

    That index is the one visitors search, so the dates match what they can find; the daily run records the same
    date as `latest_release` in its coverage. The public index is served only from a bundle (api/config.py), which
    changes only at a run's switch step, so a failed run leaves the dates as they were. Empty until an index is built.
    """
    if not index.keywords.is_file():
        return {}
    with open_catalog(index.keywords) as (_, db):
        return dict(db.execute("SELECT source_id, max(published_on) FROM releases GROUP BY source_id"))
