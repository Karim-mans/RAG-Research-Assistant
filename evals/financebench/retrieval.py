"""Compare model-visible pages and passages with the upstream annotations after collection."""

from collections import defaultdict
from contextlib import closing
from html import escape
import json
import re
import sqlite3
import unicodedata


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold().replace("\u00ad", "")
    return "".join(text.split())


def word_sequences(text, size):
    words = re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold())
    return {tuple(words[i:i + size]) for i in range(len(words) - size + 1)}


def evaluate_case(question, answer, documents, source_page):
    seen = defaultdict(list)
    for entry in answer["context"]:
        match = re.match(r"^\[P(\d+)\.page-(\d+)\.[^\]]+\] ", entry)
        if match:
            page = (documents[int(match[1])], int(match[2]))
            passage = json.loads(entry[match.end():])
            body = re.sub(r"PDF p\. \d+ · ", "", passage["text"])
            seen[page].append(body)
    top = list(seen)[:5]
    annotations = []
    for item in question["evidence"]:
        # FinanceBench uses zero-based physical page numbers. Project citations start at one.
        page = (item["doc_name"], item["evidence_page_num"] + 1)
        expected = item["evidence_text"]
        needle = normalize(expected)
        if not needle:
            raise ValueError(f"Empty reference excerpt for {question['financebench_id']}")
        size = max(1, min(5, len(re.findall(r"\w+", expected))))
        sequences = word_sequences(expected, size)
        candidates = seen.get(page, ())
        best = max((len(sequences & word_sequences(p, size)) for p in candidates), default=0)
        annotations.append({"document": page[0], "page": page[1], "excerpt": expected,
                            "top5_rank": top.index(page) + 1 if page in top else None,
                            "seen": page in seen, "in_passage": any(needle in normalize(p) for p in candidates),
                            "best_excerpt_coverage": best / len(sequences) if sequences else 0.0,
                            "in_source_page": needle in normalize(source_page(*page))})
    if not annotations:
        raise ValueError(f"No references for {question['financebench_id']}")
    return {"id": answer["id"], "kind": question["question_type"], "first_five_pages": top,
            "any_page_at_5": any(a["top5_rank"] for a in annotations),
            "all_pages_at_5": all(a["top5_rank"] for a in annotations),
            "any_excerpt_visible": any(a["in_passage"] for a in annotations), "annotations": annotations}


def diagnostics(rows, answers, archive):
    questions = {r["financebench_id"]: r for r in rows}
    with closing(sqlite3.connect(archive.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        documents = dict(db.execute("SELECT snapshot_id, document_id FROM document_metadata"))
        snapshots = {name: sid for sid, name in documents.items()}

        def source_page(name, number):
            page = db.execute("SELECT json_extract(document_json, ?) FROM snapshots WHERE id=?",
                              (f"$.paragraphs[{number - 1}]", snapshots[name])).fetchone()[0]
            if page is None:
                raise ValueError(f"Reference outside the PDF: {name} p. {number}")
            return page

        return [evaluate_case(questions[a["id"]], a, documents, source_page) for a in answers]


def report_sections(rows):
    counts = [sum(r[key] for r in rows) for key in ("any_page_at_5", "all_pages_at_5", "any_excerpt_visible")]
    total = len(rows)
    annotations = [a for r in rows for a in r["annotations"]]
    in_source = sum(a["in_source_page"] for a in annotations)
    overview = f"""<h2>FinanceBench pilot</h2><p>{counts[0]}/{total} questions had an annotated page among
the first five distinct pages shown to the agent. {counts[1]}/{total} had every annotated page in those five.
For {counts[2]}/{total}, a passage shown at any step contained an entire annotated excerpt from its labeled page.
Excerpt matching ignores case and whitespace. {in_source}/{len(annotations)} complete annotations also
matched the native text of their full source page. The per-question overlap shows how much of an annotation
one passage recovered, measured by matching sequences of five words on the correct page.</p>"""
    notes = {}
    for row in rows:
        parts = []
        for a in row["annotations"]:
            rank = a["top5_rank"] or ("seen later" if a["seen"] else "unseen")
            detail = (f"page rank {rank} · best single-passage overlap {a['best_excerpt_coverage']:.0%}"
                      f" · full excerpt in a passage: {a['in_passage']} · in native page text: {a['in_source_page']}")
            parts.append(f"<p>{escape(a['document'])} · PDF p. {a['page']} · {detail}</p><pre>{escape(a['excerpt'])}</pre>")
        notes[row["id"]] = "<details><summary>FinanceBench annotated evidence</summary>" + "".join(parts) + "</details>"
    return overview, notes
