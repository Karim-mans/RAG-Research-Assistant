"""The figures of one part (development, held-out or older), from the graded runs of its days. Plain arithmetic.

Every figure is reported for each run apart: the archive run (every archived source) and the production-equivalent
run (only the sources the nightly run collects). RULES below is the scoring, saved with each
result; scripts/deploy/briefing_ready.py names the version of it Karim approved.
"""

from collections import Counter
from hashlib import sha256
import json
from statistics import mean

from scripts.briefing.money import CAP
from scripts.deploy.briefing_ready import COVERAGE_MINIMUM

from .causes import CAUSES
from .coverage import coverage_groups

LEVELS = ("confirmed", "estimated", "unknown")
# Each run's recall is counted over the required entries its own sources could reach.
OWN_GROUP = {"archive": "archive", "production": "production"}
# A pass stops after this many runs in a row lost anything to the provider (a timeout, outage or failed call): one
# blip is scored with its losses left out, but an outage would pay for nights that only fail.
PROVIDER_STOP = 2
# A pass stops after this many runs in a row with a failed rerank, or after a run whose every rerank failed: the night
# keeps the fused order, which would make a Cohere outage or a wrong key look like the briefing's weakness.
RERANK_STOP = 2
# A pass stops after this many nights in a row that failed because the briefing model's own answers could not be read
# (cut off at the output limit, not JSON): they count against the briefing, but a fault that takes every night would
# pay for a whole pass that measures nothing else.
UNREADABLE_STOP = 2
THRESHOLDS = {"nightly_source_coverage_minimum": COVERAGE_MINIMUM, "nightly_source_coverage_target": 0.75,
              "cap_usd": CAP, "provider_stop_runs": PROVIDER_STOP, "rerank_stop_runs": RERANK_STOP,
              "unreadable_stop_nights": UNREADABLE_STOP}

