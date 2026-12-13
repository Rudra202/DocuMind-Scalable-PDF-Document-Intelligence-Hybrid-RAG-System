"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Download, ExternalLink, FileText, Library, RefreshCw, Search, Upload } from "lucide-react";

import { EmptyState, ErrorState, PageHeader, StageBadge } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { api, ApiError, documentFileUrl } from "@/lib/api";
import { formatBytes, formatDateTime, formatNumber } from "@/lib/format";
import { isTerminal, STATUS_FILTERS } from "@/lib/status";
import type { DocumentList, DocumentStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 20;
const AUTO_REFRESH_MS = 5_000;
const SORTS = [
  { value: "newest", label: "Newest first" },
  { value: "oldest", label: "Oldest first" },
  { value: "name", label: "Name (A–Z)" },
  { value: "largest", label: "Largest first" },
];
const ALL = "all"; // Radix Select items cannot use an empty string value

export function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setV(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return v;
}

export function DocumentLibrary() {
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<DocumentStatus | "">("");
  const [sort, setSort] = useState("newest");
  const [page, setPage] = useState(0);
  const [data, setData] = useState<DocumentList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [doneKey, setDoneKey] = useState<string | null>(null);
  const q = useDebounced(query.trim(), 300);
  const requestKey = `${q}|${status}|${sort}|${page}|${tick}`;
  const loading = doneKey !== requestKey; // derived: true until the current request settles

  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    api
      .listDocuments({ q, status, sort, limit: PAGE_SIZE, offset: page * PAGE_SIZE }, controller.signal)
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return;
        setError(e instanceof ApiError ? e.message : "Could not load documents.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setDoneKey(requestKey);
      });
    return () => controller.abort();
  }, [q, status, sort, page, requestKey]);

  // Keep the page fresh while any visible document is still being processed.
  const hasActive = data?.items.some((d) => !isTerminal(d.stage)) ?? false;
  useEffect(() => {
    if (!hasActive) return;
    const id = setTimeout(reload, AUTO_REFRESH_MS);
    return () => clearTimeout(id);
  }, [hasActive, data, reload]);

  const total = data?.total ?? 0;
  const from = total === 0 ? 0 : page * PAGE_SIZE + 1;
  const to = Math.min(total, (page + 1) * PAGE_SIZE);
  const filtered = Boolean(q || status);

  return (
    <>
      <PageHeader
        title="Document Library"
        description="Every PDF registered in DocuMind, with its processing status."
        actions={
          <>
            <Button variant="outline" onClick={reload} disabled={loading}>
              <RefreshCw className={cn(loading && "animate-spin")} /> Refresh
            </Button>
            <Button asChild>
              <Link href="/upload">
                <Upload /> Upload PDFs
              </Link>
            </Button>
          </>
        }
      />

      <div className="mb-4 flex flex-col gap-3 md:flex-row md:items-center">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setPage(0);
            }}
            placeholder="Filter by filename…"
            aria-label="Filter by filename"
            className="h-9 bg-background pl-8"
            maxLength={200}
          />
        </div>
        <div className="flex gap-3">
          <Select
            value={status || ALL}
            onValueChange={(v) => {
              setStatus(v === ALL ? "" : (v as DocumentStatus));
              setPage(0);
            }}
          >
            <SelectTrigger className="h-9 w-40 bg-background" aria-label="Filter by status">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {STATUS_FILTERS.map((f) => (
                <SelectItem key={f.label} value={f.value || ALL}>
                  {f.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select
            value={sort}
            onValueChange={(v) => {
              setSort(v);
              setPage(0);
            }}
          >
            <SelectTrigger className="h-9 w-40 bg-background" aria-label="Sort documents">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {SORTS.map((s) => (
                <SelectItem key={s.value} value={s.value}>
                  {s.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {error && !data ? (
        <ErrorState title="Could not load documents" message={error} onRetry={reload} />
      ) : (
        <>
          {error ? (
            <div className="mb-4">
              <ErrorState title="Refresh failed, showing the last data" message={error} onRetry={reload} />
            </div>
          ) : null}
          {data && data.items.length === 0 ? (
            filtered ? (
              <EmptyState
                icon={Search}
                title="No matching documents"
                description="No document matches the current filters."
                action={
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      setQuery("");
                      setStatus("");
                    }}
                  >
                    Clear filters
                  </Button>
                }
              />
            ) : (
              <EmptyState
                icon={Library}
                title="Your library is empty"
                description="Upload PDFs to start building a searchable library."
                action={
                  <Button asChild size="sm">
                    <Link href="/upload">
                      <Upload /> Upload PDFs
                    </Link>
                  </Button>
                }
              />
            )
          ) : (
            <Card className="gap-0 overflow-hidden py-0 shadow-xs">
              <Table>
                <TableHeader className="bg-muted/40">
                  <TableRow>
                    <TableHead className="min-w-64 pl-4">Document</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead className="text-right">Pages</TableHead>
                    <TableHead className="text-right">Chunks</TableHead>
                    <TableHead className="text-right">Size</TableHead>
                    <TableHead>Added</TableHead>
                    <TableHead className="pr-4 text-right">Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {!data
                    ? Array.from({ length: 6 }, (_, i) => (
                        <TableRow key={i}>
                          <TableCell colSpan={7} className="px-4">
                            <Skeleton className="h-8 w-full" />
                          </TableCell>
                        </TableRow>
                      ))
                    : data.items.map((d) => (
                        <TableRow key={d.id} className="align-top">
                          <TableCell className="max-w-md pl-4 whitespace-normal">
                            <div className="flex items-start gap-2.5">
                              <FileText className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                              <div className="min-w-0">
                                <p className="font-medium break-all" title={d.filename}>
                                  {d.filename}
                                </p>
                                <p className="mt-0.5 font-mono text-[11px] text-muted-foreground" title={`SHA-256 ${d.sha256}`}>
                                  #{d.id} · {d.sha256.slice(0, 12)}
                                  {d.ocr_page_count > 0 ? ` · OCR on ${d.ocr_page_count} page${d.ocr_page_count === 1 ? "" : "s"}` : ""}
                                </p>
                                {d.stage === "failed" ? (
                                  <p className="mt-1 text-xs text-destructive">
                                    {d.error_code ? <span className="font-medium">{d.error_code}: </span> : null}
                                    {d.error_message ?? "Processing failed."}
                                  </p>
                                ) : null}
                                {d.stage === "retry_scheduled" && d.job?.last_error ? (
                                  <p className="mt-1 text-xs text-muted-foreground">
                                    Attempt {d.job.attempts}/{d.job.max_attempts} failed: {d.job.last_error}
                                  </p>
                                ) : null}
                              </div>
                            </div>
                          </TableCell>
                          <TableCell>
                            <StageBadge stage={d.stage} />
                          </TableCell>
                          <TableCell className="text-right tabular-nums">{formatNumber(d.page_count)}</TableCell>
                          <TableCell className="text-right tabular-nums">
                            {d.extraction_status === "completed" ? formatNumber(d.chunk_count) : "—"}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">{formatBytes(d.file_size_bytes)}</TableCell>
                          <TableCell className="text-muted-foreground">{formatDateTime(d.created_at)}</TableCell>
                          <TableCell className="pr-4">
                            <div className="flex justify-end gap-1">
                              <Tooltip>
                                <TooltipTrigger asChild>
                                  <Button variant="ghost" size="icon-sm" asChild>
                                    <a href={documentFileUrl(d.id)} target="_blank" rel="noreferrer" aria-label={`Open ${d.filename}`}>
                                      <ExternalLink />
                                    </a>
                                  </Button>
                                </TooltipTrigger>
                                <TooltipContent>Open PDF</TooltipContent>
                              </Tooltip>
                              <Tooltip>
                                <TooltipTrigger asChild>
                                  <Button variant="ghost" size="icon-sm" asChild>
                                    <a href={documentFileUrl(d.id, { download: true })} aria-label={`Download ${d.filename}`}>
                                      <Download />
                                    </a>
                                  </Button>
                                </TooltipTrigger>
                                <TooltipContent>Download</TooltipContent>
                              </Tooltip>
                            </div>
                          </TableCell>
                        </TableRow>
                      ))}
                </TableBody>
              </Table>
              <div className="flex items-center justify-between border-t px-4 py-3 text-sm text-muted-foreground">
                <span>
                  {data ? `${formatNumber(from)}–${formatNumber(to)} of ${formatNumber(total)}` : "Loading…"}
                  {hasActive ? " · auto-refreshing while documents are processing" : ""}
                </span>
                <div className="flex gap-2">
                  <Button variant="outline" size="sm" onClick={() => setPage((p) => p - 1)} disabled={page === 0 || loading}>
                    <ChevronLeft /> Previous
                  </Button>
                  <Button variant="outline" size="sm" onClick={() => setPage((p) => p + 1)} disabled={to >= total || loading}>
                    Next <ChevronRight />
                  </Button>
                </div>
              </div>
            </Card>
          )}
        </>
      )}
    </>
  );
}
