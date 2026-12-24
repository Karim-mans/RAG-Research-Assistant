"""Record that the final test was run, so publishing the briefing can be switched on (scripts/deploy/briefing_ready.py).

    python -m evals.briefing.publishing_record RESULT

RESULT is the result folder of a complete held-out pass (evals/briefing/score.py). It writes
scripts/deploy/briefing_test.json, to be committed: which pass it was, the commit it scored, how many of its required
stories the nightly sources held, and how many of those the archive held the briefing told, beside the pass mark and
the day it was set, the judge's model, and how the pass was completed if it was (--from). Stories lost to the provider, or whose judge's answer could not be read, count as not told
(scoring.held_to_the_mark) and are counted apart too, as are those the scoring rules leave out. Totals only: nothing
of the held-out days is read or written. A pass of another part, one that stopped or scored nothing, one of code that
was not committed, one scored by other rules, judge's instructions or judge model than Karim approved, one that names no
development pass that ran on the same code (run.tested_code), or one that repeats an earlier final test
(final_test.py) is refused. A pass below the mark is recorded as it is: `briefings on` refuses it. Free, and it calls nothing.
"""

import argparse
import json
from pathlib import Path
import sys

from scripts.deploy.briefing_ready import COMPLETED, FORMAT, PASS_MARK, PASS_MARK_SET, TEST, unapproved

from .reference import Refused
from .run import read_json
from .scoring import held_to_the_mark


def record_of(folder):
    """The record of a complete held-out pass, from its result folder."""
    folder = Path(folder)
    manifest, scores = read_json(folder / "result.json"), read_json(folder / "scores.json")
    if not manifest or not scores:
        raise Refused(f"{folder} holds no result that can be read")
    if manifest["part"] != "held_out":
        raise Refused(f"{folder.name} scored the {manifest['part']} days, not the held-out ones")
    if manifest["state"] != "complete" or not 0 < manifest["runs"]["planned"] == manifest["runs"]["scored"]:
        raise Refused(f"{folder.name} is not a complete pass: {manifest['runs']['scored']} of "
                      f"{manifest['runs']['planned']} runs were scored")
    if changed := manifest["uncommitted_design_changes"]:
        raise Refused(f"{folder.name} scored code that was not committed: {', '.join(changed)}")
    rules, instructions = manifest["scoring_rules_version"], manifest["judge"]["prompt_version"]
    if other := unapproved(rules, instructions, judge := manifest["judge"]["name"]):
        raise Refused(f"{folder.name} was scored by {' and by '.join(other)}")
    if not (rests_on := manifest.get("development_pass")):
        raise Refused(f"{folder.name} does not name the development pass whose code it ran on")
    if repeats := manifest["repeat_of"]:
        raise Refused(f"{folder.name} repeats {', '.join(repeats)}, and only the first final test counts")
    completes = manifest["nights_from"] and {key: manifest["nights_from"][key] for key in ("results", "commits", *COMPLETED)}
    coverage, own = scores["nightly_source_coverage"], scores["runs"]["archive"]["recall"]["own"]
    told, of = held_to_the_mark(own)
    return {"format": FORMAT, "result": manifest["result"], "repeat_of": manifest["repeat_of"],
            "made_at": manifest["made_at"],
            "commit": manifest["commit"], "development_pass": rests_on, "model": manifest["model"], "reference": manifest["reference"]["fingerprint"],
            "scoring_rules": rules, "judge_instructions": instructions, "judge_model": judge, "nights_from": completes,
            "nightly_sources": manifest["production_sources"],
            "coverage": {"held": coverage["held"], "of": coverage["of"]},
            "required_stories": {"told": told, "of": of, "judge_unreadable": own["unreadable"],
                                 "lost_to_provider": own["lost_to_provider"],
                                 "not_evaluable": sum(own["levels"].values()) - of},
            "pass_mark": {"required_stories": PASS_MARK, "set_on": PASS_MARK_SET}}


def main(argv=None, *, path=TEST):
    parser = argparse.ArgumentParser(prog="python -m evals.briefing.publishing_record", description=__doc__.split("\n")[0])
    parser.add_argument("result", type=Path, help="the result folder of the complete held-out pass")
    try:
        record = record_of(parser.parse_args(argv).result)
    except Refused as refused:
        print(f"Not recorded: {refused}.")
        return 2
    path.write_text(json.dumps(record, indent=2) + "\n")
    held, of = record["coverage"].values()
    stories = record["required_stories"]
    print(f"Recorded {record['result']} in {path}: the briefing told {stories['told']} of the {stories['of']} required "
          f"stories the archive held (the pass mark is {PASS_MARK:.0%}). Among those not told are "
          f"{stories['judge_unreadable']} whose judge's answer could not be read and {stories['lost_to_provider']} lost "
          f"to the provider; the rules leave {stories['not_evaluable']} more out. The nightly sources held {held} of "
          f"{of}. Commit it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
