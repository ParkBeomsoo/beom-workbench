"""Model downloads for programs that run AI models on this PC — detached, resumable, verified, asked once with the real size.

A multi-gigabyte download through the shell is cut at the shell's time limit and shows no progress, so agents quietly demoted the
requested models to 'optional'. The toolkit downloads instead: it reads the file list, sizes, checksums and the current revision from
the hub (facts for the card: size, free disk, licence), asks once, and downloads in a detached process that outlives the round (like a
long job), pinned to that revision, resuming a broken file and checking each file's checksum. The hub token goes only to the hub's own
host (never to the storage host a download redirects to) and never on a command line. A model that needs the person's account (log
in, accept the terms, a token) is handed to the person as a step — never skipped silently. Each download writes only its own state
file, so readers never race a writer.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HUB = "https://huggingface.co"
TOKEN_ENV = "BEOM_MODEL_TOKEN"  # 내려받는 프로세스에 토큰을 넘기는 환경 변수 — 명령줄에 싣지 않는다 (프로세스 목록에 보인다)
WEIGHT_EXT = (".safetensors", ".bin", ".pt", ".pth", ".ckpt", ".onnx", ".gguf", ".h5", ".msgpack", ".tflite", ".mlmodel")


class FetchError(Exception):
    def __init__(self, msg: str, status: int = 0, transient: bool = False):
        super().__init__(msg)
        self.status, self.transient = status, transient


class _SameHostAuth(urllib.request.HTTPRedirectHandler):
    """다른 호스트로 넘어가는 리다이렉트에서는 인증 머리글을 뗀다 — 허브 토큰이 저장소(CDN) 호스트로 가지 않게."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlparse(newurl).hostname != urllib.parse.urlparse(req.full_url).hostname:
            for k in list(new.headers):
                if k.lower() == "authorization":
                    del new.headers[k]
            new.unredirected_hdrs.pop("Authorization", None)
        return new


_OPENER = urllib.request.build_opener(_SameHostAuth)


def _open(url: str, headers: dict, start: int = 0, method: str = "GET", timeout: float = 60):
    """HTTP 응답 — 시험에서 바꿔 끼운다."""
    h = {"User-Agent": "beom-workbench-model-fetch", **headers}
    if start:
        h["Range"] = f"bytes={start}-"
    return _OPENER.open(urllib.request.Request(url, headers=h, method=method), timeout=timeout)  # noqa: S310 — 모델 허브·사용자가 고른 주소


def token(root: Path) -> str:
    """허브 토큰 — 대상 폴더 .env 의 HF_TOKEN (사람 단계 카드가 넣는 곳) 또는 환경 변수."""
    env = Path(root) / ".env"
    try:
        for line in env.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k.strip() in ("HF_TOKEN", "HUGGINGFACE_TOKEN", "HUGGING_FACE_HUB_TOKEN") and v.strip():
                return v.strip().strip("\"'")
    except OSError:
        pass
    return os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or ""


