"""Prepare a fixed public pilot and an isolated hybrid index from full filing PDFs."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import quote

import chromadb
from dotenv import load_dotenv
from filelock import FileLock
import tiktoken

from evals.answer_quality.files import ROOT, read_rows, write_rows
from scripts.indexing.embeddings import COLLECTION, MODEL, article_embedder, index_passages
from scripts.indexing.export import passages
from scripts.ingestion import pdf
from scripts.sources.filings.statements import prepare_filing_tables
from scripts.ingestion.storage import prepare_database, store_article
from scripts.retrieval.corpus import corpus_path, open_corpus, read_passages, save_corpus
from scripts.retrieval.keyword import build_keyword_index, keyword_index_path


REVISION = "cc39aeb4afdf33909ee1412188bf89035950c2eb"
UPSTREAM = f"https://raw.githubusercontent.com/patronus-ai/financebench/{REVISION}"
DATA = ROOT / "data/financebench/pilot-v1"
ARCHIVE = DATA / "filings.sqlite3"


def download(relative, destination):
    if destination.is_file():
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temp:
        path = Path(temp) / destination.name
        subprocess.run(["curl", "-fsSL", "--retry", "3", "--max-time", "180", "-o", str(path),
                        f"{UPSTREAM}/{quote(relative)}"], check=True)
        if destination.suffix == ".pdf":
            with path.open("rb") as file:
                if file.read(5) != b"%PDF-":
                    raise ValueError(f"Invalid filing PDF at {relative}")
        path.replace(destination)


def select_pilot(rows):
    selected = []
    for label, size in [("domain-relevant", 9), ("metrics-generated", 8), ("novel-generated", 8)]:
        group = sorted((r for r in rows if r["question_type"] == label),
                       key=lambda r: sha256(r["financebench_id"].encode()).digest())
        if len(group) < size:
            raise ValueError(f"Missing questions for {label}")
        selected.extend(group[:size])
    return selected


def pilot():
    questions = DATA / "financebench_open_source.jsonl"
    documents = DATA / "financebench_document_information.jsonl"
    for file in (questions, documents):
        download("data/" + file.name, file)
    rows = select_pilot(read_rows(questions))
    names = {r["doc_name"] for r in rows}
    names.update(e["doc_name"] for r in rows for e in r["evidence"])
    docs = {r["doc_name"]: r for r in read_rows(documents)}
    return rows, [docs[name] for name in sorted(names)]


def store_filing(db, info):
    name = info["doc_name"]
    if Path(name).name != name:
        raise ValueError(f"Invalid filing name {name}")
    if db.execute("SELECT 1 FROM document_metadata WHERE document_id=?", (name,)).fetchone():
        return
    file = DATA / "pdfs" / (name + ".pdf")
    download("pdfs/" + file.name, file)
    raw = file.read_bytes()
    pages = [p["text"] for _, p in pdf.read_pages(raw, allow_ocr=False)]
    if not any(page.strip() for page in pages):
        raise ValueError(f"No native PDF text in {name}")
    url = f"{UPSTREAM}/pdfs/{quote(file.name)}"
    title = f"{info['company']} {info['doc_type'].upper()} {info['doc_period']} · {name}"
    doc = {"source": "company_filings", "title": title, "url": url, "published_on": None,
           "paragraphs": pages, "metadata": {"document_id": name, "document_type": "source_file",
           "source_sha256": sha256(raw).hexdigest(), "pdf_text_version": pdf.PAGE_TEXT_VERSION, "pdf_url": url,
           "published_at": None, "published_at_source": None}}
    store_article(db, doc, raw)
    print(f"Stored {name} ({len(pages)} pages)", flush=True)


def prepare():
    DATA.mkdir(parents=True, exist_ok=True)
    load_dotenv(ROOT / ".env")
    with FileLock(DATA / "prepare.lock"):
        rows, docs = pilot()
        with closing(sqlite3.connect(ARCHIVE)) as db:
            prepare_database(db)
            for info in docs:
                store_filing(db, info)
            db.row_factory = sqlite3.Row
            corpus = corpus_path(ARCHIVE)
            if not corpus.exists():
                save_corpus(corpus, passages(db, tiktoken.encoding_for_model(MODEL)))
        prepare_filing_tables(ARCHIVE, docs)
        keywords = keyword_index_path(ARCHIVE)
        if not keywords.is_file():
            build_keyword_index(keywords, corpus)
        client = chromadb.PersistentClient(path=str(DATA / "chroma"))
        collection = client.get_or_create_collection(COLLECTION, embedding_function=article_embedder(),
                                                     configuration={"hnsw": {"space": "cosine"}})
        with closing(open_corpus(corpus)) as db:
            count = db.execute("SELECT COUNT(*) FROM passages").fetchone()[0]
            if collection.count() != count:
                print(f"Indexing {count:,} filing passages with {MODEL}", flush=True)
                index_passages(collection, read_passages(db))
            if collection.count() != count:
                raise RuntimeError("Filing passage and vector counts differ.")
        write_rows(DATA / "pilot.jsonl", rows)
        print(f"Prepared {len(rows)} questions, {len(docs)} filings, {count:,} passages.", flush=True)
    return rows


if __name__ == "__main__":
    prepare()
