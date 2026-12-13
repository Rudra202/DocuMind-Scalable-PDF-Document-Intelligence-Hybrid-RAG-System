"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  CheckCircle2,
  Copy,
  ExternalLink,
  FileText,
  FileUp,
  Loader2,
  Trash2,
  UploadCloud,
  WifiOff,
  X,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";

import { PageHeader, Pill, StageBadge } from "@/components/common";
import { useHealth } from "@/components/health-provider";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { api, ApiError, documentFileUrl, uploadPdf } from "@/lib/api";
import { formatBytes, formatNumber } from "@/lib/format";
import { embeddingProgress, STAGE_META } from "@/lib/status";
import {
  addFiles,
  applyDocuments,
  DEFAULT_MAX_UPLOAD_MB,
  idsToPoll,
  pollDelay,
  type UploadItem,
} from "@/lib/upload";
import { cn } from "@/lib/utils";

export function UploadManager() {
  const { health } = useHealth();
  const maxMb = health?.upload?.max_size_mb ?? DEFAULT_MAX_UPLOAD_MB;
  const [items, setItems] = useState<UploadItem[]>([]);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [pollFailures, setPollFailures] = useState(0);
  const [pollTick, setPollTick] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<(() => void) | null>(null);
  const cancelledRef = useRef(false);

  const onFiles = useCallback(
    (files: FileList | File[] | null) => {
      if (!files || files.length === 0) return;
      // Copy now: an <input>'s FileList is live and is emptied when the input is reset below,
      // before React runs the state updater.
      const picked = Array.from(files);
      setItems((prev) => addFiles(prev, picked, maxMb));
    },
    [maxMb],
  );

  const update = (key: string, patch: Partial<UploadItem>) =>
    setItems((prev) => prev.map((i) => (i.key === key ? { ...i, ...patch } : i)));

  // Upload the ready files one after another (gentle on the local backend, clear per-file state).
  async function startUpload() {
    const queue = items.filter((i) => i.phase === "ready");
    if (queue.length === 0) return;
    setBusy(true);
    cancelledRef.current = false;
    let ok = 0;
    let dup = 0;
    let failed = 0;
    for (const item of queue) {
      if (cancelledRef.current) break;
      update(item.key, { phase: "uploading", sent: 0, error: undefined });
      const handle = uploadPdf(item.file, (sent, total) => update(item.key, { sent, total }));
      abortRef.current = handle.abort;
      try {
        const result = await handle.promise;
        update(item.key, { phase: "uploaded", result, doc: result.document, sent: item.file.size });
        if (result.duplicate) dup++;
        else ok++;
      } catch (e) {
        const message = e instanceof ApiError ? e.message : "Upload failed.";
        const cancelled = e instanceof ApiError && e.code === "aborted";
        update(item.key, { phase: cancelled ? "ready" : "error", error: cancelled ? undefined : message });
        if (!cancelled) failed++;
      } finally {
        abortRef.current = null;
      }
    }
    setBusy(false);
    if (ok || dup || failed) {
      const parts = [ok && `${ok} queued`, dup && `${dup} duplicate`, failed && `${failed} failed`].filter(Boolean);
      (failed ? toast.error : toast.success)(`Upload finished: ${parts.join(", ")}`);
    }
  }

  function cancelUpload() {
    cancelledRef.current = true;
    abortRef.current?.();
  }

  // Poll processing status for uploaded documents until each is completed or failed.
  const pollKey = idsToPoll(items).join(",");
  useEffect(() => {
    if (!pollKey) return;
    const ids = pollKey.split(",").map(Number);
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api
        .getDocuments(ids, controller.signal)
        .then(({ items: docs }) => {
          setItems((prev) => applyDocuments(prev, docs));
          setPollFailures(0);
          setPollTick((t) => t + 1); // schedule the next round
        })
        .catch(() => {
          if (!controller.signal.aborted) setPollFailures((n) => n + 1);
        });
    }, pollDelay(pollFailures));
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
    // Not keyed on `items`: upload progress updates must not keep resetting the timer.
  }, [pollKey, pollFailures, pollTick]);

  const ready = items.filter((i) => i.phase === "ready").length;
  const removable = items.filter((i) => i.phase !== "uploading").length;

  return (
    <>
      <PageHeader
        title="Upload Documents"
        description="Add PDFs to your library. Each file is validated, de-duplicated by SHA-256 and queued for processing."
      />

      <div className="grid gap-6 lg:grid-cols-5">
        <div className="space-y-6 lg:col-span-3">
          <div
            role="button"
            tabIndex={0}
            aria-label="Drop PDF files here or press Enter to browse"
            onClick={() => inputRef.current?.click()}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                inputRef.current?.click();
              }
            }}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              onFiles(e.dataTransfer.files);
            }}
            className={cn(
              "flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed bg-background px-6 py-12 text-center transition-colors outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
              dragging ? "border-primary bg-primary/5" : "border-border hover:border-primary/50 hover:bg-muted/30",
            )}
          >
            <span className="mb-4 flex size-12 items-center justify-center rounded-full bg-primary/10 text-primary">
              <UploadCloud className="size-6" />
            </span>
            <p className="text-sm font-medium">Drag and drop PDF files here</p>
            <p className="mt-1 text-sm text-muted-foreground">or</p>
            <Button
              type="button"
              variant="outline"
              className="mt-3"
              onClick={(e) => {
                e.stopPropagation();
                inputRef.current?.click();
              }}
            >
              <FileUp /> Browse files
            </Button>
            <p className="mt-4 text-xs text-muted-foreground">PDF only · up to {maxMb} MB per file · multiple files allowed</p>
            <input
              ref={inputRef}
              type="file"
              accept="application/pdf,.pdf"
              multiple
              className="sr-only"
              data-testid="file-input"
              onChange={(e) => {
                onFiles(e.target.files);
                e.target.value = ""; // allow selecting the same file again after removing it
              }}
            />
          </div>

          <Card className="shadow-xs">
            <CardHeader className="flex flex-row items-center justify-between gap-3">
              <div>
                <CardTitle>Files</CardTitle>
                <CardDescription>
                  {items.length === 0 ? "No files selected yet." : `${items.length} file${items.length === 1 ? "" : "s"}`}
                </CardDescription>
              </div>
              <div className="flex gap-2">
                {removable > 0 && !busy ? (
                  <Button variant="ghost" size="sm" onClick={() => setItems((p) => p.filter((i) => i.phase === "uploading"))}>
                    <Trash2 /> Clear list
                  </Button>
                ) : null}
                {busy ? (
                  <Button variant="outline" onClick={cancelUpload}>
                    <X /> Cancel
                  </Button>
                ) : (
                  <Button onClick={startUpload} disabled={ready === 0}>
                    <UploadCloud /> Upload {ready > 0 ? `${ready} file${ready === 1 ? "" : "s"}` : ""}
                  </Button>
                )}
              </div>
            </CardHeader>
            <CardContent>
              {pollFailures > 0 ? (
                <p className="mb-3 flex items-center gap-2 rounded-md bg-warning/10 px-3 py-2 text-xs">
                  <WifiOff className="size-3.5" /> Status updates failed {pollFailures} time{pollFailures === 1 ? "" : "s"};
                  retrying in {Math.round(pollDelay(pollFailures) / 1000)} s.
                </p>
              ) : null}
              {items.length === 0 ? (
                <p className="py-6 text-center text-sm text-muted-foreground">Selected files will appear here.</p>
              ) : (
                <ul className="divide-y" aria-label="Selected files">
                  {items.map((item) => (
                    <UploadRow
                      key={item.key}
                      item={item}
                      onRemove={
                        item.phase === "uploading"
                          ? undefined
                          : () => setItems((p) => p.filter((i) => i.key !== item.key))
                      }
                    />
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </div>

        <Card className="h-fit shadow-xs lg:col-span-2">
          <CardHeader>
            <CardTitle>What happens after upload</CardTitle>
            <CardDescription>The same pipeline as the command-line ingestion.</CardDescription>
          </CardHeader>
          <CardContent>
            <ol className="space-y-4 text-sm">
              {[
                ["Validation", "Extension, content type, PDF signature and size are checked on the server."],
                ["De-duplication", "Identical content (same SHA-256) is detected; no duplicate document or job is created."],
                ["Queued", "A job is added to the PostgreSQL queue and the original is stored by its hash."],
                ["Processing", "A worker extracts text (OCR when needed), chunks pages and computes embeddings."],
                ["Searchable", "Completed documents appear in hybrid search with page numbers."],
              ].map(([title, text], i) => (
                <li key={title} className="flex gap-3">
                  <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-semibold">
                    {i + 1}
                  </span>
                  <div>
                    <p className="font-medium">{title}</p>
                    <p className="text-muted-foreground">{text}</p>
                  </div>
                </li>
              ))}
            </ol>
            <p className="mt-5 rounded-md bg-muted/50 px-3 py-2 text-xs text-muted-foreground">
              Processing needs a running worker:{" "}
              <code className="font-mono">python -m docintel worker</code>
            </p>
          </CardContent>
        </Card>
      </div>
    </>
  );
}

function UploadRow({ item, onRemove }: { item: UploadItem; onRemove?: () => void }) {
  const doc = item.doc ?? item.result?.document;
  const pct = item.total > 0 ? Math.round((item.sent / item.total) * 100) : 0;
  const progress = doc ? embeddingProgress(doc) : null;
  return (
    <li className="py-3" data-testid="upload-row">
      <div className="flex items-start gap-3">
        <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-md bg-muted">
          <FileText className="size-4 text-muted-foreground" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <p className="truncate text-sm font-medium" title={item.file.name}>
              {item.file.name}
            </p>
            <span className="text-xs text-muted-foreground">{formatBytes(item.file.size)}</span>
          </div>

          <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs">
            {item.phase === "ready" ? <Pill tone="neutral">Ready to upload</Pill> : null}
            {item.phase === "rejected" ? (
              <Pill tone="danger">
                <XCircle className="size-3" /> Not accepted
              </Pill>
            ) : null}
            {item.phase === "error" ? (
              <Pill tone="danger">
                <XCircle className="size-3" /> Upload failed
              </Pill>
            ) : null}
            {item.phase === "uploading" ? (
              <Pill tone="progress">
                <Loader2 className="size-3 animate-spin" /> Uploading {pct}%
              </Pill>
            ) : null}
            {item.phase === "uploaded" && item.result ? (
              <>
                {item.result.duplicate ? (
                  <Pill tone="info">
                    <Copy className="size-3" /> Duplicate
                  </Pill>
                ) : (
                  <Pill tone="success">
                    <CheckCircle2 className="size-3" /> Uploaded
                  </Pill>
                )}
                {doc ? <StageBadge stage={doc.stage} /> : null}
                <span className="text-muted-foreground">
                  Document #{item.result.document_id}
                  {item.result.job_id ? ` · Job #${item.result.job_id}` : ""}
                </span>
              </>
            ) : null}
          </div>

          {item.phase === "uploading" ? (
            <Progress value={pct} className="mt-2 h-1.5" aria-label={`Upload progress ${pct}%`} />
          ) : null}

          {item.error ? <p className="mt-1.5 text-xs text-destructive">{item.error}</p> : null}

          {item.phase === "uploaded" && item.result?.duplicate ? (
            <p className="mt-1.5 text-xs text-muted-foreground">
              Same content as “{item.result.document.filename}” already in the library. Nothing new was queued.
            </p>
          ) : null}

          {doc && item.phase === "uploaded" ? (
            <div className="mt-1.5 text-xs text-muted-foreground">
              {doc.stage === "completed" ? (
                <span>
                  {formatNumber(doc.page_count ?? 0)} pages · {formatNumber(doc.chunk_count)} chunks ·{" "}
                  <a className="text-primary hover:underline" href={documentFileUrl(doc.id)} target="_blank" rel="noreferrer">
                    Open PDF <ExternalLink className="inline size-3" />
                  </a>{" "}
                  ·{" "}
                  <Link className="text-primary hover:underline" href="/search">
                    Search it
                  </Link>
                </span>
              ) : doc.stage === "failed" ? (
                <span className="text-destructive">
                  {doc.error_code ? `${doc.error_code}: ` : ""}
                  {doc.error_message ?? "Processing failed."}
                </span>
              ) : progress ? (
                <span>
                  {formatNumber(progress.done)} of {formatNumber(progress.total)} chunks embedded
                </span>
              ) : (
                <span>{STAGE_META[doc.stage].description}</span>
              )}
            </div>
          ) : null}
        </div>
        {onRemove ? (
          <Button variant="ghost" size="icon-sm" aria-label={`Remove ${item.file.name}`} onClick={onRemove}>
            <X />
          </Button>
        ) : null}
      </div>
    </li>
  );
}
