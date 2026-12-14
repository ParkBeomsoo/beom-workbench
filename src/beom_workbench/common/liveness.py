"""Is a process tree working, stuck or gone — judged from what it does, not from how long it has run.

A long tool call or job can be real work for hours; a short one can hang. Time limits got both wrong (they cut working runs and,
when lifted, let a hung one hold forever). A process tree that is working uses CPU or moves data (disk / pipe / network I/O);
one that is stuck does neither; one that is gone has no process. Callers keep the last sample and compare.
"""
from __future__ import annotations


def sample(pid: int) -> dict | None:
    """{"alive": bool, "cpu": seconds, "io": bytes} summed over the process and its children; None when it cannot be measured
    (psutil missing) — callers then treat the state as unknown, never as stuck."""
    try:
        import psutil  # noqa: PLC0415
    except ImportError:
        return None
    try:
        root = psutil.Process(int(pid))
        procs = [root, *root.children(recursive=True)]
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
        return {"alive": False, "cpu": 0.0, "io": 0}
    cpu, io = 0.0, 0
    for p in procs:
        try:
            t = p.cpu_times()
            cpu += float(t.user) + float(t.system)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        try:
            c = p.io_counters()
            io += int(c.read_bytes) + int(c.write_bytes) + int(getattr(c, "other_bytes", 0) or 0)
        except (psutil.NoSuchProcess, psutil.AccessDenied, AttributeError, NotImplementedError):
            pass
    return {"alive": True, "cpu": round(cpu, 2), "io": io}


def born(pid: int) -> float | None:
    """When the process started (seconds since the epoch) — with the pid it names one process, not a later one given the same pid."""
    try:
        import psutil  # noqa: PLC0415
        return float(psutil.Process(int(pid)).create_time())
    except Exception:  # noqa: BLE001 — psutil missing, process gone, bad pid
        return None


def alive(pid, started: float | None = None) -> bool | None:
    """Is that process still running? None when it cannot be told (psutil missing). `started` (from born) rules out a reused pid."""
    try:
        import psutil  # noqa: PLC0415
    except ImportError:
        return None
    try:
        p = psutil.Process(int(pid))
        return p.is_running() and (started is None or p.create_time() == float(started))
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError, TypeError):
        return False


def moved(before: dict | None, after: dict | None, cpu_eps: float = 0.5) -> bool | None:
    """Did the tree do work between two samples? True / False, or None when either sample is unknown.
    cpu_eps: an idle process still ticks a little CPU (timers, GC) — half a second of CPU between samples counts as work."""
    if not before or not after:
        return None
    if not after.get("alive"):
        return False
    return (after.get("cpu", 0) - before.get("cpu", 0)) >= cpu_eps or after.get("io", 0) != before.get("io", 0)
