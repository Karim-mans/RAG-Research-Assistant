"""Journalism in the briefing: which outlets may contribute, how their reporting is named, and how a story that an
official publisher also released is kept to one item.

An outlet may contribute only if its registry entry says `"briefing": "journalism"` and it is in the public index
(scripts/sources/registry.py: briefing_publishers). It stays unofficial everywhere else: the news lists hold official
publishers only.

Every outlet document is one of two kinds, told apart by its address:

    original   the outlet's own report
    roundup    its digest of what other outlets reported, so its facts are second-hand

Two rules, both plain code (`problems`), hold every sentence of an item:

- a sentence with no official support names the outlet, and says "roundup" if all it has is a roundup;
- a number an official claim or figure of the item states is taken from there, never from the outlet's report of it.

A story is kept to one item in three places:

- an original report is tied to the official document it reports on (`official_match`), so picks of the two are merged;
- it is left out if that document was already on an earlier night's list;
- after research, a pick resting on outlets alone is dropped when another pick has the same story (`repeats`).

A roundup holds many stories, so sharing one says nothing about two picks and never merges them.
"""

from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qsl, urlencode, urlsplit

from scripts.sources.registry import REGISTRY, briefing_outlets, sources

ORIGINAL, ROUNDUP = "original", "roundup"
# Clean Energy Wire's digests are at /news/brief-5-august-25. An outlet with no rule here has original reports only.
ROUNDUP_PATHS = {"clew": re.compile(r"^/news/(in-)?brief-\d{1,2}-[a-z]+-\d{2,4}(-\d+)?/?$")}
# How much of an outlet's text the picking call is shown: a roundup's title says nothing about its stories.
OPENING = {ORIGINAL: 500, ROUNDUP: 2000}
# An outlet reports a release on its day or soon after; an older document it links to is background.
REPORTED_WITHIN = timedelta(days=3)

_WORD = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)*")
_COMMON = frozenset("a an and are as at be by for from has have in into is it its new of on or over says say than that "
                    "the their this to up was were will with after amid more most us eu uk".split())
_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?(?:\s?(?:%|per ?cent\b))?", re.I)


def reporting(source, url):
    """Whether an outlet's document is its own report or a roundup of others'."""
    rule = ROUNDUP_PATHS.get(source)
    return ROUNDUP if rule and rule.match(urlsplit(url or "").path) else ORIGINAL


def opening(doc, kind):
    """The first words of an outlet's document, cut at a word, for the picking call."""
    text = " ".join(doc.get("paragraphs") or ())
    return text if len(text) <= OPENING[kind] else text[:OPENING[kind]].rsplit(" ", 1)[0] + " …"


# The same story in an official release


def words(text):
    """The words that say what a title is about, plurals as singulars."""
    found = _WORD.findall(re.sub(r"\b([a-z])\.([a-z])\.", r"\1\2", (text or "").lower()))
    return {word.removesuffix("s") if len(word) > 3 else word for word in found if word not in _COMMON}


def address(url):
    """An address without what does not name the page: scheme, www, tracking, fragment and a last slash."""
    parts = urlsplit(url or "")
    query = urlencode([(key, value) for key, value in parse_qsl(parts.query) if not key.startswith("utm_")])
    return (parts.hostname or "").removeprefix("www."), parts.path.rstrip("/"), query


def official_match(title, links, published, official):
    """The official document an original report is about, or None. `official` are dicts with url, title and
    published_on. It must be dated at most REPORTED_WITHIN before the report, and either be linked from it with two
    title words in common, or have nearly the same title. A link alone is not enough: reports link to background."""
    linked = {address(link["url"]) for link in links or ()}
    ours, best = words(title), None
    for each in official:
        if not each["published_on"] or not each["title"]:
            continue
        age = date.fromisoformat(published) - date.fromisoformat(each["published_on"][:10])
        if not timedelta(0) <= age <= REPORTED_WITHIN:
            continue
        theirs = words(each["title"])
        shared = len(ours & theirs)
        alike = shared / len(ours | theirs) if shared else 0
        if (address(each["url"]) in linked and shared >= 2) or (shared >= 4 and alike >= 0.6):
            if best is None or alike > best[0]:
                best = alike, each
    return best and best[1]


# Who said it


