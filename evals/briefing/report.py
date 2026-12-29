"""The text report of one part's result: what Karim reads. Every figure gives its counts; nothing is merged."""

from collections import Counter

from scripts.deploy.briefing_ready import PASS_MARK, PASS_MARK_SET, completed

from .causes import CAUSES, UNCHECKED_STEPS
from .scoring import held_to_the_mark

# How the report names a cause where its plain name could mislead: a generation failure is the writer's (or the
# research's) doing; an unchecked item is not.
CAUSE_LABELS = {"generation failure": "generation failure (it was shown, then lost or misstated)",
                "unchecked": "lost unchecked",
                "provider failure": "provider failure (timeout, outage or failed call; not the briefing's)"}
RUN_NAMES = {"archive": "Archive run (every archived source)",
             "production": "Production-equivalent run (only the nightly sources)"}


# What became of the run a pass stopped at.
STOPPED = {"before": "That run did not start, nor any after it.",
           "during": "That run's night ran and is counted in the spend, but it was not scored; no run after it started.",
           "after": "That run is saved under days/ but left out of the figures; no run after it started.",
           "provider": "That run and the ones before it are scored, with what the provider lost left out of "
                       "recall; no run after it started.",
           "key": "That run's night is counted in the spend but was not scored; nothing was sent after the refusal, "
                  "and no run after it started.",
           "reranking": "That run is scored, with its failed reranking counted beside its figures; no run after it "
                        "started. Completing this pass with --from makes the runs it stopped for again.",
           "unreadable": "That run and the ones before it are scored, and count against the briefing; no run after it "
                         "started.",
           "error": "That run broke off and was not scored; any spend its night made is counted, and no run after it "
                    "started."}
# How a quiet day's test came out: passed, failed, or not tested (the night failed before it could show anything).
QUIET = {True: "passed", False: "FAILED", None: "not tested"}
# How the "Stopped ..." line names the run, where the stop is not before, during or after it.
STOPPED_WHEN = {"error": "by an error in", "provider": "after the provider failed in",
                "key": "because a key was refused in", "reranking": "after reranking failed in",
                "unreadable": "after the model's answers could not be read in"}


def percent(found):
    """A share with its counts, or "not available" for a group with no entry; a recall also says how many entries it
    left out (lost to the provider, or the judge's answer unreadable) and what it would be if they counted as missed."""
    left_out = [f"{count} {what}" for count, what in ((found.get("lost_to_provider"), "lost to the provider"),
                                                       (found.get("unreadable"), "with the judge's answer unreadable")) if count]
    extra = f"; {' and '.join(left_out)}, {found['if_missed']:.1%} if counted as missed" if left_out else ""
    if found["share"] is None:
        return f"not available (no entry scored{extra})" if extra else "not available (no entry in this group)"
    return f"{found['share']:.1%} ({found['hit']} of {found['of']}{extra})"


def levels(counts):
    return f"confirmed {counts['confirmed']}, estimated {counts['estimated']}, unknown {counts['unknown']}"


