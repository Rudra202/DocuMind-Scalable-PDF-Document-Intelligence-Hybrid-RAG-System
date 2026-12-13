import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { DocumentInfo, SearchResponse, UploadResult } from "@/lib/types";

// --- mocks -------------------------------------------------------------------------------

const searchParams = new URLSearchParams();
const push = vi.fn();
const replace = vi.fn();
vi.mock("next/navigation", () => ({
  useSearchParams: () => searchParams,
  useRouter: () => ({ push, replace }),
  usePathname: () => "/search",
}));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    api: { ...actual.api, search: vi.fn(), getDocuments: vi.fn(), listDocuments: vi.fn(), stats: vi.fn() },
    uploadPdf: vi.fn(),
  };
});

vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }));

import { api, ApiError, API_BASE_URL, uploadPdf } from "@/lib/api";
import { SearchView } from "./search/search-view";
import { UploadManager } from "./upload/upload-manager";

function doc(over: Partial<DocumentInfo> = {}): DocumentInfo {
  return {
    id: 12, document_uid: "u", filename: "Harbour Survey.pdf", sha256: "b".repeat(64), file_size_bytes: 2048,
    page_count: null, chunk_count: 0, status: "pending", stage: "queued", extraction_status: "pending",
    ocr_status: "unknown", ocr_page_count: 0, error_code: null, error_message: null,
    created_at: "2026-12-13T10:00:00+00:00", updated_at: "2026-12-13T10:00:00+00:00", processed_at: null,
    searchable: false, job: { id: 34, status: "queued", attempts: 0, max_attempts: 3, available_at: null, started_at: null,
      completed_at: null, error_code: null, last_error: null }, ...over,
  };
}

const pdfFile = (name: string, type = "application/pdf") => new File([new Uint8Array(64)], name, { type, lastModified: 1 });

beforeEach(() => {
  vi.mocked(uploadPdf).mockReset();
  vi.mocked(api.search).mockReset();
  vi.mocked(api.getDocuments).mockReset();
  push.mockReset();
  replace.mockReset();
  for (const k of [...searchParams.keys()]) searchParams.delete(k);
});

// --- upload ------------------------------------------------------------------------------

describe("UploadManager", () => {
  it("lists selected files, rejects non-PDFs and allows removing files before upload", async () => {
    const user = userEvent.setup({ applyAccept: false });
    render(<UploadManager />);
    await user.upload(screen.getByTestId("file-input"), [pdfFile("report.pdf"), pdfFile("notes.txt", "text/plain")]);
    const rows = screen.getAllByTestId("upload-row");
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText("Ready to upload")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Only PDF files (.pdf) are accepted.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Upload 1 file$/ })).toBeEnabled();

    await user.click(screen.getByRole("button", { name: "Remove notes.txt" }));
    expect(screen.getAllByTestId("upload-row")).toHaveLength(1);
  });

  it("uploads, shows document and job ids, then polls status until completed", async () => {
    const result: UploadResult = {
      filename: "report.pdf", duplicate: false, status: "queued", message: "Uploaded and queued for processing.",
      document_id: 12, job_id: 34, document: doc({ filename: "report.pdf" }),
    };
    vi.mocked(uploadPdf).mockImplementation((_file, onProgress) => {
      onProgress?.(32, 64);
      return { promise: Promise.resolve(result), abort: vi.fn() };
    });
    vi.mocked(api.getDocuments).mockResolvedValue({
      items: [doc({ filename: "report.pdf", status: "completed", stage: "completed", page_count: 3, chunk_count: 7,
        extraction_status: "completed", embedded_chunks: 7 })],
    });
    const user = userEvent.setup();
    render(<UploadManager />);
    await user.upload(screen.getByTestId("file-input"), pdfFile("report.pdf"));
    await user.click(screen.getByRole("button", { name: /Upload 1 file/ }));

    expect(await screen.findByText(/Document #12 · Job #34/)).toBeInTheDocument();
    const row = screen.getByTestId("upload-row");
    expect(within(row).getByText("Uploaded")).toBeInTheDocument();
    expect(within(row).getByText("Queued")).toBeInTheDocument();
    // Polling replaces the stage with the backend's state (2.5 s interval).
    expect(await within(row).findByText("Completed", {}, { timeout: 4000 })).toBeInTheDocument();
    expect(api.getDocuments).toHaveBeenCalledWith([12], expect.anything());
    expect(screen.getByText(/3 pages · 7 chunks/)).toBeInTheDocument();
  });

  it("shows duplicate detection and per-file server errors", async () => {
    vi.mocked(uploadPdf)
      .mockImplementationOnce(() => ({
        promise: Promise.resolve({
          filename: "copy.pdf", duplicate: true, status: "duplicate", message: "dup", document_id: 5, job_id: null,
          document: doc({ id: 5, filename: "original.pdf", status: "completed", stage: "completed" }),
        } as UploadResult),
        abort: vi.fn(),
      }))
      .mockImplementationOnce(() => ({
        promise: Promise.reject(new ApiError("file content is not a PDF (missing %PDF- signature)", 415, "not_pdf")),
        abort: vi.fn(),
      }));
    const user = userEvent.setup();
    render(<UploadManager />);
    await user.upload(screen.getByTestId("file-input"), [pdfFile("copy.pdf"), pdfFile("fake.pdf")]);
    await user.click(screen.getByRole("button", { name: /Upload 2 files/ }));
    expect(await screen.findByText("Duplicate")).toBeInTheDocument();
    expect(screen.getByText(/Same content as “original.pdf” already in the library/)).toBeInTheDocument();
    expect(await screen.findByText("file content is not a PDF (missing %PDF- signature)")).toBeInTheDocument();
    expect(screen.getByText("Upload failed")).toBeInTheDocument();
    expect(api.getDocuments).not.toHaveBeenCalled(); // duplicate already completed: nothing to poll
  });
});

