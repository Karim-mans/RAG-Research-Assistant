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
