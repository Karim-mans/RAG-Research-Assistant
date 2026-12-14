"""Load the energy and economics benchmark: the eight-question pilot, the three splits and the visitor set."""

import json
from pathlib import Path
import sqlite3

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SPLITS = ("development", "validation", "release")
PILOT = HERE / "pilot.json"
# Questions written as a visitor would ask them, for the publishing gate; no references, Karim grades the answers.
VISITOR = HERE / "visitor.json"
DATASETS = HERE


def active_catalog():
    index = ROOT / "data/eia.bm25s"
    return index / (index / "CURRENT").read_text().strip() / "passages.sqlite3"


def open_catalog(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def load_cases(split="pilot"):
    if split == "visitor":
        return [{**case, "facts": {}, "anchors": {}, "expected_answer": "",
                 "answerability": "unanswerable" if case["kind"] == "unanswerable" else "answerable"}
                for case in json.loads(VISITOR.read_text())]
    if split not in ("pilot", *SPLITS):
        raise ValueError(f"Unknown benchmark split: {split}")
    cases = []
    if split in ("pilot", "development"):
        for case in json.loads(PILOT.read_text()):
            cases.append({**case, "expected_answer": " ".join(case["facts"].values()),
                          "answerability": "answerable", "origin": "legacy_pilot",
                          "family": "pilot-" + case["id"]})
    if split == "pilot":
        return cases

    for case in json.loads((DATASETS / f"{split}.json").read_text()):
        facts, anchors = {}, {}
        for i, item in enumerate(case["evidence"], 1):
            fact_id = f"f{i}"
            facts[fact_id] = item["fact"]
            anchors.setdefault(item["passage_id"], []).append(fact_id)
        expected = [*facts.values(), case.get("synthesis"), case.get("limitation")]
        cases.append({**case, "facts": facts, "anchors": anchors,
                      "expected_answer": " ".join(part for part in expected if part)})
    return cases


def retrieval_cases(split="pilot"):
    # Unanswerable questions have no positive target for nDCG or fact coverage.
    keys = ("id", "kind", "question", "facts", "anchors")
    return [{k: case[k] for k in keys} for case in load_cases(split) if case["facts"]]
