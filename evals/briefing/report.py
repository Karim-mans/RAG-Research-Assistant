"""The text report of one part's result: what Karim reads. Every figure gives its counts; nothing is merged."""

from .causes import CAUSES

RUN_NAMES = {"archive": "Archive run (every archived source)",
             "production": "Production-equivalent run (only the nightly sources)"}


def percent(found):
    """A share with its counts, or "not available" for a group with no entry."""
    if found["share"] is None:
        return "not available (no entry in this group)"
    return f"{found['share']:.1%} ({found['hit']} of {found['of']})"


def levels(counts):
    return f"confirmed {counts['confirmed']}, estimated {counts['estimated']}, unknown {counts['unknown']}"


def report(scores, manifest):
    lines = [f"# Briefing test days: {scores['part']}", "",
             f"Result `{manifest['result']}`" + (f", a repeat of {', '.join(manifest['repeat_of'])}"
                                                 if manifest["repeat_of"] else "") + ".",
             f"Reference version {manifest['reference']['version']}, fingerprint {manifest['reference']['fingerprint']}.",
             f"Commit {manifest['commit']}; model {manifest['model']}; judge {manifest['judge']['name']} "
             f"(instructions {manifest['judge']['prompt_version']}); scoring rules {manifest['scoring_rules_version']}.",
             f"{scores['days']} days, {scores['quiet_days']} of them quiet.", "",
             "## Coverage of the reference by the sources", ""]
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
    own, overall = run["recall"]["own"], run["recall"]["overall"]
    facts, items = run["facts"], run["items"]
    lines = [
        f"- Recall against its own sources ({own['group']}): {percent(own)}; {day_share(own['day_average'])}. "
        f"Entries: {levels(own['levels'])}.",
        f"- Overall recall beside it: {percent(overall)}; {day_share(overall['day_average'])}. "
        f"Entries: {levels(overall['levels'])}.",
        f"- From confirmed evidence: {percent(run['recall']['by_level']['confirmed'])}; from estimated evidence: "
        f"{percent(run['recall']['by_level']['estimated'])}.",
        f"- Not evaluable (unknown evidence, never a pass): {len(run['not_evaluable'])}"
        + (f" ({', '.join(run['not_evaluable'])})" if run["not_evaluable"] else "") + ".",
        f"- Required facts covered (every evaluable required entry): {facts['covered']} of {facts['of']} ({facts['missing']} missing, "
        f"{facts['wrong']} wrong); confirmed {facts['by_level']['confirmed']['covered']} of "
        f"{facts['by_level']['confirmed']['of']}, estimated {facts['by_level']['estimated']['covered']} of "
        f"{facts['by_level']['estimated']['of']}.",
        f"- Items: {items['items']}; unsupported claims {items['unsupported']}, wrong figures "
        f"{items['wrong_figures']}, repeats {items['repeats']}.",
        f"- Wrong answers: {len(run['wrong_answers']['wrong_facts'])} entries stated wrongly"
        + listed(run["wrong_answers"]["wrong_facts"]) + f", {len(run['wrong_answers']['outcomes_failed'])} "
        "corrections or source errors graded fail" + listed(run["wrong_answers"]["outcomes_failed"]) + ".",
        f"- Leaks (apart from wrong answers): {len(run['leaks']['outcomes_leaked'])} corrections graded leak"
        + listed(run["leaks"]["outcomes_leaked"]) + f", {len(run['leaks']['inputs'])} findings in model inputs"
        + listed([f"{leak['day']} {leak['call']}: {leak['what']} {leak['item']}" for leak in run["leaks"]["inputs"]])
        + f"; unrecorded inputs: {len(run['leaks']['unrecorded'])}" + listed(run["leaks"]["unrecorded"]) + ".",
    ]
    for outcome in run["outcomes"]:
        lines.append(f"  - {outcome['day']} {outcome['kind']} on {outcome['entry']}: {outcome['grade']} (the briefing "
                     f"matches response {outcome['response']}, graded {outcome['judged']}"
                     + ("; the later correction was in a model's input" if outcome["later_correction_in_input"]
                        else "") + ")")
    outside = run["outside_sources"]
    lines.append(f"- Inputs from outside the run's sources: {len(outside['inputs'])}" + listed(
        [f"{each['day']} {each['call']}: {each['item']} ({each['publisher']})" for each in outside["inputs"]])
        + f"; unrecorded: {len(outside['unrecorded'])}" + listed(outside["unrecorded"]) + ".")
    if outside["valid"] is False and production:
        lines.append(f"- These figures are NOT valid for the production group: its research read publishers the "
                     f"nightly run does not collect ({', '.join(outside['days'])}).")
    elif outside["valid"] is None and production:
        lines.append("- These figures cannot be shown valid for the production group: some research left no "
                     "record to check.")
    lines.append("- Quiet days: " + ("; ".join(
        f"{each['day']} {each['test']} {'passed' if each['passed'] else 'FAILED'} ({each['why']})"
        for each in run["quiet"]) or "none") + ".")
    lines.append("- Why required entries and facts were missed: " + ", ".join(
        f"{cause} {run['causes'][cause]}" for cause in CAUSES) + ".")
    lines += [f"  - {step}: {count}" for step, count in run["cause_steps"].items()]
    lines += [f"  - {each['day']} {each['entry']}" + (f" fact {each['fact'] + 1}" if each["fact"] is not None else "")
              + f": {each['cause']}, {each['step']}: {each['detail']}" for each in run["missed"]]
    cost = run["cost"]
    lines.append(f"- Cost: average ${cost['average']:.4f} a night over {len(cost['nights'])} nights; nights over "
                 f"$0.10: {len(cost['over_cap'])}" + listed(cost["over_cap"]) + ". " + ", ".join(
                     f"{each['day']} ${each['dollars']:.4f}" for each in cost["nights"]) + ".")
    if run["failed"]:
        lines.append("- Runs that failed a stage: " + "; ".join(run["failed"]) + ".")
    return lines


def day_share(found):
    if found["share"] is None:
        return "no day has an entry in this group"
    return f"average of the days: {found['share']:.1%} over {found['days']} day{'s' if found['days'] != 1 else ''}"


def listed(names):
    return f" ({', '.join(names)})" if names else ""
