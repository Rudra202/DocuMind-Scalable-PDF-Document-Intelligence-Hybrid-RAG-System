// Types mirror the FastAPI responses in src/docintel/api.py and src/docintel/library.py.

export type DocumentStatus = "pending" | "processing" | "completed" | "failed";

/** Lifecycle stage derived by the backend from stored state only (no invented percentages). */
export type ProcessingStage =
  | "queued"
  | "retry_scheduled"
  | "extracting"
  | "embedding"
  | "completed"
  | "failed";

export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export interface JobInfo {
  id: number;
  status: JobStatus;
  attempts: number;
  max_attempts: number;
  available_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  error_code: string | null;
  last_error: string | null;
}

export interface DocumentInfo {
  id: number;
  document_uid: string;
  filename: string;
  sha256: string;
  file_size_bytes: number;
  page_count: number | null;
  chunk_count: number;
  status: DocumentStatus;
  stage: ProcessingStage;
  extraction_status: "pending" | "completed" | "failed";
  ocr_status: "unknown" | "not_needed" | "required" | "completed" | "failed";
  ocr_page_count: number;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  processed_at: string | null;
  searchable: boolean;
  job: JobInfo | null;
  /** Present on detail / batch responses: chunks that already have a stored embedding. */
  embedded_chunks?: number;
}

export interface DocumentList {
  total: number;
  limit: number;
  offset: number;
  items: DocumentInfo[];
}

export interface LibraryStats {
  total_documents: number;
  completed: number;
  processing: number;
  pending: number;
  failed: number;
  total_pages: number;
  total_chunks: number;
  total_embeddings: number;
  total_bytes: number;
  jobs_queued: number;
  jobs_running: number;
  jobs_failed: number;
  oldest_due_job_at: string | null;
  last_job_activity_at: string | null;
}

export interface UploadResult {
  filename: string;
  duplicate: boolean;
  status: "queued" | "duplicate";
  message: string;
  document_id: number;
  job_id: number | null;
  document: DocumentInfo;
}

export interface Health {
  status: "ok" | "degraded" | "unavailable";
  version: string;
  database: {
    ok: boolean;
    pgvector?: string;
    migrations?: number;
    documents?: number;
    chunks?: number;
    embeddings?: number;
    error?: string;
    note?: string;
  };
  embedder: { model: string | null; loaded: boolean | null; error: string | null } | null;
  reranker: { model: string; enabled_by_default: boolean; loaded: boolean; error: string | null } | null;
  upload?: { max_size_mb: number };
}

export type SearchMode = "hybrid" | "fts" | "vector";

export interface SearchHit {
  rank: number;
  chunk_id: number;
  document_id: number;
  document_uid: string;
  filename: string;
  sha256: string;
  page_number: number;
  chunk_index: number;
  char_start: number;
  char_end: number;
  text: string;
  rrf_score: number;
  fts_rank: number | null;
  fts_score: number | null;
  vector_rank: number | null;
  vector_distance: number | null;
  vector_similarity: number | null;
  rerank_score: number | null;
  rank_before_rerank: number | null;
}

export interface SearchResponse {
  query: string;
  mode: SearchMode;
  top_k: number;
  candidates: number;
  rrf_k: number;
  model: string | null;
  fts_match: string;
  result_count: number;
  results: SearchHit[];
  warnings: string[];
  timings_ms: Record<string, number>;
  reranked: boolean;
  rerank_model: string | null;
}

export interface SearchParams {
  query: string;
  top_k?: number;
  mode?: SearchMode;
  rerank?: boolean | null;
}
