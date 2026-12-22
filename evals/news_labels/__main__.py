"""Draw the sample of news items to label by hand, or compare a filled sheet with the rules' labels. Free and offline.

    python -m evals.news_labels sample --archive ARCHIVE [--archive ANOTHER] --out FOLDER [--exclude EARLIER_FOLDER]
    python -m evals.news_labels sample --recheck --archive ARCHIVE --out FOLDER --exclude EARLIER_FOLDER
    python -m evals.news_labels compare FOLDER FILLED_SHEET

Archives are opened read-only. `sample` writes sheet.json and sheet.csv to fill in, and the rules' labels in a file of
their own. `compare` exits with status 0 only when the rules pass.
"""

import argparse
import json
from pathlib import Path
import sys

from scripts.sources.news_labels import labels

from .compare import compare, report, shortage
from .sample import RECHECK_RULE, draw, draw_recheck, real_documents
from .sheet import SheetError, build, fingerprint, read_filled, write_csv, write_json

SHEET, PRIVATE, LABELS, RESULT = "sheet.json", "do-not-open-before-labelling.json", "labels.json", "comparison.json"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sample(args):
    if args.out.exists() and any(args.out.iterdir()):
        sys.exit(f"{args.out} is not empty. A sample is never written over: choose another folder.")
    if missing := [str(path) for path in args.archive if not path.is_file()]:
        sys.exit(f"No such archive: {', '.join(missing)}")
    if args.recheck and not args.exclude:
        sys.exit("A recheck follows a first check: name its folder with --exclude, so that none of its items is drawn again.")
    earlier = [read(folder / PRIVATE) for folder in args.exclude]
    # An earlier sample's own exclusions stay out too, so that naming the last one is enough.
    excluded = {key for each in earlier for key in each["excluded"]} | {
        item["key"] for each in earlier for item in each["items"]}
    attempt = 1 + max((each["attempt"] for each in earlier), default=0)
    found = real_documents(args.archive)
    check = "recheck" if args.recheck else "full"
    chosen, counts = draw_recheck(found, excluded, attempt) if args.recheck else draw(found, excluded, attempt)
    too_small = [group for group in counts if group["chosen"] < group["needed"]]
    sheet = build(chosen)
    args.out.mkdir(parents=True, exist_ok=True)
    write_json(args.out / SHEET, sheet)
    write_csv(args.out / "sheet.csv", sheet)
    write_json(args.out / PRIVATE, {
        "note": "Do not open before the sheet is filled in: this file holds the labels the rules gave.",
        "sample": sheet["sample"], "archives": [str(path) for path in args.archive],
        "check": check, **({"rule": RECHECK_RULE} if args.recheck else {}),
        "attempt": attempt, "excluded": sorted(excluded), "too_small": too_small, "groups": counts,
        "items": [{"number": number, **item} for number, item in enumerate(chosen, 1)]})
    print(f"Wrote {len(chosen)} items to {args.out}. Fill in {SHEET} or sheet.csv, and leave {PRIVATE} closed until then.")
    if too_small:
        print("Too few real documents of these groups:", *map(shortage, too_small), sep="\n")
    return 0


def compare_with(args):
    sheet, private = read(args.folder / SHEET), read(args.folder / PRIVATE)
    if not sheet["sample"] == private["sample"] == fingerprint(sheet["items"]):
        sys.exit(f"The files in {args.folder} are not of one sample, or were changed.")
    own = private["items"]
    if any(labels(item["source_id"], item["title"], item["extract"]) != {"topics": item["topics"], "region": item["region"]}
           for item in own):
        sys.exit("The rules have changed since this sample was drawn, so its labels are not theirs any more. Draw a fresh "
                 "one with --exclude.")
    try:
        theirs = {"sample": sheet["sample"], "items": read_filled(args.filled, sheet)}
    except SheetError as error:
        sys.exit(str(error))
    # Saved before anything is compared, and once: labels changed after seeing the result would check nothing.
    saved = args.folder / LABELS
    if saved.exists() and read(saved) != theirs:
        sys.exit(f"Other labels for this sample are already saved in {saved}. They cannot be changed after the comparison.")
    write_json(saved, theirs)
    # A sample drawn before there were rechecks says nothing of its check: it was a full one.
    result = compare(own, theirs["items"], private["too_small"], private.get("check", "full"))
    write_json(args.folder / RESULT, result)
    print(report(result, len(own)))
    return 0 if result["verdict"].startswith("passed") else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m evals.news_labels", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)
    drawing = commands.add_parser("sample", help="draw the items and write the sheet")
    drawing.add_argument("--archive", type=Path, action="append", required=True)
    drawing.add_argument("--out", type=Path, required=True)
    drawing.add_argument("--exclude", type=Path, action="append", default=[], help="the folder of an earlier sample")
    drawing.add_argument("--recheck", action="store_true",
                         help=f"draw the recheck of electricity and renewables instead of the full sample: {RECHECK_RULE}")
    drawing.set_defaults(command=sample)
    comparing = commands.add_parser("compare", help="save a filled sheet and compare it")
    comparing.add_argument("folder", type=Path)
    comparing.add_argument("filled", type=Path)
    comparing.set_defaults(command=compare_with)
    args = parser.parse_args(argv)
    return args.command(args)


if __name__ == "__main__":
    sys.exit(main())
