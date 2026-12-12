"""Command line: python -m docintel <command> --help

  check          verify database, pgvector, schema and settings (no changes)
  migrate        apply / revert / show schema migrations
  register PATH  discover PDFs and queue them (no processing)
  ingest PATH    register, then run workers until the queue is empty
  worker         run workers (keep polling, or --exit-when-empty)
  status         document and job counts
  failed         list failed jobs with their errors
  retry-failed   give failed jobs a fresh set of attempts
  reprocess      re-extract and re-embed specific documents
  search QUERY   hybrid search from the terminal (full-text + vector, RRF)
  serve          run the local HTTP API (FastAPI) on 127.0.0.1:8000
"""

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from docintel import jobs, migrate
from docintel.config import WORKER_PROFILES, ConfigError, Settings, get_settings
from docintel.db import connection
from docintel.logging_setup import setup_logging
from docintel.registration import RegistrationStats, discover_pdfs, register_paths
from docintel.storage import LocalFileStore
from docintel.worker import run_workers

log = logging.getLogger("docintel.cli")


def _enforce_local_only(settings: Settings) -> None:
    """No network for the model at run time, no Hugging Face telemetry."""
    if settings.local_only:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def cmd_check(settings: Settings, args) -> int:
    with connection(settings) as conn:
        info = conn.execute(
            """
            SELECT current_database() AS database, current_user AS "user",
                   current_setting('server_version') AS server_version,
                   (SELECT extversion FROM pg_extension WHERE extname = 'vector') AS pgvector,
                   inet_server_port() AS container_port
            """
        ).fetchone()
        info["db_target"] = settings.safe_db_label()
        info["migrations"] = migrate.status(conn)
        dim = conn.execute(
            """
            SELECT format_type(a.atttypid, a.atttypmod) AS t
            FROM pg_attribute a WHERE a.attrelid = to_regclass('embeddings') AND a.attname = 'embedding'
            """
        ).fetchone()
        info["embedding_column"] = dim["t"] if dim else None
        info["expected_dimensions"] = settings.embedding_dimensions
    ok = (
        info["pgvector"] is not None
        and all(m["applied"] and m["checksum_ok"] for m in info["migrations"])
        and info["embedding_column"] == f"vector({settings.embedding_dimensions})"
    )
    info["ok"] = ok
    _print(info)
    return 0 if ok else 1


def cmd_migrate(settings: Settings, args) -> int:
    with connection(settings) as conn:
        if args.action == "status":
            _print(migrate.status(conn))
        elif args.action == "up":
            _print({"applied": migrate.migrate_up(conn, args.to)})
        else:
            if args.to is None or not args.yes:
                print("migrate down needs --to N and --yes (it DELETES data)", file=sys.stderr)
                return 2
            _print({"reverted": migrate.migrate_down(conn, args.to)})
    return 0


def _register(settings: Settings, path: Path, limit: int | None) -> RegistrationStats:
    store = LocalFileStore(settings.originals_dir) if settings.store_originals else None
    stats = RegistrationStats()
    t0 = time.perf_counter()
    with connection(settings) as conn:
        register_paths(conn, discover_pdfs(path, stats), settings, store, stats, limit=limit)
    summary = {**stats.as_dict(), "seconds": round(time.perf_counter() - t0, 2)}
    log.info("registration finished", extra=summary)
    return stats


def _layout(settings: Settings, args) -> tuple[int, int]:
    processes, threads = WORKER_PROFILES.get(args.profile or "", settings.worker_layout())
    if args.workers:
        processes = args.workers
    if args.threads:
        threads = args.threads
    return processes, threads


def cmd_register(settings: Settings, args) -> int:
    stats = _register(settings, Path(args.path), args.limit)
    _print({**stats.as_dict(), "errors": stats.errors[:20]})
    return 0


def cmd_ingest(settings: Settings, args) -> int:
    stats = _register(settings, Path(args.path), args.limit)
    processes, threads = _layout(settings, args)
    summary = run_workers(settings, processes, threads, exit_when_empty=True,
                          log_level=args.log_level)
    _print({"registration": {**stats.as_dict(), "errors": stats.errors[:20]},
            "processing": summary})
    return 0


def cmd_worker(settings: Settings, args) -> int:
    processes, threads = _layout(settings, args)
    _print(run_workers(settings, processes, threads, exit_when_empty=args.exit_when_empty,
                       log_level=args.log_level))
    return 0


