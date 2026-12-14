"""Long jobs the agent starts — a generation, a long render — that may run for many minutes or hours and outlive a round.

Waiting on such a run from the shell does not work: each wait is another permission card, the agent runs out of turns, and the
round-end cleanup stops the very process it was waiting for, so the next round starts again from zero. Running long is a legitimate
answer on a small PC (output needed on a cadence can render while the PC is idle), so the toolkit holds the job: it starts it
detached with a log, under the usage the person chose, keeps it out of the round-end cleanup, reports progress and waits without
permission cards, and tells the handoff whether it finished.

The job runs under a small wrapper (this module as a script) that records the exit code next to the log — the process that started
it (the agent's tool server) is gone by the next round.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

NAME_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,40}$")
QUIET_MIN = 30  # fallback for status() callers without the person's round rule (round_idle_min)
MAX_WAIT = 540  # 한 번에 기다리는 최대 초 — 도구 호출 하나가 너무 오래 붙잡지 않게 (다시 부르면 더 기다린다)


def _affinity_ok() -> bool:
    try:
        import psutil  # noqa: PLC0415
        return hasattr(psutil.Process, "cpu_affinity")
    except ImportError:
        return False


# 이 운영체제에서 툴킷이 실제로 거는 제한 — 카드·상태에 그대로 말한다 (macOS 는 코어 지정이 없어 우선순위만)
LIMITS = "낮은 우선순위 · 고른 비율의 CPU 코어" if _affinity_ok() else "낮은 우선순위만 (이 운영체제는 CPU 코어를 지정할 수 없다)"


def job_dir(root: str | Path) -> Path:
    return Path(root) / ".beom" / "jobs"


def _psutil():
    try:
        import psutil  # noqa: PLC0415
    except ImportError:
        return None
    return psutil


def start(root: str | Path, name: str, argv_cmd: list[str], env: dict | None, cap: int, label: str = "") -> dict:
    """감싸개로 떼어 띄운다 — 라운드가 끝나도 산다 (Windows: Job 밖으로, POSIX: 새 세션). argv_cmd·env: 툴킷이 셸 명령을 돌리는 말과
    프로젝트 환경 (wb_run 과 같은 것 — 비밀 이름이 빠진 환경, 프로젝트의 의존성·도구 버전). cap: CPU 사용 상한(%) — 감싸개가 낮은
    우선순위와 (되는 운영체제에서) 그 비율의 코어로 명령을 돌린다 (자식이 물려받는다). 그래픽카드는 툴킷이 직접 막을 수 없어 상태에
    부하를 사실로 싣는다."""
    d = job_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    log, ex = d / f"{name}.log", d / f"{name}.exit"
    for f in (log, ex):
        try:
            f.unlink()
        except OSError:
            pass
    argv = [sys.executable, "-X", "utf8", "-m", "beom_workbench.core.jobs", str(log), str(ex), json.dumps(argv_cmd), str(int(cap))]
    kw: dict = {"cwd": str(root), "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "env": env}
    if os.name == "nt":
        flags = 0x00000200 | 0x08000000  # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        try:
            p = subprocess.Popen(argv, creationflags=flags | 0x01000000, **kw)  # CREATE_BREAKAWAY_FROM_JOB — 에이전트가 닫혀도 산다
        except OSError:
            p = subprocess.Popen(argv, creationflags=flags, **kw)  # Job 이 빠져나가기를 막으면 그대로 (라운드와 함께 끝날 수 있다)
    else:
        p = subprocess.Popen(argv, start_new_session=True, **kw)
    ps = _psutil()
    ctime = None
    if ps is not None:
        try:
            ctime = ps.Process(p.pid).create_time()
        except Exception:  # noqa: BLE001
            ctime = None
    return {"pid": p.pid, "ctime": ctime, "command": label or " ".join(argv_cmd), "started": time.time(), "log": str(log), "cap": int(cap)}


def _alive(job: dict) -> bool:
    ps = _psutil()
    if ps is None or not job.get("pid"):
        return False
    try:
        p = ps.Process(int(job["pid"]))
        if job.get("ctime") and abs(p.create_time() - float(job["ctime"])) >= 2:
            return False  # 같은 번호를 다른 프로세스가 쓴다
        if not job.get("ctime") and p.create_time() > float(job.get("started") or 0) + 5:
            return False  # 시작 시각을 못 적었으면 — 작업보다 늦게 생긴 프로세스는 같은 번호를 다시 쓴 남의 것
        if Path(str(job.get("log", ""))).with_suffix(".exit").is_file():
            return False  # 끝났다고 적혀 있다 — 그 번호의 프로세스는 이미 남의 것일 수 있다
        return p.is_running() and p.status() != getattr(ps, "STATUS_ZOMBIE", "zombie")
    except Exception:  # noqa: BLE001
        return False


def pids(job: dict) -> set[int]:
    """감싸개와 그 아래 프로세스."""
    ps = _psutil()
    if ps is None or not _alive(job):
        return set()
    try:
        p = ps.Process(int(job["pid"]))
        return {p.pid} | {k.pid for k in p.children(recursive=True)}
    except Exception:  # noqa: BLE001
        return set()


def tail(path: str | Path, n: int = 1500) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - n * 4))
            txt = f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    lines = [ln.split("\r")[-1] for ln in txt.replace("\r\n", "\n").split("\n")]  # 진행 막대(\r)는 마지막 모습만
    return "\n".join(lines)[-n:]


def status(job: dict, idle_min: float | None = None) -> dict:
    """idle_min: minutes of no activity after which the job is reported as possibly stuck — the person's own round rule
    (round_idle_min, the same one that judges a silent agent); QUIET_MIN only when the caller has no settings."""
    ex = Path(str(job.get("log", ""))).with_suffix(".exit")
    code = None
    try:
        code = int(ex.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        pass
    running = code is None and _alive(job)
    state = "running" if running else ("done" if code == 0 else ("failed" if code is not None else "stopped"))
    out = {"state": state, "exit_code": code, "minutes": round((time.time() - float(job.get("started") or time.time())) / 60, 1),
           "tail": tail(job.get("log", ""))}
    if running:  # 도는 동안의 이 PC 부하 — 상한 안에서 도는지 사실로 본다
        idle = _idle_minutes(job)
        if idle is not None:
            out["idle_minutes"] = idle
            if idle >= (idle_min or QUIET_MIN):
                # not a time limit on the job: it has used no CPU, moved no data and written no output for this long — it may be
                # stuck or waiting on something. The person decides (the agent asks), the toolkit does not stop it
                out["stuck"] = (f"{idle:g}분째 CPU·디스크 사용과 출력이 모두 없다 — 멈췄거나 무언가를 기다리는 중일 수 있다. 계속 기다리지 말고 "
                                "마지막 출력을 보고 사용자에게 묻는다 (wb_person_ask) — 멈출지는 사용자가 정한다")
        from beom_workbench.core import machine
        out["load"] = machine.load()
        out["cap_percent"] = job.get("cap")
    return out


def _idle_minutes(job: dict) -> float | None:
    """Minutes since the job's process tree last did anything (CPU, I/O, or new output in its log). The last sample sits next to
    the log, so every status call — from any process — compares with the one before. None when it cannot be measured."""
    import json as _json
    from beom_workbench.common import liveness
    log = Path(str(job.get("log", "")))
    side = log.with_suffix(".activity")
    now = time.time()
    act = liveness.sample(int(job["pid"])) if job.get("pid") else None
    if act is None:
        return None
    try:
        act["log"] = log.stat().st_size
    except OSError:
        act["log"] = None
    try:
        prev = _json.loads(side.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        prev = {}
    last, since = prev.get("act"), float(prev.get("since") or now)
    if not last or liveness.moved(last, act) or act.get("log") != last.get("log"):
        since = now
    try:
        side.write_text(_json.dumps({"act": act, "since": since}), encoding="utf-8")
    except OSError:
        pass
    return round((now - since) / 60, 1)


def stop(job: dict) -> None:
    ps = _psutil()
    if ps is None:
        return
    for pid in sorted(pids(job), reverse=True):
        try:
            ps.Process(pid).kill()
        except Exception:  # noqa: BLE001
            pass


def cap_choices(load: dict, cores: int) -> list[tuple[str, int]]:
    """쓸 만큼의 선택지 — 고정 비율이 아니라 지금 이 PC 의 사실(코어 수, 다른 프로그램이 쓰는 CPU)로 만든다: 남은 여유의 절반 ·
    여유에서 코어 하나 몫만 남기기 · 전부. (이름, CPU 상한 %)."""
    n = max(1, int(cores or 1))
    busy = float(load.get("cpu_percent") or 0)
    room = max(100 / n, 100 - busy)                      # 다른 프로그램이 쓰고 남은 몫 (적어도 코어 하나)
    half = max(100 / n, room / 2)
    most = max(half, room - 100 / n)

    def label(name: str, cap: float) -> str:
        return f"{name} — CPU 코어 {max(1, int(n * cap / 100))}/{n}개 ({int(cap)}%)"
    out = [(label("여유 있게", half), int(half)), (label("대부분", most), int(most)), (label("전부", 100), 100)]
    seen: set = set()
    return [x for x in out if not (x[1] in seen or seen.add(x[1]))]


def cap_question(load: dict, cores: int, gpus: list[dict]) -> str:
    """사양·부하를 사실로 적은 질문."""
    bits = [f"CPU 코어 {cores}개 (지금 다른 프로그램이 {load.get('cpu_percent', '?')}% 사용)"]
    if load.get("memory_percent") is not None:
        bits.append(f"메모리 {load['memory_percent']}% 사용 중")
    for g, info in zip(load.get("gpus") or [], gpus or [{}] * len(load.get("gpus") or [])):
        bits.append(f"그래픽카드 {info.get('name') or ''} {g['memory_used_mb'] / 1024:.1f}/{g['memory_total_mb'] / 1024:.0f}GB·"
                    f"{int(g['util_percent'])}% 사용·{int(g['temperature_c'])}°C")
    return ("오래 걸리는 작업(모델로 만들기·긴 렌더링)에 이 PC 를 얼마나 쓸까요? 이 PC: " + " · ".join(bits) +
            f". 툴킷이 거는 제한: {LIMITS}. 고른 값은 만드는 프로그램의 사용량 기본 설정으로도 씁니다 "
            "(그래픽카드는 프로그램의 설정 — 해상도·메모리 아끼기·한 번에 하나 — 으로 맞춥니다). 숫자(%)만 적어도 됩니다.")


def parse_cap(answer: dict, choices: list[tuple[str, int]]) -> int:
    """카드 답 — 고른 선택지(카드의 구조), 또는 숫자 하나만 적은 값(70·70%). 그 밖(답 없음·글)은 0 — 사용자가 정하지 않았다."""
    pick = str((answer or {}).get("choice") or (answer or {}).get("text") or "").strip()
    for name, cap in choices:
        if pick == name:
            return cap
    m = re.fullmatch(r"(\d{1,3})\s*%?", pick)
    if m and 1 <= int(m.group(1)) <= 100:
        return int(m.group(1))
    return 0


def limit_self(cap: int) -> str:
    """이 프로세스(와 앞으로 띄울 자식)를 낮은 우선순위로, CPU 코어를 cap% 만 쓰게 — 사용자가 PC 를 쓰는 동안 버벅이지 않게."""
    ps = _psutil()
    if ps is None:
        return ""
    done = []
    try:
        p = ps.Process()
        p.nice(ps.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 10)
        done.append("낮은 우선순위")
        n = os.cpu_count() or 1
        keep = max(1, int(n * max(10, min(100, int(cap))) / 100))
        if keep < n and hasattr(p, "cpu_affinity"):  # macOS 는 코어 지정이 없다 — 우선순위만
            p.cpu_affinity(list(range(keep)))
            done.append(f"코어 {keep}/{n}개")
    except Exception:  # noqa: BLE001 — 못 걸어도 작업은 돈다
        pass
    return " · ".join(done)


def _wrap(log: str, ex: str, argv_json: str, cap: int) -> int:
    """감싸개 — 상한을 걸고 명령을 돌리고 출력은 로그로, 끝나면 종료 코드를 남긴다."""
    applied = limit_self(cap)
    argv_cmd = json.loads(argv_json)
    with open(log, "ab", buffering=0) as out:
        out.write(f"$ {argv_cmd[-1] if argv_cmd else ''}\n".encode("utf-8"))
        if applied:
            out.write(f"[상한 {cap}%: {applied}]\n".encode("utf-8"))
        try:
            code = subprocess.call(argv_cmd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        except OSError as e:
            out.write(f"start failed: {e}\n".encode("utf-8"))
            code = 127
    Path(ex).write_text(str(code), encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(_wrap(sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])))
