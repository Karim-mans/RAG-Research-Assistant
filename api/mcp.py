"""The search-only MCP server: other people's AI assistants search the public archive and cite what it returns.

No model runs here. A caller's assistant sends a search request and gets back the passages the research agent would
be shown for it (scripts/retrieval/search.py, the one search policy), each with what it needs to cite the passage and
credit its publisher; that assistant reads them and writes the answer. The API mounts the server at /mcp over
Streamable HTTP (api/app.py), always on the public index.

Every call is screened and limited as a site question is: the query is length capped and its personal data masked
before the embedding and rerank calls, and the API limits each caller per minute and per day and stops every caller at
the global spend cap. A refused call gets a note saying why and when to try again, not an error.
"""

from contextlib import asynccontextmanager

from pydantic import BaseModel
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from scripts.monitoring import AgentRun
from scripts.rag_assistant.research_agent.utils.question_checks import MAX_QUESTION_CHARS, over_length
from scripts.retrieval import refs
from scripts.retrieval.index import searchable_publishers, serves
from scripts.retrieval.reader import NoPassage, NotServed, Reader
from scripts.retrieval.rerank import rerank_passages
from scripts.retrieval.search import SearchRequest, shown_passages
from scripts.security_patterns import evidence_for_model, has_instruction_override, redact_pii
from scripts.sources.permissions import is_withheld, withheld_note
from scripts.sources.publishers import SOURCE_IDS
from scripts.sources.registry import REGISTRY, missing_licence_fields, sources

from .sources import source_list

SEARCH_DESCRIPTION = (
    "Search an archive of official energy and economic releases from 2025 on: EIA's Today in Energy articles and "
    "Short-Term Energy Outlook, US (BLS) and UK (ONS) consumer price releases, Federal Reserve FOMC statements, "
    "minutes and projections, Bank of England interest rate statistics, Ofgem's energy price cap, House of Commons "
    "Library briefings and Clean Energy Wire news. Returns about five passages (more across several months), each "
    "a quotation from a publisher's release, with its ref, publisher, title, publication date, reference month where "
    "tagged, source link, licence and credit line. Quote the text as written, cite the source link, and credit the "
    "publisher with the credit line given. Narrow a search to one publisher with source_id, and to the editions "
    "reporting on given months with reference_months (YYYY-MM, at most six); list_publishers gives the source_id "
    "values. Search again with another query for more. Calls are limited per caller per minute and per day; a refused "
    "call returns no passages and a note saying when to try again.")
PUBLISHERS_DESCRIPTION = (
    "List the publishers in this archive of official energy and economic releases, with each one's source_id, what "
    "it covers, the latest publication date held, and the licence and credit line its passages carry. Use it to "
    "choose a source_id for search_archive. Passages are quotations from these publishers' releases; credit the "
    "publisher with its credit line. It counts against the same per-caller limits as search_archive.")
READ_DESCRIPTION = (
    "Read around a passage that search_archive returned, by its ref (such as P2164.page-1.3): the original paragraphs "
    "around it, or every row of the table a table passage comes from. Returns the reading with its own ref (the "
    "passage ref with -context or -table added), the same publisher, source link, licence and credit line as the "
    "passage, and the reference month where tagged. Quote it as written and credit the publisher. It counts against "
    "the same per-caller limits as search_archive.")
# The site's question cap: a search query is shorter than a question, so this only stops padded ones.
OVER_LENGTH = f"Please shorten the query to under {MAX_QUESTION_CHARS:,} characters and search again."
DECLINED = "This query was declined. Search with words about the releases you are looking for."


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


class Publisher(BaseModel):
    source_id: str
    publisher: str
    coverage: str | None
    licence: str
    credit: str
    latest_release: str | None  # the latest publication date the index holds


class Publishers(BaseModel):
    publishers: list[Publisher]
    notes: list[str] = []


def publisher_list(index, registry=REGISTRY, withheld=frozenset) -> Publishers:
    """The publishers the index serves, as the Sources page lists them (api/sources.py), with what each covers. Those
    whose text may not be read now (`withheld()`) are named in a note instead."""
    left_out = withheld()
    coverage = {entry["id"]: entry.get("coverage") for entry in sources(registry)}
    return Publishers(publishers=[
        Publisher(source_id=entry["id"], publisher=entry["publisher"], coverage=coverage[entry["id"]],
                  licence=entry["licence"], credit=entry["credit"], latest_release=entry["latest_release"])
        for entry in source_list(index, registry) if entry["id"] not in left_out],
        notes=[withheld_note(left_out)] if left_out else [])


def archive_search(index, collection, *, reranker=rerank_passages, registry=REGISTRY, withheld=frozenset):
    """A search over one index and its loaded collection: a request in, its shown passages out, through the search
    module alone, with the reranker the agent uses. A request for a publisher the index does not show, or
    holds nothing from yet, is answered with a note naming the valid ones, in registry order as list_publishers does.
    `withheld()` gives the publishers whose text may not be read now, asked during each call.
    """
    keywords, publishers = index.keywords, index.publishers
    entries = {entry["id"]: entry for entry in sources(registry)}

    def search(query: str, source_id: str | None = None, reference_months=()) -> SearchResults:
        # Replies the caller's assistant can act on, rather than errors it may retry unchanged.
        if over_length(query):
            raise Refused("screened", OVER_LENGTH)
        # The search module declines these too, but as an error; checked here so the call counts as screened.
        if has_instruction_override(query):
            raise Refused("screened", DECLINED)
        if source_id and source_id not in (searchable := searchable_publishers(keywords, publishers)):
            reason = (f"This archive holds no documents from {source_id!r} yet."
                      if source_id in SOURCE_IDS and serves(publishers, source_id) else
                      f"This archive has no publisher {source_id!r}.")
            left_out = withheld()
            valid = ", ".join(entry for entry in entries if entry in searchable and entry not in left_out)
            return SearchResults(passages=[], notes=[f"{reason} Valid source_id values: {valid}."])
        # A caller sends a search, not its question, so each search is ranked on its own query.
        # The agent searches with queries it wrote from a screened question; a caller's query arrives unscreened, so it
        # is screened here, before the embedding and rerank calls send it out.
        shown = shown_passages(collection, SearchRequest(redact_pii(query), source_id, tuple(reference_months)), keywords,
                               question="", multi_part=False, reranker=reranker, run=AgentRun("none"), withheld=withheld)
        if shown.declined:
            raise ToolError(" ".join([shown.declined, *shown.notes]))
        passages = [result(ref, source, entries) for ref, source in shown.passages.items()]
        return SearchResults(passages=[p for p in passages if p], notes=shown.notes)

    return search


