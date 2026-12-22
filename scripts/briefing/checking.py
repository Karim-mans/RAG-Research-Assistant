"""Checking: every sentence the writer wrote is checked against the claims and figures it names, and an item with a
sentence they do not support is repaired once, then dropped.

Each item is checked in two steps, code first:

1. Code. Every number, unit, date, weekday, place and name in a sentence must appear in the claims (statement and the
   titles of what they quote) or figures it names, as the writer received them. Numbers and names are matched as the
   quote check matches them (citations.comparable and contains: whole words and numbers, whatever the typography).
   A sentence resting on an outlet's reporting also names the outlet, says when that is a roundup, names who first reported
   what is second-hand, and takes no number from it that an official claim or figure of the item states
   (outlets.problems).
   A sentence that fails fails its item, and the item goes to repair without a model call.
2. The model. One call per item gives a verdict per sentence on what code cannot see: direction (slower growth is not
   a fall), a forecast written as past or the past as a forecast, a stated cause, scope, and a doubt left out. Code
   obeys a "not supported" verdict, and a sentence the answer gives no readable verdict for counts as not supported.

A failing item is repaired once: one call that sees only the item's sentences, the claims and figures it was written
from and the reasons it failed, and rewrites it. The repaired item is checked again by code and by the model, and
dropped if it still fails. An item is never kept unchecked: one whose check or repair no longer fits in checking's
share of the night's cap (money.py), or whose text the screening holds back, is dropped.

What code cannot catch: a number written in words ("doubled", "nine cents"), a figure moved to another sentence's
claim, an ordinary word used as a name at the start of a sentence, or a number that appears in a claim but means
something else there (a "12" that is a day where the sentence makes it a percentage). Those are left to the model's
verdict, and the model's verdicts are not measured here.

The checker is the same model as the writer, so it may share the writer's blind spots; the record says so, and its
verdicts are measured in the paid test on past days, not by these offline checks.
"""

from hashlib import sha256
import re

from scripts.daily.spend import CapReached
from scripts.rag_assistant.research_agent.utils.citations import comparable, contains

from . import outlets
from .screening import AS_DATA, answered_list, for_model, model_input
from .writing import sentence_problem

SUPPORTED, NOT_SUPPORTED = "supported", "not_supported"

CHECK_INSTRUCTIONS = f"""You check one item of tonight's energy briefing. The input JSON gives its sentences, each with
the ids of the claims and figures it rests on, and those claims (statements already checked against quoted sources)
and figures (values read from the publishers' data, or worked out by code). Numbers, units, dates and names were
checked by code already.

For each sentence, say whether the claims and figures it names support what it says. It is not supported if it:
- gives another direction (a rise as a fall, slower growth or a smaller rise as a fall);
- gives a forecast or expectation as past or certain, or a past figure as a forecast;
- gives a cause they do not state;
- widens or narrows the scope (another region, period, product or group);
- leaves out a doubt or condition they state (may, expected, about, preliminary, estimated).

Answer with JSON only: {{"sentences": [{{"number": 1, "verdict": "{SUPPORTED}" or "{NOT_SUPPORTED}", "reason": "..."}}]}},
one entry per sentence. {AS_DATA}"""

REPAIR_INSTRUCTIONS = f"""You repair one item of tonight's energy briefing. The input JSON gives its sentences, the
claims and figures they may rest on, and why the item failed its check. Rewrite the item so that every sentence says
only what the claims and figures it names say: the same direction, a forecast called a forecast, no cause they do not
state, the same scope, and every doubt they state. Leave out what they cannot support. A sentence resting only on
claims with "reported_by" names that outlet, says "roundup" if their "reporting" is "roundup", and, if it is "roundup" or
"relayed", names who in "credits" reported it first. Each sentence names the ids of the claims and figures it rests on, from the input only.

Answer with JSON only: {{"sentences": [{{"text": "...", "rests_on": ["claim-1-1"]}}]}}. {AS_DATA}"""

# The most each call may write; a real model is called with it, and checking's share plans with it (money.py). One
# item's check or repair is a few sentences, so a night of five items, each checked, repaired and checked again, fits
# checking's $0.020 share at today's prices.
CHECK_MAX_OUTPUT_TOKENS = 1000
REPAIR_MAX_OUTPUT_TOKENS = 1000

