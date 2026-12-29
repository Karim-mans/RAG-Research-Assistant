"""Whether the daily briefing may be published: what `python -m scripts.deploy briefings on` asks before it saves the
setting (scripts/briefing/publishing.py). Karim set three conditions, and each needs its evidence:

    the final test    the held-out test days were scored in one complete pass, the first one ever run, by the scoring
                      rules, the judge's instructions and the judge model Karim approved, and the briefing told at least
                      PASS_MARK of the required stories the archive held. A story lost to the provider or whose judge's
                      answer could not be read counts as missed; one the approved rules leave out (unknown evidence, a
                      source edited later) does not count. A repeat never counts. A pass completed with --from does
                      (evals/briefing/final_test.py), and `completed` says that it was
    source coverage   in that test the nightly sources held at least half of the stories a briefing should have had,
                      and the nightly run still collects every source that was counted
    trial nights      ten nights drafted a briefing that was kept private. Quiet and failed nights are no trial, and
                      two runs of one day are one night

The first two are read from TEST, which `python -m evals.briefing.publishing_record RESULT` writes from the test's
result folder. The result is on the machine that ran the test and never on the server, so the record is a tracked file:
it reaches the server through a reviewed pull request, as the code does. It holds totals only, nothing of the test
days. A record that is missing or cannot be read is a condition not met. The trials are counted in the private
briefing store beside the archive.

The rest of the test's results are not judged here: whether an error the judge reports still stands beside its source is
Karim's to decide, and so is whether the trials are good enough. Turning publishing off asks for nothing.
"""

import json
from pathlib import Path

from scripts.briefing import trials

FORMAT = "briefing-test/1"
TEST = Path(__file__).with_name("briefing_test.json")
COVERAGE_MINIMUM = 0.50  # Karim, 2026-12-22; the scorer reports against it too (evals/briefing/scoring.py)
# The pass mark: how many of the required stories the archive held the briefing must tell in the test's archive run.
# Karim chose 80% on this day, before any paid pass had been run, so no result had been seen. It was 90% in the plan of
# 2026-12-18; so few stories are in the test that a briefing that truly tells 90% would often fall below 90% by chance.
PASS_MARK = 0.80
PASS_MARK_SET = "2026-12-24"
# The scoring rules and the judge's instructions Karim approved: the versions evals/briefing/scoring.py (RULES_VERSION)
# and judge.py (PROMPT_VERSION) give them. The first ones on that day too, before any paid pass; these on 2026-12-29,
# after four practice rounds and before the final test, so that facts are graded from the briefing's finished text
# alone. A change to either changes its version, and needs his approval again before it is written here.
APPROVED_RULES = "ba90f47cce6ad7e6"
APPROVED_JUDGE = "509211820016041d"
APPROVED_JUDGE_MODEL = "gpt-6-luna"


def shown(share, mark):
    """A share below the mark, with the digits it takes to tell it from the mark: 79.99%, never 80%."""
    return next((text for digits in range(9) if (text := f"{share:.{digits}%}") != f"{mark:.{digits}%}"), str(share))


def unapproved(rules, instructions, model):
    """What the test was scored by that Karim has not approved."""
    return [f"the {name} {found}, not the approved {approved}" for name, found, approved in (
        ("scoring rules", rules, APPROVED_RULES), ("judge's instructions", instructions, APPROVED_JUDGE),
        ("judge model", model, APPROVED_JUDGE_MODEL)) if found != approved]


COMPLETED = {"nights_made_again": "nights that had lost a required story to the provider, stopped the test with failed "
                                  "reranking or were answered by another version of the model, made again",
             "nights_made_later": "nights that had never ended, made then",
             "answers_asked_again": "judge's answers that could not be read, asked for again"}


def completed(nights_from):
    """How a pass was completed from an earlier one (`nights_from` in its result and in the record)."""
    return (f"The test was completed with --from ({', then '.join(nights_from['results'])}), which keeps every other "
            "night and answer as it was: "
            + "; ".join(f"{what}: {nights_from[key]}" for key, what in COMPLETED.items()))


def test_problems(path, nightly):
    """What the record of the final test does not show."""
    unknown = "so neither the test nor the nightly source coverage can be shown"
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
        held, of, counted = record["coverage"]["held"], record["coverage"]["of"], set(record["nightly_sources"])
        told, required, unread, lost = (record["required_stories"][each] for each in (
            "told", "of", "judge_unreadable", "lost_to_provider"))
        repeats, how = list(record["repeat_of"]), record["nights_from"] and completed(record["nights_from"])
        if record["format"] != FORMAT or not (
                all(type(each) is int and each >= 0 for each in (held, of, told, required, unread, lost))
                and held <= of and of and told + unread + lost <= required and required):
            raise ValueError("it is not a record of the test")
    except FileNotFoundError:
        return [f"the final test on the held-out days is not recorded, {unknown}"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        return [f"the record of the final test cannot be read ({type(error).__name__}: {error}), {unknown}"]
    problems = [f"the final test was scored by {each}" for each in unapproved(
        record.get("scoring_rules"), record.get("judge_instructions"), record.get("judge_model"))]
    if repeats:
        problems.append(f"the recorded test repeats an earlier one ({', '.join(repeats)}), and only the first counts")
    if told / required < PASS_MARK:
        ungraded = (f"; {unread} whose judge's answer could not be read and {lost} lost to the provider count as "
                    "missed; the scorer's --from asks the judge again only for those answers and makes again only "
                    "the nights that lost a story") if unread or lost else ""
        problems.append(f"the briefing told {told} of the {required} required stories the archive held "
                        f"({shown(told / required, PASS_MARK)}{ungraded}); the pass mark is {PASS_MARK:.0%}" + (f". {how}" if how else ""))
    if held / of < COVERAGE_MINIMUM:
        problems.append(f"the nightly sources held {held} of the {of} stories of the final test "
                        f"({shown(held / of, COVERAGE_MINIMUM)}); at least {COVERAGE_MINIMUM:.0%} is needed")
    if gone := sorted(counted - set(nightly)):
        problems.append(f"the nightly run no longer collects {', '.join(gone)}, which the test's coverage counted")
    return problems


def how_completed(test=None):
    """What `briefings on` says of a test that was completed from an earlier pass, once it may be switched on, or None."""
    nights_from = json.loads(Path(test or TEST).read_text(encoding="utf-8"))["nights_from"]
    return completed(nights_from) if nights_from else None


def problems(store, *, nightly, test=None):
    """Why publishing may not be switched on yet; empty when it may. `store` is the private briefing store and
    `nightly` the sources the nightly run collects now."""
    found = test_problems(test or TEST, nightly)
    if (count := len(trials.drafted_days(store))) < trials.TRIAL_NIGHTS:
        found.append(f"{count} of {trials.TRIAL_NIGHTS} trial nights have drafted a private briefing")
    return found
