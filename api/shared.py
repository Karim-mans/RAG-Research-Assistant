"""Mark an answer for the public list of shared answers, or take it off: python -m api.shared add|remove RUN_ID.

RUN_ID is the ID in the answer's share link or the saved run's own run ID. Only a finished, cited answer can be
listed; an unknown ID or any other run is refused. The list is kept in the run store beside the runs (the store
from RAG_API_RUN_STORE, as for the API), so marking never edits a saved run. Spec 4's shared-list check will
replace this hand-marking.
"""

import argparse
import os

from .answer import shared_view
from .config import from_environment
from .store import RunStore


def main(argv=None, env=os.environ):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("add", "remove"))
    parser.add_argument("run_id")
    args = parser.parse_args(argv)
    store = RunStore(from_environment(env).run_store)
    entry = store.find(args.run_id)
    if entry is None:
        parser.exit(1, f"No run has the ID {args.run_id}.\n")
    if args.action == "add":
        if shared_view(entry) is None:
            parser.exit(1, f"Run {args.run_id} is not a finished, cited answer, so it cannot be shared.\n")
        store.share(entry.id)
        # A clarified answer is listed with the visitor's reply, which its link shows too.
        asked_about = f" (asked about: {entry.run.detail_reply})" if entry.run.detail_reply else ""
        print(f"Listed {entry.id}: {entry.run.question}{asked_about}")
    elif store.unshare(entry.id):
        print(f"Removed {entry.id} from the shared list.")
    else:
        parser.exit(1, f"Run {args.run_id} is not on the shared list.\n")


if __name__ == "__main__":
    main()