PROMPT_VERSIONS = {name: sha256(text.encode()).hexdigest()[:16]
                   for name, text in (("checking", CHECK_INSTRUCTIONS), ("repair", REPAIR_INSTRUCTIONS))}


def same_model_note(model):
    return (f"The checker and the writer are the same model ({model}), so the checker may share the writer's blind "
            "spots. Its verdicts are measured in the paid test on past days, not by the offline tests.")


# The code check

_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
# Each unit as it may be written; a sentence's unit must appear in its support in one of these forms. "Per cent" is
# read as "%" first, so "cents" does not match it.
_PERCENT = re.compile(r"\bper ?cent\b", re.I)
UNITS = {"%": r"%", "cents": r"\bcents?\b", "pence": r"\bpence\b|\d ?p\b", "Bcf": r"\bbcf\b", "Tcf": r"\btcf\b",
         "MMBtu": r"mmbtu\b", "barrels": r"\bbarrels?\b|\bbbl\b", "b/d": r"\bb/d\b|\bbarrels? (?:a|per) day\b",
         "gallons": r"\bgallons?\b", "kWh": r"\bkwh\b", "MWh": r"\bmwh\b", "GWh": r"\bgwh\b", "TWh": r"\btwh\b",
         "MW": r"\bmw\b", "GW": r"\bgw\b", "tonnes": r"\b(?:tonnes?|tons?)\b", "$": r"\$", "£": r"£", "€": r"€",
         "thousand": r"\bthousand\b", "million": r"\bmillion\b", "billion": r"\bbillion\b",
         "trillion": r"\btrillion\b"}
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
ABBREVIATIONS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sept?", "Oct", "Nov", "Dec")
# A month as a sentence writes it: its whole name or its abbreviation, in capitals, so "market", "declined" and the
# verb "may" are no month.
_MONTH = re.compile(rf"\b(?:{'|'.join(MONTHS)}|{'|'.join(ABBREVIATIONS)})\b")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
# A capitalised word: a place, a publisher, a series or a person.
_NAME = re.compile(r"\b[A-Z][A-Za-z&-]*(?:'s)?")
# Words a sentence may open with in capitals that are no name.
OPENERS = {"a", "an", "the", "this", "that", "these", "those", "it", "its", "in", "on", "at", "by", "for", "from",
           "with", "after", "before", "over", "under", "and", "but", "as", "while", "meanwhile", "also", "still",
           "prices", "price", "there", "both", "each", "all", "most", "some"}


def is_claim(entry):
    """A claim as the writer received it has a statement; a figure has only its text."""
    return "statement" in entry


def plain(text):
    """Text as the code check reads it: comparable, with dotted abbreviations closed up ("U.S." as "US")."""
    text = comparable(text)
    return re.sub(r"\b([A-Z])\.([A-Z])\.(?:([A-Z])\.)?", lambda m: "".join(g or "" for g in m.groups()), text)


def support_text(rests_on, given):
    """What a sentence may draw on: the claims' statements and the figures' texts. Not the titles of the documents a
    claim quotes, though the writer saw them: a figure or name in a title is not a claim, and the check holds a
    sentence to its claims."""
    parts = [given[each]["statement"] if is_claim(given[each]) else given[each]["text"] for each in rests_on]
    # An outlet's name is not in its claims, nor whose report it passes on, and the sentence has to give them.
    parts += dict.fromkeys(given[each]["reported_by"] for each in rests_on if given[each].get("reported_by"))
    parts += dict.fromkeys(name for each in rests_on for name in given[each].get("credits", ()))
    return plain(" \n ".join(parts))


def month_of(written):
    """The month a matched name or abbreviation stands for ("Sept" is September)."""
    return next(month for month in MONTHS if month.startswith(written[:3]))


def has_month(month, support):
    """True when the support names the month, in words or in an ISO date (2026-12-12 is December)."""
    number = MONTHS.index(month) + 1
    return (any(month_of(found.group()) == month for found in _MONTH.finditer(support))
            or re.search(rf"\b\d{{4}}-{number:02d}\b", support) is not None)


