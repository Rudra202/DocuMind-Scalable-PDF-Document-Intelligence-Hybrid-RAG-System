-- Runs once, when the docintel_pgdata volume is first initialised.
-- Idempotent; the application's migration 0001 also runs CREATE EXTENSION IF NOT EXISTS vector,
-- so the schema does not depend on this script having run.
CREATE EXTENSION IF NOT EXISTS vector;
