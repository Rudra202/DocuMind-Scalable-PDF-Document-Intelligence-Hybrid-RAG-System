import { afterEach, describe, expect, it, vi } from "vitest";

import { api, ApiError, API_BASE_URL, documentFileUrl, errorMessageFromBody, uploadPdf } from "./api";
import { formatBytes, formatRelative } from "./format";
import { highlightSegments, queryTerms } from "./highlight";
import { embeddingProgress, isTerminal } from "./status";
import type { DocumentInfo, UploadResult } from "./types";
import { addFiles, applyDocuments, idsToPoll, pollDelay, validateFile, type UploadItem } from "./upload";

export function makeDoc(over: Partial<DocumentInfo> = {}): DocumentInfo {
  return {
    id: 1, document_uid: "u", filename: "a.pdf", sha256: "a".repeat(64), file_size_bytes: 1000,
    page_count: null, chunk_count: 0, status: "pending", stage: "queued", extraction_status: "pending",
    ocr_status: "unknown", ocr_page_count: 0, error_code: null, error_message: null,
    created_at: "2026-12-13T10:00:00+00:00", updated_at: "2026-12-13T10:00:00+00:00", processed_at: null,
    searchable: false, job: null, ...over,
  };
}

const pdf = (name = "a.pdf", size = 10, type = "application/pdf") =>
  new File([new Uint8Array(size)], name, { type, lastModified: 1 });

afterEach(() => vi.restoreAllMocks());

describe("api error handling", () => {
  it("reads FastAPI detail strings and validation arrays", () => {
    expect(errorMessageFromBody({ detail: "file is empty", code: "empty" }, 400)).toEqual({ message: "file is empty", code: "empty" });
    expect(errorMessageFromBody({ detail: [{ loc: ["query", "q"], msg: "too long" }] }, 422).message).toBe("q: too long");
    expect(errorMessageFromBody(null, 503).message).toMatch(/database is unavailable/);
    expect(errorMessageFromBody("<html>", 500).message).toMatch(/HTTP 500/);
  });

  it("turns network failures into a clear unreachable error", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));
    const err = await api.stats().catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(0);
    expect(err.isNetworkError).toBe(true);
    expect(err.message).toContain("Cannot reach the DocuMind API");
  });

  it("maps HTTP errors with the server's message", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ detail: "document not found" }), { status: 404 }));
    const err = await api.getDocument(99).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(404);
    expect(err.message).toBe("document not found");
  });

  it("sends search requests as JSON to the existing /search endpoint", async () => {
    const spy = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ results: [] }), { status: 200 }));
    await api.search({ query: "turbine", top_k: 5, mode: "fts", rerank: true });
    const [url, init] = spy.mock.calls[0];
    expect(url).toBe(`${API_BASE_URL}/search`);
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({ query: "turbine", top_k: 5, mode: "fts", rerank: true });
  });

  it("omits rerank so the backend default applies", async () => {
    const spy = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("{}", { status: 200 }));
    await api.search({ query: "x" });
    expect(JSON.parse(String(spy.mock.calls[0][1]?.body))).toEqual({ query: "x", top_k: 10, mode: "hybrid" });
  });
});

describe("documentFileUrl", () => {
  it("adds the #page fragment for viewing, never for downloads", () => {
    expect(documentFileUrl(7, { page: 5 })).toBe(`${API_BASE_URL}/documents/7/file#page=5`);
    expect(documentFileUrl(7)).toBe(`${API_BASE_URL}/documents/7/file`);
    expect(documentFileUrl(7, { download: true, page: 5 })).toBe(`${API_BASE_URL}/documents/7/file?download=true`);
  });
});

describe("uploadPdf", () => {
  class FakeXHR {
    static last: FakeXHR;
    upload: { onprogress: ((e: ProgressEvent) => void) | null } = { onprogress: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    status = 0;
    responseText = "";
    responseType = "";
    url = "";
    headers: Record<string, string> = {};
    body: unknown;
    constructor() {
      FakeXHR.last = this;
    }
    open(_m: string, url: string) {
      this.url = url;
    }
    setRequestHeader(k: string, v: string) {
      this.headers[k] = v;
    }
    send(body: unknown) {
      this.body = body;
    }
    abort() {
      this.onabort?.();
    }
  }

  it("posts the raw PDF, reports real progress and resolves the result", async () => {
    vi.stubGlobal("XMLHttpRequest", FakeXHR);
    const progress: number[] = [];
    const file = pdf("My Report.pdf", 100);
    const h = uploadPdf(file, (loaded) => progress.push(loaded));
    const x = FakeXHR.last;
    expect(x.url).toBe(`${API_BASE_URL}/documents/upload?filename=My+Report.pdf`);
    expect(x.headers["Content-Type"]).toBe("application/pdf");
    expect(x.body).toBe(file);
    x.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 } as ProgressEvent);
    x.status = 201;
    x.responseText = JSON.stringify({ document_id: 3, duplicate: false });
    x.onload?.();
    await expect(h.promise).resolves.toMatchObject({ document_id: 3 });
    expect(progress).toEqual([50]);
    vi.unstubAllGlobals();
  });

  it("rejects with the backend's validation message", async () => {
    vi.stubGlobal("XMLHttpRequest", FakeXHR);
    const h = uploadPdf(pdf());
    FakeXHR.last.status = 415;
    FakeXHR.last.responseText = JSON.stringify({ detail: "file content is not a PDF", code: "not_pdf" });
    FakeXHR.last.onload?.();
    await expect(h.promise).rejects.toMatchObject({ status: 415, code: "not_pdf", message: "file content is not a PDF" });
    vi.unstubAllGlobals();
  });

  it("rejects network errors as unreachable", async () => {
    vi.stubGlobal("XMLHttpRequest", FakeXHR);
    const h = uploadPdf(pdf());
    FakeXHR.last.onerror?.();
    await expect(h.promise).rejects.toMatchObject({ status: 0 });
    vi.unstubAllGlobals();
  });
});

