"""The API's settings, read once from the environment at start-up.

RAG_API_INDEX chooses the index: "public" on the server (no Bank of England passages), "full" locally.
RAG_API_RUN_STORE is the SQLite file for visitors' runs; it is kept apart from the runs under data/.
RAG_API_MAX_RUNS caps the questions answered at once; one process holds one Chroma index and answers on threads.
"""

from dataclasses import dataclass
import os
from pathlib import Path

from scripts.ingestion.storage import ROOT
from scripts.retrieval.index import INDEXES

# Beside the API's code and ignored by git, so a local run never writes into data/.
DEFAULT_RUN_STORE = ROOT / "api" / "runs" / "runs.sqlite3"


@dataclass(frozen=True)
class Settings:
    run_store: Path = DEFAULT_RUN_STORE
    index: str = "full"
    max_runs: int = 2

    def __post_init__(self):
        if self.index not in INDEXES:
            raise ValueError(f"RAG_API_INDEX must be one of: {', '.join(INDEXES)}; got {self.index!r}.")
        if self.max_runs < 1:
            raise ValueError("RAG_API_MAX_RUNS must be at least 1.")


def from_environment(env=os.environ) -> Settings:
    return Settings(run_store=Path(env.get("RAG_API_RUN_STORE") or DEFAULT_RUN_STORE).expanduser(),
                    index=env.get("RAG_API_INDEX") or "full",
                    max_runs=int(env.get("RAG_API_MAX_RUNS") or 2))
