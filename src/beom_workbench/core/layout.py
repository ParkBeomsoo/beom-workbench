"""프로젝트 구조 분석 — 폴더 이름으로 짐작하지 않고, 각 생태계가 스스로 쓰는 규칙으로 정한다.

어느 프로젝트가 이 폴더를 소유하나 (그 프로젝트의 자리에서 테스트·설치를 돌린다):
- Node: 가장 가까운 package.json — Node 의 패키지 범위 규칙과 같다. Rust: Cargo.toml · Go: go.mod · Maven: pom.xml ·
  Gradle: build.gradle(.kts)/settings.gradle(.kts) · .NET: *.csproj/*.sln — 각 도구가 위로 찾는 파일.
- 파이썬: pytest 의 rootdir 규칙 (가장 가까운 pytest.ini·pyproject.toml·tox.ini·setup.cfg, 다음 setup.py). 없으면 패키지(__init__.py)
  사슬 맨 위의 바깥 폴더 (import 기준 — api/search 가 api 패키지 안이면 그 위), 그도 없으면 의존성 파일(requirements*.txt·Pipfile).
- 위로 찾는 범위는 이 폴더를 품은 git 저장소의 맨 위까지 (저장소가 아니면 이 폴더만) — 저장소 밖 사용자 폴더의 package.json 을
  잡지 않게. 위쪽에서 찾은 프로젝트는 이 폴더에 그 언어 파일이 있을 때만 — 빈 새 폴더가 저장소 맨 위의 다른 언어 프로젝트에
  묶이지 않게.

테스트 파일은 그 실행기가 찾는 규칙으로: pytest (python_files·testpaths·norecursedirs 설정 포함), node --test (기본 규칙·스크립트에
적은 경로), jest (testMatch 기본·package.json 설정), vitest (include 기본), mocha (기본 test/ · 설정의 spec).
"""
from __future__ import annotations

from beom_workbench.common.relpath import clean as _relclean
import configparser
import fnmatch
import json
import os
import re
import time
from pathlib import Path

from beom_workbench.common import fswalk

SKIP_DIRS = {"node_modules", ".git", ".beom", "dist", "build", "target", ".venv", "venv", "env", "__pycache__", "coverage",
             ".pytest_cache", ".mypy_cache", ".tox", ".next", ".nuxt", "out"}
