"""Cache page-specific table evidence. A detached worker keeps first-time lookups bounded."""

import argparse
from contextlib import closing
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
import json
import re
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from filelock import FileLock, Timeout

from . import pdf


def cache_path(directory, digest, page):
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or page < 1:
        raise ValueError("Invalid PDF revision or page.")
    return directory / "pdf_tables" / (version("docling") + "-v1") / digest / f"{page}.json"


def reuse_full_parse(directory, digest):
    """Convert a previous full-document cache once, outside the answer path."""
    old = directory / "parsed_pdfs" / version("docling") / digest
    saved = next(old.glob("*.json"), None)
    if saved:
        from docling_core.types.doc import DoclingDocument
        for page, result in pdf.table_pages(DoclingDocument.load_from_json(saved)).items():
            pdf.write_json(cache_path(directory, digest, page), result)


def build_page(db_path, snapshot_id, digest, page):
    target = cache_path(db_path.parent, digest, page)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(target) + ".lock", timeout=0):
            if target.exists():
                return
            try:
                with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                    row = db.execute("SELECT raw_html, document_json FROM snapshots WHERE id=?", (snapshot_id,)).fetchone()
                if row is None or sha256(row[0]).hexdigest() != digest:
                    raise ValueError("The saved PDF revision could not be verified.")
                meta = json.loads(row[1])["metadata"]
                # Only one local model needs to be resident, even if several pages are queued.
                with FileLock(str(target.parent.parent / "inference.lock")):
                    from docling.datamodel.base_models import DocumentStream
                    stream = DocumentStream(name="source.pdf", stream=BytesIO(row[0]))
                    parsed = pdf.parse_pdf(stream, pages=(page, page), ocr=page in meta.get("ocr_pages", []))
                    result = pdf.table_pages(parsed).get(page, {"rows": [], "notes": []})
                pdf.write_json(target, result)
            except Exception as exc:
                # A transient failure is retryable; it is never stored as a successful extraction.
                pdf.write_json(target.with_suffix(".error"), {"at": time.time(), "reason": type(exc).__name__})
    except Timeout:
        pass


def lookup(db_path, snapshot_id, digest, page):
    target = cache_path(db_path.parent, digest, page)
    if target.is_file():
        return json.loads(target.read_text())
    target.parent.mkdir(parents=True, exist_ok=True)
    error = target.with_suffix(".error")
    if error.exists() and time.time() - error.stat().st_mtime < 60:
        return {"rows": [], "notes": ["Table extraction failed. The page is available for inspection."]}
    # Serialize launches, including the time before the child acquires its file lock.
    launch = target.with_suffix(".launch")
    try:
        with FileLock(str(launch) + ".lock", timeout=0):
            if not launch.exists() or time.time() - launch.stat().st_mtime > 30:
                try:
                    with FileLock(str(target) + ".lock", timeout=0):
                        if target.is_file():
                            return json.loads(target.read_text())
                    # The worker must be able to acquire the page lock as soon as it starts.
                    subprocess.Popen([sys.executable, "-m", "scripts.ingestion.pdf_tables",
                                      str(db_path.resolve()), str(snapshot_id), digest, str(page)],
                                     cwd=pdf.ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True)
                    launch.touch()
                except Timeout:
                    pass
    except Timeout:
        pass
    return {"rows": [], "notes": ["Table extraction is running locally. The value is unverified."]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    parser.add_argument("snapshot_id", type=int)
    parser.add_argument("digest")
    parser.add_argument("page", type=int)
    args = parser.parse_args()
    build_page(args.db, args.snapshot_id, args.digest, args.page)
