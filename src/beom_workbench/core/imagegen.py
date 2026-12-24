"""Local image generator — pictures for design work, made on this PC with a program and a model the toolkit downloads itself.

Why: designers in the studio could only draw with CSS and SVG, and a page with no picture on it lost to every real product site it
was compared with (bench 2026-12). Why this engine: one prebuilt program (stable-diffusion.cpp) that runs on NVIDIA, AMD, Intel and
Apple GPUs, needs no Python packages, and ends when the picture is written, so no server keeps holding memory.

- Install: image-gen.lock.json pins the release and every model file with a sha256. Only files that match are kept, the folder is
  moved into place once all of them are there, and a cut download continues where it stopped (the model set is about 11 GB).
- One GPU job at a time on this PC: ~/.gpu-job.lock (JSON {owner, pid, since}), shared with any other tool that keeps to it.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

from beom_workbench.common import fswalk

LOCK = Path(__file__).with_name("image-gen.lock.json")
_PIN = ".pin.json"
DIR = "img"           # where generated pictures live, next to the page that uses them (.beom/design/img, then .beom/looks/img)
STEPS = 8             # the turbo model is distilled for 8 steps; more adds time, not detail
SIDE = (512, 1536)    # limit: the sides the model was trained around — outside it, subjects repeat or fall apart
PIXELS = 1_600_000    # limit: the largest picture that stays on an 8 GB card


def lock() -> dict:
    try:
        d = json.loads(LOCK.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def root(settings) -> Path:
    return Path(settings.home) / "tools" / "image-gen"


def _asset() -> tuple[str, dict | None]:
    """(platform key, the engine build for this PC or None)."""
    osname = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    m = platform.machine().lower()
    key = f"{osname}-{'arm64' if m in ('arm64', 'aarch64') else 'x64' if m in ('amd64', 'x86_64') else m}"
    return key, ((lock().get("engine") or {}).get("assets") or {}).get(key)


def _files() -> dict[str, dict]:
    return (lock().get("model") or {}).get("files") or {}


def download_bytes() -> int:
    asset = _asset()[1] or {}
    return int(asset.get("size") or 0) + sum(int(f["size"]) for f in _files().values())


def _digest() -> str:
    asset = _asset()[1] or {}
    return hashlib.sha256(json.dumps([asset.get("sha256"), {k: v["sha256"] for k, v in sorted(_files().items())}]).encode()).hexdigest()


def program(settings) -> Path | None:
    names = ("sd-cli.exe", "sd.exe") if os.name == "nt" else ("sd-cli", "sd")
    for n in names:
        hit = next((p for p in fswalk.rglob(root(settings) / "engine", n) if p.is_file()), None)
        if hit:
            return hit
    return None


def installed(settings) -> bool:
    if settings is None:
        return False
    d = root(settings)
    try:
        pin = json.loads((d / _PIN).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return pin.get("digest") == _digest() and program(settings) is not None and all(
        (d / "model" / Path(f["path"]).name).is_file() for f in _files().values())


def unfit(settings=None) -> str | None:
    """Why this PC cannot run it, or None. Said before the download, not after 11 GB. A card whose memory cannot be read is not
    refused: the first picture will tell."""
    from beom_workbench.core import machine
    key, asset = _asset()
    if not asset:
        return f"이 PC({key})용 실행 파일이 없음"
    need = (lock().get("model") or {}).get("needs") or {}
    ram = machine.memory_gb()
    if ram is not None and ram < need.get("ram_gb", 0):
        return f"메모리가 모자람 — {ram}GB (필요 {need['ram_gb'] + 1:g}GB)"
    cards = machine.gpus()
    known = [g["vram_gb"] for g in cards if g.get("vram_gb")]
    if known and max(known) < need.get("vram_gb", 0):
        return f"그래픽 메모리가 모자람 — {max(known)}GB (필요 8GB)"
    if not cards:
        return "그래픽 카드를 찾지 못함"
    return None


# ── install ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        while chunk := f.read(1 << 22):  # bound: the file's end
            h.update(chunk)
    return h.hexdigest()


def _download(url: str, dest: Path, size: int, sha256: str) -> None:
    """To disk in pieces, going on from what an earlier try left. Raises when the finished file is not the pinned one (and drops it)."""
    from beom_workbench.core import setup
    have = dest.stat().st_size if dest.is_file() else 0
    if have > size:
        dest.unlink()
        have = 0
    if have < size:
        head = {"User-Agent": "beom-workbench-setup", "Accept": "application/octet-stream", **({"Range": f"bytes={have}-"} if have else {})}
        with urllib.request.urlopen(urllib.request.Request(url, headers=head), timeout=setup._net_idle()) as resp:  # noqa: S310 — pinned https sources only
            if have and resp.status != 206:  # the server sent the whole file again
                have = 0
            shown = -1
            with dest.open("ab" if have else "wb") as out:
                while chunk := resp.read(1 << 20):  # bound: the pinned size (a longer answer stops below)
                    out.write(chunk)
                    have += len(chunk)
                    if have > size:
                        break
                    if (pct := have * 100 // size) // 10 != shown:
                        shown = pct // 10
                        print(f"  {dest.name}: {pct}% ({have >> 20} / {size >> 20} MB)", file=sys.stderr, flush=True)
    if have < size:
        raise OSError(f"{dest.name}: 받다가 끊김 ({have >> 20} / {size >> 20} MB) — 다시 설치하면 이어 받는다")
    if _sha256(dest) != sha256:
        dest.unlink(missing_ok=True)
        raise ValueError(f"체크섬이 맞지 않음: {dest.name} — 받은 파일을 버림")


def install(settings, fetch=None) -> dict:
    """Download the pinned program and model. {ok, results: [{name, ok, skipped | error}]}. fetch(url, dest, size, sha256): for tests."""
    from beom_workbench.core import setup
    fetch = fetch or _download
    if installed(settings):
        return {"ok": True, "results": [{"name": "image-gen", "ok": True, "skipped": "이미 같은 버전으로 설치됨"}]}
    if why := unfit(settings):
        return {"ok": False, "results": [{"name": "image-gen", "ok": False, "error": why}]}
    eng, asset = lock()["engine"], _asset()[1]
    dest = root(settings)
    part = dest.with_name(".image-gen.part")  # kept after a failure: the next try goes on from it
    part.mkdir(parents=True, exist_ok=True)
    results = []
    left = download_bytes() - sum(p.stat().st_size for p in fswalk.rglob(part, "*") if p.is_file())
    if shutil.disk_usage(part).free < left + (2 << 30):
        return {"ok": False, "results": [{"name": "image-gen", "ok": False, "error": f"디스크 여유가 모자람 — {(left >> 30) + 2}GB 필요 ({part.parent})"}]}
    jobs = [(eng["name"], f"https://github.com/{eng['repo']}/releases/download/{eng['tag']}/{asset['file']}", part / asset["file"], asset)]
    (part / "model").mkdir(exist_ok=True)
    jobs += [(Path(f["path"]).name, f"https://huggingface.co/{f['repo']}/resolve/{f['commit']}/{f['path']}", part / "model" / Path(f["path"]).name, f)
             for f in _files().values()]
    for name, url, to, f in jobs:
        try:
            fetch(url, to, int(f["size"]), f["sha256"])
            results.append({"name": name, "ok": True})
        except (OSError, ValueError, urllib.error.URLError) as e:
            results.append({"name": name, "ok": False, "error": f"{type(e).__name__}: {e}"[:300]})  # cut: one error line for the settings screen
            return {"ok": False, "results": results}
    try:
        archive = jobs[0][2]
        shutil.rmtree(part / "engine", ignore_errors=True)
        with zipfile.ZipFile(archive) as zf:
            setup._safe_extract(zf, part / "engine")
        archive.unlink()
        if os.name != "nt":
            for p in fswalk.rglob(part / "engine", "sd*"):
                if p.is_file():
                    p.chmod(0o755)
        (part / _PIN).write_text(json.dumps({"tag": eng["tag"], "digest": _digest()}), encoding="utf-8")
        shutil.rmtree(dest, ignore_errors=True)
        part.rename(dest)
    except Exception as e:  # noqa: BLE001 — a broken archive or a folder in use: tell why, keep the downloaded model
        results.append({"name": eng["name"], "ok": False, "error": f"{type(e).__name__}: {e}"[:300]})  # cut: one error line for the settings screen
        return {"ok": False, "results": results}
    return {"ok": installed(settings), "results": results}


# ── making pictures ─────────────────────────────────────────────────────────────────────────────────────────────────

def _gpu_lock_path() -> Path:
    return Path.home() / ".gpu-job.lock"


@contextlib.contextmanager
def gpu_turn(waiting=None):
    """Hold this PC's one GPU turn. Waits while the holder's process lives, takes over a dead holder's lock.
    waiting(owner): told who holds it when the wait begins and each time the holder changes, then '' when the turn comes."""
    from beom_workbench.common import liveness
    p, told = _gpu_lock_path(), None
    while True:  # bound: ends when the holder finishes or dies
        # stamped at each try, so the lock says when the turn began, not when the waiting did
        me = json.dumps({"owner": "beom-workbench image-gen", "pid": os.getpid(), "since": datetime.now().astimezone().isoformat(timespec="seconds")})
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(me)
            break
        except FileExistsError:
            try:
                raw = p.read_text(encoding="utf-8")
                held = json.loads(raw)
                pid = int(held["pid"])
            except FileNotFoundError:
                continue
            except (OSError, ValueError, KeyError, TypeError):
                held, pid = {}, 0
                try:  # a holder that is just writing it, or a broken file nobody will clear
                    if time.time() - p.stat().st_mtime < 30:
                        time.sleep(1)
                        continue
                except OSError:
                    continue
            if not pid or liveness.alive(pid) is False:
                with contextlib.suppress(OSError):
                    if not pid or p.read_text(encoding="utf-8") == raw:  # still the dead holder's
                        p.unlink()
                continue
            who = str(held.get("owner") or "다른 작업")
            if waiting and who != told:
                told = who
                waiting(who)
            time.sleep(3)
    if waiting and told is not None:
        waiting("")
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            if p.read_text(encoding="utf-8") == me:
                p.unlink()


def size(width: int, height: int) -> tuple[int, int]:
    """The asked shape at a size the model draws well: sides in SIDE, area in PIXELS, multiples of 16."""
    w, h = max(1, int(width)), max(1, int(height))
    k = min(1.0, (PIXELS / (w * h)) ** 0.5, SIDE[1] / max(w, h))
    k = max(k, min(SIDE[0] / min(w, h), SIDE[1] / max(w, h)))
    return tuple(max(256, int(x * k) // 16 * 16) for x in (w, h))


def argv(settings, prompt: str, out: Path, w: int, h: int, seed: int) -> list[str]:
    m = {k: root(settings) / "model" / Path(f["path"]).name for k, f in _files().items()}
    return [str(program(settings)), "--diffusion-model", str(m["diffusion"]), "--llm", str(m["text"]), "--vae", str(m["vae"]),
            "-p", prompt, "--cfg-scale", "1.0", "--steps", str(STEPS), "-W", str(w), "-H", str(h), "-s", str(seed),
            "--offload-to-cpu", "--attn-type", "auto,diffusion=flash", "--vae-tiling", "-o", str(out)]


def generate(settings, prompt: str, out: Path, width: int, height: int, seed: int = 0, waiting=None) -> dict:
    """One picture. {ok, file, width, height, seed, secs | error}. The program ends with the picture; nothing keeps running."""
    from beom_workbench.core import procjob
    if not installed(settings):
        return {"ok": False, "error": "그림 생성기가 설치되지 않음 (setup 의 image-gen)"}
    prompt = " ".join(str(prompt or "").split())
    if not prompt:
        return {"ok": False, "error": "prompt 에 그릴 것을 적는다"}
    w, h = size(width, height)
    seed = int(seed) or int.from_bytes(os.urandom(3), "big")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.part{out.suffix}")
    tmp.unlink(missing_ok=True)
    import subprocess
    try:
        with gpu_turn(waiting):
            t = time.monotonic()
            cp = procjob.run_live_text(argv(settings, prompt, tmp, w, h, seed), settings=settings, cwd=str(program(settings).parent),
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            secs = round(time.monotonic() - t, 1)
        if cp.returncode or not tmp.is_file():
            said = (cp.stderr or "") + (cp.stdout or "")
            if re.search(r"out of (device )?memory|ErrorOutOfDeviceMemory|failed to allocate", said, re.I):
                return {"ok": False, "error": "그래픽 메모리가 모자람 — 다른 프로그램이 쓰는 중이면 끝난 뒤 다시"}
            return {"ok": False, "error": f"그림을 만들지 못함 (종료 코드 {cp.returncode}): {said[-300:].strip()}"}  # cut: the tail names the failure
        tmp.replace(out)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}  # cut: one error line for the designer
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
    return {"ok": True, "file": str(out), "width": w, "height": h, "seed": seed, "secs": secs}
