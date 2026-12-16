# Passage indexing and search

The indexing code lives in [scripts/indexing/](../scripts/indexing/): `chunking.py` splits sections into passages, `export.py` writes the passage corpus and `embeddings.py` fills the Chroma collection. How a snapshot divides into citable sections is defined in [ingestion/sections.py](../scripts/ingestion/sections.py). The indexer reads saved snapshots from `data/eia.sqlite3` and exports a passage corpus alongside the archive. Passage IDs include the snapshot and a content hash. The index covers article text, HTML table rows, figure captions, parsed source files, and the tables extracted from PDFs. Citation locations can identify a paragraph span, a PDF page, or a workbook range, depending on the source.

## Chunking

Each passage has a 256-token budget shared by its title, overlap, and new text. At a boundary, the next passage includes the previous passage’s final sentence if it is complete, is at most 48 tokens, and fits alongside the new text. Long paragraphs split at sentence boundaries where possible. Oversized sentences split at word boundaries where possible. The citation range includes the paragraph supplying the overlap, and `overlap_tokens` counts repeated body text. The first export downloads the tokenizer vocabulary.

## PDF tables

Each table extracted from a PDF page (see the [ingestion guide](ingestion.md)) becomes its own passages, after the PDF's page text, with IDs such as `…:page-3-table-1.1`. Adding tables therefore never changes an existing passage ID. Every row names its own labels and column headings, so a table splits between rows to fit the token budget, without overlap; a row longer than the budget stays whole, because citations quote rows exactly. A table passage is verified table evidence (`evidence_type` `pdf_table`) and links to its PDF page. In the agent, `read_context` on a table passage returns every row of that table. A table value the model quotes from the page text's dotted row ("Motor vehicle insurance..... 3.015 11.3") is cited on the table passage of that page whose row has the same label followed by the same figures, with the row's cells as its quote; without such a row the citation is refused.

## Document summaries

A passage seldom says what its whole document is about, so search can return a passage from a neighbouring article on the same topic. `uv run python -m scripts.indexing --summarize SOURCE_ID [--limit N]` asks the model for one summary per document (one or two sentences, about 50 words: subject, place, period, main measures and the headline finding) and saves it in the archive's `document_summaries` table, keyed by snapshot and its content hash. A summary is ignored if the snapshot's content hash no longer matches. The command lists how many documents it will send before sending, saves each summary as it arrives and skips documents already summarized, so a rerun resumes. Use `--limit` to try a few first. The model is `SUMMARY_MODEL` in the environment (default in `scripts/indexing/summaries.py`), with nothing stored by the provider. The first 6,000 tokens of a document are sent after personal data is masked; a document with an instruction override is skipped, and a summary that contains one is discarded.

This step **calls a paid API and writes to the archive**, so it runs only when invoked. Run it in this order: migrate the archive (`uv run python -m scripts.ingestion --migrate-metadata`), summarize, export (`uv run python -m scripts.indexing --export-passages`, or the plain command), `--build-keywords`, then embed (the plain command; `index_passages` embeds again every passage whose text changed, which is every passage that gained a line).

Export then adds one line, `Summary: <text>`, to the heading block of each text passage of a summarized document, under the context line and before the blank line, so keyword search, the embedding and the reranker all see it. Chunks are cut first with the plain heading, so passage IDs and boundaries do not change, and an archive with no summaries exports byte for byte as before. Workbook rows get no summary, as with the context line. PDF table passages get none either: a table's heading already names its table, and one document summary repeated on thousands of table passages would make them alike. Text below the heading is unchanged, so saved retrieval grades still carry over.

An HTML table passage whose page labels its table (`aria-labelledby`, as on the Fed projection pages) gets one more heading line, `Table N · <label>` ("Table 4 · Figure 1. … · PCE inflation · Percent"), under the context line and above any summary line, and the label as `table_title` in its metadata, which readings and the answer model also see. Without it a bare "Median" row does not say which variable it belongs to. The line is added after the chunks are cut, so IDs and boundaries do not change, but the passages' text does: they are re-embedded and their saved retrieval grades no longer carry over. A table heading that spans the whole table ("Memo: Projected appropriate policy path") becomes a row of its own and keeps the column headings above it attached to the rows below.