def _auth(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"} if tok else {}


def is_url(source: str) -> bool:
    return str(source).lower().startswith(("https://", "http://"))


def listing(source: str, tok: str = "") -> dict:
    """받을 파일·크기·체크섬과 고정할 리비전 — 허브 저장소면 공식 API 로 (gated 여부 포함), 주소면 그 파일 하나."""
    if is_url(source):
        try:
            with _open(source, {}, method="HEAD", timeout=30) as r:
                size = int(r.headers.get("Content-Length") or 0)
        except urllib.error.HTTPError as e:
            raise FetchError(f"주소를 열 수 없다 (HTTP {e.code})", e.code, e.code >= 500) from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise FetchError(f"주소에 닿지 않는다 ({e})", 0, True) from e
        name = Path(urllib.parse.urlparse(source).path).name or "download.bin"
        return {"kind": "url", "files": [{"name": name, "size": size, "url": source, "sha256": ""}], "gated": False, "revision": ""}
    repo = str(source).strip().strip("/")
    try:
        with _open(f"{HUB}/api/models/{repo}?blobs=true", _auth(tok), timeout=30) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise FetchError(f"모델 저장소를 열 수 없다: {repo} (HTTP {e.code})", e.code, e.code >= 500) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise FetchError(f"모델 허브에 닿지 않는다 ({e})", 0, True) from e
    rev = str(data.get("sha") or "main")  # 지금 리비전에 고정 — 받는 사이 main 이 바뀌어도 섞이지 않게
    files = [{"name": s["rfilename"], "size": int(s.get("size") or (s.get("lfs") or {}).get("size") or 0),
              "sha256": str((s.get("lfs") or {}).get("sha256") or ""),
              "url": f"{HUB}/{repo}/resolve/{rev}/{urllib.parse.quote(s['rfilename'])}"} for s in data.get("siblings") or []]
    return {"kind": "hub", "files": files, "gated": data.get("gated") or False, "revision": rev,
            "license": (data.get("cardData") or {}).get("license")}


def pick(files: list[dict], patterns: list[str] | None) -> list[dict]:
    if not patterns:
        return list(files)
    return [f for f in files if any(fnmatch.fnmatch(f["name"], p) or f["name"] == p for p in patterns)]


def weight_formats(files: list[dict]) -> list[str]:
    """저장소에 든 가중치 파일 형식 — 둘 이상이면 같은 모델이 여러 형식으로 들어 있다 (쓸 것만 고르게 한다)."""
    return sorted({Path(f["name"]).suffix.lower() for f in files if Path(f["name"]).suffix.lower() in WEIGHT_EXT})


# ---------------------------------------------------------------- 상태 — 내려받기마다 자기 파일 하나 (쓰는 쪽은 그 프로세스뿐)
def _state_dir(settings, run_id: str) -> Path:
    from beom_workbench.core import inbox
    return inbox.run_dir(settings, run_id) / "models"


def _state_path(base: Path, key: str) -> Path:
    return base / (hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".json")


def _read(path: Path) -> dict:
    for _ in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            time.sleep(0.05)  # 쓰는 순간(os.replace)이면 잠깐 뒤 다시
    return {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    for _ in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows — 읽는 쪽이 잠깐 열고 있다
            time.sleep(0.05)
    os.replace(tmp, path)


def states(settings, run_id: str) -> dict:
    out = {}
    d = _state_dir(settings, run_id)
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        s = _read(f)
        if s.get("source"):
            out[s["source"]] = s
    return out


def save(settings, run_id: str, key: str, **upd) -> dict:
    p = _state_path(_state_dir(settings, run_id), key)
    cur = {**_read(p), **upd, "source": key, "at": time.time()}
    _write(p, cur)
    return cur


INLINE = False  # 시험용 — 떼어 낸 프로세스 대신 이 프로세스의 스레드로 받는다 (가짜 허브를 끼울 수 있게)
_THREADS: dict = {}


def alive(state: dict) -> bool:
    """내려받는 프로세스가 아직 도는가 (번호를 다시 쓴 남의 프로세스가 아닌지 시작 시각으로)."""
    t = _THREADS.get(state.get("source"))
    if t is not None and not state.get("pid"):
        return t.is_alive()
    try:
        import psutil  # noqa: PLC0415
        p = psutil.Process(int(state.get("pid") or 0))
        if state.get("ctime") and abs(p.create_time() - float(state["ctime"])) >= 2:
            return False
        return p.is_running() and p.status() != getattr(psutil, "STATUS_ZOMBIE", "zombie")
    except Exception:  # noqa: BLE001
        return False


def start(settings, run_id: str, key: str, files: list[dict], dest: Path, tok: str, revision: str = "") -> dict:
    """떼어 낸 프로세스로 받는다 — 라운드가 끝나도 이어 간다 (긴 작업과 같은 방식). 토큰은 환경 변수로만 넘긴다."""
    path = _state_path(_state_dir(settings, run_id), key)
    total = sum(f["size"] for f in files)
    save(settings, run_id, key, state="downloading", done_bytes=0, total_bytes=total, dest=str(dest), revision=revision,
         files=[f["name"] for f in files], error="", transient=False, abandoned=False, started=time.time())
    plan = path.with_suffix(".plan")
    plan.write_text(json.dumps({"key": key, "files": files, "dest": str(dest), "hub_auth": not is_url(key)}), encoding="utf-8")
    if INLINE:
        import threading
        t = threading.Thread(target=run_plan, args=(path, plan, tok), daemon=True)
        _THREADS[key] = t
        save(settings, run_id, key, pid=None, ctime=None)
        t.start()
        return _read(path)
    env = {**os.environ, **({TOKEN_ENV: tok} if tok else {})}
    argv = [sys.executable, "-X", "utf8", "-m", "beom_workbench.core.modelfetch", str(path), str(plan)]
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "env": env}
    if os.name == "nt":
        flags = 0x00000200 | 0x08000000  # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        try:
            p = subprocess.Popen(argv, creationflags=flags | 0x01000000, **kw)  # CREATE_BREAKAWAY_FROM_JOB — 에이전트가 닫혀도 산다
        except OSError:
            p = subprocess.Popen(argv, creationflags=flags, **kw)
    else:
        p = subprocess.Popen(argv, start_new_session=True, **kw)
    ctime = None
    try:
        import psutil  # noqa: PLC0415
        ctime = psutil.Process(p.pid).create_time()
    except Exception:  # noqa: BLE001
        pass
    return save(settings, run_id, key, pid=p.pid, ctime=ctime)


def stop(state: dict) -> None:
    if not alive(state):
        return
    try:
        import psutil  # noqa: PLC0415
        psutil.Process(int(state["pid"])).kill()
    except Exception:  # noqa: BLE001
        pass


def _hash_file(path: Path, h) -> None:
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)


