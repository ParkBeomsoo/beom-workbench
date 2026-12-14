"""의존성 준비 — 에이전트가 쓴 의존성 파일대로 툴킷이 정해진 곳에 설치한다.

에이전트는 package.json·requirements.txt·pyproject.toml 같은 의존성 파일만 쓴다. 설치 방법·위치를 에이전트가 고르면 실행마다
달라지고(전역·.venv·.beom/tmp/deps …), 권한 카드가 여러 번 뜨고, 자체 샌드박스에서 인터넷이 막힌 에이전트(Codex)는 설치를 못 한다.
그래서 툴킷이 같은 자리에 설치한다:
- Node: 프로젝트의 node_modules (Node 가 프로젝트 폴더에서 찾는다) — npm install
- Python: 대상 폴더의 .beom/venv (커밋되지 않는다) — 의존성 + 검증용 pytest·coverage
의존성 파일 내용이 바뀔 때만 다시 설치한다 (.beom/deps/ 에 내용 지문). 설치는 에이전트 샌드박스 밖에서 돌고 권한 규칙을 거친다
(빌드·'격리 없이 실행' 둘 다 허용이면 바로, 아니면 카드 한 번). 내려받은 파일은 npm·pip 의 PC 캐시를 그대로 쓴다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from beom_workbench.common.response import ToolError
from beom_workbench.core import procjob  # long or cold commands: no clock, judged by activity

REQ_FILES = ("requirements.txt", "requirements-dev.txt", "requirements-test.txt", "dev-requirements.txt", "test-requirements.txt")
VERIFY_TOOLS = ("pytest", "coverage")


def venv_dir(root: Path) -> Path:
    return Path(root) / ".beom" / "venv"


def venv_python(root: Path) -> Path:
    v = venv_dir(root)
    return v / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def env_paths(root: Path) -> list[str]:
    """툴킷이 돌리는 명령의 PATH 앞에 붙일 자리 — 준비된 .beom/venv 와 node_modules/.bin (각 언어 프로젝트의 자리에서)."""
    from beom_workbench.core import layout
    root = Path(root)
    out = []
    v = venv_dir(layout.root_for(root, "python")) / ("Scripts" if os.name == "nt" else "bin")
    if v.is_dir():
        out.append(str(v))
    nb = layout.root_for(root, "node") / "node_modules" / ".bin"
    if nb.is_dir():
        out.append(str(nb))
    return out


def _node_needed(root: Path) -> list[str] | None:
    pj = root / "package.json"
    if not pj.is_file():
        return None
    try:
        data = json.loads(pj.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not (data.get("dependencies") or data.get("devDependencies")):
        return None
    return [n for n in ("package.json", "package-lock.json") if (root / n).is_file()]


def _python_reqs(root: Path) -> tuple[list[str], list[str]]:
    """(의존성 파일들, pyproject 에 적힌 패키지들)."""
    files = [n for n in REQ_FILES if (root / n).is_file()]
    pkgs: list[str] = []
    pp = root / "pyproject.toml"
    if pp.is_file():
        import tomllib
        try:
            proj = tomllib.loads(pp.read_text(encoding="utf-8")).get("project") or {}
        except (OSError, ValueError):
            proj = {}
        pkgs += [str(x) for x in proj.get("dependencies") or []]
        for k, v in (proj.get("optional-dependencies") or {}).items():
            if k in ("test", "tests", "dev", "testing"):
                pkgs += [str(x) for x in v or []]
    return files, pkgs


NODE_DEP_KEYS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies", "overrides", "resolutions")


def _node_stamp(root: Path) -> str:
    """package.json 의 의존성 칸만 — 설명·스크립트·버전을 고친 것으로 다시 설치하지 않는다 (설치할 것이 그대로다)."""
    try:
        data = json.loads((root / "package.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        data = {}
    picked = {k: data.get(k) for k in NODE_DEP_KEYS if data.get(k)}
    from beom_workbench.core import toolchains
    got = toolchains.choose("node", root)
    # 실제로 쓰일 Node 의 주 버전 — 바뀌면 다시 설치한다 (네이티브 모듈은 Node 의 ABI 를 탄다: 22 → 24 로 올리면 NODE_MODULE_VERSION 오류)
    picked["_node"] = toolchains._ver(got[1])[0] if got else None
    return hashlib.sha256(json.dumps(picked, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def src_layout(root: Path) -> Path | None:
    """src 구조 파이썬 프로젝트(src/<패키지>/__init__.py 와 pyproject·setup 파일)의 src 폴더 — 없으면 None.
    설치하지 않으면 테스트의 'import 패키지' 가 깨져서, 에이전트가 pytest 경로 설정을 프로젝트에 끼워 넣게 된다."""
    root = Path(root)
    src = root / "src"
    if not src.is_dir() or not any((root / n).is_file() for n in ("pyproject.toml", "setup.cfg", "setup.py")):
        return None
    try:
        return src if any((d / "__init__.py").is_file() for d in src.iterdir() if d.is_dir()) else None
    except OSError:
        return None


def _extra_tools(pkgs: list[str]) -> list[str]:
    """검증용으로 더 깔 것 — 프로젝트가 이미 적은 것(pytest>=8 등)은 빼고 (같은 패키지를 두 번 적지 않게)."""
    import re
    named = {re.split(r"[<>=!~\[; ]", p.strip(), 1)[0].lower() for p in pkgs if p.strip()}
    return [t for t in VERIFY_TOOLS if t not in named]


def _stamp(root: Path, files: list[str], extra: list[str] = ()) -> str:
    h = hashlib.sha256()
    for n in files:
        h.update(n.encode())
        h.update((root / n).read_bytes())
    for x in extra:
        h.update(x.encode())
    return h.hexdigest()


def _stamp_file(root: Path, kind: str) -> Path:
    return Path(root) / ".beom" / "deps" / f"{kind}.sha"


def plan(root: Path) -> list[dict]:
    """설치가 필요한 것 — 의존성 파일이 있고, 지문이 지난번 설치와 다르거나 설치된 자리가 없을 때."""
    root = Path(root)
    out = []
    node = _node_needed(root)
    if node:
        # 지문은 package.json 의 의존성 칸만 — package-lock.json 은 npm 이 설치하면서 새로 쓰거나 고쳐서, 넣으면 매번 다시 설치하게 된다
        sig = _node_stamp(root)
        done = _stamp_file(root, "node")
        nm = root / "node_modules"
        if not nm.is_dir() or not done.is_file() or done.read_text().strip() != sig:
            out.append({"kind": "node", "files": node, "sig": sig, "command": "npm install --no-audit --no-fund"})
    files, pkgs = _python_reqs(root)
    src = src_layout(root)
    if files or pkgs or src:
        sig = _stamp(root, files, pkgs + list(VERIFY_TOOLS) + ([f"src:{src.resolve()}"] if src else []))
        done = _stamp_file(root, "python")
        if not venv_python(root).is_file() or not done.is_file() or done.read_text().strip() != sig:
            what = " ".join([*(f"-r {f}" for f in files), *pkgs, *_extra_tools(pkgs), *(["(src 폴더를 import 경로에)"] if src else [])])
            out.append({"kind": "python", "files": files + (["pyproject.toml"] if pkgs else []), "sig": sig, "pkgs": pkgs,
                        "command": f"pip install {what}  (.beom/venv)"})
    return out


USER_VENVS = (".venv", "venv", "env")


def user_venv(root: Path) -> Path | None:
    """사용자가 프로젝트에 만들어 둔 가상 환경 (.venv·venv·env) — 있으면 그 패키지를 다시 내려받지 않고 빌려 쓴다."""
    for n in USER_VENVS:
        v = Path(root) / n
        py = v / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if (v / "pyvenv.cfg").is_file() and py.is_file():
            return v
    return None


def _site_packages(v: Path) -> Path | None:
    hits = [v / "Lib" / "site-packages"] if os.name == "nt" else sorted(v.glob("lib/python*/site-packages"))
    return next((p for p in hits if p.is_dir()), None)


def _borrow(root: Path, user: Path) -> None:
    """.beom/venv 에서 사용자 가상 환경의 패키지가 보이게 (.pth 한 줄) — 이미 깔린 것은 pip 가 '있음'으로 건너뛰어 다시 내려받지 않고,
    빠진 것(pytest·coverage 등)만 .beom/venv 에 깐다. 사용자 가상 환경은 건드리지 않는다."""
    mine, theirs = _site_packages(venv_dir(root)), _site_packages(user)
    if mine and theirs:
        (mine / "_beom_user_venv.pth").write_text(str(theirs.resolve()) + "\n", encoding="utf-8")


def _src_path(root: Path) -> None:
    """src 구조면 .beom/venv 에서 src 폴더가 import 경로에 오게 (.pth 한 줄) — pip install -e 처럼 빌드하거나 프로젝트에
    egg-info 를 남기지 않는다."""
    src, mine = src_layout(root), _site_packages(venv_dir(root))
    if mine:
        pth = mine / "_beom_project_src.pth"
        if src:
            pth.write_text(str(src.resolve()) + "\n", encoding="utf-8")
        elif pth.is_file():
            pth.unlink()


def _base_python() -> str:
    """가상 환경을 만들 파이썬 — 사용자가 쓰는 python (Windows 스토어 바로가기는 아니다), 없으면 툴킷의 파이썬."""
    p = shutil.which("python") or shutil.which("python3")
    if p and "WindowsApps" not in p:
        return p
    return sys.executable


def _run(argv: list[str], root: Path) -> tuple[int, str]:
    from beom_workbench.core import port, runtime
    # PYTHONUTF8: pip 가 requirements.txt 를 UTF-8 로 읽게 — Windows 기본(cp949)으로 읽다가 한글 주석 한 줄에 설치가 통째로 깨졌다
    from beom_workbench.core import execenv, toolchains
    env = execenv.strip_isolation(runtime.safe_env({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"}))
    env.update(toolchains.env_for(root, env))  # 프로젝트가 정한 Node 버전으로 설치 (그 버전에 맞는 네이티브 모듈)
    try:
        # an install downloading a large tree for many minutes is working — no clock; it ends only when nothing moves at all
        cp = port.run_tree(argv, cwd=str(root), env=env, live=True)
    except subprocess.TimeoutExpired as e:
        from beom_workbench.core import procjob
        return 124, ((e.output or b"") + (e.stderr or b"")).decode("utf-8", "replace")[-2000:] + f"\n({procjob.stalled_text(e)})"
    return cp.returncode, (cp.stdout + cp.stderr).decode("utf-8", "replace")[-3000:]


# 다시 하면 될 실패 — 시간 초과(종료 코드 124)와 네트워크 오류 출력 (설치 도구가 낸 사실). 실험: PC 에 다른 일이 몰려 npm 설치가 두 번
# 15분 제한에 걸렸고, 에이전트는 그 자리에서 사용자에게 물었다 — 다른 일을 먼저 하고 다시 하면 되는 일이었다
_TRANSIENT = re.compile(r"ETIMEDOUT|ECONNRESET|ECONNREFUSED|EAI_AGAIN|ENOTFOUND|ESOCKETTIMEDOUT|socket hang up|network (?:timeout|error)|"
                        r"Read timed out|ConnectTimeout|Connection (?:reset|aborted|refused)|Temporary failure in name resolution|"
                        r"HTTP error 5\d\d|503 Service Unavailable|502 Bad Gateway", re.I)


def transient(code: int, out: str) -> bool:
    return code == 124 or bool(_TRANSIENT.search(out or ""))


def _install(item: dict, root: Path) -> dict:
    if item["kind"] == "node":
        pm = node_manager(root)
        args = pm_command(root) + (["install", "--no-audit", "--no-fund"] if pm == "npm" else ["install"])
        argv = ["cmd", "/d", "/c", *args] if os.name == "nt" else args
        code, out = _run(argv, root)
    else:
        py = venv_python(root)
        user = user_venv(root)
        from beom_workbench.core import toolchains
        spec = (toolchains.required(root).get("python") or {}).get("spec")
        if py.is_file() and spec and not toolchains.satisfies(toolchains._py_version(str(py)) or "0", spec):
            # 요구 버전이 바뀌었거나 예전에 맞지 않는 파이썬으로 만든 것 — 툴킷이 만든 .beom/venv 만 다시 만든다
            shutil.rmtree(venv_dir(root), ignore_errors=True)
            toolchains._PYV.pop(os.path.normcase(str(py)), None)
        if not py.is_file():
            # 사용자 가상 환경이 있으면 그 파이썬으로 만든다 — 같은 버전이라야 그 패키지(컴파일된 확장 포함)를 빌려 쓸 수 있다.
            # 없으면 프로젝트가 요구하는 버전의 파이썬으로 (버전 확인과 같은 것을 본다)
            base = (str(user / ("Scripts/python.exe" if os.name == "nt" else "bin/python")) if user
                    else toolchains.python_for(root) or _base_python())
            code, out = _run([base, "-m", "venv", str(venv_dir(root))], root, 300)
            if code != 0:
                return {"kind": "python", "ok": False, "exit_code": code, "output_tail": out,
                        **({"transient": True} if transient(code, out) else {})}
            if user:
                _borrow(root, user)
        _src_path(root)
        args = [str(py), "-m", "pip", "install", "-q"]
        for f in item["files"]:
            if f != "pyproject.toml":
                args += ["-r", f]
        args += [*item.get("pkgs", []), *_extra_tools(item.get("pkgs", []))]
        code, out = _run(args, root)
    ok = code == 0
    sf = _stamp_file(root, item["kind"])
    sf.parent.mkdir(parents=True, exist_ok=True)
    failed = _failed_file(root, item["kind"])
    res = {"kind": item["kind"], "ok": ok, "exit_code": code,
           **({} if ok else {"output_tail": out, **({"transient": True} if transient(code, out) else {})})}
    if ok:
        sf.write_text(item["sig"], encoding="utf-8")
        failed.unlink(missing_ok=True)
    elif not res.get("transient"):
        # the same inputs will fail the same way — remembered so wb_task / verify / each round do not run the install again
        failed.write_text(json.dumps({"sig": item["sig"], "exit_code": code, "output_tail": out[-3000:]}, ensure_ascii=False),
                          encoding="utf-8")
    return res


def _failed_file(root: Path, kind: str) -> Path:
    return Path(root) / ".beom" / "deps" / f"{kind}.failed.json"


def _failed_before(root: Path, item: dict) -> dict | None:
    """The last non-transient failure of this exact install (same dependency files, same tools), if any."""
    try:
        got = json.loads(_failed_file(root, item["kind"]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return got if got.get("sig") == item["sig"] else None


def _permit(settings, run: dict | None, item: dict) -> None:
    """자동 실행 중이면 권한 규칙대로 — 빌드와 '격리 없이 실행' 둘 다 허용이면 바로, 아니면 카드 한 번 (같은 지문이면 다시 묻지 않는다)."""
    if run is None:
        return
    from beom_workbench.core import inbox
    kd, ku = inbox.decide(run, "build"), inbox.decide(run, "unsandboxed")
    if "refuse" in (kd, ku):
        raise ToolError("denied", "규칙상 의존성 설치가 허용되지 않음 (빌드 또는 격리 없이 실행이 거절)",
                        recovery="사용자에게 권한 설정을 바꿔 달라고 하거나 의존성 없이 만든다")
    key = f"deps:{item['kind']}:{item['sig'][:16]}"
    if kd == "allow" and ku == "allow" or key in (run.get("approved_cmds") or []):
        return
    files = ", ".join(item["files"])
    ans = inbox.ask(settings, run["id"], "permission", {
        "summary": f"의존성 설치 (툴킷이 격리 밖에서): {item['command']} — {files}" + (
            f" · 설치 자리: {item['at']} (대상 폴더가 속한 프로젝트)" if item.get("at") else ""),
        "tool": "mcp:deps", "input": {"command": item["command"]}, "permission_kind": "unsandboxed"})
    if not ans.get("allow"):
        raise ToolError("denied", "사용자가 의존성 설치를 거절함", recovery="의존성 없이 만들거나 wb_person_ask 로 이유와 함께 묻는다")
    if ans.get("always"):
        inbox.allow_always(settings, run["id"], "unsandboxed")
    inbox.update_run(settings, run["id"], lambda r: r.update(approved_cmds=list(dict.fromkeys((r.get("approved_cmds") or []) + [key]))))


def pm_command(root: Path) -> list[str]:
    """프로젝트의 패키지 관리자를 부르는 말 — 깔려 있으면 그대로, 없으면 Node 에 딸린 corepack 으로, 그것도 없으면 npx 로
    packageManager 에 적힌 버전을 받아서 (npm 으로 대신 설치하면 잠금 파일이 둘이 되고 워크스페이스 문법을 못 읽는다)."""
    pm = node_manager(root)
    if pm == "npm":
        return ["npm"]
    from beom_workbench.core import toolchains
    path = toolchains.env_for(root, dict(os.environ)).get("PATH") or os.environ.get("PATH", "")
    node = shutil.which("node", path=path)
    here = str(Path(node).parent) if node else ""
    # 실제로 쓰일 Node(PATH 맨 앞)에 딸린 corepack 으로 — 다른 Node 옆의 corepack·pnpm 은 그 Node 로 돌아서, 프로젝트가 정한
    # Node 와 어긋났다 (pnpm 이 'current node v24' 로 돎). Node 25+ 에는 corepack 이 없다 — 그때는 그 Node 의 npx 로 정한 버전을
    if here and shutil.which("corepack", path=here):
        return ["corepack", pm]
    ver = _pm_version(root, pm)
    have = shutil.which(pm, path=path)
    # 깔린 것이 정한 버전과 주 버전이 같으면 그대로 (내려받지 않는다) — 다르면 정한 버전을 (yarn 1 이 yarn@4 프로젝트를 못 읽었다)
    if have and (not ver or (_installed_major(have) or -1) == int(re.match(r"\d+", ver).group() if re.match(r"\d+", ver) else -2)):
        return [pm]
    return ["npx", "-y", f"{pm}@{ver}" if ver else pm]


_PMV: dict[str, int | None] = {}


def _installed_major(exe: str) -> int | None:
    if exe not in _PMV:
        try:
            out = procjob.run_live(['cmd', '/d', '/c', exe, '--version'] if os.name == 'nt' else [exe, '--version']).stdout.decode("utf-8", "replace")
            m = re.search(r"(\d+)\.\d+", out)
            _PMV[exe] = int(m.group(1)) if m else None
        except (OSError, subprocess.SubprocessError):
            _PMV[exe] = None
    return _PMV[exe]


def _pm_version(root: Path, pm: str) -> str | None:
    for d in [root, *root.parents][:6]:
        try:
            v = json.loads((d / "package.json").read_text(encoding="utf-8-sig")).get("packageManager", "")
        except (OSError, ValueError, AttributeError):
            continue
        if str(v).startswith(pm + "@"):
            return str(v).split("@", 1)[1].split("+")[0]
    return None


def node_manager(root: Path) -> str:
    """프로젝트가 쓰는 패키지 관리자 — package.json 의 packageManager, 없으면 잠금 파일 (워크스페이스 맨 위까지)."""
    for d in [root, *root.parents][:6]:
        pj = d / "package.json"
        try:
            pmf = json.loads(pj.read_text(encoding="utf-8-sig")).get("packageManager", "") if pj.is_file() else ""
        except (OSError, ValueError, AttributeError):
            pmf = ""
        for pm in ("pnpm", "yarn", "bun", "npm"):
            if str(pmf).startswith(pm + "@"):
                return pm
        if (d / "pnpm-lock.yaml").is_file() or (d / "pnpm-workspace.yaml").is_file():
            return "pnpm"
        if (d / "yarn.lock").is_file():
            return "yarn"
        if (d / "bun.lock").is_file() or (d / "bun.lockb").is_file():
            return "bun"
        if (d / "package-lock.json").is_file() or (d / ".git").exists():
            return "npm"
    return "npm"


def _npm_lockfile(at: Path) -> Path:
    """패키지 관리자가 잠금 파일을 쓰는 자리 — 워크스페이스의 한 패키지에서 설치해도 맨 위에 쓴다 (npm·yarn·bun 의 workspaces,
    pnpm 의 pnpm-workspace.yaml). 이름은 패키지 관리자대로 (pnpm-lock.yaml·yarn.lock·bun.lock) — package-lock.json 만 보아
    pnpm·yarn 프로젝트의 바뀐 잠금 파일을 커밋에 넣지 못했다."""
    import fnmatch
    import json as _json
    from beom_workbench.core import layout
    pm = node_manager(at)
    name = {"pnpm": "pnpm-lock.yaml", "yarn": "yarn.lock", "bun": "bun.lock"}.get(pm, "package-lock.json")
    if pm == "bun" and not (at / "bun.lock").is_file() and (at / "bun.lockb").is_file():
        name = "bun.lockb"
    top = layout.repo_top(at)
    for d in [at, *at.parents]:
        if top and not d.is_relative_to(top):
            break
        if d == at:
            continue
        globs: list = []
        pw = d / "pnpm-workspace.yaml"
        if pw.is_file():
            globs = re.findall(r"^\s*-\s*['\"]?([^'\"#\n]+?)['\"]?\s*$", pw.read_text(encoding="utf-8", errors="replace"), re.M)
        pj = d / "package.json"
        if not globs and pj.is_file():
            try:
                ws = _json.loads(pj.read_text(encoding="utf-8")).get("workspaces")
            except (OSError, ValueError, AttributeError):
                ws = None
            globs = ws.get("packages", []) if isinstance(ws, dict) else ws or []
        rel = at.resolve().relative_to(d.resolve()).as_posix()
        if any(fnmatch.fnmatch(rel, str(g).strip().rstrip("/")) for g in globs if not str(g).startswith("!")):
            return d / name
    return at / name


PROJECT_MARKERS = ("package.json", "requirements.txt", "pyproject.toml")


def sub_projects(root: Path, run: dict | None, paths: list | None = None) -> list[Path]:
    """대상 폴더 안의 하위 프로젝트 중 이번 작업이 닿는 곳 — 대상 폴더가 프로젝트 여럿을 담은 저장소일 때 (관리자·고객 화면·API).
    계획 단계의 파일이 든 프로젝트, 그리고 에이전트가 paths 로 준 폴더. 실험: 맨 위에만 설치해 하위 화면 프로젝트의 화면 확인이 막혔다."""
    root = Path(root).resolve()
    if any((root / m).is_file() for m in PROJECT_MARKERS):
        return []
    files = [str(f) for st in ((run or {}).get("plan") or {}).get("steps") or [] for f in st.get("files") or []]
    out: list[Path] = []
    for f in [*files, *(paths or [])]:
        cur = (root / str(f)).resolve() if not Path(str(f)).is_absolute() else Path(str(f)).resolve()
        if not cur.is_relative_to(root):
            continue
        cur = cur if cur.is_dir() else cur.parent
        while cur != root and cur.is_relative_to(root):
            if any((cur / m).is_file() for m in PROJECT_MARKERS):
                out.append(cur)
                break
            cur = cur.parent
    return list(dict.fromkeys(out))


def ensure(settings, run: dict | None, root: Path, paths: list | None = None, retry_failed: bool = False) -> dict:
    """필요한 설치를 하고 결과를 돌려준다. 설치할 것이 없으면 바로 끝난다. root 는 대상 폴더 — 설치는 각 언어 프로젝트의 자리에서
    (저장소의 하위 폴더가 대상이고 package.json·requirements 가 저장소 쪽에 있으면 거기, 대상 폴더가 프로젝트 여럿을 담은 저장소면
    이번 작업이 닿는 하위 프로젝트에서). 예전에는 대상 폴더만 보아 설치를 건너뛰었다."""
    from beom_workbench.core import layout
    root = Path(root)
    done = []
    where = {"node": layout.root_for(root, "node"), "python": layout.root_for(root, "python")}
    subs = sub_projects(root, run, paths)
    for at in dict.fromkeys([*where.values(), *subs]):
        for item in plan(at):
            if at not in subs and where.get(item["kind"]) != at:
                continue  # 이 자리는 다른 언어의 프로젝트 자리 — 그 언어는 제 자리에서
            if at.resolve() != root.resolve():
                item["at"] = str(at)  # 대상 폴더 밖(위 프로젝트)에 설치한다 — 사람이 보고 허락하게 카드에 적는다
            try:
                _permit(settings, run, item)
            except ToolError:
                if run is not None:  # 거절도 기록한다 — 다음 라운드 전 재시도가 같은 카드를 매번 다시 띄우지 않게
                    from beom_workbench.core import inbox
                    inbox.log(settings, run["id"], "deps", dep=item["kind"], ok=False, files=item["files"], place=str(at), refused=True)
                raise
            prev = None if retry_failed else _failed_before(at, item)
            if prev is not None:  # same inputs failed before (not a network blip) — report it instead of installing again
                done.append({"kind": item["kind"], "ok": False, "exit_code": prev.get("exit_code"), "output_tail": prev.get("output_tail"),
                             "skipped": "같은 의존성 파일로 전에 설치가 실패해 다시 돌리지 않았다 — 의존성 파일을 고치면 다시 설치하고, "
                                        "그 밖의 원인(도구·권한)을 고쳤으면 wb_deps 로 다시 시도한다"})
                continue
            lock = _npm_lockfile(at) if item["kind"] == "node" else None
            lock_before = lock.stat().st_mtime if lock is not None and lock.is_file() else None
            r = _install(item, at)
            done.append(r)
            if run is not None:
                from beom_workbench.core import inbox
                inbox.log(settings, run["id"], "deps", dep=item["kind"], ok=r["ok"], files=item["files"], place=str(at),
                          **({"transient": True} if r.get("transient") else {}),
                          # what the failure said, digits folded — the same network error twice means it is still down
                          **({"fail_sig": re.sub(r"[0-9]+", "#", str(r.get("output_tail") or "").strip()[-300:])}  # cut: a signature, not data
                             if not r["ok"] else {}))
                # 대상 폴더 밖(모노레포 맨 위)에 설치하며 npm 이 만들거나 고친 잠금 파일 — 라운드 커밋은 대상 폴더만 담아서
                # 끝난 뒤 저장소에 커밋 안 된 package-lock.json 이 남았다. 대상 밖에서 고친 파일처럼 함께 커밋되게 적어 둔다.
                if (r["ok"] and lock is not None and not lock.resolve().is_relative_to(root.resolve()) and lock.is_file()
                        and lock.stat().st_mtime != lock_before):
                    inbox.update_run(settings, run["id"], lambda x: x.update(
                        outside_edits=list(dict.fromkeys((x.get("outside_edits") or []) + [str(lock)]))[-200:]))
    layout.forget(root)
    return {"installed": done, **status(root)}


JUNK_DIRS = {"__pycache__", ".pytest_cache"}
_SKIP = {".git", ".beom", "node_modules", ".venv", "venv"}


def junk(root: Path) -> set[str]:
    """테스트·실행이 남기는 찌꺼기 — __pycache__·.pytest_cache 폴더와 .coverage 기록 (상대 경로)."""
    root = Path(root)
    out: set[str] = set()
    if not root.is_dir():
        return out
    from beom_workbench.common import fswalk
    for dirpath, dirs, files in fswalk.walk(root, frozenset(JUNK_DIRS) | frozenset(_SKIP)):  # 라운드 앞뒤 — 목록은 바뀔 때만 다시
        rel = Path(dirpath).relative_to(root)
        out.update((rel / d).as_posix() for d in dirs if d in JUNK_DIRS)
        out.update((rel / f).as_posix() for f in files if f == ".coverage" or f.startswith(".coverage."))
        if len(out) > 5000:
            break
    return out


def clean_junk(root: Path, before: set[str] | None) -> list[str]:
    """이번 라운드에 새로 생긴 찌꺼기만 지운다 — 라운드 시작에 있던 것(사용자 것일 수 있다)은 그대로. 에이전트가 지우는 명령을 돌리지 않게."""
    if before is None:
        return []
    root = Path(root)
    gone = []
    for rel in sorted(junk(root) - before):
        p = root / rel
        try:
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
            gone.append(rel)
        except OSError:
            pass
    return gone


def status(root: Path) -> dict:
    from beom_workbench.core import layout
    root = Path(root)
    pyroot, noderoot = layout.root_for(root, "python"), layout.root_for(root, "node")
    py = venv_python(pyroot)
    out: dict = {}
    if (noderoot / "node_modules").is_dir():
        out["node"] = {"node_modules": os.path.relpath(noderoot / "node_modules", root).replace("\\", "/")}
    if py.is_file():
        out["python"] = {"python": os.path.relpath(py, root).replace("\\", "/"),
                         "note": "의존성과 pytest·coverage 가 여기 들어 있다 — 테스트는 wb_task(task=\"test\"), 명령에는 경로 없이 "
                                 "python 이라고 쓴다 (이 python 이 PATH 앞에 있다)"}
        if src_layout(pyroot):
            out["python"]["src"] = ("src 폴더가 이 python 의 import 경로에 있다 — pytest pythonpath 설정·sys.path 조작·"
                                    "conftest 를 프로젝트에 넣지 않아도 된다")
    return out


def _pending(settings, run: dict, max_tries: int | None = None, since: float = 0.0, stop_on_same: bool = False) -> list[dict]:
    """다시 하면 될 설치 실패가 아직 풀리지 않은 자리 — 언어·설치 자리(하위 프로젝트)마다 마지막 설치 기록이 일시적 실패다 (사실).
    stop_on_same: 잇단 두 실패가 같은 말(같은 네트워크 오류)이면 뺀다 — 아직 끊겨 있다는 사실이라 라운드마다 다시 기다리지 않고 인계의
    '다시 시도'로 넘긴다 (횟수가 아니라 실패가 바뀌었는지로). max_tries: 예전 방식(잇단 실패 수) — 쓰는 곳이 없으면 None.
    since 앞의 기록은 지난 요청 주기의 것이다. 사람이 거절한 설치(refused)는 다시 하지 않는다."""
    from datetime import datetime as _dt
    from beom_workbench.core import inbox
    last: dict[tuple, dict] = {}
    tries: dict[tuple, int] = {}
    prev_sig: dict[tuple, str | None] = {}
    repeated: dict[tuple, bool] = {}
    for e in inbox.events(settings, run["id"])[0]:
        if e.get("kind") != "deps" or not e.get("dep"):
            continue
        try:
            if since and _dt.fromisoformat(str(e.get("at"))).timestamp() < since:
                continue
        except ValueError:
            pass
        k = (e["dep"], str(e.get("place") or ""))
        last[k] = e
        tries[k] = tries.get(k, 0) + 1 if not e.get("ok") and e.get("transient") else 0
        sig = e.get("fail_sig") if not e.get("ok") and e.get("transient") else None
        repeated[k] = bool(sig) and prev_sig.get(k) == sig
        prev_sig[k] = sig
    return [{"kind": k[0], "at": k[1]} for k, e in sorted(last.items())
            if not e.get("ok") and e.get("transient") and not e.get("refused") and (max_tries is None or tries.get(k, 0) < max_tries)
            and not (stop_on_same and repeated.get(k))]


def pending_retry(settings, run: dict, max_tries: int | None = None, since: float = 0.0, stop_on_same: bool = False) -> list[str]:
    """다시 시도할 설치 — 사람이 읽는 이름 (언어, 하위 프로젝트면 그 폴더 이름과 함께)."""
    return [p["kind"] + (f" ({Path(p['at']).name})" if p["at"] else "") for p in _pending(settings, run, max_tries, since, stop_on_same)]


def retry_paths(settings, run: dict, root: Path, max_tries: int | None = None, stop_on_same: bool = False) -> list[str]:
    """다시 시도할 설치의 하위 프로젝트 폴더 (대상 폴더 기준) — ensure(paths=…) 로 그 자리에서 다시 설치한다."""
    out = []
    for p in _pending(settings, run, max_tries, stop_on_same=stop_on_same):
        if p["at"]:
            try:
                rel = Path(p["at"]).resolve().relative_to(Path(root).resolve()).as_posix()
            except ValueError:
                continue
            if rel != ".":
                out.append(rel)
    return out
