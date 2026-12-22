"""Score the briefing on its test days.

    python -m evals.briefing.score --demo --out FOLDER   the free demo: invented days, fake models and a fake judge
    python -m evals.briefing.score PART                  a paid run of development, held_out or older (not yet wired)

The demo builds an invented archive, passages and three invented days (a crowded news day with a later correction, a
restraint day and an empty day) in a new folder under FOLDER, scores them as the paid test will be scored, saves the
result beside it and prints the report. It makes no paid call and touches nothing in data/.

A paid run needs real briefing models and a real judge, which are not wired: it stops before anything is called. It
also waits for Karim's review of the scoring rules, the judge's instructions, the approval gates and the cost.
"""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

from scripts.ingestion.storage import ROOT

from .reference import PARTS
from .run import Refused, Repo, score_part

NOT_WIRED = ("A paid run is not wired: no real models or judge are connected to the scorer, and a paid run waits for "
             "Karim's review of the scoring rules, the judge's instructions (evals/briefing/judge.py), the approval "
             "gates and the estimated cost. Nothing was called. Try --demo.")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m evals.briefing.score", description=__doc__.split("\n")[0])
    parser.add_argument("part", nargs="?", choices=sorted(PARTS))
    parser.add_argument("--demo", action="store_true", help="score invented days with fake models and a fake judge")
    parser.add_argument("--out", type=Path, help="where the demo saves its world and result")
    args = parser.parse_args(argv)
    if not args.demo:
        print(NOT_WIRED)
        return 2
    if args.out is None:
        parser.error("--demo needs --out FOLDER")
    return demo(args.out)


def demo(out):
    from .demo import build_world

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    world = build_world(Path(out) / f"invented-world-{stamp}")
    common = {"folder": world["days"], "archive": world["archive"], "corpus": world["corpus"],
              "models_for": world["models_for"], "judge": world["judge"], "out": out, "repo": Repo(ROOT),
              "model_name": world["model_name"]}
    result = score_part("development", **common)
    print(f"Result: {result}")
    print("(Demo: the fake models are not metered, so each paid step counts at the most it may cost.)")
    print((result / "report.md").read_text())
    try:
        score_part("held_out", **common)
    except Refused as refused:
        print(f"held_out: refused, as it must be until the design is frozen: {refused}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
