"""Compare RRF and Cohere on the same passages. Run each block in the Interactive Window."""

import os
from pathlib import Path
import sys
from textwrap import shorten

import chromadb
import cohere
from dotenv import load_dotenv

start = Path(__file__).resolve().parent if "__file__" in globals() else Path.cwd()
root = next(p for p in (start, *start.parents) if (p / "scripts/indexing/cli.py").is_file())
if str(root) not in sys.path:
    sys.path.insert(0, str(root))

from scripts.indexing.embeddings import COLLECTION, article_embedder
from scripts.retrieval.dense import vector_hits
from scripts.retrieval.hybrid import fuse
from scripts.retrieval.keyword import search_bm25
from scripts.retrieval.rerank import rerank_passages


def excerpt(hit):
    body = hit.text.partition("\n\n")[2] or hit.text
    return shorten(body, width=44, placeholder="…")


if __name__ == "__main__":
    # Setup · run once in the same window as rrf.py to reuse its search results.
    load_dotenv(root / ".env")
    cohere_client = cohere.ClientV2(api_key=os.environ["COHERE_API_KEY"])

    # 1. Fresh search. Skip this entire block if question, bm25_hits and chroma_hits are in memory.
    question = "What drove changes in U.S. natural gas prices in early 2025?"
    chroma_client = chromadb.PersistentClient(path=str(root / "data/chroma"))
    collection = chroma_client.get_collection(COLLECTION, embedding_function=article_embedder())
    bm25_hits = search_bm25(question, k=50)
    chroma_hits = vector_hits(collection, question, 50)

    # 2. Keep 20 fused candidates so Cohere can promote passages below the original top five.
    rrf_candidates = fuse(bm25_hits, chroma_hits, limit=20)

    # 3. Make one Cohere request for this question.
    by_id = {hit.id: hit for hit in rrf_candidates}
    ranked_ids, search_units = rerank_passages(question, {hit.id: hit.text for hit in rrf_candidates}, cohere_client, top_n=5)
    reranked = [by_id[passage_id] for passage_id in ranked_ids]

    # 4. Compare the two top fives. Rerun this block freely with the results in memory.
    print(f"{'Rank':>4}  {'RRF passage':44}  {'Cohere passage':44}  Was RRF")
    for rank, hit in enumerate(reranked, 1):
        before = rrf_candidates[rank - 1]
        print(f"{rank:>4}  {excerpt(before):44}  {excerpt(hit):44}  {rrf_candidates.index(hit) + 1:>7}")
    if not reranked:
        print("No passages to rerank.")
    print(f"Cohere search units billed: {search_units}")

    # Inspect the winning passage with reranked[0].text or reranked[0].metadata.