def code_problems(text, support):
    """Why a sentence fails the code check against its support text: each number, unit, date and name it states
    that the support does not hold. An empty list passes."""
    sentence = plain(text)
    problems = []
    for number in dict.fromkeys(_NUMBER.findall(sentence)):
        if not (contains(support, number) or contains(support.replace(",", ""), number.replace(",", ""))):
            problems.append(f"the number {number} is not in the claims or figures it names")
    measured, held = _PERCENT.sub("%", sentence).lower(), _PERCENT.sub("%", support).lower()
    for unit, pattern in UNITS.items():
        if re.search(pattern, measured) and not re.search(pattern, held):
            problems.append(f"the unit {unit} is not in the claims or figures it names")
    months = {month_of(found.group()) for found in _MONTH.finditer(sentence)}
    for month in sorted(months, key=MONTHS.index):
        if not has_month(month, support):
            problems.append(f"the date {month} is not in the claims or figures it names")
    lowered = support.lower()
    for found in _NAME.finditer(sentence):
        word = found.group().removesuffix("'s")
        if _MONTH.fullmatch(word) or word.lower() in OPENERS and found.start() == 0:
            continue
        if not contains(lowered, word.lower()):
            kind = "day" if word in WEEKDAYS else "name"
            problems.append(f"the {kind} {word} is not in the claims or figures it names")
    return list(dict.fromkeys(problems))


# The model check


def checker_input(sentences, given):
    """What the check call is sent: the item's numbered sentences and the claims and figures they name."""
    named = list(dict.fromkeys(each for sentence in sentences for each in sentence["rests_on"]))
    return {"sentences": [{"number": n, "text": s["text"], "rests_on": s["rests_on"]} for n, s in enumerate(sentences, 1)],
            "claims": [given[each] for each in named if is_claim(given[each])],
            "figures": [given[each] for each in named if not is_claim(given[each])]}


def answered_verdicts(raw):
    """The list of verdicts in a raw check answer; anything else raises ValueError."""
    return answered_list(raw, "sentences", "check")


def verdicts_of(raw, count):
    """One verdict per sentence, by number. A sentence with no readable verdict, or a verdict other than supported,
    counts as not supported: nothing is kept on a verdict that was not given."""
    try:
        answer = answered_verdicts(raw)
    except ValueError as error:
        return [{"verdict": NOT_SUPPORTED, "reason": f"the check's answer could not be read ({error})"}] * count
    by_number = {each.get("number"): each for each in answer if isinstance(each, dict)}
    verdicts = []
    for number in range(1, count + 1):
        answered = by_number.get(number) or {}
        verdict = answered.get("verdict")
        reason = str(answered.get("reason") or "")
        if verdict not in (SUPPORTED, NOT_SUPPORTED):
            verdict, reason = NOT_SUPPORTED, f"no readable verdict for sentence {number}"
        verdicts.append({"verdict": verdict, "reason": reason})
    return verdicts


# One version of an item


def checked_version(label, sentences, given, check_call, versions):
    """One version of an item, checked and added to `versions`: each sentence with the claims and figures it names,
    its code problems and its verdict, and whether the version passed. The model is asked only when every sentence
    passed code. The version is on record before the call, so one the money stops still shows its sentences."""
    shown = [{"text": s["text"], "rests_on": s["rests_on"],
              "claims": {each: given[each]["statement"] for each in s["rests_on"] if is_claim(given[each])},
              "figures": {each: given[each]["text"] for each in s["rests_on"] if not is_claim(given[each])},
              "code": code_problems(s["text"], support_text(s["rests_on"], given))
              + outlets.problems(s["text"], s["rests_on"], given)} for s in sentences]
    version = {"version": label, "sentences": shown, "passed": False}
    versions.append(version)
    if any(s["code"] for s in shown):
        version.update(model_check={"skipped": "a sentence failed the code check"}, passed=False,
                       reasons=[f"sentence {n}: {problem}" for n, s in enumerate(shown, 1) for problem in s["code"]])
        return version
    payload = for_model(checker_input(sentences, given))
    if payload is None:
        version.update(model_check={"skipped": "screened out"}, passed=False,
                       reasons=["the item's text was held back by the screening, so it cannot be checked"])
        return version
    raw = check_call(CHECK_INSTRUCTIONS, model_input(payload))
    for sentence, verdict in zip(shown, verdicts_of(raw, len(shown))):
        sentence["verdict"] = verdict
    version.update(model_check={"received": payload, "raw_answer": raw},
                   passed=all(s["verdict"]["verdict"] == SUPPORTED for s in shown),
                   reasons=[f"sentence {n}: not supported: {s['verdict']['reason']}" for n, s in enumerate(shown, 1)
                            if s["verdict"]["verdict"] != SUPPORTED])
    return version


