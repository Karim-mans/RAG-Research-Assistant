"""The API's settings, read once from the environment at start-up.

RAG_API_INDEX chooses the index: "public" on the server (no Bank of England passages), "full" locally.
RAG_API_RUN_STORE is the SQLite file for visitors' runs; it is kept apart from the runs under data/.
RAG_API_MAX_RUNS caps the questions answered at once; one process holds one Chroma index and answers on threads.
RAG_API_EVENT_STORE is the SQLite file of question events for the dashboard (api/events.py), apart from the archive;
by default events.sqlite3 beside the run store.
RAG_API_VISITOR_KEY is the secret that keys anonymised visitor IDs (api/visitors.py); it belongs in the server's
secrets, never in a file in the repo. The public index refuses to start without it; on the full index (local use)
each process makes its own, so IDs then last only until a restart.
RAG_API_BUNDLE_ROOT serves the public index from the bundle activated there (scripts/deploy), never from data/, and is
required with the public index; RAG_API_ARCHIVE is then the full archive on the private disk, which lookups by
reference read.
RAG_API_PUBLIC_DIR is the public folder the web server hands out (scripts/deploy/publish.py), whose forecast files the
API then reads, so it checks an investigation against what the visitor sees; unset, it reads the bundle's own.
RAG_API_DASHBOARD_PASSWORD is the dashboard's password (api/dashboard.py), held in the server's secrets; unset, the
dashboard refuses every request.
RAG_API_SPEND_CAP_USD is the global daily spend cap in dollars (api/spend.py), $2 by default.
RAG_API_MCP_PER_MINUTE and RAG_API_MCP_PER_DAY limit each caller of the MCP server (api/mcp.py): 10 calls a minute
and 100 a day by default.
RAG_API_EXAMPLE_ANSWER is the share ID of the cited answer the Research Assistant page shows as its worked example; unset, it shows none.
"""

from dataclasses import dataclass, field
import os
from pathlib import Path

from scripts.ingestion.storage import ROOT
from scripts.retrieval.index import INDEXES
from scripts.retrieval.keyword import ARCHIVE

from .spend import DAILY_SPEND_CAP_USD

# Each MCP caller's limits, agreed on 2026-12-14.
MCP_PER_MINUTE = 10
MCP_PER_DAY = 100

# Beside the API's code and ignored by git, so a local run never writes into data/.
DEFAULT_RUN_STORE = ROOT / "api" / "runs" / "runs.sqlite3"


@dataclass(frozen=True)
class Settings:
    run_store: Path = DEFAULT_RUN_STORE
    index: str = "full"
    max_runs: int = 2
    event_store: Path | None = None
    visitor_key: str | None = field(default=None, repr=False)
    bundle_root: Path | None = None
    public_dir: Path | None = None
    archive: Path = ARCHIVE
    example_answer: str | None = None
    dashboard_password: str | None = field(default=None, repr=False)
    spend_cap_usd: float = DAILY_SPEND_CAP_USD
    mcp_per_minute: int = MCP_PER_MINUTE
    mcp_per_day: int = MCP_PER_DAY

    def __post_init__(self):
        if self.event_store is None:
            object.__setattr__(self, "event_store", Path(self.run_store).parent / "events.sqlite3")
        # Checked here so a wrong setting stops the API at start-up rather than at the first question.
        if self.index not in INDEXES:
            raise ValueError(f"RAG_API_INDEX must be one of: {', '.join(INDEXES)}; got {self.index!r}.")
        if not self.spend_cap_usd > 0:
            raise ValueError("RAG_API_SPEND_CAP_USD must be a number of dollars above 0.")
        if self.mcp_per_minute < 1 or self.mcp_per_day < 1:
            raise ValueError("RAG_API_MCP_PER_MINUTE and RAG_API_MCP_PER_DAY must be at least 1.")
        if self.max_runs < 1:
            raise ValueError("RAG_API_MAX_RUNS must be at least 1.")
        # The public site counts returning visitors and limits each one per day, so its IDs must outlive a restart.
        if self.index == "public" and not self.visitor_key:
            raise ValueError("RAG_API_VISITOR_KEY must be set when serving the public index.")
        # The daily run rebuilds the public index under data/ before its checks, so serving it from there would show
        # visitors a run that has not passed them; only an activated bundle changes what is served.
        if self.index == "public" and not self.bundle_root:
            raise ValueError("The public index is served only from a bundle: set RAG_API_BUNDLE_ROOT.")
        if self.bundle_root and self.index != "public":
            raise ValueError("A bundle holds the public index: set RAG_API_INDEX=public with RAG_API_BUNDLE_ROOT.")


def from_environment(env=os.environ) -> Settings:
    """The settings, with the defaults above for any variable that is unset or empty."""
    given = {"run_store": env.get("RAG_API_RUN_STORE"), "index": env.get("RAG_API_INDEX"),
             "max_runs": env.get("RAG_API_MAX_RUNS"), "event_store": env.get("RAG_API_EVENT_STORE"),
             "visitor_key": env.get("RAG_API_VISITOR_KEY"), "bundle_root": env.get("RAG_API_BUNDLE_ROOT"),
             "public_dir": env.get("RAG_API_PUBLIC_DIR"),
             "archive": env.get("RAG_API_ARCHIVE"), "example_answer": env.get("RAG_API_EXAMPLE_ANSWER"),
             "dashboard_password": env.get("RAG_API_DASHBOARD_PASSWORD"),
             "spend_cap_usd": env.get("RAG_API_SPEND_CAP_USD"), "mcp_per_minute": env.get("RAG_API_MCP_PER_MINUTE"),
             "mcp_per_day": env.get("RAG_API_MCP_PER_DAY")}
    given = {key: value for key, value in given.items() if value}
    for path in ("run_store", "event_store", "bundle_root", "public_dir", "archive"):
        if path in given:
            given[path] = Path(given[path]).expanduser()
    for count in ("max_runs", "mcp_per_minute", "mcp_per_day"):
        if count in given:
            given[count] = int(given[count])
    if "spend_cap_usd" in given:
        given["spend_cap_usd"] = float(given["spend_cap_usd"])
    return Settings(**given)
