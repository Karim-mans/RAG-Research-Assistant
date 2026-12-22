"""Score the briefing on its test days.

    python -m evals.briefing.score --demo --out FOLDER
        the free demo: invented days, fake models and a fake judge
    python -m evals.briefing.score PART
        what a paid pass of development, held_out or older could spend at most; nothing is called
    python -m evals.briefing.score PART --judge-model MODEL --most USD --yes [--out FOLDER]
        the paid pass (evals/briefing/paid.py)

The demo builds an invented archive, passages and three invented days (a crowded news day with a later correction, a
restraint day and an empty day) in a new folder under FOLDER, scores them as the paid test will be scored, saves the
result beside it and prints the report. It makes no paid call and touches nothing in data/.

A paid pass runs every day of the part twice with the night's real models, each run metered against its own $0.10
night, and grades it with a real judge: MODEL, which has no default (it is Karim's choice), metered against its own
cap. `--most` is the pass's hard cap: no night starts that could take the pass past it, the judge's remaining
reservation included, and the pass then stops and saves what it scored. Without `--yes`, `--judge-model` and `--most`
it prints the most the pass could spend and stops before anything is called. The part's refusals (an unchecked list,
held-out and older days before the design is frozen, another model than model.json names) stop it first. A paid pass
waits for Karim's yes, after his review of the scoring rules, the judge's instructions, the approval gates and the
cost. Results go to data/briefing-eval/ unless --out names another folder.
"""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

from scripts.daily.spend import parse_cap, price
from scripts.ingestion.storage import ROOT

from .reference import HERE, PARTS, ReferenceChanged
from .run import Refused, Repo, score_part

LISTS = HERE  # the test lists and their records
RESULTS = ROOT / "data" / "briefing-eval"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m evals.briefing.score", description=__doc__.split("\n")[0])
    parser.add_argument("part", nargs="?", choices=sorted(PARTS))
    parser.add_argument("--demo", action="store_true", help="score invented days with fake models and a fake judge")
    parser.add_argument("--out", type=Path, help="where the demo, or a paid pass, saves its result")
    parser.add_argument("--judge-model", help="the judge's model for a paid pass (no default)")
    parser.add_argument("--most", type=parse_cap, help="the paid pass's hard cap in dollars, the judge included")
    parser.add_argument("--yes", action="store_true", help="run the paid pass (it waits for Karim's yes)")
    args = parser.parse_args(argv)
    if args.demo:
        if args.out is None:
            parser.error("--demo needs --out FOLDER")
        return demo(args.out)
    if args.part is None:
        parser.error("name a part, or pass --demo")
    return paid_pass(args)


def paid_pass(args):
    from scripts.briefing.money import CAP

    from . import paid

    repo = Repo(ROOT)
    try:
        runs, most = paid.most_it_could_spend(args.part, folder=LISTS, repo=repo)
    except (Refused, ReferenceChanged) as refused:
        print(f"{args.part}: refused: {refused}. Nothing was called.")
        return 2
    print(f"A paid {args.part} pass: {runs} runs, at most ${most:.2f} ({runs} nights at ${CAP:.2f} and the judge's "
          f"${paid.JUDGE_CAP:.2f} cap).")
    missing = [flag for flag, given in (("--judge-model MODEL", args.judge_model), ("--most USD", args.most),
                                        ("--yes", args.yes)) if not given]
    if missing:
        print(f"Not run: it needs {', '.join(missing)}. Nothing was called.")
        return 2
    try:
        price(args.judge_model, 1)
    except ValueError as error:
        print(f"Not run: {error} Nothing was called.")
        return 2
    if args.most < CAP + paid.JUDGE_CAP:
        print(f"Not run: --most ${args.most} is below one night (${CAP:.2f}) and the judge's cap "
              f"(${paid.JUDGE_CAP:.2f}), so no night could start. Nothing was called.")
        return 2
    result = paid.score_paid(args.part, judge_model=args.judge_model, most=args.most, out=args.out or RESULTS,
                             repo=repo, folder=LISTS)
    print(f"Result: {result}")
    print((result / "report.md").read_text())
    return 0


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
