"""Callable LangChain tools used by the research graph."""

from typing import NamedTuple

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from scripts.retrieval import refs
from scripts.retrieval.corpus import page_table_passages
from scripts.retrieval.index import searchable_publishers, served_without, serves
from scripts.retrieval.keyword import open_catalog
from scripts.retrieval.reader import Reader
from scripts.retrieval.search import SearchRequest, evidence_record, shown_passages
from scripts.sources.publishers import SOURCE_IDS

from .citations import cite
from .objects import Finish, Plan, Read, Search, WorkbookCells


class EvidenceResult(NamedTuple):
    event: str
    found: dict | None = None
    message: str | None = None


@tool(args_schema=Search)
def search_articles(config: RunnableConfig, **fields) -> EvidenceResult:
    """Search passages by keywords and meaning, optionally within one publisher or the editions for given months."""
    return search_archive(config, Search(**fields))


# Each part is its own search and counts toward the agent's search budget, so one step or more stays for reading.
MAX_PARTS = 3


@tool("search_articles", args_schema=Plan, description=(
    "Search passages for each part of the question separately. Each part is searched by keywords and meaning, "
    "optionally within one publisher or the editions for given months."))
def plan_searches(parts: list[Search], config: RunnableConfig) -> EvidenceResult:
    return search_parts(config, parts)


def search_parts(config, parts):
    """Run the first step's parts as separate searches, so one part cannot crowd another out of the results."""
    if not parts:
        return EvidenceResult("Search needs at least one part.")
    run = config["configurable"]["research_context"].run
    run.multi_part = len(parts) > 1
    results = []
    for number, part in enumerate(parts[:MAX_PARTS], 1):
        if number > 1:
            run.retrievals += 1  # the search node counted the first part
        results.append(search_archive(config, Search.model_validate(part)))
    found = {ref: source for result in results for ref, source in (result.found or {}).items()}
    notes = [f"Part {n}: {r.message}" for n, r in enumerate(results, 1) if r.message]
    if len(parts) > MAX_PARTS:
        notes.append(f"Only the first {MAX_PARTS} parts were searched.")
    return EvidenceResult(" | ".join(r.event for r in results), found or None, " ".join(notes) or None)


def search_archive(config, request):
    """Run one search request through the search module and file its log entry under this step's search."""
    ctx = config["configurable"]["research_context"]
    state = config["configurable"]["research_state"]
    question = next((m.content for m in reversed(state["messages"])
                     if isinstance(m, HumanMessage) and isinstance(m.content, str)), "")
    key = f"search-{ctx.run.retrievals}"
    # The publisher enum lists every archive publisher. The public index leaves some out (boe, but not boe_database),
    # and one awaiting its first collection has no documents yet. The search module answers an unknown ID, and one whose
    # text is withheld now. Only publishers with documents are named: the index also credits EIA's data API.
    withheld = ctx.withheld()
    if request.source_id in SOURCE_IDS and request.source_id not in withheld:
        searchable = searchable_publishers(ctx.keywords, ctx.publishers)
        if request.source_id not in searchable:
            ctx.run.turned_away.append(request.source_id)
            reason = (f"This index holds no documents from {request.source_id} yet."
                      if serves(ctx.publishers, request.source_id) else f"This index does not serve {request.source_id}.")
            valid = ", ".join(sorted(p for p in searchable if p not in withheld))
            return EvidenceResult("Search needs a different publisher.",
                                  message=f"{reason} Valid source_id values: {valid}.")
    try:
        shown = shown_passages(ctx.collection, SearchRequest(request.query, request.source_id,
                                                             tuple(request.reference_months)),
                               ctx.keywords, ctx.filters, question=question, multi_part=ctx.run.multi_part,
                               reranker=ctx.reranker, run=ctx.run, withheld=ctx.withheld)
    except Exception as error:
        # A search that fails after the open-search nudge is still saved with the run.
        if getattr(error, "search_log", None) is not None:
            ctx.run.searches[key] = error.search_log
        raise
    message = " ".join(shown.notes) or None
    if shown.declined:
        return EvidenceResult(shown.declined, message=message)
    ctx.run.searches[key] = shown.log
    scores = ", ".join(shown.scores.values())
    return EvidenceResult(f"Search → Cohere: {scores}" if scores else "Search → no matches", shown.passages, message=message)