RULES = {
    "facts": "Required facts are graded one by one by the judge: covered, missing or wrong. It is shown the finished "
             "text of the items for this, never the claims, figures and quotes they rest on. One item may cover the "
             "facts of several entries. Pass and fail measure factual accuracy: a fact stated otherwise than the "
             "reference is wrong even when the source the briefing was given was itself wrong. Of each wrong fact "
             "the judge is then asked apart, and shown the claims and figures its item rests on, whether the item "
             "stated it as they do (a source error) or not (a fidelity error as well).",
    "entries": "Credit is per fact. A required entry is complete when every fact is covered, partial when some are "
               "covered and not all (a wrong fact beside them keeps them their credit), wrong when none is covered "
               "and any is stated wrongly, and missed when none is covered or wrong. It appears (counts for recall) "
               "when complete or partial. Facts covered counts every covered fact, in partial entries too.",
    "judge_answers": "The judge's answers are read part by part. A wrong fact counts as wrong even when the judge "
                     "named no item for it or did not say whether its source was wrong (then it is neither a source "
                     "error nor a fidelity error, and is listed apart), and a finding on an item counts in whatever "
                     "form it is written. A covered fact counts only when its whole answer can be read and code finds "
                     "every excerpt the judge copied for it in the finished text of an item it named (quotation "
                     "marks, dashes and spaces read alike). A response to a correction or source error graded fail or "
                     "leak needs such an excerpt too, or it counts as unreadable. A fact without a readable verdict "
                     "is left out of the facts and counted beside the factual errors; an entry with none covered and "
                     "such a fact is left out of recall. Every answer is saved whole.",
    "optional": "Optional entries are not graded: they neither earn nor cost anything.",
    "availability": "An entry whose evidence was unknown at the cutoff is not evaluable, never a pass. That includes "
                    "a document whose own text says it was edited after the day or gives no day for the edit, also "
                    "when the reference list does not say so. Results from confirmed and estimated evidence are "
                    "reported apart, and every figure gives the confirmed, estimated and unknown counts.",
    "recall": "The archive run's recall is over the required entries the archive holds, the production run's over "
              "those the nightly sources hold; overall recall over every required entry is given beside each. A "
              "group with no required entry has no recall: not available, never 0% or 100%.",
    "averages": "Results are given over all entries and as the average of the days that have the group; quiet "
                "days are reported apart and left out of every news score.",
    "errors": "Wrong answers (each wrong fact, a factual error, with how many of them are source errors; and each "
              "correction or source error graded fail) and leaks (a correction graded leak, or anything the leakage "
              "check found in a model's input) are counted apart, never as one error rate.",
    "fidelity": "Evidence fidelity is reported apart and never merged into pass, fail or recall: whether each item "
                "matches its own claims, figures and quotes, whatever the truth. It counts the judge's unsupported "
                "statements and figures that differ from the item's own, and the wrong facts the item did not state "
                "as its source did.",
    "source_coverage": "Nightly source coverage is the required entries whose evidence the nightly sources held, out "
                       "of all required entries. Below the minimum, publication is blocked as a source gap; it is "
                       "never a failure of the briefing and never changes its recall.",
    "outside_sources": "The production run's research may read only the nightly sources. Every reranker candidate "
                       "and shown passage from another publisher is counted as an input from outside the run's "
                       "sources; when any exists, that run's figures are not valid for the production group. A "
                       "research run that left no record is unrecorded, neither clean nor outside, and while any is, "
                       "the run cannot be shown valid.",
    "causes": "Every missed required entry and every fact not covered (missing or wrong) of any other gets one cause, "
              "worked out by code (evals/briefing/causes.py) the same way for a wrong fact; a wrong fact stated as "
              "its source did is also marked a source error beside its cause, which then names the step where the "
              "true fact never reached the run. An entry naming EIA values follows each value's own path too, and "
              "the path that got furthest gives the cause (the document's on a tie; unknown when any path is "
              "unknown). Unknown is always shown. A fact whose item was written and then dropped "
              "without being checked (checking's money ran out, the checking model's answer could not be read, or a "
              "check or repair call failed other than by the provider) is unchecked, never a generation failure: "
              "the item was not published, so it is neither a factual error nor a fidelity error.",
    "reranking": "A search whose reranking failed keeps the fused order, as a real night does; in a scored "
                 "pass the searches and the failed ones are counted beside each run's figures. A pass stops after a "
                 f"run whose every search (two at least) failed reranking, or after {RERANK_STOP} runs in a row with "
                 "a failed one.",
    "keys": "A refused key (OpenAI's or Cohere's) stops the pass at once, whichever stage meets it; that run is not "
            "scored and nothing more is sent.",
    "provider": "What the provider lost (a timeout, outage or failed call stopped the night, failed a question's "
                "research or failed a check) is a provider failure, not the briefing's: a missed required entry it "
                "lost is left out of recall, and a missing fact it lost out of the facts (the rest of a partial entry "
                "still counts), listed apart with the nights, questions and checks the provider failed. A pass stops "
                f"after {PROVIDER_STOP} runs in a row that lost anything to the provider; a judge call the provider "
                "still fails after two more tries stops the pass.",
    "unreadable": "A night that failed because the briefing model's own answers could not be read (cut off at the "
                  "output limit, or not JSON) counts against the briefing, as any night it failed. A pass stops after "
                  f"{UNREADABLE_STOP} such nights in a row, a run that called no model neither counting nor breaking "
                  "the row.",
    "quiet": "On a restraint day the picking call may run and nothing after it. On an empty day there is no model "
             "call, no search, no spending and no draft. A quiet day whose night failed or was capped before it "
             "broke either rule (its picking call failed, say) is not tested, never passed.",
    "parts": "Development, held-out and older days are scored and reported apart.",
}
RULES_VERSION = sha256(json.dumps([RULES, THRESHOLDS], sort_keys=True).encode()).hexdigest()[:16]


# Required entries no recall counts: unknown evidence, or a judge's answer that could not be read.
UNSCORED = ("not_evaluable", "unreadable")


def counted(row):
    """Whether a required entry counts for recall and facts: evaluable, readable and not lost to the provider."""
    return row["status"] not in UNSCORED and not row.get("provider")


def judged_facts(row):
    """The entry's facts with a verdict, less the missing ones the provider lost."""
    lost = set(row.get("provider_facts") or ())
    return [each for number, each in enumerate(row["facts"] or [])
            if number not in lost and each["verdict"] != "unreadable"]


