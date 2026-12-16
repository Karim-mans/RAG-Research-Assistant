"""Benchmark cases for "investigate this change": real STEO revisions and forecast errors with what EIA's reports
said caused them, plus changes the archive cannot explain.

Each case names one change (series, target period, two editions and their values), its cutoff (the release date
of the newer edition for a revision, of the outcome's edition for a forecast error) and a reference explanation
written from the reports published on or before the cutoff, with the passages and quotes behind it. A case whose
`expected` is `evidence_gap` has no explanation in the archive: the right answer says so instead of inventing a
cause. `after_cutoff` lists passages published later that would explain the change, so a scorer can show leakage.
"""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

from scripts.rag_assistant.research_agent.utils.citations import quoted

HERE = Path(__file__).resolve().parent
CASES = HERE / "investigations.json"
CASE_KINDS = ("revision", "forecast_error")
# Figures are written to the cent or the tenth as the reports round them; the tables keep more digits.
TOLERANCE = 0.005


def _figure_problems(case, editions, values):
    """The two figures must be what the editions' tables record, and the editions must make the change its kind:
    two consecutive forecasts for a revision; a forecast and the first edition recording the outcome for an error."""
    problems, name = [], case["id"]
    recorded = {}
    for side in ("from", "to"):
        edition = case[f"{side}_edition"]
        cell = values.get((case["series_id"], edition, case["target_period"]))
        if cell is None:
            problems.append(f"{name}: the {edition} edition has no {case['series_id']} value for "
                            f"{case['target_period']}")
            continue
        recorded[side] = cell
        if abs(cell["value"] - case[f"{side}_value"]) > TOLERANCE:
            problems.append(f"{name}: the {edition} edition gives {cell['value']:g} for {case['target_period']}, "
                            f"not {case[f'{side}_value']:g}")
    order = sorted(editions, key=lambda edition: (editions[edition], edition))
    if case["kind"] == "revision":
        previous = dict(zip(order[1:], order[:-1])).get(case["to_edition"])
        if previous != case["from_edition"]:
            problems.append(f"{name}: a revision compares consecutive editions; {case['from_edition']} is not the "
                            f"one before {case['to_edition']}")
        if any(cell["kind"] != "forecast" for cell in recorded.values()):
            problems.append(f"{name}: a revision needs both editions to forecast {case['target_period']}")
    elif case["kind"] == "forecast_error":
        if recorded.get("from", {}).get("kind") != "forecast":
            problems.append(f"{name}: the {case['from_edition']} edition does not forecast {case['target_period']}")
        first = min((edition for (series, edition, period), cell in values.items()
                     if (series, period) == (case["series_id"], case["target_period"]) and cell["kind"] == "history"),
                    default=None)
        if first != case["to_edition"]:
            problems.append(f"{name}: the outcome's edition should be {first}, the first to record "
                            f"{case['target_period']} as history")
    else:
        problems.append(f"{name}: unknown kind {case['kind']!r}")
    return problems


def check_case(case, editions, values, passages):
    """What is wrong with one case, as a list of sentences (empty when it holds).

    editions maps each STEO edition to its release date; values maps (series, edition, target period) to the
    value and kind the edition's tables record; passages maps a passage ID to its text and publication date.
    """
    problems = []
    cutoff = case["cutoff"]
    if cutoff != editions.get(case["to_edition"]):
        problems.append(f"{case['id']}: the cutoff should be {editions.get(case['to_edition'])}, "
                        f"the {case['to_edition']} edition's release date")
    problems += _figure_problems(case, editions, values)
    for item in case["evidence"]:
        passage = passages.get(item["passage_id"])
        if passage is None:
            problems.append(f"{case['id']}: passage {item['passage_id']} is not in the corpus")
            continue
        if passage["published_on"] is None or passage["published_on"] > cutoff:
            problems.append(f"{case['id']}: evidence {item['passage_id']} is published after the cutoff {cutoff}")
        if not quoted(passage["text"], item["quote"]):
            problems.append(f"{case['id']}: {item['passage_id']} does not hold the quote {item['quote']!r}")
    if case["expected"] == "evidence_gap" and case["evidence"]:
        problems.append(f"{case['id']}: an evidence_gap case cites no evidence")
    if case["expected"] == "explained" and not case["evidence"]:
        problems.append(f"{case['id']}: an explained case needs evidence")
    for item in case.get("misleading", []):
        passage = passages.get(item["passage_id"])
        if passage is None:
            problems.append(f"{case['id']}: passage {item['passage_id']} is not in the corpus")
        elif passage["published_on"] is None or passage["published_on"] > cutoff:
            problems.append(f"{case['id']}: misleading passage {item['passage_id']} is published after the cutoff "
                            f"{cutoff}")
    for item in case.get("after_cutoff", []):
        passage = passages.get(item["passage_id"])
        if passage is None:
            problems.append(f"{case['id']}: passage {item['passage_id']} is not in the corpus")
        elif passage["published_on"] is not None and passage["published_on"] <= cutoff:
            problems.append(f"{case['id']}: after_cutoff passage {item['passage_id']} is published on or before "
                            f"the cutoff {cutoff}")
    return problems


def load_investigation_cases():
    return json.loads(CASES.read_text())


def cited_passages(case):
    return {item["passage_id"] for key in ("evidence", "misleading", "after_cutoff") for item in case.get(key, [])}


def read_passages(corpus, ids):
    """Text and publication date of each passage, from the corpus's passages and releases tables."""
    found = {}
    for passage_id, text, published_on in corpus.execute(
            f"SELECT p.id, p.text, r.published_on FROM passages p JOIN releases r USING (snapshot_id) "
            f"WHERE p.id IN ({','.join('?' * len(ids))})", sorted(ids)):
        found[passage_id] = {"text": text, "published_on": published_on}
    return found


def check_all(cases, corpus, archive):
    """Every problem with the cases, read from the passage corpus and an archive holding the forecast values."""
    from scripts.forecasts.changes import read_values
    from scripts.forecasts.steo import one_per_edition, steo_workbooks

    editions = {w["edition"]: w["released_on"] for w in one_per_edition(steo_workbooks(archive))}
    values = read_values(archive)
    passages = read_passages(corpus, set().union(*(cited_passages(case) for case in cases)))
    return [problem for case in cases for problem in check_case(case, editions, values, passages)]


def read_only(path):
    return closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True))


def main(argv=None):
    from scripts.ingestion.storage import ROOT

    parser = argparse.ArgumentParser(description="Check the investigation cases against the corpus and the archive "
                                                 "(read-only, no paid calls).")
    parser.add_argument("--corpus", type=Path, default=ROOT / "data/eia.passages.sqlite3")
    parser.add_argument("--archive", type=Path, default=ROOT / "data/eia.sqlite3",
                        help="an archive with the forecast values table built")
    args = parser.parse_args(argv)
    cases = load_investigation_cases()
    with read_only(args.corpus) as corpus, read_only(args.archive) as archive:
        problems = check_all(cases, corpus, archive)
    print("\n".join(problems) or f"{len(cases)} cases hold")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
