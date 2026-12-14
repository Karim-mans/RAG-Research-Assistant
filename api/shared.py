"""Take an answer off the public list of shared answers, or put it back: python -m api.shared remove|add RUN_ID.

The list fills itself: every finished answer that passes the shared-list check (`answer.listable`: a cited answer,
in scope, nothing redacted from its question) is listed. This command is Karim's way to keep one off it anyway, and
to undo that. RUN_ID is the ID in the answer's share link or the saved run's own run ID. Hiding is kept in the run
store beside the runs (the store from RAG_API_RUN_STORE, as for the API), so it never edits a saved run, and the
answer's link keeps working.
"""

import argparse
import os

from .answer import listable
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
    if args.action == "remove":
        if not store.hide(entry.id):
            parser.exit(1, f"Run {args.run_id} is already off the shared list.\n")
        print(f"Removed {entry.id} from the shared list.")
        return
    if not listable(entry):
        parser.exit(1, f"Run {args.run_id} does not pass the shared-list check (a cited answer, in scope, nothing "
                       "redacted), so it cannot be listed.\n")
    if not store.unhide(entry.id):
        parser.exit(1, f"Run {args.run_id} is already on the shared list.\n")
    # A clarified answer is listed with the visitor's reply, which its link shows too.
    asked_about = f" (asked about: {entry.run.detail_reply})" if entry.run.detail_reply else ""
    print(f"Listed {entry.id} again: {entry.run.question}{asked_about}")


if __name__ == "__main__":
    main()
