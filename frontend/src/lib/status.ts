import type { DocumentInfo, ProcessingStage } from "./types";

export type Tone = "neutral" | "info" | "progress" | "success" | "warning" | "danger";

export const STAGE_META: Record<ProcessingStage, { label: string; tone: Tone; description: string }> = {
  queued: { label: "Queued", tone: "neutral", description: "Waiting for a worker to pick up the job." },
  retry_scheduled: {
    label: "Retry scheduled",
    tone: "warning",
    description: "An attempt failed with a temporary error; the job will be retried automatically.",
  },
  extracting: {
    label: "Extracting text",
    tone: "progress",
    description: "Reading pages, running OCR where needed and splitting text into chunks.",
  },
  embedding: { label: "Embedding", tone: "progress", description: "Computing vector embeddings for search." },
  completed: { label: "Completed", tone: "success", description: "Processed and searchable." },
  failed: { label: "Failed", tone: "danger", description: "Processing failed; see the error details." },
};

export function isTerminal(stage: ProcessingStage): boolean {
  return stage === "completed" || stage === "failed";
}

/** Real embedding progress, only when the backend reported both numbers (never estimated). */
export function embeddingProgress(doc: DocumentInfo): { done: number; total: number } | null {
  if (doc.stage !== "embedding" || doc.embedded_chunks === undefined || doc.chunk_count <= 0) return null;
  return { done: Math.min(doc.embedded_chunks, doc.chunk_count), total: doc.chunk_count };
}

export const STATUS_FILTERS = [
  { value: "", label: "All statuses" },
  { value: "pending", label: "Queued" },
  { value: "processing", label: "Processing" },
  { value: "completed", label: "Completed" },
  { value: "failed", label: "Failed" },
] as const;
