// Pure upload helpers (unit-tested). The backend re-validates everything: these checks only
// give fast feedback and avoid sending files that are certain to be rejected.

import { isTerminal } from "./status";
import type { DocumentInfo, UploadResult } from "./types";

export const DEFAULT_MAX_UPLOAD_MB = 100;
const PDF_TYPES = new Set(["application/pdf", "application/x-pdf", ""]);

export type UploadPhase = "ready" | "uploading" | "uploaded" | "error" | "rejected";

export interface UploadItem {
  key: string;
  file: File;
  phase: UploadPhase;
  /** Real bytes sent by the browser (from XMLHttpRequest upload progress events). */
  sent: number;
  total: number;
  result?: UploadResult;
  /** Latest processing state from the backend (polled after upload). */
  doc?: DocumentInfo;
  error?: string;
}

export function fileKey(f: File): string {
  return `${f.name}:${f.size}:${f.lastModified}`;
}

/** Returns a reason the file cannot be uploaded, or null if it looks acceptable. */
export function validateFile(file: File, maxMb: number = DEFAULT_MAX_UPLOAD_MB): string | null {
  if (!/\.pdf$/i.test(file.name)) return "Only PDF files (.pdf) are accepted.";
  if (!PDF_TYPES.has(file.type.toLowerCase())) return `Unsupported file type (${file.type}).`;
  if (file.size === 0) return "The file is empty.";
  if (file.size > maxMb * 1024 * 1024) return `The file is larger than the ${maxMb} MB upload limit.`;
  return null;
}

/** Add files to the queue, skipping ones already listed; invalid files are kept with a reason. */
export function addFiles(items: UploadItem[], files: File[], maxMb: number): UploadItem[] {
  const seen = new Set(items.map((i) => i.key));
  const added: UploadItem[] = [];
  for (const file of files) {
    const key = fileKey(file);
    if (seen.has(key)) continue;
    seen.add(key);
    const reason = validateFile(file, maxMb);
    added.push({
      key,
      file,
      phase: reason ? "rejected" : "ready",
      sent: 0,
      total: file.size,
      error: reason ?? undefined,
    });
  }
  return [...items, ...added];
}

/** Document ids whose processing has not reached a terminal state yet (to keep polling). */
export function idsToPoll(items: UploadItem[]): number[] {
  const ids = new Set<number>();
  for (const i of items) {
    if (i.phase !== "uploaded" || !i.result) continue;
    const doc = i.doc ?? i.result.document;
    if (!isTerminal(doc.stage)) ids.add(doc.id);
  }
  return [...ids];
}

/** Apply polled document states to every item that refers to them (duplicates share an id). */
export function applyDocuments(items: UploadItem[], docs: DocumentInfo[]): UploadItem[] {
  const byId = new Map(docs.map((d) => [d.id, d]));
  return items.map((i) => {
    const id = i.result?.document_id;
    const d = id !== undefined ? byId.get(id) : undefined;
    return d ? { ...i, doc: d } : i;
  });
}

/** Poll interval: 2.5 s normally, exponential backoff (max 30 s) after consecutive failures. */
export function pollDelay(failures: number): number {
  if (failures <= 0) return 2_500;
  return Math.min(30_000, 2_500 * 2 ** failures);
}
