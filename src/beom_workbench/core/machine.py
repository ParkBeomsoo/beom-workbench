"""이 PC 의 사양 — 운영체제·CPU·메모리·그래픽카드(VRAM·영상 인코더)·남은 디스크·흔한 실행 도구가 있는지.

AI·미디어 프로그램(로컬 모델·음성·영상 만들기)은 '이 PC 에서 무엇이 돌아가나'가 설계를 가른다. 에이전트가 셸로 사양을 읽으면
명령마다 허락 카드가 뜨고(실험: PC 사양을 읽는 PowerShell 명령에 허락을 받았다) 에이전트마다 읽는 법이 달라진다. 툴킷이 읽기만 하는
명령으로 사실을 모아 준다 — 판단(어떤 모델·해상도가 맞는지)은 에이전트가 이 사실과 공식 문서로 한다. 값을 짐작하지 않는다: 못 읽은
것은 비워 두고 '읽지 못함'으로 적는다.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from beom_workbench.core import procjob  # long or cold commands: no clock, judged by activity

# 일반 실행 도구 — 있으면 버전 한 줄 (없으면 없다고). 그 밖의 도구는 프로젝트 코드가 띄우는 것과 에이전트가 물은 이름만 본다 (어떤
# 분야의 도구를 미리 정해 두지 않는다)
TOOLS = ("python", "python3", "node", "npm", "git", "docker", "java", "dotnet", "go", "cargo", "uv")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,40}$")
_VERSION_ARGS = {"java": ["-version"], "go": ["version"], "dotnet": ["--version"], "ffmpeg": ["-version"], "ffprobe": ["-version"]}


def _run(cmd: list[str], sample: bool = False) -> str:
    """Only short metadata probes. A failed or stale reading is unknown, never a device name."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=8 if sample else 12,  # limit: metadata only, never model execution
                           encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ""
    if p.returncode:
        return ""
    return (p.stdout or p.stderr or "") if cmd[-1] in ("-version", "--version", "version") else (p.stdout or "")


def _first_line(text: str) -> str:
    return next((ln.strip() for ln in text.splitlines() if ln.strip()), "")[:160]


def gpus() -> list[dict]:
    """그래픽카드 — NVIDIA 는 nvidia-smi 로 VRAM·드라이버·CUDA 를, 그 밖은 운영체제가 아는 이름만 (VRAM 은 4GB 를 넘으면 Windows
    WMI 가 틀리게 주므로 적지 않는다)."""
    out: list[dict] = []
    if shutil.which("nvidia-smi"):
        txt = _run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"])
        cuda = re.search(r"CUDA(?: UMD| Driver)? Version:\s*([\d.]+)", _run(["nvidia-smi"]))  # 새 드라이버는 'CUDA UMD Version'
        for ln in txt.splitlines():
            parts = [x.strip() for x in ln.split(",")]
            if len(parts) >= 3 and parts[1].isdigit():
                # 영상 인코더(NVENC)는 카드마다 달라(데이터센터용·일부 저가형은 없다) 짐작해 적지 않는다
                out.append({"name": parts[0], "vendor": "NVIDIA", "vram_gb": round(int(parts[1]) / 1024, 1), "driver": parts[2],
                            **({"cuda": cuda.group(1)} if cuda else {})})
    if sys.platform == "win32":  # 그 밖의 카드(내장 그래픽 등)도 이름은 함께 — NVIDIA 를 찾았다고 빼지 않는다
        txt = _run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name"])
        have = {g["name"].lower() for g in out}
        out += [{"name": n.strip(), "vendor": _vendor(n)} for n in txt.splitlines() if n.strip() and n.strip().lower() not in have]
        return out
    if out:
        return out
    if sys.platform == "darwin":
        txt = _run(["system_profiler", "SPDisplaysDataType"])
        out = [{"name": m.strip(), "vendor": _vendor(m)} for m in re.findall(r"Chipset Model:\s*(.+)", txt)]
        from beom_workbench.common.arch import is_arm64
        if is_arm64():
            for g in out:
                g["note"] = "Apple 실리콘 — 그래픽이 시스템 메모리를 함께 쓴다 (CUDA 없음, Metal/MPS)"
    else:
        txt = _run(["sh", "-c", "lspci 2>/dev/null | grep -Ei 'vga|3d|display'"])
        out = [{"name": ln.split(":", 2)[-1].strip(), "vendor": _vendor(ln)} for ln in txt.splitlines() if ln.strip()]
    return out