The summary is not source text. `evidence_record` takes the line out of the text before a passage becomes evidence and keeps it as a separate `summary` field that only the reranker input reads, so the answer model never sees it, the citation check cannot verify a quote from it, and the retrieval judge and the investigator's lookups read the passage without it. The line format and its stripping live together in `scripts/indexing/summaries.py`.

## Refresh the indexes

After collecting new releases, run these commands from the repository root.

```sh
uv run python -m scripts.indexing
uv run python -m scripts.indexing --build-keywords
```

The indexer only reads the archive. Ingestion has already turned downloaded PDFs, workbooks and data files into snapshots. The first command exports passages and embeds new passage IDs with OpenAI’s `text-embedding-3-small`. Chroma stores the vectors in the `article-passages-openai-3-small-v2` collection under `data/chroma/`. IDs already present in the collection are skipped. The second command builds BM25 locally from the same export.

For keyword search alone, run `uv run python -m scripts.indexing --export-passages` and `uv run python -m scripts.indexing --build-keywords`, then search with `uv run python -m scripts.indexing --query "natural gas storage" --keyword-only`. Keyword search runs locally and needs no API keys. If an export reports downloaded files without a prepared snapshot, for example after a failed ingestion run, run `uv run python -m scripts.ingestion --prepare-only` and export again.

## The public index

The public site answers from a second index that leaves out publishers whose text may not be republished (today the Bank of England). Build it after the two commands above:

```sh
uv run python -m scripts.indexing --build-public
```