def cmd_status(settings: Settings, args) -> int:
    with connection(settings) as conn:
        docs = conn.execute(
            "SELECT status, count(*) AS n FROM documents GROUP BY status ORDER BY status"
        ).fetchall()
        totals = conn.execute(
            """
            SELECT (SELECT count(*) FROM documents) AS documents,
                   (SELECT count(*) FROM pages) AS pages,
                   (SELECT count(*) FROM chunks) AS chunks,
                   (SELECT count(*) FROM embeddings WHERE is_real) AS real_embeddings,
                   (SELECT count(*) FROM embeddings WHERE NOT is_real) AS fake_embeddings,
                   (SELECT count(*) FROM documents WHERE ocr_status = 'required') AS needs_ocr,
                   pg_size_pretty(pg_database_size(current_database())) AS database_size
            """
        ).fetchone()
        _print({"documents_by_status": {r["status"]: r["n"] for r in docs},
                "jobs_by_status": jobs.queue_counts(conn), **totals})
    return 0


def cmd_search(settings: Settings, args) -> int:
    from docintel.db import connection as db_connection
    from docintel.embeddings import create_embedder
    from docintel.search import EmbedderUnavailable, SearchService, SearchValidationError, iter_results_text

    cache: dict = {}

    def embedder():
        if "e" not in cache:
            try:
                cache["e"] = create_embedder(settings, threads=settings.api_embedding_threads)
            except Exception as e:  # noqa: BLE001
                raise EmbedderUnavailable(f"{type(e).__name__}: {e}") from e
        return cache["e"]

    from docintel.rerank import LazyReranker

    svc = SearchService(settings, lambda: db_connection(settings), embedder,
                        LazyReranker(settings, threads=settings.api_embedding_threads))
    try:
        resp = svc.search(args.query, top_k=args.top_k, mode=args.mode,
                          candidates=args.candidates, rrf_k=args.rrf_k, rerank=args.rerank)
    except SearchValidationError as e:
        print(f"invalid search: {e}", file=sys.stderr)
        return 2
    except EmbedderUnavailable as e:
        print(f"vector retrieval unavailable: {e}", file=sys.stderr)
        return 3
    if args.json:
        from docintel.api import to_out

        print(to_out(resp).model_dump_json(indent=2))
    else:
        for line in iter_results_text(resp):
            print(line)
        for w in resp.warnings:
            print(f"warning: {w}", file=sys.stderr)
        print(f"({len(resp.results)} results, mode={resp.mode}, fts={resp.fts_match}, "
              f"{resp.timings_ms.get('total_ms')} ms)", file=sys.stderr)
    return 0


def cmd_serve(settings: Settings, args) -> int:
    import uvicorn

    from docintel.api import create_app
    from docintel.config import _is_loopback

    host = args.host or settings.api_host
    port = args.port or settings.api_port
    if settings.local_only and not _is_loopback(host):
        print(f"refusing to bind {host}: local_only allows loopback hosts only", file=sys.stderr)
        return 2
    os.environ.setdefault("OTEL_SDK_DISABLED", "true")  # FastAPI ships the OpenTelemetry API only
    uvicorn.run(create_app(settings), host=host, port=port, log_config=None,
                access_log=True, workers=1)
    return 0


def cmd_failed(settings: Settings, args) -> int:
    with connection(settings) as conn:
        _print(jobs.failed_jobs(conn, args.limit))
    return 0


def cmd_retry_failed(settings: Settings, args) -> int:
    with connection(settings) as conn:
        ids = jobs.requeue_failed_ids(conn, args.job_id or None)
    out = {"requeued": len(ids), "job_ids": ids}
    if args.job_id:  # explain ids that were asked for but not eligible
        out["ignored_job_ids"] = sorted(set(args.job_id) - set(ids))
    _print(out)
    return 0