def _vendor(name: str) -> str:
    n = name.lower()
    return "NVIDIA" if "nvidia" in n else "AMD" if ("amd" in n or "radeon" in n) else "Intel" if "intel" in n else \
        "Apple" if "apple" in n else ""


def memory_gb() -> float | None:
    try:
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            ms = MS()
            ms.dwLength = ctypes.sizeof(MS)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)) or not ms.ullTotalPhys:
                return None
            return round(ms.ullTotalPhys / 1024 ** 3, 1)
        if sys.platform == "darwin":
            return round(int(_run(["sysctl", "-n", "hw.memsize"]).strip() or 0) / 1024 ** 3, 1) or None
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3, 1)
    except (OSError, ValueError, AttributeError):
        return None


def cpu() -> dict:
    name = ""
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                name = str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        except (ImportError, OSError):
            name = _first_line(_run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"]))
    elif sys.platform == "darwin":
        name = _first_line(_run(["sysctl", "-n", "machdep.cpu.brand_string"]))
    else:
        try:
            m = re.search(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace"))
            name = m.group(1).strip() if m else ""
        except OSError:
            pass
    return {"name": name or platform.processor() or "", "threads": os.cpu_count()}


def tools(extra: list[str] | tuple = ()) -> dict:
    """실행 도구의 버전 — 일반 도구와 extra(프로젝트 코드가 띄우는 것·에이전트가 물은 이름). 있으면 버전 첫 줄, 없으면 None."""
    from concurrent.futures import ThreadPoolExecutor

    def probe(t):
        path = shutil.which(t)
        if not path or _apple_stub(t, path):
            return None
        text = _run([path, *_VERSION_ARGS.get(t, ["--version"])])
        if "was not found" in text and "Microsoft Store" in text:
            return None
        line = next((ln.strip() for ln in text.splitlines() if re.search(r"\d+\.\d+", ln)), "")
        return line[:160] or None  # cut: version display only

    names = list(dict.fromkeys([*TOOLS, *[x for x in extra if isinstance(x, str) and _NAME.fullmatch(x)]]))
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(zip(names, pool.map(probe, names)))


def _apple_stub(tool: str, path: str) -> bool:
    """macOS 의 /usr/bin/java·git·python3 는 실제 도구가 없어도 있는 껍데기 — 실행하면 설치 창을 띄운다. 먼저 사실로 본다."""
    if sys.platform != "darwin" or not path.startswith("/usr/bin/"):
        return False
    probe = ["/usr/libexec/java_home"] if tool == "java" else ["xcode-select", "-p"] if tool in ("git", "python3") else None
    if not probe:
        return False
    try:
        return procjob.run_live(probe).returncode != 0
    except (OSError, subprocess.TimeoutExpired):  # 답하지 않는 조사 — 실제 도구라고 믿지 않는다 (껍데기는 실행하면 설치 창을 띄운다)
        return True


def _python_cmd(name: str) -> bool:
    """이 이름의 파이썬 명령을 사용자가 터미널에서 칠 수 있나 — Windows 스토어 바로가기·macOS 껍데기는 없는 것으로 본다."""
    path = shutil.which(name)
    if not path or _apple_stub(name, path):
        return False
    return not (sys.platform == "win32" and "windowsapps" in path.lower())


def python_note() -> str:
    """이 PC 에서 파이썬을 부르는 이름 — 한쪽만 있을 때만 알린다 (둘 다 있거나 둘 다 없으면 빈 글).
    macOS 에는 기본으로 python 명령이 없다: 인계의 실행 안내가 'python temp.py' 라 사용자가 그대로 치면 돌지 않았고, 에이전트의 검증도
    처음엔 python 으로 돌리다 실패했다."""
    py, py3 = _python_cmd("python"), _python_cmd("python3")
    if py3 and not py:
        return "파이썬은 `python3` 로 부른다 — 이 PC 에는 `python` 명령이 없다 (실행 안내·검증 명령 모두)"
    if py and not py3:
        return "파이썬은 `python` 으로 부른다 — 이 PC 에는 `python3` 명령이 없다 (실행 안내·검증 명령 모두)"
    return ""


def disk_free_gb(path: str | Path) -> float | None:
    try:
        return round(shutil.disk_usage(Path(path)).free / 1024 ** 3, 1)
    except OSError:
        return None


def os_name() -> str:
    """운영체제 — Windows 11 도 platform.release() 는 '10' 이라 빌드 번호(22000 이상이 11)로 가른다."""
    if sys.platform == "win32":
        try:
            build = int(platform.version().split(".")[2])
        except (IndexError, ValueError):
            build = 0
        return f"Windows {'11' if build >= 22000 else platform.release()} (빌드 {build or '?'}, {platform.machine()})"
    if sys.platform == "darwin":
        from beom_workbench.common.arch import is_arm64
        return f"macOS {platform.mac_ver()[0] or '?'} ({'Apple 실리콘' if is_arm64() else 'Intel'})"
    return f"{platform.system()} {platform.release()} ({platform.machine()})"


def gpu_reservation() -> dict | None:
    """Advisory snapshot only. The GPU scheduler owns creation, liveness and cleanup."""
    try:
        with (Path.home() / ".gpu-job.lock").open("rb") as stream:
            raw = stream.read(4097)
            if len(raw) > 4096:
                return {"state": "unknown"}
            record = json.loads(raw)
        pid = record["pid"]
        if type(pid) is int and pid > 0 and isinstance(record["owner"], str):
            return {"state": "reserved", "pid": pid, "owner": record["owner"],
                    "since": str(record.get("since", ""))}
    except FileNotFoundError:
        return None
    except (ValueError, TypeError, KeyError, OSError, RecursionError):
        pass
    return {"state": "unknown"}


def load() -> dict:
    """지금 부하 — CPU 사용률(%), 그래픽카드(NVIDIA)마다 사용률·쓰는 메모리·온도. 무거운 생성을 사용률 상한 안에서 돌리는지 보는 사실.
    못 읽은 칸은 비운다."""
    out: dict = {}
    reservation = gpu_reservation()
    if reservation:
        out["gpu_reservation"] = reservation
    try:
        import psutil  # noqa: PLC0415
        out["cpu_percent"] = psutil.cpu_percent(interval=0.3)
        out["memory_percent"] = psutil.virtual_memory().percent
    except Exception:  # noqa: BLE001 — psutil 이 없으면 비운다
        pass
    if shutil.which("nvidia-smi"):
        rows = []
        txt = _run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader,nounits"],
                   sample=True)
        for line in txt.splitlines():
            parts = [x.strip() for x in line.split(",")]
            if len(parts) == 4 and all(re.fullmatch(r"\d+(?:\.\d+)?", x) for x in parts):
                util, used, total, temp = (float(x) for x in parts)
                rows.append({"util_percent": util, "memory_used_mb": int(used), "memory_total_mb": int(total), "memory_free_mb": max(0, int(total - used)), "temperature_c": temp})
        if rows:
            out["gpus"] = rows
    return out


def facts(target_root: str | Path | None = None, extra_tools: list[str] | tuple = ()) -> dict:
    """사양 모음 — 못 읽은 칸은 None (짐작하지 않는다). 도구는 일반 도구 + 대상 폴더의 코드가 띄우는 실행 파일 + extra_tools."""
    root = Path(target_root) if target_root else Path.cwd()
    while not root.exists() and root != root.parent:  # 아직 만들지 않은 대상 폴더 — 그 폴더가 들어갈 드라이브의 남은 공간
        root = root.parent
    return {"os": os_name(), "cpu": cpu(), "memory_gb": memory_gb(),
            "gpus": gpus(), "disk_free_gb": disk_free_gb(root), "disk_of": str(root),
            "tools": tools([*_spawned(target_root), *extra_tools]), "load": load()}


def _spawned(target_root) -> list[str]:
    """대상 폴더의 코드가 띄우는 실행 파일 (설치 목록에 있는 것) — 그 도구의 버전도 함께 본다."""
    if not target_root or not Path(target_root).is_dir():
        return []
    try:
        from beom_workbench.core import prereqs
        return sorted({exe for t in prereqs.program_tools(target_root) for exe in prereqs.EXECUTABLES.get(t, {t})})
    except Exception:  # noqa: BLE001 — 못 읽으면 일반 도구만
        return []
