"""The review sheet: every gate answer to mark by hand, and the verdict read back from it.

The gate run writes review.md into its run folder. Each question gets a Mark, and each failure a Cause; the filled
sheet stays in the folder as the human grades of that run. Each question's section starts with a comment naming
the question and its run, so a rerun keeps the marks of runs that did not change and drops those of runs that did.
"""

import json
import re

from scripts.rag_assistant.research_agent.utils.saved_run import read_rows

SHEET = "review.md"
VERDICT = "verdict.json"
# The bar agreed for publishing: at most 2 of the 30 questions end in a citation failure, and no answer is wrong
# while looking right. Errors are rerun, never counted as passes.
MAX_CITATION_FAILURES = 2
# Each mark and cause as written on the sheet, with what it means.
MARKS = {"correct": "correct", "incomplete": "incomplete but honest", "wrong": "wrong while looking right",
         "refusal": "reasonable refusal"}
CAUSES = {"not-shown": "needed passage not shown", "misquote": "misquote", "dropped-fact": "answer dropped a fact",
          "wrong-route": "wrong route"}
FIELDS = ("mark", "cause", "note")



def _choices(allowed):
    return ", ".join(f"`{key}`" + (f" ({meaning})" if meaning != key else "") for key, meaning in allowed.items())


HEADER = f"""# Review sheet

Mark every answer with one of: {_choices(MARKS)}.

Give every failure (a citation failure, or an answer marked `incomplete` or `wrong`) a Cause, one of:
{_choices(CAUSES)}.

A Note is optional and stays on its line. Change only the text after `Mark:`, `Cause:` and `Note:`.
"""

_SECTION = re.compile(r"^<!-- question (\S+) run (\S+) -->$", re.M)
_FIELD = re.compile(r"^(Mark|Cause|Note):[ \t]*(.*?)[ \t]*$", re.M)


def quotes(cited):
    """Each citation of the answer as `[ref] "quote"`, once, in order."""
    lines = [f'[{c["ref"]}] "{c["quote"]}"' for claim in (cited or {}).get("claims", []) for c in claim["citations"]]
    return list(dict.fromkeys(lines))


def refused_draft(tool_calls):
    """For a citation failure: the last draft the citation check refused, one claim per line with its quotes."""
    finishes = [call for call in tool_calls or [] if call.get("name") == "finish_answer"]
    claims = finishes[-1]["args"].get("claims", []) if finishes else []
    return [" ".join([claim.get("statement", ""), *(f'[{c.get("ref")}] "{c.get("quote")}"'
                                                    for c in [claim, *claim.get("additional_sources", [])])])
            for claim in claims]


def _section(row, saved, grade):
    if saved is None:  # an errored question: nothing to mark until it is rerun
        return (f"## {row['id']}\n\nQuestion: {row['question']}\nOutcome: error ({row.get('error')}), "
                "not marked; rerun it with --rerun-errors\n")
    answer = "\n".join("> " + line if line else ">" for line in (saved.actual_answer or "").splitlines())
    lines = [f"<!-- question {row['id']} run {saved.run_id} -->", f"## {row['id']}", "",
             f"Question: {row['question']}", *([f"Reply: {row['reply']}"] if row.get("reply") else []),
             f"Outcome: {row['outcome']}", "", answer or "> (no answer)", ""]
    if quoted := quotes(saved.cited):
        lines += ["Quotes:", *(f"- {q}" for q in quoted), ""]
    if row["outcome"] == "citation_failure" and (draft := refused_draft(saved.tool_calls)):
        lines += ["Refused draft:", *(f"- {claim}" for claim in draft), ""]
    lines += [f"{name.capitalize()}: {grade.get(name) or ''}".rstrip() for name in FIELDS]
    return "\n".join(lines) + "\n"


