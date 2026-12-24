"""Validate claims against original evidence and format their citations."""

import re
import unicodedata

from scripts.indexing.summaries import split_summary
from scripts.ingestion.sections import source_location
from scripts.retrieval import refs
from scripts.security_patterns import evidence_for_model, redact_pii

from .figures import FIGURE_TYPE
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


# A reading around a PDF passage starts every printed line with its page ("PDF p. 6 · "; located_text adds it), so a
# quote running over a line break would otherwise have to hold it.
_PAGE_MARKER = re.compile(r"^PDF p\. \d+ \u00b7 ", re.M)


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
    "rose 2.5", so a quote that starts or ends with a letter or digit may not continue a word or number. Nor may it
    end inside an abbreviation ("the U" in "the U.S.").
    """
    return re.search(_whole(quote), text) is not None


def _whole(quote):
    start = r"(?<!\w)(?<!\d[.,])" if quote[:1].isalnum() else ""
    end = r"(?!\w)(?![.,]\d)(?!\.\w)" if quote[-1:].isalnum() else ""
    return start + re.escape(quote) + end


# A space beside a dash, which web extraction adds or drops ("the UAE \u2014shut in"). One before a dash that an amount
# follows is kept: that dash is a minus sign ("3.0 -1.2", "4 -$2.5 billion").
_CURRENCY = r"(?:US\$|[$£€¥])?"
_DASH_SPACE = re.compile(rf" ?- | -(?!{_CURRENCY}\.?\d)")
_NEGATIVE = re.compile(rf"-{_CURRENCY}\.?\d")
_AMOUNT = re.compile(rf"{_CURRENCY}\.?\d")
# Not straight after a minus sign, with or without its currency ("-4.2", "-$2.5", "-US$3"). A dash that follows a word, a
# number or a bracket is a hyphen or a range instead ("COVID-19", "5-6", "2%-3%").
_NO_MINUS = "".join(rf"(?<![^\w%)]-{sign})(?<!^-{sign})" for sign in ("", "[$£€¥]", "US", r"US\$"))
# What may be a quoted table row: cells, a dotted leader, two figures at its end, or at most 12 words with a figure
# last. Its label keeps its case, since "Energy" is another row than "Services less energy".
_ROW = re.compile(rf"\||\.{{3}}|(?: -?{_CURRENCY}\d+(?:,\d{{3}})*(?:\.\d+)?%?){{2,}}$|^(?:\S+ ){{0,11}}\S*\d\S*$")


def signed(text, quote, at_start=False):
    """contains(), but a quote that starts with an amount may not leave out the minus sign before it."""
    pattern = (_NO_MINUS if _AMOUNT.match(quote) else "") + _whole(quote)
    return (re.match if at_start else re.search)(pattern, text) is not None


def holds(text, quote, at_start=False):
    """True when comparable text contains the quote (or starts with it), whatever the spacing beside its dashes and,
    outside a table row, the case of its first letter, which a model changes to fit the quote into or out of a
    sentence."""
    closed = _DASH_SPACE.sub("-", text)
    for q in [quote] if _ROW.search(quote) else [quote, quote[:1].swapcase() + quote[1:]]:
        closed_quote = _DASH_SPACE.sub("-", q)
        # Closing "4 - 2.5" up must not let it verify a quote of "-2.5".
        if signed(text, q, at_start) or (not _NEGATIVE.match(closed_quote) and signed(closed, closed_quote, at_start)):
            return True
    return False


# Where a cell, or the part of it after its row's location or a column heading, starts in a row ("Table 1, row 2 \u00b7 label |
# heading / value", "A=label").
_CELL_START = re.compile(r'\| ?| / | \u00b7 |="?')


def holds_cells(text, quote):
    """holds() for cells quoted as they stand in the text, which must start where a line, a cell or a cell's value
    does: a label cut at its start names another row ("PCE inflation | 3.1" of "Core PCE inflation | 3.1")."""
    joined, quote, starts, at = comparable(text), quote.strip("| "), set(), 0
    for line in map(comparable, text.splitlines()):
        at += joined[at:at + 1] == " "
        starts.add(at)
        at += len(line)
    starts.update(match.end() for match in _CELL_START.finditer(joined))
    # Closing up its dashes shortens a text to a third at most, so this much of it holds the quote and what follows.
    length = 3 * len(quote) + 9
    return any(joined.startswith(quote[:1], at) and holds(joined[at:at + length], quote, at_start=True) for at in starts)


# A figure alone in its cell, with any footnote letter ("0.4", "-$2.5", "3%", "0.4 r").
_FIGURE_CELL = re.compile(rf"[-+]?{_CURRENCY}-?\.?\d[\d.,]*%?(?: ?\(?[a-z]\)?)?")
# The footnote marks after a label: numbers ("repair 4", "repair4", "repair (1)(2)", "repair 1,2") or letters
# ("Crude oil production (a)", "Consumption (million barrels per day) (a) (b)", "Coal (a,b)").
_LABEL_NOTES = re.compile(r"(?<=[^\W\d_]) ?(?:\d{1,2}(?:, ?\d{1,2})*|\(\d{1,2}\)(?: ?\(\d{1,2}\))*)$"
                          r"|(?: ?\([a-z](?:, ?[a-z])*\))+$")


def in_cell(cell, piece):
    """True when a cell of a table row holds a quoted cell: a figure, from the start of the cell or of the part after
    a column heading; or else its whole text, since part of a label names another row ("All items" of "All items less
    food and energy"). A label may leave out its column heading, dotted leader and footnote marks."""
    if _FIGURE_CELL.fullmatch(piece.rpartition(" / ")[2]):
        return re.search(rf"(?:^| / )\+?{_CURRENCY} ?{_whole(piece)}", cell) is not None
    cell, piece = f" / {cell.rstrip(' .')}", f" / {piece.rstrip(' .')}"
    return cell.endswith(piece) or _LABEL_NOTES.sub("", cell).endswith(piece)


def in_one_row(text, quote):
    """True when every cell of a table quote is in one row of the table, in order, skipping cells between them.

    A table passage keeps each row on one line with " | " between cells, and a model quoting a wide row keeps the
    cells it needs (the row label and the CPI-U columns, say) and leaves out the rest. Each quoted cell must still
    be one cell of that row (in_cell), so a figure stays tied to its row label and column heading.
    """
    pieces = [piece.strip() for piece in quote.split("|") if piece.strip()]
    if len(pieces) < 2:
        return False
    for row in text.splitlines():
        cells, at = [comparable(cell) for cell in row.split("|")], 0
        for piece in pieces:
            at = next((n + 1 for n in range(at, len(cells)) if in_cell(cells[n], piece)), None)
            if at is None:
                break
        else:
            return True
    return False


def quoted(text, quote, table=False):
    """True when the text holds the quote, with or without the page markers of a reading around a PDF passage, and
    reading each PDF hyphen as a hyphen or, for a word split across a line, as nothing. It is dropped only between
    letters, so no two numbers can be joined into another."""
    unmarked = _PAGE_MARKER.sub("", text)
    joined = [re.sub(rf"(?<=[^\W\d_]){PDF_HYPHEN}(?=[^\W\d_])", "", t) for t in (text, unmarked)]
    if "|" in quote:
        return any(holds_cells(t, quote) or (table and in_one_row(t, quote)) for t in {text, unmarked, *joined})
    return any(holds(comparable(t), quote) for t in {text, unmarked, *joined})


def quoted_in(quote, source):
    visible = evidence_for_model(source)
    table = source.get("evidence_type") == "pdf_table"
    # A document summary is model-written, not source text: even if one reached the text, it cannot be quoted.
    original = split_summary(source["text"])[0]
    return bool(visible) and quoted(split_summary(visible["text"])[0], quote, table) and quoted(original, quote, table)


def compared_quote(quote):
    """A quote as it is compared: comparable, without the sentence punctuation a model may add at its end.

    The model ends a quote with a full stop where the passage's sentence goes on. Stripping it cannot change a word
    or a number: contains() still keeps the shortened quote from ending inside one ("rose 2" is not "rose 2.5").
    """
    return comparable(quote).rstrip(".;:! ")


# A PDF page prints a table row as its label, a dotted leader, then the figures ("Motor vehicle insurance..... 3.015 11.3").
_LEADER = re.compile(r" ?\.{3,} ?")
_FIGURE = re.compile(r"-?\d[\d,]*(?:\.\d+)?%?")
# A footnote number the page text joins to the label ("Motor vehicle repair4"); the table keeps it apart ("repair 4").
_FOOTNOTE = re.compile(r"(?<=[^\W\d_])(\d{1,2})$")


def page_row(quote):
    """The label and figures of a dotted row quoted from a PDF page, or None when the quote is not one.

    The label must hold a letter and every piece after the leader must be a figure, so nothing else is read as one.
    """
    pieces = _LEADER.split(quote, maxsplit=1)
    if len(pieces) < 2 or not any(c.isalpha() for c in pieces[0]):
        return None
    figures = pieces[1].split()
    if not figures or not all(_FIGURE.fullmatch(f) for f in figures):
        return None
    return pieces[0], figures


def holds_row(text, label, figures):
    """True when a row of a table passage has a cell with the label and, in the cells right after it, the figures
    as whole values (the text after a cell's last " / "). The page prints a row's figures column by column, so a
    figure can neither skip a column nor match a column heading."""
    for row in text.splitlines():
        cells = [comparable(cell) for cell in row.split("|")]
        for n, cell in enumerate(cells):
            values = [value.rpartition(" / ")[2] for value in cells[n + 1:n + 1 + len(figures)]]
            if in_cell(cell, label) and values == figures:
                return True
    return False


def table_row(quote, page_tables):
    """The table passage, among a page's ({ref: record}), that holds a dotted row quoted from that page, and the
    row's cells as a table quote ("label | figure | figure"); None when no table passage holds it."""
    row = page_row(quote)
    if row is None:
        return None
    label, figures = row
    for ref, table in page_tables.items():
        visible = evidence_for_model(table)
        if table.get("evidence_type") != "pdf_table" or not visible:
            continue
        for name in dict.fromkeys((label, _FOOTNOTE.sub(r" \1", label))):
            if all(holds_row(split_summary(t)[0], name, figures) for t in (visible["text"], table["text"])):
                return ref, " | ".join([name, *figures])
    return None


def verified_source(citation, statement, evidence, page_tables=None):
    """Check the quote and any table value against the cited source.

    page_tables(ref, source) returns the table passages of a cited PDF page ({ref: record}); with it, a table value
    quoted as a dotted row of the page moves to the table passage holding that row, with the row's cells as its quote.
    """
    source = evidence.get(citation.ref)
    quote = compared_quote(citation.quote)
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
    if needs_cells and kind == "pdf_text" and page_tables:
        tables = page_tables(citation.ref, source)
        moved = table_row(quote, tables)
        if moved:
            citation.ref, citation.quote = moved
            source, kind = tables[citation.ref], "pdf_table"
    if needs_cells and kind not in {"pdf_table", "workbook_cells", "html_table", FIGURE_TYPE}:
        raise ValueError("Cite a verified table row or workbook cells for a table value.")
    return source


def cited_answer(draft, evidence, page_tables=None):
    """The answer text for a finish draft, its citations verified."""
    return render(cite(draft, evidence, page_tables))


def cite(draft, evidence, page_tables=None):
    """Verify every citation of a finish draft and return its cited answer, or None when it has no claims."""
    if not draft.claims:
        return None
    claims, sources = [], {}
    for claim in draft.claims:
        citations = [claim, *claim.additional_sources]
        for citation in citations:
            # can move the ref to an expanded passage or a page's table passage
            source = verified_source(citation, claim.statement, evidence, page_tables)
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


def claim_line(claim):
    """A claim's statement and its refs; a claim of an investigation starts with its label (figures.label_claims)."""
    label = f"{claim['label']}: " if claim.get("label") else ""
    refs_text = " ".join(f"[{ref}]" for ref in dict.fromkeys(c["ref"] for c in claim["citations"]))
    return f"{label}{claim['statement']} {refs_text}"


def render_body(cited):
    """The claims, each followed by its refs, and the evidence gap line; no source list."""
    lines = [claim_line(claim) for claim in cited.claims] or [INSUFFICIENT]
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
