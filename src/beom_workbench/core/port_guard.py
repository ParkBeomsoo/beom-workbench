"""포팅 지킴이 — AI 가 혼자 정하면 안 되는 것은 사람 확인을 받게 하고, 검증 뒤에 바뀐 것은 게이트에서 잡는다.

1. 사람 확인 (approval): 차이 허용(port-accept)·생략(omitted)·케이스 약화(capture 사이에 케이스가 빠지거나 비교 규칙이 바뀜)는
   AI 가 기록할 수는 있지만 '제안'일 뿐이다. 사용자가 MCP 확인 창(elicitation) 또는 터미널 직접 입력(port-approve)으로
   승인해야 게이트가 통과한다. 승인은 그때 보여 준 내용의 지문에 묶인다 — 차이 내용·사유·케이스가 바뀌면 다시 승인.
2. 변조 탐지 (port_log): 원장 쓰기마다 해시 사슬에 기록 — 매핑 상태 지문, 검사 기록 지문, 승인.
   툴킷을 거치지 않고 원장(SQLite)이나 골든 파일을 고치면 지문이 어긋나 게이트가 실패한다.
3. 낡은 검증 (target fingerprint): 검증 때 대상 저장소 지문을 남기고, 그 뒤 코드가 바뀌면 검증을 다시 요구한다.

한계: 툴킷은 사용자 권한으로 도는 로컬 프로그램이다. 같은 권한을 가진 쪽이 작정하고 사슬까지 다시 계산하면 막을 수 없다.
목표는 '모르게 지나가는 것'을 없애는 것 — 지름길은 실패로 드러나고, 최종 판정은 CI 같은 깨끗한 환경에서 다시 돌릴 수 있다.
"""
from __future__ import annotations

import fnmatch
import getpass
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from beom_workbench.core import ledger
from beom_workbench.core.checkpoints import hidden
from beom_workbench.core import procjob  # long or cold commands: no clock, judged by activity

SKIP_DIRS = {".git", "node_modules", "target", "__pycache__", ".venv", "venv", "dist", "build",
             ".pytest_cache", ".mypy_cache", ".next", ".gradle"}