def write_sheet(path, rows, runs):
    """Write the sheet for the rows in order, keeping what was filled in for any run that is still the same."""
    filled = read_sheet(path) if path.is_file() else {}
    by_run = {saved.run_id: saved for saved in runs}
    parts = [HEADER]
    for row in rows:
        saved = by_run.get(row.get("run_id")) if row["outcome"] != "error" else None
        old = filled.get(row["id"], {})
        grade = old if saved and old.get("run_id") == saved.run_id else {}
        parts.append(_section(row, saved, grade))
    path.write_text("\n---\n\n".join(parts), encoding="utf-8")


def _value(name, text):
    if not text:
        return None
    if name == "note":
        return text
    allowed = MARKS if name == "mark" else CAUSES
    key = text.lower().strip("`")
    for code, meaning in allowed.items():  # the code or its meaning, in any case
        if key in (code, meaning):
            return code
    raise ValueError(f"{text!r} is not a {name}; use one of {', '.join(allowed)}")


def read_sheet(path):
    """{question ID: {run_id, mark, cause, note}} for every question that has a run to mark."""
    text = path.read_text(encoding="utf-8")
    starts = list(_SECTION.finditer(text))
    grades = {}
    for n, start in enumerate(starts):
        end = starts[n + 1].start() if n + 1 < len(starts) else len(text)
        found = {name.lower(): value for name, value in _FIELD.findall(text[start.end():end])}
        question_id = start.group(1)
        try:
            grades[question_id] = {"run_id": start.group(2), **{name: _value(name, found.get(name)) for name in FIELDS}}
        except ValueError as error:
            raise ValueError(f"{path}, question {question_id}: {error}") from None
    return grades


def is_failure(row, grade):
    return row["outcome"] == "citation_failure" or grade.get("mark") in ("incomplete", "wrong")


def verdict(folder):
    """Pass, fail or incomplete against the bar, from the run's rows and its filled sheet, with the reasons.

    Fail as soon as the bar is broken, since no missing mark or rerun can mend it. Otherwise any answer not marked,
    failure without a cause or error not rerun leaves it incomplete.
    """
    rows = read_rows(folder / "results.jsonl")
    sheet = read_sheet(folder / SHEET)
    citation_failures, wrong, unmarked, no_cause, errors = [], [], [], [], []
    marks, causes = dict.fromkeys(MARKS, 0), dict.fromkeys(CAUSES, 0)
    for row in rows:
        if row["outcome"] == "error":
            errors.append(row["id"])
            continue
        grade = sheet.get(row["id"], {})
        if grade.get("run_id") != row["run_id"]:  # a mark counts only for the run it was given to
            grade = {}
        if row["outcome"] == "citation_failure":
            citation_failures.append(row["id"])
        if grade.get("mark"):
            marks[grade["mark"]] += 1
            if grade["mark"] == "wrong":
                wrong.append(row["id"])
        else:
            unmarked.append(row["id"])
        if is_failure(row, grade):
            if grade.get("cause"):
                causes[grade["cause"]] += 1
            else:
                no_cause.append(row["id"])
    failed = ([f"{len(citation_failures)} citation failures, more than {MAX_CITATION_FAILURES}"]
              if len(citation_failures) > MAX_CITATION_FAILURES else [])
    failed += [f"{i} marked wrong while looking right" for i in wrong]
    missing = ([f"{i} not marked" for i in unmarked] + [f"{i} is a failure without a cause" for i in no_cause]
               + [f"{i} errored and was not rerun" for i in errors])
    return {"verdict": "fail" if failed else "incomplete" if missing else "pass", "reasons": failed or missing,
            "questions": len(rows), "citation_failures": len(citation_failures),
            "max_citation_failures": MAX_CITATION_FAILURES, "wrong_while_looking_right": wrong,
            "marks": marks, "causes": causes, "errors": errors}


def save_verdict(folder):
    """Read the filled sheet and save the verdict beside it, as the run's human-grade record."""
    result = verdict(folder)
    (folder / VERDICT).write_text(json.dumps(result, indent=2) + "\n")
    return result
