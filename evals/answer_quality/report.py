"""Build a local, self-contained HTML report from a saved DeepEval scorecard."""

import argparse
from collections import Counter
from html import escape
from pathlib import Path
from statistics import mean
from string import Template

from scripts.rag_assistant.research_agent.utils.saved_run import RUN_DIR, read_rows

from .files import METRICS, THRESHOLD

LABELS = {"answer_relevancy": "Answer relevance", "faithfulness": "Faithfulness",
          "context_relevancy": "Context relevance", "correctness": "Correctness"}


def case_details(row, extra=""):
    passed = sum(row[k] >= THRESHOLD for k in METRICS)
    reasons = row.get("reasons", {})
    grades = []
    for key in METRICS:
        score = row[key]
        result = "Pass" if score >= THRESHOLD else "Fail"
        grades.append(f'<tr><th>{LABELS[key]}</th><td class="{result.lower()}">{result} · {score:.3f}</td>'
                      f'<td>{escape(reasons.get(key) or "Reason unavailable")}</td></tr>')
    info = " · ".join(str(v) for v in (row["id"], row.get("split"), row.get("kind"), row.get("outcome")) if v)
    context = row.get("context") or []
    if isinstance(context, str):
        context = [context]
    evidence = "".join(f"<pre>{escape(passage)}</pre>" for passage in context)
    return f"""<details class="case" data-passed="{passed}" data-split="{escape(row.get('split', ''))}">
<summary><span><small>{escape(info)}</small><strong>{escape(row['question'])}</strong></span>
<span class="count {'pass' if passed == len(METRICS) else 'fail'}">{passed}/4 passed</span></summary>
<div class="body"><div class="answers"><section><h3>Agent answer</h3><p>{escape(row['actual_answer'])}</p></section>
<section><h3>Reference answer</h3><p>{escape(row['expected_answer'])}</p></section></div>
{extra}<h3>Judge scores</h3><table><thead><tr><th>Metric</th><th>Result</th><th>Judge’s reason</th></tr></thead>
<tbody>{''.join(grades)}</tbody></table>
<details class="evidence"><summary>Retrieved passages ({len(context)})</summary>{evidence}</details></div></details>"""


def render(rows, *, overview="", case_notes=None):
    cards = []
    for key in METRICS:
        values = [r[key] for r in rows]
        average = mean(values)
        passed = sum(v >= THRESHOLD for v in values)
        cards.append(f'<section class="metric"><h3>{LABELS[key]}</h3><b>{average:.3f}</b>'
                     f'<meter min="0" max="1" value="{average}"></meter>'
                     f'<small>{passed} of {len(rows)} passed</small></section>')
    judges = ", ".join(sorted({r["judge"] for r in rows}))
    models = ", ".join(sorted({r.get("answer_model") or "unrecorded" for r in rows}))
    splits = Counter(r.get("split") for r in rows)
    options = "".join(f'<option value="{escape(k)}">{escape(k)} ({n})</option>' for k, n in splits.items() if k)
    split_filter = (f'<label>Split <select id="split"><option value="">All splits</option>{options}</select></label>'
                    if options else "")
    template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    return Template(template).substitute(
        cases=len(rows), judges=escape(judges), models=escape(models), threshold=THRESHOLD,
        cards="".join(cards), overview=overview, split_filter=split_filter,
        details="".join(case_details(r, (case_notes or {}).get(r["id"], "")) for r in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=RUN_DIR)
    args = parser.parse_args()
    scores = args.run_dir / "scores.jsonl"
    if not scores.is_file():
        parser.error(f"No scored run at {scores}. Run the answer evaluator first.")
    report = args.run_dir / "report.html"
    report.write_text(render(read_rows(scores)), encoding="utf-8")
    print(report.resolve())


if __name__ == "__main__":
    main()
