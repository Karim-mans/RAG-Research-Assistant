"""Validate claims against original evidence and format their citations."""

import re
import unicodedata

from scripts.indexing.summaries import split_summary
from scripts.ingestion.sections import source_location
from scripts.retrieval import refs
from scripts.security_patterns import evidence_for_model, redact_pii

from .objects import CitedAnswer

# The line that states what the answer could not support. Review reads it to decide whether to investigate.
EVIDENCE_GAP = "Evidence gap: "


INSUFFICIENT = "I couldn’t verify an answer from the passages retrieved for this question."
# Where a quote missing from its cited passage is looked for: that passage's neighbouring paragraphs and whole
# table. The passage's cells expansions are not tried.
EXPANSIONS = (refs.CONTEXT, refs.TABLE)
# The PDF extractor left U+0002 where some BLS, EIA and Ofgem PDFs print a hyphen ("five\x02year average").
# Most are real hyphens, which the model quotes as "-"; the rest split a word across a line ("impor\x02tance").
PDF_HYPHEN = "\x02"
_TYPOGRAPHY = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201b": "'", "\u2032": "'", "\u201c": '"', "\u201d": '"',
                             "\u201f": '"', "\u2033": '"', "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-",
                             "\u2014": "-", "\u2212": "-", PDF_HYPHEN: "-"})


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


def in_one_row(text, quote):
    """True when every cell of a table quote is in one row of the table, in order, skipping cells between them.

    A table passage keeps each row on one line with " | " between cells, and a model quoting a wide row keeps the
    cells it needs (the row label and the CPI-U columns, say) and leaves out the rest. Each quoted cell must still
    sit inside one cell of that row, so a figure stays tied to its row label and column heading.
    """
    pieces = [piece.strip() for piece in quote.split("|") if piece.strip()]
    if len(pieces) < 2:
        return False
    for row in text.splitlines():
        cells, at = [comparable(cell) for cell in row.split("|")], 0
        for piece in pieces:
            at = next((n + 1 for n in range(at, len(cells)) if contains(cells[n], piece)), None)
            if at is None:
                break
        else:
            return True
    return False


def quoted(text, quote, table=False):
    """True when the text holds the quote, reading each PDF hyphen as a hyphen or, for a word split across
    a line, as nothing. It is dropped only between letters, so no two numbers can be joined into another."""
    joined = re.sub(rf"(?<=[^\W\d_]){PDF_HYPHEN}(?=[^\W\d_])", "", text)
    return any(contains(comparable(t), quote) or (table and in_one_row(t, quote)) for t in {text, joined})


def quoted_in(quote, source):
    visible = evidence_for_model(source)
    table = source.get("evidence_type") == "pdf_table"
    # A document summary is model-written, not source text: even if one reached the text, it cannot be quoted.
    original = split_summary(source["text"])[0]
    return bool(visible) and quoted(split_summary(visible["text"])[0], quote, table) and quoted(original, quote, table)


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
        expanded = next((ref for ref in (refs.expansion_ref(citation.ref, kind) for kind in EXPANSIONS)
                         if ref in evidence and quoted_in(quote, evidence[ref])), None)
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
    """The answer text for a finish draft, its citations verified."""
    return render(cite(draft, evidence))


def cite(draft, evidence):
    """Verify every citation of a finish draft and return its cited answer, or None when it has no claims."""
    if not draft.claims:
        return None
    claims, sources = [], {}
    for claim in draft.claims:
        citations = [claim, *claim.additional_sources]
        for citation in citations:
            source = verified_source(citation, claim.statement, evidence)  # can move the ref to an expanded passage
            sources[citation.ref] = source
        claims.append({"statement": claim.statement.strip(),
                       "citations": [{"ref": c.ref, "quote": c.quote} for c in citations]})
    gap = draft.limitation.strip() if draft.limitation and draft.limitation.strip() else None
    return CitedAnswer(claims, gap, {ref: source_entry(source) for ref, source in sources.items()})


def source_entry(source):
    """What the answer's source list shows for one cited passage."""
    return {"title": source["title"],
            "date": source.get("published_on") or f"retrieved {source['retrieved_at'][:10]}",
            "snapshot_id": source["snapshot_id"],
            "locator": source.get("locator") or source_location([], source["paragraph_start"], source["paragraph_end"]),
            "url": source.get("source_link") or source["canonical_url"]}


def screened(cited):
    """The cited answer with PII redacted from every text field, so the fields and the rendered text agree."""
    if cited is None:
        return None
    claims = [{"statement": redact_pii(claim["statement"]),
               "citations": [{"ref": c["ref"], "quote": redact_pii(c["quote"])} for c in claim["citations"]]}
              for claim in cited.claims]
    sources = {ref: {key: redact_pii(value) if isinstance(value, str) else value for key, value in source.items()}
               for ref, source in cited.sources.items()}
    return CitedAnswer(claims, redact_pii(cited.gap) if cited.gap else None, sources)


def render_body(cited):
    """The claims, each followed by its refs, and the evidence gap line; no source list."""
    lines = [claim["statement"] + " " + " ".join(f"[{ref}]" for ref in dict.fromkeys(c["ref"] for c in claim["citations"]))
             for claim in cited.claims] or [INSUFFICIENT]
    if cited.gap:
        lines.append(EVIDENCE_GAP + cited.gap)
    return "\n".join(lines)


def render(cited):
    """The answer text: the body, a blank line, then each source with its location and link."""
    if cited is None:
        return INSUFFICIENT
    lines = [render_body(cited)]
    if cited.sources:
        lines.append("")
    for ref, source in cited.sources.items():
        lines.append(f"[{ref}] {source['title']} · {source['date']} · snapshot {source['snapshot_id']} · "
                     f"{source['locator']}\n{source['url']}")
    return "\n".join(lines)


def cited_parts(row):
    """A saved run's cited answer: its `cited` field, or for a row saved before runs kept one, parsed from its text.

    The text parsing below is the only place an answer's text is read back. Remove it with the text-only rows,
    once runs are read through one run record.
    """
    if row.get("cited") is not None:
        return CitedAnswer(**row["cited"])
    return _parsed(row.get("actual_answer") or "")


_CLAIM_REFS = re.compile(r"((?: \[[^\]\s]+\])+)$")


def _parsed(text):
    """Read the claims, evidence gap and sources back from text that render() wrote."""
    body, _, listing = text.partition("\n\n[")
    claims, gap = [], None
    for line in body.splitlines():
        refs_at = _CLAIM_REFS.search(line)
        if line.startswith(EVIDENCE_GAP):
            gap = line[len(EVIDENCE_GAP):]
        elif refs_at:
            cited = re.findall(r"\[([^\]]+)\]", refs_at.group(1))
            claims.append({"statement": line[:refs_at.start()], "citations": [{"ref": ref, "quote": ""} for ref in cited]})
    if not claims and not gap:
        return None
    sources = {}
    for entry in filter(None, ("[" + listing).split("\n[")) if listing else ():
        heading, _, url = entry.partition("\n")
        ref, _, rest = heading.lstrip("[").partition("] ")
        parts = rest.rsplit(" · ", 3)
        if len(parts) == 4 and parts[2].startswith("snapshot "):  # a hand-written listing may leave fields out
            title, date, snapshot, locator = parts
            sources[ref] = {"title": title, "date": date, "snapshot_id": int(snapshot.removeprefix("snapshot ")),
                            "locator": locator, "url": url}
    return CitedAnswer(claims, gap, sources)
