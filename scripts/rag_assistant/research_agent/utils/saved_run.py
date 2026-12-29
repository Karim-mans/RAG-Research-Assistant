"""The saved run: what one research-agent run leaves on disk, and the one place that writes and reads it.

The live assistant and the answer-quality collector save the same record. Keys keep the names earlier runs used
(`actual_answer`, `context`, `model_contexts`, `model_calls` as a count), so every run already in data/ loads.
"""

from dataclasses import asdict, dataclass, field, fields
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.ingestion.storage import ROOT

from .objects import CitedAnswer

# Where the answer evaluation saves its runs, and where the investigator looks for a run that is not live.
RUN_DIR = ROOT / "data" / "answer-eval"


@dataclass
class SavedRun:
    # The three fields every saved row has had; the rest are empty in rows saved before they existed.
    run_id: str
    question: str
    actual_answer: str
    answer_model: str | None = None
    outcome: str | None = None
    # The cited answer as a dict, or None for a refusal, a citation failure, a declined question or an empty index.
    cited: dict | None = None
    # The claims left out of the answer because their sources do not give a number, unit or date they state:
    # [{"statement", "missing"}] (see wording.held_claims). None, and left out of the row, when there were none.
    left_out: list[dict] | None = None
    # A briefing's question: the claims that check sent back for one correction, in the same form, whatever came of them.
    # None, and left out of the row, when there were none.
    sent_back: list[dict] | None = None
    # The case ID in an evaluation; the run ID otherwise.
    id: str | None = None
    trace: list[str] = field(default_factory=list)
    # Each shown passage once, as `[REF] {passage JSON}`, in the order the model first saw it, and any notes.
    context: list = field(default_factory=list)
    # None means the run did not record it; an empty list or mapping is a recorded observation.
    # Every tool call the graph executed, in order, with its screened arguments.
    tool_calls: list[dict] | None = None
    # The refs sent to each answer-model call, keyed call-1, call-2, ...
    model_contexts: dict | None = None
    # Each search's candidates, ranks and cutoffs, keyed by search ID. Searches since 2026-12-14 also record
    # `seconds`: total, keyword, vector and rerank (keyword None without a keyword index).
    searches: dict | None = None
    retrievals: int | None = None
    # A count of answer-model calls. Some early exports saved detailed call records here instead.
    model_calls: int | dict | None = None
    calls_with_usage: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    # Why the run used the escalation model: citation_repair (that call only) or retry (every call); None, and
    # left out of the row, if not.
    escalated: str | None = None
    # The scope check: verdict (in_scope, out_of_scope, failed or timed_out), its own tokens and seconds, and a
    # failure's error type. Its call is counted in model_calls, the token totals and model_call_log. None, and left out
    # of the row, when the check did not run (a question refused earlier, or the check turned off).
    scope_check: dict | None = None
    # A run that asked the visitor for a missing detail (outcome needs_detail): the kind of detail, such as place.
    detail_kind: str | None = None
    # A run that continued after a clarifying question: the visitor's reply, screened and redacted like a question.
    detail_reply: str | None = None
    # One record per answer-model call, in order: model, seconds, input, output and cached tokens, and since
    # 2026-12-14 the dollars the gateway reported (each None if unreported).
    model_call_log: list[dict] | None = None
    # The run's reranks, query embeddings and model calls that were never answered (models.AnswerHttpClient), in order:
    # kind, model, cost_usd and cost_source (gateway, estimate or None when not priced). None, and left out of the row,
    # in runs saved before 2026-12-14.
    service_call_log: list[dict] | None = None
    rerank_model: str | None = None
    rerank_calls: int | None = None
    rerank_search_units: float | None = None
    rerank_ms: float | None = None
    archive: str | None = None
    # The named index that answered (see scripts.retrieval.index); absent for a run on the default index.
    index: str | None = None
    elapsed_seconds: float | None = None
    # The date the run assumed as today (YYYY-MM-DD), stated in the agent's prompt; None in runs saved before
    # 2026-12-14, which assumed nothing and are left without the key.
    as_of: str | None = None
    # The publication-date cutoff (YYYY-MM-DD) the run searched within (SearchFilters.published_through): a retry
    # and the investigator keep to it. None, and left out of the row, for a run without one.
    cutoff: str | None = None
    # Checked figures handed in to the run (figures.CheckedFigure, ObservedFigure or ComputedFigure as dicts), for an
    # investigation of a forecast change or a briefing's question; a retry is given them again. None, and left out of
    # the row, for any other run.
    figures: list[dict] | None = None
    # The publishers the run could not read because one of EIA's data series was off the site, at its start or later.
    # None, and left out of the row, for any other run.
    withheld: list[str] | None = None
    # The publishers whose text the run's index served, which its investigator could read too. If one stops being public,
    # this tells the runs that may rest on its text (api/answer.py). None, and left out of the row, for a run on the full
    # index or saved before 2026-12-23.
    publishers: list[str] | None = None
    # Live review only: the reference to grade against, and for a retry the earlier run and the investigator's hint.
    expected_answer: str | None = None
    retry_of: str | None = None
    retry_hint: str | None = None
    # Keys a caller adds about the question rather than the run, such as a benchmark case's split and kind.
    labels: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.id is None:
            self.id = self.run_id

    @classmethod
    def from_row(cls, row: dict) -> "SavedRun":
        """Read a saved row. Fields a run saved before they existed stay empty; unknown keys become labels."""
        names = {f.name for f in fields(cls)} - {"labels"}
        return cls(**{k: v for k, v in row.items() if k in names},
                   labels={k: v for k, v in row.items() if k not in names})

    def to_row(self) -> dict:
        row = asdict(self)
        # Live runs never had the retry fields unless they were retries, an index unless one was named, nor
        # `escalated` unless they escalated, nor a scope check or a date before they existed; keep their rows as they were.
        for key in ("retry_of", "retry_hint", "index", "escalated", "scope_check", "as_of", "cutoff", "figures", "service_call_log",
                    "detail_kind", "detail_reply", "withheld", "publishers", "left_out", "sent_back"):
            if row[key] is None:
                del row[key]
        labels = row.pop("labels")
        return {**row, **labels}

    def passages(self) -> dict:
        """The shown passages by ref."""
        return saved_passages(self.context)

    def cited_answer(self) -> CitedAnswer | None:
        return CitedAnswer(**self.cited) if self.cited else None

    def graph_result(self) -> dict:
        """The answer as the graphs return it."""
        return {"model": self.answer_model, "answer": self.actual_answer, "trace": list(self.trace),
                "run_id": self.run_id, "tool_calls": list(self.tool_calls or []), "cited": self.cited}