def archive_reading(index, registry=REGISTRY, withheld=frozenset):
    """Reading around a passage of one index, by its ref, with the agent's own expansion (Reader.expand). Any passage
    the index serves can be read: the server keeps no record of what a caller was shown. The reader refuses a
    publisher the index leaves out, so a Bank of England minute is no more readable than a ref that names nothing.
    A publisher whose text may not be read now (`withheld()`) is refused with a note saying so.
    """
    entries = {entry["id"]: entry for entry in sources(registry)}

    def read(ref: str) -> SearchResults:
        ref = ref.strip()
        parsed = refs.parse(ref)
        if parsed is None:
            # Free text in place of a ref (a question, an instruction) is screened as a padded query would be.
            raise Refused("screened", f"{ref[:40]!r} is not a passage ref. Use the ref of a passage search_archive "
                                      "returned, such as P2164.page-1.3.")
        if parsed.expansion:
            return SearchResults(passages=[], notes=[f"{ref} is already a reading around a passage. Read around the "
                                                     f"passage it expands, {parsed.passage_ref}, instead."])
        reader = Reader(index.archive, index.keywords, index.without(withheld()).publishers)
        try:
            found = reader.expand(ref)
            # Again after the reading, which a series switched off meanwhile must not pass.
            left_out = withheld()
            if taken := {record["source_id"] for record in found.values() if is_withheld(record, left_out)}:
                raise NotServed(*taken)
        except (NoPassage, NotServed) as error:
            if getattr(error, "publisher", None) in withheld():
                return SearchResults(passages=[], notes=[withheld_note({error.publisher})])
            return SearchResults(passages=[], notes=[f"This archive has no passage {ref}. Use the ref of a passage "
                                                     "search_archive returned."])
        except ValueError as error:
            # Too long to read whole, or the archive no longer holds the passage's snapshot: the passage stands alone.
            return SearchResults(passages=[], notes=[f"{error} Quote the passage {ref} as search_archive returned it."])
        readings = [result(key, record, entries) for key, record in found.items()]
        return SearchResults(passages=[r for r in readings if r], notes=[])

    return read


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


class Refused(Exception):
    """A call turned away with a message for the caller's assistant: `outcome` is screened or capped."""

    def __init__(self, outcome: str, message: str):
        super().__init__(message)
        self.outcome = outcome


def run_now(request, kind, work):
    return work()


def mcp_server(search, publisher_info, read, call=run_now) -> MCPServer:
    """The MCP server around one search function (archive_search's), one publisher list (publisher_list's) and one
    reader (archive_reading's).

    Each tool's work runs through `call(request, kind, work)`, given the HTTP request (None in memory) and the tool's
    kind: the API's limits and event log (api/app.py). A call it or the work refuses (Refused) gets the message as an
    empty result with a note, not an error, which a caller's assistant might retry at once.
    """
    server = MCPServer("Energy and economic releases")

    def answer(ctx: Context, kind, work, empty):
        try:
            return call(ctx.request_context.request, kind, work)
        except Refused as refused:
            return empty(str(refused))

    @server.tool(description=SEARCH_DESCRIPTION)
    def search_archive(query: str, ctx: Context, source_id: str | None = None,
                       reference_months: list[str] | None = None) -> SearchResults:
        return answer(ctx, "search", lambda: search(query, source_id, tuple(reference_months or ())),
                      lambda note: SearchResults(passages=[], notes=[note]))

    @server.tool(description=PUBLISHERS_DESCRIPTION)
    def list_publishers(ctx: Context) -> Publishers:
        return answer(ctx, "publishers", publisher_info, lambda note: Publishers(publishers=[], notes=[note]))

    @server.tool(description=READ_DESCRIPTION)
    def read_around_passage(ref: str, ctx: Context) -> SearchResults:
        return answer(ctx, "expansion", lambda: read(ref), lambda note: SearchResults(passages=[], notes=[note]))

    return server


class McpEndpoint:
    """The server as the ASGI app of the API's /mcp route, over Streamable HTTP.

    The API's lifespan enters `running`: a mounted app's own lifespan never runs, and a session manager runs only
    once, so each lifespan (one per process, more in tests) gets a fresh one.

    Stateless with plain JSON replies: no tool calls back to the caller, so each request stands alone and a restart
    loses nothing. DNS rebinding protection is off: it guards servers on a private address, and this one is public,
    keyless and read-only behind the HTTPS proxy, whose host name would otherwise have to be listed here.
    """

    def __init__(self, search, publisher_info, read, call=run_now):
        self.server, self.app = mcp_server(search, publisher_info, read, call), None

    @asynccontextmanager
    async def running(self):
        self.app = self.server.streamable_http_app(
            stateless_http=True, json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
        async with self.server.session_manager.run():
            yield

    async def __call__(self, scope, receive, send):
        await self.app(scope, receive, send)
