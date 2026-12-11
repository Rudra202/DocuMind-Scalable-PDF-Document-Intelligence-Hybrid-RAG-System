"""Regression (offline): run_workers hung forever in shared_stop.set() after its worker
processes exited (found in the first integration run, 2026-12-11).

Each worker had a thread blocked in multiprocessing.Event.wait(); a process that exits while
blocked there is still counted as a sleeper, and Event.set() waits for every sleeper to wake.
"""

import multiprocessing as mp
import threading
import time


def _child_exits_while_watching(shared_stop):
    from docintel.worker import watch_shared_stop

    watch_shared_stop(shared_stop, threading.Event(), poll_s=0.05)
    time.sleep(0.3)  # watcher thread is running; the process now exits under it


def test_parent_can_signal_stop_after_workers_exited():
    ctx = mp.get_context("spawn")
    shared_stop = ctx.Event()
    procs = [ctx.Process(target=_child_exits_while_watching, args=(shared_stop,)) for _ in range(2)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=60)
    assert [p.exitcode for p in procs] == [0, 0]

    t = threading.Thread(target=shared_stop.set, daemon=True)
    t.start()
    t.join(timeout=10)
    assert not t.is_alive(), "Event.set() blocked: a dead process was counted as a waiter"


def test_watcher_relays_stop_request():
    from docintel.worker import watch_shared_stop

    shared, local = mp.get_context("spawn").Event(), threading.Event()
    watch_shared_stop(shared, local, poll_s=0.05)
    shared.set()
    assert local.wait(timeout=5)