def saved_passages(context) -> dict:
    """{ref: passage} from a saved context: `[REF] {passage JSON}` lines or passage dicts. Notes are skipped."""
    passages = {}
    for entry in context:
        if isinstance(entry, dict):
            ref = entry.get("ref") or entry.get("passage_id")
            passage = entry
        elif isinstance(entry, str) and entry.startswith("["):
            ref, _, payload = entry.partition("]")
            try:
                passage = json.loads(payload)
            except ValueError:
                continue
        else:
            continue
        if isinstance(ref, str) and isinstance(passage, dict) and isinstance(passage.get("text"), str):
            passages[ref.strip().strip("[]")] = passage
    return passages


def read_rows(path):
    with path.open(encoding="utf-8") as file:
        rows = [json.loads(line) for line in file if line.strip()]
    if not rows:
        raise ValueError(f"No rows in {path}.")
    return rows


def write_rows(path, rows):
    """Replace the file in one step, so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / path.name
        with staged.open("w", encoding="utf-8") as file:
            for row in rows:
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
        staged.replace(path)


def read_saved_runs(path: Path) -> list[SavedRun]:
    return [SavedRun.from_row(row) for row in read_rows(path)]


def write_saved_runs(path: Path, runs) -> None:
    write_rows(path, [run.to_row() for run in runs])


def load_saved_run(path: Path, run_id: str) -> SavedRun:
    for run in read_saved_runs(path):
        if run.run_id == run_id:
            return run
    raise KeyError(f"Run {run_id!r} was not found in {path}")
