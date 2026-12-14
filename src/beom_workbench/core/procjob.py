"""Windows: keep an agent's whole process tree tied to the app — a kill-on-close Job Object.

If the app crashed, the agent and everything it started kept running and kept editing files. Other tools that host agent
CLIs (the Codex CLI's process spawner, VS Code's shim, the process-wrap crate) put the child in a Job Object with
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: when the last handle to the job closes — including when the app process dies — Windows
ends every process in it. The child is started suspended, assigned, then resumed, so nothing it spawns escapes before the
assignment (assignment is not retroactive). Stopping uses TerminateJobObject, which ends exactly the job's processes —
`taskkill /T` follows parent PIDs, and Windows reuses PIDs. On other systems this module does nothing (the runner starts
agents in their own session and stops the process group).
"""
from __future__ import annotations

import subprocess
import sys

CREATE_SUSPENDED = 0x00000004
_KILL_ON_JOB_CLOSE = 0x00002000
# 스스로 Job 밖에서 띄우겠다고 요청한 프로세스(CREATE_BREAKAWAY_FROM_JOB)는 허용 — 막으면 그 도구가 시작에 실패한다 (Codex 의 기본 Job 도 같다)
_BREAKAWAY_OK = 0x00000800
_JOB_EXTENDED_LIMIT = 9

# The real OS, read once: process mechanics (Job objects, process groups) follow the machine, not a name a caller changed later
_WIN = sys.platform == "win32"

