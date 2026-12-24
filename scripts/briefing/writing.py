"""Writing: one model call writes the items from verified claims and checked figures only.

The writer is given, for each pick whose research counts, the claims that survived the assistant's quote check (with
the title and date of what each quotes) and the checked figures handed in to its question. Nothing else: no list, no
passage, no question. Each entry is screened first (screening.py).

It answers with one item per development, each a few sentences, and every sentence names the ids of the claims and
figures it rests on. Code then rejects:

- an item for a pick it was not given, or a second item for the same pick;
- a sentence with no text, or one that names no id;
- a sentence that names any id that was not given for its own item.

An item left with no sentence is dropped. Whether each kept sentence says only what its claims say is checked after
this (checking.py: code checks of numbers, units, dates, places and names, then one model check per item, with one
repair before an item is dropped).
"""

from hashlib import sha256

from .outlets import claim_origin
from .screening import AS_DATA, answered_list, for_model, model_input

INSTRUCTIONS = f"""You write tonight's energy briefing. The input JSON gives developments, each with claims (statements
already checked against quoted sources) and figures (values read from the publishers' data, or worked out by code).

A claim with "reported_by" rests on that news outlet and on no official source. A sentence that rests only on such
claims names the outlet ("Clean Energy Wire reported that ..."). If the claims' "reporting" is "relayed" or "roundup", the
outlet is passing on what others reported, and the sentence also names who that was, from "credits" ("Handelsblatt
reported that ..., according to Clean Energy Wire"), and calls a roundup one ("Reuters reported that ..., according to
a Clean Energy Wire roundup"). Credit others in "credits" for what the claim says is theirs. Take a
number from a claim without "reported_by", or from a figure, whenever one states it. Never call an outlet official.

Write one short item per development: what is new and why it matters, in plain words, in two or three sentences.
Use only the claims and figures given for that development, and tell each fact in one item only. Each sentence names the ids of the claims and figures it
rests on, and says nothing they do not say: no other facts, no cause they do not state, no arithmetic of your own, a
forecast called a forecast and a past figure a past figure, and the day a price or storage figure is for. Leave out a
development its claims do not support.

Answer with JSON only: {{"items": [{{"pick": "pick-1", "sentences": [{{"text": "...", "rests_on": ["claim-1-1"]}}]}}]}}.
{AS_DATA}"""

# The most the writing call may write, its reasoning included, the same as picking's (picking.py says why); a real model
# is called with it, and the briefing's cap plans with it (money.py).
MAX_OUTPUT_TOKENS = 4000

PROMPT_VERSION = sha256(INSTRUCTIONS.encode()).hexdigest()[:16]


def writer_input(picks, research, figure_texts, origins=None):
    """(what the writer receives, ids screened out): for each counted pick, its claims and its figures. `origins` are
    the outlets behind quoted documents (outlets.origins); a claim only they support says so."""
    developments, screened_out = [], []
    for pick in picks:
        found = research[pick["id"]]
        claims = [{"id": claim["id"], "statement": claim["statement"],
                   "sources": [{"title": c["title"], "date": c["date"]} for c in claim["citations"]],
                   **claim_origin(claim, origins or {})}
                  for claim in found["claims"]]
        figures = [{"id": each, "text": figure_texts[each]} for each in found["figures"].values()]
        kept = []
        for entry in claims + figures:
            shown = for_model(entry)
            if shown is None:
                screened_out.append(entry["id"])
            else:
                kept.append(shown)
        developments.append({"pick": pick["id"], "development": pick["development"],
                             "claims": [entry for entry in kept if entry["id"].startswith("claim-")],
                             "figures": [entry for entry in kept if not entry["id"].startswith("claim-")]})
    return {"developments": developments}, screened_out


def sentence_problem(sentence, given):
    if not isinstance(sentence, dict) or not isinstance(sentence.get("text"), str) or not sentence["text"].strip():
        return "has no text"
    named = sentence.get("rests_on")
    if not isinstance(named, list) or not named or not all(isinstance(each, str) for each in named):
        return "names no claim or figure"
    if unknown := [str(each) for each in named if each not in given]:
        return f"names {', '.join(unknown)}, which it was not given"
    return None


def checked_items(answer, payload):
    """(items with their kept sentences, rejections with reasons), by the rules above."""
    given = {d["pick"]: {entry["id"] for entry in d["claims"] + d["figures"]} for d in payload["developments"]}
    items, rejected, written = [], [], set()
    for number, item in enumerate(answer, 1):
        pick = item.get("pick") if isinstance(item, dict) else None
        if pick not in given or pick in written:
            reason = "a second item for its pick" if pick in written else "for a pick it was not given"
            rejected.append({"item": number, "answer": item, "reason": reason})
            continue
        written.add(pick)
        sentences = []
        for sentence in item.get("sentences") or ():
            if reason := sentence_problem(sentence, given[pick]):
                rejected.append({"item": number, "pick": pick, "answer": sentence, "reason": reason})
            else:
                sentences.append({"text": sentence["text"].strip(), "rests_on": list(dict.fromkeys(sentence["rests_on"]))})
        if sentences:
            items.append({"pick": pick, "sentences": sentences})
        else:
            rejected.append({"item": number, "pick": pick, "reason": "no sentence left"})
    return items, rejected


def answered_items(raw):
    """The list of items in a raw answer; anything else raises ValueError."""
    return answered_list(raw, "items", "writing")


def write(picks, research, figure_texts, model, origins=None):
    """Ask the model once and return the writing record: what it received, its raw answer, each sentence kept with
    the ids it names, and what was rejected and why."""
    payload, screened_out = writer_input(picks, research, figure_texts, origins)
    raw = model(INSTRUCTIONS, model_input(payload))
    answer = answered_items(raw)
    items, rejected = checked_items(answer, payload)
    return {"received": payload, "screened_out": screened_out, "raw_answer": raw, "items": items, "rejected": rejected}
