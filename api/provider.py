"""Model provider failures a visitor should hear about in plain words.

Two kinds, read from the error a run raised or anything in its chain of causes:
- gateway_budget: the LiteLLM gateway refused the call because its daily budget, equal to the global spend cap, is
  spent. The backstop for a bug in the app's own cap (api/spend.py); the visitor gets the capped message. LiteLLM
  does not document this reply: its error type is "budget_exceeded" (ProxyErrorTypes, litellm/proxy/_types.py) and
  BudgetExceededError's message starts "Budget has been exceeded!", so either is read from the body; the status code
  is not relied on. To check on the server (docs/gateway.md).
- provider_unavailable: OpenAI (or the gateway in front of it, or Cohere) is down, overloaded or unreachable: a
  connection error, a timeout, a 5xx or a 429. There is no second provider (Karim, 2026-12-14), so the visitor is
  asked to try again later.
Anything else is a bug or a bad request, and stays a plain error.
"""

import httpx
from openai import APIConnectionError

BUDGET_TYPE = "budget_exceeded"
BUDGET_MESSAGE = "Budget has been exceeded"  # BudgetExceededError's message, in case the type is missing


def failure_kind(error: BaseException) -> str | None:
    """gateway_budget, provider_unavailable, or None."""
    chain = list(_causes(error))
    if any(_over_budget(item) for item in chain):
        return "gateway_budget"
    if any(_unavailable(item) for item in chain):
        return "provider_unavailable"
    return None


def _causes(error):
    """The error and what it was raised from, in order: a failed rerank is a RerankError from the client's error. An
    error merely raised while handling another (__context__) is not followed: that is a bug, not the provider."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        yield error
        error = error.__cause__


def _over_budget(error) -> bool:
    body = getattr(error, "body", None)
    if isinstance(body, dict):
        details = body.get("error") if isinstance(body.get("error"), dict) else body
        # Only the reply's body is read, never the error's text, which could quote the visitor's question.
        return BUDGET_TYPE in (details.get("type"), details.get("code")) or BUDGET_MESSAGE in str(details.get("message"))
    return False


def _unavailable(error) -> bool:
    if isinstance(error, (APIConnectionError, httpx.TransportError)):  # timeouts included
        return True
    status = getattr(error, "status_code", None)
    return isinstance(status, int) and (status >= 500 or status == 429)
