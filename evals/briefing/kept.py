"""The judge's answers about one run, saved beside its night as they come, so that none that could be read is asked for
twice: a pass that takes the night from an earlier result (--from) takes them with it, and the judge is asked only about
what it had not answered, or not readably.

An answer is kept for exactly what was asked: the same judge with the same instructions, about the same items and the
same reference entry or fact. If any of them changed, as they may between development passes, it is asked anew.
"""

from hashlib import sha256
import json
from pathlib import Path

from . import judge as judging

ANSWERS = "judge-answers.json"


def judge_named(judge):
    return getattr(judge, "name", type(judge).__name__)


class KeptJudge:
    """`judge` (judge.py) for one run, whose answers are kept in ANSWERS in the run's folder."""

    def __init__(self, judge, folder):
        self.judge, self.path = judge, Path(folder) / ANSWERS
        self.by = {"judge": judge_named(judge), "instructions": judging.PROMPT_VERSION}
        saved = saved_answers(folder) or {}
        self.answers = saved["answers"] if saved.get("by") == self.by else {}

    def facts(self, items, entry):
        def unread(answer):
            return [n for n, each in enumerate(judging.checked_facts(answer, entry, items))
                    if each["verdict"] == "unreadable"]

        def completed(answer, left):
            asked = {**entry, "facts": [entry["facts"][n] for n in left]}
            again = self.judge.facts(items, asked)
            judging.checked_facts(again, asked, items)  # BadVerdict when no verdict can be put on its fact
            facts = list(answer["facts"])
            for n, verdict in zip(left, again["facts"], strict=True):
                facts[n] = verdict
            return {**answer, "facts": facts}
        return self.answered("facts", entry["id"], (items, entry), lambda: self.judge.facts(items, entry), unread,
                             completed)

    def items(self, items):
        def unread(answer):
            return judging.unread_items(answer, items)

        def completed(answer, left):
            again = self.judge.items(items)
            read = set(left) - set(judging.unread_items(again, items))
            kept = [each for number in range(1, len(items) + 1) if number not in read
                    for each in judging.about(answer, number)]
            for number in sorted(read):
                [new] = judging.checked_items({"items": judging.about(again, number)}, items)[0]
                if earlier := judging.about(answer, number):  # what it found stands; what it repeats was not readable
                    [found] = judging.checked_items({"items": earlier}, items)[0]
                    new = {**found, "repeats": found["repeats"] or new["repeats"]}
                kept.append(new)
            return {**answer, "items": kept}
        return self.answered("items", "all", items, lambda: self.judge.items(items), unread, completed)

    def outcome(self, items, listed):
        def unread(answer):
            judging.checked_outcome(answer, listed, items)  # one verdict: BadVerdict, or nothing is left
            return []
        return self.answered("outcome", listed["entry"], (items, listed), lambda: self.judge.outcome(items, listed),
                             unread, None)

    def source(self, item, fact, words):
        def unread(answer):
            judging.checked_source(answer)  # one answer: BadVerdict, or nothing is left
            return []
        return self.answered("source", f"item {item['number']}", (item, fact, words),
                             lambda: self.judge.source(item, fact, words), unread, None)

    def answered(self, call, about, asked, ask, unread, completed):
        """The kept answer to this call, asked for now when there is none, asked again when it could not be read, and
        with only what of it could not be read filled in when the rest could."""
        key = f"{call} {about} {sha256(json.dumps(asked, sort_keys=True).encode()).hexdigest()[:16]}"
        kept = self.answers.get(key)
        if kept is None:
            return self.keep(key, ask(), 1)
        answer = kept["answer"]
        try:
            left = unread(answer)
        except judging.BadVerdict:
            return self.keep(key, ask(), kept["times"] + 1)
        if not left:
            return answer
        try:
            answer = completed(answer, left)
        except judging.BadVerdict:
            pass  # still not readable: what was read stands
        return self.keep(key, answer, kept["times"] + 1)

    def keep(self, key, answer, times):
        self.answers[key] = {"times": times, "answer": answer}
        save_answers(self.path.parent, {"by": self.by, "answers": self.answers})
        return answer


def saved_answers(folder):
    """The answers kept for the run saved in `folder`, with the judge they are by, or None."""
    path = Path(folder) / ANSWERS
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def save_answers(folder, answers):
    path = Path(folder) / ANSWERS
    if answers is None:
        path.unlink(missing_ok=True)
        return
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(answers, ensure_ascii=False, indent=1))
    partial.replace(path)  # never half a file, whenever the pass is stopped


def asked_again(folder):
    """How many answers of the run saved in `folder` had to be asked for again."""
    kept = saved_answers(folder) or {"answers": {}}
    return sum(each["times"] > 1 for each in kept["answers"].values())
