CREATE VIEW IF NOT EXISTS bls_cpi_rates AS
WITH editions AS (
 SELECT s.id, s.url, s.document_json,
        row_number() OVER (PARTITION BY s.url ORDER BY s.id DESC) AS recency
 FROM snapshots s WHERE s.document_json->>'$.source'='bls' AND s.document_json->>'$.metadata.document_type'='cpi_release'
)
SELECT e.id AS snapshot_id, e.document_json->>'$.published_on' AS published_on,
 e.document_json->>'$.reference_month' AS reference_month, r.value->>'$.measure' AS measure,
 r.value->>'$.month_change_sa_percent' AS month_change_sa_percent,
 r.value->>'$.year_change_nsa_percent' AS year_change_nsa_percent,
 r.value->>'$.source_table' AS source_table, e.url AS source_url
FROM editions e,json_each(e.document_json,'$.cpi_rates') r WHERE e.recency=1;
