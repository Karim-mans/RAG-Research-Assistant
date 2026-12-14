"""Read the source registry (sources.json at the repository root): which publishers may be served publicly."""

import json
from pathlib import Path

REGISTRY = Path(__file__).resolve().parents[2] / "sources.json"


def public_publishers(registry=REGISTRY):
    """Publishers whose registry entry says "public_index": true.

    Anything else is left out of the public index: a publisher marked false (such as the Bank of England, whose text
    needs permission to reuse), one with no mark, and one missing from the registry, so a new publisher is private
    until someone marks it. Until the registry carries these marks, no publisher is public.
    """
    sources = json.loads(Path(registry).read_text())["sources"]
    return frozenset(source["id"] for source in sources if source.get("public_index") is True)
