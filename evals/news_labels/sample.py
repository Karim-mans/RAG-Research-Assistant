"""Draw the documents to label: 50 real ones, by a fixed rule that gives the same ones for the same archives and rules."""

from contextlib import closing
from datetime import date
import hashlib
import json

from scripts.daily.news import listable, listed_publishers
from scripts.retrieval.corpus import open_corpus
from scripts.sources.news_labels import REGIONS, TOPICS, labels, summary
from scripts.sources.registry import REGISTRY, sources

SIZE = 50
PER_PUBLISHER, PER_TOPIC, PER_REGION, SEVERAL, NONE = 2, 8, 8, 5, 5


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def development(key):
    """Whether a document belongs to the half the rules were written on. It is never drawn: rules fitted to an item
    would pass on it whatever they are worth elsewhere."""
    return int(digest(key)[:2], 16) % 2 == 0


def candidates(archives, registry=REGISTRY):
    """{key: document} for every document the news list could hold, with the rules' labels. The archives are only read;
    a document that two of them hold is taken from the first."""
    found = {}
    for path in archives:
        with closing(open_corpus(path)) as db:
            for source, document, copies, published in listable(db, date.max, registry):
                latest = copies[-1]
                doc = json.loads(db.execute("SELECT document_json FROM snapshots WHERE id = ?", (latest["id"],)).fetchone()[0])
                key, extract = f"{source}|{document}", summary(doc)
                found.setdefault(key, {
                    "key": key, "source_id": source, "publisher": latest["publisher"], "title": latest["shown_title"],
                    "published_on": published, "extract": extract, "link": latest["url"], "archive": path.name,
                    "snapshot_id": latest["id"], **labels(source, latest["shown_title"], extract)})
    return found


def groups(registry=REGISTRY):
    """(name, how many are needed, whether a document belongs) of each group the sample must hold enough of."""
    named = {entry["id"] for entry in sources(registry)} & listed_publishers(registry)
    return [
        *((f"publisher {source}", PER_PUBLISHER, lambda item, source=source: item["source_id"] == source)
          for source in sorted(named)),
        *((f"topic {topic}", PER_TOPIC, lambda item, topic=topic: topic in item["topics"]) for topic in TOPICS),
        *((f"region {region}", PER_REGION, lambda item, region=region: item["region"] == region) for region in REGIONS),
        ("several topics", SEVERAL, lambda item: len(item["topics"]) > 1),
        ("no topic", NONE, lambda item: not item["topics"]),
        ("all items", SIZE, lambda item: True),
    ]


def draw(found, excluded=(), attempt=1, registry=REGISTRY):
    """(the chosen documents, every group with its count). The documents stand in an order of chance, a fixed one for each
    attempt. Group by group, the next ones that belong are taken until it has enough; the last group is the whole."""
    pool = sorted((item for key, item in found.items() if not development(key) and key not in excluded),
                  key=lambda item: digest(f"{attempt}|{item['key']}"))
    chosen = {}
    for _, needed, belongs in groups(registry):
        missing = needed - sum(map(belongs, chosen.values()))
        more = [item for item in pool if belongs(item) and item["key"] not in chosen]
        for item in more[:max(0, min(missing, SIZE - len(chosen)))]:
            chosen[item["key"]] = item
    counts = [{"group": name, "needed": needed, "chosen": sum(map(belongs, chosen.values())),
               "available": sum(map(belongs, pool)), "documents": sum(map(belongs, found.values()))}
              for name, needed, belongs in groups(registry)]
    # Another order than that of the choice, which would show the groups.
    return sorted(chosen.values(), key=lambda item: digest(f"order|{attempt}|{item['key']}")), counts