// --- search ------------------------------------------------------------------------------

const searchResponse: SearchResponse = {
  query: "turbine corrosion", mode: "hybrid", top_k: 10, candidates: 40, rrf_k: 60, model: "BAAI/bge-small-en-v1.5",
  fts_match: "all_terms", result_count: 1, warnings: [], timings_ms: { total_ms: 41.2 }, reranked: false, rerank_model: null,
  results: [{
    rank: 1, chunk_id: 9, document_id: 12, document_uid: "u", filename: "Harbour Survey.pdf", sha256: "b".repeat(64),
    page_number: 2, chunk_index: 1, char_start: 0, char_end: 60,
    text: "The quarterly turbine inspection found corrosion on blade seven.", rrf_score: 0.0328,
    fts_rank: 1, fts_score: 0.3, vector_rank: 2, vector_distance: 0.2, vector_similarity: 0.8,
    rerank_score: null, rank_before_rerank: null,
  }],
};

describe("SearchView", () => {
  it("submits on Enter by updating the URL", async () => {
    const user = userEvent.setup();
    render(<SearchView />);
    await user.type(screen.getByLabelText("Search query"), "turbine corrosion{Enter}");
    expect(push).toHaveBeenCalledWith("/search?q=turbine+corrosion");
  });

  it("renders results with document, page, snippet, score and a link to the PDF page", async () => {
    searchParams.set("q", "turbine corrosion");
    vi.mocked(api.search).mockResolvedValue(searchResponse);
    render(<SearchView />);
    const card = await screen.findByTestId("search-result");
    expect(api.search).toHaveBeenCalledWith({ query: "turbine corrosion", mode: "hybrid", top_k: 10, rerank: null }, expect.anything());
    expect(within(card).getByText("Harbour Survey.pdf")).toBeInTheDocument();
    expect(within(card).getByText("Page 2")).toBeInTheDocument();
    expect(within(card).getByText(/matched by keyword #1 and semantic #2/)).toBeInTheDocument();
    expect(within(card).getByText("RRF score: 0.0328")).toBeInTheDocument();
    expect(within(card).getByText("corrosion").tagName).toBe("MARK");
    const open = within(card).getByRole("link", { name: /Open PDF at page 2/ });
    expect(open).toHaveAttribute("href", `${API_BASE_URL}/documents/12/file#page=2`);
    expect(open).toHaveAttribute("target", "_blank");
    expect(within(card).getByRole("link", { name: /Download/ })).toHaveAttribute("href", `${API_BASE_URL}/documents/12/file?download=true`);
  });

  it("shows an empty-results state", async () => {
    searchParams.set("q", "nothing matches");
    vi.mocked(api.search).mockResolvedValue({ ...searchResponse, query: "nothing matches", result_count: 0, results: [] });
    render(<SearchView />);
    expect(await screen.findByText("No results")).toBeInTheDocument();
  });

  it("shows API errors with a retry action", async () => {
    searchParams.set("q", "turbine");
    vi.mocked(api.search).mockRejectedValue(new ApiError("Cannot reach the DocuMind API at http://127.0.0.1:8000.", 0));
    render(<SearchView />);
    expect(await screen.findByText("Search failed")).toBeInTheDocument();
    expect(screen.getByText(/Cannot reach the DocuMind API/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Try again/ })).toBeInTheDocument();
  });
});
