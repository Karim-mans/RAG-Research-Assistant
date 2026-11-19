# RAG Research Assistant

The EIA connector reads the Today in Energy feed and archive URLs from
`sources.json`. It saves each article's publication date, title, passages,
links, HTML tables and visual references in `data/eia.sqlite3`.

## Run the collector

From the repository root, create a Python 3.12 virtual environment and install the HTML parser.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Collect all articles in an inclusive date range, or refresh the items currently in the RSS feed.

```sh
python scripts/ingest_eia.py --since 2026-11-13 --until 2026-11-19
python scripts/ingest_eia.py --recent
```

Rerun the same command after an interruption. Each article is committed independently.
A change in extracted content creates a new snapshot with the retrieved HTML and UTC
retrieval time. Compare that time with the article's publication date when establishing
which version was available for a historical answer.

## Document metadata

The SQLite view `document_metadata` returns one row per saved snapshot. Future
connectors can use the same fields. `document_id` combines the source ID from
`sources.json` with the publisher's stable record ID, for example `eia_news:68484`.
Revisions share that ID and have distinct `snapshot_id` values.

| Fields | Meaning |
| --- | --- |
| `source_id`, `canonical_url`, `title` | Publisher collection, original URL and title |
| `document_type`, `publisher_document_type`, `language` | Common type such as `article`, the publisher's own type label and its declared language |
| `byline`, `authors`, `publisher_tags` | Original credit line and JSON arrays of credited names and original topic labels |
| `published_on`, `published_at`, `published_at_source` | Publication day and, when supplied, exact UTC timestamp and its source (`article` or `rss`) |
| `updated_at`, `retrieved_at`, `content_hash` | Publisher's exact update time if supplied, local UTC snapshot capture time, and SHA-256 of the extracted evidence payload |

Unknown scalar values are SQL `NULL`. Missing lists are `[]`. An RSS refresh
can supply a previously unknown publication time on an otherwise identical
snapshot. The original capture time and evidence hash are preserved.

To upgrade an older database using its saved HTML, run
`python scripts/ingest_eia.py --migrate-metadata`. Normal ingestion also upgrades
the database automatically. Inspect metadata or filter on a tag in SQLite:

```sql
SELECT document_id, published_on, title, authors, publisher_tags
FROM document_metadata ORDER BY published_on DESC;

SELECT m.document_id, m.title
FROM document_metadata AS m, json_each(m.publisher_tags) AS tag
WHERE tag.value = 'natural gas';
```

## Chart evidence

Each visual reference records its position in the article, original asset or embed URL,
publisher description, adjacent caption or source credit, and links in that caption
when available. A missing credit or description stays empty. The collector stores
references to graphics. Pixel data and linked datasets are outside this first pass.

For an exact number, cite a passage that states it or a published table cell with
its series, units and period. A link to a dataset provides a lead for retrieving
the appropriate edition. An image-only chart can be linked for visual inspection.

Run the offline checks with `python -m unittest discover -s tests`.
