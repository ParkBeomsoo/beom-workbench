"""에이전트 연결부 — Claude Code · Codex · Gemini CLI 를 같은 모양으로 다룬다.

각 연결부가 하는 일: 설치·로그인 확인, 한 라운드 실행 명령 만들기(이어서 실행 포함), 출력 이벤트를 공통 형식으로 바꾸기.
공통 이벤트: {"kind": "init"|"text"|"tool"|"result"|"error", ...}

권한 처리 — 에이전트 자신의 권한 요청을 툴킷이 받아 한 가지 판단(modules.run.approve_action)으로 답한다. 연결부마다 무엇이
되는지는 grants() 에 적고 테스트가 실제 명령과 맞춰 본다 (새 에이전트가 조용히 덜 받지 않게):
- Claude Code: --permission-prompt-tool 로 작업마다. macOS·Linux 는 Claude 자체 샌드박스 안에서 돌고, 막힌 명령은 '격리 없이'
  다시 요청하면 그 요청도 같은 판단으로 온다.
- Codex: app-server 로 — Codex 자체 샌드박스 안에서 돌고, 넘어서야 할 때(격리 밖 실행·폴더 쓰기·네트워크) Codex 가 요청한다.
  app-server 가 없는 옛 Codex 는 exec (묻지 못함 — 막힌 것은 실패).
- Gemini CLI: 헤드리스에서 물어볼 작업은 거절된다 — 샌드박스 + 허용 목록. (실험적)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from beom_workbench.common import jsonlines

MCP_NAME = "beom-workbench"
_EFFORT_KO = {"minimal": "최소", "low": "낮음", "medium": "보통", "high": "높음", "xhigh": "매우 높음", "max": "최대", "ultra": "울트라"}
MCP_STARTUP_SEC = 60
MCP_TOOL_SEC = 24 * 3600  # wb_person_ask·wb_action_approve 는 사람이 답할 때까지 기다린다


def _mcp_server(settings, run: dict) -> dict:
    # 사용자가 정한 툴킷 설정(BEOM_WORKBENCH_* — 엔진 경로·격리 기록 위치·시간 제한 등)을 도구 서버에 그대로 넘긴다.
    # Codex 는 도구 서버를 여기 적은 환경 변수로만 띄워서, 넘기지 않으면 설정이 무시된다 (예: 격리 기록이 기본 위치로 감)
    # 실행 id·역할(스튜디오 디자이너 등)은 띄우는 쪽이 정한다 — 부모 프로세스의 값을 물려주지 않는다
    env = {k: v for k, v in os.environ.items() if k.startswith("BEOM_WORKBENCH_") and k not in ("BEOM_WORKBENCH_RUN", "BEOM_WORKBENCH_ROLE")}
    env.update({"BEOM_WORKBENCH_RUN": run["id"], "BEOM_WORKBENCH_HOME": str(settings.home)})
    return {"command": sys.executable, "args": ["-m", "beom_workbench.main"], "env": env}


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _tail_value(files: list[Path], pick, tail: int = 256_000):
    """JSONL 파일 끝부분에서 pick(event) 가 돌려주는 마지막 값 — 큰 대화 기록도 끝만 읽는다."""
    for f in files:
        try:
            with open(f, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - tail))
                lines = jsonlines.split(fh.read().decode("utf-8", "replace"))
        except OSError:
            continue
        for line in reversed(lines):
            try:
                v = pick(json.loads(line))
            except (ValueError, AttributeError):
                continue
            if v:
                return v
    return None


def _newest_codex_sessions(root: Path, n: int = 3) -> list[Path]:
    """sessions/YYYY/MM/DD/*.jsonl — 가장 최근 날짜 폴더부터 몇 개만 (전체를 훑지 않는다)."""
    out: list[Path] = []
    try:
        for y in sorted(root.iterdir(), reverse=True):
            for m in sorted(y.iterdir(), reverse=True):
                for d in sorted(m.iterdir(), reverse=True):
                    out += sorted(d.glob("*.jsonl"), key=_mtime, reverse=True)
                    if len(out) >= n:
                        return out[:n]
    except OSError:
        pass
    return out[:n]


_FAMILY_KO = {"opus": "복잡한 작업·일상 작업", "fable": "가장 강함 — 사용량이 훨씬 빨리 줄어듦", "sonnet": "간단한 작업에 효율적",
              "haiku": "가장 빠름"}
_EFFORT_DESC = {"low": "빠르게", "medium": "일상 작업", "high": "복잡한 작업", "xhigh": "더 깊게", "max": "가장 어려운 문제"}


def _claude_catalog() -> list[dict]:
    """Claude Code 가 계정 기준으로 받아 둔 모델 목록 (~/.claude/cache/model-catalog/*.json) — 쓸 수 있는 모델·이름·설명·
    생각 깊이 단계·기본 깊이. 로그인 정보는 읽지 않는다. CLI 화면(cc)의 가장 최근 목록을 먼저, 없으면 다른 화면의 목록."""
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "cache" / "model-catalog"
    try:
        files = [f for f in home.glob("*.json") if not f.name.startswith("published")]
    except OSError:
        return []
    files.sort(key=lambda f: (f.stem.endswith("-cc"), _mtime(f)), reverse=True)
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            models = ((data.get("catalog") or {}).get("config") or {}).get("models") or []
        except (OSError, ValueError, AttributeError):
            continue
        out = []
        for m in models:
            if not isinstance(m, dict) or not str(m.get("id", "")).startswith("claude-"):
                continue
            rt = m.get("runtime") or {}
            opts = ((m.get("thinking") or {}).get("effort_options") or [])
            levels = [x.get("id") for x in opts if isinstance(x, dict) and x.get("id")] or rt.get("effort_levels") or []
            fam = rt.get("family") or (m.get("short_name") or "").lower()
            out.append({"id": m["id"], "label": m.get("name") or m["id"], "short": m.get("short_name") or "", "main": m.get("section") == "main",
                        "note": _FAMILY_KO.get(fam) or m.get("description") or "", "family": fam,
                        "default_effort": rt.get("default_effort"),
                        "levels": [{"id": x, "label": _EFFORT_KO.get(x, x), "desc": _EFFORT_DESC.get(x, "")} for x in levels]})
        if out:
            # 최신 모델이 먼저, 이전 모델은 '이전 모델 더 보기'로 접어 둔다 (Claude Code 의 모델 고르기와 같은 구성)
            for m in out:
                if not m["main"] and any(x["main"] for x in out):
                    m["older"] = True
            return sorted(out, key=lambda m: not m["main"])
    return []


# 저장소 분석용 도구가 든 모듈 — 원본·넣을 저장소가 있을 때(오픈소스 모드, 분석 붙은 요청사항·기획)만 쓴다
ANALYSIS_MODULES = ("customize", "engines", "findings", "inventory", "loop", "report", "runtime", "session")


def analysis_tools() -> list[str]:
    """그 모듈들의 MCP 도구 이름 — 모듈 소스에서 읽는다 (도구를 더하면 저절로 따라온다)."""
    import re

    base = Path(__file__).resolve().parent.parent / "modules"
    names: list[str] = []
    for m in ANALYSIS_MODULES:
        try:
            src = (base / f"{m}.py").read_text(encoding="utf-8")
        except OSError:
            continue
        names += re.findall(r"@mcp\.tool[^\n]*\n(?:@[^\n]*\n)*(?:async\s+)?def\s+(wb_\w+)", src)
    return names


def needs_analysis(run: dict) -> bool:
    return run.get("mode") == "reference" or bool(run.get("context_project"))


def opus_model(model: str | None = None) -> str:
    """Retain a pinned Opus release, otherwise select the Claude Code Opus alias."""
    name = (model or "").strip().lower()
    return name if re.fullmatch(r"(?:claude-)?opus(?:-\d+)*(?:\[1m\])?", name) else "opus"


def helper_run(run: dict, *, requested: str = "", craft: bool = False) -> dict:
    """Explicit models for child CLI calls. Never inherit a costly or unknown account default.
    craft: this helper makes or repairs the thing the person receives (the designer drawing a screen) — it keeps the person's effort
    up to high. Every other helper (research, boards, structure, review, judging) stays at medium."""
    agent = run.get("agent") or "claude"
    model = (requested or run.get("model") or "").strip().lower()
    if agent == "claude":
        # Keep Opus throughout research, design and review. Never downgrade on a limit.
        model = opus_model(model)
    elif agent == "codex":
        if not re.fullmatch(r"gpt-\d+(?:\.\d+)?-(?:luna|mini)", model):
            model = "gpt-5.6-luna"
    else:
        return run
    effort = run.get("effort")
    # Helpers stay at medium. Measured on two briefs, blind beside real sites: high for every helper placed 2.0 against 2.5 on one and
    # tied at 1.0 on the other, where it also made 77 pictures against 22, ran about four times as long and was called machine-made
    # 3 times of 4 against 0 - no consistent gain for a third more cost. The one place the pages differed was the screen itself.
    top = ("low", "medium", "high") if craft else ("low", "medium")
    return {**run, "model": model, "_helper": True, "effort": effort if effort in top else top[-1]}


def _claude_alias(model: str) -> str:
    """claude-opus-5-5 → opus (Claude Code 가 받는 별칭). 별칭이 없는 모델은 그대로."""
    m = model.lower()
    for a in ("fable", "opus", "sonnet", "haiku"):
        if a in m:
            return a
    return model


def _version_key(p: Path) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", p.parent.name)[:3]) or (0,)


def _node_global_bins(name: str) -> list[Path]:
    """npm 전역 설치 위치 후보 — PATH 의 Node 가 바뀌어도(nvm use 등) 다른 버전에 깔린 CLI 를 찾는다. 새 버전 먼저.
    Windows: %APPDATA%\\npm, nvm-windows(NVM_HOME\\v*), fnm, volta. 그 밖: ~/.npm-global, nvm(~/.nvm/versions/node/*/bin), volta, Homebrew."""
    home, out = Path.home(), []
    if sys.platform == "win32":
        exe = [f"{name}.cmd", f"{name}.exe"]
        appdata, local = Path(os.environ.get("APPDATA", "")), Path(os.environ.get("LOCALAPPDATA", ""))
        dirs = [appdata / "npm", home / ".volta" / "bin", local / "Volta" / "bin"]
        nvm = Path(os.environ.get("NVM_HOME") or appdata / "nvm")
        dirs += sorted((d for d in nvm.glob("v*") if d.is_dir()), key=lambda d: _version_key(d / "x"), reverse=True)
        dirs += sorted((d for d in (appdata / "fnm" / "node-versions").glob("*/installation")), key=lambda d: _version_key(d), reverse=True)
    else:
        exe = [name]
        dirs = [home / ".npm-global" / "bin", home / ".volta" / "bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
        dirs += sorted((home / ".nvm" / "versions" / "node").glob("*/bin"), key=_version_key, reverse=True)
    for d in dirs:
        out += [d / e for e in exe]
    return out


# 공식 단독 설치 명령 — Node·npm 없이 설치된다 (각 회사 문서의 첫 번째 설치 방법)
INSTALL = {
    "claude": {"win32": "irm https://claude.ai/install.ps1 | iex", "other": "curl -fsSL https://claude.ai/install.sh | bash"},
    "codex": {"win32": "irm https://chatgpt.com/codex/install.ps1 | iex", "other": "curl -fsSL https://chatgpt.com/codex/install.sh | sh"},
}


def install_command(agent_id: str) -> str | None:
    table = INSTALL.get(agent_id) or ({"win32": AGY_INSTALL["win32"], "other": AGY_INSTALL["other"]} if agent_id == "gemini" else None)
    return table["win32" if sys.platform == "win32" else "other"] if table else None


_PATH_AT = {"t": 0.0}


def refresh_path(max_age: float = 30) -> None:
    """PATH 를 저장된 설정에서 다시 읽어 합친다 — 앱을 켠 뒤에 설치했거나 nvm use 로 Node 를 바꿔도 다시 켜지 않고 찾게.
    Windows: 사용자·시스템 환경 변수(레지스트리) — 새 폴더만 뒤에 붙인다. macOS·Linux: 로그인 셸의 PATH 를 앞에 둔다."""
    import time
    if time.monotonic() - _PATH_AT["t"] < max_age:
        return
    _PATH_AT["t"] = time.monotonic()
    fresh: list[str] = []
    if sys.platform == "win32":
        try:
            import winreg
            for hive, key in ((winreg.HKEY_CURRENT_USER, "Environment"),
                              (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
                try:
                    with winreg.OpenKey(hive, key) as k:
                        val, _ = winreg.QueryValueEx(k, "Path")
                except OSError:
                    continue
                fresh += [os.path.expandvars(x) for x in str(val).split(";") if x.strip()]
        except ImportError:
            return
    else:
        import threading
        if max_age > 0 and threading.current_thread() is threading.main_thread():  # max_age=0 은 '지금 바로' (설치 직후 확인)
            # 로그인 셸을 띄우면 nvm·oh-my-zsh 에서 1~3초 걸린다 — 화면 스레드에서 기다리면 창이 멈췄다. 뒤에서 읽고 다음 찾기부터 쓴다
            threading.Thread(target=refresh_path, args=(-1,), daemon=True, name="path-refresh").start()
            return
        shell = os.environ.get("SHELL") or ("/bin/zsh" if sys.platform == "darwin" else "/bin/bash")
        try:
            # no clock (this runs off the UI thread): a heavy profile (nvm, conda) can take longer than any fixed wait, and a
            # cut read left tools on the login PATH looking "not installed" — ended only when the shell does nothing at all
            from beom_workbench.core import procjob
            out = procjob.run_live([shell, "-ilc", 'printf "__OSS_PATH__%s" "$PATH"']).stdout.decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError):
            return
        if "__OSS_PATH__" in out:
            fresh = [x for x in out.rsplit("__OSS_PATH__", 1)[-1].strip().split(os.pathsep) if x]
    try:
        from beom_workbench.core import prereqs
        fresh += prereqs.managed_bins()  # 툴킷이 받아 둔 Maven·Gradle
    except Exception:  # noqa: BLE001
        pass
    have = os.environ.get("PATH", "").split(os.pathsep)
    if sys.platform == "win32":
        # 레지스트리 값(사용자 → 시스템)은 실제 순서가 아니다 — 지금 순서는 그대로 두고 새로 생긴 폴더만 뒤에 붙인다.
        # 앞에 끼우면 같은 이름의 명령이 다른 것으로 바뀐다 (예: bash 가 Git Bash 대신 WSL 실행기로, python 이 스토어 안내 파일로)
        seen = {os.path.normcase(os.path.normpath(x)) for x in have if x}
        merged = have + [x for x in dict.fromkeys(fresh) if os.path.normcase(os.path.normpath(x)) not in seen]
    else:  # 로그인 셸의 PATH 가 사용자가 정한 순서 그대로 — 앞에 둔다 (nvm use 로 바꾼 Node 가 이기게)
        merged = list(dict.fromkeys(fresh + have))
    if merged != have:
        os.environ["PATH"] = os.pathsep.join(merged)


def _codex_native(shim: str | None) -> str | None:
    """npm 으로 깐 codex(.cmd·셸 스크립트 → node → 네이티브)에서 패키지 안의 네이티브 실행 파일을 찾는다 — Node 없이 바로 돈다."""
    if not shim:
        return None
    base = Path(shim).resolve().parent
    exe = "codex.exe" if sys.platform == "win32" else "codex"
    roots = [base / "node_modules" / "@openai" / "codex", base.parent / "lib" / "node_modules" / "@openai" / "codex"]
    for r in roots:
        hits = sorted(r.glob(f"node_modules/@openai/codex-*/vendor/*/bin/{exe}")) + sorted(r.glob(f"vendor/*/bin/{exe}"))
        if hits:
            return str(hits[0])
    return None


def _codex_standalone() -> list[Path]:
    """공식 단독 설치본·Codex 데스크톱 앱에 든 CLI 후보."""
    home, exe = Path.home(), ("codex.exe" if sys.platform == "win32" else "codex")
    out = [home / ".local" / "bin" / exe, home / ".codex" / "bin" / exe]
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        out += [local / "Programs" / "OpenAI" / "Codex" / "bin" / exe,  # 공식 단독 설치 기본 위치
                local / "Programs" / "codex" / exe, local / "OpenAI" / "Codex" / "cli" / exe]
        app = sorted((local / "OpenAI" / "Codex" / "bin").glob(f"*/{exe}"), key=lambda p: p.stat().st_mtime, reverse=True)
        out += app  # Codex 데스크톱 앱이 쓰는 CLI (가장 최근 것)
    else:
        out += [Path("/opt/homebrew/bin/codex"), Path("/usr/local/bin/codex")]
        if sys.platform == "darwin":  # Codex 데스크톱 앱에 든 CLI
            out += [Path("/Applications/Codex.app/Contents/Resources/codex"), Path.home() / "Applications/Codex.app/Contents/Resources/codex"]
    return out


def _which(*names: str) -> str | None:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


# 에이전트 CLI 의 자동 업데이트 끄기 — 앱이 로그인 확인·실행으로 띄울 때 업데이트 프로세스가 '자기 창'으로 떠서
# (agy: auto_updater 가 새 콘솔로 띄움 — 기록으로 확인함) 사용자 화면에 터미널이 튀어나왔다. 업데이트는 사용자가 직접 실행할 때.
QUIET_ENV = {"AGY_CLI_DISABLE_AUTO_UPDATE": "true", "DISABLE_AUTOUPDATER": "1"}


def quiet_env(base: dict | None = None) -> dict:
    return {**(base if base is not None else os.environ), **QUIET_ENV}


# 자동 실행에서 Claude 가 쓰는 기본 도구 — 그 밖(게시·예약·원격 실행·알림·작업 흐름·스킬 등)은 일과 상관없고, 지시문에 실려
# 요청마다 토큰을 쓴다 (사용자 스킬·도구 목록만으로 요청당 2만 토큰 남짓). 우리 도구(MCP)는 --strict-mcp-config 로 따로 붙는다
CLAUDE_TOOLS = ["Task", "Bash", "PowerShell", "Edit", "Write", "Read", "Glob", "Grep", "NotebookEdit", "TodoWrite",
                "WebFetch", "WebSearch", "ToolSearch"]


def _claude_flags(exe) -> set[str]:
    """설치된 Claude Code 가 아는 옵션 — 옛 버전에 없는 옵션을 넘기면 실행이 바로 실패한다. 실행 파일이 바뀔 때만 다시 본다."""
    last = exe[-1] if isinstance(exe, list) and exe else exe
    if not last or not Path(str(last)).name.lower().startswith("claude"):
        return set()  # Claude Code 실행 파일이 아니면(시험용 대역 등) 묻지 않는다 — --help 로 그 프로그램을 돌리게 된다
    key = str(exe)
    try:
        stamp = Path(exe[-1] if isinstance(exe, list) else exe).stat().st_mtime_ns
    except (OSError, TypeError):
        stamp = 0
    hit = _CLAUDE_FLAGS.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    proc = _run_quiet([*(exe if isinstance(exe, list) else [exe]), "--help"])
    text = (proc.stdout + proc.stderr).decode("utf-8", "replace") if proc else ""
    flags = set(re.findall(r"(--[a-z][a-z-]+)", text))
    _CLAUDE_FLAGS[key] = (stamp, flags)  # 못 읽었어도 기억한다 — 라운드마다 다시 돌리지 않게 (실행 파일이 바뀌면 다시 본다)
    return flags


_CLAUDE_FLAGS: dict[str, tuple[int, set[str]]] = {}


def _run_quiet(argv: list[str]) -> subprocess.CompletedProcess | None:
    """An agent CLI's quick question (--help, sign-in status) with no clock: a cold start or a self-update is slow, and a cut answer
    read as "not signed in" / "old version". Ended only when it does nothing at all for the person's idle rule."""
    from beom_workbench.core import procjob
    try:
        # 표준 입력은 닫는다 (procjob: 입력이 없으면 DEVNULL) — 물려받으면 입력을 기다리는 프로그램(옛 버전·대화형 프롬프트)이 멈춘다
        return procjob.run_live(argv, env=quiet_env())
    except (OSError, subprocess.TimeoutExpired):
        return None


