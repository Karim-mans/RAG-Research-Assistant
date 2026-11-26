"""Audit the benchmark references against the local index: uv run python -m evals.benchmarks"""

import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path

from .cases import SPLITS, active_catalog, load_cases, open_catalog


def check_case(case, db, *, show=False):
    """Validate exact evidence spans. Return the distinct target document IDs."""
    case_id = case["id"]
    facts, anchors = case["facts"], case["anchors"]
    if {fact for group in anchors.values() for fact in group} != set(facts):
        raise ValueError(f"{case_id}: missing or unknown fact in anchor mapping")
    limitation = case.get("limitation")
    status = ("partial" if facts else "unanswerable") if limitation else "answerable"
    if case["answerability"] != status or not case["expected_answer"].strip():
        raise ValueError(f"{case_id}: inconsistent answerability or empty reference")
    if status == "answerable" and not facts:
        raise ValueError(f"{case_id}: answerable cases need source-backed facts")
    if status == "unanswerable" and not case.get("scope_evidence"):
        raise ValueError(f"{case_id}: explain the limits of the available source")
    quotes = {}
    for item in [*case.get("evidence", []), *case.get("scope_evidence", [])]:
        quotes.setdefault(item["passage_id"], []).append(item["quote"])
    documents, scope_documents = set(), set()
    for key in dict.fromkeys([*anchors, *quotes]):
        row = db.execute("SELECT text, metadata FROM passages WHERE id = ?", (key,)).fetchone()
        if row is None:
            raise ValueError(f"{case_id}: missing passage {key}")
        passage, metadata = row[0], json.loads(row[1])
        normalized = " ".join(passage.split())
        if any(not q.strip() or q not in normalized for q in quotes.get(key, [])):
            raise ValueError(f"{case_id}: reference excerpt differs from passage {key}")
        scope_documents.add(metadata["document_id"])
        if key in anchors:
            documents.add(metadata["document_id"])
        if show:
            print(f"\n{metadata['canonical_url']}  [{key}]\n{passage}")
    return documents, scope_documents


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, help="Override the active BM25 passage catalog")
    parser.add_argument("--split", choices=("pilot", *SPLITS), help="Default: audit all three splits")
    parser.add_argument("--case", help="Print the reference and full passages for one case in the selected split")
    args = parser.parse_args()
    if args.case and not args.split:
        parser.error("--case needs --split")
    catalog = args.catalog or active_catalog()

    owners, identifiers, questions = {}, set(), set()
    with closing(open_catalog(catalog)) as db:
        for split in (args.split,) if args.split else SPLITS:
            cases = load_cases(split)
            if args.case:
                cases = [c for c in cases if c["id"] == args.case]
                if not cases:
                    parser.error(f"No {args.case} in {split}")
            counts = Counter()
            for case in cases:
                q = " ".join(case["question"].casefold().split())
                if case["id"] in identifiers or q in questions:
                    raise ValueError(f"Duplicate case: {case['id']}")
                identifiers.add(case["id"])
                questions.add(q)
                if args.case:
                    print(f"{case['question']}\n\nReference: {case['expected_answer']}")
                docs, sources = check_case(case, db, show=bool(args.case))
                for key in [("document", doc) for doc in sources] + [("family", case["family"])]:
                    if owners.setdefault(key, split) != split:
                        raise ValueError(f"{key} occurs in both {owners[key]} and {split}")
                counts[case["answerability"]] += 1
                counts["multi_document"] += len(docs) > 1
            print(f"{split}: {len(cases)} cases; {counts['multi_document']} with multi-document evidence; "
                  f"{counts['answerable']} answerable, {counts['partial']} partial, "
                  f"{counts['unanswerable']} unanswerable")


if __name__ == "__main__":
    main()