def report(scores, manifest):
    lines = [f"# Briefing test days: {scores['part']}", "",
             f"Result `{manifest['result']}`" + (f", a repeat of {', '.join(manifest['repeat_of'])}, which never counts for publishing"
                                                 if manifest["repeat_of"] else "") + ".",
             f"Reference version {manifest['reference']['version']}, fingerprint {manifest['reference']['fingerprint']}.",
             f"Commit {manifest['commit']}; model {manifest['model']}; judge {manifest['judge']['name']} "
             f"(instructions {manifest['judge']['prompt_version']}); scoring rules {manifest['scoring_rules_version']}.",
             f"{scores['days']} days, {scores['quiet_days']} of them quiet.", ""]
    if versions := manifest.get("reported_versions"):
        lines[-1:-1] = [f"Reported versions: briefing {versions['briefing'] or 'none reported'} (expected "
                        f"{versions['expected']}; seen {', '.join(map(str, versions['briefing_seen'])) or 'none'}); "
                        f"judge {versions['judge'] or 'none reported'} (seen "
                        f"{', '.join(map(str, versions['judge_seen'])) or 'none'})."]
    if note := manifest.get("version_note"):
        lines[2:2] = [f"**Model version:** {note}", ""]
    if taken := manifest.get("nights_from"):
        lines += [f"{len(taken['runs'])} of these nights were made and paid for in {taken['result']}, at commit "
                  f"{taken['commit']}, and only graded again here; what they cost below is what they cost then. "
                  + completed(taken) + ".", ""]
    runs = manifest["runs"]
    if stopped := manifest.get("stopped"):
        when = STOPPED_WHEN.get(stopped["when"], stopped["when"])
        lines += [f"Stopped {when} the {stopped['day']} {stopped['run']} run: {stopped['why']}. "
                  + STOPPED[stopped["when"]] + f" {runs['scored']} of {runs['planned']} runs scored; the figures "
                  "below cover only those.", ""]
    elif manifest.get("state") == "in progress":
        lines += [f"In progress: {runs['scored']} of {runs['planned']} runs scored so far; the figures below cover "
                  "only those.", ""]
    lines += [f"Spending is saved as it goes, each call before it is sent, in {manifest['outputs']['spend']}: those "
              "files hold the true total, even for a pass that was killed before this report caught up with its last "
              "run.", "", "## Coverage of the reference by the sources", ""]
    for group, found in scores["coverage"].items():
        lines.append(f"- {group}: {found['entries']} required entries ({levels(found['levels'])})")
    source = scores["nightly_source_coverage"]
    lines += ["", "Nightly source coverage: " + (
        "not available (no required entry)" if source["share"] is None else
        f"{source['share']:.1%} ({source['held']} of {source['of']}), minimum {source['minimum']:.0%} "
        f"{'met' if source['meets_minimum'] else 'NOT met'}, target {source['target']:.0%} "
        f"{'met' if source['meets_target'] else 'not met'}.")]
    if source["blocks_publication"]:
        lines.append("Source gap: publication is blocked until generally useful sources are added. This is not a "
                     "failure of the briefing and does not change its recall.")
    for kind, run in scores["runs"].items():
        lines += ["", f"## {RUN_NAMES[kind]}", ""] + run_lines(run, production=kind == "production")
    lines += ["", "## Replay limitations", ""]
    lines += [f"- {name}: {why}" for name, why in manifest["replay_limitations"].items()]
    return "\n".join(lines) + "\n"


def run_lines(run, production=False):
    """One run's figures in four parts that are never mixed: coverage, factual accuracy, evidence fidelity and
    leakage; then quiet days, repeats and cost."""
    return (coverage_lines(run) + accuracy_lines(run) + fidelity_lines(run) + leakage_lines(run, production)
            + other_lines(run))


