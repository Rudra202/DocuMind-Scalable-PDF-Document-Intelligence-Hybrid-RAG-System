"""Read-only diagnostic on docintel_bench: is low vector-only recall caused by HNSW or by model/data?

    python benchmarks/vector_diagnostic.py

Compares HNSW top-10 with an exact sequential scan (index scans disabled) for 50 needle-sentence
queries (same seed-7 sample as run_benchmark.py), and checks chunk self-retrieval. Read-only session.
"""
import json, random, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from docintel.config import Settings  # noqa: E402
from docintel.db import connect  # noqa: E402
from docintel.embeddings import create_embedder  # noqa: E402

s = Settings().model_copy(update={"db_name": "docintel_bench", "embedder": "fastembed", "local_only": True})
manifest = [json.loads(l) for l in open(ROOT / "data/bench/pdfs/manifest.jsonl", encoding="utf-8")]
sample = random.Random(7).sample(manifest, 300)[:50]
emb = create_embedder(s, threads=8)


def vec(text, doc=False):
    v = emb.embed_documents([text])[0] if doc else emb.embed_query(text)
    return "[" + ",".join(f"{x:.7f}" for x in v) + "]"


SQL = """SELECT d.sha256, p.page_number, ch.id AS chunk_id, e.embedding <=> %s::vector AS dist
         FROM embeddings e JOIN chunks ch ON ch.id = e.chunk_id JOIN pages p ON p.id = ch.page_id
         JOIN documents d ON d.id = ch.document_id ORDER BY e.embedding <=> %s::vector LIMIT 10"""

with connect(s) as c:
    c.execute("SET default_transaction_read_only = on")
    assert c.execute("SELECT current_database() AS d").fetchone()["d"] == "docintel_bench"
    res = {"hnsw": 0, "exact": 0, "overlap@10": 0}
    gap = []
    for m in sample:
        q = vec(m["needle"])
        c.execute("SET hnsw.ef_search = 100")
        h = c.execute(SQL, (q, q)).fetchall()
        with c.transaction():
            c.execute("SET LOCAL enable_indexscan = off")
            c.execute("SET LOCAL enable_bitmapscan = off")
            x = c.execute(SQL, (q, q)).fetchall()
        hit = lambda rows: any(r["sha256"] == m["sha256"] and r["page_number"] == m["needle_page"] for r in rows)
        res["hnsw"] += hit(h)
        res["exact"] += hit(x)
        res["overlap@10"] += len({r["chunk_id"] for r in h} & {r["chunk_id"] for r in x})
        # distance of the true needle chunk vs the 10th exact neighbour
        t = c.execute("""SELECT min(e.embedding <=> %s::vector) AS d FROM embeddings e JOIN chunks ch ON ch.id=e.chunk_id
                         JOIN pages p ON p.id=ch.page_id JOIN documents d ON d.id=ch.document_id
                         WHERE d.sha256=%s AND p.page_number=%s""", (q, m["sha256"], m["needle_page"])).fetchone()["d"]
        gap.append((round(t, 4), round(x[0]["dist"], 4), round(x[-1]["dist"], 4)))
    n = len(sample)
    print(f"needle-sentence queries: {n}")
    print(f"recall@10 HNSW={res['hnsw']/n:.3f}  exact(seq scan)={res['exact']/n:.3f}  "
          f"HNSW/exact top-10 overlap={res['overlap@10']/(10*n):.3f}")
    print("true-chunk dist vs exact #1 and #10 (first 8):", gap[:8])
    # self-retrieval: query = a chunk's own text
    rows = c.execute("SELECT ch.id, ch.text FROM chunks ch ORDER BY ch.id LIMIT 45830").fetchall()
    pick = random.Random(1).sample(rows, 30)
    ok = 0
    for r in pick:
        q = vec(r["text"], doc=True)
        top = c.execute("SELECT chunk_id FROM embeddings ORDER BY embedding <=> %s::vector LIMIT 1", (q,)).fetchone()
        ok += top["chunk_id"] == r["id"]
    print(f"self-retrieval (chunk text -> same chunk at rank 1): {ok}/30")
    # how similar are needle chunks to each other?
    print("sample needle:", sample[0]["needle"])
