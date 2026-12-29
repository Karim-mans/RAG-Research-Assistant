"""Graph data and the resources supplied for a single question."""

from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import date
from operator import add, or_
from pathlib import Path
from typing import Annotated

from chromadb import Collection
from langgraph.graph import MessagesState
from openai import OpenAI

from scripts.monitoring import AgentRun
from scripts.retrieval.corpus import SearchFilters


class State(MessagesState, total=False):
    trace: Annotated[list[str], add]
    evidence: Annotated[dict, or_]
    answer: str
    # The cited answer as a dict, or None (see SavedRun.cited).
    cited: dict | None


@dataclass(frozen=True)
class AgentContext:
    collection: Collection
    db_path: Path
    client: OpenAI | None
    run: AgentRun
    keywords: Path | None
    filters: SearchFilters | None
    # reranker(query, {ref: text}, *, top_n) -> (refs best first, billed search units or None):
    # rerank.rerank_passages (Cohere) in production, a pretend one in tests.
    reranker: Callable
    # SearchIndex.publishers: db_path is the full archive even on the public index.
    publishers: frozenset[str] | None = None
    # The scope check running alongside the first search (question_checks.start_scope_check), or None (off).
    scope: Future | None = None
    # The date the run assumes as today, stated in the system prompt; None means models.as_of_date() (tests).
    as_of: date | None = None
    # Whether a needs_detail verdict ends the run with a clarifying question: False once the visitor has replied to
    # one or chosen to skip it, so a run asks at most once.
    clarify: bool = True
    # Each month-tagged publisher's latest edition month on that date, stated in the system prompt.
    latest_editions: dict | None = None
    # Checked figures handed in to the run (figures.KINDS), stated in the system prompt and citable by ref.
    figures: tuple = ()
    # The publishers whose text may not be read now (scripts.sources.permissions.WithheldText), asked at each step.
    withheld: Callable[[], frozenset[str]] = frozenset
    # A briefing's question, whose statements are published beside their quotes: each quote is whole sentences
    # (prompts.SENTENCES), and a statement whose figures or dates its sources do not give goes back once to be corrected.
    briefing: bool = False
