// Thin, typed client for the local DocuMind FastAPI backend.
// Only the public API base URL is configured here; no secrets ever reach the browser.

import type {
  DocumentInfo,
  DocumentList,
  DocumentStatus,
  Health,
  LibraryStats,
  SearchParams,
  SearchResponse,
  UploadResult,
} from "./types";

export const API_BASE_URL = (process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");

/** An API failure with a user-presentable message. `status` 0 means the server was unreachable. */
export class ApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(message: string, status: number, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }

  get isNetworkError() {
    return this.status === 0;
  }
}

export const UNREACHABLE_MESSAGE = `Cannot reach the DocuMind API at ${API_BASE_URL}. Is the backend running (python -m docintel serve)?`;

/** Extract a readable message from a FastAPI error body ({detail: string | [{msg}]}). */
export function errorMessageFromBody(body: unknown, status: number): { message: string; code?: string } {
  if (body && typeof body === "object") {
    const b = body as { detail?: unknown; code?: unknown };
    const code = typeof b.code === "string" ? b.code : undefined;
    if (typeof b.detail === "string" && b.detail) return { message: b.detail, code };
    if (Array.isArray(b.detail) && b.detail.length > 0) {
      const first = b.detail[0] as { msg?: unknown; loc?: unknown };
      if (typeof first?.msg === "string") {
        const field = Array.isArray(first.loc) ? first.loc[first.loc.length - 1] : undefined;
        return { message: field ? `${String(field)}: ${first.msg}` : first.msg, code };
      }
    }
  }
  if (status === 503) return { message: "The backend reports that the database is unavailable." };
  if (status >= 500) return { message: `The server failed to handle the request (HTTP ${status}).` };
  return { message: `Request failed (HTTP ${status}).` };
}

async function request<T>(path: string, init?: RequestInit & { timeoutMs?: number }): Promise<T> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), init?.timeoutMs ?? 30_000);
  const outer = init?.signal;
  const onOuterAbort = () => controller.abort();
  outer?.addEventListener("abort", onOuterAbort);
  let res: Response;
  try {
    res = await fetch(`${API_BASE_URL}${path}`, { ...init, signal: controller.signal, cache: "no-store" });
  } catch (e) {
    if (outer?.aborted) throw e; // caller cancelled: let it see the AbortError
    throw new ApiError(controller.signal.aborted ? "The request timed out." : UNREACHABLE_MESSAGE, 0);
  } finally {
    clearTimeout(timeout);
    outer?.removeEventListener("abort", onOuterAbort);
  }
  let body: unknown = null;
  const text = await res.text();
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
    }
  }
  if (!res.ok) {
    const { message, code } = errorMessageFromBody(body, res.status);
    throw new ApiError(message, res.status, code);
  }
  return body as T;
}

function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") sp.set(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

export const api = {
  health: (signal?: AbortSignal) => request<Health>("/health", { signal, timeoutMs: 10_000 }),

  stats: (signal?: AbortSignal) => request<LibraryStats>("/stats", { signal }),

  listDocuments: (
    p: { q?: string; status?: DocumentStatus | ""; sort?: string; limit?: number; offset?: number },
    signal?: AbortSignal,
  ) => request<DocumentList>(`/documents${qs({ ...p })}`, { signal }),

  getDocument: (id: number, signal?: AbortSignal) => request<DocumentInfo>(`/documents/${id}`, { signal }),

  getDocuments: (ids: number[], signal?: AbortSignal) =>
    request<{ items: DocumentInfo[] }>(`/documents/batch${qs({ ids: ids.join(",") })}`, { signal }),

  search: (p: SearchParams, signal?: AbortSignal) =>
    request<SearchResponse>("/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        query: p.query,
        top_k: p.top_k ?? 10,
        mode: p.mode ?? "hybrid",
        ...(p.rerank === undefined || p.rerank === null ? {} : { rerank: p.rerank }),
      }),
      signal,
      timeoutMs: 60_000, // reranking on CPU can take a few seconds
    }),
};

/** URL of the original PDF. `page` adds the #page=N fragment understood by browser PDF viewers. */
export function documentFileUrl(id: number, opts: { page?: number; download?: boolean } = {}): string {
  const base = `${API_BASE_URL}/documents/${id}/file${opts.download ? "?download=true" : ""}`;
  return opts.page && opts.page > 0 && !opts.download ? `${base}#page=${opts.page}` : base;
}

export interface UploadHandle {
  promise: Promise<UploadResult>;
  abort: () => void;
}

/**
 * Upload one PDF as a raw application/pdf body. XMLHttpRequest (not fetch) is used because it
 * reports real bytes sent; `onProgress` receives (loaded, total) from the browser.
 */
export function uploadPdf(file: File, onProgress?: (loaded: number, total: number) => void): UploadHandle {
  const xhr = new XMLHttpRequest();
  const promise = new Promise<UploadResult>((resolve, reject) => {
    xhr.open("POST", `${API_BASE_URL}/documents/upload${qs({ filename: file.name })}`);
    xhr.setRequestHeader("Content-Type", "application/pdf");
    xhr.responseType = "text";
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress?.(e.loaded, e.total);
    };
    xhr.onload = () => {
      let body: unknown = null;
      try {
        body = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch {
        body = null;
      }
      if (xhr.status >= 200 && xhr.status < 300 && body) {
        resolve(body as UploadResult);
      } else {
        const { message, code } = errorMessageFromBody(body, xhr.status);
        reject(new ApiError(message, xhr.status, code));
      }
    };
    xhr.onerror = () => reject(new ApiError(UNREACHABLE_MESSAGE, 0));
    xhr.onabort = () => reject(new ApiError("Upload cancelled.", 0, "aborted"));
    xhr.send(file);
  });
  return { promise, abort: () => xhr.abort() };
}
