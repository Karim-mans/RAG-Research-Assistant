"""The Sources page's list: each publisher the served index holds, with its licence, credit line and terms, and the
date of its latest release in that index.
"""

from scripts.retrieval.index import SearchIndex, serves
from scripts.retrieval.keyword import open_catalog
from scripts.sources.publishers import PUBLISHERS
from scripts.sources.registry import REGISTRY, sources


def source_list(index: SearchIndex, registry=REGISTRY) -> list[dict]:
    """Registry entries for the publishers in the archive (PUBLISHERS) that this index may show, in registry order.

    The registry also records sources that are never collected, which the site cannot serve, and the public index
    leaves out publishers marked "public_index": false.
    """
    latest = latest_releases(index)
    return [{**{field: entry.get(field) for field in ("id", "publisher", "licence", "credit", "terms_url")},
             "latest_release": latest.get(entry["id"])}
            for entry in sources(registry)
            if entry["id"] in PUBLISHERS and serves(index.publishers, entry["id"])]


def latest_releases(index: SearchIndex) -> dict[str, str]:
    """Each publisher's latest release date in the keyword index being searched, read on every request.

    That index is the one visitors search, so the dates match what they can find; the daily run records the same
    date as `latest_release` in its coverage. Served from a bundle, the index changes only at a run's switch step,
    so a failed run leaves the dates as they were. (An API pointed at the public index under data/ sees a run's
    rebuilt keyword index from its public_index step on, before the checks.) Empty until an index is built.
    """
    if not index.keywords.is_file():
        return {}
    with open_catalog(index.keywords) as (_, db):
        return dict(db.execute("SELECT source_id, max(published_on) FROM releases GROUP BY source_id"))
