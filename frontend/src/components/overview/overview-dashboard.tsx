"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  FileText,
  Files,
  Layers,
  Loader2,
  RefreshCw,
  Search,
  Upload,
  XCircle,
} from "lucide-react";

import { EmptyState, ErrorState, PageHeader, StageBadge } from "@/components/common";
import { useHealth } from "@/components/health-provider";
import { Button } from "@/components/ui/button";
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { api, ApiError } from "@/lib/api";
import { formatBytes, formatNumber, formatRelative } from "@/lib/format";
import type { DocumentInfo, LibraryStats } from "@/lib/types";
import { cn } from "@/lib/utils";

const REFRESH_MS = 10_000;
/** Due jobs waiting this long with nothing running suggest that no worker is started. */
const STALL_SECONDS = 45;

function StatCard({
  label,
  value,
  hint,
  icon: Icon,
  accent,
}: {
  label: string;
  value: string;
  hint?: string;
  icon: React.ComponentType<{ className?: string }>;
  accent: string;
}) {
  return (
    <Card className="gap-3 py-5 shadow-xs">
      <CardContent className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-sm text-muted-foreground">{label}</p>
          <p className="mt-1.5 text-2xl font-semibold tabular-nums tracking-tight">{value}</p>
          {hint ? <p className="mt-1 truncate text-xs text-muted-foreground">{hint}</p> : null}
        </div>
        <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-lg", accent)}>
          <Icon className="size-4.5" aria-hidden />
        </span>
      </CardContent>
    </Card>
  );
}

function StatSkeleton() {
  return (
    <Card className="py-5 shadow-xs">
      <CardContent className="space-y-3">
        <Skeleton className="h-4 w-24" />
        <Skeleton className="h-7 w-16" />
      </CardContent>
    </Card>
  );
}

