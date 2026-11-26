"""Answer a research question with a LangGraph agent and the indexed article evidence."""

import argparse
import os
import json

import chromadb
from dotenv import load_dotenv
from openai import APIConnectionError, APIStatusError

from scripts.ingestion.storage import ROOT
from scripts.monitoring import agent_run
from scripts.retrieval.rerank import RerankError

from .agent import graph
from .utils.models import ANSWER_MODEL


def main():
    # The CLI runs the same research → review → investigate graph as Studio.
    from scripts.investigator.agent import agent as investigator
    from .studio import pipeline

    parser = argparse.ArgumentParser(prog="uv run python -m scripts.research_agent", description=__doc__)
    parser.add_argument("question")
    parser.add_argument("--reference-answer", help="Reference for scoring correctness on this question.")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    try:
        with agent_run(os.getenv("RAG_ANSWER_MODEL") or ANSWER_MODEL) as run:
            result = pipeline(graph, investigator, run).invoke(
                {"question": args.question, "reference_answer": args.reference_answer})
    except RerankError as error:
        parser.exit(1, f"{error}\n")
    except ValueError as error:
        parser.error(str(error))
    except chromadb.errors.NotFoundError:
        parser.exit(1, "Run uv run python -m scripts.indexing to build the article index first.\n")
    except APIStatusError as error:
        parser.exit(1, f"OpenAI request failed (HTTP {error.status_code}, {error.code}).\n")
    except APIConnectionError:
        parser.exit(1, "Could not connect to the OpenAI API.\n")
    print(f"Run ID: {result['run_id']}", *result["trace"], "", result["answer"], sep="\n")
    print(json.dumps(result["review"], ensure_ascii=False, indent=2))
