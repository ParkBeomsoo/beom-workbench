"""연관된 곳 — 바꾼 기존 함수를 부르는 기존 코드를 구조 분석으로 찾고, 합격 케이스가 그 코드를 실제로 거쳤는지 본다.

원래 있던 테스트는 예전 동작을 기대해서 바뀐 기능의 기준이 되지 못한다. 그래서 완료 판정은 우리가 만든 합격 케이스로 하고,
바꾼 함수의 영향이 닿는 곳(그 함수를 부르는 기존 코드)도 우리 케이스로 확인한다.

- 원래 소스는 작업을 시작할 때(코드를 고치기 전) 기록 사슬에 남긴다 (port_guard.record_baseline 의 sources).
- 바뀐 줄 → 그 줄을 품은 함수(바꾼 함수) → 그 함수를 부르는 함수(연관된 곳): 구조 지도 엔진(codebase-memory)의 함수 위치와
  호출 관계로. 엔진이 없으면 파이썬은 표준 ast 로 (이름으로 이은 호출), 다른 언어는 '분석 못 함' 으로 알린다.
- 거쳤는지는 케이스 실행 계측(port._CaseCoverage)의 함수 단위 기록으로.
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import os
from pathlib import Path

from beom_workbench.core import layout
from beom_workbench.common import fswalk
from beom_workbench.core import procjob  # long or cold commands: no clock, judged by activity

# Text budget for the baseline record. Every source file is recorded (its sha256); only the text is kept within this budget —
# a file past it is read back from git by its sha (old_text) when a check needs what it was. There is no file-count cap: a cap
# here made every file past it look new or unchanged to the checks that compare against the baseline.
SOURCE_FILE_MAX, SOURCE_TOTAL_MAX = 300_000, 5_000_000
CODE_EXTS = tuple(sorted({e for k, exts in layout.LANG_EXT.items() for e in exts}))
# 원래 소스 기록에는 화면 틀(HTML·JSP·템플릿)도 — 만든 뒤 새 화면을 다른 화면들의 쓰임과 비교할 때 (conventions.differences)
SNAP_EXTS = tuple(sorted(set(CODE_EXTS) | {".html", ".htm", ".jsp", ".ejs", ".hbs", ".njk", ".twig", ".erb", ".cshtml", ".razor",
                                            ".php", ".ftl", ".vm", ".j2", ".jinja", ".jinja2", ".mustache", ".liquid",
                                            ".css", ".scss", ".sass", ".less"}))  # 공통 스타일을 고쳤는지도 본다


def scan_roots(target: Path) -> list[Path]:
    """원래 소스를 기록·분석할 자리 — 대상 폴더가 속한 프로젝트들의 자리 (없으면 대상 폴더)."""
    roots = {r for _, r in layout.projects(target)} or {Path(target).resolve()}
    out = []
    for r in sorted(roots, key=lambda p: len(p.parts)):
        if not any(r.is_relative_to(o) for o in out):
            out.append(r)
    return out


def source_files(target: Path) -> list[Path]:
    """기록할 소스 파일 (테스트 파일·작업 폴더·의존성 폴더 빼고) — 코드와 화면 틀."""
    tests = layout.test_files(target)
    out: list[Path] = []
    for root in scan_roots(target):
        for dirpath, dirs, files in fswalk.os_walk(root):
            dirs[:] = [d for d in dirs if d not in layout.SKIP_DIRS and not d.startswith(".")]
            for f in files:
                p = Path(dirpath) / f
                if f.endswith(SNAP_EXTS) and str(p.resolve()) not in tests:
                    out.append(p.resolve())
    return out


def keep_blob(blobs: Path | None, data: bytes, sha: str) -> str | None:
    """Keep the original bytes under their sha256 (content-addressed, written once) — the path, or None when it cannot be kept."""
    if blobs is None:
        return None
    f = Path(blobs) / sha[:2] / sha  # cut: a fan-out folder name; the file is the whole sha
    try:
        if not f.is_file():
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_name(f.name + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(f)
        return str(f)
    except OSError:
        return None


def snapshot(target: Path, blobs: Path | None = None) -> dict:
    """{대상 폴더 기준 경로: {sha, text? | blob?}} — 모든 소스 파일의 지문. 큰 파일·전체가 크면 원문을 기록에 싣지 않고 blobs 폴더에
    지문 이름으로 따로 둔다 (blob) — 원문을 git 에서만 찾던 때는 git 밖 파일의 원래 내용을 잃었다."""
    out, total = {}, 0
    for p in source_files(target):
        try:
            size = p.stat().st_size
            if size > SOURCE_FILE_MAX or total + size > SOURCE_TOTAL_MAX:
                data = p.read_bytes()  # past the inline budget: the text goes beside the record, not into it
                sha = hashlib.sha256(data).hexdigest()
                ent = {"sha": sha, **({"blob": b} if (b := keep_blob(blobs, data, sha)) else {})}
            else:
                data = p.read_bytes()
                ent = {"sha": hashlib.sha256(data).hexdigest(), "text": data.decode("utf-8", "replace")}
                total += len(data)
        except OSError:
            continue
        out[os.path.relpath(p, target).replace("\\", "/")] = ent
    return out


def old_text(target: Path, rel: str, ent: dict) -> str | None:
    """The text a baseline file had at the start — the recorded text, else the git version with the same sha256 (exact, not a
    guess). None when neither is there: the caller must treat that file as not checked, never as unchanged."""
    if isinstance(ent, dict) and ent.get("text") is not None:
        return str(ent["text"])
    if not isinstance(ent, dict) or not ent.get("sha"):
        return None
    if ent.get("blob"):  # the original kept beside the record — used only when its bytes still have the recorded sha
        try:
            data = Path(ent["blob"]).read_bytes()
            if hashlib.sha256(data).hexdigest() == ent["sha"]:
                return data.decode("utf-8", "replace")
        except OSError:
            pass
    key = (str(Path(target).resolve()), rel, ent["sha"])
    if key not in _OLD_CACHE:
        _OLD_CACHE[key] = _old_text(Path(target) / rel, ent["sha"])
    return _OLD_CACHE[key]


_OLD_CACHE: dict[tuple[str, str, str], str | None] = {}


def changed_ranges(target: Path, base: dict) -> dict[str, list[tuple[int, int]]]:
    """원래 있던 소스 중 바뀐 파일 → 지금 파일에서 바뀐 줄 범위 [(시작, 끝)] (1부터). 지운 파일은 빼고 (부르는 쪽이 깨지면 케이스가 잡는다)."""
    return {rel: d[0] for rel, d in _diff(target, base).items()}


def _unpaired(old: list[str], new_l: list[str], j1: int, j2: int) -> set[int]:
    """A replaced block — old lines gave way to new lines. Each old line is paired, in order, with the new line most like it (the
    line it became); the new lines left over were added there. One edited line followed by a new function is one replaced block
    to a diff (no unchanged line between) — without pairing, the new function counted as an existing one."""
    left, pos, paired = len(old), j1, set()
    for o in old:
        left -= 1
        last = j2 - left  # 뒤에 남은 옛 줄마다 새 줄 하나씩은 남겨 둔다
        if pos >= last:
            break
        best = max(range(pos, last), key=lambda j: (difflib.SequenceMatcher(None, o, new_l[j]).ratio(), -j))
        paired.add(best)
        pos = best + 1
    return {j + 1 for j in range(j1, j2) if j not in paired}


def _diff(target: Path, base: dict) -> dict[str, tuple[list[tuple[int, int]], set[int] | None]]:
    out: dict[str, tuple[list[tuple[int, int]], set[int] | None]] = {}
    for rel, ent in base.items():
        p = Path(target) / rel
        try:
            now = p.read_bytes()
        except OSError:
            continue
        if hashlib.sha256(now).hexdigest() == ent["sha"]:
            continue
        new_l = now.decode("utf-8", "replace").splitlines()
        was = old_text(target, rel, ent)
        if was is None:
            out[rel] = ([(1, max(1, len(new_l)))], None)
            continue
        ranges, added = [], set()
        old_l = was.splitlines()
        sm = difflib.SequenceMatcher(None, old_l, new_l, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                continue
            ranges.append((j1 + 1, max(j1 + 1, j2)))  # 지운 줄은 그 자리(다음 줄)를 바뀐 것으로
            if tag == "insert":
                added.update(range(j1 + 1, j2 + 1))
            elif tag == "replace":
                added.update(_unpaired(old_l[i1:i2], new_l, j1, j2))
        if ranges:
            out[rel] = (ranges, added)
    return out


def _old_text(p: Path, sha: str, depth: int = 40) -> str | None:
    """원문을 남기지 않은 파일(크기 한도로 지문만 기록)의 시작 때 원문 — 그 파일이 든 git 저장소의 기록에서 지문(sha256)이 정확히 같은
    버전을 찾는다. 지문으로 맞춰 보므로 짐작이 아니다. 못 찾으면 None (그때만 파일 전체를 바뀐 것으로 본다).
    원문이 없다고 파일 전체를 바뀐 것으로 보던 탓에, 큰 작업 공간에서 필드 몇 줄을 더한 엔티티의 모든 메서드가 '바꾼 기존 함수'가 되고
    그 메서드들을 부르는 기존 코드 15곳이 '확인 안 된 영향'으로 사용자 확인 항목에 올랐다."""
    import subprocess

    def git(*args: str) -> subprocess.CompletedProcess:
        return procjob.run_live(['git', '-c', 'core.fsmonitor=false', '-c', 'core.quotepath=off', *args], cwd=str(p.parent))

    try:
        top = git("rev-parse", "--show-toplevel").stdout.decode("utf-8", "replace").strip()
        if not top:
            return None
        inner = p.resolve().relative_to(Path(top).resolve()).as_posix()
        revs = git("log", "--format=%H", f"-n{depth}", "--", f":(top){inner}").stdout.decode().split()
        for ref in [":" + inner, *[f"{r}:{inner}" for r in revs]]:  # 색인(스테이지)에 둔 것도 본다
            # 작업 폴더에 꺼낼 때와 같은 변환(줄바꿈 등)을 거친 내용과 저장소 그대로의 내용 — 지문은 작업 폴더의 파일로 잰 것이다
            for data in (git("cat-file", "--filters", ref).stdout, git("cat-file", "-p", ref).stdout):
                if data and hashlib.sha256(data).hexdigest() == sha:
                    return data.decode("utf-8", "replace")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def _abs(target: Path, rel: str) -> Path:
    return (Path(target) / rel).resolve()


def _overlaps(start: int, end: int, ranges: list[tuple[int, int]]) -> bool:
    return any(a <= end and start <= b for a, b in ranges)


# ---------------------------------------------------------------- 함수와 호출 관계

def _source_sig(root: Path) -> str:
    """색인할 소스의 지문 (경로·크기·수정 시각) — 같으면 다시 색인하지 않는다."""
    h = hashlib.sha256()
    for f in sorted(source_files(root)):
        try:
            st = f.stat()
        except OSError:
            continue
        h.update(f"{f}|{st.st_size}|{st.st_mtime_ns}\n".encode())
    return h.hexdigest()


def _graph_cbm(settings, index_root: Path, name: str, target: Path | None = None) -> tuple[list[dict], list[dict]] | None:
    from beom_workbench.adapters.cbm import CodebaseMemory
    cbm = CodebaseMemory(settings)
    if not cbm.available:
        return None
    # 검증마다 저장소 전체를 다시 색인하지 않는다 — 소스가 그대로면 지난 색인을 쓴다
    mark = Path(settings.home) / "cache" / "impact" / f"{name}.sig"
    sig = _source_sig(Path(target or index_root)) + "|" + str(index_root)
    try:
        fresh = mark.read_text(encoding="utf-8") != sig
    except OSError:
        fresh = True
    if fresh:
        cbm.index(index_root, name)
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.write_text(sig, encoding="utf-8")
    syms = [s for s in cbm.symbols(name) if s["label"] in ("Function", "Method")]
    for s in syms:
        s["abs"] = str((index_root / s["path"]).resolve())
    by_qn = {s["qualified_name"]: s for s in syms}
    calls = []
    for c in cbm.all_calls(name):
        a, b = by_qn.get(c["caller"]), by_qn.get(c["callee"])
        if a and b:
            calls.append({"caller": a, "callee": b, "line": c.get("call_line")})
    return syms, calls


def _graph_ast(files: list[Path]) -> tuple[list[dict], list[dict]]:
    """엔진이 없을 때 — 파이썬 파일만. 함수 위치는 ast 로 정확히, 호출은 실제로 이어지는 것만 잇는다: 같은 모듈의 이름 호출
    (`f()`), 불러온 이름(`from m import f` 뒤 `f()`), 불러온 모듈의 속성(`import m` 뒤 `m.f()`), 같은 클래스의 `self.f()`.
    예전에는 이름만 같으면 이어서 `get`·`run` 같은 함수를 바꾸면 `dict.get` 을 부르는 곳까지 연관된 곳으로 잡혔다."""
    syms, calls_by = [], []
    for f in files:
        if f.suffix != ".py":
            continue
        try:
            tree = ast.parse(f.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, ValueError, OSError):
            continue
        imported: dict[str, tuple[str, str | None]] = {}  # 이 파일에서 쓰는 이름 → (모듈 끝 이름, 함수 이름 또는 None=모듈)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module is not None:
                for a in node.names:
                    imported[a.asname or a.name] = (node.module.split(".")[-1], a.name)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    imported[a.asname or a.name.split(".")[0]] = (a.name.split(".")[-1], None)
        for cls in [None, *[n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]]:
            body = tree.body if cls is None else cls.body
            for node in body:
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                s = {"qualified_name": f"{f.stem}.{cls.name + '.' if cls else ''}{node.name}", "name": node.name, "abs": str(f),
                     "module": f.stem, "cls": cls.name if cls else None,
                     "start_line": node.lineno, "end_line": getattr(node, "end_lineno", node.lineno)}
                syms.append(s)
                refs = set()
                for c in ast.walk(node):
                    if not isinstance(c, ast.Call):
                        continue
                    fn = c.func
                    if isinstance(fn, ast.Name):
                        refs.add(imported.get(fn.id, (f.stem, fn.id)) if fn.id in imported else (f.stem, fn.id))
                    elif isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
                        base = fn.value.id
                        if base == "self" and cls is not None:
                            refs.add((f.stem, fn.attr, cls.name))
                        elif base in imported and imported[base][1] is None:
                            refs.add((imported[base][0], fn.attr))
                calls_by.append((s, refs))
    index: dict[tuple, list[dict]] = {}
    for s in syms:
        index.setdefault((s["module"], s["name"], s["cls"]) if s["cls"] else (s["module"], s["name"]), []).append(s)
    calls = [{"caller": s, "callee": t, "line": None} for s, refs in calls_by for r in refs for t in index.get(r, []) if t is not s]
    return syms, calls


def analyze(settings, port_id: str, target: Path, base: dict, measured) -> dict | None:
    """바꾼 기존 함수와 그 함수를 부르는 기존 코드(연관된 곳), 그리고 케이스가 거쳤는지.
    measured(절대 경로, 줄) → True(거침)·False(안 거침)·None(잴 수 없음). 원래 소스 기록이 없으면 None (새 프로젝트)."""
    if not base:
        return None
    target = Path(target).resolve()
    diff = _diff(target, base)
    ranges = {rel: d[0] for rel, d in diff.items()}
    added = {rel: d[1] for rel, d in diff.items() if d[1] is not None}
    if not ranges:
        return {"changed": [], "callers": []}
    roots = scan_roots(target)
    index_root = roots[0] if len(roots) == 1 else Path(os.path.commonpath([str(r) for r in roots]))
    engine = "codebase-memory"
    try:
        got = _graph_cbm(settings, index_root, "impact-" + port_id.removeprefix("port_"), target)
    except Exception as e:  # noqa: BLE001 — 엔진이 실패해도 검증은 이어 간다 (분석 못 함으로 알린다)
        got, engine = None, f"codebase-memory 실패: {str(e)[:120]}"
    if got is None:
        files = [_abs(target, r) for r in base]
        got = _graph_ast(files)
        engine = "ast (파이썬만 — 구조 지도 엔진 없음)" if engine == "codebase-memory" else engine + " → ast (파이썬만)"
    syms, calls = got
    changed_abs = {str(_abs(target, rel)): rs for rel, rs in ranges.items()}
    changed = [s for s in syms if s["abs"] in changed_abs and _overlaps(s["start_line"], s["end_line"], changed_abs[s["abs"]])]
    changed_ids = {id(s) for s in changed}
    base_abs = {str(_abs(target, rel)) for rel in base}
    tests = layout.test_files(target)
    callers: dict[int, dict] = {}
    for c in calls:
        a, b = c["caller"], c["callee"]
        if id(b) not in changed_ids or id(a) in changed_ids:
            continue
        if a["abs"] not in base_abs or a["abs"] in tests or "/.beom/" in a["abs"].replace("\\", "/"):
            continue  # 새로 만든 코드·테스트는 연관된 '기존' 코드가 아니다
        ent = callers.setdefault(id(a), {"sym": a, "calls": set()})
        ent["calls"].add(b["name"])
    rows = []
    for ent in callers.values():
        a = ent["sym"]
        rel = os.path.relpath(a["abs"], target).replace("\\", "/")
        rows.append({"caller": a["name"], "target": f"{rel}:{a['start_line']}", "calls": sorted(ent["calls"]),
                     "executed": measured(a["abs"], a["start_line"])})
    rows.sort(key=lambda r: r["target"])
    return {"engine": engine,
            "changed": sorted({f"{os.path.relpath(s['abs'], target).replace(chr(92), '/')}:{s['start_line']} {s['name']}" for s in changed}),
            # 바꾼 함수의 범위 — 인계 때 요구사항(매핑)에 연결되지 않은 '기존' 함수 변경을 가린다. existed: 그 함수의 선언 줄이 새로 끼워
            # 넣은 줄이 아니다 (그대로이거나, 원래 있던 줄을 고쳐 쓴 자리). 이름으로 가리면 새 함수 이름이 원래 파일의 주석·호출에 있을 때
            # 기존 함수가 됐고, '시작 전 줄이 함수 안에 남았나'로 가리면 새 함수의 몸통이 옛 몸통과 같은 줄일 때 diff 가 그 줄을 짝지어
            # 기존 함수가 됐다 (실험 143: 기존 mock.js 에 더한 쿠폰 경로를 '바꾼 기존 함수'로 막았다). 애매하면 기존 쪽 — 밝히라고 할 뿐이다
            "changed_spans": sorted(({"at": f"{(rel := os.path.relpath(s['abs'], target).replace(chr(92), '/'))}:{s['start_line']}",
                                      "end": (end := int(s.get("end_line") or s["start_line"])), "name": s["name"],
                                      "existed": (int(s["start_line"]) not in added[rel]) if rel in added else None}
                                     for s in changed),
                                    key=lambda x: x["at"]),
            "callers": rows}
