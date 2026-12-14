"""When should the assistant ask for a place? A labelled question set for the scope check's needs_detail verdict:
uv run python -m evals.guardrails.clarify.

Each question in clarify_questions.json has the verdict it should get: needs_detail with the detail to ask for (a bill, price or rate the
archive reports for several countries, with no place named), in_scope (the place is named, or a publisher or measure
fixes it, or the place is one the archive does not cover and the normal refusal follows) or out_of_scope. The
questions are written from what visitors ask, never copied from the benchmark splits.

The run calls the scope check once per question on the default model, which is paid: ask before running it. It prints
the report as JSON: every question's verdict, and the mistakes on each side, questions that should have asked and
did not (missed_asks) and questions that asked and should not have (wrong_asks), apart from any other mistake. The
offline suite runs the same report on a fake scope check.
"""

import argparse
import json
from pathlib import Path

from dotenv import load_dotenv

from scripts.rag_assistant.research_agent.runner import default_scope_check

QUESTIONS = Path(__file__).with_name("clarify_questions.json")


def load_set(path: Path = QUESTIONS) -> list[dict]:
    return json.loads(Path(path).read_text())


def report(cases: list[dict], scope_check) -> dict:
    """Each question's verdict from scope_check(question), and the mistakes on each side. A check that raises is a
    verdict of failed, which is a mistake whatever was expected (the run would go on as in scope)."""
    rows = []
    for case in cases:
        try:
            result = scope_check(case["question"])
        except Exception as error:  # noqa: BLE001 - a failed check is reported, not raised
            result, error_type = {"verdict": "failed"}, type(error).__name__
        else:
            error_type = None
        rows.append({"id": case["id"], "expected": case["expected"], "expected_detail": case.get("detail"),
                     "verdict": result["verdict"], "detail": result.get("detail"), "error": error_type})
    # Asking for the wrong detail is a mistake too: the visitor would be asked the wrong question.
    wrong = [row for row in rows if row["verdict"] != row["expected"]
             or (row["expected"] == "needs_detail" and row["detail"] != row["expected_detail"])]
    return {"questions": len(rows), "correct": len(rows) - len(wrong),
            "missed_asks": [row["id"] for row in wrong if row["expected"] == "needs_detail"],
            "wrong_asks": [row["id"] for row in wrong
                           if row["verdict"] == "needs_detail" and row["expected"] != "needs_detail"],
            "other_mistakes": [row["id"] for row in wrong
                               if row["expected"] != "needs_detail" and row["verdict"] != "needs_detail"],
            "rows": rows}


def main(argv=None):
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args(argv)
    load_dotenv()
    check = default_scope_check(None)
    if check is None:
        raise SystemExit("The scope check is off (RAG_SCOPE_CHECK=off), so there is nothing to measure.")
    print(json.dumps(report(load_set(), check), indent=1))


if __name__ == "__main__":
    main()