def shown_source(config, ref):
    """The reader of this run's index and the search result a read starts from (only shown refs can be read)."""
    ctx = config["configurable"]["research_context"]
    source = config["configurable"]["research_state"]["evidence"][ref]
    cutoff = ctx.filters.published_through if ctx.filters else None
    publishers = served_without(ctx.publishers, ctx.withheld())
    return Reader(ctx.db_path, ctx.keywords, publishers, published_through=cutoff), source


@tool(args_schema=Read)
def read_context(ref: str, config: RunnableConfig) -> EvidenceResult:
    """Read the original paragraphs around a search result ref, or every row of the table a table passage is from."""
    reader, source = shown_source(config, ref)
    return EvidenceResult(f"read_context for {ref}", reader.expand(ref, source))


@tool(args_schema=WorkbookCells)
def read_workbook_cells(ref: str, sheet: str, ranges: list[str], config: RunnableConfig) -> EvidenceResult:
    """Read up to four A1 ranges on one sheet of the retrieved workbook. Include supporting labels, units, and dates."""
    reader, source = shown_source(config, ref)
    if source.get("evidence_type") != "workbook":
        # A cells expansion is itself a reading; its workbook is read through the passage it expands.
        raise ValueError("Choose a retrieved workbook and one to four cell ranges.")
    run = config["configurable"]["research_context"].run
    cells = reader.cells(ref, sheet, ranges)
    return EvidenceResult(f"read_workbook_cells for {ref}", {refs.expansion_ref(ref, refs.CELLS, run.retrievals - 1): cells})


def page_table_lookup(ctx, found):
    """page_tables for the citation check: a cited PDF page's table passages, read from the index's keyword catalog.

    A table value quoted from a page's dotted row then cites the table passage holding that row. Each page is read
    once per check and kept in found ({page ref: {ref: record}}); the catalog is the index's own, so it never holds a
    publisher the index leaves out.
    """
    def tables(ref, source):
        if ref not in found:
            found[ref] = {}
            if (ctx.keywords and ctx.keywords.is_file() and source.get("section")
                    and serves(ctx.publishers, source.get("source_id"))):
                with open_catalog(ctx.keywords) as (_, db):
                    found[ref] = {refs.passage_ref(passage.id): evidence_record(passage)
                                  for passage in page_table_passages(db, source["snapshot_id"], source["section"])}
        return found[ref]
    return tables


def render_finish(config, draft):
    """The draft, its cited answer, and the table passages a citation moved to that no search or read returned."""
    sources = config["configurable"]["research_state"]["evidence"]
    found = {}
    cited = cite(draft, sources, page_table_lookup(config["configurable"]["research_context"], found))
    moved = {ref: table for tables in found.values() for ref, table in tables.items()
             if cited and ref in cited.sources and ref not in sources}
    return draft, cited, moved


@tool(args_schema=Finish)
def finish_answer(config: RunnableConfig, **fields):
    """Submit cited factual claims, or abstain when evidence is insufficient."""
    return render_finish(config, Finish(**fields))


TOOLS = [search_articles, read_context, read_workbook_cells, finish_answer]
BY_NAME = {item.name: item for item in TOOLS}
# The first step must search, and it searches each part of the question separately.
FIRST_TOOLS = [plan_searches if item is search_articles else item for item in TOOLS]


def executed_calls(call):
    """The searches a tool call ran: a first-step plan becomes one search_articles call per part."""
    if call["name"] == "search_articles" and "parts" in call["args"]:
        return [{"name": "search_articles", "args": part} for part in call["args"]["parts"][:MAX_PARTS]]
    return [{"name": call["name"], "args": call["args"]}]
