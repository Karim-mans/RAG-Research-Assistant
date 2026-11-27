"""Validate claims against original evidence and format their citations."""

from scripts.ingestion.sections import source_location
from scripts.security_patterns import evidence_for_model

# The line that states what the answer could not support. Review reads it to decide whether to investigate.
EVIDENCE_GAP = "Evidence gap: "


INSUFFICIENT = "I couldn’t verify an answer from the passages retrieved for this question."


def verified_source(citation, statement, evidence):
    """Check the quote and any table value against the cited source."""
    source = evidence.get(citation.ref)
    quote = " ".join(citation.quote.split())
    visible = evidence_for_model(source) if source else None
    if not visible:
        raise ValueError("Unknown or unavailable citation ref. Choose a ref from the returned evidence.")
    if not statement.strip():
        raise ValueError("Include a factual statement for each claim.")
    if (not quote or quote not in " ".join(visible["text"].split())
            or quote not in " ".join(source["text"].split())):
        raise ValueError(f"{citation.ref} needs an exact supporting quote. "
                         "Copy a short, continuous phrase from that passage, including the reported value when relevant.")
    kind = source.get("evidence_type")
    needs_cells = citation.table_value or (kind == "workbook" and any(c.isdigit() for c in statement))
    if kind in {"unverified", "pdf_table_preview"} or (needs_cells and kind not in {"pdf_table", "workbook_cells", "html_table"}):
        raise ValueError("Cite a verified table row or workbook cells for a table value.")
    return source


def cited_answer(draft, evidence):
    if not draft.claims:
        unresolved = next((e for e in evidence.values() if e.get("evidence_type") == "unverified"), None)
        visible = evidence_for_model(unresolved) if unresolved else None
        if visible:
            return (f"The requested table value is unverified. {visible['text']}\n"
                    f"{unresolved['title']} · {unresolved['locator']}\n{unresolved['source_link']}")
        return INSUFFICIENT
    lines = []
    sources = {}
    for claim in draft.claims:
        citations = [claim, *claim.additional_sources]
        for citation in citations:
            sources[citation.ref] = verified_source(citation, claim.statement, evidence)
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
