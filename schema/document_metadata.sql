CREATE VIEW IF NOT EXISTS document_metadata AS
SELECT
    id AS snapshot_id,
    document_json ->> '$.metadata.document_id' AS document_id,
    document_json ->> '$.source' AS source_id,
    url AS canonical_url,
    document_json ->> '$.title' AS title,
    document_json ->> '$.published_on' AS published_on,
    document_json ->> '$.metadata.published_at' AS published_at,
    document_json ->> '$.metadata.published_at_source' AS published_at_source,
    document_json ->> '$.metadata.updated_at' AS updated_at,
    retrieved_at,
    content_hash,
    document_json ->> '$.metadata.document_type' AS document_type,
    document_json ->> '$.metadata.publisher_document_type' AS publisher_document_type,
    document_json ->> '$.metadata.language' AS language,
    document_json ->> '$.metadata.byline' AS byline,
    document_json -> '$.metadata.authors' AS authors,
    document_json -> '$.metadata.publisher_tags' AS publisher_tags
FROM snapshots
