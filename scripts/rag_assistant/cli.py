"""Answer a research question with the full assistant: research, review, and investigation of a failed answer."""

import argparse
import json

import chromadb
from dotenv import load_dotenv
from langsmith import tracing_context
from openai import APIConnectionError, APIStatusError

from scripts.ingestion.storage import ROOT
from scripts.retrieval.rerank import RerankError

from .research_agent.agent import graph


def main():
    # The CLI runs the same research → review → investigate graph as Studio.
    from .investigator_agent.agent import agent as investigator
    from .graph import pipeline

    parser = argparse.ArgumentParser(prog="uv run python -m scripts.rag_assistant", description=__doc__)
    parser.add_argument("question")
    parser.add_argument("--reference-answer", help="Reference for scoring correctness on this question.")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    try:
        # The same tracing boundary as Studio: questions and references stay out of automatic traces.
        with tracing_context(enabled=False, parent=False):
            result = pipeline(graph, investigator).invoke(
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
    if first := result.get("first_attempt"):
        stage = first["investigation"]["diagnosis"]["stage"]
        print(f"First attempt {first['run_id']} failed review ({stage}). Retried with: {first['hint']}", "", sep="\n")
    if kept := result.get("kept_first"):
        what = f"failed ({kept['retry_error']})" if kept.get("retry_error") else "found no answer"
        print(f"The retry {kept['retry_run_id']} {what}, so this is the first attempt's answer.", "", sep="\n")
    print(f"Run ID: {result['run_id']}", *result["trace"], "", result["answer"], sep="\n")
    print(json.dumps(result["review"], ensure_ascii=False, indent=2))
    if first:
        print("First attempt:", json.dumps(first, ensure_ascii=False, indent=2), sep="\n")