if _WIN:
    import ctypes
    from ctypes import wintypes

    class _IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in ("r_ops", "w_ops", "o_ops", "r_bytes", "w_bytes", "o_bytes")]

    class _BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class _EXTENDED(ctypes.Structure):
        _fields_ = [("Basic", _BASIC), ("Io", _IO), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _nt = ctypes.WinDLL("ntdll")
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _nt.NtResumeProcess.argtypes = [wintypes.HANDLE]


def spawn_flags() -> int:
    """Popen 에 더할 플래그 — Windows 는 일시 정지 상태로 띄워 Job 에 넣은 뒤 다시 시작한다."""
    return CREATE_SUSPENDED if _WIN else 0


def contain(proc: subprocess.Popen) -> int | None:
    """일시 정지 상태로 띄운 프로세스를 닫히면 함께 끝나는 Job 에 넣고 다시 시작한다. Job 핸들(실패하면 None) — 어떤 경우든 다시 시작한다."""
    if not _WIN:
        return None
    job = None
    try:
        job = _k32.CreateJobObjectW(None, None)
        if job:
            info = _EXTENDED()
            info.Basic.LimitFlags = _KILL_ON_JOB_CLOSE | _BREAKAWAY_OK
            if not _k32.SetInformationJobObject(job, _JOB_EXTENDED_LIMIT, ctypes.byref(info), ctypes.sizeof(info)) or \
                    not _k32.AssignProcessToJobObject(job, int(proc._handle)):  # noqa: SLF001 — Popen 의 프로세스 핸들
                _k32.CloseHandle(job)  # 넣지 못했다(중첩 Job 이 막는 경우) — 예전처럼 프로세스 트리로 끝낸다
                job = None
    except (OSError, AttributeError):
        job = None
    finally:
        try:
            _nt.NtResumeProcess(int(proc._handle))  # noqa: SLF001 — Popen 이 주 스레드 핸들을 닫아서 프로세스 단위로 다시 시작한다
        except (OSError, AttributeError):
            pass
    return job


def terminate(job: int | None) -> bool:
    """Job 의 프로세스를 모두 끝낸다 (PID 를 따라가지 않으니 다시 쓰인 PID 의 남의 프로세스를 끝낼 일이 없다)."""
    if not _WIN or not job:
        return False
    try:
        return bool(_k32.TerminateJobObject(job, 1))
    except OSError:
        return False


def close(job: int | None) -> None:
    """Job 핸들을 닫는다 — 아직 남은 프로세스(에이전트가 띄우고 두고 간 것)도 함께 끝난다."""
    if _WIN and job:
        try:
            _k32.CloseHandle(job)
        except OSError:
            pass


def idle_seconds(settings=None) -> float:
    """How long a long command may show no activity at all before it counts as stuck — the person's own round rule
    (round_idle_min), the same one that judges a silent agent and a quiet job. One meaning everywhere."""
    from beom_workbench.core import rounds
    try:
        if settings is None:
            from beom_workbench.config import load_settings
            settings = load_settings()
        return float(rounds.get(settings)["round_idle_min"]) * 60
    except Exception:  # noqa: BLE001 — unreadable settings: the rule's own default
        return float(rounds.defaults()["round_idle_min"]) * 60


def run_live(args, *, settings=None, idle: float | None = None, **kw) -> subprocess.CompletedProcess:
    """Run long work (a build, a test suite, an install, a clone, a scan) with no time limit: it runs while its process tree uses
    CPU, moves data or writes output, however long that takes, and is ended only when it has done nothing at all for the
    person's idle rule (idle_seconds) — then TimeoutExpired has `stalled = True` and the caller reports it as stuck, not slow."""
    return run(args, timeout=None, idle=idle if idle is not None else idle_seconds(settings), live=True, **kw)


_TELL = __import__("threading").local()


class telling:
    """Within this block (this thread), notes about long commands go to `fn(text)` — the runner's own calls for a run. Inside a
    run's toolkit tool server they go to that run's log without this (BEOM_WORKBENCH_RUN)."""

    def __init__(self, fn):
        self.fn, self.prev = fn, None

    def __enter__(self):
        self.prev = getattr(_TELL, "fn", None)
        _TELL.fn = self.fn
        return self

    def __exit__(self, *exc):
        _TELL.fn = self.prev
        return False


def tell_to(fn) -> None:
    """From now on in this thread, notes about long commands go to `fn(text)` (a run's own thread: the runner)."""
    _TELL.fn = fn


def _tell(text: str) -> None:
    """Show the person a note about a command of their run (never raises — a note must not break the command)."""
    try:
        fn = getattr(_TELL, "fn", None)
        if fn is None:
            import os
            rid = os.environ.get("BEOM_WORKBENCH_RUN")
            if not rid:
                return
            from beom_workbench.config import load_settings
            from beom_workbench.core import inbox
            settings = load_settings()

            def fn(t):
                inbox.log(settings, rid, "note", tone="warn", text=t)
        fn(text)
    except Exception:  # noqa: BLE001
        pass


def _span(secs: float) -> str:
    return f"{round(secs / 60)}분" if secs >= 60 else f"{int(secs)}초"


def _what(args) -> str:
    text = " ".join((args if isinstance(args, str) else " ".join(str(a) for a in args)).split())
    return text if len(text) <= 120 else text[:117] + "…"  # cut: one display line naming the command; the command itself is unchanged


def run_live_text(args, *, settings=None, idle: float | None = None, **kw) -> subprocess.CompletedProcess:
    """run_live with stdout/stderr decoded as UTF-8 (undecodable bytes replaced) — for callers that read text (git)."""
    cp = run_live(args, settings=settings, idle=idle, **kw)
    return subprocess.CompletedProcess(cp.args, cp.returncode, cp.stdout.decode("utf-8", "replace"),
                                       cp.stderr.decode("utf-8", "replace"))


def stalled_text(e: subprocess.TimeoutExpired, idle: float | None = None) -> str:
    """What to tell about a call that was ended: stuck (nothing moved) or over a protocol limit."""
    if getattr(e, "stalled", False):
        return f"{_span(idle if idle is not None else idle_seconds())} 동안 CPU·디스크·출력이 모두 없어 멈춘 것으로 보고 끝냈다 (일하는 동안은 시간 제한 없음)"
    return f"{e.timeout}초 안에 끝나지 않아 멈췄다"


def run(args, *, timeout: float | None, input: bytes | None = None, cwd=None, env=None, shell: bool = False,
        creationflags: int = 0, idle: float | None = None, live: bool = False, waiting=None) -> subprocess.CompletedProcess:
    """Like subprocess.run(capture_output=True, timeout=...), but the call owns its whole process tree: nothing it started outlives it.

    subprocess.run ends only the direct child on timeout and then waits, with no limit, for the output pipes to close. A grandchild
    holding them (the headless browser a design detector starts, a browser engine's helper, a server a test left running) kept a
    design check waiting for 20 minutes past its 180-second limit. So output goes to temporary files (waiting ends when the direct
    child ends) and the tree is ended as a unit: on Windows through a kill-on-close Job Object (exact even when the middle process
    already died, unlike `taskkill /T`, which follows parent PIDs), elsewhere through the child's own session. Processes the command
    left running after a normal exit are ended too. On timeout raises subprocess.TimeoutExpired carrying the output so far.

    idle: also end the call when its output has not grown for this many seconds — for a command that streams its progress, this tells
    a stalled call from a slow one that is still working (the raised TimeoutExpired then has `stalled = True`).
    live: CPU time and I/O of the whole process tree also count as progress (common/liveness) — a compiler or an install that
    prints nothing for minutes is still working. timeout=None: no overall limit (see run_live).
    waiting: a callable that is true while the call waits on a person (an open card) — that time is never a stall."""
    import os
    import tempfile
    import threading
    import time
    win = _WIN
    kw: dict = {"creationflags": creationflags | subprocess.CREATE_NEW_PROCESS_GROUP | spawn_flags()} if win else \
        {"start_new_session": True}
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(args, shell=shell, cwd=cwd, env=env, stdout=out, stderr=err,
                                stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL, **kw)
        job = contain(proc)
        timed_out = stalled = False
        try:
            if idle is None:
                proc.communicate(input=input, timeout=timeout)
            else:
                if input is not None:
                    def feed():
                        try:
                            proc.stdin.write(input)
                            proc.stdin.close()
                        except OSError:
                            pass
                    threading.Thread(target=feed, daemon=True).start()
                from beom_workbench.common import liveness
                start = seen_at = sampled_at = said_at = time.monotonic()
                size, act, told = 0, (liveness.sample(proc.pid) if live else None), False
                while True:  # bound: ends when the command exits, stalls (idle) or passes timeout
                    try:
                        proc.wait(timeout=1)  # returns the moment it exits — a quick command does not wait out a poll step
                        break
                    except subprocess.TimeoutExpired:
                        pass
                    now = time.monotonic()
                    grown = os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size
                    if grown != size:
                        size, seen_at, said_at, told = grown, now, now, False
                    if (live or waiting) and now - sampled_at >= 5:
                        nxt = liveness.sample(proc.pid) if live else None
                        if liveness.moved(act, nxt):  # not measurable (no psutil): output alone decides, as before
                            seen_at = now
                        try:
                            if waiting and waiting():
                                seen_at = now
                        except Exception:  # noqa: BLE001 — unreadable: judged by activity alone
                            pass
                        act, sampled_at = nxt, now
                    # working (CPU/I-O moving) but saying nothing for the idle rule: real work that prints nothing, or a loop that never
                    # ends — the toolkit cannot tell these apart, so it does not end the command; the person is told once and decides
                    if live and not told and now - said_at > idle and now - seen_at <= idle:
                        told = True
                        _tell(f"'{_what(args)}' 가 {_span(now - said_at)}째 출력 없이 CPU·디스크만 쓰고 있습니다 — 오래 걸리는 작업일 수도, 끝나지 않고 "
                              "도는 중일 수도 있습니다. 툴킷은 일하는 동안 끊지 않습니다: 이상하면 실행을 멈추세요")
                    if (timeout is not None and now - start > timeout) or now - seen_at > idle:
                        stalled = now - seen_at > idle
                        raise subprocess.TimeoutExpired(args, timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            _end_tree(proc, job)
            close(job)
        out.seek(0)
        err.seek(0)
        stdout, stderr = out.read(), err.read()
    if timed_out:
        exc = subprocess.TimeoutExpired(args, timeout, output=stdout, stderr=stderr)
        exc.stalled = stalled
        raise exc
    return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)


def _end_tree(proc: subprocess.Popen, job: int | None) -> None:
    """End the child and everything it started, including what it left running after a normal exit."""
    if _WIN:
        if not terminate(job) and proc.poll() is None:  # not in a job (assignment refused): follow parent PIDs while the child lives
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=30)
            except (OSError, subprocess.SubprocessError):
                pass
    else:
        import os
        import signal
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # its own session: the group lives on while any member does
        except OSError:
            pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass
