"""How an official document opens: its first whole sentences, for the picking call, whose list otherwise names many
releases by a title that says nothing of what they report.

The words are read from the saved document's own text, never its tables or figures. A PDF's page is printed lines, so
they are joined first; a bullet starts a new sentence, and three figures in a row are a table's row, which ends what
stands before it. A sentence is kept only if it ends as one, has at least WORDS words and is not mostly figures, so a
cover page, a contents list, a table read as text, a list of who attended and a contact line go. A saved file's
paragraphs are read, but no row of a workbook, a data file or a table. A document with no prose has no opening.

A long report opens with an overview of several stories, one after another, so it shows OVERVIEW characters where any
other document shows OPENING: fewer would name the first story and hide the rest. Which it is goes by its length alone.
"""

import re

from scripts.indexing.chunking import split_sentences
from scripts.ingestion.sections import evidence_sections
from scripts.rag_assistant.research_agent.utils.citations import PDF_HYPHEN

OPENING = 2000  # characters, as many as a roundup's (outlets.OPENING)
LONG = 20_000  # characters of prose, from about ten printed pages on
OVERVIEW = 7000  # characters, two or three printed pages
WORDS = 8
# One full stop after a word, a figure or a bracket; the dots that lead to a page number are not a sentence's end.
_ENDS = re.compile(r"""[^\s.!?][.!?]["'”’\])]*$""")
_FIGURE = r"[-+(]?[$£€]?\d+(?:[.,]\d+)*%?\)?"
_BREAK = re.compile(rf"•|(?<!\S){_FIGURE}(?: {_FIGURE}){{2,}}(?!\S)")


def cut(text, most):
    """The text within `most` characters, cut at a word and marked where it was cut."""
    return text if len(text) <= most else text[:most - 1].rsplit(" ", 1)[0] + " …"


def told(sentence):
    """Whether a sentence tells something: long enough, ended as a sentence is, and more words than figures."""
    words = [word for word in sentence.split() if re.search(r"\w", word)]
    figures = sum(re.search(r"\d", word) is not None for word in words)
    return len(words) >= WORDS and 2 * figures <= len(words) and _ENDS.search(sentence) is not None


def sentences(doc):
    """The sentences of a saved document's text that tell something, in order."""
    for section, texts, locations in evidence_sections(doc):
        if section.startswith("page-"):
            texts = [" ".join(texts)]
        elif section != "body":  # a table or a figure
            continue
        elif locations:  # a file's blocks (evidence.file_blocks), of which only a web page's paragraphs are prose
            texts = [text for location, text in zip(locations, texts) if location.startswith("Paragraph ")]
        for text in texts:
            text = re.sub(rf"{PDF_HYPHEN}\s*", "-", " ".join(text.split()))
            for part in _BREAK.split(text):
                yield from (sentence for sentence, _ in split_sentences(part.strip()) if told(sentence))


def opening(doc):
    """The first of a saved document's prose, at most OPENING characters, or OVERVIEW of a report whose prose is longer
    than LONG. "" when it has none."""
    found, length = [], 0
    for sentence in sentences(doc):
        found.append(sentence)
        length += len(sentence) + 1
        if length > LONG:
            return cut(" ".join(found), OVERVIEW)
    return cut(" ".join(found), OPENING)
