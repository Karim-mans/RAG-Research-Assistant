"""A saved run's steps, tokens and estimated cost, read from what the run recorded (never measured again).

The visitor gate and the API's event store both report these, so they are worked out here once.
"""

# Dollars per million tokens (input, cached input, output), from third-party trackers on 2026-12-14; check them
# against the bills. Cohere reranks and query embeddings are not priced here.
PRICES = {"gpt-6-luna": (0.10, 0.01, 0.50)}


def steps(saved):
    """Each model call, then each search, with its seconds. The saved run keeps the two kinds apart, not their order."""
    calls = [{"step": "model", "seconds": c["seconds"], "model": c["model"]} for c in saved.model_call_log or []]
    timed = [log["seconds"] for log in (saved.searches or {}).values() if log.get("seconds")]
    return calls + [{"step": "search", "seconds": t["total"], "keyword": t["keyword"], "vector": t["vector"],
                     "rerank": t["rerank"]} for t in timed]


def tokens(calls):
    return {"input": sum(c["input_tokens"] or 0 for c in calls), "cached": sum(c["cached_tokens"] or 0 for c in calls),
            "output": sum(c["output_tokens"] or 0 for c in calls)}


def cost(calls):
    """Dollars for the model calls, or None when a call's model has no price or its tokens were not reported."""
    total = 0.0
    for c in calls:
        if c["model"] not in PRICES or c["input_tokens"] is None or c["output_tokens"] is None:
            return None
        inputs, cached, outputs = PRICES[c["model"]]
        hit = c["cached_tokens"] or 0
        total += ((c["input_tokens"] - hit) * inputs + hit * cached + c["output_tokens"] * outputs) / 1_000_000
    return round(total, 6)
