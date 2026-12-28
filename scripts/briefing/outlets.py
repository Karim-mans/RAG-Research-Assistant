"""Journalism in the briefing: which outlets may contribute, how their reporting is named, and how a story that an
official publisher also released is kept to one item.

An outlet may contribute only if its registry entry says `"briefing": "journalism"` and it is in the public index
(scripts/sources/registry.py: briefing_publishers). It stays unofficial everywhere else: the news lists hold official
publishers only.

Every outlet document is one of three kinds. The first is told apart by its address, the others by the credit line
that Clean Energy Wire puts above a report ("Handelsblatt", or "Clean Energy Wire / Die Zeit"):

    roundup    a digest of what others reported, one line each ("Reuters: ..."), so its facts are second-hand
    relayed    a report credited to other outlets alone, so its facts are second-hand too
    original   any other report: the outlet's own work, even where it also credits others

Three rules, all plain code (`problems`), hold every sentence of an item:

- a sentence with no official support names the outlet, and says "roundup" if all it has is a roundup;
- if all it has is second-hand, it also names who reported it first, when the outlet's text says who (`credits`);
- a number an official claim or figure of the item states is taken from there, never from the outlet's report of it;
  a number is stated when written the same or, if it shows decimals, rounded as the amount check rounds
  (rounding.py), so an outlet's "$3.79" is EIA's 3.789360167 dollars.

A story is kept to one item in four places:

- a report, or one story of a roundup, is tied to the official document it tells (`official_match`), so picks of a
  report and its release are merged;
- it is left out if that document was already on an earlier night's list, a roundup losing that story alone;
- after research, a pick resting on outlets alone is dropped when another pick has the same story (`repeats`);
- after research, any pick is dropped when all it found is what another pick quotes too, as when the model asks two
  questions of one release that has one story.

A roundup holds many stories, so sharing one says nothing about two picks and never merges them. Names and dates in
common do not count either: two different stories of one day often name the same country, ministry or company.
"""

from contextlib import closing
from datetime import date, timedelta
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qsl, urlencode, urlsplit

from scripts.sources.registry import REGISTRY, briefing_outlets, sources
from scripts.sources.roundups import is_roundup

from .rounding import same_number

KINDS = ORIGINAL, RELAYED, ROUNDUP = "original", "relayed", "roundup"  # best first
# How much of an outlet's text the picking call is shown: a roundup's title says nothing about its stories.
OPENING = {ORIGINAL: 500, RELAYED: 500, ROUNDUP: 2000}
# The longest credit before a roundup's headline ("Frankfurter Allgemeine Zeitung: ...").
LONGEST_CREDIT = 60
# An outlet reports a release on its day or soon after; an older document it links to is background.
REPORTED_WITHIN = timedelta(days=3)

_WORD = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)*")
_COMMON = frozenset("a an and are as at be by for from has have in into is it its new of on or over says say than that "
                    "the their this to up was were will with after amid more most us eu uk".split())
# Words that many of a night's energy stories share, so two picks named with them need not be one story.
_GENERIC = frozenset("january february march april may june july august september october november december jan feb mar "
                     "apr jun jul aug sep sept oct nov dec energy price power gas oil electricity market supply demand "
                     "term short long outlook forecast report record high low rise fall cut week month year".split())
_YEAR = re.compile(r"(19|20)\d\d")
_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?(?:\s?(?:%|per ?cent\b))?", re.I)


def credit_line(doc):
    """The names in the credit line above a report, or none. The collector keeps it as the first paragraph and as a
    label; a first paragraph that is no label is the report's own text."""
    first = next(iter(doc.get("paragraphs") or ()), "")
    return [name.strip() for name in first.split(" / ") if name.strip()] if first in (doc.get("source_labels") or ()) else []


def reporting(source, url, doc, outlet):
    """Which of the three kinds an outlet's document is. `outlet` is the outlet's name, as a credit line gives it."""
    if is_roundup(source, url):
        return ROUNDUP
    named = credit_line(doc)
    return RELAYED if named and outlet not in named else ORIGINAL


