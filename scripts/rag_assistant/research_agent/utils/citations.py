"""Validate claims against original evidence and format their citations."""

import re
import unicodedata

from scripts.ingestion.sections import source_location
from scripts.security_patterns import evidence_for_model

# The line that states what the answer could not support. Review reads it to decide whether to investigate.
EVIDENCE_GAP = "Evidence gap: "


INSUFFICIENT = "I couldn’t verify an answer from the passages retrieved for this question."
# Passages expanded from a cited passage: its surrounding paragraphs, or its whole table.
EXPANSIONS = ("-context", "-table")
_TYPOGRAPHY = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201b": "'", "\u2032": "'", "\u201c": '"', "\u201d": '"',
                             "\u201f": '"', "\u2033": '"', "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-",
                             "\u2014": "-", "\u2212": "-"})


def comparable(text):
    """Text as quotes are compared: the same words in the same order, whatever the spacing or typography.

    Text extracted from web pages often keeps a space where a link or emphasis ended before punctuation
    ("Administration , declined"), which a model quoting the sentence naturally leaves out.
    """
    text = " ".join(unicodedata.normalize("NFKC", text).translate(_TYPOGRAPHY).split())
    return re.sub(r"([(\[]) ", r"\1", re.sub(r" ([,.;:!?%)\]])", r"\1", text))


def contains(text, quote):
    """True when a comparable quote appears in comparable text as whole words and numbers.

    A bare substring test would verify "5% in March" against "prices rose 0.5% in March", or "rose 2" against
    "rose 2.5", so a quote that starts or ends with a letter or digit may not continue a word or number.
    """
    start = r"(?<!\w)(?<!\d[.,])" if quote[:1].isalnum() else ""
    end = r"(?!\w)(?![.,]\d)" if quote[-1:].isalnum() else ""
    return re.search(start + re.escape(quote) + end, text) is not None


def quoted_in(quote, source):
    visible = evidence_for_model(source)
    return bool(visible) and contains(comparable(visible["text"]), quote) and contains(comparable(source["text"]), quote)


def verified_source(citation, statement, evidence):
    """Check the quote and any table value against the cited source."""
    source = evidence.get(citation.ref)
    quote = comparable(citation.quote)
    if not source or not evidence_for_model(source):
        raise ValueError("Unknown or unavailable citation ref. Choose a ref from the returned evidence.")
    if not statement.strip():
        raise ValueError("Include a factual statement for each claim.")
    if quote and not quoted_in(quote, source):
        # A quote from the surrounding paragraphs or the whole table read for this passage cites that reading.
        expanded = next((citation.ref + suffix for suffix in EXPANSIONS
                         if citation.ref + suffix in evidence and quoted_in(quote, evidence[citation.ref + suffix])), None)
        if expanded:
            citation.ref, source = expanded, evidence[expanded]
    if not quote or not quoted_in(quote, source):
        raise ValueError(f"{citation.ref} needs an exact supporting quote. "
                         "Copy a short, continuous phrase from that passage, including the reported value when relevant.")
    kind = source.get("evidence_type")
    needs_cells = citation.table_value or (kind == "workbook" and any(c.isdigit() for c in statement))
    if needs_cells and kind not in {"pdf_table", "workbook_cells", "html_table"}:
        raise ValueError("Cite a verified table row or workbook cells for a table value.")
    return source


def cited_answer(draft, evidence):
    if not draft.claims:
        return INSUFFICIENT
    lines = []
    sources = {}
    for claim in draft.claims:
        citations = [claim, *claim.additional_sources]
        for citation in citations:
            source = verified_source(citation, claim.statement, evidence)  # can move the ref to an expanded passage
            sources[citation.ref] = source
        refs = dict.fromkeys(citation.ref for citation in citations)
        lines.append(claim.statement.strip() + " " + " ".join(f"[{ref}]" for ref in refs))
    if draft.limitation and draft.limitation.strip():
        lines.append(EVIDENCE_GAP + draft.limitation.strip())
    lines.append("")
    for ref, source in sources.items():
        locator = source.get("locator") or source_location([], source["paragraph_start"], source["paragraph_end"])
        date_label = source.get("published_on") or f"retrieved {source['retrieved_at'][:10]}"
        lines.append(f"[{ref}] {source['title']} · {date_label} · snapshot {source['snapshot_id']} · "
                     f"{locator}\n{source.get('source_link') or source['canonical_url']}")
    return "\n".join(lines)
