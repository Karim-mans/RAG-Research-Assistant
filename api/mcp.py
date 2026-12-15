"""The search-only MCP server: other people's AI assistants search the public archive and cite what it returns.

No model runs here. A caller's assistant sends a search request and gets back the passages the research agent would
be shown for it (scripts/retrieval/search.py, the one search policy), each with what it needs to cite the passage and
credit its publisher; that assistant reads them and writes the answer. The API mounts the server at /mcp over
Streamable HTTP (api/app.py), always on the public index.
"""

from contextlib import asynccontextmanager

from pydantic import BaseModel
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from scripts.monitoring import AgentRun
from scripts.retrieval.index import serves
from scripts.retrieval.rerank import rerank_passages
from scripts.retrieval.search import SearchRequest, shown_passages
from scripts.security_patterns import evidence_for_model
from scripts.sources.registry import REGISTRY, missing_licence_fields, sources

SEARCH_DESCRIPTION = (
    "Search an archive of official energy and economic releases from 2025 on: EIA's Today in Energy articles and "
    "Short-Term Energy Outlook, US (BLS) and UK (ONS) consumer price releases, Federal Reserve FOMC statements, "
    "minutes and projections, Bank of England interest rate statistics, Ofgem's energy price cap, House of Commons "
    "Library briefings and Clean Energy Wire news. Returns about five passages (more across several months), each "
    "a quotation from a publisher's release, with its ref, publisher, title, publication date, reference month where "
    "tagged, source link, licence and credit line. Quote the text as written, cite the source link, and credit the "
    "publisher with the credit line given. Narrow a search to one publisher with source_id, and to the editions "
    "reporting on given months with reference_months (YYYY-MM, at most six). Search again with another query for more.")


class Passage(BaseModel):
    ref: str
    text: str
    publisher: str
    source_id: str
    title: str | None
    published_on: str | None
    reference_month: str | None
    url: str
    licence: str
    credit: str


class SearchResults(BaseModel):
    passages: list[Passage]
    notes: list[str]


def archive_search(index, collection, *, reranker=rerank_passages, registry=REGISTRY):
    """A search over one index and its loaded collection: a request in, its shown passages out, through the search
    module alone, with the reranker the agent uses. A request for a publisher the index does not show is refused.
    """
    keywords, publishers = index.keywords, index.publishers
    entries = {entry["id"]: entry for entry in sources(registry)}

    def search(query: str, source_id: str | None = None, reference_months=()) -> SearchResults:
        if source_id and not serves(publishers, source_id):
            raise ToolError(f"This archive does not serve {source_id!r}. "
                            f"Valid source_id values: {', '.join(sorted(publishers))}.")
        # A caller sends a search, not its question, so each search is ranked on its own query.
        shown = shown_passages(collection, SearchRequest(query, source_id, tuple(reference_months)), keywords,
                               question="", multi_part=False, reranker=reranker, run=AgentRun("none"))
        if shown.declined:
            raise ToolError(" ".join([shown.declined, *shown.notes]))
        passages = [result(ref, source, entries) for ref, source in shown.passages.items()]
        return SearchResults(passages=[p for p in passages if p], notes=shown.notes)

    return search


def result(ref, source, entries):
    """A shown passage as the answer model reads it (screened, without the model-written summary), with its credit.

    A passage the screen withholds whole is left out, as the answer model never sees it either.
    """
    view = evidence_for_model(source)
    if view is None:
        return None
    entry = entries.get(source["source_id"]) or {}
    if missing_licence_fields(entry):
        # Passages travel with their credit line or not at all.
        raise ValueError(f"The source registry has no licence and credit line for {source['source_id']}.")
    return Passage(ref=ref, text=view["text"], publisher=entry.get("publisher") or source["source_id"],
                   source_id=source["source_id"], title=view.get("title"), published_on=view.get("published_on"),
                   reference_month=view.get("reference_period"), url=source["canonical_url"],
                   licence=entry["licence"], credit=entry["credit"])


def mcp_server(search) -> MCPServer:
    """The MCP server around one search function (archive_search's)."""
    server = MCPServer("Energy and economic releases")

    @server.tool(description=SEARCH_DESCRIPTION)
    def search_archive(query: str, source_id: str | None = None,
                       reference_months: list[str] | None = None) -> SearchResults:
        return search(query, source_id, tuple(reference_months or ()))

    return server


class McpEndpoint:
    """The server as the ASGI app of the API's /mcp route, over Streamable HTTP.

    The API's lifespan enters `running`: a mounted app's own lifespan never runs, and a session manager runs only
    once, so each lifespan (one per process, more in tests) gets a fresh one.

    Stateless with plain JSON replies: no tool calls back to the caller, so each request stands alone and a restart
    loses nothing. DNS rebinding protection is off: it guards servers on a private address, and this one is public,
    keyless and read-only behind the HTTPS proxy, whose host name would otherwise have to be listed here.
    """

    def __init__(self, search):
        self.server, self.app = mcp_server(search), None

    @asynccontextmanager
    async def running(self):
        self.app = self.server.streamable_http_app(
            stateless_http=True, json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
        async with self.server.session_manager.run():
            yield

    async def __call__(self, scope, receive, send):
        await self.app(scope, receive, send)
