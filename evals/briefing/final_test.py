"""The final test counts once: this notices a second one, wherever its results are saved.

A held-out pass is written down before anything of it runs, in LEDGER in the git folder every worktree of the checkout
shares: no other --out hides it, and neither a checkout nor a clean removes it. The passes in the results folder and
the one recorded for publishing (scripts/deploy/briefing_test.json) are counted with it.

The command refuses a pass that would repeat an earlier one (score.py). One run all the same is saved as a repeat, and
never counts: publishing_record refuses it, and so does `briefings on`.
One that completes an earlier pass (--from) is the same test, since it keeps every night and every verdict that could be
read. Only one pass can complete another: a second one would ask for the lost ones twice, and is a repeat.

What cannot be noticed is a test run in another clone or on another machine, or one whose files were deleted.
"""

from contextlib import contextmanager
import json
from pathlib import Path

from filelock import FileLock

from scripts.deploy import briefing_ready

from .reference import Refused

LEDGER = "briefing-final-tests.json"


class FinalTests:
    """The held-out passes started so far, each by its result's name with the ones it repeats."""

    def __init__(self, repo, out):
        self.path = Path(repo.shared()) / LEDGER
        self.found = self.saved_in(Path(out)) | self.recorded() | self.listed()

    @classmethod
    @contextmanager
    def held(cls, repo, out):
        """The same, with no other pass writing itself down until this one has."""
        with FileLock(f"{Path(repo.shared()) / LEDGER}.lock"):
            yield cls(repo, out)

    @staticmethod
    def saved_in(out):
        found = {}
        for path in out.glob("held_out-*/result.json"):
            try:
                found[path.parent.name] = json.loads(path.read_text(encoding="utf-8"))["repeat_of"]
            except (OSError, ValueError, KeyError, TypeError):
                found[path.parent.name] = []  # it was started, whatever became of its result
        return found

    @staticmethod
    def recorded():
        try:
            return {json.loads(briefing_ready.TEST.read_text(encoding="utf-8"))["result"]: []}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise Refused(f"the final test recorded in {briefing_ready.TEST} cannot be read ({type(error).__name__}), "
                          "so whether this one repeats it is not known") from error

    def listed(self):
        try:
            return {each["result"]: list(each["repeat_of"])
                    for each in json.loads(self.path.read_text(encoding="utf-8"))}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise Refused(f"the list of the final tests started so far, {self.path}, cannot be read "
                          f"({type(error).__name__}), so whether this one repeats them is not known") from error

    def repeated_by(self, completes=()):
        """The passes a new one would repeat: those that count, except the ones it completes."""
        return sorted(name for name, repeats in self.found.items() if not repeats and name not in completes)

    def add(self, result, repeats):
        partial = self.path.with_suffix(".partial")
        partial.write_text(json.dumps([{"result": name, "repeat_of": of} for name, of in
                                       {**self.listed(), result: repeats}.items()], indent=1))
        partial.replace(self.path)