export function OverviewDashboard() {
  const { health, error: healthError } = useHealth();
  const [stats, setStats] = useState<LibraryStats | null>(null);
  const [recent, setRecent] = useState<DocumentInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const [now, setNow] = useState(0); // set when data arrives (Date.now() is not allowed during prerender)

  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([api.stats(controller.signal), api.listDocuments({ limit: 6, sort: "newest" }, controller.signal)])
      .then(([s, list]) => {
        setStats(s);
        setRecent(list.items);
        setError(null);
        setNow(Date.now());
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return;
        setError(e instanceof ApiError ? e.message : "Could not load statistics.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    const id = setTimeout(reload, REFRESH_MS);
    return () => {
      controller.abort();
      clearTimeout(id);
    };
  }, [tick, reload]);

  const inProgress = stats ? stats.processing + stats.pending : 0;
  const stalled =
    stats &&
    stats.jobs_queued > 0 &&
    stats.jobs_running === 0 &&
    stats.oldest_due_job_at !== null &&
    (now - new Date(stats.oldest_due_job_at).getTime()) / 1000 > STALL_SECONDS;

  return (
    <>
      <PageHeader
        title="Overview"
        description="Your local document library at a glance."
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

      {error && !stats ? (
        <ErrorState title="Could not load the dashboard" message={error} onRetry={reload} />
      ) : (
        <div className="space-y-6">
          {error ? <ErrorState title="Refresh failed, showing the last data" message={error} onRetry={reload} /> : null}

          {stalled ? (
            <div className="flex items-start gap-3 rounded-xl border border-warning/40 bg-warning/10 px-4 py-3 text-sm">
              <AlertTriangle className="mt-0.5 size-4 shrink-0 text-[oklch(0.55_0.13_70)]" />
              <div>
                <p className="font-medium">
                  {formatNumber(stats!.jobs_queued)} job{stats!.jobs_queued === 1 ? " is" : "s are"} waiting, but none
                  is running.
                </p>
                <p className="mt-0.5 text-muted-foreground">
                  Start a worker so uploaded documents get processed:{" "}
                  <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-xs">python -m docintel worker</code>
                </p>
              </div>
            </div>
          ) : null}

          <section aria-label="Library statistics" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {!stats ? (
              Array.from({ length: 6 }, (_, i) => <StatSkeleton key={i} />)
            ) : (
              <>
                <StatCard
                  label="Total documents"
                  value={formatNumber(stats.total_documents)}
                  hint={`${formatBytes(stats.total_bytes)} of original PDFs`}
                  icon={Files}
                  accent="bg-primary/10 text-primary"
                />
                <StatCard
                  label="Completed"
                  value={formatNumber(stats.completed)}
                  hint="Processed and searchable"
                  icon={CheckCircle2}
                  accent="bg-success/10 text-success"
                />
                <StatCard
                  label="Processing"
                  value={formatNumber(inProgress)}
                  hint={`${formatNumber(stats.processing)} running · ${formatNumber(stats.pending)} queued`}
                  icon={Loader2}
                  accent="bg-info/10 text-info"
                />
                <StatCard
                  label="Failed"
                  value={formatNumber(stats.failed)}
                  hint={stats.failed ? "See the Document Library for details" : "No failures"}
                  icon={XCircle}
                  accent="bg-destructive/10 text-destructive"
                />
                <StatCard
                  label="Total pages"
                  value={formatNumber(stats.total_pages)}
                  hint="Extracted pages (text layer or OCR)"
                  icon={FileText}
                  accent="bg-muted text-foreground"
                />
                <StatCard
                  label="Total chunks"
                  value={formatNumber(stats.total_chunks)}
                  hint={`${formatNumber(stats.total_embeddings)} embeddings stored`}
                  icon={Layers}
                  accent="bg-muted text-foreground"
                />
              </>
            )}
          </section>

          <div className="grid gap-6 lg:grid-cols-3">
            <Card className="shadow-xs lg:col-span-2">
              <CardHeader>
                <CardTitle>Recent documents</CardTitle>
                <CardDescription>The latest PDFs added to the library.</CardDescription>
                <CardAction>
                  <Button variant="ghost" size="sm" asChild>
                    <Link href="/documents">
                      View all <ArrowRight />
                    </Link>
                  </Button>
                </CardAction>
              </CardHeader>
              <CardContent>
                {!recent ? (
                  <div className="space-y-3">
                    {Array.from({ length: 4 }, (_, i) => (
                      <Skeleton key={i} className="h-10 w-full" />
                    ))}
                  </div>
                ) : recent.length === 0 ? (
                  <EmptyState
                    icon={FileText}
                    title="No documents yet"
                    description="Upload PDFs to build your searchable library."
                    action={
                      <Button asChild size="sm">
                        <Link href="/upload">
                          <Upload /> Upload PDFs
                        </Link>
                      </Button>
                    }
                  />
                ) : (
                  <ul className="divide-y">
                    {recent.map((d) => (
                      <li key={d.id} className="flex items-center justify-between gap-3 py-2.5">
                        <div className="flex min-w-0 items-center gap-3">
                          <span className="flex size-8 shrink-0 items-center justify-center rounded-md bg-muted">
                            <FileText className="size-4 text-muted-foreground" />
                          </span>
                          <div className="min-w-0">
                            <p className="truncate text-sm font-medium" title={d.filename}>
                              {d.filename}
                            </p>
                            <p className="text-xs text-muted-foreground">
                              {d.page_count !== null ? `${formatNumber(d.page_count)} pages · ` : ""}
                              {formatBytes(d.file_size_bytes)} · added {formatRelative(d.created_at, now)}
                            </p>
                          </div>
                        </div>
                        <StageBadge stage={d.stage} />
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>

            <div className="space-y-6">
              <Card className="shadow-xs">
                <CardHeader>
                  <CardTitle>Processing queue</CardTitle>
                  <CardDescription>PostgreSQL job queue used by the workers.</CardDescription>
                </CardHeader>
                <CardContent>
                  {!stats ? (
                    <Skeleton className="h-20 w-full" />
                  ) : (
                    <dl className="grid grid-cols-3 gap-3 text-center">
                      {[
                        ["Queued", stats.jobs_queued],
                        ["Running", stats.jobs_running],
                        ["Failed", stats.jobs_failed],
                      ].map(([label, n]) => (
                        <div key={label} className="rounded-lg border bg-muted/30 px-2 py-3">
                          <dt className="text-xs text-muted-foreground">{label}</dt>
                          <dd className="mt-1 text-lg font-semibold tabular-nums">{formatNumber(n as number)}</dd>
                        </div>
                      ))}
                    </dl>
                  )}
                  {stats?.last_job_activity_at ? (
                    <p className="mt-3 text-xs text-muted-foreground">
                      Last job activity {formatRelative(stats.last_job_activity_at, now)}
                    </p>
                  ) : null}
                </CardContent>
              </Card>

              <Card className="shadow-xs">
                <CardHeader>
                  <CardTitle>System</CardTitle>
                  <CardDescription>Local backend status.</CardDescription>
                </CardHeader>
                <CardContent className="space-y-2 text-sm">
                  {healthError ? (
                    <p className="text-destructive">{healthError}</p>
                  ) : !health ? (
                    <Skeleton className="h-16 w-full" />
                  ) : (
                    <dl className="space-y-2">
                      <Row label="API" value={`v${health.version} · ${health.status}`} />
                      <Row
                        label="Database"
                        value={health.database.ok ? `PostgreSQL + pgvector ${health.database.pgvector ?? ""}` : "unavailable"}
                      />
                      <Row
                        label="Embeddings"
                        value={
                          health.embedder?.loaded
                            ? (health.embedder.model ?? "loaded")
                            : health.embedder?.error
                              ? "unavailable (keyword search only)"
                              : "not loaded"
                        }
                      />
                      <Row
                        label="Reranker"
                        value={
                          health.reranker
                            ? health.reranker.enabled_by_default
                              ? "on by default"
                              : "optional (off by default)"
                            : "—"
                        }
                      />
                    </dl>
                  )}
                  <Button variant="outline" size="sm" className="mt-3 w-full" asChild>
                    <Link href="/search">
                      <Search /> Search documents
                    </Link>
                  </Button>
                </CardContent>
              </Card>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="truncate text-right font-medium" title={value}>
        {value}
      </dd>
    </div>
  );
}
