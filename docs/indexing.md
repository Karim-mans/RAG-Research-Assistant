# Passage indexing and search

The indexing code lives in [scripts/indexing/](../scripts/indexing/): `chunking.py` splits sections into passages, `export.py` writes the passage corpus and `embeddings.py` fills the Chroma collection. How a snapshot divides into citable sections is defined in [ingestion/sections.py](../scripts/ingestion/sections.py). The indexer reads saved snapshots from `data/eia.sqlite3` and exports a passage corpus alongside the archive. Passage IDs include the snapshot and a content hash. The index covers article text, HTML table rows, figure captions, parsed source files, and the tables extracted from PDFs. Citation locations can identify a paragraph span, a PDF page, or a workbook range, depending on the source.

## Chunking

Each passage has a 256-token budget shared by its title, overlap, and new text. At a boundary, the next passage includes the previous passage’s final sentence if it is complete, is at most 48 tokens, and fits alongside the new text. Long paragraphs split at sentence boundaries where possible. Oversized sentences split at word boundaries where possible. The citation range includes the paragraph supplying the overlap, and `overlap_tokens` counts repeated body text. The first export downloads the tokenizer vocabulary.

## PDF tables

Each table extracted from a PDF page (see the [ingestion guide](ingestion.md)) becomes its own passages, after the PDF's page text, with IDs such as `…:page-3-table-1.1`. Adding tables therefore never changes an existing passage ID. Every row names its own labels and column headings, so a table splits between rows to fit the token budget, without overlap; a row longer than the budget stays whole, because citations quote rows exactly. A table passage is verified table evidence (`evidence_type` `pdf_table`) and links to its PDF page. In the agent, `read_context` on a table passage returns every row of that table.

## Refresh the indexes

After collecting new releases, run these commands from the repository root.

```sh
uv run python -m scripts.indexing
uv run python -m scripts.indexing --build-keywords
```

The indexer only reads the archive. Ingestion has already turned downloaded PDFs, workbooks and data files into snapshots. The first command exports passages and embeds new passage IDs with OpenAI’s `text-embedding-3-small`. Chroma stores the vectors in the `article-passages-openai-3-small-v2` collection under `data/chroma/`. IDs already present in the collection are skipped. The second command builds BM25 locally from the same export.

For keyword search alone, run `uv run python -m scripts.indexing --export-passages` and `uv run python -m scripts.indexing --build-keywords`, then search with `uv run python -m scripts.indexing --query "natural gas storage" --keyword-only`. Keyword search runs locally and needs no API keys. If an export reports downloaded files without a prepared snapshot, for example after a failed ingestion run, run `uv run python -m scripts.ingestion --prepare-only` and export again.

## Inspect a result

```sh
uv run python -m scripts.indexing --query "How much natural gas was in US storage going into winter?"
```

The query command returns up to five fused passages and shows each branch’s rank, the source URL, publication date, snapshot ID, and location. Older revisions remain searchable. With a vector collection alone, the command falls back to vector search. Publisher and publication-date filters require the keyword index.

To inspect a vector and trace a result back to its source, open the [article search notebook](../notebooks/explore_eia_search.ipynb). To inspect the sparse and dense rankings side by side, open the [hybrid search notebook](../notebooks/hybrid_search.ipynb).


## Monthly CPI releases

The SQLite release catalog records `source_id`, `release_family` and `reference_period` for BLS and ONS CPI editions. The indexer derives the period from the BLS release heading or the ONS bulletin identifier and title. `published_on` records when the bulletin appeared. A January release published in February is retrieved under January. A conflicting period stays unknown. A multi-year series file has no single release month.

The agent requests `consumer_price_index` and the months it needs for each publisher. It receives a citable opening passage per matched edition and an explicit gap for unavailable months. A current ONS bulletin takes precedence over its archived previous editions. Catalogs created before these fields existed can still use publisher titles. To rebuild this metadata from an existing archive, run `uv run python -m scripts.indexing --export-passages` followed by `uv run python -m scripts.indexing --build-keywords`. Both steps run locally and reuse the existing vectors.

Run `uv run python -m evals.benchmarks.cpi_coverage` to check US, UK, cross-country and missing-month retrieval against known publisher URLs in the development archive. Add `--live` to run the same questions with OpenAI and score the evidence delivered in tool messages to the answer model. The live check requires a cited answer with links to every available expected edition. For the missing-month case it also requires the answer to name the gap. These checks measure retrieval and citation coverage. They do not grade whether the prose interprets each figure correctly.