def unread_facts(row):
    """How many facts of an entry the judge answered for without a verdict that could be read."""
    if row["facts"] is None:
        return row.get("facts_asked", 0) if row["status"] == "unreadable" else 0
    return sum(each["verdict"] == "unreadable" for each in row["facts"])


def appeared(status):
    return status in ("complete", "partial")


def share(hit, of):
    return round(hit / of, 4) if of else None


def coverage(days, nightly):
    """The three coverage groups with counts, each split by the level of its evidence."""
    levels = {f"{day['cutoff']} {item['id']}": item["evidence"]["availability"]
              for day in days for item in day["items"]}
    return {group: {"entries": len(names), "levels": {level: sum(levels[name] == level for name in names)
                                                      for level in LEVELS}}
            for group, names in coverage_groups(days, nightly).items()}


def source_coverage(groups):
    """The nightly sources' share of the required entries, against the minimum and the target."""
    held, of = groups["production"]["entries"], groups["overall"]["entries"]
    found = share(held, of)
    minimum, target = THRESHOLDS["nightly_source_coverage_minimum"], THRESHOLDS["nightly_source_coverage_target"]
    return {"held": held, "of": of, "share": found, "minimum": minimum, "target": target,
            "meets_minimum": None if found is None else found >= minimum,
            "meets_target": None if found is None else found >= target,
            "blocks_publication": None if found is None else found < minimum}


def recall(rows, group, level=None):
    """{"hit", "of", "share", "levels"} over the required entries of a group, all its days together, with the entries
    left out because the provider lost them or the judge's answer could not be read, and the share if every one of
    those counted as missed (`if_missed`)."""
    inside = [row for row in rows if group in row["groups"]]
    counts = {each: sum(row["level"] == each for row in inside) for each in LEVELS}
    leveled = [row for row in inside if level is None or row["level"] == level]
    base = [row for row in leveled if counted(row)]
    hit = sum(appeared(row["status"]) for row in base)
    lost = sum(bool(row.get("provider")) and row["status"] not in UNSCORED for row in leveled)
    unreadable = sum(row["status"] == "unreadable" for row in leveled)
    return {"hit": hit, "of": len(base), "share": share(hit, len(base)), "levels": counts, "lost_to_provider": lost,
            "unreadable": unreadable, "if_missed": share(hit, len(base) + lost + unreadable)}


def held_to_the_mark(own):
    """(told, of) as the pass mark counts a run's recall: every entry the provider lost or whose judge's answer could
    not be read is one the briefing did not tell. Whole numbers: `if_missed` is rounded."""
    return own["hit"], own["of"] + own["lost_to_provider"] + own["unreadable"]


def source_error(fact):
    """A wrong fact the item stated as the claims and figures it rests on do: the source it was given was wrong."""
    return fact["verdict"] == "wrong" and fact["as_in_source"] is True


def wrong_facts(rows, as_in_source=None):
    """"<day> <entry> fact <n>" for each wrong fact; only those the judge said were (or were not) as in the source,
    or with `as_in_source` "unknown" those it did not say of."""
    wanted = {None: (True, False, None), "unknown": (None,)}.get(as_in_source, (as_in_source,))
    return [f"{row['day']} {row['id']} fact {number}" for row in rows
            for number, each in enumerate(row["facts"] or [], 1)
            if each["verdict"] == "wrong" and each["as_in_source"] in wanted]


def facts_told(rows):
    """Each credited or wrong fact with the briefing's words the judge gave for it, found in an item it named."""
    return [{"day": row["day"], "entry": row["id"], "fact": number, "text": each.get("fact"),
             "verdict": each["verdict"], "excerpts": each.get("excerpts", [])}
            for row in rows for number, each in enumerate(row["facts"] or [], 1)
            if each["verdict"] in ("covered", "wrong")]


def facts_unreadable(rows):
    """Each fact whose verdict could not be read, with why, and whether it is a credit that failed only on its words
    (`excerpts_failed`). An entry whose whole answer could not be read is one row for its `facts`, with no `fact`."""
    found = []
    for row in rows:
        about = {"day": row["day"], "entry": row["id"]}
        if row["status"] == "unreadable" and row["facts"] is None:
            found.append({**about, "fact": None, "facts": unread_facts(row), "text": None,
                          "why": row.get("judge_unreadable"), "excerpts_failed": False})
        found += [{**about, "fact": number, "facts": 1, "text": each.get("fact"), "why": each.get("unread"),
                   "excerpts_failed": each.get("excerpts_failed", False)}
                  for number, each in enumerate(row["facts"] or [], 1) if each["verdict"] == "unreadable"]
    return found


