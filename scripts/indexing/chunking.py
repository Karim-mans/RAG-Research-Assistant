"""Split section text into title-prefixed passages of at most TOKEN_LIMIT tokens with sentence overlap."""

from dataclasses import dataclass
import re


TOKEN_LIMIT = 256
OVERLAP_LIMIT = 48

SENTENCE_END = re.compile(r"""[.!?]+["'”’\])]*(?=\s|$)""")
ABBREVIATION = re.compile(r"\b(?:(?:[a-z]\.)+|(?:Dr|Mr|Mrs|Ms|Prof|No|Fig|St|vs)\.)$", re.I)


def fitting_prefix(text, encoding, limit, heading=""):
    """Take a Unicode-safe prefix, preferring a word boundary when a split is needed."""
    tokens = encoding.encode_ordinary(heading + text)
    if len(tokens) <= limit:
        return text
    prefix = encoding.decode_bytes(tokens[:limit]).decode("utf-8", errors="ignore")[len(heading):]
    if prefix and not text[len(prefix)].isspace() and " " in prefix:
        prefix = prefix.rsplit(" ", 1)[0]
    prefix = prefix.rstrip()
    while len(encoding.encode_ordinary(heading + prefix)) > limit:
        prefix = prefix[:-1].rstrip()
    return prefix


def split_sentences(paragraph):
    """Yield sentence text and whether it ends with terminal punctuation."""
    start = 0
    for match in SENTENCE_END.finditer(paragraph):
        end = match.end()
        sentence = paragraph[start:end].strip()
        if end < len(paragraph) and ABBREVIATION.search(sentence):
            continue
        yield sentence, True
        start = end
    if paragraph[start:].strip():
        yield paragraph[start:].strip(), False


def paragraph_parts(paragraph, heading, encoding):
    """Keep a paragraph whole when possible. Flag only complete sentences for reuse."""
    sentences = list(split_sentences(paragraph))
    if len(encoding.encode_ordinary(heading + paragraph)) <= TOKEN_LIMIT:
        tail, complete = sentences[-1]
        yield paragraph, tail if complete else ""
        return
    for sentence, complete in sentences:
        part = fitting_prefix(sentence, encoding, TOKEN_LIMIT, heading)
        if part == sentence:
            yield part, sentence if complete else ""
            continue
        while part:
            yield part, ""
            sentence = sentence[len(part):].lstrip()
            part = fitting_prefix(sentence, encoding, TOKEN_LIMIT, heading)


@dataclass
class ArticleChunk:
    text: str
    paragraph_start: int
    paragraph_end: int
    overlap: str


def chunks_with_overlap(title, paragraphs, byline, encoding):
    """Pack paragraphs into title-prefixed chunks of at most TOKEN_LIMIT tokens.

    Paragraphs are added whole while they fit; longer ones arrive split at sentence, then word, boundaries.
    A new chunk starts with the previous chunk's last sentence when that sentence is complete, at most
    OVERLAP_LIMIT tokens, and fits, so a fact at a boundary appears whole in one chunk. paragraph_start and
    paragraph_end are one-based and include the paragraph that supplied the overlap. The byline is skipped.
    Passage IDs and benchmark references depend on these boundaries: change them only with a new COLLECTION.
    """
    heading = fitting_prefix(title.strip(), encoding, 64) + "\n\n"
    body = tail = overlap = ""
    first = last = 0
    for number, paragraph in enumerate(paragraphs, 1):
        paragraph = paragraph.strip()
        if not paragraph or paragraph == byline:
            continue
        for piece, next_tail in paragraph_parts(paragraph, heading, encoding):
            separator = " " if number == last else "\n\n"
            joined = body + separator + piece
            if body and len(encoding.encode_ordinary(heading + joined)) <= TOKEN_LIMIT:
                body = joined
            else:
                if body:
                    yield ArticleChunk(heading + body, first, last, overlap)
                overlap = ""
                body, first = piece, number
                if tail and len(encoding.encode_ordinary(tail)) <= OVERLAP_LIMIT:
                    joined = tail + separator + piece
                    if len(encoding.encode_ordinary(heading + joined)) <= TOKEN_LIMIT:
                        body, first, overlap = joined, last, tail
            last, tail = number, next_tail
    if body:
        yield ArticleChunk(heading + body, first, last, overlap)


def article_chunks(title, paragraphs, byline, encoding):
    """Yield title-prefixed text and one-based positions in the saved paragraph array."""
    for chunk in chunks_with_overlap(title, paragraphs, byline, encoding):
        yield chunk.text, chunk.paragraph_start, chunk.paragraph_end


def row_chunks(heading, rows, encoding, limit=TOKEN_LIMIT):
    """Pack whole table rows under the heading, at most limit tokens per group where rows allow.

    Each extracted row repeats its own labels, so a table can split between any two rows without overlap.
    A row too long for the limit is kept whole in its own group, because a citation quotes rows exactly.
    """
    group = []
    for row in rows:
        if group and len(encoding.encode_ordinary("\n".join([heading, "", *group, row]))) > limit:
            yield group
            group = []
        group.append(row)
    if group:
        yield group