def answered_repair(raw):
    """The list of sentences in a raw repair answer; anything else raises ValueError."""
    return answered_list(raw, "sentences", "repair")


def repaired(sentences, given, reasons, repair_call):
    """(the repaired sentences, the repair's record). The repair sees the item, the claims and figures it was written
    from and the reasons it failed; its sentences are held to the same rules as the writer's (writing.py)."""
    payload = for_model({"sentences": [{"number": n, "text": s["text"], "rests_on": s["rests_on"]}
                                       for n, s in enumerate(sentences, 1)],
                         "claims": [entry for entry in given.values() if is_claim(entry)],
                         "figures": [entry for entry in given.values() if not is_claim(entry)],
                         "failed_because": reasons})
    if payload is None:
        return [], {"skipped": "screened out"}
    raw = repair_call(REPAIR_INSTRUCTIONS, model_input(payload))
    record = {"received": payload, "raw_answer": raw, "rejected": []}
    try:
        answer = answered_repair(raw)
    except ValueError as error:
        return [], {**record, "error": str(error)}
    kept = []
    for sentence in answer:
        if reason := sentence_problem(sentence, set(given)):
            record["rejected"].append({"answer": sentence, "reason": reason})
        else:
            kept.append({"text": sentence["text"].strip(), "rests_on": list(dict.fromkeys(sentence["rests_on"]))})
    return kept, record


def check_item(item, given, check_call, repair_call):
    """One item's checking record: every version of it, the repair, and whether it is kept (with its final
    sentences) or dropped (with the reason)."""
    record = {"pick": item["pick"], "versions": [], "repair": None}
    if check_call is None or repair_call is None:
        return {**record, "outcome": "dropped", "reason": "unchecked: no checking model is switched on"}
    try:
        first = checked_version("written", item["sentences"], given, check_call, record["versions"])
        if first["passed"]:
            return {**record, "outcome": "kept", "sentences": item["sentences"]}
        sentences, record["repair"] = repaired(item["sentences"], given, first["reasons"], repair_call)
        if not sentences:
            return {**record, "outcome": "dropped", "reason": "failed its check, and the repair left no sentence: "
                    + "; ".join(first["reasons"])}
        second = checked_version("repaired", sentences, given, check_call, record["versions"])
        if second["passed"]:
            return {**record, "outcome": "repaired", "sentences": sentences}
        return {**record, "outcome": "dropped", "reason": "failed its check again after one repair: "
                + "; ".join(second["reasons"])}
    except CapReached as error:  # a check or repair that no longer fits leaves the item unchecked, and so dropped
        return {**record, "outcome": "dropped", "reason": f"unchecked: {error}"}


def check(items, received, check_call, repair_call, model):
    """The checking record of the night: each written item checked, repaired once or dropped. `received` is what the
    writer was given (writing.writer_input), so code and the model check against exactly what it saw."""
    given = {d["pick"]: {entry["id"]: entry for entry in d["claims"] + d["figures"]} for d in received["developments"]}
    checked = [check_item(item, given[item["pick"]], check_call, repair_call) for item in items]
    return {"checker": {"model": model, "same_model_as_writer": True, "note": same_model_note(model)},
            "prompts": PROMPT_VERSIONS, "items": checked,
            "kept": [{"pick": each["pick"], "sentences": each["sentences"]} for each in checked if "sentences" in each],
            "dropped": [{"pick": each["pick"], "reason": each["reason"], "sentences": last_sentences(each, item)}
                        for each, item in zip(checked, items) if each["outcome"] == "dropped"]}


def last_sentences(checked, item):
    """The texts of a dropped item's last version, or of the item as written when none was checked."""
    sentences = checked["versions"][-1]["sentences"] if checked["versions"] else item["sentences"]
    return [sentence["text"] for sentence in sentences]
