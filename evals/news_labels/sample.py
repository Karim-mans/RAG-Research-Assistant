"""Draw the documents to label by a fixed rule that gives the same ones for the same archives and rules: 50 real ones for
the full check, or 20 for the recheck of electricity and renewables."""

from contextlib import closing
from datetime import date
import hashlib
from itertools import zip_longest
import re

from scripts.daily.news import listable, listed_publishers, saved
from scripts.retrieval.corpus import open_corpus
from scripts.sources.news_labels import REGIONS, TOPICS, labels, opening_words
from scripts.sources.registry import REGISTRY

SIZE = 50
PER_PUBLISHER, PER_TOPIC, PER_REGION, SEVERAL, NONE = 2, 8, 8, 5, 5

RECHECK_SIZE = 20
# The words of the items whose labels the fixes after the first check changed, or could have. They are read in what the
# sheet shows (title and opening words), never in the rules' labels: rules that chose their own items could pick the
# ones they get right.
RECHECK_WORDS = re.compile(r"\b(electric|electricity|electrical|wind(?![- ]?down)|solar|hydro|hydropower"
                           r"|hydroelectric(ity)?|nuclear|EVs?|hybrids?|Great British Energy|GB Energy)\b", re.I)
RECHECK_RULE = (f"Items whose title or opening words match {RECHECK_WORDS.pattern} (case ignored), taken in turn from "
                f"each publisher, each in an order of chance fixed by the attempt, until there are {RECHECK_SIZE}.")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def development(key):
    """Whether a document belongs to the half the rules were written on. It is never drawn: rules fitted to an item
    would pass on it whatever they are worth elsewhere."""
    return int(digest(key)[:2], 16) % 2 == 0


def real_documents(archives, registry=REGISTRY):
    """{key: document} for every document the news list could hold, with the rules' labels. The archives are only read;
    a document that two of them hold is taken from the first."""
    found = {}
    for path in archives:
        with closing(open_corpus(path)) as db:
            for source, document, copies, published in listable(db, date.max, registry):
                latest = copies[-1]
                key, extract = f"{source}|{document}", opening_words(saved(db, latest))
                found.setdefault(key, {
                    "key": key, "source_id": source, "publisher": latest["publisher"], "title": latest["shown_title"],
                    "published_on": published, "extract": extract, "link": latest["url"], "archive": path.name,
                    "snapshot_id": latest["id"], **labels(source, latest["shown_title"], extract)})
    return found


def groups(registry=REGISTRY):
    """(name, how many are needed, whether a document belongs) of each group the sample must hold enough of."""
    return [
        *((f"publisher {source}", PER_PUBLISHER, lambda item, source=source: item["source_id"] == source)
          for source in sorted(listed_publishers(registry))),
        *((f"topic {topic}", PER_TOPIC, lambda item, topic=topic: topic in item["topics"]) for topic in TOPICS),
        *((f"region {region}", PER_REGION, lambda item, region=region: item["region"] == region) for region in REGIONS),
        ("several topics", SEVERAL, lambda item: len(item["topics"]) > 1),
        ("no topic", NONE, lambda item: not item["topics"]),
        ("all items", SIZE, lambda item: True),
    ]


def draw(found, excluded=(), attempt=1, registry=REGISTRY):
    """(the chosen documents, every group with its count). The documents stand in an order of chance, a fixed one for each
    attempt. Group by group, the next ones that belong are taken until it has enough; the last group is the whole."""
    pool = _pool(found, excluded, attempt)
    chosen = {}
    for _, needed, belongs in groups(registry):
        missing = needed - sum(map(belongs, chosen.values()))
        more = [item for item in pool if belongs(item) and item["key"] not in chosen]
        for item in more[:max(0, min(missing, SIZE - len(chosen)))]:
            chosen[item["key"]] = item
    return _shuffled(chosen.values(), attempt), _counts(groups(registry), chosen.values(), pool, found)


def names_a_changed_word(item):
    return bool(RECHECK_WORDS.search(f"{item['title']} {item['extract']}"))


def draw_recheck(found, excluded=(), attempt=1):
    """(the chosen documents, the groups with their counts) for the recheck: RECHECK_RULE. Taking the publishers in turn
    spreads the items over them, where the order of chance alone would give most to the one with the most items."""
    pool = [item for item in _pool(found, excluded, attempt) if names_a_changed_word(item)]
    publishers = sorted({item["source_id"] for item in pool}, key=lambda source: digest(f"{attempt}|{source}"))
    queues = [[item for item in pool if item["source_id"] == source] for source in publishers]
    chosen = [item for turn in zip_longest(*queues) for item in turn if item][:RECHECK_SIZE]
    recheck_groups = [
        *((f"publisher {source}", 0, lambda item, source=source: item["source_id"] == source and names_a_changed_word(item))
          for source in sorted(publishers)),
        ("all items", RECHECK_SIZE, names_a_changed_word)]
    return _shuffled(chosen, attempt), _counts(recheck_groups, chosen, pool, found)


def _pool(found, excluded, attempt):
    """The documents that may be drawn, in an order of chance fixed by the attempt."""
    return sorted((item for key, item in found.items() if not development(key) and key not in excluded),
                  key=lambda item: digest(f"{attempt}|{item['key']}"))


def _counts(named_groups, chosen, pool, found):
    chosen = list(chosen)
    return [{"group": name, "needed": needed, "chosen": sum(map(belongs, chosen)),
             "available": sum(map(belongs, pool)), "documents": sum(map(belongs, found.values()))}
            for name, needed, belongs in named_groups]


def _shuffled(chosen, attempt):
    # Another order than that of the choice, which would show the groups.
    return sorted(chosen, key=lambda item: digest(f"order|{attempt}|{item['key']}"))
