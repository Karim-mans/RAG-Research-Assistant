"""Reciprocal rank fusion for one-based passage rankings."""

from collections import defaultdict
from collections.abc import Mapping


def reciprocal_rank_fusion(*rankings: Mapping[str, int], k: int = 60) -> list[tuple[str, float]]:
    """Take one {passage_id: one-based rank} mapping per retriever and return (id, score) pairs."""
    if k < 0:
        raise ValueError("The RRF smoothing constant must be nonnegative.")

    scores: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for passage_id, rank in ranking.items():
            if rank < 1:
                raise ValueError("Passage ranks start at 1.")
            scores[passage_id] += 1 / (k + rank)

    # Break equal scores by passage ID so the result has a stable order.
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))
