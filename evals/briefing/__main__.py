"""Check the briefing's test days against the archive and record a version of them (read-only on the archive, free).

    python -m evals.briefing                          check the development days, and that no list changed
    python -m evals.briefing --record "What changed"  check every list and record them as the next version, if they hold
    python -m evals.briefing --approve development Karim  note who checked one list of the current version
"""

import argparse
from contextlib import closing
from pathlib import Path
import sys

from evals.benchmarks.cases import ROOT, open_catalog
from scripts.daily.run import DAILY_SOURCES, PAUSED_SOURCES
from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL

from .checks import check_days, check_model, check_split
from .coverage import coverage_groups
from .reference import (
    HERE, PARTS, approve, changed_files, current_version, load_development, read_days, read_model,
    record_version)

NIGHTLY = set(DAILY_SOURCES) - set(PAUSED_SOURCES)
# The older days come before the answer model's knowledge cutoff, so they are reported apart and never in the main score.
OLDER_WARNING = " (reported apart: the model may know these days' news)"


def main(argv=None, folder=HERE):
    parser = argparse.ArgumentParser(prog="python -m evals.briefing", description=__doc__.split("\n")[0])
    parser.add_argument("--archive", type=Path, default=ROOT / "data/eia.sqlite3")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--record", metavar="NOTE", help="record the lists as the next version, if they hold")
    action.add_argument("--approve", nargs=2, metavar=("LIST", "NAME"),
                        help="note who checked one list (development, held_out or older) of the current version")
    args = parser.parse_args(argv)
    if args.record is not None and not args.record.strip():
        parser.error("--record needs a note")
    if args.approve and (args.approve[0] not in PARTS or not args.approve[1].strip()):
        parser.error(f"--approve takes {' or '.join(PARTS)}, then a name")

    if args.record:
        parts = read_days(folder)
        problems = check_split(**parts) or [*check_model(read_model(folder), ANSWER_MODEL, parts["held_out"]),
                                            *_archive_problems(parts, args.archive)]
    else:
        # The held-out days are only hashed here, so everyday work never reads them.
        number = current_version(folder)["version"]
        problems = [f"{name} differs from version {number}" for name in changed_files(folder)]
        if not problems:
            parts = {"development": load_development(folder)[0]}
            problems = [*check_model(read_model(folder), ANSWER_MODEL, []), *_archive_problems(parts, args.archive)]
    if problems:
        print("\n".join(problems))
        return 1
    if args.record:
        record_version(args.record, folder)
    if args.approve:
        approve(*args.approve, folder)
    for part, days in parts.items():
        overall, archive, production = (len(group) for group in coverage_groups(days, NIGHTLY).values())
        print(f"{part}: {overall} required entries, {archive} held by the archive, "
              f"{production} from sources collected nightly" + (OLDER_WARNING if part == "older" else ""))
    model = read_model(folder)
    print(f"answer model: {model['model']}, knowledge cutoff {model['knowledge_cutoff']}")
    version = current_version(folder)
    checked = ", ".join(f"{part} " + (f"checked by {check['by']}" if check else "not checked by anyone yet")
                        for part, check in version["checked"].items())
    print(f"The lists hold: version {version['version']}, {checked}, fingerprint {version['fingerprint']}")
    return 0


def _archive_problems(parts, path):
    with closing(open_catalog(path)) as archive:
        return [f"{part} {problem}" for part, days in parts.items() for problem in check_days(days, archive)]


if __name__ == "__main__":
    sys.exit(main())