MAX_FILES = 20000
MAX_FILE_BYTES = 4 * 1024 * 1024
# decision-change: 사용자가 계획 카드에서 결정을 바꾼 결과로 고친 기준 — 사용자의 선택이 승인이다 (실행기만 이 채널로 승인한다).
# 이 이름이 빠져 있어 결정을 바꾼 실행이 자동 승인에서 멈췄다 (실험 128)
HUMAN_CHANNELS = {"mcp-elicitation", "cli-tty", "desktop-app", "decision-change"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha(obj) -> str:
    data = obj if isinstance(obj, (bytes, str)) else json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


# ---------------------------------------------------------------- 대상 저장소 지문

def _git_files(root: Path) -> list[str] | None:
    try:
        out = procjob.run_live(['git', '-C', str(root), 'ls-files', '-co', '-t', '--exclude-standard', '-z'])
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    # -C 로 들어간 폴더 기준 상대 경로로 나온다 (하위 폴더가 대상이면 그 아래만). -t 로 추적('H' 등)·미추적('?')을 가른다
    files = []
    for entry in out.stdout.decode("utf-8", "replace").split("\0"):
        tag, _, rel = entry.partition(" ")
        if not rel or _toolkit_path(rel) or (tag == "?" and _generated(rel)):
            continue
        files.append(rel)
    return sorted(files)


def _generated(rel: str) -> bool:
    """추적하지 않는 빌드·캐시 산출물 — .gitignore 가 없어도 지문에 넣지 않는다. 검증·테스트가 돌 때마다 생기는
    __pycache__ 같은 것이 지문을 바꾸면 '검증 뒤 대상 코드가 바뀜' 으로 방금 한 검증이 무효가 된다."""
    parts = rel.split("/")
    return rel.endswith((".pyc", ".pyo")) or any(p in SKIP_DIRS for p in parts[:-1])


def _toolkit_path(rel: str) -> bool:
    # .gitignore 는 프로그램이 아니다 — 툴킷이 인계 때 .beom/ 을 더하면 '검증 뒤 코드가 바뀜'이 되어 다시 검증하느라 한 라운드를 더 썼다 (실험 135)
    # 프로그램 설명서·커버리지 출력도 그렇다 — 변경 탭·커밋이 빼는 툴킷 파일(hidden)과 같은 판단 (흐름 시험 174: 설명서를 쓰면 인계마다
    # 다시 검증하는 라운드가 1~2번 더 돌았다)
    return rel == ".gitignore" or rel.endswith("/.gitignore") or "/.beom/" in rel or hidden(rel)


def _walk_files(root: Path) -> list[str]:
    return _scan_files(root)[0]


def _scan_files(root: Path) -> tuple[list[str], dict]:
    """대상 폴더의 파일 목록(흔한 빌드 폴더·툴킷 파일 제외, 이름순·같은 폴더의 파일이 하위 폴더보다 먼저) + 파일마다 디렉터리를 읽을 때 함께 나온
    (크기·수정 시각). os.walk + Path 로 파일마다 경로를 만들고 stat 을 다시 부르면 파일 1만 6천 개에 3초 넘게 걸렸다 — 한 번 읽어 얻은 값을 쓴다."""
    files: list[str] = []
    meta: dict = {}

    def walk(path: str, rel_dir: str) -> bool:
        try:
            with os.scandir(path) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            return True
        dirs = []
        for e in entries:
            try:
                is_dir = e.is_dir()
            except OSError:
                is_dir = False
            if is_dir:
                if e.name not in SKIP_DIRS and e.name != ".beom":
                    dirs.append(e)
                continue
            rel = rel_dir + e.name
            if _toolkit_path(rel):
                continue
            files.append(rel)
            try:
                meta[rel] = os.stat(e.path) if e.is_symlink() else e.stat()
            except OSError:
                pass
            # no count cap — this list feeds the verify/finish fingerprint, and a file past a cap could change unseen
        for d in dirs:
            try:
                if d.is_symlink():  # os.walk 처럼 링크된 폴더는 내려가지 않는다
                    continue
            except OSError:
                continue
            if not walk(d.path, rel_dir + d.name + "/"):
                return False
        return True

    walk(str(root), "")
    return files, meta


# 파일 내용 지문 캐시 — (크기, 수정 시각)이 그대로면 다시 읽지 않는다 (git 의 인덱스와 같은 판단). 앱이 1.5초마다
# 상태를 물을 때 큰 저장소 전체를 매번 읽어 창이 멈추던 것을 막는다.
_DIGEST: dict[str, tuple[int, int, bytes]] = {}


RACY_SEC = 2.0  # 방금 바뀐 파일 — 같은 시각 틱 안에 같은 크기로 또 바뀔 수 있어 (크기, 시각)만으로는 같은 내용이라 못 한다


def _file_digest(p: Path, st) -> bytes:
    key = str(p)
    hit = _DIGEST.get(key)
    if hit and hit[0] == st.st_size and hit[1] == st.st_mtime_ns:
        return hit[2]
    d = hashlib.sha256(p.read_bytes()).digest()
    if len(_DIGEST) > 200_000:
        _DIGEST.clear()
    # git 의 'racy' 항목과 같은 판단 — 방금 바뀐 파일은 기억하지 않고 다음에도 다시 읽는다 (기억하면 그 틱 안의 다음 수정을 못 본다:
    # 바뀐 파일을 그대로라고 보고 지난 검증 결과를 다시 쓸 수 있다)
    import time
    if time.time() - st.st_mtime >= RACY_SEC:
        _DIGEST[key] = (st.st_size, st.st_mtime_ns, d)
    return d


_FP: dict[str, tuple[float, str]] = {}


def target_fingerprint(root: str | Path, fresh: bool = False, max_age: float = 0, extra: list | tuple = ()) -> str:
    """대상 저장소의 파일 목록·내용 지문 (git 이면 추적+미추적(무시 제외) 파일, 아니면 흔한 빌드 폴더 제외).
    max_age: 화면 표시용 — 그 초 안에 잰 값이 있으면 다시 걷지 않는다 (검증·완료 판정은 언제나 새로)."""
    # 파일 목록은 매번 새로 (다른 프로세스 — 에이전트의 MCP 서버 — 가 남긴 지문과 맞아야 한다). 내용은 _file_digest 캐시로.
    import time
    key = str(Path(root).resolve()) + "|" + "|".join(str(x) for x in extra)
    hit = _FP.get(key)
    if max_age and not fresh and hit and time.monotonic() - hit[0] < max_age:
        return hit[1]
    # 화면 표시(max_age)는 디렉터리를 읽을 때 나온 크기·수정 시각을 그대로 쓴다 — 관문 판정(fresh·max_age 없음)은 파일마다 직접 물어 확실하게
    # (디렉터리 항목의 시각은 쓰는 중인 파일에서 늦게 갱신될 수 있어 판정에는 쓰지 않는다)
    value = _fingerprint(Path(root), listing=bool(max_age and not fresh))
    if extra:  # 대상 폴더 밖(같은 저장소)에 매핑한 구현 파일 — 바뀌면 검증이 낡았다
        h = hashlib.sha256(value.encode())
        for p in extra:
            p = Path(p)
            try:
                h.update(str(p).encode() + b"\0" + _file_digest(p, p.stat()))
            except OSError:
                h.update(str(p).encode() + b"\0missing")
        value = h.hexdigest()
    _FP[key] = (time.monotonic(), value)
    return value


DOC_ONLY = (".md", ".mdx", ".rst", ".adoc", ".docx", ".xlsx", ".pptx", ".pdf", ".hwpx")  # 동작을 바꾸지 않는 문서 — README·명세·이름 사전


def _fingerprint(root: Path, listing: bool = False) -> str:
    files = _git_files(root)
    meta: dict = {}
    if files is None:
        files, meta = _scan_files(root)
    files = [f for f in files if not f.lower().endswith(DOC_ONLY)]  # 검증 뒤에 README·사전을 맞춰도 검증이 낡지 않는다
    h = hashlib.sha256()
    # every file counts: the first MAX_FILES by content, the rest by (size, mtime) like big files — cheap, and a change to a
    # file past the content budget still makes the verification stale (a cut list let it pass unseen)
    for i, rel in enumerate(files):
        p = root / rel
        st = meta.get(rel) if listing else None
        if st is None:
            try:
                st = p.stat()
            except OSError:
                continue
        h.update(rel.encode() + b"\0")
        if st.st_size > MAX_FILE_BYTES or i >= MAX_FILES:
            h.update(f"size:{st.st_size}:{st.st_mtime_ns}".encode())
        else:
            try:
                h.update(_file_digest(p, st))
            except OSError:
                h.update(b"unreadable")
    return h.hexdigest()


# ---------------------------------------------------------------- 케이스 규칙

RULES_V = 3  # 케이스 지문의 방식 — 3: 부르는 함수(call)도 뺀다 · 2: 선택자·기다리는 시간을 뺀다. 예전 기록과는 그 방식으로 견준다


def case_rules(cases: list[dict], legacy: bool = False, v: int = RULES_V) -> dict[str, str]:
    """케이스 이름 → 내용(입력·비교 규칙) 지문. 이름이 같은데 지문이 다르면 케이스가 바뀐 것.
    화면 요소를 찾는 방법(선택자·기다리는 시간)은 무엇을 확인하는지가 아니다 — 그것만 고쳐도 사용자 승인을 다시 기다렸다.
    legacy: 예전 방식(전부 넣음) — 예전 방식으로 남은 기록과 견줄 때."""
    pick = (lambda c: c) if legacy else (lambda c: _shown(c, call=v < 3))
    return {c.get("name") or f"#{i}": _sha(pick({k: v for k, v in c.items() if k != "name"})) for i, c in enumerate(cases)}


def rules_of(detail: dict, other: dict) -> tuple[dict, dict]:
    """두 기록(detail·other)의 케이스 지문을 같은 방식으로 — 한쪽이 예전 방식이면 둘 다 예전 방식으로."""
    if detail.get("rules_v") == other.get("rules_v"):
        return detail.get("rules") or {}, other.get("rules") or {}
    if detail.get("rules_v") and other.get("rules_v"):  # 2 와 3 — 둘 다 2 방식으로
        v2 = lambda d: d.get("rules_v2") if d.get("rules_v") == 3 else d.get("rules")  # noqa: E731
        return v2(detail) or {}, v2(other) or {}
    old = lambda d: d.get("rules_legacy") if d.get("rules_v") else d.get("rules")  # noqa: E731
    return old(detail) or {}, old(other) or {}


def case_change(baseline: dict[str, str], rules: dict[str, str]) -> dict | None:
    removed = sorted(set(baseline) - set(rules))
    changed = sorted(n for n in rules if n in baseline and baseline[n] != rules[n])
    return {"removed": removed, "changed": changed} if removed or changed else None


# ---------------------------------------------------------------- 해시 사슬 기록

def _check_digest(row) -> str:
    r = dict(row)
    return _sha({k: r.get(k) for k in ("id", "port_id", "kind", "cases", "passed", "failed", "detail", "evidence_id", "created_at")})


def map_digest(conn, port_id: str) -> str:
    rows = conn.execute("SELECT item_id, kind, label, status, target_ref, target_text, note FROM port_map "
                        "WHERE port_id = ? ORDER BY item_id", (port_id,)).fetchall()
    return _sha([list(r) for r in rows])


def _head(conn, port_id: str) -> str | None:
    row = conn.execute("SELECT log_head FROM port WHERE id = ?", (port_id,)).fetchone()
    return row["log_head"] if row else None


def record(conn, port_id: str, action: str, payload: dict | None = None, checks: list[str] = ()) -> str:
    """원장 쓰기 뒤에 호출 — 매핑 상태 지문과 이번에 만든 검사 기록 지문을 사슬에 잇는다."""
    with ledger.tx(conn):
        last = conn.execute("SELECT hash FROM port_log WHERE port_id = ? ORDER BY seq DESC LIMIT 1", (port_id,)).fetchone()
        body = dict(payload or {})
        if last is None and action != "create":
            # v9 이전에 만든 포팅: 지금 상태를 출발점으로 삼는다 (이전 기록은 검사 밖)
            body["adopted_checks"] = {r["id"]: _check_digest(r) for r in conn.execute(
                "SELECT * FROM port_check WHERE port_id = ?", (port_id,)).fetchall()}
        body["map_digest"] = map_digest(conn, port_id)
        body["checks"] = {cid: _check_digest(conn.execute("SELECT * FROM port_check WHERE id = ?", (cid,)).fetchone())
                          for cid in checks if cid}
        prev = last["hash"] if last else f"genesis:{port_id}"
        at = _now()
        text = json.dumps(body, ensure_ascii=False, sort_keys=True, default=str)
        h = _sha(prev + "|" + action + "|" + text + "|" + at)
        conn.execute("INSERT INTO port_log (port_id, action, payload, at, prev, hash) VALUES (?, ?, ?, ?, ?, ?)",
                     (port_id, action, text, at, prev, h))
        conn.execute("UPDATE port SET log_head = ? WHERE id = ?", (h, port_id))
    return h


def _logs(conn, port_id: str) -> list[dict]:
    return [{**dict(r), "payload": json.loads(r["payload"])}
            for r in conn.execute("SELECT * FROM port_log WHERE port_id = ? ORDER BY seq", (port_id,)).fetchall()]


def integrity(conn, port_id: str) -> dict:
    """사슬이 이어지는지, 지금 매핑 상태·검사 기록이 마지막으로 기록된 것과 같은지."""
    logs = _logs(conn, port_id)
    head = _head(conn, port_id)
    problems: list[str] = []
    if not logs:
        if head:
            problems.append("기록 사슬이 지워짐 (원장의 마지막 기록 표시는 남아 있음)")
        return {"ok": not problems, "legacy": not head, "problems": problems}
    prev = f"genesis:{port_id}"
    known: dict[str, str] = {}
    for lg in logs:
        text = json.dumps(lg["payload"], ensure_ascii=False, sort_keys=True, default=str)
        if lg["prev"] != prev or _sha(prev + "|" + lg["action"] + "|" + text + "|" + lg["at"]) != lg["hash"]:
            problems.append(f"기록 사슬 끊김 (seq {lg['seq']}, {lg['action']})")
            break
        prev = lg["hash"]
        known.update(lg["payload"].get("adopted_checks") or {})
        known.update(lg["payload"].get("checks") or {})
    if head != prev:
        problems.append("원장의 마지막 기록 표시가 사슬 끝과 다름")
    if logs[-1]["payload"].get("map_digest") != map_digest(conn, port_id):
        problems.append("매핑 상태가 툴킷 밖에서 바뀜 (마지막 기록과 다름)")
    for r in conn.execute("SELECT * FROM port_check WHERE port_id = ?", (port_id,)).fetchall():
        if r["id"] not in known:
            problems.append(f"기록에 없는 검사 결과 {r['id']} ({r['kind']})")
        elif known[r["id"]] != _check_digest(r):
            problems.append(f"검사 결과 {r['id']} ({r['kind']}) 가 기록 뒤에 바뀜")
    return {"ok": not problems, "legacy": False, "problems": problems[:20], "entries": len(logs)}


# ---------------------------------------------------------------- 사람 확인

def divergence_cases(rows: list[dict], pattern: str) -> list[dict]:
    return [{"name": r["name"], "diffs": r.get("accepted_diffs") or []}
            for r in rows if r.get("accepted") is not None and fnmatch.fnmatchcase(r["name"], pattern)]


def divergence_fp(pattern: str, reason: str, cases: list[dict]) -> str:
    return _sha({"pattern": pattern, "reason": reason, "cases": sorted((c["name"], c["diffs"]) for c in cases)})


def fingerprint(obj) -> str:
    return _sha(obj)


def _approved(logs: list[dict]) -> set[tuple[str, str]]:
    return {(lg["payload"]["item_id"], lg["payload"]["fingerprint"]) for lg in logs
            if lg["action"] == "approve" and lg["payload"].get("channel") in HUMAN_CHANNELS}


def is_approved(conn, port_id: str, item_id: str, fp: str) -> bool:
    return (item_id, fp) in _approved(_logs(conn, port_id))


# ---------------------------------------------------------------- 원래 있던 테스트

BASELINE_FILE_MAX, BASELINE_TOTAL_MAX = 100_000, 2_000_000


def _blob_dir(conn, store: Path | None) -> Path | None:
    """Where originals too big for the record are kept — beside the sources file, else beside the ledger database."""
    if store is not None:
        return Path(store).parent / "blobs"
    try:
        db = next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main" and r[2]), None)
    except Exception:  # noqa: BLE001
        db = None
    return Path(db).parent / "blobs" if db else None


def record_baseline(conn, port_id: str, root: Path, store: Path | None = None) -> None:
    """작업을 시작할 때(첫 요구사항·슬라이스 단계, 코드를 고치기 전) 원래 있던 테스트 파일을 기록 사슬에 남긴다 — 한 번만.
    원래 테스트는 '예전 동작' 을 기대한다. 요청으로 동작이 바뀌면 고쳐야 하지만, 맞추려고 고치거나 지우면 회귀를 가린다.
    바뀐 것은 사람이 차이를 보고 확인한다 (tests_changed).
    store: 원래 소스를 둘 파일 (원장 폴더) — 바꾼 함수를 부르는 기존 코드(연관된 곳)를 찾을 때 쓴다 (impact). 사슬에는 지문만."""
    if any(lg["action"] == "baseline_tests" for lg in _logs(conn, port_id)):
        return
    from beom_workbench.core import impact, layout
    root = Path(root)
    files, total = {}, 0
    blobs = _blob_dir(conn, store)
    for f in sorted(layout.test_files(root)):
        try:
            data = Path(f).read_bytes()
        except OSError:
            continue
        ent = {"sha": hashlib.sha256(data).hexdigest()}
        if len(data) <= BASELINE_FILE_MAX and total + len(data) <= BASELINE_TOTAL_MAX:
            ent["text"] = data.decode("utf-8", "replace")
            total += len(data)
        elif (b := impact.keep_blob(blobs, data, ent["sha"])):  # past the record's inline budget: kept beside it, never lost
            ent["blob"] = b
        files[os.path.relpath(f, root).replace("\\", "/")] = ent
    extra = {}
    if store is not None:
        text = json.dumps(impact.snapshot(root, blobs), ensure_ascii=False)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(text, encoding="utf-8")
        extra = {"sources_file": store.name, "sources_sha": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    record(conn, port_id, "baseline_tests", {"files": files, **extra})


def baseline(conn, port_id: str) -> dict | None:
    return next((lg["payload"] for lg in _logs(conn, port_id) if lg["action"] == "baseline_tests"), None)


def baseline_sources(conn, port_id: str, folder: Path) -> dict:
    """작업을 시작할 때 기록한 원래 소스 {경로: {sha, text?}} — 기록이 없거나 파일이 기록 뒤에 바뀌었으면 {}."""
    b = baseline(conn, port_id) or {}
    f = Path(folder) / b["sources_file"] if b.get("sources_file") else None
    if not f or not f.is_file():
        return {}
    text = f.read_text(encoding="utf-8")
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != b.get("sources_sha"):
        return {}  # 툴킷 밖에서 바뀐 기록 — 쓰지 않는다
    return json.loads(text)


def tests_changed(conn, port_id: str, root: Path) -> list[dict] | None:
    """원래 있던 테스트 중 바뀌거나 지워진 것 — [{file, state, diff}] (없으면 None)."""
    import difflib
    base = baseline(conn, port_id)
    if not base:
        return None
    out = []
    for rel, ent in sorted((base.get("files") or {}).items()):
        try:
            now = (Path(root) / rel).read_bytes()
        except OSError:
            now = None
        if now is not None and hashlib.sha256(now).hexdigest() == ent["sha"]:
            continue
        if now is None:
            diff = "(지움)"
        elif "text" in ent:
            old_l, new_l = ent["text"].splitlines(), now.decode("utf-8", "replace").splitlines()
            ops = difflib.SequenceMatcher(None, [x.rstrip() for x in old_l], [x.rstrip() for x in new_l], autojunk=False).get_opcodes()
            if all(tag in ("equal", "insert") for tag, *_ in ops):
                continue  # 원래 줄은 그대로 두고 테스트를 더하기만 함 — 원래 기대를 바꾸지 않았다
            diff = "\n".join(difflib.unified_diff(old_l, new_l, f"{rel} (원래)", f"{rel} (지금)", lineterm="", n=1))[:4000]
        else:
            diff = "(파일이 커서 차이를 보여 주지 못함)"
        out.append({"file": rel, "state": "deleted" if now is None else "changed", "diff": diff})
    return out or None


def measurable(root: Path, rel: str, browser: set | None = None) -> bool:
    """툴킷이 합격 케이스를 돌리며 이 파일의 실행 범위를 잴 수 있나 — 케이스가 띄우는 파이썬·node 프로세스에서 도는 파일.
    브라우저에서 도는 화면 코드(페이지가 불러오는 JS·JSX 등)와 다른 언어는 못 잰다 (사람 확인 카드로)."""
    from beom_workbench.core import layout, port
    if not rel.endswith((".py", *port.NODE_RUN_EXTS)):
        return False
    if browser is None:
        browser = layout.browser_files(root)
    return rel.replace("\\", "/") not in browser


def coverage_gap(conn, port_id: str) -> dict | None:
    """구현 파일이 모두 툴킷이 잴 수 없는 언어이고 측정 기록도 없으면 그 파일들 — 사람 확인으로 넘길 것.
    없으면 에이전트가 커버리지 도구를 찾고 설치하려 하거나, 없는 '생략 승인' 을 사용자에게 요청하며 같은 자리를 돈다."""
    last = conn.execute("SELECT detail FROM port_check WHERE port_id = ? AND kind = 'adequacy:target' ORDER BY rowid DESC LIMIT 1",
                        (port_id,)).fetchone()
    if last:
        # 측정은 됐지만 도구가 읽지 못한 화면 코드(JSX 등)가 있으면 그것만 사람 확인으로
        rows = (json.loads(last["detail"]) if isinstance(last["detail"], str) else last["detail"] or {}).get("rows") or []
        files = sorted({r["target"].rsplit(":", 1)[0] for r in rows if r.get("unmeasurable")})
        return {"files": files, "exts": sorted({PurePosixPath(f).suffix for f in files})} if files else None
    if conn.execute("SELECT 1 FROM port_check WHERE port_id = ? AND kind LIKE 'adequacy%' LIMIT 1", (port_id,)).fetchone():
        return None
    row = conn.execute("SELECT target_root FROM port WHERE id = ?", (port_id,)).fetchone()
    if not row:
        return None
    root = Path(row["target_root"])
    files = sorted({m.group(1).replace("\\", "/") for r in conn.execute(
        "SELECT target_ref FROM port_map WHERE port_id = ? AND status = 'ported'", (port_id,)).fetchall()
        if (m := re.fullmatch(r"(.+?):\d+", r["target_ref"] or ""))})
    files = [f for f in files if not f.startswith(".beom/")]
    from beom_workbench.core import layout
    browser = layout.browser_files(root)
    if not files or any(measurable(root, f, browser) for f in files):
        return None
    return {"files": files, "exts": sorted({PurePosixPath(f).suffix or PurePosixPath(f).name for f in files})}


_HOW_KEYS = {"selector", "selectors", "sel", "wait_ms", "wait", "timeout", "timeout_ms"}


def _shown(ex: dict, call: bool = False) -> dict:
    """기대값 승인의 지문에 넣을 것 — 사용자가 승인하는 것(무엇을 넣고 무엇이 나와야 하는지). 목록 안 순서와 화면 요소를 찾는 방법
    (선택자·기다리는 시간)은 뺀다. 실험: 케이스 하나를 끼워 넣거나 선택자만 고쳐도 순서가 밀린 뒤 케이스까지 모두 다시 승인을 기다렸다."""
    # 부르는 함수·여는 화면 파일·띄우는 앱 경로 — 이름만 바꿔도 다시 승인을 기다렸다 (call=True: 예전 방식)
    drop = _HOW_KEYS if call else _HOW_KEYS | {"call", "file", "app"}

    def strip(v):
        if isinstance(v, dict):
            return {k: strip(x) for k, x in v.items() if k not in drop}
        if isinstance(v, list):
            return [strip(x) for x in v]
        return v
    return strip({k: v for k, v in ex.items() if k != "order"})


def reviews(conn, port_id: str, last_diff: dict | None, last_capture: dict | None) -> list[dict]:
    """사람 확인이 필요한 항목과 승인 여부. 지문은 '지금 보여 줄 내용' 기준 — 내용이 바뀌면 예전 승인은 무효."""
    approved = _approved(_logs(conn, port_id))
    rows = (last_diff or {}).get("detail", {}).get("rows", []) if last_diff else []
    items = []
    reqs = [dict(r) for r in conn.execute("SELECT item_id, label FROM port_map WHERE port_id = ? AND kind = 'requirement'",
                                          (port_id,)).fetchall()]
    if reqs:
        reqs.sort(key=lambda r: int(r["item_id"][1:]))
        listing = [(r["item_id"], r["label"]) for r in reqs]
        items.append({"item_id": "requirements", "kind": "requirements", "fingerprint": _sha(listing),
                      "summary": f"요구사항 {len(reqs)}개 — 이 목록대로 만든다",
                      "detail": [{"case": rid, "diff": text[:240]} for rid, text in listing]})
    for r in conn.execute("SELECT * FROM port_map WHERE port_id = ? AND kind = 'divergence' ORDER BY label",
                          (port_id,)).fetchall():
        cases = divergence_cases(rows, r["label"])
        if not cases:
            continue  # 마지막 검증에서 이 허용으로 넘어간 케이스가 없음 — 확인할 것도 없다
        fp = divergence_fp(r["label"], r["note"], cases)
        items.append({"item_id": r["item_id"], "kind": "divergence", "fingerprint": fp,
                      "summary": f"차이 허용 '{r['label']}' — 사유: {r['note']}",
                      "detail": [{"case": c["name"], "diff": (c["diffs"] or ["?"])[0][:240]} for c in cases[:10]],
                      "proposed_by": r["actor"]})
    for r in conn.execute("SELECT * FROM port_map WHERE port_id = ? AND status = 'omitted' AND kind != 'divergence' "
                          "ORDER BY item_id", (port_id,)).fetchall():
        fp = _sha({"item": r["item_id"], "label": r["label"], "note": r["note"]})
        items.append({"item_id": r["item_id"], "kind": "omitted", "fingerprint": fp,
                      "summary": f"생략: {r['label']} — 사유: {r['note']}", "proposed_by": r["actor"]})
    for name, ex in sorted(((last_capture or {}).get("detail", {}).get("expectations") or {}).items()):
        fp = _sha({"name": name, **_shown(ex)})
        legacy_fp = [_sha({"name": name, **_shown(ex, call=True)}), _sha({"name": name, **ex})]  # 예전 방식으로 승인한 것도 그대로 인정한다
        src = ex["source"]
        was = "원본에 없음(새 동작)" if ex["new"] else f"원본 status {src['status']} {src['body']}"
        items.append({"item_id": f"expect:{name}", "kind": "expectation", "fingerprint": fp, "legacy_fingerprint": legacy_fp,
                      "summary": f"기대값 '{name}' — {'원본에 없는 새 동작' if ex['new'] else '원본과 다르게'}",
                      "detail": [{"case": name, "diff": f"{was[:200]} → 기대 {json.dumps(ex['expect'], ensure_ascii=False)[:200]}"}]})
    change = (last_capture or {}).get("detail", {}).get("change") if last_capture else None
    if change:
        fp = _sha(change)
        items.append({"item_id": f"cases:{last_capture['id']}", "kind": "case_change", "fingerprint": fp,
                      "summary": f"케이스 변경 — 빠짐 {len(change['removed'])}개, 바뀜 {len(change['changed'])}개 (이전 capture 대비)",
                      "detail": change})
    root_row = conn.execute("SELECT target_root FROM port WHERE id = ?", (port_id,)).fetchone()
    changed = tests_changed(conn, port_id, Path(root_row["target_root"])) if root_row and root_row["target_root"] else None
    if changed:
        items.append({"item_id": "tests", "kind": "tests_changed", "fingerprint": _sha(changed),
                      "summary": f"원래 있던 테스트 {len(changed)}개를 바꾸거나 지움 — 원래 테스트는 예전 동작을 기대합니다. "
                                 "요청으로 동작이 바뀐 만큼만 고쳤는지 차이를 보고 승인하세요",
                      "detail": [{"case": c["file"], "diff": c["diff"]} for c in changed[:20]]})
    imp = conn.execute("SELECT detail FROM port_check WHERE port_id = ? AND kind = 'impact' ORDER BY rowid DESC LIMIT 1",
                       (port_id,)).fetchone()
    if imp:
        d = json.loads(imp["detail"]) if isinstance(imp["detail"], str) else imp["detail"] or {}
        left = [c for c in d.get("callers") or [] if c.get("executed") is not True]
        if left:
            items.append({"item_id": "impact", "kind": "impact", "fingerprint": _sha(left),
                          "summary": f"바꾼 함수를 부르는 기존 코드 {len(left)}곳을 합격 케이스가 거치지 않음 — 이 동작들이 그대로인지 "
                                     "확인되지 않았습니다. 영향이 없거나 따로 확인했으면 승인하세요",
                          "detail": {"files": [f"{c['target']} {c['caller']} → {', '.join(c['calls'])}" for c in left[:20]]
                                              + ([f"… 그 밖에 {len(left) - 20}곳 더 (모두 {len(left)}곳)"] if len(left) > 20 else [])}})
    rules = conn.execute("SELECT detail FROM port_check WHERE port_id = ? AND kind = 'screen_rules' ORDER BY rowid DESC LIMIT 1",
                         (port_id,)).fetchone()
    if rules:
        d = json.loads(rules["detail"]) if isinstance(rules["detail"], str) else rules["detail"] or {}
        found = d.get("findings") or []
        if d.get("held"):  # 자동 실행 — 에이전트가 고치지 않고 두기로 한 곳(까닭과 함께)만. 나머지는 에이전트가 고칠 차례다
            found = [f for f in found if f.get("kept")]
        if found:
            # 지문은 파일·내용으로만 — 줄 번호를 넣으면 다른 곳을 고쳐 줄이 밀릴 때마다 승인한 카드가 다시 뜬다
            # 개수가 든 요약(공백만 바꾼 줄 N곳 등)은 숫자를 빼고 — 개수만 바뀌어도 승인한 카드가 다시 떴다
            fp = _sha(sorted({(f["at"].rsplit(":", 1)[0], re.sub(r"\d+", "#", f["summary"])) for f in found}))
            reuse = sum(1 for f in found if f.get("kind") == "reuse")
            tone = sum(1 for f in found if f.get("kind") == "tone")
            rest = len(found) - reuse - tone
            parts = (([f"다른 화면들과 다르게 만든 곳 {rest}개"] if rest else [])
                     + ([f"이미 있는 문구·함수·클래스·값 목록을 다시 만든 곳 {reuse}개"] if reuse else [])
                     + ([f"기존 화면 문구의 말투·언어·번역 목록과 다르게 쓴 곳 {tone}개"] if tone else []))
            items.append({"item_id": "screen_rules", "kind": "screen_rules", "fingerprint": fp,
                          "summary": " · ".join(parts) + " — 이 프로젝트의 기존 코드(근거)와 견준 결과입니다. 일부러 그렇게 한 것이 "
                                     "맞으면 승인하세요",
                          "detail": {"files": [f"{f['at']} {f['summary']}" + (f" ← {f['evidence'][0]}" if f.get("evidence") else "")
                                               + (f" — 그대로 둔 까닭: {f['kept']}" if f.get("kept") else "")
                                               for f in found[:20]]
                                     # the card shows 20 lines; the approval (fingerprint) covers every finding — say how many more
                                     + ([f"… 그 밖에 {len(found) - 20}곳 더 (모두 {len(found)}곳 — wb_port_verify 의 screen_rules 결과에 전부 있다)"]
                                        if len(found) > 20 else [])}})
    gap = coverage_gap(conn, port_id)
    if gap:
        items.append({"item_id": "coverage", "kind": "coverage_unmeasured", "fingerprint": _sha(gap),
                      "summary": f"실행 범위 측정 불가 ({', '.join(gap['exts'])}) — 툴킷이 이 파일들의 실행 범위를 재지 못해 케이스·테스트가 "
                                 "구현 코드를 모두 거쳤는지 확인하지 못했습니다. 합격 케이스·화면 확인·테스트 결과로 충분하면 승인하세요",
                      "detail": {"files": gap["files"]}})
    for it in items:
        old = it.pop("legacy_fingerprint", None)
        it["approved"] = (it["item_id"], it["fingerprint"]) in approved or any((it["item_id"], f) in approved
                                                                                for f in (old if isinstance(old, list) else [old]))
    return items


def approve(conn, port_id: str, items: list[dict], *, channel: str, approved_by: str | None = None) -> list[str]:
    """사람이 확인한 항목을 승인으로 기록. 채널이 사람 확인 경로(MCP 확인 창·터미널 직접 입력)일 때만 게이트가 인정한다."""
    if channel not in HUMAN_CHANNELS:
        raise ValueError(f"사람 확인 채널이 아님: {channel}")
    who = approved_by or getpass.getuser()
    done = []
    for it in items:
        record(conn, port_id, "approve", {"item_id": it["item_id"], "kind": it["kind"], "fingerprint": it["fingerprint"],
                                          "shown": it["summary"], "channel": channel, "approved_by": who})
        done.append(it["item_id"])
    return done


def render(items: list[dict]) -> str:
    lines = []
    for i, it in enumerate(items, 1):
        lines.append(f"{i}. [{it['kind']}] {it['summary']}")
        if it["kind"] in ("divergence", "expectation", "requirements"):
            lines += [f"     - {d['case']}: {d['diff']}" for d in it["detail"]]
        elif it["kind"] == "case_change":
            d = it["detail"]
            if d["removed"]:
                lines.append(f"     - 빠진 케이스: {', '.join(d['removed'][:15])}")
            if d["changed"]:
                lines.append(f"     - 바뀐 케이스: {', '.join(d['changed'][:15])}")
    return "\n".join(lines)
