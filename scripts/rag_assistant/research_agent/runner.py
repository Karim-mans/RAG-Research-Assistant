"""Prepare one question, run the graph and collect its answer."""

import os

import chromadb
from langchain_core.messages import HumanMessage

from scripts.indexing.embeddings import COLLECTION, article_embedder
from scripts.ingestion.storage import ROOT
from scripts.monitoring import agent_run
from scripts.retrieval.keyword import keyword_index_path
from scripts.retrieval.rerank import rerank_passages
from scripts.security_patterns import has_instruction_override, redact_pii

from .agent import graph
from .utils.citations import INSUFFICIENT
from .utils.models import ANSWER_MODEL
from .utils.objects import CitedAnswer, ResearchAnswer
from .utils.states import AgentContext
from .utils.tools import executed_calls


def ask(question, collection, db_path, client=None, model=None, *, filters=None):
    """Run a bounded research graph and return tool events and retrieval scores."""
    model = model or os.getenv("RAG_ANSWER_MODEL") or ANSWER_MODEL
    with agent_run(model) as run:
        return _ask(graph, question, collection, db_path, run, client=client, filters=filters)


def local_collection(chroma_dir=None):
    chroma = chromadb.PersistentClient(path=str(chroma_dir or ROOT / "data/chroma"))
    return chroma.get_collection(COLLECTION, embedding_function=article_embedder())

def ask_local(graph, question, run, *, collection=None, archive=None):
    """Use the repository's existing article index for a CLI or Studio question."""
    if not os.getenv("OPENAI_API_KEY"):
        run.outcome = "configuration_error"
        raise ValueError("Set OPENAI_API_KEY in the project .env or environment.")
    try:
        if collection is None:
            collection = local_collection(archive.parent / "chroma") if archive else local_collection()
    except chromadb.errors.NotFoundError:
        run.outcome = "missing_index"
        raise
    return _ask(graph, question, collection, archive or ROOT / "data/eia.sqlite3", run)


def _ask(graph, question, collection, db_path, run, *, client=None, filters=None):
    model = run.model
    if not question.strip():
        run.outcome = "invalid_input"
        raise ValueError("Enter a research question.")
    if has_instruction_override(question):
        run.outcome = "security_decline"
        return ResearchAnswer(model, "Please ask a question about the indexed sources.", ["Question declined."], run.run_id)
    question = redact_pii(question)
    if not collection.count():
        run.outcome = "empty_index"
        return ResearchAnswer(model, INSUFFICIENT, ["The collection is empty."], run.run_id)
    keywords = keyword_index_path(db_path) if db_path.is_file() else None
    if keywords is not None and not keywords.is_file():
        keywords = None

    context = AgentContext(collection, db_path, client, run, keywords, filters, rerank_passages)
    result = graph.invoke({"messages": [HumanMessage(content=question)]}, context=context)
    calls = [executed for message in result["messages"] for call in getattr(message, "tool_calls", None) or []
             for executed in executed_calls(call)]
    cited = result.get("cited")
    return ResearchAnswer(model, result["answer"], result["trace"], run.run_id, calls,
                          CitedAnswer(**cited) if cited else None)
