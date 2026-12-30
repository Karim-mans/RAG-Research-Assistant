"""Picking: one model call chooses what tonight's briefing is about, and code decides which of its picks stand.

The model is given the night's list and nothing else of it: its documents (publisher, title, date, class, and its
summary or else how it opens, prose.py; an outlet's its opening words in any case, with its kind and the official
document it reports on, outlets.py), its figures (each as the text a checked figure states) and its outlook changes.
Never `left_out`, which names documents and values that were withheld or switched off. Each entry is screened first
(screening.py); an official document whose opening alone is held back is shown without it.

The instructions say who the briefing is for and what is news to them, and that no pick is right on a day without any.
It answers with up to MAX_PICKS developments, each with the ids of the entries it rests on and one research question.
Code then keeps a pick only if:

- every id it names was given to the model (anything else, a withheld document included, rejects the whole pick);
- at least one of them is new tonight (a figure listed only as the start of a move is not);
- it has a question.

Two picks about the same development are merged: a pick that shares any entry with one already kept is folded into
that one, which keeps its own question and gains what the later pick named. Sharing counts an outlook change's own
figures, the two values a move is worked out from and the official document an outlet reports on, so "the storage draw"
and "this week's storage value" are one development. A document that both picks name does not count: one release can
hold several stories, as an edition of the outlook or a roundup does, and a merge would lose the later question. If the
two answers turn out to tell the same thing, one is left out after research (outlets.repeats). At most MAX_PICKS are
kept, in the model's order; the rest are rejected.
"""

from hashlib import sha256

from scripts.rag_assistant.research_agent.utils.figures import from_saved

from .screening import AS_DATA, answered_list, for_model, model_input

MAX_PICKS = 5
# The most the picking call may write, its reasoning included; a real model is called with it, and the briefing's cap
# plans with it (money.py). The same as research's calls, whose reasoning alone can pass 1,800 tokens on this model
# (research_agent/utils/models.py): an answer cut off at the limit loses the night.
MAX_OUTPUT_TOKENS = 4000
LIST_FIELDS = ("id", "publisher", "title", "published_on", "class")
MORE_FIELDS = ("reporting", "opening", "reports_on")  # where a document has them; an official one only an opening
CHANGE_FIELDS = ("id", "series_id", "year", "from_edition", "to_edition", "released_on", "headline", "figures")
NOT_FIGURE_FIELDS = ("id", "type", "new", "replaces")

INSTRUCTIONS = f"""You choose what tonight's briefing is about. Its readers follow energy markets (oil, gas, electricity and
renewables) and inflation and interest rates in the US and the UK. The input JSON lists what was released since the
last briefing: documents (publisher, title, date, and a summary or their opening words when there are any), figures
(values read from the publishers' data, and changes worked out by code from them) and changes to the latest outlook.

Pick the developments that matter most to those readers, the most important first, at most {MAX_PICKS}. A development is
news when tonight's release tells them something that was not known before and matters now: a forecast raised or cut, the
first or a revised official figure for a recent period, a price, supply, demand or stock level that moved sharply or
set a record, an inflation figure or an interest-rate decision, a policy, rule or support scheme decided or proposed,
an outage, conflict or other event that changes supply or demand. Judge a document by what it says, not by how plain
its title is: a regular official release, such as a monthly outlook, an inflation bulletin or a central bank's
statement, often holds the day's biggest news under a title that does not say so. One with neither a summary nor
opening words is judged by what that kind of release always reports.

However new the document, these are not news: a look back at a period that ended many months ago, an explainer, a
ranking or comparison of countries or companies, an opinion or a survey, a profile of one company, project or technology.
Never pick one to fill a place. Fewer picks are right on a day with less to say, and none on a day without news.

A passing mention of a general event, such as weather, a conflict or politics, is news only when the material shown
itself ties it to an energy or economic development. Do not work out such an effect yourself. A direct report of an
energy project, policy, support scheme, market move, outage or economic decision stays news however short it is, in a
roundup too. This does not change how an official release with neither a summary nor opening words is judged.

For each pick, give a short name, the ids of the entries it rests on (only ids from the input, at least one of them
new) and one research question that a research assistant searching official publications will answer about it. One
development per pick: put everything about one development in the same pick.

A document with "reporting" is a news outlet's: "original" is its own report, "relayed" its account of
another outlet's, "roundup" a digest of several stories other outlets reported. Prefer an official release of the same development, and put both in one pick. When a pick
rests on an outlet, name the one story the question is about, and ask both what the outlet reported and what the
official source says, above all for any number. Two stories of one roundup are two picks, and so are two separate
developments in one official document, such as an outlook that changes both its oil and its gas forecast.

Answer with JSON only: {{"picks": [{{"development": "...", "rests_on": ["id", ...], "question": "..."}}]}}.
{AS_DATA}"""

PROMPT_VERSION = sha256(INSTRUCTIONS.encode()).hexdigest()[:16]


def figure_of(entry):
    """The checked figure a list entry states (an observed value, a move worked out by code, or an outlook cell)."""
    return from_saved({key: value for key, value in entry.items() if key not in NOT_FIGURE_FIELDS})


