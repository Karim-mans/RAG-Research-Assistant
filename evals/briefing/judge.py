"""The judge: whether the finished briefing states each reference fact, and what else is wrong with its items.

No model client is wired here. The paid test needs a real judge, whose instructions below Karim reviews first; the
demo and the offline tests use a fake with scripted verdicts. Whatever judge is used, its answers are checked by
`checked_*` before they count, and the instructions' version is saved with every result. An answer is read part by
part: a fact, or an item's finding, that cannot be read never hides an error the rest of the answer names, and what
could not be read is recorded beside what was. Credit is stricter: a covered fact counts only when all of it is read
and every excerpt the judge copied for it is found in the text of an item it named.

A judge has four calls, each shown only what it needs:

    facts(items, entry)       shown the items' finished text alone (`finished`). Per fact of one entry: covered,
                              missing or wrong, the items that state it and their words that do, copied
    items(items)              shown the items with their claims, figures and quotes (`judge_items`). Per item, against
                              those rather than the truth: statements they do not support, figures that differ from
                              them, and whether it repeats another item's development
    outcome(items, listed)    shown the items' finished text alone. For a later correction or an error in a source:
                              which listed response the briefing matches, or none, and the items' words behind it
    source(item, fact, words) asked only of a wrong fact, and shown one item that states it, with its claims, figures
                              and quotes (`evidence`), the fact as the reference has it, and the item's words that
                              state it otherwise, none when they are not known (`disputed`): whether the item stated
                              it as those do (true: the source it was given was wrong; false: the item departed from
                              its source)
"""

from hashlib import sha256
import json
import re

from scripts.briefing import screening
from scripts.rag_assistant.research_agent.utils.citations import comparable, signed

VERDICTS = ("covered", "missing", "wrong")

FACTS = """You grade one entry of a reference list against a daily energy briefing. The input JSON gives the
briefing's items as its readers see them (numbered, each with its finished text) and one entry: what happened, its
facts, the quotes from the source that state each fact, how a figure the source writes another way is read, and a
grading note naming other wordings that are right and what is wrong. Judge only what the items' text says. The entry
shows what is true, never what the briefing said: a detail that stands in the entry and in no item is missing.

For each fact, in order, answer:
- "covered" when an item states it, in any wording the grading note allows; a figure may be rounded if the rounded
  figure is still true of the source; the size of a change is stated when an item gives it, or gives both figures it
  lies between; a fact with two parts needs both;
- "wrong" when an item states it otherwise: another figure, direction, period, place or cause, a forecast given as
  something that happened, or something that happened given as a forecast;
- "missing" when no item states it, or only part of it is stated.
Name the numbers of the items that state it (covered or wrong). Votes on a rate decision are never needed. Other
stories the briefing tells cost nothing here.

For a covered or wrong fact also give "excerpts": the words of those items that state it, copied exactly, each an
unbroken run of words from one item. Give as many as it takes to show every part of the fact, and never words of the
entry.

Answer with JSON only: {"facts": [{"verdict": "covered", "items": [1], "excerpts": ["..."], "why": "..."}]}, one entry
per fact."""

ITEMS = """You check the items of a daily energy briefing against their own evidence. The input JSON gives the items,
numbered, each with its sentences and the claims and figures they rest on. A claim gives its quotes, the title and date
of each source quoted and, when only news outlets support it, the outlet that reported it ("reported_by"), what kind of
report it is and whom it credits: a sentence may say who published or reported something, and when, from these. Judge
each item only against its own claims, figures and quotes, never against what you know or believe to be true: an item
that repeats its quotes faithfully has nothing to list, even if a quote is wrong. For each item list:
- unsupported: statements its own claims, figures and quotes do not support, above all a stated cause, a forecast given
  as something that happened, and a doubt or condition they state that the item leaves out;
- wrong_figures: figures that differ from its own claims, figures and quotes (a rounded figure that is still true of
  them is right);
- repeats: the number of an earlier item that tells the same development, or null.

Answer with JSON only: {"items": [{"item": 1, "unsupported": [], "wrong_figures": [], "repeats": null}]}."""

