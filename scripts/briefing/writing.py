"""Writing: one model call writes the items from verified claims and checked figures only.

The writer is given, for each pick whose research counts, the claims that survived the assistant's quote check (with
the title, date and publisher of what each quotes) and the checked figures handed in to its question, each marked as
new tonight or as background (research.py), and the question the research was asked. The question guides which facts to
tell and is no source: it has no id, so no sentence can rest on it. Nothing else: no list, no passage. Each entry is
screened first (screening.py), and a question held back leaves its development without one.

It answers with one item per development, each a few sentences, and every sentence names the ids of the claims and
figures it rests on. Ids go beside the text, never in it: code takes out a bracket that holds nothing but the item's
own ("(claim-1-1)"). Code then rejects:

- an item for a pick it was not given, or a second item for the same pick;
- a sentence with no text, or one that names no id;
- a sentence that names any id that was not given for its own item;
- an item with no sentence that rests on something new tonight, which would tell old background as the night's news.

An item left with no sentence is dropped. Whether each kept sentence says only what its claims say is checked after
this (checking.py: code checks of numbers, units, dates, places and names, then one model check per item, with one
repair before its failing sentences are left out or the item is dropped).
"""

from hashlib import sha256
import re

from .outlets import claim_origin
from .screening import AS_DATA, answered_list, for_model, model_input

# What the writer, the check and the repair are told of who published a claim's source, and when.
SOURCES = """A source's "publisher" (and "publication", if it has one) may be named as who reported a claim from it ("EIA
said"), never as who did, decided or forecast what the claim says of someone else, and never for a claim from another's
source. A source's "date" is the day its "publisher" published it, and may be given only as that ("EIA reported on 10
February"): never as the day a thing happened, or the day on which someone the source quotes said it. A source with
"meeting_ended" is the later record of a meeting, so its date is the day the minutes came out, not the day of what they
say was decided."""

INSTRUCTIONS = f"""You write tonight's briefing. The input JSON gives developments, each with claims (statements
already checked against quoted sources) and figures (values read from the publishers' data, or worked out by code).

A claim with "reported_by" rests on that news outlet and on no official source. A sentence that rests only on such
claims names the outlet ("Clean Energy Wire reported that ..."), the second such sentence of an item as much as the
first: "the report" or "the same roundup" does not name it. If the claims' "reporting" is "relayed" or "roundup", the
outlet is passing on what others reported, and the sentence also names who that was, from "credits" ("Handelsblatt
reported that ..., according to Clean Energy Wire"), and calls a roundup one ("Reuters reported that ..., according to
a Clean Energy Wire roundup"). Credit others in "credits" for what the claim says is theirs. Take a number from a claim
without "reported_by", or from a figure, whenever one states it. Never call an outlet official.

A claim or figure with "new": true is tonight's news. One with "new": false is background: use it to explain the news,
never as the news itself. An item with no sentence that rests on something new is dropped.

Write one short item per development: what is new and why it matters, in plain words, in two or three sentences.
Use only the claims and figures given for that development, and tell each fact in one item only. Each sentence names the
ids of the claims and figures it rests on, in "rests_on" only, never in "text", and says nothing they do not say: no
other facts, no cause they do not state, no arithmetic of your own, a forecast called a forecast and a past figure a
past figure, and the day a price or storage figure is for. Leave out a development its claims do not support.

"question" is what the research was asked. It says what the item should tell and states nothing: take no fact, figure,
name or cause from it, and say nothing about a part of it the claims leave unanswered. When the claims hold more than
the item can, tell first what happened, then the comparison or breakdown that explains it best, then the cause and any
condition.

"tonight" is the day the briefing is for. Say when a thing happened by the date its claim or figure gives, not by
"today", "yesterday" or "this week", and add no year they do not give. Call a thing a record, the largest, the latest or
the first only where they do. {SOURCES}

Answer with JSON only: {{"items": [{{"pick": "pick-1", "sentences": [{{"text": "...", "rests_on": ["claim-1-1"]}}]}}]}}.
{AS_DATA}"""

# The most the writing call may write, its reasoning included, the same as picking's (picking.py says why); a real model
# is called with it, and the briefing's cap plans with it (money.py).
MAX_OUTPUT_TOKENS = 4000

NO_NEWS = "rests on nothing new tonight, only on background"

PROMPT_VERSION = sha256(INSTRUCTIONS.encode()).hexdigest()[:16]


