# Setup
# Run Setup and Step 4 to search the saved index. Steps 1–3 rebuild it.
from itertools import islice
from pathlib import Path
import json
import sys

import bm25s
import pandas as pd
from IPython.display import display

start = Path(__file__).resolve().parent if "__file__" in globals() else Path.cwd()
root = next(p for p in (start, *start.parents) if (p / "scripts/indexing/cli.py").is_file())
sys.path.insert(0, str(root))

from scripts.retrieval.keyword import TOKEN_OPTIONS, keyword_index_destination, keyword_index_path, open_keyword_index
from scripts.retrieval.corpus import corpus_path, open_corpus

archive = root / "data/eia.sqlite3"
corpus_file = corpus_path(archive)
index_path = keyword_index_path(archive)


# Step 1 · Load the corpus
# Read passages in position order to keep their IDs aligned with BM25 results.
source_db = open_corpus(corpus_file)
source_db.execute("BEGIN")
corpus = pd.read_sql_query("SELECT id, text FROM passages ORDER BY position", source_db)
doc_ids = corpus["id"].tolist()
doc_texts = corpus["text"].tolist()

print(f"{len(doc_ids):,} passages")
display(corpus.head(2))


# Step 2 · Tokenize and build the index
# Inspect the first passage’s token IDs and the first ten vocabulary entries.
tokens = bm25s.tokenize(doc_texts, return_ids=True, **TOKEN_OPTIONS)
if not tokens.vocab:
    raise ValueError("This corpus has no searchable terms.")

print("First passage, first 25 token IDs:", tokens.ids[0][:25])
print("First 10 vocabulary entries:", list(islice(tokens.vocab.items(), 10)))

retriever = bm25s.BM25(method="lucene", csc_backend="auto")
retriever.index(tokens, show_progress=False)


# Step 3 · Save the index and its passage IDs
# Publish the BM25 index with the passage IDs used to build it.
with keyword_index_destination(index_path, source_db) as directory:
    retriever.save(str(directory), show_progress=False)

print(f"Saved {len(doc_ids):,} indexed passages in {index_path.parent}")


# Step 4 · Ask a keyword question
# Edit the question and run this block to search the saved index.
question = "natural gas storage"
k = 5

query_tokens = bm25s.tokenize([question], return_ids=False, **TOKEN_OPTIONS)
print("Query terms:", query_tokens[0])
if k < 1:
    raise ValueError("Choose a positive number of results.")

rows = []
with open_keyword_index(index_path) as (saved_retriever, saved_corpus):
    if saved_retriever is not None and any(term in saved_retriever.vocab_dict for term in query_tokens[0]):
        positions, scores = saved_retriever.retrieve(
            query_tokens, k=min(k, saved_retriever.scores["num_docs"]), show_progress=False
        )
        for position, score in zip(positions[0], scores[0], strict=True):
            if score <= 0:
                continue
            passage_id, text, metadata = saved_corpus.execute(
                "SELECT id, text, metadata FROM passages WHERE position = ?", (int(position),)
            ).fetchone()
            meta = json.loads(metadata)
            rows.append({"Rank": len(rows) + 1, "BM25": float(score), "Passage ID": passage_id,
                         "Publisher": meta["source_id"], "Title": meta["title"], "URL": meta["canonical_url"],
                         "Excerpt": text.partition("\n\n")[2][:240] or text[:240]})

if rows:
    display(pd.DataFrame(rows))
else:
    print("No passages matched the query terms.")
