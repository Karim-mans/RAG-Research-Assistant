"""Check CPI edition coverage in the local index or in actual agent model inputs."""

import argparse
from dataclasses import dataclass
from datetime import date
import json
import os
import re

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import ToolMessage

from scripts.ingestion.storage import ROOT
from scripts.retrieval import refs
from scripts.retrieval.corpus import SearchFilters
from scripts.retrieval.keyword import keyword_index_path, open_keyword_index
from scripts.security_patterns import evidence_for_model


# Independent publisher URLs identify the expected editions, even after a local re-index.
BLS_ARCHIVES = {"2025-01": "02122025", "2025-02": "03122025", "2025-03": "04102025",
                "2025-09": "10242025", "2026-01": "02132026", "2026-02": "03112026", "2026-03": "04102026"}
ONS_EDITIONS = {"2026-01": "january2026", "2026-02": "february2026", "2026-03": "march2026"}
TRUTH = {("bls", m): f"https://www.bls.gov/news.release/archives/cpi_{day}.htm" for m, day in BLS_ARCHIVES.items()}
TRUTH.update({("ons", m): "https://www.ons.gov.uk/economy/inflationandpriceindices/bulletins/consumerpriceinflation/" + slug
              for m, slug in ONS_EDITIONS.items()})


@dataclass(frozen=True)
class Case:
    name: str
    question: str
    publishers: tuple[str, ...]
    months: tuple[str, ...]


CASES = [
    Case("US", "How was inflation in early 2026 in the US compared to early 2025?", ("bls",),
         ("2025-01", "2025-02", "2025-03", "2026-01", "2026-02", "2026-03")),
    Case("UK", "How did UK headline CPI inflation change from January through March 2026?", ("ons",),
         ("2026-01", "2026-02", "2026-03")),
    Case("US and UK", "Compare US and UK headline CPI inflation in March 2026.", ("bls", "ons"), ("2026-03",)),
    Case("missing month", "What did the September and October 2025 US CPI monthly releases report? Identify any missing edition.",
         ("bls",), ("2025-09", "2025-10")),
]


class EvidenceSeen(BaseCallbackHandler):
    """Keep only passage refs and edition labels, never prompt or passage text."""

    def __init__(self):
        self.refs = set()
        self.labels = set()
        self.gaps = set()

    def observe(self, payload):
        for ref, item in payload.items():
            if ref == "message" and isinstance(item, str):
                self.gaps.update(re.findall(r"(\d{4}-\d{2}): no indexed edition", item))
            if re.fullmatch(r"P\d+\..+", ref) and isinstance(item, dict) and item.get("text"):
                self.refs.add(ref)
                self.labels.add((item.get("source_id"), item.get("reference_period")))

    def on_chat_model_start(self, serialized, messages, **kwargs):
        for conversation in messages:
            for msg in conversation:
                if isinstance(msg, ToolMessage):
                    self.observe(json.loads(msg.content))


def edition_openings(db, publisher, months):
    """The first passage of each edition the reference-month filter selects, and the months it finds none for."""
    found, gaps = {}, []
    for month in months:
        snapshots = SearchFilters(source_id=publisher, reference_months=(month,)).snapshot_ids(db)
        for snapshot in snapshots:
            key, text, metadata = db.execute("SELECT id, text, metadata FROM passages WHERE snapshot_id=? "
                                             "ORDER BY position LIMIT 1", (snapshot,)).fetchone()
            found[refs.passage_ref(key)] = {**json.loads(metadata), "text": text, "reference_period": month}
        if not snapshots:
            gaps.append(f"{month}: no indexed edition from {publisher} reports on this month")
    return found, ", ".join(gaps)


def check(case, db, seen, *, outcome=None, answer=""):
    wanted = {(s, m) for s in case.publishers for m in case.months}
    available = wanted & TRUTH.keys()
    missing = wanted - available
    urls = set()
    for ref in seen.refs:
        sid, suffix = ref[1:].split(".", 1)
        rows = db.execute("SELECT id, json_extract(metadata, '$.canonical_url') FROM passages WHERE snapshot_id=?",
                          (int(sid),))
        urls.update(url for key, url in rows if key.rsplit(":", 1)[-1] == suffix)
    covered = {pair for pair in available if TRUTH[pair] in urls}
    gaps = all(month in seen.gaps and (source, month) not in seen.labels for source, month in missing)
    report = [f"{len(covered)}/{len(available)} available editions reached retrieval output",
              f"{len(wanted)} requested"]
    if missing:
        report.append(f"missing edition flagged by retrieval: {gaps}")
    passed = covered == available and gaps
    if outcome is not None:
        report[0] = f"{len(covered)}/{len(available)} available editions reached the model"
        # The renderer puts each verified source URL on its own line.
        cited_urls = {line.split("#", 1)[0] for line in answer.splitlines() if line.startswith("https://")}
        cited = {pair for pair in available if TRUTH[pair] in cited_urls}
        report.extend([outcome, f"{len(cited)}/{len(available)} available editions cited"])
        passed = passed and outcome == "cited_answer" and cited == available
        if missing:
            limitation = next((line.lower() for line in answer.splitlines() if line.startswith("Evidence gap:")), "")
            named_gap = all(month in limitation or date.fromisoformat(month + "-01").strftime("%B").lower() in limitation
                            for _, month in missing)
            report.append(f"missing month named in answer limitation: {named_gap}")
            passed = passed and named_gap
    print(f"{case.name}: " + "; ".join(report))
    return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run the four questions with OpenAI and inspect model inputs")
    args = parser.parse_args()
    keywords = keyword_index_path(ROOT / "data/eia.sqlite3")
    passed = True
    for case in CASES:
        seen = EvidenceSeen()
        outcome, answer = None, ""
        if args.live:
            from scripts.monitoring import agent_run
            from scripts.rag_assistant.research_agent.agent import graph
            from scripts.rag_assistant.research_agent.runner import ask_local
            from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL

            with agent_run(os.getenv("RAG_ANSWER_MODEL") or ANSWER_MODEL) as run:
                answer = ask_local(graph.with_config(callbacks=[seen]), case.question, run).answer
                outcome = run.outcome
        with open_keyword_index(keywords) as (_, db):
            if not args.live:
                for publisher in case.publishers:
                    found, gaps = edition_openings(db, publisher, case.months)
                    seen.observe({ref: evidence_for_model(item) for ref, item in found.items()} | {"message": gaps})
            passed = check(case, db, seen, outcome=outcome, answer=answer) and passed
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