def coverage_lines(run):
    """How much of the reference the briefing told, and why the rest was not told."""
    own, overall, facts = run["recall"]["own"], run["recall"]["overall"], run["facts"]
    lines = [
        "### Coverage", "",
        f"- Recall against its own sources ({own['group']}): {percent(own)}; {day_share(own['day_average'])}. "
        f"Entries: {levels(own['levels'])}.",
        *pass_mark_line(own),
        f"- Overall recall beside it: {percent(overall)}; {day_share(overall['day_average'])}. "
        f"Entries: {levels(overall['levels'])}.",
        f"- From confirmed evidence: {percent(run['recall']['by_level']['confirmed'])}; from estimated evidence: "
        f"{percent(run['recall']['by_level']['estimated'])}.",
        reranking_line(run["reranking"]),
        f"- Not evaluable (unknown evidence, never a pass): {len(run['not_evaluable'])}"
        + (f" ({', '.join(run['not_evaluable'])})" if run["not_evaluable"] else "") + ".",
        f"- Judge's answer unreadable (not scored, never a pass): {len(run.get('judge_unreadable', []))}"
        + listed(run.get("judge_unreadable", [])) + ".",
        f"- Lost to the provider (left out of recall): {len(run['provider']['entries'])} required entries"
        + listed(run["provider"]["entries"]) + f"; nights the provider stopped: {len(run['provider']['nights'])}"
        + listed(run["provider"]["nights"]) + f"; research questions it failed: {len(run['provider']['questions'])}"
        + listed(run["provider"]["questions"]) + f"; checks it failed: {len(run['provider']['checks'])}"
        + listed(run["provider"]["checks"]) + ".",
        f"- Required facts covered (every evaluable required entry, credit per fact): {facts['covered']} of "
        f"{facts['of']} ({facts['missing']} missing; {facts['wrong']} stated wrongly, counted under factual "
        f"accuracy); confirmed {facts['by_level']['confirmed']['covered']} of {facts['by_level']['confirmed']['of']}, "
        f"estimated {facts['by_level']['estimated']['covered']} of {facts['by_level']['estimated']['of']}.",
        *told_lines(run, "covered"), *unread_lines(run),
        "- Why required entries and facts were missed or wrong: " + ", ".join(
            f"{CAUSE_LABELS.get(cause, cause)} {run['causes'][cause]}" for cause in CAUSES) + "."]
    lines += [f"  - {step}: {count}" for step, count in run["cause_steps"].items()]
    lines += [f"  - {each['day']} {each['entry']}" + (f" fact {each['fact'] + 1}" if each["fact"] is not None else "")
              + (" (wrong" + ("; source error" if each["source_error"] else "") + ")" if each["verdict"] == "wrong"
                 else "") + f": {each['cause']}, {each['step']}: {each['detail']}" for each in run["missed"]]
    if statements := run.get("statements"):
        lines.append(f"- Statements whose figures or dates research's own check did not find in their sources: "
                     f"{statements['sent_back']} sent back once to be corrected, {statements['left_out']} left out.")
    lines.append(f"- Lost unchecked: {run['causes']['unchecked']}" + listed(unchecked_counts(
        [each["step"] for each in run["missed"] if each["cause"] == "unchecked"])) + ". Their items were written, "
        "then dropped by the night's sentence check without being checked (checking's money ran out, the checking "
        "model's answer could not be read, or a call failed): this is not the writer's fault, and they are not "
        "counted as generation failures.")
    return lines


def told_lines(run, verdict):
    """Each fact with this verdict and the briefing's words behind it. (Older scores did not keep them.)"""
    return [f"  - {fact_named(each)}: {verdict}, " + (words(each["excerpts"]) or (
                "and no words that state it were found in an item the judge named"))
            for each in run.get("facts_told", []) if each["verdict"] == verdict]


def unread_lines(run):
    """Each fact whose verdict could not be read, with why; the credits that failed only on their words counted."""
    if "facts_unreadable" not in run:  # older scores
        return []
    found = run["facts_unreadable"]
    return [f"- Required facts without a verdict that could be read: {sum(each['facts'] for each in found)}, of them "
            f"credits that failed only on the words given for them: {sum(each['excerpts_failed'] for each in found)}."
            ] + [f"  - {fact_named(each)}: {one_line(each['why'])}" for each in found]


def fact_named(each):
    named = f"{each['day']} {each['entry']}"
    return f"{named}, all {each['facts']} facts" if each["fact"] is None else (
        f"{named} fact {each['fact']} ({one_line(each['text'])})")


def words(excerpts):
    """"in the words "..."", or nothing when there are none."""
    return "in the words " + ", ".join(f'"{one_line(each)}"' for each in excerpts) if excerpts else ""


def one_line(text):
    return " ".join(str(text).split())


