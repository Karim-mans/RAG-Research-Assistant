"""Passage refs: the short names the answer model sees and cites, such as P2164.page-1.3.

A passage ref is "P", the snapshot ID, a dot, and the passage's position in its snapshot (the last segment of its
passage ID). The format is frozen: saved runs, benchmark references and investigator goldens all hold refs.
"""

from dataclasses import dataclass
import re

# Expansions: extra readings the agent takes from a shown passage, each cited by its own ref (P1.4-context).
CONTEXT, TABLE, CELLS = "context", "table", "cells"  # neighbouring paragraphs, whole table, chosen workbook cells
# A position is a paragraph number (1) or a section and a number within it (page-1.3, page-10-table-1.1, table-2.4).
# A cells expansion carries a reading number, which keeps several cells expansions of one passage apart.
_POSITION = r"\d+|[a-z]+-\d+(?:-[a-z]+-\d+)*\.\d+"
_EXPANSION = rf"{CONTEXT}|{TABLE}|{CELLS}(?:0|[1-9]\d*)"
_REF = rf"P(\d+)\.({_POSITION})(?:-({_EXPANSION}))?"
# Every ref in free text, whole. No capturing groups, so findall returns refs and callers can add alternatives.
REF_IN_TEXT = re.compile(rf"(?<![\w.-])P\d+\.(?:{_POSITION})(?:-(?:{_EXPANSION}))?(?![\w-]|\.\d)")


@dataclass(frozen=True)
class Ref:
    """A parsed ref. The section is the part of the position before its last dot, or "body" when it has none.

    An expansion ref also names its expansion (CONTEXT, TABLE or CELLS) and, for cells, the reading number.
    """
    snapshot_id: int
    position: str
    section: str
    passage_ref: str
    expansion: str | None = None
    reading: int | None = None


def passage_ref(passage_id):
    """The ref of a passage ID (`<document ID>:<snapshot ID>:<content hash>:<position>`).

    Split from the right: a workbook's document ID holds its URL, so it contains colons of its own.
    """
    snapshot_id, _, position = passage_id.rsplit(":", 3)[-3:]
    return f"P{snapshot_id}.{position}"


def expansion_ref(ref, expansion, reading=None):
    """The ref of an expansion of a passage ref: P1.4-context, P1.table-2.4-table, or P2194.1-cells2 for cells."""
    if expansion not in (CONTEXT, TABLE, CELLS) or (reading is None) != (expansion != CELLS):
        raise ValueError(f"Unknown expansion {expansion!r} with reading {reading!r}; only cells take a reading number.")
    return f"{ref}-{expansion}{'' if reading is None else reading}"


def parse(text):
    """The parts of a ref, or None when the text isn't one."""
    match = re.fullmatch(_REF, text)
    if not match:
        return None
    snapshot_id, position, expansion = match.groups()
    section = position.rpartition(".")[0] or "body"
    reading = None
    if expansion and expansion.startswith(CELLS):
        expansion, reading = CELLS, int(expansion.removeprefix(CELLS))
    return Ref(int(snapshot_id), position, section, f"P{snapshot_id}.{position}", expansion, reading)
