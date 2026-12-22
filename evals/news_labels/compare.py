"""Whether the rules' labels pass against the ones a person gave, by the limits agreed before anyone labelled."""

from scripts.sources.news_labels import TOPICS

from .sample import RECHECK_SIZE, SIZE

ALL_TOPICS, EACH_TOPIC = 90, 80  # percent, of the labels given that are right and of the right ones that are given
# The full check measures everything on 50 items. The recheck, after the rules for electricity and renewables were
# corrected, measures those two on 20 items that name them; the region is checked again only so that a fix cannot have
# broken it unseen.
CHECKS = {
    "full": {"size": SIZE, "wrong_regions": 2, "topics": TOPICS, "scope": f"every topic and the region on {SIZE} items"},
    "recheck": {"size": RECHECK_SIZE, "wrong_regions": 1, "topics": ("electricity", "renewables"),
                "scope": f"a recheck of electricity and renewables (and all topics together) on {RECHECK_SIZE} items that "
                         "name them, with no US and UK mix-up and at most 1 wrong region; oil, gas and region rest on the "
                         f"first check of {SIZE} items"},
}


def compare(own, theirs, too_small, check="full"):
    """`own` are the sample's items with the rules' labels, `theirs` the person's for the same items in the same order."""
    limits = CHECKS[check]
    pairs = list(zip(own, theirs, strict=True))
    wrong = [(a, b) for a, b in pairs if a["region"] != b["region"]]
    mixed = [a for a, b in wrong if {a["region"], b["region"]} == {"us", "uk"}]
    topics = {topic: _count(topic, pairs) for topic in TOPICS}
    total = {part: sum(counts[part] for counts in topics.values()) for part in ("given", "wanted", "right")}
    rules = [
        _rule("region", len(wrong) <= limits["wrong_regions"],
              f"right on {len(pairs) - len(wrong)} of {len(pairs)} "
              f"(at most {limits['wrong_regions']} of {limits['size']} may be wrong)"),
        _rule("no UK and US mix-up", not mixed, f"{len(mixed)} with the UK and US mixed up"),
        _topic_rule("all topics", total, ALL_TOPICS),
        *(_topic_rule(topic, topics[topic], EACH_TOPIC) for topic in limits["topics"]),
    ]
    return {"check": check, "verdict": _verdict(len(pairs), limits["size"], rules, too_small), "checked": limits["scope"],
            "rules": rules, "topics": topics, "too_small": too_small,
            "differences": [{**{name: a[name] for name in ("number", "publisher", "title", "link")},
                             "rules": {name: a[name] for name in ("topics", "region")},
                             "person": {name: b[name] for name in ("topics", "region")}}
                            for a, b in pairs if (set(a["topics"]), a["region"]) != (set(b["topics"]), b["region"])]}


def _count(topic, pairs):
    given = [topic in a["topics"] for a, _ in pairs]
    wanted = [topic in b["topics"] for _, b in pairs]
    return {"given": sum(given), "wanted": sum(wanted), "right": sum(g and w for g, w in zip(given, wanted))}


def _rule(name, holds, found):
    return {"rule": name, "state": "passed" if holds else "failed", "found": found}


def _topic_rule(name, counts, percent):
    given, wanted, right = counts["given"], counts["wanted"], counts["right"]
    found = (f"{right} of the {given} labels given are right, and {right} of the {wanted} right ones are given "
             f"(at least {percent}% of each)")
    if not given and not wanted:
        return {"rule": name, "state": "not measured", "found": "no item has this topic"}
    return _rule(name, 100 * right >= percent * max(given, wanted), found)


def _verdict(size, needed, rules, too_small):
    states = {rule["state"] for rule in rules}
    if "failed" in states:
        return "failed"
    # The limits are counts of so many items. Fewer cannot meet them, and turning them into shares would lower the bar.
    if size < needed or "not measured" in states:
        return "undecided"
    return "passed, but not checked on every group" if too_small else "passed"


def report(result, size):
    """The comparison in words."""
    needed = CHECKS[result["check"]]["size"]
    lines = [f"Verdict: {result['verdict']}. Checked: {result['checked']}.", *(f"- {r['rule']}: {r['state']}; {r['found']}" for r in result["rules"])]
    if size < needed:
        lines.append(f"The sample has {size} items, fewer than {needed}. The limits are for {needed}, so it can fail but not pass.")
    if result["too_small"]:
        lines += ["Too few documents of these groups, so the verdict says little or nothing about them:",
                  *map(shortage, result["too_small"])]
    lines.append(f"Items that differ: {len(result['differences'])}")
    for item in result["differences"]:
        said = "; ".join(f"{who} {', '.join(item[who]['topics']) or 'none'} / {item[who]['region']}" for who in ("rules", "person"))
        lines.append(f"  {item['number']}. {item['publisher']}: {item['title']} ({said}) {item['link']}")
    return "\n".join(lines)


def shortage(group):
    return (f"  {group['group']}: {group['chosen']} of {group['needed']} (of {group['documents']} in the archives, "
            f"{group['available']} could be drawn)")