def pass_mark_line(own):
    """Whether the archive run told enough of the required stories the archive held; the other run has no mark."""
    if own["group"] != "archive":
        return []
    told, of = held_to_the_mark(own)
    met = f"{'met' if told / of >= PASS_MARK else 'NOT met'} ({told} of {of})" if of else "not available"
    return [f"- Pass mark (set on {PASS_MARK_SET}, before any paid pass): at least {PASS_MARK:.0%} of these, with any "
            f"lost or unreadable counted as missed: {met}."]


def reranking_line(found):
    """How many of the run's searches failed reranking: their results kept the fused order, so the recall above is
    weaker than a ranked search would give, through no fault of the briefing."""
    if not found.get("scored_runs", 1):  # the pass stopped before any run of this kind (older scores lack the count)
        return "- Reranking (Cohere): no run scored."
    if not found["recorded"]:
        return "- Reranking (Cohere): not watched (only a paid pass watches reranking)."
    if not found["failed"]:
        return f"- Reranking (Cohere): none of {found['searches']} searches failed."
    return (f"- Reranking (Cohere): {found['failed']} of {found['searches']} searches failed and kept the fused order, "
            "so the figures above rest on unranked results there" + listed(found["days"]) + ".")


def accuracy_lines(run):
    """Pass and fail: what the briefing stated wrongly, whatever its source said."""
    wrong = run["wrong_answers"]
    lines = ["", "### Factual accuracy", "",
             f"- Factual errors (facts stated wrongly): {len(wrong['wrong_facts'])}" + listed(
                 [each + (" (source error)" if each in wrong["source_errors"] else "")
                  for each in wrong["wrong_facts"]])
             + f"; source errors among them (the briefing repeated a source that was wrong): "
             f"{len(wrong['source_errors'])}; facts the judge's answer could not be read for, so any error there is "
             f"not counted: {run['facts'].get('unreadable', 0)}.",
             *told_lines(run, "wrong"),
             f"- Corrections and source errors graded fail: {len(wrong['outcomes_failed'])}"
             + listed(wrong["outcomes_failed"]) + "; the judge's answer unreadable: "
             + f"{sum(each['grade'] == 'unreadable' for each in run['outcomes'])}."]
    lines += [outcome_line(each) for each in run["outcomes"] if each["grade"] != "leak"]
    return lines


def fidelity_lines(run):
    """Whether each item matches the evidence it was given, apart from pass and fail."""
    fidelity = run["fidelity"]
    return ["", "### Evidence fidelity (apart from pass and fail)", "",
            f"- Items checked against their own claims, figures and quotes: {fidelity['items']}; unsupported "
            f"statements {fidelity['unsupported']}, figures unlike the item's own {fidelity['wrong_figures']}, wrong "
            f"facts not stated as the item's source did {len(fidelity['facts_unlike_source'])}"
            + listed(fidelity["facts_unlike_source"]) + (
                f"; wrong facts the judge did not compare with their source {len(unknown)}{listed(unknown)}"
                if (unknown := fidelity.get("facts_source_unknown")) else "") + "."] + (
        ["- What could not be read of the judge's checks, so any error there is not counted: "
         + "; ".join(run["items_unreadable"]) + "."] if run.get("items_unreadable") else []) + quiet_lines(run)


def quiet_lines(run):
    """The unsupported statements of quiet days, which no score counts. (Older scores did not keep them.)"""
    if not (quiet := run.get("quiet_statements")):
        return []
    lines = [f"- Unsupported statements on days without news (listed for a person to read, not counted in the score): "
             f"{len(quiet['unsupported'])}."]
    lines += [f"  - {each['day']}: {one_line(each['statement'])}" for each in quiet["unsupported"]]
    if quiet["unreadable"]:
        lines.append("  - The judge's check of these days could not be read, so any such statement there is not "
                     "listed: " + "; ".join(map(one_line, quiet["unreadable"])) + ".")
    return lines


