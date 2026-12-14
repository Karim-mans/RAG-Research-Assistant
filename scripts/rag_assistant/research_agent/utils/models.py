"""The chat model that answers research questions."""

import os

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

load_dotenv()

ANSWER_MODEL = "gpt-6-luna"


def escalation_model():
    """The stronger model for a citation repair and for the retry after an investigation, or None (off).

    Escalation follows a failure only; the first attempt always uses the default model.
    """
    return os.getenv("RAG_ESCALATION_MODEL") or None


def set_escalation_model(name):
    """Set or clear the escalation model for this process; .env loaded later does not override it.

    Evals call this with None after loading .env: a run that escalated would otherwise still record the default
    answer_model, and runs would stop being comparable without showing it.
    """
    os.environ["RAG_ESCALATION_MODEL"] = name or ""


def set_scope_check(on):
    """Turn the scope check on or off for this process. Evals other than the quality gate turn it off, so they
    make no extra paid call per question; the API and the gate keep it, as they measure what a visitor gets."""
    os.environ["RAG_SCOPE_CHECK"] = "on" if on else "off"


llm = ChatOpenAI(
    model=ANSWER_MODEL,
    api_key=lambda: os.environ["OPENAI_API_KEY"],
    base_url="https://api.openai.com/v1",
    output_version="responses/v1",
    store=False,
    cache=False,
    include=["reasoning.encrypted_content"],
    # Reasoning counts toward this cap. A first search that lists several parts and months can run past
    # 1,800. Only the tokens used are billed.
    max_tokens=4000,
)
