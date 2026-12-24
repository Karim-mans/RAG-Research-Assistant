"""Record that the final test was run, so publishing the briefing can be switched on (scripts/deploy/briefing_ready.py).

    python -m evals.briefing.publishing_record RESULT

RESULT is the result folder of a complete held-out pass (evals/briefing/score.py). It writes
scripts/deploy/briefing_test.json, to be committed: which pass it was, the commit it scored and how many of its required
stories the nightly sources held. Totals only: nothing of the held-out days is read or written. A pass of another part,
one that stopped, or one of code that was not committed is refused. Free, and it calls nothing.
"""

import argparse
import json
from pathlib import Path
import sys

from scripts.deploy.briefing_ready import FORMAT, TEST

from .run import Refused, read_json


def record_of(folder):
    """The record of a complete held-out pass, from its result folder."""
    folder = Path(folder)
    manifest, scores = read_json(folder / "result.json"), read_json(folder / "scores.json")
    if not manifest or not scores:
        raise Refused(f"{folder} holds no result that can be read")
    if manifest["part"] != "held_out":
        raise Refused(f"{folder.name} scored the {manifest['part']} days, not the held-out ones")
    if manifest["state"] != "complete" or manifest["runs"]["scored"] != manifest["runs"]["planned"]:
        raise Refused(f"{folder.name} is not a complete pass: {manifest['runs']['scored']} of "
                      f"{manifest['runs']['planned']} runs were scored")
    if changed := manifest["uncommitted_design_changes"]:
        raise Refused(f"{folder.name} scored code that was not committed: {', '.join(changed)}")
    coverage = scores["nightly_source_coverage"]
    return {"format": FORMAT, "result": manifest["result"], "made_at": manifest["made_at"],
            "commit": manifest["commit"], "model": manifest["model"], "reference": manifest["reference"]["fingerprint"],
            "scoring_rules": manifest["scoring_rules_version"], "nightly_sources": manifest["production_sources"],
            "coverage": {"held": coverage["held"], "of": coverage["of"]}}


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
    print(f"Recorded {record['result']} in {path}: the nightly sources held {held} of {of} required stories. Commit it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