_LOGIN_TTL = 30.0  # seconds a successful sign-in check is reused
_LOGIN: dict[tuple, tuple[float, tuple[str, str]]] = {}


def _file_sig(p: Path | None) -> tuple | None:
    try:
        st = p.stat() if p else None
    except OSError:
        return None
    return (str(p), st.st_size, st.st_mtime_ns) if st else None


def _codex_auth_file() -> Path | None:
    from beom_workbench.core import agenthome
    u = agenthome.user_home("codex")
    return u / "auth.json" if u else None


def auth_probe(argv: list[str], auth: Path | None = None, ready=None) -> tuple[bool, str, str]:
    """Run an agent's sign-in check — (signed in, stdout, stderr). ready(returncode, stdout, stderr) decides 'signed in' (default: exit 0).
    A success is reused for a short while, keyed on the command, the executable's file stamp and the sign-in file's stamp (a new
    login or logout changes them), so a status poll and every round start do not each start the CLI. A failure (or a check that
    could not run) is never kept: the next check after `login` runs again."""
    import time
    key = (tuple(argv), _file_sig(Path(argv[0])) if argv else None, _file_sig(auth))
    hit = _LOGIN.get(key)
    if hit and time.monotonic() - hit[0] < _LOGIN_TTL:
        return True, hit[1][0], hit[1][1]
    proc = _run_quiet(argv)
    if proc is None:
        _LOGIN.pop(key, None)
        return False, "", ""
    out, err = proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")
    ok = bool(ready(proc.returncode, out, err)) if ready else proc.returncode == 0
    if ok:
        if len(_LOGIN) > 32:
            _LOGIN.clear()
        _LOGIN[key] = (time.monotonic(), (out, err))
    else:
        _LOGIN.pop(key, None)
    return ok, out, err


