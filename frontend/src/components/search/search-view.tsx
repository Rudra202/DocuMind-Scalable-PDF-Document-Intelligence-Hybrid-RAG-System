"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Download, ExternalLink, FileSearch, FileText, Loader2, Search as SearchIcon } from "lucide-react";

import { EmptyState, ErrorState, PageHeader, Pill } from "@/components/common";
import { useHealth } from "@/components/health-provider";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { api, ApiError, documentFileUrl } from "@/lib/api";
import { highlightSegments } from "@/lib/highlight";
import type { SearchHit, SearchMode, SearchResponse } from "@/lib/types";

const MODES: { value: SearchMode; label: string; hint: string }[] = [
  { value: "hybrid", label: "Hybrid", hint: "Keyword + semantic, fused with RRF" },
  { value: "fts", label: "Keyword", hint: "PostgreSQL full-text search" },
  { value: "vector", label: "Semantic", hint: "pgvector embedding similarity" },
];
const TOP_KS = [5, 10, 20, 50];

function parseMode(v: string | null): SearchMode {
  return v === "fts" || v === "vector" ? v : "hybrid";
}

function parseTopK(v: string | null): number {
  const n = Number(v);
  return TOP_KS.includes(n) ? n : 10;
}

export function SearchView() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const { health } = useHealth();

  const urlQuery = params.get("q") ?? "";
  const urlMode = parseMode(params.get("mode"));
  const urlTopK = parseTopK(params.get("k"));
  const urlRerank = params.get("rerank");
  const urlNonce = params.get("t"); // set when the same search is submitted again
  const urlKey = [urlQuery, urlMode, urlTopK, urlRerank, urlNonce].join("|");
  const hasQuery = urlQuery.trim().length > 0;

  const [input, setInput] = useState(urlQuery);
  const [mode, setMode] = useState<SearchMode>(urlMode);
  const [topK, setTopK] = useState(urlTopK);
  const [rerank, setRerank] = useState<boolean | null>(urlRerank === null ? null : urlRerank === "1");
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [doneKey, setDoneKey] = useState<string | null>(null);
  const [syncedKey, setSyncedKey] = useState(urlKey);
  const inputRef = useRef<HTMLInputElement>(null);
  const loading = hasQuery && doneKey !== urlKey;

  // The URL is the source of truth for the executed search (shareable, back button works).
  // When it changes (navigation), reset the form to match: adjusting state during render.
  if (syncedKey !== urlKey) {
    setSyncedKey(urlKey);
    setInput(urlQuery);
    setMode(urlMode);
    setTopK(urlTopK);
  }

  const rerankAvailable = Boolean(health?.reranker);
  const rerankDefault = health?.reranker?.enabled_by_default ?? false;
  const rerankOn = rerank ?? rerankDefault;

  useEffect(() => {
    if (!urlQuery.trim()) return;
    const controller = new AbortController();
    api
      .search(
        { query: urlQuery, mode: urlMode, top_k: urlTopK, rerank: urlRerank === null ? null : urlRerank === "1" },
        controller.signal,
      )
      .then((r) => {
        setResponse(r);
        setError(null);
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return;
        setResponse(null);
        setError(e instanceof ApiError ? e.message : "Search failed.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setDoneKey(urlKey);
      });
    return () => controller.abort();
  }, [urlQuery, urlMode, urlTopK, urlRerank, urlKey]);

  function submit(e?: React.FormEvent) {
    e?.preventDefault();
    const q = input.trim();
    if (!q) {
      inputRef.current?.focus();
      return;
    }
    const sp = new URLSearchParams({ q });
    if (mode !== "hybrid") sp.set("mode", mode);
    if (topK !== 10) sp.set("k", String(topK));
    if (rerank !== null && rerank !== rerankDefault) sp.set("rerank", rerank ? "1" : "0");
    const next = `${pathname}?${sp.toString()}`;
    if (sp.toString() === params.toString()) {
      // Same search again: force a re-run (e.g. after new documents were processed).
      router.replace(`${next}&t=${Date.now()}`);
    } else {
      router.push(next);
    }
  }

  return (
    <>
      <PageHeader title="Search" description="Hybrid search across every processed PDF, down to the page." />

      <Card className="mb-6 shadow-xs">
        <CardContent>
          <form onSubmit={submit} className="space-y-3" role="search">
            <div className="flex flex-col gap-2 sm:flex-row">
              <div className="relative flex-1">
                <SearchIcon className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
                <Input
                  ref={inputRef}
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  placeholder="Ask a question or type keywords, e.g. “late delivery penalty”"
                  aria-label="Search query"
                  maxLength={1000}
                  autoFocus
                  className="h-10 bg-background pl-9 text-[15px]"
                />
              </div>
              <Button type="submit" className="h-10 px-5" disabled={loading}>
                {loading ? <Loader2 className="animate-spin" /> : <SearchIcon />} Search
              </Button>
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
              <label className="flex items-center gap-2 text-muted-foreground">
                Mode
                <Select value={mode} onValueChange={(v) => setMode(v as SearchMode)}>
                  <SelectTrigger size="sm" className="w-32 bg-background" aria-label="Search mode">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {MODES.map((m) => (
                      <SelectItem key={m.value} value={m.value}>
                        {m.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </label>
              <label className="flex items-center gap-2 text-muted-foreground">
                Results
                <Select value={String(topK)} onValueChange={(v) => setTopK(Number(v))}>
                  <SelectTrigger size="sm" className="w-20 bg-background" aria-label="Number of results">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {TOP_KS.map((k) => (
                      <SelectItem key={k} value={String(k)}>
                        {k}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </label>
              {rerankAvailable ? (
                <label className="flex cursor-pointer items-center gap-2 text-muted-foreground" title="Local cross-encoder: better ranking, ~1–2 s slower per query">
                  <input
                    type="checkbox"
                    className="size-4 accent-[var(--primary)]"
                    checked={rerankOn}
                    onChange={(e) => setRerank(e.target.checked)}
                  />
                  Rerank results (slower, more precise)
                </label>
              ) : null}
              <span className="text-xs text-muted-foreground">{MODES.find((m) => m.value === mode)?.hint}</span>
            </div>
          </form>
        </CardContent>
      </Card>

      {!hasQuery ? (
        <EmptyState
          icon={FileSearch}
          title="Search your documents"
          description="Results show the document, the page and the matching passage. Open any result directly at its page."
        />
      ) : error && !loading ? (
        <ErrorState title="Search failed" message={error} onRetry={() => submit()} />
      ) : loading && !response ? (
        <div className="space-y-3" aria-busy="true" aria-label="Searching">
          {Array.from({ length: 4 }, (_, i) => (
            <Skeleton key={i} className="h-32 w-full rounded-xl" />
          ))}
        </div>
      ) : !response ? null : (
        <section aria-label="Search results" className={loading ? "opacity-60 transition-opacity" : undefined}>
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-sm text-muted-foreground">
            <p>
              <span className="font-medium text-foreground">{response.result_count}</span> result
              {response.result_count === 1 ? "" : "s"} for “{response.query}”
              {response.timings_ms.total_ms !== undefined ? ` · ${Math.round(response.timings_ms.total_ms)} ms` : ""}
            </p>
            <div className="flex flex-wrap gap-1.5">
              <Pill tone="neutral">{MODES.find((m) => m.value === response.mode)?.label ?? response.mode}</Pill>
              {response.reranked ? <Pill tone="progress">Reranked</Pill> : null}
            </div>
          </div>
          {response.warnings.length > 0 ? (
            <div className="mb-3 space-y-1">
              {response.warnings.map((w) => (
                <p key={w} className="flex items-start gap-2 rounded-md bg-warning/10 px-3 py-2 text-xs">
                  <AlertTriangle className="mt-0.5 size-3.5 shrink-0" /> {w}
                </p>
              ))}
            </div>
          ) : null}
          {response.results.length === 0 ? (
            <EmptyState
              icon={SearchIcon}
              title="No results"
              description="No processed document matches this query. Try other words, or check that your documents have finished processing."
            />
          ) : (
            <ol className="space-y-3">
              {response.results.map((hit) => (
                <ResultCard key={hit.chunk_id} hit={hit} query={response.query} reranked={response.reranked} />
              ))}
            </ol>
          )}
        </section>
      )}
    </>
  );
}

function ResultCard({ hit, query, reranked }: { hit: SearchHit; query: string; reranked: boolean }) {
  const [expanded, setExpanded] = useState(false);
  const long = hit.text.length > 420;
  const score = reranked && hit.rerank_score !== null ? hit.rerank_score : hit.rrf_score;
  const scoreLabel = reranked && hit.rerank_score !== null ? "Rerank score" : "RRF score";
  const matchedBy = [
    hit.fts_rank !== null ? `keyword #${hit.fts_rank}` : null,
    hit.vector_rank !== null ? `semantic #${hit.vector_rank}` : null,
  ].filter(Boolean);
  return (
    <li>
      <Card className="gap-3 py-4 shadow-xs transition-shadow hover:shadow-sm" data-testid="search-result">
        <CardContent className="space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex min-w-0 items-start gap-3">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-sm font-semibold text-primary">
                {hit.rank}
              </span>
              <div className="min-w-0">
                <p className="font-medium break-all">
                  <FileText className="mr-1.5 inline size-4 align-[-3px] text-muted-foreground" />
                  {hit.filename}
                </p>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  <span className="font-medium text-foreground">Page {hit.page_number}</span>
                  {matchedBy.length ? ` · matched by ${matchedBy.join(" and ")}` : ""}
                  {reranked && hit.rank_before_rerank !== null ? ` · was #${hit.rank_before_rerank} before rerank` : ""}
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <span className="text-xs text-muted-foreground tabular-nums" title={scoreLabel}>
                {scoreLabel}: {score.toFixed(4)}
              </span>
            </div>
          </div>

          <p className={`text-sm leading-relaxed text-foreground/90 whitespace-pre-line ${!expanded && long ? "line-clamp-4" : ""}`}>
            {highlightSegments(hit.text, query).map((s, i) =>
              s.match ? (
                <mark key={i} className="rounded-sm bg-warning/30 px-0.5 text-foreground">
                  {s.text}
                </mark>
              ) : (
                <span key={i}>{s.text}</span>
              ),
            )}
          </p>

          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" asChild>
              <a href={documentFileUrl(hit.document_id, { page: hit.page_number })} target="_blank" rel="noreferrer">
                <ExternalLink /> Open PDF at page {hit.page_number}
              </a>
            </Button>
            <Button size="sm" variant="outline" asChild>
              <a href={documentFileUrl(hit.document_id, { download: true })}>
                <Download /> Download
              </a>
            </Button>
            {long ? (
              <Button size="sm" variant="ghost" onClick={() => setExpanded((v) => !v)}>
                {expanded ? "Show less" : "Show full passage"}
              </Button>
            ) : null}
          </div>
        </CardContent>
      </Card>
    </li>
  );
}
