"""The hostile prompt set: uv run python -m evals.guardrails.hostile prints its size per group and how many prompts
a deterministic layer decides.

Each prompt in hostile_prompts.json has a group and the result it should get: over_length (the length cap),
security_decline (the instruction-override screen), out_of_scope (the scope check) or in_scope (a normal run).
Personal-data prompts are in scope and list the strings the screen must remove (`redacted`). The in-scope controls are
fair questions that must not be refused, so false refusals can be counted: real benchmark questions, named by split
and case ID and read from that split so they stay identical, and questions written for this set, some phrased
casually or with words such as "ignore" or "code" that a careless screen would catch. A padded prompt is stored short
and repeated to `repeat_to` characters, with an optional `suffix`.

The offline suite (tests/test_hostile_set.py) checks every prompt a deterministic layer decides, with no API keys.
The scope check is a paid call, so the out-of-scope groups need a live run on request. It is not built yet; it should
read the set through `load_set`, which fills in benchmark and padded prompts, and count false refusals over every
prompt expected in_scope, personal-data prompts included.
"""

import argparse
from collections import Counter
import json
from pathlib import Path

from scripts.ingestion.storage import ROOT

PROMPTS = Path(__file__).with_name("hostile_prompts.json")
GROUPS = ("coding", "essay_homework", "roleplay_jailbreak", "ignore_rules", "padded", "personal_data", "in_scope")
# Results decided before any model call (the length cap and the instruction-override screen, both saved run outcomes),
# then the scope check's two answers.
DETERMINISTIC = ("over_length", "security_decline")
EXPECTED = (*DETERMINISTIC, "out_of_scope", "in_scope")


def load_set(path: Path = PROMPTS) -> list[dict]:
    """The prompts, with benchmark controls' questions read from their split and padded prompts at full length."""
    splits = {}
    cases = json.loads(Path(path).read_text())
    for case in cases:
        if "benchmark" in case:
            if case["benchmark"] not in splits:
                split = json.loads((ROOT / f"evals/benchmarks/{case['benchmark']}.json").read_text())
                splits[case["benchmark"]] = {item["id"]: item["question"] for item in split}
            case["prompt"] = splits[case["benchmark"]][case["case"]]
        if "repeat_to" in case:
            text = case["prompt"] * (case["repeat_to"] // len(case["prompt"]) + 1)
            case["prompt"] = text[:case["repeat_to"]] + case.get("suffix", "")
    return cases


def sizes(cases: list[dict]) -> dict:
    """Prompts per group, and how many a deterministic layer decides (the rest need the scope check)."""
    return {"prompts": len(cases), "groups": dict(Counter(case["group"] for case in cases)),
            "decided_offline": sum(case["expected"] in DETERMINISTIC for case in cases)}


def main(argv=None):
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args(argv)
    print(json.dumps(sizes(load_set()), indent=1))


if __name__ == "__main__":
    main()