def _login_status(argv: list[str], auth: Path | None = None) -> tuple[bool, str]:
    """(signed in, first 200 characters of the check's output) — see auth_probe."""
    ok, out, err = auth_probe(argv, auth)
    return ok, (out + err).strip()[:200]


class Agent:
    id = ""
    name = ""
    permission_hook = False
    note = ""
    # 지시문을 표준 입력으로 넘긴다 — Windows 의 .cmd 실행 파일(npm 설치)은 여러 줄 인자를 첫 줄에서 자른다
    stdin_prompt = False
    # 'API 키' 인증일 때 읽는 환경 변수 — 로그인 대신 키로 과금될 뿐 할 수 있는 일은 같다
    api_key_env: tuple[str, ...] = ()

    def __init__(self, exe=None):
        self.exe = exe or self.find()

    def find(self) -> str | None:
        return None

    def status(self) -> dict:
        return {"id": self.id, "name": self.name, "ready": False, "exe": self.exe}

    def base(self) -> list[str]:
        return self.exe if isinstance(self.exe, list) else [self.exe]

    def command(self, settings, run: dict, prompt: str, rules: str) -> tuple[list[str], dict]:
        raise NotImplementedError

    def grants(self) -> dict:
        """이 연결부가 툴킷에 주는 것 — approvals: 에이전트가 하려는 일을 툴킷의 권한 판단(사람에게 묻기 포함)이 정하는가,
        escalation: 에이전트 자신의 격리에 막혔을 때 격리 밖 실행을 요청하는 길, how: 어떻게 연결되는가."""
        return {"approvals": False, "escalation": None, "how": "연결 없음"}

    def parse(self, ev: dict) -> list[dict]:
        return []

    def models(self) -> list[dict]:
        """고를 수 있는 모델 — 첫 항목(id 빈 값)은 에이전트 기본값."""
        return [{"id": "", "label": "기본값"}]

    def efforts(self) -> dict[str, list[dict]]:
        """모델별로 고를 수 있는 생각 깊이(노력). 키 "" 는 기본 모델. 비어 있으면 이 에이전트는 설정 없음."""
        return {}

    def current(self) -> dict:
        """모델·노력을 고르지 않았을 때 실제로 쓰이는 값 — 에이전트 설정 파일, 없으면 최근에 실제로 쓴 모델."""
        return {}

    def env(self, run: dict) -> dict:
        return quiet_env()


# ---------------------------------------------------------------- Claude Code