def leakage_lines(run, production):
    """What a model was given that the day could not have had, or that the run's sources do not hold."""
    leaks, outside = run["leaks"], run["outside_sources"]
    lines = ["", "### Leakage", "",
             f"- Corrections graded leak: {len(leaks['outcomes_leaked'])}" + listed(leaks["outcomes_leaked"]) + "."]
    lines += [outcome_line(each) for each in run["outcomes"] if each["grade"] == "leak"]
    lines += [f"- Findings in model inputs: {len(leaks['inputs'])}"
              + listed([f"{leak['day']} {leak['call']}: {leak['what']} {leak['item']}" for leak in leaks["inputs"]])
              + f"; unrecorded inputs: {len(leaks['unrecorded'])}" + listed(leaks["unrecorded"]) + ".",
              f"- Inputs from outside the run's sources: {len(outside['inputs'])}" + listed(
                  [f"{each['day']} {each['call']}: {each['item']} ({each['publisher']})" for each in outside["inputs"]])
              + f"; unrecorded: {len(outside['unrecorded'])}" + listed(outside["unrecorded"]) + "."]
    if outside["valid"] is False and production:
        lines.append(f"- These figures are NOT valid for the production group: its research read publishers the "
                     f"nightly run does not collect ({', '.join(outside['days'])}).")
    elif outside["valid"] is None and production:
        lines.append("- These figures cannot be shown valid for the production group: some research left no "
                     "record to check.")
    return lines


def other_lines(run):
    lines = ["", "### Quiet days, repeats and cost", "",
             f"- Items: {run['items']['items']}; repeats {run['items']['repeats']}.",
             "- Quiet days: " + ("; ".join(
                 f"{each['day']} {each['test']} {QUIET[each['passed']]} ({each['why']})"
                 for each in run["quiet"]) or "none") + "."]
    cost = run["cost"]
    if cost["average"] is None:
        lines.append("- Cost: no night of this run ran.")
    else:
        lines.append(f"- Cost: average ${cost['average']:.4f} a night over {len(cost['nights'])} nights; nights "
                     f"over $0.10: {len(cost['over_cap'])}" + listed(cost["over_cap"]) + ". " + ", ".join(
                         f"{each['day']} ${each['dollars']:.4f}" for each in cost["nights"]) + ".")
    if run["failed"]:
        lines.append("- Runs that failed a stage: " + "; ".join(run["failed"]) + ".")
    lines.append("- Nights:")
    lines += [f"  - {night_line(each)}" for each in run["nights"]]
    return lines


def night_line(night):
    """How one night ended, what it lost unchecked and why, and the problems it reported itself."""
    line = f"{night['day']}: {night['state']}"
    if night["unchecked"]:
        line += f"; items lost unchecked {len(night['unchecked'])}" + listed(unchecked_counts(
            [each["step"] for each in night["unchecked"]])) + ": " + "; ".join(
            each["detail"].rstrip(".") for each in night["unchecked"])
    if night["problems"]:
        line += "; problems: " + "; ".join(each.rstrip(".") for each in night["problems"])
    return line + "."


def unchecked_counts(steps):
    """Each unchecked step with its count ("money ran out 1"), in the order of UNCHECKED_STEPS."""
    found = Counter(steps)
    return [f"{step} {found[step]}" for step in UNCHECKED_STEPS if found[step]]


def outcome_line(outcome):
    behind = words(outcome.get("excerpts")) or (one_line(outcome["why"]) if outcome["judged"] == "unreadable" else "")
    return (f"  - {outcome['day']} {outcome['kind']} on {outcome['entry']}: {outcome['grade']} (the briefing matches "
            f"response {outcome['response']}, graded {outcome['judged']}"
            + ("; the later correction was in a model's input" if outcome["later_correction_in_input"] else "") + ")"
            + (f": {behind}" if behind else ""))


def day_share(found):
    if found["share"] is None:
        return "no day has an entry in this group"
    return f"average of the days: {found['share']:.1%} over {found['days']} day{'s' if found['days'] != 1 else ''}"


def listed(names):
    return f" ({', '.join(names)})" if names else ""