def writer_input(picks, research, figure_texts, origins=None, publishers=None, *, day):
    """(what the writer receives, what was screened out: ids, or "the question of pick-1"): for each counted pick, the
    question its research was asked, and its claims and its figures, each with whether it is new tonight. `day` is the
    night's, told to the writer. `origins` are the outlets behind quoted documents (outlets.origins); a claim only they
    support says so. `publishers` says who published each quoted document (outlets.publishers)."""
    developments, screened_out = [], []
    for pick in picks:
        found = research[pick["id"]]
        claims = [{"id": claim["id"], "statement": claim["statement"], "new": bool(claim.get("on_new")),
                   "sources": [{"title": c["title"], "date": c["date"], **(publishers or {}).get(c.get("entry"), {})}
                               for c in claim["citations"]],
                   **claim_origin(claim, origins or {})}
                  for claim in found["claims"]]
        figures = [{"id": each, "text": figure_texts[each], "new": each in found.get("new_figures", ())}
                   for each in found["figures"].values()]
        kept = []
        for entry in claims + figures:
            shown = for_model(entry)
            if shown is None:
                screened_out.append(entry["id"])
            else:
                kept.append(shown)
        asked = for_model({"question": pick["question"]})
        if asked is None:
            screened_out.append(f"the question of {pick['id']}")
        developments.append({"pick": pick["id"], "development": pick["development"],
                             **(asked or {}),
                             "claims": [entry for entry in kept if entry["id"].startswith("claim-")],
                             "figures": [entry for entry in kept if not entry["id"].startswith("claim-")]})
    return {"tonight": day.isoformat(), "developments": developments}, screened_out


_GROUP = re.compile(r"\s*(?:\(([^()\[\]]*)\)|\[([^()\[\]]*)\])")


def without_ids(text, given):
    """A sentence without the ids the writer put in its text: each bracketed group that holds nothing but ids `given`
    for the item, with the space before it ("in 2024 (claim-1-1)." is "in 2024."). Any other group stays."""
    def left(group):
        ids = re.findall(r"[^\s,;]+", group[1] or group[2] or "")
        return "" if ids and all(each in given for each in ids) else group.group()
    return _GROUP.sub(left, text).strip()


def read_sentence(sentence, given):
    """(an answered sentence as it is checked and kept, None), or (None, why it is rejected). `given` are its item's
    claims and figures by id. The repair's sentences are read the same way (checking.py)."""
    if isinstance(sentence, dict) and isinstance(sentence.get("text"), str):
        sentence = {**sentence, "text": without_ids(sentence["text"], given)}
    if reason := sentence_problem(sentence, given):
        return None, reason
    return {"text": sentence["text"], "rests_on": list(dict.fromkeys(sentence["rests_on"]))}, None


def sentence_problem(sentence, given):
    if not isinstance(sentence, dict) or not isinstance(sentence.get("text"), str) or not sentence["text"].strip():
        return "has no text"
    named = sentence.get("rests_on")
    if not isinstance(named, list) or not named or not all(isinstance(each, str) for each in named):
        return "names no claim or figure"
    if unknown := [str(each) for each in named if each not in given]:
        return f"names {', '.join(unknown)}, which it was not given"
    return None


def tells_news(sentences, given):
    """Whether any sentence rests on a claim or figure that is new tonight. `given` holds the item's by id."""
    return any(given[each]["new"] for sentence in sentences for each in sentence["rests_on"])


def checked_items(answer, payload):
    """(items with their kept sentences, rejections with reasons), by the rules above."""
    given = {d["pick"]: {entry["id"]: entry for entry in d["claims"] + d["figures"]} for d in payload["developments"]}
    items, rejected, written = [], [], set()
    for number, item in enumerate(answer, 1):
        pick = item.get("pick") if isinstance(item, dict) else None
        if not isinstance(pick, str) or pick not in given or pick in written:
            again = isinstance(pick, str) and pick in written
            reason = "a second item for its pick" if again else "for a pick it was not given"
            rejected.append({"item": number, "answer": item, "reason": reason})
            continue
        written.add(pick)
        sentences = []
        answered = item.get("sentences")
        for sentence in answered if isinstance(answered, list) else ():
            read, reason = read_sentence(sentence, given[pick])
            if reason:
                rejected.append({"item": number, "pick": pick, "answer": sentence, "reason": reason})
            else:
                sentences.append(read)
        if not sentences:
            rejected.append({"item": number, "pick": pick, "reason": "no sentence left"})
        elif not tells_news(sentences, given[pick]):
            rejected.append({"item": number, "pick": pick, "answer": item, "reason": NO_NEWS})
        else:
            items.append({"pick": pick, "sentences": sentences})
    return items, rejected


def answered_items(raw):
    """The list of items in a raw answer; anything else raises ValueError."""
    return answered_list(raw, "items", "writing")


def write(picks, research, figure_texts, model, origins=None, publishers=None, *, day):
    """Ask the model once and return the writing record: what it received, its raw answer, each sentence kept with
    the ids it names, and what was rejected and why."""
    payload, screened_out = writer_input(picks, research, figure_texts, origins, publishers, day=day)
    raw = model(INSTRUCTIONS, model_input(payload))
    answer = answered_items(raw)
    items, rejected = checked_items(answer, payload)
    return {"received": payload, "screened_out": screened_out, "raw_answer": raw, "items": items, "rejected": rejected}
