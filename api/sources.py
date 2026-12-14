"""The Sources page's list: each publisher the served index holds, with its licence, credit line and terms."""

from scripts.retrieval.index import SearchIndex, serves
from scripts.sources.publishers import PUBLISHERS
from scripts.sources.registry import REGISTRY, sources


def source_list(index: SearchIndex, registry=REGISTRY) -> list[dict]:
    """Registry entries for the publishers in the archive (PUBLISHERS) that this index may show, in registry order.

    The registry also records sources that are not collected (such as Reuters), which the site never serves, and the
    public index leaves out publishers marked "public_index": false (the Bank of England).
    """
    return [{field: entry.get(field) for field in ("id", "publisher", "licence", "credit", "terms_url")}
            for entry in sources(registry)
            if entry["id"] in PUBLISHERS and serves(index.publishers, entry["id"])]