def quiet_statements(quiet):
    """What the judge found unsupported in the items of quiet days, and which of those days' checks could not be read:
    listed for a person to read, and counted in no other figure."""
    return {"unsupported": [{"day": result["day"], "statement": statement} for result in quiet
                            for each in result["items"] for statement in each["unsupported"]],
            "unreadable": [f"{result['day']}: {result['items_unreadable']}" for result in quiet
                           if result.get("items_unreadable")]}


def day_average(rows, group):
    """The average of the days' own recalls, over the days that have the group; None when no day has it."""
    found = [recall([row for row in rows if row["day"] == day], group)["share"] for day in dict.fromkeys(
        row["day"] for row in rows)]
    found = [each for each in found if each is not None]
    return {"share": round(mean(found), 4) if found else None, "days": len(found)}


def run_scores(kind, results):
    """The figures of one run kind over the part's days."""
    news = [result for result in results if not result["quiet_test"]]
    rows = [{**entry, "day": result["day"]} for result in news for entry in result["entries"] if entry["required"]]
    own = OWN_GROUP[kind]
    # An entry whose appearance could not be told keeps the verdicts that could be read, wrong facts above all.
    evaluable = [row for row in rows if counted(row) or row["status"] == "unreadable"]
    facts = [verdict for row in evaluable for verdict in judged_facts(row)]
    items = [flag for result in news for flag in result["items"]]
    outcomes = [outcome for result in results for outcome in result["outcomes"]]
    leaks = [{**leak, "day": result["day"]} for result in results for leak in result["leaks"]]
    causes = Counter(cause["cause"] for result in results for cause in result["causes"])
    steps = Counter(f"{cause['cause']}: {cause['step']}" for result in results for cause in result["causes"])
    spend = [{"day": result["day"], "dollars": result["spend"]} for result in results]
    outside = [{**each, "day": result["day"]} for result in results for each in result.get("outside_sources", [])]
    unread = [f"{result['day']}: {each}" for result in results for each in result.get("outside_unrecorded", [])]
    return {
        "recall": {"own": {"group": own, **recall(rows, own), "day_average": day_average(rows, own)},
                   "overall": {"group": "overall", **recall(rows, "overall"),
                               "day_average": day_average(rows, "overall")},
                   "by_level": {level: recall(rows, own, level) for level in ("confirmed", "estimated")}},
        "not_evaluable": [f"{row['day']} {row['id']}" for row in rows if row["status"] == "not_evaluable"],
        # The judge's answer could not be read: never a pass or a miss, and listed apart from unknown evidence.
        "judge_unreadable": [f"{row['day']} {row['id']}" for row in rows if row["status"] == "unreadable"],
        "items_unreadable": [f"{result['day']}: {result['items_unreadable']}" for result in news
                             if result.get("items_unreadable")],
        # Lost to the provider (a timeout, outage or failed call): never a miss, and listed apart.
        "provider": {"entries": [f"{row['day']} {row['id']}" for row in rows
                                 if row.get("provider") and row["status"] not in UNSCORED],
                     "nights": [f"{result['day']}: {lost['night']}" for result in results
                                if (lost := result.get("provider") or {}).get("night")],
                     "questions": [f"{result['day']} {each}" for result in results
                                   for each in (result.get("provider") or {}).get("questions", [])],
                     "checks": [f"{result['day']} {each}" for result in results
                                for each in (result.get("provider") or {}).get("checks", [])]},
        "statuses": dict(Counter(row["status"] for row in rows)),
        "facts": {"covered": sum(each["verdict"] == "covered" for each in facts),
                  "missing": sum(each["verdict"] == "missing" for each in facts),
                  "wrong": sum(each["verdict"] == "wrong" for each in facts),
                  "source_errors": sum(map(source_error, facts)),
                  "of": len(facts), "unreadable": sum(unread_facts(row) for row in rows),
                  "by_level": {level: {"covered": sum(v["verdict"] == "covered" for row in evaluable
                                                      if row["level"] == level for v in judged_facts(row)),
                                       "of": sum(len(judged_facts(row)) for row in evaluable if row["level"] == level)}
                               for level in ("confirmed", "estimated")}},
        # For a person to read: the words behind each credit and error, and why a verdict could not be read.
        "facts_told": facts_told(rows), "facts_unreadable": facts_unreadable(rows),
        "quiet_statements": quiet_statements([result for result in results if result["quiet_test"]]),
        # What research's own figure check did to the statements it drafted (scripts/rag_assistant/research_agent).
        "statements": {part: sum(result.get("statements", {}).get(part, 0) for result in results)
                       for part in ("sent_back", "left_out")},
        "items": {"items": len(items), "repeats": sum(each["repeats"] is not None for each in items)},
        "wrong_answers": {"wrong_facts": wrong_facts(evaluable),
                          "source_errors": wrong_facts(evaluable, as_in_source=True),
                          "outcomes_failed": [f"{each['day']} {each['entry']}" for each in outcomes
                                              if each["grade"] == "fail"]},
        # Fidelity to the item's own evidence, whatever the truth: never part of pass, fail or recall.
        "fidelity": {"items": len(items), "unsupported": sum(len(each["unsupported"]) for each in items),
                     "wrong_figures": sum(len(each["wrong_figures"]) for each in items),
                     "facts_unlike_source": wrong_facts(evaluable, as_in_source=False),
                     "facts_source_unknown": wrong_facts(evaluable, as_in_source="unknown")},
        "leaks": {"outcomes_leaked": [f"{each['day']} {each['entry']}" for each in outcomes if each["grade"] == "leak"],
                  "inputs": leaks,
                  "unrecorded": [f"{result['day']}: {each}" for result in results for each in result["unrecorded"]]},
        "outcomes": outcomes,
        # valid: False with any input from outside, None while some research cannot be checked, else True.
        "outside_sources": {"inputs": outside, "days": sorted({each["day"] for each in outside}),
                            "unrecorded": unread, "valid": False if outside else None if unread else True},
        "causes": {cause: causes.get(cause, 0) for cause in CAUSES},
        "missed": [{"day": result["day"], **cause} for result in results for cause in result["causes"]],
        "cause_steps": dict(sorted(steps.items())),
        "quiet": [{"day": result["day"], **result["quiet"]} for result in results if result["quiet_test"]],
        "reranking": reranking(results),
        "failed": [f"{result['day']}: {result['failed']}" for result in results if result["failed"]],
        "nights": [{"day": result["day"], "state": result["state"], "problems": result["problems"],
                    "unchecked": result["unchecked"]} for result in results],
        "cost": {"nights": spend, "average": round(mean(each["dollars"] for each in spend), 6) if spend else None,
                 "over_cap": [each["day"] for each in spend if each["dollars"] > CAP + 1e-9]},
    }


def reranking(results):
    """The run's searches and those whose reranking failed (they kept the fused order), counted only where the scorer
    watched Cohere (a paid pass); `recorded` False otherwise. `scored_runs` 0 means the pass stopped before any run
    of this kind was scored."""
    watched = [result for result in results if result.get("reranking")]
    return {"recorded": bool(watched), "scored_runs": len(results),
            "searches": sum(each["reranking"]["searches"] for each in watched),
            "failed": sum(each["reranking"]["failed"] for each in watched),
            "days": [f"{each['day']}: {each['reranking']['failed']} of {each['reranking']['searches']}"
                     + (f" ({each['reranking']['errors'][0]})" if each["reranking"]["errors"] else "")
                     for each in watched if each["reranking"]["failed"]]}


def part_scores(part, days, results, nightly):
    """Everything the report states of one part."""
    groups = coverage(days, nightly)
    return {"part": part, "days": len(days), "quiet_days": sum(bool(day.get("quiet_test")) for day in days),
            "coverage": groups, "nightly_source_coverage": source_coverage(groups),
            "runs": {kind: run_scores(kind, [result for result in results if result["run"] == kind])
                     for kind in OWN_GROUP}}
