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
# Words of the items each fix after the first check changed, with how many items must name them. They are read in what
# the sheet shows (title and opening words), never in the rules' labels: rules that chose their own items could pick the
# ones they get right. An item counts towards every group whose words it names.
RENEWABLE_SOURCE = r"wind(?![- ]?down)|solar|hydro|hydropower|hydroelectric(ity)?|geothermal|tidal"
FUSION = r"fusion"
CARS = r"EVs?|hybrids?|(electric|plug-in)[- ]?(vehicles?|cars?|vans?|trucks?|bus(es)?|SUVs?)|battery[- ]electric"
RECHECK_WORDS = {
    "renewable source": (4, RENEWABLE_SOURCE),
    "Great British Energy": (3, r"Great British Energy|GB Energy"),
    "fusion": (3, FUSION),
    "electric or hybrid cars": (3, CARS),
    # Electricity on its own: an item that also names a renewable source, fusion or cars is in that group instead.
    "electricity without a renewable source": (4, r"electric|electricity|electrical|grid|nuclear|power (plants?|stations?)"
                                                  r"|batter(y|ies)"),
}
WITHOUT = re.compile(rf"\b({RENEWABLE_SOURCE}|{FUSION}|{CARS})\b", re.I)
RECHECK_RULE = (
    "Items whose title or opening words (case ignored) match each group's words: "
    + "; ".join(f"at least {needed} {name} ({words})" for name, (needed, words) in RECHECK_WORDS.items())
    + f"; the last naming none of {WITHOUT.pattern}. Group by group, in an order that takes the publishers in turn, each "
    f"in an order of chance fixed by the attempt, the next items are taken until the group has enough; then items that "
    f"name any group's words, in the same order, until there are {RECHECK_SIZE}.")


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
    chosen = _take(groups(registry), pool, SIZE)
    return _shuffled(chosen, attempt), _counts(groups(registry), chosen, pool, found)


def recheck_groups():
    """(name, how many are needed, whether a document belongs) of each word group of the recheck; the last is the whole."""
    def names(words, without=None):
        pattern = re.compile(rf"\b({words})\b", re.I)
        return lambda item: bool(pattern.search(text := f"{item['title']} {item['extract']}")) and not (
            without and without.search(text))
    named = [(name, needed, names(words, WITHOUT if name.startswith("electricity") else None))
             for name, (needed, words) in RECHECK_WORDS.items()]
    return [*named, ("all items", RECHECK_SIZE, lambda item: any(belongs(item) for _, _, belongs in named))]


def draw_recheck(found, excluded=(), attempt=1):
    """(the chosen documents, the groups with their counts) for the recheck: RECHECK_RULE. Taking the publishers in turn
    spreads each group over them, where the order of chance alone would give most to the one with the most items."""
    pool = _pool(found, excluded, attempt)
    publishers = sorted({item["source_id"] for item in pool}, key=lambda source: digest(f"{attempt}|{source}"))
    queues = [[item for item in pool if item["source_id"] == source] for source in publishers]
    in_turn = [item for turn in zip_longest(*queues) for item in turn if item]
    chosen = _take(recheck_groups(), in_turn, RECHECK_SIZE)
    return _shuffled(chosen, attempt), _counts(recheck_groups(), chosen, pool, found)


def _take(named_groups, pool, size):
    """Group by group, the next documents of the pool that belong, until the group has enough or `size` are taken."""
    chosen = {}
    for _, needed, belongs in named_groups:
        missing = needed - sum(map(belongs, chosen.values()))
        more = [item for item in pool if belongs(item) and item["key"] not in chosen]
        for item in more[:max(0, min(missing, size - len(chosen)))]:
            chosen[item["key"]] = item
    return list(chosen.values())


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
