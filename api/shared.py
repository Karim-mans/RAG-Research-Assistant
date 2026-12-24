"""Take an answer down, or put it back: python -m api.shared remove|add ANSWER (on the server: deploy/aws/site.sh answer).

The public list fills itself: every finished answer that passes the shared-list check (`answer.listable`: a cited
answer, in scope, nothing redacted from its question) is listed, and any cited answer opens by its link. `remove` takes
one off the list and closes its link, with the passages it quotes, at once. ANSWER is the address of its page, the ID in
that address, or the saved run's own run ID. The decision is kept in the run store beside the runs (the store from
RAG_API_RUN_STORE, as for the API), so it never edits a saved run and `add` undoes it, until the 90-day clean-up deletes
the run (api/retention.py).
"""

import argparse
import os

from .answer import listable
from .config import from_environment
from .store import RunStore


def answer_id(given: str) -> str:
    """The ID in an answer's address, https://.../answers/ID, or what was given when it is no address."""
    return given.split("?")[0].split("#")[0].rstrip("/").rsplit("/", 1)[-1]


def main(argv=None, env=os.environ):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("add", "remove"))
    parser.add_argument("answer", type=answer_id, help="the answer's address or ID")
    args = parser.parse_args(argv)
    store = RunStore(from_environment(env).run_store)
    entry = store.find(args.answer)
    if entry is None:
        parser.exit(1, f"No answer has the ID {args.answer}.\n")
    if args.action == "remove":
        if not store.hide(entry.id):
            parser.exit(1, f"{args.answer} is already taken down.\n")
        print(f"Took down {entry.id}: it is off the public list and its link no longer opens it.")
        for other in store.also_answers(entry.id):
            print(f"The same question has another answer, which is still up: {other}. To take it down too, run this again "
                  "with that ID.")
        return
    if not store.unhide(entry.id):
        parser.exit(1, f"{args.answer} is not taken down.\n")
    listed = "it is on the public list again" if listable(entry) else (
        "it is not on the public list, because it does not pass the list's check (a cited answer, in scope, nothing redacted)")
    print(f"Put back {entry.id}: its link opens again, and {listed}.")


if __name__ == "__main__":
    main()
