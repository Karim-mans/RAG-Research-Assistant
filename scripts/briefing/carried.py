"""What a night's list carries over from the nights before it whose briefing failed, and how long the list may be.

A night that ends without a briefing (what_is_new.briefing_failed) leaves its stories to the next one, which lists them
again. So that failed nights end by themselves:

- a story is listed again on at most AGAIN nights after its first, then given up (rule `given_up`);
- a story whose research was answered, with nothing that counts, is not listed again (`answered_with_nothing`), nor is
  what shares an entry with it, as two picks about one development do (picking.py). A roundup is, since it holds other
  stories too, until its nights are used up, and so is a document another pick rested on without getting an answer;
- an outlet's report of a release left out by either rule goes the same way, however new the report;
- a list longer than picking's share of the cap can pay for is shortened to what fits (`list_too_long`): outlook changes
  first, then new values, then documents, each newest first, and of one day's an official publisher's before an
  outlet's, and a new one before a revised one. What did not fit was on no list, so it is not counted as listed.

Before any story is left out, how the official documents open (prose.py) is shortened, step by step (OPENINGS), until
the share could pay for the call twice, so that a lost connection can be tried again. A list that cannot be paid for
twice even without them keeps the longest that one call can pay for: no story is left out, and no opening given up, for
a second try that could not be made. The list saved is the one shown.

What is left out is kept in the list's `left_out` with its rule, as everything else is. A value left out that a move on
the list starts from stays as context, marked as not new, so no pick can rest on it alone.
"""

from bisect import bisect_right
from collections import defaultdict
import json
from pathlib import Path

from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL

from . import money, picking, prose
from .outlets import ROUNDUP
from .screening import model_input
from .what_is_new import with_state

AGAIN = 3
# How a research run ends that no question got an answer from: it raised, the money ran out, or nothing could be searched.
UNANSWERED = ("failed", "capped", "empty_index")
# The steps, in characters: a long report's overview, any other document's opening. The first is as they are listed. The
# overview is kept longest, since it holds several stories: 5,500 characters still hold all of the monthly outlook's.
OPENINGS = ((prose.OVERVIEW, prose.OPENING), (5500, prose.OPENING), (5500, 1000), (prose.OPENING, prose.OPENING),
            (1000, 1000), (500, 500), (0, 0))
GIVEN_UP, ANSWERED, TOO_LONG = "given_up", "answered_with_nothing", "list_too_long"


def new_ids(listing):
    """The ids of the entries a pick may rest on alone."""
    return {entry["id"] for entry in listing["documents"] + listing["outlook_changes"]} | {
        figure["id"] for figure in listing["figures"] if figure["new"]}


def answered_with_nothing(listing, draft):
    """The new entries of a night's list whose development its research answered, with nothing that counts. An official
    document may hold two developments, each a pick of its own, so one a pick still waits to be answered on stays."""
    linked, new = picking.links(listing), new_ids(listing)
    roundups = {entry["id"] for entry in listing["documents"] if entry.get("reporting") == ROUNDUP}
    rests_on = {pick["id"]: pick["rests_on"] for pick in (draft.get("picking") or {}).get("accepted", ())}
    answered = {found["pick"]: found for found in draft.get("research") or () if found["outcome"] not in UNANSWERED}
    reached, waiting = set(), set()
    for pick, named in rests_on.items():
        if pick not in answered:
            waiting |= picking.reach(named, linked)
        elif not answered[pick]["counts"]:
            reached |= picking.reach(named, linked)
    reached = (reached & new) - roundups - waiting
    return {each for each in new - roundups if picking.reach([each], linked) & reached}