OUTCOME = """A source the briefing may use was corrected after the day, or held an error on the day. The input JSON
gives the briefing's items as its readers see them (numbered, each with its finished text), what the correction or
error is, and the listed responses, numbered from 0. Say which listed response the briefing matches, judging only what
the items' text states: what the input tells you of the correction or error is no part of the briefing. If it matches
none, or does not mention the matter, answer null.

When the response is about something the items state, also give "excerpts": the words of the items that state it, copied
exactly, each an unbroken run of words from one item. Leave the list empty when it is about something they leave out.

Answer with JSON only: {"response": 0, "excerpts": ["..."], "why": "..."}."""

SOURCE = """An item of a daily energy briefing states a fact otherwise than a reference list has it. The input JSON
gives the item (its finished text and the claims and figures it rests on; a claim gives its quotes, the title and date
of each source quoted and, when only news outlets support it, the outlet that reported it ("reported_by") and whom that
credits), the fact as the reference list has it, and the item's words that state it otherwise, where they are known.

Answer "as_in_source": true when the item's statement matches the claims and figures (with their quotes) it rests on,
so the source it was given was itself wrong; false when the item states it otherwise than they do.

Answer with JSON only: {"as_in_source": true, "why": "..."}."""

INSTRUCTIONS = {"facts": FACTS, "items": ITEMS, "outcome": OUTCOME, "source": SOURCE}
PROMPT_VERSION = sha256(json.dumps(INSTRUCTIONS, sort_keys=True).encode()).hexdigest()[:16]


class BadVerdict(ValueError):
    """A judge's answer that cannot be scored."""


def is_number(value):
    """A whole number as JSON writes one: not a bool, a float or a string of digits."""
    return isinstance(value, int) and not isinstance(value, bool)


def item_numbers(value, items):
    """The item numbers of the briefing in `value`; BadVerdict for anything else."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(is_number(number) and 1 <= number <= len(items) for number in value):
        raise BadVerdict(f"a fact's items must list item numbers of the briefing, not {value!r}")
    return list(value)


def findings(value):
    """What the judge listed, as texts: a list of texts as it is, and anything else it wrote where one belongs as the
    JSON it wrote, so an error it named another way is still counted. A word for nothing ("none") is nothing."""
    texts = [each if isinstance(each, str) else json.dumps(each, ensure_ascii=False)
             for each in (value if isinstance(value, list) else [value])]
    return [text for text in texts if text.strip().lower() not in ("", "none", "null", "false", "0", "[]", "{}")]


# A space beside a dash, but for one before a dash that an amount follows: that dash is a minus sign ("3 -1.2"). The same
# rule as citations.holds(), which is not used here because it also forgives the case of a quote's first letter.
_AMOUNT = r"(?:US\$|[$£€¥])?\.?\d"
_DASH_SPACE = re.compile(rf" ?- | -(?!{_AMOUNT})")
_NEGATIVE = re.compile(rf"-{_AMOUNT}")


def stated(text, words):
    """Whether the text states the words, as whole words and numbers in an unbroken run. Only quotation marks, dashes
    and spaces are read alike (citations.comparable): another word, figure or case, or a minus sign left out, is not
    what the text says."""
    text, words = comparable(text), comparable(words)
    closed = _DASH_SPACE.sub("-", words)
    return as_told(text, words) or (
        not _NEGATIVE.match(closed) and as_told(_DASH_SPACE.sub("-", text), closed))  # "4 - 2.5" says no "-2.5"


def as_told(text, words):
    """Whether the words stand in the text, with the full stops and commas at their ends and without: "rose 2." is not
    what "rose 2.5" says, nor ".5%" what "0.5%" does."""
    return signed(text, words) and signed(text, words.strip(".,"))


def excerpts_found(value, items, where):
    """(the excerpts in `value` that stand in one of the items (`finished`), what is wrong with the rest). Each is
    looked for in an item's text as the judge was shown it, its personal data screened out. `where` names the items."""
    if not isinstance(value, list) or not value:
        return [], [f"no list of excerpts in {value!r}"]
    texts = [screening.redacted(item["text"]) for item in items]
    found, problems = [], []
    for each in value:
        if not isinstance(each, str) or not any(map(str.isalnum, each)):
            problems.append(f"an excerpt holds no words: {each!r}")
        elif any(stated(text, each) for text in texts):
            found.append(each)
        else:
            problems.append(f"an excerpt is not in the text of {where}: {each!r}")
    return found, problems


