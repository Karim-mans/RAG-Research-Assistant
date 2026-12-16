"""Inspect the indexed chunks and original source in the local research archive."""

import logging
from pathlib import Path

from scripts.ingestion.storage import ROOT
from scripts.retrieval import refs


REF_HELP = ("Use a passage ref such as P2164.page-1.3, or an expansion ref such as P2164.page-1.3-context, "
             "P2164.page-10-table-1.1-table or P2194.1-cells2.")
# An expansion ref opens its passage with a note. A -context or -table reading is rebuilt from the archive; a cells
# reading is not, since the archive does not record which ranges were read.
EXPANSION_NOTES = {
    **{kind: f"The answer cited this passage expanded by read_context ({what}); cited_reading rebuilds it."
       for kind, what in ((refs.CONTEXT, "adjacent paragraphs"), (refs.TABLE, "the whole table"))},
    refs.CELLS: "The answer cited cells that read_workbook_cells read from this workbook passage. The archive can't "
                "rebuild which ranges were read: the values are in the run's evidence under {ref} "
                "(get_model_context with that ref).",
}


def lookup(location: str, archive=None, publishers=None, cutoff=None) -> dict:
    """Open a cited ref's passage in the local archive. The saved run has no chunk layout.

    publishers: the index's publishers (SearchIndex.publishers); a document from any other is refused, as is one
    published after the run's cutoff (YYYY-MM-DD) when it has one.
    """
    ref = refs.parse(location)
    if ref is None:
        return {"status": "unknown", "detail": REF_HELP}
    try:
        result = inspect(Path(archive).expanduser() if archive else ROOT / "data/eia.sqlite3", ref, publishers, cutoff)
    except Exception:
        # A missing or unreadable archive is optional evidence for the investigation.
        logging.getLogger(__name__).debug("Archive lookup failed for %r", location, exc_info=True)
        return {"status": "unknown", "detail": "The local archive reader was unavailable."}
    if ref.expansion and result["status"] == "archive_lookup":
        result |= {"cited_expansion": location.removeprefix(ref.passage_ref),
                   "expansion_note": EXPANSION_NOTES[ref.expansion].format(ref=location)}
    return result


def inspect(archive: Path, ref: refs.Ref, publishers=None, cutoff=None) -> dict:
    """The passage, its neighbours, its parsed and original excerpts, and a cited -context or -table reading rebuilt
    as the research agent read it, each screened as model evidence."""
    from scripts.retrieval.corpus import corpus_path
    from scripts.retrieval.reader import AfterCutoff, NoPassage, NotServed, Reader
    from scripts.security_patterns import evidence_for_model

    def excerpt(text):
        # Apply the same screening to archive text as the research agent applies to model evidence.
        passage = evidence_for_model({"text": text})
        return passage["text"] if passage else "[passage omitted]"

    # The archive's own corpus holds every publisher, so a left-out one is refused rather than not found.
    reader = Reader(archive, keywords=None, publishers=publishers, corpus=corpus_path(archive), published_through=cutoff)
    try:
        section = reader.section(ref.passage_ref)
    except NoPassage:
        return {"status": "unknown", "detail": "No passage at that location in the local passage export."}
    except NotServed as error:
        return {"status": "not_served", "detail": f"This run's index does not serve {error.publisher} documents."}
    except AfterCutoff:
        return {"status": "after_cutoff",
                "detail": f"This run was limited to documents published on or before {cutoff}; this one is later."}
    position = next(i for i, (key, _) in enumerate(section) if refs.passage_ref(key) == ref.passage_ref)

    def chunk_view(i):
        key, passage = section[i]
        return {"passage_id": key, "ref": refs.passage_ref(key), "paragraph_start": passage["paragraph_start"],
                "paragraph_end": passage["paragraph_end"], "text": excerpt(passage["text"])}

    passage = section[position][1]
    result = {
        "status": "archive_lookup", "snapshot_id": ref.snapshot_id, "section": ref.section,
        "snapshot_hash": passage["content_hash"], "source_url": passage["canonical_url"],
        "indexed_chunks": [chunk_view(position)],
        "neighboring_chunks": [chunk_view(i) for i in (position - 1, position + 1) if 0 <= i < len(section)],
        "parsed_excerpt": None, "original_excerpt": None,
    }
    try:
        found = reader.excerpt(ref.passage_ref)
    except ValueError:
        # The snapshot changed or its section is gone: the indexed passages are all there is to show.
        found = None
    if found:
        result["parsed_excerpt"] = [{**p, "text": excerpt(p["text"])} for p in found["paragraphs"]]
        if found["original"]:
            result["original_excerpt"] = {**found["original"], "text": excerpt(found["original"]["text"])}
    if ref.expansion in (refs.CONTEXT, refs.TABLE):
        result["cited_reading"] = rebuilt_reading(reader, ref)
    return result


def rebuilt_reading(reader, ref):
    """The -context or -table reading a ref cites, rebuilt with the agent's own reader and screened as it was."""
    from scripts.security_patterns import evidence_for_model

    location = refs.expansion_ref(ref.passage_ref, ref.expansion)
    read = reader.context if ref.expansion == refs.CONTEXT else reader.table
    try:
        reading = evidence_for_model(read(ref.passage_ref))
    except ValueError as error:
        return {"ref": location, "detail": str(error)}
    except Exception:
        # The reading is extra evidence: a passage missing what it needs (an old table passage) still opens.
        logging.getLogger(__name__).debug("Could not rebuild %s", location, exc_info=True)
        return {"ref": location, "detail": "The archive could not rebuild this reading."}
    return {"ref": location, **(reading or {"text": "[passage omitted]"})}
