CREATE VIEW IF NOT EXISTS ons_headline_rates AS
WITH editions AS (
    SELECT id, url, document_json,
           row_number() OVER (
               PARTITION BY document_json ->> '$.metadata.release_id' ORDER BY id DESC
           ) AS recency
    FROM snapshots
    WHERE document_json ->> '$.source' = 'ons'
      AND document_json ->> '$.metadata.edition' = 'current'
      AND json_type(document_json, '$.annual_rates') = 'object'
)
SELECT e.id AS snapshot_id,
       e.document_json ->> '$.published_on' AS published_on,
       e.document_json ->> '$.reference_month' AS reference_month,
       r.key AS measure,
       r.value ->> '$.cdid' AS series_id,
       r.value ->> '$.percent' AS annual_rate_percent,
       r.value ->> '$.quote' AS source_passage,
       r.value ->> '$.source_url' AS source_url,
       e.document_json -> '$.correction_notices' AS correction_notices
FROM editions AS e, json_each(e.document_json, '$.annual_rates') AS r
WHERE e.recency = 1;
