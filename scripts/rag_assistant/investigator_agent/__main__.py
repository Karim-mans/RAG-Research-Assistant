"""Investigate a saved research-agent answer and print a JSON diagnosis."""

import argparse
import logging
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", help="Run ID returned by Studio or the CLI, or recorded in answers.jsonl")
    parser.add_argument("--reason", required=True, help="What was unsatisfactory about the answer?")
    parser.add_argument("--run-dir", type=Path, help="Directory containing a benchmark answer (live run IDs resolve automatically)")
    parser.add_argument("--working-run-id", help="A reference run for the same question")
    parser.add_argument("--working-run-dir", type=Path, help="Reference experiment (defaults to the suspect experiment)")
    parser.add_argument("--archive", type=Path, help="Source archive for chunk lookups and archive searches "
                        "(default: the index the run answered from)")
    args = parser.parse_args()

    from dotenv import load_dotenv
    from scripts.ingestion.storage import ROOT
    from scripts.retrieval.index import archive_index
    from .utils.triggers import feedback
    import json

    load_dotenv(ROOT / ".env")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(name)s | %(message)s")
    try:
        options = vars(args)
        archive = options.pop("archive")
        record = feedback(**options, index=archive_index(archive) if archive else None)
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    if declined := record.get("declined"):
        parser.exit(1, f"{parser.prog}: {declined['outcome']}: {declined['answer']}\n")
    print(json.dumps(record, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