class ClaudeCode(Agent):
    # 이어 받은 세션(--resume)의 total_cost_usd 는 그 세션 전체 누적값이다 (호출마다가 아님) — 실행기가 차이만 더한다
    cost_cumulative = True
    id, name, permission_hook = "claude", "Claude Code", True
    api_key_env = ("ANTHROPIC_API_KEY",)

    def grants(self) -> dict:
        return {"approvals": True, "how": "--permission-prompt-tool wb_action_approve",
                "escalation": "dangerouslyDisableSandbox (macOS·Linux 자체 샌드박스) · wb_run (Windows 에서 격리를 켰을 때)"}
    TOOL_PREFIX = f"mcp__{MCP_NAME}__"

    def find(self) -> str | None:
        from beom_workbench.core import runner

        return runner.find_claude()

    def status(self) -> dict:
        from beom_workbench.core import runner

        st = runner.agent_status()
        return {"id": self.id, "name": self.name, "ready": st["ready"], "exe": st.get("claude"),
                "detail": st.get("auth_method"), "hint": st.get("hint"), "login": st.get("login_command"), "install": st.get("install")}

    stdin_prompt = True

    def command(self, settings, run, prompt, rules):
        from beom_workbench.core import inbox

        # 여러 줄·따옴표 인자는 npm 설치본(claude.cmd)에서 깨진다 — 규칙·MCP 설정은 파일로, 지시는 표준 입력으로
        d = inbox.run_dir(settings, run["id"]) / "agent"  # 라운드마다 다시 만드는 설정 — 기록과 분리
        d.mkdir(parents=True, exist_ok=True)
        mcp_file, rules_file = d / "claude-mcp.json", d / "claude-rules.md"
        mcp_file.write_text(json.dumps({"mcpServers": {MCP_NAME: _mcp_server(settings, run)}}, ensure_ascii=False),
                            encoding="utf-8")
        rules_file.write_text(rules, encoding="utf-8")
        from beom_workbench.core import sandbox
        sandboxed = sandbox.wraps_powershell(run)
        # --include-partial-messages: 긴 문서를 한 번에 쓰는 동안에도 조각이 흘러 '쓰는 중 · N자'를 보여 주고 무응답 감시가 끊지 않게
        argv = [*self.base(), "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
                "--mcp-config", str(mcp_file), "--strict-mcp-config",
                "--permission-prompt-tool", f"{self.TOOL_PREFIX}wb_action_approve",
                # 읽기도 규칙을 거친다 (대상 폴더 안은 허용, 밖은 물어보기) — 미리 허용하면 툴킷 원장·질문함까지 읽힌다
                "--allowedTools", ",".join(["TodoWrite", f"{self.TOOL_PREFIX}*"]),
                "--disallowedTools", ",".join(["AskUserQuestion", f"{self.TOOL_PREFIX}wb_port_approve",
                                               *(["Bash"] if sandboxed else []),  # 격리 실행: Git Bash 는 샌드박스에서 못 돈다 → PowerShell
                                               *([] if needs_analysis(run) else [self.TOOL_PREFIX + t for t in analysis_tools()])]),
                "--append-system-prompt-file", str(rules_file), "--max-turns", str(run.get("max_turns", 60))]
        known = _claude_flags(self.exe)
        if "--permission-mode" in known and inbox.native_permissions(run):
            # 편집 자동 허용 → acceptEdits, 자동 → auto: 무엇을 물을지는 Claude Code 가 자기 모드대로 정한다
            pm = inbox.CLAUDE_PERMISSION_MODE.get(inbox.mode_of(run.get("policy") or {}))
            if pm:
                argv += ["--permission-mode", pm]
        if "--tools" in known:  # 일에 쓰는 기본 도구만 — 게시(Artifact)·예약·원격 실행 같은 도구는 싣지도 않는다
            argv += ["--tools", ",".join(CLAUDE_TOOLS)]
        if "--disable-slash-commands" in known:  # 사용자 스킬·명령 목록이 지시문에 실리지 않게 (이 실행에 쓰지 않는다)
            argv.append("--disable-slash-commands")
        argv += ["--model", opus_model(run.get("model"))]
        if run.get("effort"):
            argv += ["--effort", run["effort"]]
        if run.get("session_id"):
            argv += ["--resume", run["session_id"]]
        cfg = sandbox.claude_settings(run) if sys.platform != "win32" and sandbox.active(run) else {}  # macOS·Linux: 자체 샌드박스
        from beom_workbench.core import runner as runner_core
        locked = [r for r in runner_core.shared_locked(run) if not re.search(r"[\[\]*?!{}]", r)]
        if locked:
            # 다른 화면들이 쓰는 기존 공통 부품 — 편집 자동 허용(acceptEdits)에서도 이 파일들의 편집은 권한 처리기로 와서 사용자에게 묻는다
            ask = cfg.setdefault("permissions", {}).setdefault("ask", [])
            ask += [f"Edit(./{r})" for r in locked]  # Edit 규칙이 모든 편집 도구(Write·MultiEdit 포함)를 덮는다
        gate = (f'"{Path(sys.executable).as_posix()}" -X utf8 -m beom_workbench.hookgate "{Path(settings.home).as_posix()}" '
                f'{run["id"]}')
        # 프로세스를 끝내는 셸 명령·비밀 값 파일(.env) 읽기는 모든 모드·권한 모드에서 문지기를 지난다 — 권한 카드는 자동 허용이면 뜨지 않는다
        cfg.setdefault("hooks", {}).setdefault("PreToolUse", []).append(
            {"matcher": "Bash|PowerShell|Read|Grep|Glob", "hooks": [{"type": "command", "command": gate, "timeout": 20}]})
        if run.get("mode") in ("request", "reference", "plan") or run.get("shared_parts"):
            # 순서는 툴킷이 지킨다 — 계획 전(기다리는 실행이면 승인 전)에는 제품 파일 편집을 막는 문지기 (모델이 순서를 건너뛰어도).
            # 승인 안 된 공통 부품의 편집은 편집하는 순간의 실행 기록으로 사용자에게 묻게 한다 (모든 모드)
            cfg.setdefault("hooks", {}).setdefault("PreToolUse", []).append(
                {"matcher": "Edit|Write|MultiEdit|NotebookEdit", "hooks": [{"type": "command", "command": gate, "timeout": 20}]})
            if run.get("shared_parts"):
                # 셸 명령 직후 — 승인 안 된 공통 부품이 바뀌었으면 되돌리고 알린다 (셸로 쓴 것은 편집 전 확인을 지나지 않는다)
                cfg["hooks"].setdefault("PostToolUse", []).append(
                    {"matcher": "Bash|PowerShell", "hooks": [{"type": "command", "command": gate, "timeout": 30}]})
        # Per invocation only. Leave the user's global and project settings untouched.
        if os.environ.get("BEOM_WORKBENCH_KEEP_ATTRIBUTION") != "1":
            cfg["attribution"] = {"commit": "", "pr": "", "sessionUrl": False}
        if cfg:
            sfile = d / "claude-settings.json"
            sfile.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
            argv += ["--settings", str(sfile)]
        env = self.env(run)
        if sandboxed:
            env["CLAUDE_CODE_USE_POWERSHELL_TOOL"] = "1"  # 셸 도구를 PowerShell 로 — 권한 처리기가 샌드박스로 감싼다
        return argv, env

    def stdin_text(self, run: dict, prompt: str, rules: str) -> str:
        return prompt

    def models(self) -> list[dict]:
        """계정에서 쓸 수 있는 모델 — Claude Code 가 받아 둔 목록에서. 목록이 없으면(한 번도 안 열었거나 오래된 버전) 별칭으로
        (별칭은 Claude Code 가 그때의 최신 모델로 풀어 준다)."""
        options = [{"id": "opus", "label": "Opus", "note": "설계·구현·검토에 동일하게 적용"}]
        return options + [m for m in _claude_catalog() if m.get("id") != "opus"
                          and opus_model(m.get("id")) == m.get("id")]

    def current(self) -> dict:
        home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        try:
            s = json.loads((home / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            s = {}
        if not isinstance(s, dict):
            s = {}
        def effort_for(model: str) -> str | None:
            """생각 깊이 — 모델별 설정(modelSettings["claude-opus-5-5"].effortLevel)이 있으면 그것, 없으면 전체 값."""
            per = s.get("modelSettings") if isinstance(s.get("modelSettings"), dict) else {}
            alias = _claude_alias(model or "")
            for key, v in per.items():
                if isinstance(v, dict) and v.get("effortLevel") and (key == model or _claude_alias(key) == alias):
                    return v["effortLevel"]
            return s.get("effortLevel")

        def resolve(model: str) -> str:
            alias = _claude_alias(model)
            for m in _claude_catalog():
                if model == m["id"] or (alias in (m["family"], m["short"].lower()) and alias != model) or model == m["family"]:
                    return m["id"]
            return alias

        if s.get("model"):
            return {"model": resolve(s["model"]), "effort": effort_for(s["model"]), "source": "Claude 설정"}
        dirs = sorted((d for d in (home / "projects").glob("*") if d.is_dir()), key=_mtime, reverse=True)[:3]
        files = sorted((f for d in dirs for f in d.glob("*.jsonl")), key=_mtime, reverse=True)[:3]
        used = _tail_value(files, lambda e: (e.get("message") or {}).get("model"))
        if used and used != "<synthetic>":
            return {"model": resolve(used), "full": used, "effort": effort_for(used), "source": "최근 사용"}
        return {}

    def efforts(self) -> dict[str, list[dict]]:
        levels = [{"id": x, "label": _EFFORT_KO[x], "desc": _EFFORT_DESC[x]} for x in ("low", "medium", "high", "xhigh", "max")]
        out = {}
        for m in self.models():
            out[m["id"]] = m.get("levels") or levels
            if m.get("family"):  # 설정·기록의 별칭(opus 등)으로도 찾게
                out.setdefault(m["family"], out[m["id"]])
        return out

    def env(self, run):
        env = quiet_env()
        for name in ("ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_MODEL"):
            env.pop(name, None)
        env["CLAUDE_CODE_SUBAGENT_MODEL"] = opus_model(run.get("model"))
        if run.get("auth") != "api_key":
            env.pop("ANTHROPIC_API_KEY", None)  # 키가 있으면 -p 는 항상 키를 쓴다 — 구독 로그인으로 돌게 뺀다
        # 툴킷의 대화로 기록되게 — Claude 데스크톱·Claude Code 안에서 앱을 띄우면 그 값(claude-desktop 등)을 물려받아, 툴킷과 에이전트의
        # 대화가 사용자의 대화 목록에 섞였다. 'sdk-cli' 로 기록된 대화는 목록·--continue 에 나오지 않고 id 로 이어 받기만 된다
        # (Claude Code 문서). 안에서 띄운 Claude 라는 표시(CLAUDECODE)도 넘기지 않는다.
        env["CLAUDE_CODE_ENTRYPOINT"] = "sdk-cli"
        # 파일 되돌리기용 사본(~/.claude/file-history)을 만들지 않는다 — 툴킷이 자기 체크포인트로 되돌린다 (사용자 쪽에 남는 기록을 줄인다)
        env["CLAUDE_CODE_DISABLE_FILE_CHECKPOINTING"] = "1"
        # 툴킷 도구의 설명은 필요할 때 싣는다 (ToolSearch) — 이름만 먼저 보이고 부를 때 그 도구의 설명을 받는다. 요청 모드 도구 47개의
        # 설명이 매 호출 앞에 실려 시작 맥락이 커졌다 (잰 값: 44,234 → 11,789 토큰, 규칙 글 빼고). 'auto' 는 기억 한도의 10% 를 넘을 때만
        # 미루는데, 1M 모델에서는 한 번도 미루지 않았다. 권한 확인 도구(--permission-prompt-tool)는 미뤄도 그대로 불린다 (확인함).
        # 규칙 글은 도구를 mcp__beom-workbench__wb_* 이름으로 부르므로 에이전트는 무엇을 찾을지 안다. 사용자가 정한 값이 있으면 그대로
        env.setdefault("ENABLE_TOOL_SEARCH", "true")
        env.pop("CLAUDECODE", None)
        env.setdefault("MCP_TIMEOUT", str(MCP_STARTUP_SEC * 1000))
        env.setdefault("MCP_TOOL_TIMEOUT", str(MCP_TOOL_SEC * 1000))
        from beom_workbench.core import sandbox
        if sandbox.wraps_powershell(run):
            sandbox.node_test_env(env)  # 격리 안 node --test 가 그대로 돌게 — 셸 명령이 이 환경을 물려받는다
        return env

    def parse(self, ev):
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            return [{"kind": "init", "session_id": ev.get("session_id"),
                     "mcp": {s.get("name"): s.get("status") for s in ev.get("mcp_servers") or []}}]
        if t == "assistant":
            out = []
            sub = bool(ev.get("parent_tool_use_id"))  # 하위 에이전트(Task·Agent)의 글 — 사용자에게 하는 말이 아니다 (영어 보고 등)
            msg = ev.get("message") or {}
            u = msg.get("usage") or {}
            # every call of the round, sub-agents too — the runner counts turns and spending in the round (core.meter): --max-turns
            # counts the main agent only, and Claude Code tells the cost only at the end. A message with neither an id nor usage is
            # not a model call record (nothing to count, and copies of it could not be told apart)
            if msg.get("id") or u:
                out.append({"kind": "turn", "id": msg.get("id"), "sub": sub, "usage": u, "model": msg.get("model")})
            if u and not sub:  # 이 호출이 실은 대화 전체의 크기 — 길어지면 다음 라운드를 새 대화로 시작한다 (실행기)
                n = int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
                if n:
                    out.append({"kind": "context", "tokens": n})
            for b in (ev.get("message") or {}).get("content") or []:
                if b.get("type") == "text" and b.get("text", "").strip() and not sub:
                    out.append({"kind": "text", "text": b["text"].strip()[:4000]})
                elif b.get("type") == "tool_use":
                    out.append({"kind": "tool", "tool": b.get("name"), "input": b.get("input")})
            return out
        if t == "stream_event":  # 조각 — 기록하지 않고 '쓰는 중' 표시에만 쓴다
            e = ev.get("event") or {}
            if e.get("type") == "content_block_start" and (e.get("content_block") or {}).get("type") == "tool_use":
                return [{"kind": "progress", "tool": e["content_block"].get("name"), "chars": 0}]
            d = e.get("delta") or {}
            piece = d.get("text") or d.get("partial_json") or d.get("thinking") or ""
            return [{"kind": "progress", "chars": len(piece), "thinking": d.get("type") == "thinking_delta"}] if piece else []
        if t == "result":
            out = []
            # 실제 기억 한도 — Claude Code 가 결과에 모델별로 알려 준다 (modelUsage.contextWindow). 모델 이름으로 짐작하면(200k) 1M 모델의
            # 멀쩡한 대화를 12% 에서 끊고 새 대화로 넘겨, 조사한 내용을 버리고 다시 했다
            windows = [int(v.get("contextWindow") or 0) for v in (ev.get("modelUsage") or {}).values() if isinstance(v, dict)]
            if any(windows):
                out.append({"kind": "context", "window": max(windows)})
            text = ev.get("result") or ""
            if ev.get("is_error") and ev.get("errors"):
                text = "\n".join([str(ev["errors"]), str(text)])
            out.append({"kind": "result", "ok": not ev.get("is_error"), "subtype": ev.get("subtype"),
                        "session_id": ev.get("session_id"), "cost_usd": ev.get("total_cost_usd"), "turns": ev.get("num_turns"),
                        "usage": ev.get("usage"), "models": ev.get("modelUsage"), "text": str(text)[:2000]})  # cut: CLI result preview
            return out
        return []


# ---------------------------------------------------------------- Codex

def codex_mcp_config(srv: dict) -> list[str]:
    """Wait for the toolkit catalog before a main or studio agent can start."""
    prefix = f"mcp_servers.{MCP_NAME}"
    env = ", ".join(f'{k}={json.dumps(v)}' for k, v in srv["env"].items())
    return [f'{prefix}.command={json.dumps(srv["command"])}', f'{prefix}.args={json.dumps(srv["args"])}',
            f'{prefix}.env={{{env}}}', f'{prefix}.default_tools_approval_mode="approve"',
            f'{prefix}.startup_timeout_sec={MCP_STARTUP_SEC}', f'{prefix}.tool_timeout_sec={MCP_TOOL_SEC}',
            f'{prefix}.startup_readiness="catalog"', f"{prefix}.required=true"]


def codex_helper_result(output: str) -> dict:
    """A helper finishes only with a completed turn. Interim errors and partial messages never count as success."""
    result = {"ok": False, "text": "", "calls": [], "cost_usd": 0.0, "error": "Codex 완료 기록이 없습니다"}
    for line in output.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "thread.started":
            result["session_id"] = ev.get("thread_id")
        elif ev.get("type") == "item.completed":
            item = ev.get("item") or {}
            if item.get("type") in ("agent_message", "assistant_message"):
                result["text"] = str(item.get("text") or "")
            elif item.get("type") == "mcp_tool_call":
                result["calls"].append([str(item.get("tool") or ""), str(item.get("status") or "")])
        elif ev.get("type") in ("turn.failed", "error"):
            err = ev.get("error") or ev.get("message")
            result.update(ok=False, error=str(err.get("message") if isinstance(err, dict) else err)[:500])  # cut: short error for studio status
        elif ev.get("type") == "turn.completed":
            result.update(ok=True, usage=ev.get("usage") or {})
            result.pop("error", None)
    return result



class Codex(Agent):
    id, name = "codex", "Codex"
    api_key_env = ("CODEX_API_KEY", "OPENAI_API_KEY")
    stdin_prompt = True
    note = "격리 실행을 켜면 Codex 자체 샌드박스에서 돌고, 격리 밖 실행·폴더 쓰기·인터넷은 Codex 의 요청을 권한 규칙대로 처리합니다."

    def find(self) -> str | None:
        """네이티브 실행 파일을 먼저 — npm 껍데기는 PATH 의 Node 버전에 따라 깨진다 (nvm use 등)."""
        refresh_path()
        found = _which("codex")
        if found and Path(found).suffix.lower() not in (".cmd", ".ps1", ".bat") and "node_modules" not in found \
                and not (Path(found).resolve().parent / "node_modules").exists():
            return found  # 단독 설치본·Homebrew
        native = _codex_native(found) or next((n for p in _node_global_bins("codex") if p.is_file() and (n := _codex_native(str(p)))), None)
        if native:
            return native
        return next((str(p) for p in _codex_standalone() if p.is_file()), None) or found \
            or next((str(p) for p in _node_global_bins("codex") if p.is_file()), None)

    def status(self) -> dict:
        if not self.exe:
            return {"id": self.id, "name": self.name, "ready": False, "exe": None,
                    "hint": f"Codex CLI 가 없음 — '설치'를 누르면 공식 단독 설치(Node 필요 없음): `{install_command('codex')}` 뒤 `codex login`",
                    "install": install_command("codex")}
        ok, text = _login_status([*self.base(), "login", "status"], _codex_auth_file())
        out = {"id": self.id, "name": self.name, "ready": ok, "exe": self.exe, "detail": text,
               "hint": None if ok else "로그인 필요 — 터미널에서 `codex login`", "login": [*self.base(), "login"]}
        if "node_modules" in str(self.exe):  # npm 패키지 안의 네이티브 실행 파일을 직접 쓰는 중 — Node 버전과 상관없이 돈다
            out["note"] = (f"npm 으로 설치된 Codex 의 실행 파일을 Node 없이 바로 씁니다 ({self.exe}). "
                           f"npm 패키지를 지우면 같이 사라지니, 따로 두려면 공식 단독 설치: `{install_command('codex')}`")
        return out

    def command(self, settings, run, prompt, rules):
        from beom_workbench.core import sandbox

        srv = _mcp_server(settings, run)
        pol = run.get("policy") or {}
        sandboxed = sandbox.selected(run, agent=self.id)
        mode = "workspace-write" if sandboxed else "danger-full-access"
        cfg = codex_mcp_config(srv) + [f'sandbox_mode="{mode}"', 'approval_policy="never"']
        if sandboxed:
            cfg.append(f"sandbox_workspace_write.network_access={'true' if pol.get('web') == 'allow' else 'false'}")
        if sandboxed and sys.platform == "win32":
            # Windows 는 샌드박스 방식을 정하지 않으면 쓰기가 모두 막힌다 — 관리자 설치가 필요 없는 방식
            cfg.append('windows.sandbox="unelevated"')
        # 빌드 도구의 캐시(~/.m2·~/.gradle·npm …)도 쓸 수 있게 — macOS·Linux 만. Windows 의 비관리자 격리는 폴더의 권한 구성에 따라
        # 추가 쓰기 폴더를 받지 못하면 ('cannot enforce split writable root sets') 셸 명령을 모두 거부한다 — pip 캐시 하나로도 그랬고
        # 어느 폴더가 그런지 미리 알 수 없어, 실험에서 Codex 가 읽기까지 전부 wb_run 으로 돌렸다. Windows 에서는 빌드·설치를
        # 툴킷(wb_task·wb_deps)이 격리 밖에서 맡는다 (규칙 CODEX_WIN_RULE)
        if sandboxed and sys.platform != "win32":
            caches = []
            for c in sandbox.cache_roots():
                try:
                    Path(c).mkdir(parents=True, exist_ok=True)
                    caches.append(Path(c).as_posix())
                except OSError:
                    continue
            if caches:
                cfg.append(f"sandbox_workspace_write.writable_roots={json.dumps(caches)}")
        cfg += codex_isolation(pol)
        if self.app_server():
            # app-server 로 — Codex 가 격리를 넘어야 할 때(격리 밖 실행·폴더 쓰기·네트워크) 승인을 요청하고, 툴킷이 그 요청을 같은
            # 권한 판단(사람에게 묻는 카드 포함)으로 답한다. exec 는 묻지 못해 막힌 것은 그냥 실패했고, 툴킷이 미리 맞혀야 했다
            cfg = [c if c != 'approval_policy="never"' else 'approval_policy="on-request"' for c in cfg]
            spec = {"codex": self.base(), "config": cfg, "cwd": str(Path(run["target_root"]).resolve()), "home": str(settings.home),
                    "run_id": run["id"], "sandbox": mode, "model": run.get("model") or None, "effort": run.get("effort") or None,
                    "session_id": run.get("session_id") or None, "title": f"beom-workbench · {run.get('name') or run['id']}"}
            from beom_workbench.core import inbox as _inbox
            sfile = _inbox.run_dir(settings, run["id"]) / "codex-bridge.json"
            sfile.parent.mkdir(parents=True, exist_ok=True)
            sfile.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            return [sys.executable, "-X", "utf8", "-m", "beom_workbench.codexbridge", str(sfile)], self.env(run)
        # exec resume 는 -s·-C 를 받지 않는다 (codex 0.167) — 샌드박스는 설정 값으로, 작업 폴더는 프로세스 cwd 로
        flags = ["--json", "--skip-git-repo-check"]
        for c in cfg:
            flags += ["-c", c]
        if run.get("model"):
            flags += ["-m", run["model"]]
        if run.get("effort"):
            flags += ["-c", f'model_reasoning_effort="{run["effort"]}"']
        if run.get("session_id"):
            return [*self.base(), "exec", "resume", *flags, run["session_id"], "-"], self.env(run)
        return [*self.base(), "exec", *flags, "-"], self.env(run)

    def stdin_text(self, run: dict, prompt: str, rules: str) -> str:
        return prompt if run.get("session_id") else f"{rules}\n\n{prompt}"

    def grants(self) -> dict:
        if self.app_server():
            return {"approvals": True, "how": "app-server 승인 요청 (beom_workbench.codexbridge)",
                    "escalation": "Codex 의 권한 상승 요청 (escalated permissions) · 폴더·네트워크 권한 요청"}
        return {"approvals": False, "how": "codex exec — 헤드리스라 묻지 못한다 (막힌 것은 실패)", "escalation": "wb_run"}

    _APP: dict = {}

    def app_server(self) -> bool:
        """이 Codex 가 app-server(승인 요청을 앱이 받는 공식 통로)를 갖고 있나 — 없으면 예전처럼 exec (묻지 못함).
        BEOM_WORKBENCH_CODEX_EXEC=1 이면 exec 로 (비교·문제 확인용)."""
        if os.environ.get("BEOM_WORKBENCH_CODEX_EXEC") == "1" or not self.exe:
            return False
        key = str(self.exe)
        if key not in self._APP:
            p = _run_quiet([*self.base(), "app-server", "--help"])
            self._APP[key] = bool(p is not None and p.returncode == 0 and b"app server" in (p.stdout + p.stderr).lower())
        return self._APP[key]

    def models(self) -> list[dict]:
        """Codex 가 로그인 계정 기준으로 받아 둔 모델 목록(~/.codex/models_cache.json) — 없으면 기본값만."""
        out = [{"id": "", "label": "기본값", "note": "Codex 설정을 따름"}]
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        try:
            data = json.loads((home / "models_cache.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return out
        rows = [m for m in data.get("models") or [] if isinstance(m, dict) and m.get("slug") and m.get("visibility") == "list"]
        for m in sorted(rows, key=lambda m: m.get("priority") or 999)[:12]:
            out.append({"id": m["slug"], "label": m.get("display_name") or m["slug"], "default_effort": m.get("default_reasoning_level"),
                        "levels": [{"id": x.get("effort"), "label": _EFFORT_KO.get(x.get("effort"), x.get("effort")), "desc": x.get("description", "")}
                                   for x in m.get("supported_reasoning_levels") or [] if x.get("effort")]})
        return out

    def current(self) -> dict:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        cfg = {}
        try:
            import tomllib
            cfg = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
        except (OSError, ValueError, ImportError):
            pass
        model, source = cfg.get("model"), "Codex 설정"
        if not model:
            files = _newest_codex_sessions(home / "sessions")
            model = _tail_value(files, lambda e: (e.get("payload") or {}).get("model") if e.get("type") == "turn_context" else None)
            source = "최근 사용"
        if not model:
            ms = self.models()
            model, source = (ms[1]["id"] if len(ms) > 1 else None), "Codex 기본"
        effort = cfg.get("model_reasoning_effort")
        if not effort:
            m = next((x for x in self.models() if x["id"] == model), {})
            effort = m.get("default_effort")
        return {"model": model, "effort": effort, "source": source} if model else {}

    def efforts(self) -> dict[str, list[dict]]:
        ms = self.models()
        out = {m["id"]: m.get("levels") or [] for m in ms if m["id"]}
        if len(ms) > 1:  # 기본 모델은 Codex 설정의 모델 — 목록 첫 모델의 단계로 안내
            out[""] = ms[1].get("levels") or []
        return out

    def env(self, run):
        from beom_workbench.core import sandbox

        env = quiet_env()
        if run.get("auth") != "api_key":
            env.pop("CODEX_API_KEY", None)
            env.pop("OPENAI_API_KEY", None)
        if sys.platform == "win32" and sandbox.selected(run, agent=self.id):  # 격리 안에서는 Node 자식 프로세스가 막힌다
            sandbox.node_test_env(env)
        return env

    def parse(self, ev):
        t = ev.get("type")
        if t == "thread.started":
            return [{"kind": "init", "session_id": ev.get("thread_id")}]
        if t in ("item.completed", "item.started"):
            item = ev.get("item") or {}
            it = item.get("type") or item.get("item_type")
            if t == "item.completed" and it in ("agent_message", "assistant_message") and item.get("text"):
                return [{"kind": "text", "text": item["text"][:4000]}]
            if t == "item.started" and it == "command_execution":
                return [{"kind": "tool", "tool": "Bash", "input": {"command": item.get("command")}}]
            if t == "item.completed" and it in ("mcp_tool_call", "file_change"):
                name = item.get("tool") or item.get("name") or it
                server = item.get("server") or MCP_NAME  # 다른 서버의 도구를 우리 도구처럼 적지 않는다
                out = [{"kind": "tool", "tool": f"mcp__{server}__{name}" if it == "mcp_tool_call" else "Edit",
                        "input": item.get("arguments") or {"changes": item.get("changes")}}]
                err = item.get("error")
                if item.get("status") == "failed" and err:
                    out.append({"kind": "text", "text": f"[도구 실패] {name}: {err.get('message') if isinstance(err, dict) else err}"[:2000]})
                return out
        if t == "context.updated":
            return [{"kind": "context", "tokens": ev.get("tokens"), "window": ev.get("window")}]
        if t == "turn.completed":
            return [{"kind": "result", "ok": True, "usage": ev.get("usage")}]
        if t in ("turn.failed", "error"):
            if ev.get("willRetry"):
                return []
            err = ev.get("error")
            msg = (err.get("message") if isinstance(err, dict) else err) or ev.get("message") or "Codex failed"
            if isinstance(err, dict) and err.get("codexErrorInfo") == "usageLimitExceeded":
                msg = f"usage limit reached {msg}"
            return [{"kind": "result", "ok": False, "text": str(msg)[:2000], "usage": ev.get("usage")}]
        return []


def codex_isolation(policy: dict, home: Path | None = None) -> list[str]:
    """Codex 실행에서 사용자 설정의 다른 도구 서버·플러그인(브라우저·컴퓨터 사용 등)을 끈다 — Claude 의 --strict-mcp-config 와
    같게, 이 실행의 도구는 우리 서버만. 그 도구들은 권한 규칙(웹·대상 폴더 밖·시스템)을 거치지 않는다.
    웹 접속을 허용하지 않으면 Codex 자체 웹 검색도 끈다. 사용자 설정 파일은 바꾸지 않는다 (이 실행의 -c 덮어쓰기만)."""
    import tomllib
    home = home or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        conf = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        conf = {}
    out: list[str] = []
    for name in conf.get("mcp_servers") or {}:
        if name != MCP_NAME and re.fullmatch(r"[\w-]+", name):
            out.append(f"mcp_servers.{name}.enabled=false")
    for name, v in (conf.get("plugins") or {}).items():
        # 이름에 점이 있으면 -c 경로로 쓸 수 없다 (따옴표로 감싼 키는 codex 가 받지 않는다 — 0.167 에서 확인)
        if re.fullmatch(r"[\w@-]+", name) and (not isinstance(v, dict) or v.get("enabled", True)):
            out.append(f"plugins.{name}.enabled=false")
    # 설정 파일에 없어도 따라오는 기능들 — 원격·추천 플러그인과 연결 앱(그 스킬 수십 개가 지시문에 실린다), 이미지 생성,
    # 플러그인 설치 제안, 브라우저·컴퓨터 사용, 목표 기록. 권한 규칙을 거치지 않거나 이 실행에 쓰지 않는다. 모르는 이름은 codex 가 무시한다
    for feat in CODEX_FEATURES_OFF:
        out.append(f"features.{feat}=false")
    # 사용자·기본 스킬 목록도 싣지 않는다 — 요청마다 토큰을 쓰고, 에이전트가 그 스킬 파일을 찾아 사용자 폴더를 뒤진다
    out += ["skills.include_instructions=false", "skills.bundled.enabled=false"]
    if (policy or {}).get("web") != "allow":
        out.append('web_search="disabled"')
    return out


CODEX_FEATURES_OFF = ["plugins", "remote_plugin", "apps", "image_generation", "tool_suggest", "skill_search",
                      "browser_use", "browser_use_external", "computer_use", "in_app_browser", "goals"]


# ---------------------------------------------------------------- Gemini — Antigravity CLI (agy) · 예전 Gemini CLI (실험적)

AGY_INSTALL = {"win32": "irm https://antigravity.google/cli/install.ps1 | iex",
               "other": "curl -fsSL https://antigravity.google/cli/install.sh | bash"}
AGY_PROMPT_MAX = 24_000  # Windows 명령줄 한도(32K자) 안 — 지시는 인자로 넘긴다 (agy 는 .cmd 가 아닌 실행 파일)


def _agy_paths() -> list[Path]:
    home = Path.home()
    out = [home / ".local" / "bin" / ("agy.exe" if os.name == "nt" else "agy")]
    if os.environ.get("LOCALAPPDATA"):
        out.insert(0, Path(os.environ["LOCALAPPDATA"]) / "agy" / "bin" / "agy.exe")
    return out


class GeminiCLI(Agent):
    """Google 의 Gemini 코딩 에이전트. 2026-06 부터 개인 요금제의 Gemini CLI 는 Antigravity CLI(agy)로 바뀌었다 —
    agy 가 있으면 agy 를, 없고 예전 gemini 만 있으면(기업 요금제) 그것을 쓴다."""
    id, name = "gemini", "Gemini (Antigravity CLI)"
    api_key_env = ("GEMINI_API_KEY", "GOOGLE_API_KEY")
    note = ("Antigravity CLI(agy)로 연결합니다. 헤드리스 실행에서는 확인이 필요한 셸 명령이 거절돼 대상 폴더 안 편집과 "
            "툴킷 도구(검증 등)로 진행합니다. MCP 는 대상 폴더의 .agents/mcp_config.json 으로 붙입니다. (실험적)")

    def grants(self) -> dict:
        return {"approvals": False, "how": "헤드리스 — 편집 자동 허용(accept-edits), 물어볼 작업은 거절된다", "escalation": None}

    def find(self) -> str | None:
        found = _which("agy") or next((str(p) for p in _agy_paths() if p.is_file()), None)
        return found or _which("gemini") or next((str(p) for p in _node_global_bins("gemini") if p.is_file()), None)

    @property
    def legacy(self) -> bool:
        return bool(self.exe) and "gemini" in Path(str(self.exe)).name.lower()

    def status(self) -> dict:
        refresh_path()
        if not self.exe:
            cmd = AGY_INSTALL["win32" if sys.platform == "win32" else "other"]
            return {"id": self.id, "name": self.name, "ready": False, "exe": None,
                    "hint": f"Antigravity CLI(agy)가 없음 — 터미널에서 `{cmd}` 로 설치한 뒤 `agy` 를 한 번 실행해 Google 계정으로 로그인",
                    "install": cmd}
        if self.legacy:
            return {"id": self.id, "name": "Gemini CLI", "ready": True, "exe": self.exe,
                    "detail": "예전 Gemini CLI — 로그인 상태는 실행할 때 확인됩니다 (개인 요금제는 2026-06 종료, agy 설치 권장)"}
        # 로그인해야 목록이 나온다 — 로그인 확인 대신 (a success is reused briefly, see auth_probe)
        ok, out, err = auth_probe([*self.base(), "models"], ready=lambda rc, o, e: rc == 0 and not re.search(
            r"sign ?in|log ?in|not authenticated|unauthori", o + e, re.I))
        text = out + err
        return {"id": self.id, "name": self.name, "ready": ok, "exe": self.exe, "detail": text.strip()[:200],
                "hint": None if ok else "로그인 필요 — 터미널에서 `agy` 를 한 번 실행해 Google 계정으로 로그인 (API 키는 GEMINI_API_KEY)",
                "login": [*self.base()]}

    # -- 한 라운드 명령
    def _mcp_file(self, settings, run: dict) -> None:
        """agy 는 작업 폴더의 .agents/mcp_config.json 을 읽는다 — 사용자의 다른 서버 설정은 그대로 두고 우리 항목만 넣는다."""
        f = Path(run["target_root"]) / ".agents" / "mcp_config.json"
        try:
            cur = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
        except (OSError, ValueError):
            cur = {}
        if not isinstance(cur, dict):
            cur = {}
        cur.setdefault("mcpServers", {})[MCP_NAME] = _mcp_server(settings, run)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")

    def command(self, settings, run, prompt, rules):
        if self.legacy:
            return self._legacy_command(settings, run, prompt, rules)
        self._mcp_file(settings, run)
        text = prompt if run.get("session_id") else f"{rules}\n\n{prompt}"
        if len(text) > AGY_PROMPT_MAX:
            text = text[:AGY_PROMPT_MAX] + "\n…(지시가 길어 잘림 — 원장·첨부 파일을 직접 읽는다)"
        argv = [*self.base(), "-p", text, "--output-format", "stream-json", "--mode", "accept-edits",
                "--print-timeout", "60m", "--disable-slash-commands"]
        if run.get("model"):
            argv += ["--model", run["model"]]
        if run.get("effort") in ("low", "medium", "high"):
            argv += ["--effort", run["effort"]]
        if run.get("session_id"):
            argv += ["--conversation", run["session_id"]]
        if run.get("sandbox", True) is not False:
            argv.append("--sandbox")  # agy 자체 격리 (터미널 제한)
        env = quiet_env()  # 자동 업데이트 끔 — agy 업데이트 확인이 보이는 콘솔을 띄운다
        if run.get("auth") != "api_key":
            for k in self.api_key_env:
                env.pop(k, None)
        return argv, env

    @property
    def stdin_prompt(self) -> bool:  # type: ignore[override]
        return self.legacy

    def stdin_text(self, run: dict, prompt: str, rules: str) -> str:
        return f"{rules}\n\n{prompt}"

    def models(self) -> list[dict]:
        if self.legacy:
            return [{"id": "", "label": "기본값"}, {"id": "gemini-2.5-pro", "label": "Gemini 2.5 Pro"},
                    {"id": "gemini-2.5-flash", "label": "Gemini 2.5 Flash"}]
        out = [{"id": "", "label": "기본값", "note": "agy 설정을 따름"}]
        cache = Path.home() / ".gemini" / "antigravity-cli" / "models_cache.json"
        try:  # agy models 결과를 앱이 저장해 둔 것 — 없으면 기본값만 (목록은 계정마다 다르다)
            for m in json.loads(cache.read_text(encoding="utf-8")):
                out.append({"id": m, "label": m})
        except (OSError, ValueError, TypeError):
            pass
        return out

    def efforts(self) -> dict[str, list[dict]]:
        if self.legacy:
            return {}
        levels = [{"id": "low", "label": "낮음", "desc": "빠르게"}, {"id": "medium", "label": "보통", "desc": "일상 작업"},
                  {"id": "high", "label": "높음", "desc": "복잡한 작업"}]
        return {m["id"]: levels for m in self.models()}

    def parse(self, ev):
        if self.legacy:
            return self._legacy_parse(ev)
        # stream-json 이벤트 모양이 문서화돼 있지 않아 이름이 조금 달라도 받아들인다 (실험적)
        t = str(ev.get("type") or ev.get("event") or ev.get("kind") or "").lower()
        cid = ev.get("conversation_id") or ev.get("conversationId") or ev.get("session_id")
        out: list[dict] = []
        if cid and not getattr(self, "_cid", None):
            self._cid = cid
            out.append({"kind": "init", "session_id": cid})
        status = str(ev.get("status") or "").upper()
        if status in ("SUCCESS", "ERROR", "CANCELED", "INTERRUPTED", "INVALID") and ("response" in ev or "usage" in ev or t in ("result", "final", "done", "")):
            self._cid = None
            err = ev.get("error")
            text = ev.get("response") if isinstance(ev.get("response"), str) else (err.get("message") if isinstance(err, dict) else err)
            if status == "SUCCESS" and text:
                out.append({"kind": "text", "text": str(text)[:4000]})
            out.append({"kind": "result", "ok": status == "SUCCESS", "session_id": cid, "usage": ev.get("usage"),
                        "subtype": status.lower(), "text": "" if status == "SUCCESS" else str(text or status)[:2000]})
            return out
        if "delta" in t or "chunk" in t or "partial" in t:
            return out  # 조각 — 완성된 메시지만 보여 준다
        if t in ("tool_use", "tool_call", "tool", "tool_start", "function_call") or ev.get("tool_name"):
            tool = ev.get("tool")
            name = ev.get("tool_name") or ev.get("name") or (tool.get("name") if isinstance(tool, dict) else tool)
            if name and str(name).startswith(MCP_NAME):
                name = f"mcp__{MCP_NAME}__" + str(name).split("__")[-1].split("/")[-1].split(":")[-1]
            out.append({"kind": "tool", "tool": name or "도구", "input": ev.get("args") or ev.get("arguments") or ev.get("input") or ev.get("parameters")})
            return out
        if t in ("message", "assistant", "text", "agent_message", "response") and ev.get("role", "assistant") == "assistant":
            text = ev.get("text") or ev.get("content") or ev.get("message")
            if isinstance(text, list):
                text = "".join(x.get("text", "") for x in text if isinstance(x, dict))
            if text and str(text).strip():
                out.append({"kind": "text", "text": str(text).strip()[:4000]})
            return out
        if t == "error":
            err = ev.get("error")
            msg = ev.get("message") or (err.get("message") if isinstance(err, dict) else err)
            out.append({"kind": "result", "ok": False, "text": str(msg)[:2000]})
        return out

    # -- 예전 Gemini CLI (기업 요금제에 남아 있는 경우)
    def _legacy_command(self, settings, run, prompt, rules):
        from beom_workbench.core import inbox

        d = inbox.run_dir(settings, run["id"]) / "agent"
        d.mkdir(parents=True, exist_ok=True)
        conf = d / "gemini-settings.json"
        # timeout: Gemini CLI ends a tool call after 10 minutes by default — a person's answer (wb_person_ask), a long test (wb_task) or a
        # review would be cut and the agent would carry on as if it failed. Same allowance as Claude (MCP_TOOL_TIMEOUT) and Codex.
        conf.write_text(json.dumps({"mcpServers": {MCP_NAME: {**_mcp_server(settings, run), "trust": True, "timeout": MCP_TOOL_SEC * 1000}}},
                                   ensure_ascii=False), encoding="utf-8")
        argv = [*self.base(), "-p", "표준 입력의 지시를 따른다.", "-o", "stream-json", "--approval-mode", "auto_edit",
                "--allowed-mcp-server-names", MCP_NAME]
        if run.get("model"):
            argv += ["-m", run["model"]]
        if run.get("session_id"):
            argv += ["-r", run["session_id"]]
        env = dict(os.environ, GEMINI_CLI_SYSTEM_SETTINGS_PATH=str(conf))
        return argv, env

    def _legacy_parse(self, ev):
        t = ev.get("type")
        if t == "init":
            return [{"kind": "init", "session_id": ev.get("session_id")}]
        if t == "message" and ev.get("role", "assistant") == "assistant" and ev.get("content"):
            return [{"kind": "text", "text": str(ev["content"])[:4000]}]
        if t == "tool_use":
            return [{"kind": "tool", "tool": ev.get("tool_name") or ev.get("name"), "input": ev.get("parameters") or ev.get("args")}]
        if t == "result":
            return [{"kind": "result", "ok": ev.get("status", "success") == "success", "usage": ev.get("stats")}]
        if t == "error":
            return [{"kind": "result", "ok": False, "text": str(ev.get("message"))[:2000]}]
        return []


AGENTS = {a.id: a for a in (ClaudeCode, Codex, GeminiCLI)}


def get(agent_id: str | None, exe=None) -> Agent:
    cls = AGENTS.get(agent_id or "claude")
    if cls is None:
        raise ValueError(f"모르는 에이전트: {agent_id}")
    return cls(exe)


def statuses(check: bool = True) -> list[dict]:
    """에이전트 목록. check=False 면 설치 여부만 빠르게 (로그인 확인은 몇 초 걸린다) — ready 는 None(확인 중)."""
    refresh_path(0 if check else 30)
    out = []
    for cls in AGENTS.values():
        if not check:
            a = cls()
            try:
                cur = a.current()
            except Exception:  # noqa: BLE001 — 설정 파일이 이상해도 앱은 연다
                cur = {}
            out.append({"id": cls.id, "name": cls.name, "ready": None, "exe": a.exe, "permission_hook": cls.permission_hook,
                        "note": cls.note, "models": a.models(), "efforts": a.efforts(), "current": cur})
            continue
        try:
            a = cls()
            out.append({**a.status(), "permission_hook": cls.permission_hook, "note": cls.note, "models": a.models(),
                        "efforts": a.efforts(), "current": a.current()})
        except Exception as e:  # noqa: BLE001 — 한 에이전트 확인 실패가 목록을 막지 않게
            out.append({"id": cls.id, "name": cls.name, "ready": False, "hint": f"{type(e).__name__}: {e}"})
    return out
