"""Check the briefing's test days against the archive and record a version of them (read-only on the archive, free).

    python -m evals.briefing                        check both lists
    python -m evals.briefing --record "What changed"  record them as the next version, if they hold
    python -m evals.briefing --approve Karim        note who checked the current version
"""

import argparse
from contextlib import closing
from pathlib import Path
import sys

from evals.benchmarks.cases import ROOT, open_catalog

from .checks import check_days, check_split
from .reference import HERE, VERSIONS, approve, changed_files, current_version, read_days, record_version


def main(argv=None, folder=HERE):
    parser = argparse.ArgumentParser(prog="python -m evals.briefing", description=__doc__.split("\n")[0])
    parser.add_argument("--archive", type=Path, default=ROOT / "data/eia.sqlite3")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--record", metavar="NOTE", help="record the lists as the next version, if they hold")
    action.add_argument("--approve", metavar="NAME", help="note who checked the current version")
    args = parser.parse_args(argv)

    parts = read_days(folder)
    problems = check_split(**parts)
    with closing(open_catalog(args.archive)) as archive:
        for part, days in parts.items():
            problems += [f"{part} {problem}" for problem in check_days(days, archive)]
    if not args.record and (folder / VERSIONS).exists():
        problems += [f"{name} differs from version {current_version(folder)['version']}"
                     for name in changed_files(folder)]
    if problems:
        print("\n".join(problems))
        return 1
    for part, days in parts.items():
        print(f"{part}: {len(days)} days, {sum(len(day['items']) for day in days)} entries")
    if args.record:
        record_version(args.record, folder)
    if args.approve:
        approve(args.approve, folder)
    if (folder / VERSIONS).exists():
        version = current_version(folder)
        checked = f"checked by {version['checked_by']}" if version["checked_by"] else "not checked by anyone yet"
        print(f"version {version['version']}, {checked}, fingerprint {version['fingerprint']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
