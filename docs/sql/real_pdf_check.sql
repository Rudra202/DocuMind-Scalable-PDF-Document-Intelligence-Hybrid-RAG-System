-- Real-PDF verification (docs/RUNBOOK_INTEGRATION.md, Step C). Read-only.
SELECT id, sha256, status, extraction_status, page_count, chunk_count, ocr_status, storage_path
  FROM documents;
SELECT (SELECT count(*) FROM pages) AS pages,
       (SELECT count(*) FROM chunks) AS chunks,
       (SELECT count(*) FROM embeddings) AS embeddings,
       (SELECT count(*) FROM embeddings WHERE is_real) AS real_embeddings,
       (SELECT min(vector_dims(embedding)) || '-' || max(vector_dims(embedding)) FROM embeddings) AS dims,
       (SELECT min(model_name) FROM embeddings) AS model;
SELECT count(*) AS chunks_crossing_pages FROM chunks c JOIN pages p ON p.id = c.page_id
 WHERE substr(p.text, c.char_start + 1, c.char_end - c.char_start) <> c.text;
SELECT status, attempts, error_code FROM ingestion_jobs;
