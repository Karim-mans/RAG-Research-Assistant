"""The global daily spend cap (guardrails 06): once a UTC day's spend reaches the cap, new questions and feedback are
turned away until the next day. Runs already going finish; shared answers stay open.

The spend is read from a meter, anything with `spent(day) -> dollars`:
- With the model gateway (RAG_GATEWAY_URL), the gateway's own spend log, which counts every call it priced: the
  feedback's investigations and retries too (docs/gateway.md).
- Without it (the server today, and local runs), the event store's costs for the day (EventStore.spent): questions,
  feedback's investigations and retries, and MCP calls, each once it has ended, failed ones included. It is the app's
  own estimate where a provider reports no price. A call to the answer model that was sent and never answered counts at
  the most it can have cost (models.AnswerHttpClient); one the provider refused is not in it.

A spend that cannot be read caps the question (fails closed) and logs the error's type. The visitor limit fails open
because this cap bounds the day; if this failed open too, an unreadable gateway would leave nothing bounding it. A
gateway whose spend cannot be read is most likely down, so its runs would fail anyway.

The gateway's own budget (deploy/gateway/config.yaml) is the backstop for a bug here: it refuses calls past the
cap whatever the app does.
"""

from datetime import date, timedelta
import logging
import math
import os

import httpx

from scripts.gateway import KEY_SETTING, gateway_url

logger = logging.getLogger(__name__)

DAILY_SPEND_CAP_USD = 2.0  # agreed for the public site on 2026-12-14; RAG_API_SPEND_CAP_USD changes it
# Reading the gateway's spend needs an admin key. The API's own calls use RAG_GATEWAY_KEY, which is the master key
# for now; if it becomes a virtual key with its own budget, set this to an admin key.
SPEND_KEY_SETTING = "RAG_API_SPEND_KEY"


class GatewaySpend:
    """A UTC day's spend as the LiteLLM gateway logged it.

    `/spend/logs` with `summarize=true` (its default) sums the spend log ("LiteLLM_SpendLogs") by UTC day between two
    dates; asked from the day to the next, the item dated `day` is that day's spend. It is a documented, open-source
    route (docs.litellm.ai/docs/proxy/cost_tracking; code read in LiteLLM 1.113.0, 2026-12-14). It needs the master
    key or an admin key: a narrower key sees only its own spend. `/global/spend/provider` was not used: it drops
    spend whose model the running config no longer lists.
    """

    def __init__(self, url: str, key: str | None, client: httpx.Client | None = None):
        self.url, self.key = url.rstrip("/"), key or ""
        # A short wait: every question waits on this read before it starts.
        self.client = client or httpx.Client(timeout=2.0)

    def spent(self, day: date) -> float:
        response = self.client.get(f"{self.url}/spend/logs",
                                   params={"start_date": day.isoformat(),
                                           "end_date": (day + timedelta(days=1)).isoformat(), "summarize": "true"},
                                   headers={"Authorization": f"Bearer {self.key}"})
        response.raise_for_status()
        # The range ends at the next day's midnight, included, so that day's item is skipped.
        total = sum(float(item["spend"] or 0) for item in response.json()
                    if str(item["startTime"])[:10] == day.isoformat())
        if not math.isfinite(total) or total < 0:
            raise ValueError("The gateway reported a spend that is not a dollar amount.")
        return total


def spend_meter(event_store, env=os.environ):
    """The gateway's spend when the API calls through one, else the event store's."""
    url = gateway_url(env)
    return GatewaySpend(url, env.get(SPEND_KEY_SETTING) or env.get(KEY_SETTING)) if url else event_store


class SpendCap:
    def __init__(self, meter, cap_usd: float):
        self.meter, self.cap_usd = meter, cap_usd

    def reached(self, day: date) -> bool:
        """Whether `day`'s spend has reached the cap; True when it cannot be read (see the module's notes)."""
        return self.against_cap(day)["reached"]

    def against_cap(self, day: date) -> dict:
        """`day`'s spend by the cap's own measure, against the cap, for the check and the dashboard. An unreadable
        spend is None and counts as reached."""
        try:
            spent = self.meter.spent(day)
        except Exception as error:
            # Only the type: an HTTP error's message names the gateway's address.
            logger.error("Could not read today's spend, so new questions are capped: %s", type(error).__name__)
            spent = None
        return {"day": day.isoformat(), "cap_usd": self.cap_usd, "spent_usd": spent,
                "reached": spent is None or spent >= self.cap_usd}
