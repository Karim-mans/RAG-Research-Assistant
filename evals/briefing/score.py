"""Score the briefing on its test days.

    python -m evals.briefing.score --demo --out FOLDER
        the free demo: invented days, fake models and a fake judge
    python -m evals.briefing.score PART
        what a paid pass of development, held_out or older could spend at most; nothing is called
    python -m evals.briefing.score PART --judge-model MODEL --most USD --yes [--archive PATH] [--out FOLDER]
        the paid pass (evals/briefing/paid.py)
    ... --from RESULT
        the same, taking the nights an earlier result folder already paid for

The demo builds an invented archive, passages and three invented days (a crowded news day with a later correction, a
restraint day and an empty day) in a new folder under FOLDER, scores them as the paid test will be scored, saves the
result beside it and prints the report. It makes no paid call and touches nothing in data/.

A paid pass runs every day of the part twice with the night's real models, each run metered against its own $0.10
night, and grades it with a real judge: MODEL, which has no default (it is Karim's choice). `--most` is the pass's one
maximum: the judge keeps the most it could spend, and the nights get what their real spend leaves, so no night starts
that could take the pass past it; the pass then stops and saves what it scored. Without `--yes`, `--judge-model` and
`--most` it prints the most the pass could spend (the nights', the judge's at its most calls with `--judge-model`, and
their total) and stops before anything is called. A lower `--most` is allowed down to one night and the judge's most;
the pass then stops before any night that could take it past the cap. One pass runs at a time: it holds the archive's
writer lock, and is refused if another run holds it. The part's refusals (an unchecked list,
held-out and older days before the design is frozen or before a complete development pass has run on the same code, another model than model.json names) stop it first. A paid pass
waits for Karim's yes, after his review of the scoring rules, the judge's instructions, the approval gates and the
cost. Results go to data/briefing-eval/ unless --out names another folder.

`--from RESULT` finishes a pass that stopped, or grades one again: every night saved whole in the result folder RESULT
is copied and graded again without being paid for, and only the others are made (run.saved_nights says which nights are
taken, and refuses to add nights to them once the briefing's code or the nightly sources have changed). The judge's
answers that could be read are kept too, and it is asked only for the others (kept.py). The most it could spend counts
only the nights still to be made and the judge, at every call. The new result says where its nights came from.

The held-out days are the final test, which counts once (final_test.py): a pass that was begun is completed with
`--from`, and a new one would be a repeat, which is never recorded for publishing. The dry run says which it would be.

`--archive PATH` makes the pass read a folder of its own instead of data/: the archive at PATH and the passage corpora,
keyword indexes and Chroma beside it, and save its results in briefing-eval/ beside it unless --out names another
folder; the dry run checks the folder too. It is refused, before anything is called, if anything it would write lies
under data/ (paid.separate_folder), or if the folder's pieces do not belong to its archive (paid.matching_folder).
"""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

from scripts.daily.checkout import Busy
from scripts.daily.spend import parse_cap, price
from scripts.ingestion.storage import ROOT
from scripts.retrieval.keyword import ARCHIVE

from .final_test import FinalTests
from .reference import HERE, PARTS, ReferenceChanged, Refused
from .run import Repo, score_part, some, tested_code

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
    parser.add_argument("--archive", type=Path, help="read this archive and the indexes beside it instead of data/")
    parser.add_argument("--from", dest="earlier", type=Path, metavar="RESULT",
                        help="take the nights already paid for in this result folder, and make only the others")
    args = parser.parse_args(argv)
    if args.demo:
        if args.out is None:
            parser.error("--demo needs --out FOLDER")
        return demo(args.out)
    if args.part is None:
        parser.error("name a part, or pass --demo")
    return paid_pass(args)


