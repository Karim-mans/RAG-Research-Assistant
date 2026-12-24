"""A saved run's steps, tokens and estimated cost, read from what the run recorded (never measured again).

The visitor gate and the API's event store both report these, so they are worked out here once.
"""

# Dollars per million tokens (input, cached input, output), from third-party trackers on 2026-12-14; check them
# against the bills. Used only for a model call the gateway did not cost (no gateway, as in local runs and evals).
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


def call_cost(call):
    """A model call's dollars: the gateway's figure, else an estimate from its tokens, else None (no price or tokens)."""
    if call.get("cost_usd") is not None:
        return call["cost_usd"]
    if call["model"] not in PRICES or call["input_tokens"] is None or call["output_tokens"] is None:
        return None
    inputs, cached, outputs = PRICES[call["model"]]
    hit = call["cached_tokens"] or 0
    return ((call["input_tokens"] - hit) * inputs + hit * cached + call["output_tokens"] * outputs) / 1_000_000


def cost(calls):
    """Dollars for the model calls, or None when a call could not be priced."""
    costs = [call_cost(c) for c in calls]
    return None if None in costs else round(sum(costs), 6)


def run_cost(saved):
    """What the whole run cost: its model calls, reranks and query embeddings.

    total sums every call that has a cost, by_model splits it by model, and unpriced_calls counts the calls that have
    none (an embedding whose tokens were not reported, or a model with no price), so a total is never mistaken for
    complete.
    """
    return calls_cost(saved.model_call_log or [], saved.service_call_log or [])


def calls_cost(model_calls, service_calls):
    """run_cost's figures for calls that no one saved run holds: a run that raised, or a piece of feedback's."""
    by_model, unpriced = {}, 0
    calls = [(c["model"], call_cost(c)) for c in model_calls] + [(c["model"], c["cost_usd"]) for c in service_calls]
    for model, dollars in calls:
        if dollars is None:
            unpriced += 1
        else:
            by_model[model] = by_model.get(model, 0.0) + dollars
    return {"total": round(sum(by_model.values()), 6), "by_model": {m: round(d, 6) for m, d in by_model.items()},
            "unpriced_calls": unpriced}
