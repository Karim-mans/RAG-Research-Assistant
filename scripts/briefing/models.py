"""The night's real models: what `make_models` gives night.py's `Models`, each call metered against the night's spend.

Picking, writing, checking and repair are one call each to the answer model (ANSWER_MODEL) through OpenAI's Responses
API, asking for at most their stage's MAX_OUTPUT_TOKENS. They share one metered client for the night
(explanations.metered_client), which reserves each request from the night's spend before it is sent, from the
request's model and max_output_tokens, and settles it from the usage the reply reports, and waits at most
TIMEOUT_SECONDS for an answer (a call that times out keeps its reservation). So a call that could pass its step's plan
is refused unsent, and a step costs what its calls cost. The client never retries: a call the provider fails is sent
again only as a new paid step (money.NightSpend.tried). An answer the provider did not finish (the model's reasoning
counts towards its output limit, so one can be cut off before its first word) is paid for and raises UnreadableAnswer,
which says so.

Research is the Research Assistant as the prepared explanations call it: the night's index and withheld publishers,
the same metered client, and the night's metered collection (explanations.MeteredCollection), but with the briefing's
own reranker (money.briefing_reranker), which sends each search once and so reserves one search unit, not three.

The collection is opened as the explanations open it (scripts/daily/run.py: Steps.explanations): in place, with the
article embedder, not through local_collection: that reads a collection with unflushed vectors from a private copy,
which is refused past 256 MB, far less than the public collection.

The night records `name` (ANSWER_MODEL) as the model, not the dated snapshot a reply names: the name is part of what
each paid step's reuse key holds (night.py), so it must be known before any call, and a reused answer has no reply.

Nothing here is called in production until Karim turns the trial nights on (`site.sh briefing-trials-on`; Steps.paid_models
in scripts/daily/run.py), or after a trial is over while publishing is off (trials.py).
"""

import chromadb

from scripts.daily.explanations import MeteredCollection, metered_client
from scripts.indexing.embeddings import article_embedder
from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL

from . import checking, money, picking, research, writing
from .night import Models
from .screening import UnreadableAnswer

# How long one call may wait for its answer, instead of the OpenAI client's ten minutes. A reply is sent whole, so
# this bounds the time to write it: every briefing call asks for at most 4,000 tokens with its reasoning, as research's
# do (research_agent/utils/models.py), which takes about 115 seconds at 35 tokens a second, slower than the
# answer model has been seen to write. A provider that stops answering then costs a call two minutes, not ten.
TIMEOUT_SECONDS = 120


def make_models(index, withheld, spend, *, transport=None, rerank_client=None, seen=None):
    """The night's models, made in its own process (night.in_own_process) and metered against `spend`. `withheld()`
    gives the publishers research may not read now. `seen(model)`, when given, is told the model each reply reports
    (the briefing's test freezes the version). Tests pass a mock `transport` for the provider and a Cohere
    `rerank_client`."""
    client = metered_client(spend, transport=transport, seen=seen, timeout=TIMEOUT_SECONDS)

    def stage(max_output_tokens):
        def call(instructions, text):
            response = client.responses.create(model=ANSWER_MODEL, instructions=instructions, input=text,
                                               max_output_tokens=max_output_tokens, store=False)
            answer = response.output_text or ""
            if response.status != "completed":
                raise UnreadableAnswer(f"the answer was {response.status} (at most {max_output_tokens} output tokens, "
                                       f"reasoning included): {answer[:200]!r}")
            return answer
        return call

    assistant = None

    def ask(question, **options):
        nonlocal assistant
        if assistant is None:  # made for the first question, so a night that picks nothing loads no index
            collection = chromadb.PersistentClient(path=str(index.chroma)).get_collection(
                index.collection, embedding_function=article_embedder())
            assistant = research.assistant(index, MeteredCollection(collection, spend), withheld=withheld,
                                           client=client, reranker=money.briefing_reranker(spend, client=rerank_client))
        return assistant(question, model=ANSWER_MODEL, **options)  # whatever RAG_ANSWER_MODEL gives the site's own

    return Models(ANSWER_MODEL, stage(picking.MAX_OUTPUT_TOKENS), stage(writing.MAX_OUTPUT_TOKENS), ask,
                  stage(checking.CHECK_MAX_OUTPUT_TOKENS), stage(checking.REPAIR_MAX_OUTPUT_TOKENS),
                  priced_as=ANSWER_MODEL)