def origins(archive, snapshots, registry=REGISTRY):
    """{snapshot-N: {"reported_by", "reporting"}} of the snapshots that are an outlet's; an official one has no entry."""
    outlets = briefing_outlets(registry)
    if not snapshots or not outlets:
        return {}
    names = {entry["id"]: entry["publisher"] for entry in sources(registry)}
    marks = ",".join("?" * len(snapshots))
    with closing(sqlite3.connect(Path(archive).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(f"SELECT id, url, document_json ->> '$.source' FROM snapshots WHERE id IN ({marks})",
                          sorted(snapshots)).fetchall()
    return {f"snapshot-{id_}": {"reported_by": names[source], "reporting": reporting(source, url)}
            for id_, url, source in rows if source in outlets}


def claim_origin(claim, found):
    """What a claim says of its source when outlets are all it has: the outlet, and "roundup" only if nothing but
    roundups support it. Empty when any quote is an official document's or a checked figure's."""
    known = [found.get(citation.get("entry")) for citation in claim["citations"]]
    if not known or not all(known):
        return {}
    return next((each for each in known if each["reporting"] == ORIGINAL), known[0])


def telling(text):
    """The numbers that can tell a story: no years, days of a month or other small counts."""
    found = set()
    for number in _NUMBER.findall(text):
        bare = re.sub(r"[^\d.]", "", number).rstrip(".")
        percent = not number.strip()[-1].isdigit()
        year = re.fullmatch(r"(19|20)\d\d", number) is not None
        if percent or "." in bare or float(bare) > 31 and not year:
            found.add(bare)
    return found


def _text(entry):
    return entry.get("statement") or entry.get("text") or ""


def problems(text, rests_on, given):
    """Why a sentence breaks the two rules above. `given` are the claims and figures of its item, by id."""
    named = [given[each] for each in rests_on]
    outlets = [each for each in named if each.get("reported_by")]
    if not outlets:
        return []
    found, official = [], [each for each in named if not each.get("reported_by")]
    held = set().union(*(telling(_text(each)) for each in official))
    for number in sorted(telling(text) - held):
        primary = next((key for key, each in given.items()
                        if not each.get("reported_by") and number in telling(_text(each))), None)
        if primary:
            found.append(f"the number {number} is stated by the official source in {primary}, so rest it on that")
        elif official and not all(each["reported_by"] in text for each in outlets if number in telling(_text(each))):
            found.append(f"the number {number} comes from {outlets[0]['reported_by']} alone, which it does not name")
    if official:
        return found
    for outlet in dict.fromkeys(each["reported_by"] for each in outlets):
        if outlet.lower() not in text.lower():
            found.append(f"it rests on {outlet}'s reporting and does not name it")
    if all(each["reporting"] == ROUNDUP for each in outlets) and "roundup" not in text.lower():
        found.append("it rests on a roundup of other outlets' reports and does not say so")
    return found


# The same story in two picks


def rank(pick, by_id):
    """0 if the pick rests on anything official, 1 on an outlet's own report, 2 on roundups alone."""
    kinds = [by_id[each].get("reporting") for each in pick["rests_on"]]
    return 0 if None in kinds else 1 if ORIGINAL in kinds else 2


def same_story(outlet_pick, other, research, roundups):
    """Why a pick resting on outlets alone tells the other pick's story, or None. Either one of its new claims also
    quotes a document the other pick rests on, or the two share the numbers that tell them: two, or one with two
    words of their names. Roundups are no evidence, since they hold many stories."""
    ours = [claim for claim in research[outlet_pick["id"]]["claims"] if claim.get("on_new")]
    theirs = research[other["id"]]["claims"]
    for claim in ours:
        quoted = {citation.get("entry") for citation in claim["citations"]} - set(outlet_pick["rests_on"]) - roundups
        if shared := quoted & set(other["rests_on"]):
            return f"{claim['id']} also quotes {min(shared)}"
    numbers = set().union(*(telling(each["statement"]) for each in ours)) & \
        set().union(*(telling(each["statement"]) for each in theirs))
    named = words(outlet_pick["development"]) & words(other["development"])
    if len(numbers) >= 2 or numbers and len(named) >= 2:
        return f"both state {', '.join(sorted(numbers))}"
    return None


def repeats(picks, research, by_id):
    """(picks to write from, those left out as another pick's story). What rests on an official source stays, then an
    outlet's own report before a roundup, then the model's order."""
    roundups = {key for key, entry in by_id.items() if entry.get("reporting") == ROUNDUP}
    kept, dropped = [], []
    for pick in sorted(picks, key=lambda each: rank(each, by_id)):
        for other in kept if rank(pick, by_id) else ():
            if reason := same_story(pick, other, research, roundups):
                dropped.append({"pick": pick["id"], "same_story_as": other["id"], "reason": reason})
                break
        else:
            kept.append(pick)
    return [pick for pick in picks if pick in kept], dropped