def run_plan(state_path: Path, plan_path: Path, tok: str | None = None) -> int:
    """내려받는 프로세스 — 계획대로 받고, 자기 상태 파일만 쓴다. 끊기면 다음에 이어 받는다."""
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    files, dest, key = plan["files"], Path(plan["dest"]), plan["key"]
    tok = (os.environ.get(TOKEN_ENV, "") if tok is None else tok) if plan.get("hub_auth") else ""
    total = sum(f["size"] for f in files)
    done = 0

    def put(**upd):
        _write(state_path, {**_read(state_path), **upd, "source": key, "at": time.time()})

    try:
        for f in files:
            out = dest / f["name"]
            out.parent.mkdir(parents=True, exist_ok=True)
            if out.is_file() and (not f["size"] or out.stat().st_size == f["size"]):
                done += out.stat().st_size
                continue
            part = out.with_name(out.name + ".part")
            for attempt in range(2):
                have = part.stat().st_size if part.is_file() else 0
                if f["size"] and have > f["size"]:  # 받을 것보다 큰 조각 — 다른 리비전의 것이다
                    part.unlink()
                    have = 0
                h = hashlib.sha256()
                try:
                    # per read: the download fails only when no byte arrives for the person's idle rule (a big file is not slow-killed)
                    from beom_workbench.core import procjob
                    resp = _open(f["url"], _auth(tok), start=have, timeout=procjob.idle_seconds())
                except urllib.error.HTTPError as e:
                    if e.code == 416 and attempt == 0:  # 서버가 이어 받기를 거절 — 조각을 버리고 처음부터 한 번
                        part.unlink(missing_ok=True)
                        continue
                    raise
                with resp:
                    resumed = have and getattr(resp, "status", 200) == 206
                    if resumed:
                        _hash_file(part, h)
                    else:
                        have = 0
                    with part.open("ab" if resumed else "wb") as w:
                        last = time.monotonic()
                        while True:
                            chunk = resp.read(1 << 20)
                            if not chunk:
                                break
                            w.write(chunk)
                            h.update(chunk)
                            have += len(chunk)
                            if time.monotonic() - last > 2:
                                put(state="downloading", done_bytes=done + have, total_bytes=total, file=f["name"])
                                last = time.monotonic()
                break
            size = part.stat().st_size
            if f["size"] and size != f["size"]:
                raise FetchError(f"{f['name']}: 받은 크기 {size} ≠ {f['size']} (연결이 끊겼다)", 0, True)
            if f.get("sha256") and h.hexdigest() != f["sha256"]:
                part.unlink(missing_ok=True)
                raise FetchError(f"{f['name']}: 체크섬이 맞지 않아 버렸다 (다시 받는다)", 0, True)
            os.replace(part, out)
            done += out.stat().st_size
        put(state="done", done_bytes=done, total_bytes=total, file="", error="")
        return 0
    except Exception as e:  # noqa: BLE001 — 실패도 사실로 남긴다
        code = getattr(e, "code", 0) or getattr(e, "status", 0)
        transient = (isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError)) and not isinstance(e, urllib.error.HTTPError)) \
            or getattr(e, "transient", False) or (isinstance(code, int) and code >= 500)
        put(state="failed", error=str(e)[:300], status=code if isinstance(code, int) else 0, transient=bool(transient))
        return 1


def unfinished(settings, run_id: str, since: float = 0.0) -> list[dict]:
    """끝나지 않은 내려받기 — 받는 중·멈춘 것·실패한 것 (에이전트가 그만두기로 한 것과 since 앞에 시작한 것은 빼고)."""
    out = []
    for k, s in states(settings, run_id).items():
        if s.get("state") == "done" or s.get("abandoned") or float(s.get("started") or 0) < since:
            continue
        out.append({"source": k, "running": s.get("state") == "downloading" and alive(s), **s})
    return out


def free_bytes(path: Path) -> int:
    p = Path(path)
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return 0


def gb(n: int) -> str:
    return f"{n / 1024 ** 3:.1f}GB" if n >= 1024 ** 3 else f"{n / 1024 ** 2:.0f}MB"


if __name__ == "__main__":
    sys.exit(run_plan(Path(sys.argv[1]), Path(sys.argv[2])))
