"""Check the briefing's test days against the archive and record a version of them (read-only on the archive, free).

    python -m evals.briefing                          check the development days, and that neither list changed
    python -m evals.briefing --record "What changed"  check both lists and record them as the next version, if they hold
    python -m evals.briefing --approve Karim          note who checked the current version
"""

import argparse
from contextlib import closing
from pathlib import Path
import sys

from evals.benchmarks.cases import ROOT, open_catalog

from .checks import check_days, check_split
from .reference import (
    HERE, approve, changed_files, current_version, load_development, read_days, record_version)


def main(argv=None, folder=HERE):
    parser = argparse.ArgumentParser(prog="python -m evals.briefing", description=__doc__.split("\n")[0])
    parser.add_argument("--archive", type=Path, default=ROOT / "data/eia.sqlite3")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--record", metavar="NOTE", help="record the lists as the next version, if they hold")
    action.add_argument("--approve", metavar="NAME", help="note who checked the current version")
    args = parser.parse_args(argv)

    if args.record:
        parts = read_days(folder)
        problems = check_split(**parts) or _archive_problems(parts, args.archive)
    else:
        # The held-out days are only hashed here, so everyday work never reads them.
        number = current_version(folder)["version"]
        problems = [f"{name} differs from version {number}" for name in changed_files(folder)]
        problems = problems or _archive_problems({"development": load_development(folder)[0]}, args.archive)
    if problems:
        print("\n".join(problems))
        return 1
    if args.record:
        record_version(args.record, folder)
    if args.approve:
        approve(args.approve, folder)
    version = current_version(folder)
    checked = f"checked by {version['checked_by']}" if version["checked_by"] else "not checked by anyone yet"
    print(f"The lists hold: version {version['version']}, {checked}, fingerprint {version['fingerprint']}")
    return 0


def _archive_problems(parts, path):
    with closing(open_catalog(path)) as archive:
        return [f"{part} {problem}" for part, days in parts.items() for problem in check_days(days, archive)]


if __name__ == "__main__":
    sys.exit(main())