describe("upload helpers", () => {
  it("validates extension, type, emptiness and size", () => {
    expect(validateFile(pdf())).toBeNull();
    expect(validateFile(pdf("A.PDF"))).toBeNull();
    expect(validateFile(pdf("a.pdf", 10, ""))).toBeNull(); // some OSes report no type
    expect(validateFile(pdf("notes.txt", 10, "text/plain"))).toMatch(/Only PDF/);
    expect(validateFile(pdf("a.pdf", 10, "image/png"))).toMatch(/Unsupported/);
    expect(validateFile(pdf("a.pdf", 0))).toMatch(/empty/);
    expect(validateFile(pdf("a.pdf", 2 * 1024 * 1024), 1)).toMatch(/1 MB/);
  });

  it("adds files once and keeps rejected files with a reason", () => {
    const a = pdf("a.pdf");
    let items = addFiles([], [a, pdf("b.txt", 5, "text/plain")], 100);
    items = addFiles(items, [a], 100);
    expect(items.map((i) => [i.file.name, i.phase])).toEqual([["a.pdf", "ready"], ["b.txt", "rejected"]]);
    expect(items[1].error).toMatch(/Only PDF/);
  });

  it("polls only non-terminal uploaded documents and applies results", () => {
    const result = (doc: DocumentInfo): UploadResult => ({
      filename: doc.filename, duplicate: false, status: "queued", message: "", document_id: doc.id, job_id: 1, document: doc,
    });
    const items: UploadItem[] = [
      { key: "1", file: pdf(), phase: "uploaded", sent: 1, total: 1, result: result(makeDoc({ id: 1 })) },
      { key: "2", file: pdf(), phase: "uploaded", sent: 1, total: 1, result: result(makeDoc({ id: 2, stage: "completed", status: "completed" })) },
      { key: "3", file: pdf(), phase: "ready", sent: 0, total: 1 },
    ];
    expect(idsToPoll(items)).toEqual([1]);
    const next = applyDocuments(items, [makeDoc({ id: 1, stage: "completed", status: "completed" })]);
    expect(idsToPoll(next)).toEqual([]);
    expect(next[0].doc?.stage).toBe("completed");
  });

  it("backs off polling after failures", () => {
    expect(pollDelay(0)).toBe(2500);
    expect(pollDelay(1)).toBe(5000);
    expect(pollDelay(10)).toBe(30000);
  });
});

describe("status helpers", () => {
  it("reports real embedding progress only while embedding", () => {
    expect(embeddingProgress(makeDoc({ stage: "embedding", chunk_count: 40, embedded_chunks: 16 }))).toEqual({ done: 16, total: 40 });
    expect(embeddingProgress(makeDoc({ stage: "embedding", chunk_count: 40 }))).toBeNull();
    expect(embeddingProgress(makeDoc({ stage: "extracting", chunk_count: 0, embedded_chunks: 0 }))).toBeNull();
    expect(isTerminal("failed") && isTerminal("completed") && !isTerminal("retry_scheduled")).toBe(true);
  });
});

describe("format and highlight", () => {
  it("formats bytes and relative time", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(5 * 1024 * 1024)).toBe("5.0 MB");
    const now = Date.parse("2026-12-13T10:05:00Z");
    expect(formatRelative("2026-12-13T10:00:00Z", now)).toBe("5 min ago");
  });

  it("highlights query words without regex injection", () => {
    expect(queryTerms("The turbine (inspection)")).toEqual(["inspection", "turbine"]);
    const segs = highlightSegments("Turbine inspection found corrosion.", "turbine inspection");
    expect(segs.filter((s) => s.match).map((s) => s.text)).toEqual(["Turbine", "inspection"]);
    expect(highlightSegments("a+b (c)", "(.*+")).toEqual([{ text: "a+b (c)", match: false }]);
  });
});
