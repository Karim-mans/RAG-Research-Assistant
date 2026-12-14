"""The chat model that answers research questions."""

from datetime import date
import os

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

from scripts.gateway import openai_endpoint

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


def set_as_of(day=None):
    """Pin the date every run in this process assumes as today: the given one, else today's.

    An evaluation pins the date its references assume, so a question about "now" means the same edition in every
    run, and pins today's otherwise, so a run that crosses midnight keeps one date.
    """
    os.environ["RAG_AS_OF"] = (day or date.today()).isoformat()


def as_of_date(day=None):
    """The date a run assumes as today: the one given (a date or YYYY-MM-DD), else the pinned one, else today."""
    day = day or os.getenv("RAG_AS_OF")
    if not day:
        return date.today()
    return day if isinstance(day, date) else date.fromisoformat(day)


def chat_model(env=os.environ):
    """The answer model, called at OpenAI or, with RAG_GATEWAY_URL set, through the gateway (scripts/gateway.py)."""
    base_url, key_setting = openai_endpoint(env)
    return ChatOpenAI(
        model=ANSWER_MODEL,
        api_key=lambda: os.environ[key_setting],
        base_url=base_url,
        output_version="responses/v1",
        store=False,
        cache=False,
        include=["reasoning.encrypted_content"],
        # Reasoning counts toward this cap. A first search that lists several parts and months can run past
        # 1,800. Only the tokens used are billed.
        max_tokens=4000,
        # Each reply's headers carry the gateway's cost of the call (read in nodes.decide and the scope check).
        include_response_headers=True,
    )


llm = chat_model()