def paid_pass(args):
    from . import paid

    repo = Repo(ROOT)
    if args.judge_model:
        try:
            price(args.judge_model, 1)
        except ValueError as error:
            print(f"Not run: {error} Nothing was called.")
            return 2
    out = args.out or (args.archive.parent / "briefing-eval" if args.archive else RESULTS)
    try:
        if args.archive:
            paid.separate_folder(args.archive, out)
            counted = paid.matching_folder(args.archive)
            print(f"Archive: {args.archive} (its own corpus, keyword indexes and Chroma: "
                  f"{counted['full']['passages']:,} full and {counted['public']['passages']:,} public passages)")
        most = paid.most_it_could_spend(args.part, judge_model=args.judge_model, folder=LISTS, repo=repo,
                                        earlier=args.earlier)
        if args.part != "development" and args.judge_model:
            rests_on = tested_code(out, repo, model_name=paid.ANSWER_MODEL, judge_name=args.judge_model)
            print(f"It runs on the code of {rests_on['result']}, at commit {rests_on['commit'][:12]}.")
        if args.part == "held_out":
            print(counting(FinalTests(repo, out), most["saved"]))
    except (Refused, ReferenceChanged) as refused:
        print(f"{args.part}: refused: {refused}. Nothing was called.")
        return 2
    for line in spend_lines(args.part, most, args.judge_model):
        print(line)
    if changed := repo.changes_since("HEAD"):
        print(f"  Not committed: {some(changed)}. The final test cannot rest on a pass of code that was not committed.")
    missing = [flag for flag, given in (("--judge-model MODEL", args.judge_model), ("--most USD", args.most),
                                        ("--yes", args.yes)) if not given]
    if missing:
        print(f"Not run: it needs {', '.join(missing)}. Nothing was called.")
        return 2
    if args.most < most['lowest'] - paid.MARGIN:
        print(f"Not run: --most ${args.most} is below {lowest_is(most)} (${most['lowest']:.2f}). Nothing was called.")
        return 2
    if args.most < most["total"] - paid.MARGIN:
        print(f"--most ${args.most} is below the most the pass could spend (${most['total']:.2f}): it stops before any "
              "night that could take it past the cap.")
    try:
        result = paid.score_paid(args.part, judge_model=args.judge_model, most=args.most, out=out, repo=repo,
                                 folder=LISTS, archive=args.archive or ARCHIVE, separate=bool(args.archive),
                                 earlier=args.earlier)
    except Busy as busy:
        print(f"Not run: {busy} Nothing was called.")
        return 2
    except Refused as refused:
        print(f"Not run: {str(refused).rstrip('.')}. Nothing was called.")
        return 2
    print(f"Result: {result}")
    print((result / "report.md").read_text())
    return 0


def counting(finals, saved):
    """Whether a held-out pass started now would count as the final test."""
    if repeats := finals.repeated_by(saved.results if saved else ()):
        return (f"It would NOT count: the final test counts once, and this would repeat {', '.join(repeats)}. To complete "
                "the one that counts, give its result folder to --from.")
    return f"It completes the final test begun in {saved.results[0]}, and counts." if saved else (
        "It is the final test, which counts once: if it stops partway, complete it with --from, never with a new pass.")


def lowest_is(most):
    """What the smallest `--most` pays for."""
    return "one night and the judge's most" if most["to_make"] else "the judge's most"


def spend_lines(part, most, judge_model):
    """The dry run's figures (paid.most_it_could_spend), as printed."""
    from scripts.briefing.money import CAP as cap

    from . import paid

    lines = [f"A paid {part} pass: {most['runs']} runs.",
             f"  Nights: at most ${most['nights']:.2f} ({most['to_make']} nights at ${cap:.2f}; a quiet day's night "
             f"counts at its whole ${cap:.2f} too, since a restraint day's picking may still pick and an empty day's "
             f"list is known only once replayed)."]
    if saved := most["saved"]:
        lines.append(f"  {len(saved.runs)} nights are taken from {saved.folder.name}, already paid for, and graded "
                     "again; the judge is asked only for what it has not answered readably, though its most counts "
                     "every call.")
    if judge_model is None:
        return lines + [f"  Judge: at most {most['judge_calls']} calls; the judge's most needs --judge-model."]
    return lines + [
        f"  Judge ({judge_model}): at most ${most['judge']:.2f} ({most['judge_calls']} calls at most, if every run "
        f"leaves finished items, each at most ${most['judge_call_most']:.4f}: {paid.JUDGE_MAX_REQUEST_BYTES:,} request "
        f"bytes and {paid.JUDGE_MAX_OUTPUT_TOKENS:,} output tokens).",
        f"  At most ${most['total']:.2f} in all.",
        f"  A lower --most is allowed, down to ${most['lowest']:.2f} ({lowest_is(most)}): the pass then stops before any "
        "night that could take it past the cap."]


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
