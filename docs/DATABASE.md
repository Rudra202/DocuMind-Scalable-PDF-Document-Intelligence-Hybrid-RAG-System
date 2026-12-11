# Database

PostgreSQL 17 + pgvector 0.8.7 in Docker (`docker-compose.yml`), image pinned by digest,
published **only** on `127.0.0.1:5435`. Data in the named volume `docintel_pgdata`.
Ports 5432–5434 are other projects' PostgreSQL servers: never touch them.

## Start / stop / status

> **Runtime:** standalone Docker Engine inside WSL Ubuntu-24.04 (not Docker Desktop, licence W-4).
> In PowerShell first define `function dk { wsl -d Ubuntu-24.04 -u root --cd /mnt/c/Users/user/Desktop/doc-intelligence-rag -- docker @args }`
> and keep Ubuntu running while the database is in use (see docs/RUNBOOK_INTEGRATION.md, step 0).
> Never use the Windows `docker` command for this project: it is Docker Desktop's CLI.


```powershell
dk compose up -d              # create + start (first start initialises the volume)
dk compose ps                 # STATUS must show (healthy)
dk compose logs -f db         # server log
dk compose stop               # stop, keep everything
dk compose start              # start again
dk compose down               # remove the container, KEEP the volume (data)
# NEVER `dk compose down -v` unless you intend to delete the whole database.
```

Server settings (in `docker-compose.yml`): `shared_buffers=1GB`, `maintenance_work_mem=1GB`,
`work_mem=32MB`, `max_connections=50`, `shm_size: 1g` (parallel HNSW builds). Sized for the
WSL 2 VM (≈5.8 GiB / 8 CPUs from `.wslconfig`).

Password: `POSTGRES_PASSWORD` is applied only when the volume is first created. To change it
later: `dk compose exec db psql -U docintel -d docintel -c "ALTER USER docintel PASSWORD '…'"`,
then update `.env`.

## Migrations

```powershell
python -m docintel migrate status
python -m docintel migrate up                  # apply all pending
python -m docintel migrate down --to 1 --yes   # revert newer ones (DESTRUCTIVE for 0001)
```

Files: `src/docintel/migrations/NNNN_name.up.sql` / `.down.sql`. Applied versions and SHA-256
checksums are stored in `schema_migrations`; editing an applied migration is refused — add a
new one. Each migration runs in one transaction under an advisory lock.

**Immutability:** 0001 and 0002 become immutable the moment they are first applied to any
database (including `docintel_test`). 0001 was last edited during the B2 audit (2026-12-11),
before any database existed; its checksum at that point starts with `97e30cf0bda86645`
(0002: `dba01fc67b271f2e`). Checksums are computed on newline-normalised text, so CRLF/LF
checkouts do not change them. Down migrations drop only their own objects (no `CASCADE`) and
keep the `vector` extension and `schema_migrations`.

First integration run: [RUNBOOK_INTEGRATION.md](RUNBOOK_INTEGRATION.md).

| Version | Content |
|---|---|
| 0001 | `vector` extension, all tables, constraints, B-tree/GIN indexes, `updated_at` triggers |
| 0002 | HNSW index on `embeddings.embedding` (`vector_cosine_ops`, m=16, ef_construction=64) |

## Schema

| Table | Purpose | Key constraints |
|---|---|---|
| `documents` | one row per distinct content | `sha256` UNIQUE + hex CHECK, status CHECKs, `failed ⇒ error_code`, metadata JSONB object |
| `document_sources` | every (path, document) pair ever seen — history kept | UNIQUE (`path_hash` = md5(path), document_id); at most one current row per path (`superseded_at IS NULL`); FK → documents CASCADE. A document with no current source is stale: B3 search should exclude it |
| `pages` | text per page, OCR flag | UNIQUE (document_id, page_number), page_number ≥ 1 |
| `chunks` | page-bounded chunks with offsets | `chunk_key` UNIQUE (stable id); UNIQUE (document_id, chunk_index); FK (page_id, document_id, page_number) → pages — a chunk cannot point at another document's page; generated `tsv` (english) |
| `embeddings` | `vector(384)` per (chunk, model) | PK (chunk_id, model_name); `is_real` marks fake vectors |
| `ingestion_jobs` | queue | partial UNIQUE (document_id, job_type) WHERE queued/running; attempts ≤ max_attempts; running ⇒ lease set |
| `schema_migrations` | migration bookkeeping | |

Statuses: documents `pending → processing → completed | failed`; extraction
`pending | completed | failed`; OCR `unknown | not_needed | required | completed | failed`;
pages `extracted | ocr_required | ocr_completed | failed`; jobs see docs/INGESTION.md.

### Vector index choice

HNSW (not IVFFlat): IVFFlat trains its lists on the rows present when it is built, so it must
be created after representative data is loaded; HNSW has no training step, works from an
empty table and handles incremental inserts. Cosine distance matches bge-small-en-v1.5.
Cost: slower inserts and a larger index (estimated 0.7–1 GB for 400k vectors).
For a very large first load it can be faster to drop the index, load, and rebuild:

```sql
DROP INDEX embeddings_hnsw_cosine_idx;   -- then load
CREATE INDEX CONCURRENTLY embeddings_hnsw_cosine_idx
  ON embeddings USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
```

## Backup and restore

```powershell
# Backup: dump inside the container, copy out to the git-ignored data/ folder
New-Item -ItemType Directory -Force data\backups | Out-Null
dk compose exec db pg_dump -U docintel -d docintel -Fc -f /tmp/docintel.dump
dk compose cp db:/tmp/docintel.dump data/backups/docintel.dump
```
(`dk` runs inside Ubuntu, so paths given to it use forward slashes and are relative to the
project root. Avoid piping `pg_dump` output through PowerShell's `>`: it re-encodes binary data.)

Restore into an empty database:
```powershell
dk compose cp data/backups/docintel.dump db:/tmp/docintel.dump
dk compose exec db createdb -U docintel docintel_restored
dk compose exec db pg_restore -U docintel -d docintel_restored /tmp/docintel.dump
```
Restore into a separate database first, check it, then switch `DOCINTEL_DB_NAME`.
Original PDFs are in `data/originals/` — back that folder up as well.