def stories(doc):
    """A roundup's stories as [{"credit", "headline", "text", "url"}]. A headline is a paragraph that starts with a name
    and a colon and is otherwise a link; what follows it belongs to it."""
    labels, found = {link["label"]: link["url"] for link in doc.get("links") or () if link.get("label")}, []
    for paragraph in doc.get("paragraphs") or ():
        credit, colon, headline = paragraph.partition(": ")
        if colon and len(credit) <= LONGEST_CREDIT and headline.strip() in labels:
            found.append({"credit": credit.strip(), "headline": headline.strip(), "text": paragraph,
                          "url": labels[headline.strip()]})
        elif found:
            found[-1]["text"] += f" {paragraph}"
    return found


def opening(doc, kind, without=()):
    """The first words of an outlet's document, cut at a word, for the picking call. `without` are texts of a roundup's
    stories to leave out."""
    text = " ".join([story["text"] for story in stories(doc) if story["text"] not in without] if without
                    else doc.get("paragraphs") or ())
    return text if len(text) <= OPENING[kind] else text[:OPENING[kind]].rsplit(" ", 1)[0] + " …"


# The same story in an official release


def words(text):
    """The words that say what a title is about, plurals as singulars. No years and nothing of one or two letters: the
    "2024" and the "s" of "China's" two titles share say nothing."""
    found = _WORD.findall(re.sub(r"\b([a-z])\.([a-z])\.", r"\1\2", (text or "").lower()))
    return {word.removesuffix("s") if len(word) > 3 else word for word in found
            if word not in _COMMON and len(word) > 2 and not _YEAR.fullmatch(word)}


def address(url):
    """An address without what does not name the page: scheme, www, tracking, fragment and a last slash."""
    parts = urlsplit(url or "")
    query = urlencode([(key, value) for key, value in parse_qsl(parts.query) if not key.startswith("utm_")])
    return (parts.hostname or "").removeprefix("www."), parts.path.rstrip("/"), query


def official_match(title, links, published, official, *, story=False):
    """The official document that a report, or a `story` of a roundup, tells, or None. `official` are dicts with url,
    title and published_on. It must be dated at most REPORTED_WITHIN before, and one of these must hold:

    - it is linked, with two title words in common. A report links to background too, so its link alone is not enough;
      a roundup's story links to nothing but what it tells, so there it is;
    - the titles are nearly the same.

    A number in common is not enough, even with title words: over the whole archive it tied only unrelated stories, and
    a wrong tie hides a story."""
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
        if (address(each["url"]) in linked and (story or shared >= 2)) or (shared >= 4 and alike >= 0.6):
            if best is None or alike > best[0]:
                best = alike, each
    return best and best[1]


# Who said it


