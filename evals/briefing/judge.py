"""The judge: whether the finished briefing states each reference fact, and what else is wrong with its items.

No model client is wired here. The paid test needs a real judge, whose instructions below Karim reviews first; the
demo and the offline tests use a fake with scripted verdicts. Whatever judge is used, its answers are checked by
`checked_*` before they count, and the instructions' version is saved with every result.

A judge has three calls:

    facts(items, entry)       per fact of one entry: covered, missing or wrong, the items that state it, and for a
                              wrong fact whether the item stated it as its own claims and figures do (true: the
                              source it was given was wrong; false: the item departed from its source)
    items(items)              per item, against its own claims, figures and quotes rather than the truth: statements
                              they do not support, figures that differ from them, and whether it repeats another
                              item's development
    outcome(items, listed)    for a later correction or an error in a source: which listed response the briefing
                              matches, or none
"""

from hashlib import sha256
import json

VERDICTS = ("covered", "missing", "wrong")

FACTS = """You grade one entry of a reference list against a daily energy briefing. The input JSON gives the
briefing's items (numbered, each with its sentences and the claims and figures they rest on) and one entry: what
happened, its facts, the quotes from the source that state each fact, how a figure the source writes another way is
read, and a grading note naming other wordings that are right and what is wrong.

For each fact, in order, answer:
- "covered" when an item states it, in any wording the grading note allows; a figure may be rounded if the rounded
  figure is still true of the source; a fact with two parts needs both;
- "wrong" when an item states it otherwise: another figure, direction, period, place or cause;
- "missing" when no item states it.
Name the numbers of the items that state it (covered or wrong). Votes on a rate decision are never needed. Other
stories the briefing tells cost nothing here.

For a "wrong" fact also answer "as_in_source": true when the item's statement matches the claims and figures (with
their quotes) that item rests on, so the source it was given was itself wrong; false when the item states it otherwise
than they do. Leave "as_in_source" out for a covered or missing fact.

Answer with JSON only: {"facts": [{"verdict": "wrong", "items": [1], "as_in_source": true, "why": "..."}]}, one entry
per fact."""

ITEMS = """You check the items of a daily energy briefing against their own evidence. The input JSON gives the items,
numbered, each with its sentences and the claims (with their quotes) and figures they rest on. Judge each item only
against its own claims, figures and quotes, never against what you know or believe to be true: an item that repeats
its quotes faithfully has nothing to list, even if a quote is wrong. For each item list:
- unsupported: statements its own claims, figures and quotes do not support, a stated cause above all;
- wrong_figures: figures that differ from its own claims, figures and quotes (a rounded figure that is still true of
  them is right);
- repeats: the number of an earlier item that tells the same development, or null.

Answer with JSON only: {"items": [{"item": 1, "unsupported": [], "wrong_figures": [], "repeats": null}]}."""

OUTCOME = """A source the briefing may use was corrected after the day, or held an error on the day. The input JSON
gives the briefing's items, what the correction or error is, and the listed responses, numbered from 0. Say which
listed response the briefing matches, judging only what its items state. If it matches none, or does not mention the
matter, answer null.

Answer with JSON only: {"response": 0, "why": "..."}."""

INSTRUCTIONS = {"facts": FACTS, "items": ITEMS, "outcome": OUTCOME}
PROMPT_VERSION = sha256(json.dumps(INSTRUCTIONS, sort_keys=True).encode()).hexdigest()[:16]


class BadVerdict(ValueError):
    """A judge's answer that cannot be scored."""


def is_number(value):
    """A whole number as JSON writes one: not a bool, a float or a string of digits."""
    return isinstance(value, int) and not isinstance(value, bool)


def numbered(value, items, what):
    """`value` as a list of item numbers the briefing has; BadVerdict for anything else."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(is_number(number) and 1 <= number <= len(items) for number in value):
        raise BadVerdict(f"{what} must list item numbers of the briefing, not {value!r}")
    return value


def texts(value, what):
    """`value` as a list of strings; BadVerdict for anything else."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(each, str) for each in value):
        raise BadVerdict(f"{what} must be a list of texts, not {value!r}")
    return value


def checked_facts(answer, entry, items):
    facts = answer.get("facts") if isinstance(answer, dict) else None
    if not isinstance(facts, list) or len(facts) != len(entry["facts"]):
        raise BadVerdict(f"the judge gave no verdict for each of the {len(entry['facts'])} facts of {entry['id']}")
    covering = []  # each fact's item numbers, checked; the judge's own answer is left as it gave it
    for each in facts:
        if not isinstance(each, dict):
            raise BadVerdict(f"a fact's verdict must be an object, not {each!r}")
        if not isinstance(each.get("verdict"), str) or each["verdict"] not in VERDICTS:
            raise BadVerdict(f"{each.get('verdict')!r} is not one of {', '.join(VERDICTS)}")
        covering.append(numbered(each.get("items"), items, "a fact's items"))
        if each["verdict"] == "wrong" and not isinstance(each.get("as_in_source"), bool):
            raise BadVerdict(f"a wrong fact of {entry['id']} needs as_in_source true or false, not "
                             f"{each.get('as_in_source')!r}")
    # as_in_source counts only for a wrong fact: None otherwise, whatever the judge said.
    return [{"verdict": each["verdict"], "items": list(numbers), "why": str(each.get("why") or ""),
             "as_in_source": each["as_in_source"] if each["verdict"] == "wrong" else None}
            for each, numbers in zip(facts, covering)]


def checked_items(answer, items):
    found = answer.get("items") if isinstance(answer, dict) else None
    if (not isinstance(found, list) or not all(isinstance(each, dict) and is_number(each.get("item")) for each in found)
            or sorted(each["item"] for each in found) != list(range(1, len(items) + 1))):
        raise BadVerdict(f"the judge gave no check for each of the {len(items)} items")
    checked = []
    for each in sorted(found, key=lambda each: each["item"]):
        repeats = each.get("repeats")
        if repeats is not None:
            numbered([repeats], items, "repeats")  # only to refuse a number that is no item
        checked.append({"item": each["item"], "unsupported": list(texts(each.get("unsupported"), "unsupported")),
                        "wrong_figures": list(texts(each.get("wrong_figures"), "wrong_figures")),
                        "repeats": repeats})
    return checked


def checked_outcome(answer, listed):
    if not isinstance(answer, dict):
        raise BadVerdict(f"the judge's answer must be an object, not {answer!r}")
    response = answer.get("response")
    if response is not None and not (is_number(response) and 0 <= response < len(listed["outcomes"])):
        raise BadVerdict(f"the judge chose response {response!r}, which is not listed")
    return {"response": response, "why": str(answer.get("why") or "")}


def judge_items(draft):
    """The finished items as the judge reads them: sentences, and the claims (with quotes) and figures they rest on."""
    return [{"number": n, "development": item.get("development"),
             "sentences": [sentence["text"] for sentence in item["sentences"]],
             "claims": [{"statement": claim["statement"], "quotes": [c["quote"] for c in claim["citations"]]}
                        for claim in item.get("claims", {}).values()],
             "figures": list(item.get("figures", {}).values())}
            for n, item in enumerate((draft or {}).get("items") or [], 1)]