def offered_entries(listing, summaries):
    """What the model may see of the list, each part apart: documents, figures and outlook changes."""
    documents = []
    for entry in listing["documents"]:
        shown = {key: entry.get(key) for key in LIST_FIELDS} | {key: entry[key] for key in MORE_FIELDS if key in entry}
        if summary := summaries.get(entry["snapshot_id"]):
            shown["summary"] = summary
            if "reporting" not in entry:  # an official document's summary stands for its opening
                shown.pop("opening", None)
        documents.append(shown)
    figures = [{"id": entry["id"], "new": entry["new"], "text": figure_of(entry).text()} for entry in listing["figures"]]
    changes = [{key: entry.get(key) for key in CHANGE_FIELDS} for entry in listing["outlook_changes"]]
    return {"documents": documents, "figures": figures, "outlook_changes": changes}


def screened(entry):
    """The entry as the model may see it, or None when the screening holds it back. An official document held back for
    its opening alone is shown without it."""
    shown = for_model(entry)
    if shown is None and "opening" in entry and "reporting" not in entry:
        shown = for_model({key: value for key, value in entry.items() if key != "opening"})
    return shown


def model_list(listing, summaries):
    """(the list as the model receives it, ids screened out). An entry that fails the screen is left out whole, but for
    an official opening (`screened`)."""
    payload, screened_out = {}, []
    for part, entries in offered_entries(listing, summaries).items():
        payload[part] = []
        for entry in entries:
            shown = screened(entry)
            if shown is None:
                screened_out.append(entry["id"])
            else:
                payload[part].append(shown)
    return payload, screened_out


def links(listing):
    """{id: ids it brings with it}: an outlook change its figures, a move the two values it comes from, an outlet's
    report the official document it is about."""
    linked = {entry["id"]: set(entry.get("figures") or ()) for entry in listing["outlook_changes"]}
    linked |= {entry["id"]: set(entry.get("inputs") or ()) for entry in listing["figures"]}
    linked |= {entry["id"]: {entry["reports_on"]} for entry in listing["documents"] if entry.get("reports_on")}
    return linked


def reach(ids, linked):
    return set(ids).union(*(linked.get(each, set()) for each in ids))


def shared_entries(pick, other, linked, documents):
    """The entries that make two picks one development: what both reach, apart from a document both name and neither
    reaches through an outlet's report of it."""
    brought = set().union(*(linked.get(each, set()) for each in (*pick, *other)))
    both_name = set(pick) & set(other) & documents
    return sorted(reach(pick, linked) & reach(other, linked) - (both_name - brought))


def problem(pick, offered, new):
    """Why a pick cannot stand, or None."""
    if not isinstance(pick, dict):
        return "not a pick"
    named = pick.get("rests_on")
    if not isinstance(named, list) or not named or not all(isinstance(each, str) for each in named):
        return "names no entries"
    if unknown := [each for each in named if each not in offered]:
        return f"names {', '.join(unknown)}, not on the list it was given"
    if not any(each in new for each in named):
        return "names nothing new tonight"
    if not isinstance(pick.get("question"), str) or not pick["question"].strip():
        return "has no question"
    return None


def checked_picks(answer, payload, listing):
    """(accepted, rejected, merged) from the model's picks, by the rules above."""
    offered = {entry["id"] for part in payload.values() for entry in part}
    new = {entry["id"] for entry in payload["documents"] + payload["outlook_changes"]}
    new |= {entry["id"] for entry in payload["figures"] if entry["new"]}
    linked = links(listing)
    documents = {entry["id"] for entry in listing["documents"]}
    accepted, rejected, merged = [], [], []
    for number, pick in enumerate(answer, 1):
        pick_id = f"pick-{number}"
        if reason := problem(pick, offered, new):
            rejected.append({"id": pick_id, "answer": pick, "reason": reason})
            continue
        named = list(dict.fromkeys(pick["rests_on"]))
        same = next((kept for kept in accepted if shared_entries(named, kept["rests_on"], linked, documents)), None)
        if same:
            shared = shared_entries(named, same["rests_on"], linked, documents)
            same["rests_on"] += [each for each in named if each not in same["rests_on"]]
            same["merged"].append(pick_id)
            merged.append({"id": pick_id, "into": same["id"], "answer": pick,
                           "reason": f"shares {', '.join(shared)} with {same['id']}"})
            continue
        if len(accepted) == MAX_PICKS:
            rejected.append({"id": pick_id, "answer": pick, "reason": f"more than {MAX_PICKS} developments"})
            continue
        accepted.append({"id": pick_id, "development": str(pick.get("development") or "").strip(),
                         "question": pick["question"].strip(), "rests_on": named, "merged": []})
    return accepted, rejected, merged


def answered_picks(raw):
    """The list of picks in a raw answer; anything else raises ValueError."""
    return answered_list(raw, "picks", "picking")


def pick(listing, summaries, model):
    """Ask the model once and return the picking record: the exact list it received, its raw answer, and the
    accepted, rejected and merged picks with reasons."""
    payload, screened_out = model_list(listing, summaries)
    raw = model(INSTRUCTIONS, model_input(payload))
    answer = answered_picks(raw)
    accepted, rejected, merged = checked_picks(answer, payload, listing)
    # Questions the money left no room for: the night fills it as it researches (night.py).
    return {"received": payload, "screened_out": screened_out, "raw_answer": raw, "accepted": accepted,
            "rejected": rejected, "merged": merged, "skipped_for_money": []}