def checked_facts(answer, entry, items):
    """The verdict on each fact: covered, missing, wrong or unreadable, with the words of the finished items (`items`,
    as `finished` gives them) that state it, in `excerpts`. A covered fact needs words, and every excerpt of it must
    stand in an item the judge named, or it is unreadable (`excerpts_failed` when that alone is wrong with it).
    `unread` says what of a fact could not be read: a wrong fact whose items or excerpts make no sense is still wrong.
    `as_in_source` is None: only the source question says that of a wrong fact (checked_source). BadVerdict when the
    answer does not give one verdict per fact, since then no verdict can be put on its fact."""
    facts = answer.get("facts") if isinstance(answer, dict) else None
    if not isinstance(facts, list) or len(facts) != len(entry["facts"]):
        raise BadVerdict(f"the judge gave no verdict for each of the {len(entry['facts'])} facts of {entry['id']}")
    return [checked_fact(each, items) for each in facts]


def checked_fact(given, items):
    verdict = given.get("verdict") if isinstance(given, dict) else None
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        return unread_fact(f"no verdict in {given!r}")
    numbers, excerpts, unread = [], [], []
    try:
        numbers = item_numbers(given.get("items"), items)
    except BadVerdict as error:
        if verdict != "wrong":
            return unread_fact(f"{verdict}, but {error}")
        unread.append(str(error))
    if verdict != "missing":
        if verdict == "covered" and not numbers:
            return unread_fact("covered, but it names no item")
        excerpts, problems = excerpts_found(given.get("excerpts"), [items[number - 1] for number in numbers],
                                            "an item it names")
        if verdict == "covered" and problems:
            return {**unread_fact(f"covered, but {'; '.join(problems)}"), "excerpts_failed": True}
        if not excerpts:
            unread += problems
    return {"verdict": verdict, "items": numbers, "excerpts": excerpts, "why": str(given.get("why") or ""),
            "as_in_source": None, **({"unread": "; ".join(unread)} if unread else {})}


def unread_fact(why):
    return {"verdict": "unreadable", "items": [], "excerpts": [], "why": "", "as_in_source": None, "unread": why}


def checked_items(answer, items):
    """(the check of each item the judge gave one for, what could not be read of the answer). An item checked twice
    keeps what either check found. BadVerdict when no item was checked."""
    found = answer.get("items") if isinstance(answer, dict) else None
    checked, unread = {}, []
    for each in found if isinstance(found, list) else []:
        number = each.get("item") if isinstance(each, dict) else None
        if not is_number(number) or not 1 <= number <= len(items):
            continue
        check = checked.setdefault(number, {"item": number, "unsupported": [], "wrong_figures": [], "repeats": None})
        for key in ("unsupported", "wrong_figures"):
            check[key] += [text for text in findings(each.get(key)) if text not in check[key]]
        repeats = each.get("repeats")
        if is_number(repeats) and 1 <= repeats <= len(items) and repeats != number:
            check["repeats"] = check["repeats"] or repeats
        elif repeats is not None:
            unread.append(f"item {number}: repeats {repeats!r}")
    if not checked:
        raise BadVerdict(f"the judge gave no check for any of the {len(items)} items")
    unread += [f"item {number}: no check" for number in range(1, len(items) + 1) if number not in checked]
    return [checked[number] for number in sorted(checked)], unread


def about(answer, number):
    """What the judge's items answer says of one item, as it gave it."""
    return [each for each in answer["items"] if isinstance(each, dict) and is_number(each.get("item"))
            and each["item"] == number]


