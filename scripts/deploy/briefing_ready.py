"""Whether the daily briefing may be published: what `python -m scripts.deploy briefings on` asks before it saves the
setting (scripts/briefing/publishing.py). Karim set three conditions, and each needs its evidence:

    the final test    the held-out test days were scored in one complete pass
    source coverage   in that test the nightly sources held at least half of the stories a briefing should have had,
                      and the nightly run still collects every source that was counted
    trial nights      ten nights drafted a briefing that was kept private. Quiet and failed nights are no trial, and
                      two runs of one day are one night

The first two are read from TEST, which `python -m evals.briefing.publishing_record RESULT` writes from the test's
result folder. The result is on the machine that ran the test and never on the server, so the record is a tracked file:
it reaches the server through a reviewed pull request, as the code does. It holds totals only, nothing of the test
days. A record that is missing or cannot be read is a condition not met. The trials are counted in the private
briefing store beside the archive.

The test has no passing score: whether its results are good enough is Karim's to decide, and this only makes sure there
are results to decide on. Turning publishing off asks for nothing.
"""

import json
from pathlib import Path

from scripts.briefing import published, trials

FORMAT = "briefing-test/1"
TEST = Path(__file__).with_name("briefing_test.json")
COVERAGE_MINIMUM = 0.50  # Karim, 2026-12-22; the scorer reports against it too (evals/briefing/scoring.py)
TRIAL_NIGHTS = 10


def trial_days(store):
    """The days whose night drafted a briefing and kept it private, oldest first."""
    drafts = (published.read(path) for path in (Path(store) / trials.DRAFTS).glob("*.json")
              if trials.NIGHT.fullmatch(path.stem))
    return sorted({draft["day"] for draft in drafts if draft and draft.get("publishing") == "off"
                   and draft.get("state") == "drafted" and draft.get("items") and isinstance(draft.get("day"), str)})


def test_problems(path, nightly):
    """What the record of the final test does not show."""
    unknown = "so neither the test nor the nightly source coverage can be shown"
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
        held, of, counted = record["coverage"]["held"], record["coverage"]["of"], set(record["nightly_sources"])
        if record["format"] != FORMAT or not (type(held) is type(of) is int and 0 <= held <= of and of):
            raise ValueError("it is not a record of the test")
    except FileNotFoundError:
        return [f"the final test on the held-out days is not recorded, {unknown}"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        return [f"the record of the final test cannot be read ({type(error).__name__}: {error}), {unknown}"]
    problems = []
    if held / of < COVERAGE_MINIMUM:
        problems.append(f"the nightly sources held {held} of the {of} stories of the final test ({held / of:.0%}); at "
                        f"least {COVERAGE_MINIMUM:.0%} is needed")
    if gone := sorted(counted - set(nightly)):
        problems.append(f"the nightly run no longer collects {', '.join(gone)}, which the test's coverage counted")
    return problems


def problems(store, *, nightly, test=None):
    """Why publishing may not be switched on yet; empty when it may. `store` is the private briefing store and
    `nightly` the sources the nightly run collects now."""
    found = test_problems(test or TEST, nightly)
    if (count := len(trial_days(store))) < TRIAL_NIGHTS:
        found.append(f"{count} of {TRIAL_NIGHTS} trial nights have drafted a private briefing")
    return found
