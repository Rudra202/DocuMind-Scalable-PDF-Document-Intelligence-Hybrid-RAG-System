"""B9: model loading time and peak memory of the query-side models, each configuration in a fresh process.

    python benchmarks/rerank_resources.py --db-name docintel_real_ac16_bench --out benchmarks/results/realworld_b9/resources.json

Configurations: embedder only (current default search), embedder + each reranker. Each child process
loads the models (timed), then runs 50 query embeddings and, with a reranker, scores 30 real chunks per
query (the default rerank depth). Peak working set and peak private bytes come from Windows
(K32GetProcessMemoryInfo). Chunk texts are read read-only from the given database.
"""

import argparse
import ctypes
import ctypes.wintypes as w
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = [(None, 2), ("Xenova/ms-marco-MiniLM-L-6-v2", 2), ("Xenova/ms-marco-MiniLM-L-6-v2", 8),
           ("jinaai/jina-reranker-v1-tiny-en", 2)]  # (reranker, ONNX threads); 2 = DOCINTEL_API_EMBEDDING_THREADS


class PMC(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("PageFaultCount", w.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


def peak_mb() -> dict:
    c = PMC()
    c.cb = ctypes.sizeof(c)
    k = ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype = w.HANDLE
    k.K32GetProcessMemoryInfo.argtypes = [w.HANDLE, ctypes.POINTER(PMC), w.DWORD]
    k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return {"peak_working_set_mb": round(c.PeakWorkingSetSize / 2**20), "peak_private_mb": round(c.PeakPagefileUsage / 2**20)}


def child(db_name: str, model: str | None, threads: int) -> dict:
    sys.path.insert(0, str(ROOT / "src"))
    from docintel.config import Settings
    from docintel.db import connect
    from docintel.embeddings import create_embedder
    from docintel.rerank import create_reranker

    s = Settings().model_copy(update={"db_name": db_name, "local_only": True})
    with connect(s) as c:
        c.execute("SET default_transaction_read_only = on")
        texts = [r["text"] for r in c.execute("SELECT text FROM chunks ORDER BY id LIMIT 1500")]
    base = peak_mb()
    t = time.perf_counter()
    emb = create_embedder(s, threads=s.api_embedding_threads)
    emb.embed_query("warm up")
    out = {"model": model, "threads": threads, "embedder_load_and_warmup_s": round(time.perf_counter() - t, 2), "baseline": base}
    rr = None
    if model:
        t = time.perf_counter()
        rr = create_reranker(s.model_copy(update={"search_rerank_model": model}), threads=threads)
        out["reranker_load_s"] = round(time.perf_counter() - t, 2)
        t = time.perf_counter()
        rr.score("warm up", ["warm up"])
        out["reranker_warmup_s"] = round(time.perf_counter() - t, 2)
    out["after_load"] = peak_mb()
    t = time.perf_counter()
    for i in range(50):
        emb.embed_query(f"query number {i} about compressible flow and security controls")
        if rr:
            rr.score(f"query number {i}", texts[i * 30:(i + 1) * 30])
    out["seconds_for_50_queries"] = round(time.perf_counter() - t, 2)
    out["after_50_queries"] = peak_mb()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-name", required=True)
    ap.add_argument("--out")
    ap.add_argument("--child", help=argparse.SUPPRESS)
    ap.add_argument("--threads", type=int, default=2, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.child is not None:
        print(json.dumps(child(a.db_name, a.child or None, a.threads)))
        return 0
    results = []
    for model, threads in CONFIGS:
        r = subprocess.run([sys.executable, __file__, "--db-name", a.db_name, "--child", model or "", "--threads", str(threads)],
                           capture_output=True, text=True, cwd=ROOT)
        line = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
        results.append(json.loads(line[-1]) if line else {"model": model, "error": r.stderr[-500:]})
        print(json.dumps(results[-1]))
    if a.out:
        Path(a.out).write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