LANG_EXT = {
    "node": (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx", ".vue", ".svelte"),
    "python": (".py",),
    "rust": (".rs",),
    "go": (".go",),
    "maven": (".java", ".kt"),
    "gradle": (".java", ".kt", ".kts"),
    "dotnet": (".cs", ".fs", ".vb"),
}
MARKERS = {
    "node": ("package.json",),
    "rust": ("Cargo.toml",),
    "go": ("go.mod",),
    "maven": ("pom.xml",),
    "gradle": ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"),
}
PY_ROOT_FILES = ("pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")  # pytest 가 rootdir 를 정할 때 보는 설정 파일
PY_DEP_FILES = ("requirements.txt", "requirements-dev.txt", "requirements-test.txt", "dev-requirements.txt",
                "test-requirements.txt", "Pipfile")
ORDER = ("node", "python", "rust", "go", "maven", "gradle", "dotnet")
_CACHE: dict[str, tuple[float, list]] = {}
_TTL = 3.0  # 한 검증·한 권한 판정 안에서 여러 번 묻는 것만 아낀다 (에이전트가 파일을 만들면 곧 다시 본다)


def repo_top(path: Path) -> Path | None:
    """이 폴더를 품은 git 저장소의 맨 위 (없으면 None)."""
    p = Path(path).resolve()
    return next((q for q in (p, *p.parents) if (q / ".git").exists()), None)


def _upward(target: Path):
    """target 부터 위로 — 저장소 맨 위까지 (저장소가 아니면 target 만)."""
    t = Path(target).resolve()
    top = repo_top(t)
    yield t
    if top is None or top == t:
        return
    for p in t.parents:
        yield p
        if p == top:
            return


def _has_marker(d: Path, kind: str) -> bool:
    if kind == "dotnet":
        return any(d.glob("*.csproj")) or any(d.glob("*.sln")) or any(d.glob("*.fsproj"))
    return any((d / n).is_file() for n in MARKERS.get(kind, ()))


def has_lang_files(target: Path, kind: str, limit: int = 3000) -> bool:
    """이 폴더(아래)에 그 언어의 파일이 있나 — 큰 폴더(node_modules 등)는 건너뛰고, 처음 찾으면 멈춘다."""
    exts = LANG_EXT.get(kind, ())
    seen = 0
    from beom_workbench.common import fswalk
    for dirpath, dirs, files in fswalk.walk(target, frozenset(SKIP_DIRS), hidden=False, limit=limit):
        if any(f.endswith(exts) for f in files):
            return True
        seen += len(files)
        if seen > limit:
            return False
    return False


def owner(target: Path, kind: str) -> Path | None:
    """이 폴더를 소유하는 그 언어의 프로젝트 자리 (모듈 설명의 규칙) — 없으면 None."""
    ups = list(_upward(target))
    if kind == "python":
        for names in (PY_ROOT_FILES, ("setup.py",)):
            hit = next((d for d in ups if any((d / n).is_file() for n in names)), None)
            if hit:
                return hit
        d = ups[0]
        while (d / "__init__.py").is_file() and d.parent in ups:
            d = d.parent
        if d != ups[0]:
            return d  # 패키지 안의 폴더 — import 기준 자리 (그 위에서 'import api.search' 로 불린다)
        return next((d for d in ups if any((d / n).is_file() for n in PY_DEP_FILES)), None)
    return next((d for d in ups if _has_marker(d, kind)), None)


def projects(target: Path) -> list[tuple[str, Path]]:
    """이 폴더가 속한 프로젝트들 [(종류, 자리)] — 여럿일 수 있다 (파이썬 서버 + Node 화면)."""
    t = Path(target).resolve()
    key = str(t)
    hit = _CACHE.get(key)
    if hit and time.monotonic() - hit[0] < _TTL:
        return list(hit[1])
    out = []
    if t.is_dir():
        for kind in ORDER:
            root = owner(t, kind)
            if root is not None and (root == t or has_lang_files(t, kind)):
                out.append((kind, root))
            elif root is None and kind == "python" and (has_lang_files(t, "python") or pytest_files(t)):
                out.append((kind, t))  # 설정 파일 없는 파이썬 폴더 — pytest·실행은 그 자리에서
            elif root is None and kind == "node" and node_test_files(t):
                # package.json 없는 정적 사이트(HTML·JS)의 테스트 — node 내장 테스트(node --test)는 설정 없이 돈다 (실험 125·127·131:
                # 'wb_task 실행 오류'로 Codex 실행의 단위 테스트가 한 번도 돌지 않았다)
                out.append((kind, t))
    _CACHE[key] = (time.monotonic(), out)
    return list(out)


def root_for(target: Path, kind: str) -> Path:
    """그 언어의 프로젝트 자리 — 이 폴더가 그 언어 프로젝트에 속하지 않으면 이 폴더."""
    return next((r for k, r in projects(target) if k == kind), Path(target).resolve())


def forget(target: Path | None = None) -> None:
    """파일을 막 만들거나 지운 뒤 — 다음 질문은 새로 본다."""
    if target is None:
        _CACHE.clear()
    else:
        _CACHE.pop(str(Path(target).resolve()), None)


# ---------------------------------------------------------------- 테스트 파일 — 실행기의 규칙으로

def _walk(root: Path, starts: list[Path], skip_dir, limit: int = 6000):
    seen = 0
    for s in starts:
        if s.is_file():
            yield s
            continue
        from beom_workbench.common import fswalk
        pruned: list[str] = []  # 이 호출이 들어가지 않는 폴더 — 목록은 함께 쓰고(fswalk) 거르기만 호출마다
        for dirpath, dirs, files in fswalk.walk(s, frozenset(SKIP_DIRS)):
            if any(dirpath == p or dirpath.startswith(p + os.sep) for p in pruned):
                continue
            pruned += [os.path.join(dirpath, d) for d in dirs if d not in SKIP_DIRS and skip_dir(Path(dirpath) / d, d)]
            for f in files:
                yield Path(dirpath) / f
            seen += len(files)
            if seen > limit:
                return


def _pytest_config(root: Path) -> dict:
    """pytest 설정 (testpaths·python_files·norecursedirs) — pytest 가 읽는 순서대로 처음 찾은 것."""
    def split(v):
        return [x for x in re.split(r"[\s,]+", v or "") if x] if isinstance(v, str) else list(v or [])
    ini = root / "pytest.ini"
    if ini.is_file():
        cp = configparser.ConfigParser(interpolation=None)
        try:
            cp.read(ini, encoding="utf-8")
        except (configparser.Error, OSError, UnicodeDecodeError):
            return {}
        sec = cp["pytest"] if cp.has_section("pytest") else {}
        return {k: split(sec.get(k)) for k in ("testpaths", "python_files", "norecursedirs") if sec.get(k)}
    pp = root / "pyproject.toml"
    if pp.is_file():
        try:
            import tomllib
            opts = tomllib.loads(pp.read_text(encoding="utf-8")).get("tool", {}).get("pytest", {}).get("ini_options")
        except (ValueError, OSError, ImportError):
            opts = None
        if opts is not None:
            return {k: split(opts.get(k)) for k in ("testpaths", "python_files", "norecursedirs") if opts.get(k)}
    for name, section in (("tox.ini", "pytest"), ("setup.cfg", "tool:pytest")):
        f = root / name
        if f.is_file():
            cp = configparser.ConfigParser(interpolation=None)
            try:
                cp.read(f, encoding="utf-8")
            except (configparser.Error, OSError, UnicodeDecodeError):
                continue
            if cp.has_section(section):
                sec = cp[section]
                return {k: split(sec.get(k)) for k in ("testpaths", "python_files", "norecursedirs") if sec.get(k)}
    return {}


PYTEST_NORECURSE = ("*.egg", ".*", "_darcs", "build", "CVS", "dist", "node_modules", "venv", "{arch}")


def pytest_files(root: Path, limit: int = 6000) -> list[str]:
    """pytest 가 이 자리에서 인자 없이 돌 때 모을 테스트 파일 (상대 경로) — pytest 의 기본 규칙과 이 프로젝트의 설정대로."""
    root = Path(root)
    cfg = _pytest_config(root)
    pats = cfg.get("python_files") or ["test_*.py", "*_test.py"]
    norec = cfg.get("norecursedirs") or list(PYTEST_NORECURSE)
    starts = [root / p for p in cfg.get("testpaths", []) if (root / p).exists()] or [root]

    def skip(path: Path, name: str) -> bool:
        return any(fnmatch.fnmatch(name, p) for p in norec) or (path / "pyvenv.cfg").is_file()  # pytest 는 가상 환경도 건너뛴다
    out = []
    for f in _walk(root, starts, skip, limit):
        if any(fnmatch.fnmatch(f.name, p) for p in pats):
            out.append(f.relative_to(root).as_posix())
    return sorted(out)


def _package(root: Path) -> dict:
    try:
        data = json.loads((Path(root) / "package.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


NPM_PLACEHOLDER = re.compile(r"no test specified", re.I)


def test_script(root: Path) -> str:
    scripts = _package(root).get("scripts")
    s = scripts.get("test") if isinstance(scripts, dict) else ""
    s = s if isinstance(s, str) else ""
    return "" if NPM_PLACEHOLDER.search(s) else s


def node_runner(root: Path) -> str | None:
    """package.json 의 test 스크립트가 쓰는 실행기 (vitest·jest·mocha·node) — 적힌 것이 없으면 None."""
    s = test_script(root)
    for name in ("vitest", "jest", "mocha"):
        if re.search(rf"\b{name}\b", s):
            return name
    if re.search(r"\bnode\b[^&|;]*--test\b", s):
        return "node"
    return None


def _script_paths(root: Path) -> list[str]:
    """'node --test <경로…>' 의 경로들."""
    m = re.search(r"\bnode(?:\.exe)?\b[^&|;]*?--test\b([^&|;]*)", test_script(root))
    return [t.strip("\"'") for t in m.group(1).split() if not t.startswith("-")] if m else []


_JS = r"\.[cm]?[jt]sx?$"
NODE_DEFAULT = re.compile(r"(?:^|/)test/.+\.[cm]?[jt]s$|[.\-_]test\.[cm]?[jt]s$|(?:^|/)test-[^/]*\.[cm]?[jt]s$|(?:^|/)test\.[cm]?[jt]s$")
JEST_DEFAULT = re.compile(r"(?:^|/)__tests__/.+\.[jt]sx?$|(?:^|/)[^/]*[.](?:spec|test)\.[jt]sx?$")
VITEST_DEFAULT = re.compile(r"(?:^|/)[^/]*[.](?:test|spec)\.[cm]?[jt]sx?$")
MOCHA_DEFAULT = re.compile(r"^test/[^/]+\.[cm]?js$")


def _glob_rx(pattern: str) -> re.Pattern:
    """jest testMatch·mocha spec 같은 glob 을 정규식으로 (**·*·?·{a,b} 만)."""
    p = str(pattern).replace("<rootDir>/", "").removeprefix("./")
    out, i = "", 0
    while i < len(p):
        c = p[i]
        if p.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
            continue
        if p.startswith("**", i):
            out, i = out + ".*", i + 2
            continue
        if c == "*":
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        elif c == "{":
            j = p.find("}", i)
            out += "(?:" + "|".join(re.escape(x) for x in p[i + 1:j].split(",")) + ")" if j > i else re.escape(c)
            i = j if j > i else i
        else:
            out += re.escape(c)
        i += 1
    return re.compile("^" + out + "$")


def _node_rules(root: Path) -> list[re.Pattern]:
    runner = node_runner(root)
    pkg = _package(root)
    if runner == "jest":
        cfg = pkg.get("jest") or {}
        jf = Path(root) / "jest.config.json"
        if not cfg and jf.is_file():
            try:
                cfg = json.loads(jf.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                cfg = {}
        if cfg.get("testMatch"):
            return [_glob_rx(x) for x in cfg["testMatch"]]
        if cfg.get("testRegex"):
            rx = cfg["testRegex"]
            try:
                return [re.compile(x) for x in (rx if isinstance(rx, list) else [rx])]
            except (re.error, TypeError):
                return [JEST_DEFAULT]  # JS 정규식 문법이라 읽지 못함 — 기본 규칙으로
        return [JEST_DEFAULT]
    if runner == "vitest":
        return [VITEST_DEFAULT]
    if runner == "mocha":
        spec = (pkg.get("mocha") or {}).get("spec")
        mf = Path(root) / ".mocharc.json"
        if not spec and mf.is_file():
            try:
                spec = json.loads(mf.read_text(encoding="utf-8-sig")).get("spec")
            except (OSError, ValueError):
                spec = None
        return [_glob_rx(x) for x in ([spec] if isinstance(spec, str) else spec)] if spec else [MOCHA_DEFAULT]
    paths = _script_paths(root)
    if paths:
        rules = []
        for x in paths:
            x = x.replace("\\", "/").rstrip("/")
            if any(ch in x for ch in "*?{"):
                rules.append(_glob_rx(x))
            elif (Path(root) / x).is_dir():
                rules.append(re.compile("^" + re.escape(_relclean(x)) + r"/.+\.[cm]?[jt]sx?$"))
            else:
                rules.append(re.compile("^" + re.escape(_relclean(x)) + "$"))
        return rules
    return [NODE_DEFAULT]


def node_test_files(root: Path, limit: int = 6000) -> list[str]:
    """이 Node 프로젝트의 실행기가 모을 테스트 파일 (상대 경로)."""
    root = Path(root)
    rules = _node_rules(root)
    out = []
    for f in _walk(root, [root], lambda p, n: n.startswith("."), limit):
        rel = f.relative_to(root).as_posix()
        if re.search(_JS, rel) and any(r.search(rel) for r in rules):
            out.append(rel)
    return sorted(out)


def test_files(target: Path) -> set[str]:
    """이 폴더가 속한 프로젝트들의 테스트 파일 (절대 경로) — 기존 테스트를 바꿨는지 볼 때."""
    out: set[str] = set()
    for kind, root in projects(target):
        rels = pytest_files(root) if kind == "python" else node_test_files(root) if kind == "node" else []
        out.update(str((root / r).resolve()) for r in rels)
    return out


# ---------------------------------------------------------------- 브라우저에서 도는 코드

_SCRIPT_SRC = re.compile(r"<script\b[^>]*?\bsrc\s*=\s*([\"'])(.*?)\1", re.I | re.S)  # src="{{ url_for('static', …) }}" 도
_IMPORT = re.compile(r"""(?:\bimport\s+(?:[^'";]*?\bfrom\s*)?|\bexport\s+[^'";]*?\bfrom\s*|\bimport\s*\(\s*)["']((?:\.{1,2}|@)/[^"']+)["']""")  # '@/' — Vue·React 프로젝트의 src 별칭


def _resolve_js(base: Path, spec: str, top: Path | None = None) -> Path | None:
    if spec.startswith("@/"):  # 개발 서버 설정의 흔한 별칭 — '@' 는 그 프로젝트의 src 폴더
        if top is None:
            return None
        proj = next((d for d in (base, *base.parents) if (d / "package.json").is_file() and d.is_relative_to(top)), top)
        # 작업 공간을 통째로 볼 때 — 하위 프로젝트 파일의 '@/' 는 그 프로젝트의 src (맨 위 폴더의 src 가 아니다)
        p = (proj / "src" / spec[2:]).resolve()
    else:
        p = (base / spec).resolve()
    for cand in (p, *(p.with_name(p.name + e) for e in (".js", ".mjs", ".ts", ".jsx", ".tsx", ".vue", ".svelte")),
                 *(p / ("index" + e) for e in (".js", ".ts", ".jsx", ".tsx", ".vue"))):
        if cand.is_file():
            return cand
    return None


_INLINE_SCRIPT = re.compile(r"<script\b(?![^>]*\bsrc\s*=)[^>]*>\s*\S", re.I)


def inline_script_pages(target: Path, limit: int = 3000) -> list[Path]:
    """HTML 안에 스크립트를 직접 쓴 페이지 (절대 경로) — 'index.html 한 파일' 처럼. 서버 템플릿(Jinja 등)은 받은 HTML 이 파일과
    달라 측정과 맞춰 볼 수 없지만, 그 판정은 받은 내용의 지문으로 한다 (여기서는 후보만)."""
    t = Path(target).resolve()
    out, seen = [], 0
    for dirpath, dirs, files in fswalk.os_walk(t):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for f in files:
            if f.lower().endswith((".html", ".htm")):
                p = Path(dirpath) / f
                try:
                    if _INLINE_SCRIPT.search(p.read_text(encoding="utf-8", errors="replace")):
                        out.append(p)
                except OSError:
                    continue
        seen += len(files)
        if seen > limit:
            break
    return sorted(out)


_VIEW_EXTS = (".jsx", ".tsx", ".vue", ".svelte")
_USE_CLIENT = re.compile(r"""^\s*(?:/\*.*?\*/\s*|//[^\n]*\n\s*)*["']use client["']""", re.S)


def _server_rendered(f: Path, t: Path) -> bool:
    """서버에서 그리는 화면 파일인가 — 가까운 package.json 이 next 를 쓰고 파일에 'use client' 가 없다 (Next 의 서버 컴포넌트)."""
    import json as _json
    d = f.parent
    while d.is_relative_to(t):
        pj = d / "package.json"
        if pj.is_file():
            try:
                j = _json.loads(pj.read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                return False
            deps = {**(j.get("dependencies") or {}), **(j.get("devDependencies") or {})}
            if "next" not in deps:
                return False
            try:
                return not _USE_CLIENT.match(f.read_text(encoding="utf-8", errors="replace")[:2000])
            except OSError:
                return False
        if d == t:
            break
        d = d.parent
    return False


def bundled_files(target: Path, limit: int = 3000) -> set[str]:
    """브라우저용 화면 코드(.jsx·.tsx·.vue·.svelte — Next 의 서버 컴포넌트는 빼고)와 그것이 import 하는 모듈 — 빌드 도구가 묶어 브라우저에
    보내는 코드다. 실험: 화면이 부르는 order-api.ts 가 node 에서 도는 파일로 보여, 화면 케이스가 거쳤는데도 '케이스가 실행하지 않음'으로
    완료 조건이 남아 실행이 멈췄다 (개발 서버가 소스맵을 주지 않으면 툴킷은 이 코드를 재지 못한다)."""
    t = Path(target).resolve()
    found: set[Path] = set()
    todo: list[Path] = []
    seen = 0
    for dirpath, dirs, files in fswalk.os_walk(t):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for n in files:
            seen += 1
            f = Path(dirpath) / n
            if f.suffix.lower() in _VIEW_EXTS and not _server_rendered(f, t):
                found.add(f)
                todo.append(f)
        if seen > limit:
            break
    while todo:
        f = todo.pop()
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for spec in _IMPORT.findall(text):
            c = _resolve_js(f.parent, spec, t)
            if c and c not in found and c.is_relative_to(t):
                found.add(c)
                todo.append(c)
    return {f.relative_to(t).as_posix() for f in found}


def browser_files(target: Path, limit: int = 3000) -> set[str]:
    """페이지(HTML)가 <script src> 로 불러오는 JS 와 그것이 상대 경로로 import 하는 파일 (대상 폴더 기준 상대 경로) —
    브라우저에서 도는 코드다. 툴킷이 케이스로 띄우는 node·python 프로세스에서는 돌지 않으므로 실행 범위를 거기서 잴 수 없다."""
    t = Path(target).resolve()
    every = []
    seen = 0
    from beom_workbench.common import fswalk
    for dirpath, dirs, files in fswalk.walk(t, frozenset(SKIP_DIRS), hidden=False, limit=limit):  # 한 라운드에 여러 번 불린다 — 목록은 바뀔 때만 다시
        every.extend(Path(dirpath) / f for f in files)
        seen += len(files)
        if seen > limit:
            break
    by_tail: dict[str, list[Path]] = {}
    for f in every:
        rel = f.relative_to(t).as_posix()
        parts = rel.split("/")
        for i in range(len(parts)):
            by_tail.setdefault("/".join(parts[i:]).lower(), []).append(f)
    found: set[Path] = set()
    todo: list[Path] = []
    for html in (f for f in every if f.suffix.lower() in (".html", ".htm", ".jinja", ".j2")):
        try:
            text = html.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for _q, src in _SCRIPT_SRC.findall(text):
            if re.match(r"^(?:[a-z]+:)?//", src, re.I):
                continue
            m = re.search(r"url_for\(\s*['\"]static['\"]\s*,\s*filename\s*=\s*['\"]([^'\"]+)['\"]", src)  # Flask 템플릿
            if m:
                spec = "static/" + m.group(1)
            elif "{{" in src or "{%" in src:
                continue
            else:
                spec = src.split("?")[0].split("#")[0]
            cands = [c for c in ((html.parent / spec.lstrip("/")).resolve(), (t / spec.lstrip("/")).resolve()) if c.is_file()]
            if not cands:
                cands = by_tail.get(spec.lstrip("/").lower(), [])
                cands = cands if len(cands) == 1 else []
            for c in cands:
                if c not in found:
                    found.add(c)
                    todo.append(c)
    while todo:
        f = todo.pop()
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for spec in _IMPORT.findall(text):
            c = _resolve_js(f.parent, spec, t)
            if c and c not in found and c.is_relative_to(t):
                found.add(c)
                todo.append(c)
    return {f.relative_to(t).as_posix() for f in found if f.is_relative_to(t)}