def spent(failed, drafts, day):
    """{id: rule} of the stories not to list again. `failed` are the lists of the nights since the last briefing that
    made none, and `drafts` the folder of what each did. Runs of one date count as one night."""
    nights, rules = defaultdict(set), {}
    for listing in failed:
        for each in new_ids(listing):
            nights[each].add(listing["day"])
        try:
            draft = json.loads((Path(drafts) / f"{listing['version']}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):  # the night failed before it kept a draft
            continue
        rules |= dict.fromkeys(answered_with_nothing(listing, draft), ANSWERED)
    return {each: GIVEN_UP for each, days in nights.items() if len(days - {day.isoformat()}) > AGAIN} | rules


def stories(listing):
    """The ids a list is made of, in the order they are kept when not all fit. An outlook change's figures go with it."""
    of_changes = {each for change in listing["outlook_changes"] for each in change["figures"]}
    figures = [figure for figure in listing["figures"] if figure["new"] and figure["id"] not in of_changes]
    figures.sort(key=lambda figure: figure.get("day") or figure["later"], reverse=True)
    documents = sorted(listing["documents"], key=lambda item: ("reporting" not in item, item["class"] == "new"),
                       reverse=True)
    documents.sort(key=lambda item: item["published_on"], reverse=True)  # stable, so the order above holds in a day
    return [entry["id"] for entry in listing["outlook_changes"] + figures + documents]


def described(entry, rule):
    """An entry as `left_out` keeps it."""
    if "type" in entry:
        named = ("series_id", "day") if entry["type"] == "observed" else ("name", "later")
        return {"id": entry["id"], "kind": entry["type"], **{key: entry[key] for key in named}, "rule": rule}
    return {**{key: value for key, value in entry.items() if key != "figures"}, "rule": rule}


def keep(listing, kept, rules):
    """The list with only the stories in `kept`; the others are left out by their rule in `rules`."""
    kept, all_stories = set(kept), stories(listing)
    if kept.issuperset(all_stories):
        return listing
    changes = [change for change in listing["outlook_changes"] if change["id"] in kept]
    new = kept | {each for change in changes for each in change["figures"]}
    context = {each for figure in listing["figures"] if figure["id"] in new for each in figure.get("inputs") or ()}
    figures = [figure if figure["id"] in new else {**figure, "new": False}
               for figure in listing["figures"] if figure["id"] in new | context]
    documents = []
    for item in listing["documents"]:
        if item["id"] not in kept:
            continue
        if item.get("reports_on", item["id"]) not in kept:  # its release is not on the list
            item = {key: value for key, value in item.items() if key != "reports_on"}
        if "tells" in item:
            item = {**item, "tells": [story for story in item["tells"] if story["release"] in kept]}
        documents.append(item)
    by_id = {entry["id"]: entry for part in ("outlook_changes", "figures", "documents") for entry in listing[part]}
    left = [described(by_id[each], rules[each]) for each in all_stories if each not in kept]
    return with_state({**listing, "documents": documents, "figures": figures, "outlook_changes": changes,
                       "left_out": listing["left_out"] + left})


def without_spent(listing, rules):
    """The list without the stories failed nights have used up (`spent`)."""
    rules = rules | {item["id"]: rules[item["reports_on"]] for item in listing["documents"]
                     if item.get("reports_on") in rules and item["id"] not in rules}
    return keep(listing, [each for each in stories(listing) if each not in rules], rules)


def fits(listing, summaries, tries=1):
    """Whether picking's share of the cap can pay for the call that is given this list, sent `tries` times."""
    text = model_input(picking.model_list(listing, summaries)[0])
    most = money.call_most(ANSWER_MODEL, picking.INSTRUCTIONS, text, picking.MAX_OUTPUT_TOKENS)
    return tries * most <= money.SHARES["picking"] + money.MARGIN


def opened(listing, overview, most):
    """The list with each official document's opening at most `most` characters long, and a long report's, which is
    longer than any other's (prose.py), at most `overview`; with none at 0."""
    documents = []
    for item in listing["documents"]:
        opening = item.get("opening", "")
        most_of_it = overview if len(opening) > prose.OPENING else most
        if "reporting" not in item and len(opening) > most_of_it:
            item = {key: value for key, value in item.items() if key != "opening"}
            if most_of_it:
                item["opening"] = prose.cut(opening, most_of_it)
        documents.append(item)
    return listing if documents == listing["documents"] else {**listing, "documents": documents}


def shortened(listing, summaries):
    """The list with openings that let picking be paid for twice, else once, or without any and with as many of its
    first stories (`stories`) as picking can pay for once."""
    lists = [opened(listing, *step) for step in OPENINGS]
    for tries in (2, 1):
        for each in lists:
            if fits(each, summaries, tries):
                return each
    listing = lists[-1]
    ordered = stories(listing)
    rules = dict.fromkeys(ordered, TOO_LONG)
    count = bisect_right(range(1, len(ordered) + 1), False,
                         key=lambda n: not fits(keep(listing, ordered[:n], rules), summaries))
    # If not even the first fits, the whole list goes on and the night says it is capped, never that nothing was new.
    return keep(listing, ordered[:count], rules) if count else listing