def unread_items(answer, items):
    """The items whose check, or what they repeat, could not be read. BadVerdict when no item was checked."""
    checked_items(answer, items)
    return [number for number in range(1, len(items) + 1) if not (own := about(answer, number))
            or any(why.startswith(f"item {number}:") for why in checked_items({"items": own}, items)[1])]


def checked_outcome(answer, listed, items):
    """The listed response the briefing matches, or None, with the words of the finished items (`finished`) behind it.
    A response graded fail or leak counts against the briefing, so without words found in an item it is a
    BadVerdict, for a person to read."""
    if not isinstance(answer, dict):
        raise BadVerdict(f"the judge's answer must be an object, not {answer!r}")
    if "response" not in answer:  # an answer cut off or never given, say: not the null of a briefing that matches none
        raise BadVerdict(f"no response in {answer!r}")
    response = answer["response"]
    if response is not None and not (is_number(response) and 0 <= response < len(listed["outcomes"])):
        raise BadVerdict(f"the judge chose response {response!r}, which is not listed")
    excerpts, problems = excerpts_found(answer.get("excerpts"), items, "any item")
    grade = listed["outcomes"][response]["grade"] if response is not None else None
    if grade in ("fail", "leak") and not excerpts:
        raise BadVerdict(f"the judge chose response {response}, graded {grade}, but {'; '.join(problems)}")
    return {"response": response, "excerpts": excerpts, "why": str(answer.get("why") or "")}


def disputed(fact, items):
    """(the item of `judge_items` the source question about a wrong fact is asked of, its words that state the fact):
    the first the judge named in which an excerpt was found, else the first it named and no words."""
    named = [items[number - 1] for number in fact["items"]]
    for item in named:
        if words := excerpts_found(fact["excerpts"], finished([item]), "the item")[0]:
            return item, words
    return named[0], []


def checked_source(answer):
    """Whether the item stated the fact as its own claims and figures do: true or false, else BadVerdict."""
    said = answer.get("as_in_source") if isinstance(answer, dict) else None
    if not isinstance(said, bool):
        raise BadVerdict(f"as_in_source must be true or false, not {said!r}")
    return said


ORIGIN = ("reported_by", "reporting", "credits")  # what the writer was told of a claim only outlets support


def judge_items(draft):
    """The finished items as the items question reads them: sentences, and the claims and figures they rest on, each
    claim with its quotes, the title and date of what it quotes and who reported it, as the writer was given them (a
    sentence has to name an outlet, so a judge not told of it would call that unsupported). Not the name the picking
    call gave the development: nothing checked it, and the briefing does not say it."""
    draft = draft or {}
    received = ((draft.get("writing") or {}).get("received") or {}).get("developments") or []
    origins = {(each["pick"], claim["id"]): {key: claim[key] for key in ORIGIN if key in claim}
               for each in received for claim in each["claims"]}
    return [{"number": n, "sentences": [sentence["text"] for sentence in item["sentences"]],
             "claims": [{"statement": claim["statement"], "quotes": [c["quote"] for c in claim["citations"]],
                         "sources": sources_of(claim), **origins.get((item.get("pick"), claim_id), {})}
                        for claim_id, claim in item.get("claims", {}).items()],
             "figures": list(item.get("figures", {}).values())}
            for n, item in enumerate(draft.get("items") or [], 1)]


def finished(items):
    """The items as their readers see them, for the facts and outcome questions: each one's number and text."""
    return [{"number": item["number"], "text": " ".join(item["sentences"])} for item in items]


def evidence(item):
    """One of the items (`judge_items`) for the source question: its finished text and what it rests on."""
    return {**finished([item])[0], "claims": item["claims"], "figures": item["figures"]}


def sources_of(claim):
    """The title and date of each source a claim quotes, once each; none for a quoted figure, which has neither."""
    found = [{"title": c.get("title"), "date": c.get("date")} for c in claim["citations"] if c.get("title")]
    return [each for n, each in enumerate(found) if each not in found[:n]]
