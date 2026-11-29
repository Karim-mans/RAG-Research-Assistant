"""How a saved snapshot divides into citable sections, paragraphs and source locations.

Indexing chunks these sections into passages. The agent and investigator use them to re-read a cited location.
"""

from .evidence import html_table_blocks


def evidence_sections(doc, *, include_original=False):
    """Original article paragraphs keep their old IDs and citation offsets."""
    meta = doc.get("metadata", {})
    if meta.get("pdf_text_version"):
        pages = meta.get("pdf_pages", doc.get("paragraphs", []))
        for number, page in enumerate(pages, 1):
            if page.strip():
                lines = [line.strip() for line in page.splitlines() if line.strip()]
                yield f"page-{number}", lines, [f"PDF p. {number}"] * len(lines)
        if not include_original:
            return
    parsed = meta.get("parsed_evidence")
    if parsed:
        yield "file", parsed["paragraphs"], parsed["locations"]
    if not parsed or include_original:
        yield "body", doc.get("paragraphs", []), doc.get("locations", [])
    for n, table in enumerate(doc.get("tables", []), 1):
        if rows := list(html_table_blocks([dict(table, ordinal=n)])):
            locations, text = zip(*rows)
            yield f"table-{n}", text, locations
    for n, visual in enumerate(doc.get("visuals", []), 1):
        labels = [visual.get("description"), visual.get("caption_and_credit")]
        caption = " · ".join(dict.fromkeys(label for label in labels if label))
        if caption:
            yield f"figure-{n}", [caption], [f"Figure {n}"]


def located_text(paragraphs, locations):
    return [f"{loc} · {text}" for loc, text in zip(locations, paragraphs, strict=True)] if locations else paragraphs


def source_location(locations, first, last):
    if not locations:
        return f"paragraphs {first}–{last}"
    start, end = locations[first - 1], locations[last - 1]
    return start if start == end else f"{start} – {end}"
