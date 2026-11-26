"""Graph data and the resources supplied for a single question."""

from dataclasses import dataclass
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


@dataclass(frozen=True)
class AgentContext:
    collection: Collection
    db_path: Path
    client: OpenAI | None
    run: AgentRun
    keywords: Path | None
    filters: SearchFilters | None