def documents(archive, snapshots):
    """[(id, address, document)] of the archive's snapshots with these ids."""
    marks = ",".join("?" * len(snapshots))
    with closing(sqlite3.connect(Path(archive).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(f"SELECT id, url, document_json FROM snapshots WHERE id IN ({marks})",
                          sorted(snapshots)).fetchall()
    return [(id_, url, json.loads(saved)) for id_, url, saved in rows]


def publishers(archive, snapshots, registry=REGISTRY):
    """{snapshot-N: {"publisher"}} of the snapshots, official or an outlet's, with the name of the "publication" where a
    publisher has several ("EIA", "Short-Term Energy Outlook"). One that came out after the meeting it records, as the
    Fed's minutes do, also says when that ended ("meeting_ended"), since its own date is not the day of what it
    reports."""
    names, found = {entry["id"]: entry["publisher"] for entry in sources(registry)}, {}
    for id_, _, doc in documents(archive, snapshots) if snapshots else ():
        ended, published = doc.get("meeting_ended_on"), doc.get("published_on")
        publisher, _, publication = names.get(doc["source"], doc["source"]).partition(" · ")
        found[f"snapshot-{id_}"] = {"publisher": publisher, **({"publication": publication} if publication else {}),
                                    **({"meeting_ended": ended} if ended and published and ended < published else {})}
    return found


def origins(archive, snapshots, registry=REGISTRY):
    """{snapshot-N: {"reported_by", "reporting", "credits", "stories"}} of the snapshots that are an outlet's; an
    official one has no entry. `credits` are the others in a report's credit line, `stories` a roundup's."""
    outlets = briefing_outlets(registry)
    if not snapshots or not outlets:
        return {}
    names = {entry["id"]: entry["publisher"] for entry in sources(registry)}
    found = {}
    for id_, url, doc in documents(archive, snapshots):
        if doc["source"] in outlets:
            name = names[doc["source"]]
            kind = reporting(doc["source"], url, doc, name)
            found[f"snapshot-{id_}"] = {"reported_by": name, "reporting": kind,
                                        "credits": [each for each in credit_line(doc) if each != name],
                                        "stories": stories(doc) if kind == ROUNDUP else []}
    return found


def _credits(citation, origin):
    """Who first reported a quote, as far as the outlet's document says."""
    quote = " ".join(citation.get("quote", "").split())
    return origin["credits"] + [story["credit"] for story in origin["stories"]
                                if quote and quote in " ".join(story["text"].split())]


def claim_origin(claim, found):
    """What a claim says of its source when outlets are all it has: the outlet, the best kind of report behind it (own,
    then relayed, then roundup) and who that credits. Empty when any quote is an official document's or a checked
    figure's."""
    known = [found.get(citation.get("entry")) for citation in claim["citations"]]
    if not known or not all(known):
        return {}
    best = min(known, key=lambda each: KINDS.index(each["reporting"]))
    credits = dict.fromkeys(name for citation, each in zip(claim["citations"], known)
                            if each["reporting"] == best["reporting"] for name in _credits(citation, each))
    return {"reported_by": best["reported_by"], "reporting": best["reporting"], **({"credits": list(credits)} if credits else {})}


def gives(text, credit):
    """Whether a sentence names who is credited, with or without its "The"."""
    return re.search(rf"(?<!\w){re.escape(re.sub(r'^the ', '', credit, flags=re.I))}(?!\w)", text, re.I) is not None


def telling(text):
    """The numbers that can tell a story: no years, days of a month or other small counts."""
    found = set()
    for number in _NUMBER.findall(text):
        bare = re.sub(r"[^\d.]", "", number).rstrip(".")
        percent = not number.strip()[-1].isdigit()
        year = _YEAR.fullmatch(number) is not None
        if percent or "." in bare or float(bare) > 31 and not year:
            found.add(bare)
    return found


def _text(entry):
    return entry.get("statement") or entry.get("text") or ""


def states(entry, number):
    """Whether a claim or figure states a sentence's number, as written or rounded as the amount check rounds (an
    outlet's "$3.79" is EIA's 3.789360167 dollars)."""
    return any(same_number(number, each) for each in telling(_text(entry)))


def problems(text, rests_on, given):
    """Why a sentence breaks the rules above. `given` are the claims and figures of its item, by id."""
    named = [given[each] for each in rests_on]
    outlets = [each for each in named if each.get("reported_by")]
    if not outlets:
        return []
    found, official = [], [each for each in named if not each.get("reported_by")]
    for number in sorted(telling(text)):
        if any(states(each, number) for each in official):
            continue
        primary = next((key for key, each in given.items() if not each.get("reported_by") and states(each, number)),
                       None)
        if primary:
            found.append(f"the number {number} is stated by the official source in {primary}, so rest it on that")
        elif official and not all(each["reported_by"] in text for each in outlets if states(each, number)):
            found.append(f"the number {number} comes from {outlets[0]['reported_by']} alone, which it does not name")
    if official:
        return found
    for outlet in dict.fromkeys(each["reported_by"] for each in outlets):
        if outlet.lower() not in text.lower():
            found.append(f"it rests on {outlet}'s reporting and does not name it")
    if all(each["reporting"] == ROUNDUP for each in outlets) and "roundup" not in text.lower():
        found.append("it rests on a roundup of other outlets' reports and does not say so")
    if all(each["reporting"] != ORIGINAL for each in outlets):
        for each in outlets:
            if each.get("credits") and not any(gives(text, credit) for credit in each["credits"]):
                found.append(f"it is second-hand and does not name who reported it first: {' or '.join(each['credits'])}")
    return list(dict.fromkeys(found))


# The same story in two picks


def rank(pick, by_id):
    """0 if the pick rests on anything official, then an outlet's own report, a relayed one, and roundups alone last."""
    return min((None, *KINDS).index(by_id[each].get("reporting")) for each in pick["rests_on"])


def same_story(outlet_pick, other, research, by_id):
    """Why a pick resting on outlets alone tells the other pick's story, or None. One of its new claims quotes a
    roundup's story of a release the other pick rests on, or quotes a document the other rests on; or the two share the
    numbers that tell them, with two words of their names that are not generic. A roundup in common is no evidence in
    itself, since it holds many stories."""
    roundups = {key for key, entry in by_id.items() if entry.get("reporting") == ROUNDUP}
    ours = [claim for claim in research[outlet_pick["id"]]["claims"] if claim.get("on_new")]
    theirs = research[other["id"]]["claims"]
    for claim in ours:
        for citation in claim["citations"]:
            quote = " ".join(citation.get("quote", "").split())
            for story in by_id.get(citation.get("entry"), {}).get("tells", ()):
                if quote and quote in " ".join(story["text"].split()) and story["release"] in other["rests_on"]:
                    return f"{claim['id']} quotes a roundup's line on {story['release']}"
        quoted = {citation.get("entry") for citation in claim["citations"]} - set(outlet_pick["rests_on"]) - roundups
        if shared := quoted & set(other["rests_on"]):
            return f"{claim['id']} also quotes {min(shared)}"
    numbers = set().union(*(telling(each["statement"]) for each in ours)) & \
        set().union(*(telling(each["statement"]) for each in theirs))
    named = (words(outlet_pick["development"]) & words(other["development"])) - _GENERIC
    if numbers and len(named) >= 2:
        return f"both state {', '.join(sorted(numbers))}"
    return None


def nothing_more(pick, other, research):
    """Why a pick has nothing the other does not, or None: each of its new claims quotes, in the same document, words
    the other quotes too, and states no number the other's claims do not. The same line quoted for another number is
    another story."""
    ours = [claim for claim in research[pick["id"]]["claims"] if claim.get("on_new")]
    theirs = research[other["id"]]["claims"]
    quoted = [(citation.get("entry"), plain(citation)) for claim in theirs for citation in claim["citations"]]
    stated = set().union(*(telling(each["statement"]) for each in theirs))

    def told(citation):
        ours = plain(citation)
        return ours and any(entry == citation.get("entry") and quote and (ours in quote or quote in ours)
                            for entry, quote in quoted)
    if ours and all(telling(claim["statement"]) <= stated and all(map(told, claim["citations"])) for claim in ours):
        return f"all it found is what {other['id']} quotes too"
    return None


def plain(citation):
    return " ".join((citation.get("quote") or "").split()).casefold()


def repeats(picks, research, by_id):
    """(picks to write from, those left out as another pick's story). What rests on an official source stays, then an
    outlet's own report before a second-hand one, then the model's order."""
    kept, dropped = [], []
    for pick in sorted(picks, key=lambda each: rank(each, by_id)):
        for other in kept:
            if reason := (rank(pick, by_id) and same_story(pick, other, research, by_id)
                          or nothing_more(pick, other, research)):
                dropped.append({"pick": pick["id"], "same_story_as": other["id"], "reason": reason})
                break
        else:
            kept.append(pick)
    return [pick for pick in picks if pick in kept], dropped