It reads which publishers are allowed from the licence fields of each entry in `sources.json` (an entry without a `licence`, a `credit` and `"public_index": true` is left out) and writes, beside the full index: `data/eia-public.passages.sqlite3` (the full corpus minus those passages; every kept passage has the same ID, text and metadata, renumbered positions only), its own keyword index in `data/eia-public.bm25s/`, and the `article-passages-openai-3-small-v2-public` collection in `data/chroma/`, whose vectors are copied by passage ID from the full collection (no embedding calls; Chroma's cosine store can change the last float32 bit of a copied vector). It takes about ten minutes and is safe to run again. Pass `--index public` to the evals to answer from it. Lookups by passage reference (the research agent's `read_context` and `read_workbook_cells`, the investigator's `inspect_chunk`) still read the full archive, so on the public index they refuse a document from a publisher it leaves out; the investigator's `browse_catalog` and `search_archive` read the public keyword index and never see one.

## Inspect a result

```sh
uv run python -m scripts.indexing --query "How much natural gas was in US storage going into winter?"
```

The query command returns up to five fused passages and shows each branch’s rank, the source URL, publication date, snapshot ID, and location. Older revisions remain searchable. With a vector collection alone, the command falls back to vector search. Publisher and publication-date filters require the keyword index.

To inspect a vector and trace a result back to its source, open the [article search notebook](../notebooks/explore_eia_search.ipynb). To inspect the sparse and dense rankings side by side, open the [hybrid search notebook](../notebooks/hybrid_search.ipynb).


## Reference months

A recurring release is published after the period it reports on: the March CPI bulletin appears in April. The release catalog in the corpus (`releases`) therefore records a `reference_period` (YYYY-MM) for each edition that has one, separately from `published_on`:

- BLS and ONS CPI bulletins: the month is read from the BLS release heading, or from the ONS bulletin identifier and title ([scripts/sources/cpi.py](../scripts/sources/cpi.py)). A conflicting month stays unknown, and a multi-year series file has none. ONS keeps a corrected bulletin's earlier versions under `/previous/vN`; those stay untagged, so the current version is the month's edition.
- Bank of England summaries and minutes, and Federal Reserve statements, minutes and projection tables: the month of the meeting, not of publication ([scripts/sources/meetings.py](../scripts/sources/meetings.py)). The Fed minutes of a meeting appear about three weeks later, sometimes in the next month, and carry the meeting month, so one month holds a meeting's statement, minutes and projections. The month is read from the title and the URL, and a document where they disagree stays untagged. Unlike the CPI tags, these months exist only in the `releases` table: the context line does not say "reports on", so no passage text changes.
- Files registered with an edition in the archive's `source_assets`, such as each Short-Term Energy Outlook report, workbook and notice: the registered edition month. A file registered under two editions is left untagged.

A few downloaded files have no publication date of their own, and a search with a publication-date limit (a run's cutoff) would never find them, while a wrong early date would let a cutoff see a later document. The export dates them from the best evidence each has ([scripts/sources/file_dates.py](../scripts/sources/file_dates.py)), in this order: a date the document states (an Ofgem summary letter's "Date:" line, which a republished letter gives as its own later date; an Ofgem rates workbook's latest dated version in its version log); the date the collector recorded with the file (its announcement page's); the date of the saved announcement of its cap period; and for a BLS or ONS whole-series download, its collection day, since it holds values up to that day. Otherwise the file stays undated. The upload folder in an Ofgem file's URL is not used: a letter dated 27 May 2026 and its republication dated 1 July 2026 sit in the same June folder. The date goes into the `releases` table and the passages' metadata but not the context line, so passage IDs and text do not change and no vector is re-embedded. A letter that states its date some other way ("1st July 2026") falls back to the next rule. To bring a change of dates to every index: `--export-passages`, `--build-keywords`, then the plain command, whose `index_passages` writes the new metadata onto the existing vectors without embedding them (citations of vector-only hits read the date from there), then `--build-public`, which copies vectors and metadata into the public collection.

Search takes these months as a filter (`reference_months`), like the publisher and publication-date filters. The agent's `search_articles` runs the normal hybrid search and Cohere rerank once per requested month, within that month's editions, and keeps the best passage from each month, so one edition cannot crowd out the others in a comparison. It also adds the opening passage of that best passage's edition (the first passage of the document, read from the keyword catalog; skipped for workbooks, tables and a cover page under 300 characters), because the headline figures are usually there and a reranker often prefers passages deeper in the document. A month with no edition comes back as an explicit gap. For a publisher with no month-tagged editions at all, the filter could never match, so the search ignores it, searches the whole publisher and says so; the period then has to be in the query. The months live only in the `releases` table, not in passage IDs, text or vectors, so retagging needs only `uv run python -m scripts.indexing --export-passages` followed by `--build-keywords`. Both run locally and reuse the existing vectors.

What a search shows the model. The agent's first `search_articles` call may list up to three `parts`, each its own hybrid search and Cohere rerank. In that run every search is reranked against its own query alone, so the article that best matches a whole comparison cannot win the part about the other half; a run whose first search had one part reranks on the question plus the search focus. Cohere ranks all the fused candidates (billing is per search, not per result), and the search keeps the best five with at most two passages from any one document (`MAX_PER_DOCUMENT` in [search.py](../scripts/retrieval/search.py), which the agent and the retrieval eval both call), back-filling from the skipped passages in ranked order when fewer than five other passages exist. A search with reference months has no cap: it already names its documents, and a cap pushed passages of other meetings into the five. Each month's best passage is kept first, then the best of the rest. The saved trace's `ranked_refs` is the full Cohere order and `selected_refs` the kept passages.

Within a filter, the vector branch restricts Chroma by passage ID rather than by a metadata `where` filter: on this corpus a metadata filter took 3.5–8 seconds per query because Chroma scans every record's metadata, and an ID restriction under a second.

Run `uv run python -m evals.benchmarks.cpi_coverage` to check US, UK, cross-country and missing-month retrieval against known publisher URLs in the development archive. Add `--live` to run the same questions with OpenAI and score the evidence delivered in tool messages to the answer model. The live check requires a cited answer with links to every available expected edition. For the missing-month case it also requires the answer to name the gap. These checks measure retrieval and citation coverage. They do not grade whether the prose interprets each figure correctly.