def reprocess_documents(conn, document_ids: list[int], sha256s: list[str], max_attempts: int) -> dict:
    """Reset documents to be extracted and embedded again, and queue them.

    Lock order matches the worker (job rows first, then the document row), so the two can
    neither deadlock nor interleave: a queued job locked here cannot be claimed until this
    commits (the worker then sees extraction_status = 'pending'); a document whose job is
    running is skipped and reported. The worker additionally refuses to complete a document
    whose extraction was reset under it.
    """
    sha256s = [s.strip().lower() for s in sha256s]
    with conn.transaction():
        targets = sorted(
            r["id"]
            for r in conn.execute(
                "SELECT id FROM documents WHERE id = ANY(%s::bigint[]) OR sha256 = ANY(%s::bpchar[])",
                (document_ids, sha256s),
            ).fetchall()
        )
        active = conn.execute(
            """
            SELECT document_id, status FROM ingestion_jobs
            WHERE document_id = ANY(%s::bigint[]) AND status IN ('queued', 'running')
            ORDER BY id
            FOR UPDATE
            """,
            (targets,),
        ).fetchall()
        busy = sorted({r["document_id"] for r in active if r["status"] == "running"})
        resettable = [d for d in targets if d not in set(busy)]
        rows = conn.execute(
            """
            UPDATE documents SET extraction_status = 'pending', status = 'pending',
                   error_code = NULL, error_message = NULL
            WHERE id = ANY(%s::bigint[])
            RETURNING id
            """,
            (resettable,),
        ).fetchall()
        ids = sorted(r["id"] for r in rows)
        created = jobs.enqueue(conn, ids, max_attempts)
    requested = set(document_ids)
    return {"documents_reset": ids, "jobs_created": created, "skipped_running": busy,
            "not_found": sorted(requested - set(targets))}


def cmd_reprocess(settings: Settings, args) -> int:
    with connection(settings) as conn:
        _print(reprocess_documents(conn, args.document_id or [], args.sha256 or [],
                                   settings.job_max_attempts))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="docintel", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--log-level", default="INFO")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("check", help="verify database, pgvector and schema").set_defaults(fn=cmd_check)

    m = sub.add_parser("migrate", help="schema migrations")
    m.add_argument("action", choices=["up", "down", "status"])
    m.add_argument("--to", type=int, help="target version")
    m.add_argument("--yes", action="store_true", help="confirm a destructive down migration")
    m.set_defaults(fn=cmd_migrate)

    def worker_opts(sp):
        sp.add_argument("--profile", choices=sorted(WORKER_PROFILES),
                        help="performance = 2x8 (default), light = 1x8")
        sp.add_argument("--workers", type=int, help="worker processes (overrides profile)")
        sp.add_argument("--threads", type=int, help="embedding threads per process")

    r = sub.add_parser("register", help="discover and queue PDFs")
    r.add_argument("path")
    r.add_argument("--limit", type=int, help="consider at most N PDF files")
    r.set_defaults(fn=cmd_register)

    i = sub.add_parser("ingest", help="register then process until done")
    i.add_argument("path")
    i.add_argument("--limit", type=int, help="consider at most N PDF files")
    worker_opts(i)
    i.set_defaults(fn=cmd_ingest)

    w = sub.add_parser("worker", help="run workers")
    worker_opts(w)
    w.add_argument("--exit-when-empty", action="store_true")
    w.set_defaults(fn=cmd_worker)

    sub.add_parser("status", help="counts").set_defaults(fn=cmd_status)

    se = sub.add_parser("search", help="hybrid search from the terminal")
    se.add_argument("query")
    se.add_argument("--top-k", type=int, default=None)
    se.add_argument("--mode", choices=["hybrid", "fts", "vector"], default="hybrid")
    se.add_argument("--candidates", type=int, default=None)
    se.add_argument("--rrf-k", type=int, default=None)
    se.add_argument("--rerank", action=argparse.BooleanOptionalAction, default=None,
                    help="rerank with the local cross-encoder (default: DOCINTEL_SEARCH_RERANK)")
    se.add_argument("--json", action="store_true", help="print the API response JSON")
    se.set_defaults(fn=cmd_search)

    sv = sub.add_parser("serve", help="run the local HTTP API")
    sv.add_argument("--host", default=None, help="default DOCINTEL_API_HOST (127.0.0.1)")
    sv.add_argument("--port", type=int, default=None, help="default DOCINTEL_API_PORT (8000)")
    sv.set_defaults(fn=cmd_serve)

    f = sub.add_parser("failed", help="list failed jobs")
    f.add_argument("--limit", type=int, default=50)
    f.set_defaults(fn=cmd_failed)

    rf = sub.add_parser("retry-failed", help="requeue failed jobs")
    rf.add_argument("--job-id", type=int, action="append", help="repeatable; default: all")
    rf.set_defaults(fn=cmd_retry_failed)

    rp = sub.add_parser("reprocess", help="re-extract and re-embed documents")
    rp.add_argument("--document-id", type=int, action="append")
    rp.add_argument("--sha256", action="append")
    rp.set_defaults(fn=cmd_reprocess)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(args.log_level)
    try:
        settings = get_settings()
        _enforce_local_only(settings)
        return args.fn(settings, args)
    except ConfigError as e:
        print(f"configuration error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
