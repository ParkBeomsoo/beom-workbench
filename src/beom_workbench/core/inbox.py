"""실행(run) 상태·질문함·승인 규칙 — 자동 실행기와 데스크톱 앱이 함께 쓴다.

실행 폴더: <home>/runs/<run_id>/
  run.json       모드·프로젝트·원장·상태·라운드·규칙
  events.jsonl   실행 로그 (에이전트 이벤트·검증 결과·단계 변화)
  inbox/<id>.json        에이전트가 기다리는 질문·권한 요청 (앱이 카드로 보여 줌)
  inbox/<id>.answer.json 사람의 답 (앱이 씀)

권한 요청은 종류별 규칙으로 먼저 판단한다 — allow / ask / refuse. ask 만 사람에게 간다.
에이전트는 규칙을 더 엄격하게만 바꿀 수 있다. 실행 폴더는 대상 저장소 밖이라 에이전트의 파일 쓰기 규칙으로는 닿지 않는다.
"""
from __future__ import annotations

import json
import marshal
import os
import re
import sys
import secrets
import shlex
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from beom_workbench.common.response import ToolError
from beom_workbench.config import Settings
from beom_workbench.core import workbranch

RUN_SCHEMA = 2  # run.json 형식. 2: push·브랜치 이동·폴더 밖 삭제가 '거절 고정'에서 '그때마다 사용자 확인'으로 (decide 참고)
DECISIONS = ("allow", "ask", "refuse")
KINDS = {
    "edit": "대상 폴더 안 파일 수정",
    "build": "정해진 빌드·테스트 명령",
    "commands": "그 밖의 명령 실행",
    "web": "웹 접속",
    "outside": "대상 폴더 밖 파일 쓰기 · 비밀 값이 든 로컬 파일 읽기",
    "outside_read": "대상 폴더 밖 파일 읽기 (비밀 값이 든 로컬 파일·툴킷 기록은 따로 묻거나 막음)",
    "publish": "push·배포·패키지 게시",
    "branch": "작업 브랜치 밖으로 (브랜치 바꾸기·병합·pull·reset --hard)",
    "delete": "대상 폴더 밖 삭제",
    "system": "시스템·설정 변경 (툴킷 원장·질문함 포함)",
    "other": "그 밖의 도구",
    "unsandboxed": "격리 없이 실행 (Node 빌드 도구는 Windows 격리 안에서 돌지 않음)",
    "shared": "다른 화면들이 쓰는 기존 공통 부품 수정 (계획에서 승인하지 않음)",
    "existing": "계획에 없던 기존 파일 고치기 (다른 기능에 영향이 갈 수 있음)",
    "db": "개발 DB 읽기 (읽기 전용 조회 — 운영으로 보이는 DB 는 열지 않음)",
    "db_write": "DB 바꾸기 (명령으로 DB 에 데이터·구조를 씀 — 다른 사람도 쓰는 DB 일 수 있음)",
}
# 사용자만 정하는 일 — push·배포, 작업 브랜치 밖으로(브랜치 바꾸기·병합·pull·reset --hard), 대상 폴더 밖 삭제.
# 에이전트가 제 판단으로 하지 않고, 사용자가 카드에서 그 일 하나하나를 허락할 때만 한다. 어느 모드·'항상'·승인한 계획의 명령으로도
# 자동 허용되지 않는다 (decide·wb_action_approve·hookgate 가 같은 기준). 예전에는 거절로 고정해, 사용자가 시켜도 할 수 없었다.
USER_ONLY = ("publish", "branch", "delete")
# 읽기만 하는 일 — 규칙을 따로 정하지 않았으면 모드를 따른다 (decide)
READ_KINDS = ("outside_read", "db")
DEFAULT_POLICY = {"edit": "allow", "build": "allow", "commands": "ask", "web": "ask", "outside": "ask",
                  "publish": "ask", "branch": "ask", "delete": "ask", "system": "refuse", "other": "ask",
                  "unsandboxed": "ask"}
STRICTNESS = {"allow": 0, "ask": 1, "refuse": 2}
# 권한 모드 — 대부분은 셋 중 하나로 충분하다. 세부(종류별) 규칙은 "직접 설정"으로.
# system(툴킷 원장·질문함·시스템 설정)은 거절 고정 — 에이전트가 툴킷 기록을 고치면 자기 승인 카드를 스스로 답할 수 있다
_NEVER = {"publish": "ask", "branch": "ask", "delete": "ask", "system": "refuse"}
PERMISSION_MODES = {
    "ask": {"label": "모두 물어보기", "desc": "파일 수정·명령 실행마다 확인합니다",
            "policy": {"edit": "ask", "build": "ask", "commands": "ask", "web": "ask", "outside": "ask", "other": "ask",
                       "unsandboxed": "ask", **_NEVER}},
    "edits": {"label": "편집 자동 허용", "desc": "대상 폴더 안 수정과 빌드·테스트는 바로, 그 밖의 명령·웹은 확인합니다",
              "policy": dict(DEFAULT_POLICY)},
    "auto": {"label": "자동", "desc": "명령·웹 조사까지 묻지 않고 진행합니다 (폴더 밖 파일·배포·시스템 변경만 확인). 믿을 수 있는 작업에만",
             "policy": {"edit": "allow", "build": "allow", "commands": "allow", "web": "allow", "outside": "ask", "other": "ask",
                        "unsandboxed": "allow", **_NEVER}},
}


# 에이전트 자체 권한 모드 — 편집 자동 허용·모두 묻기에서 어떤 셸 명령을 물을지는 에이전트(Claude Code)가 자기 모드대로 정하고,
# 에이전트가 요청한 것만 사용자에게 묻는다 (툴킷이 명령 문자열을 분류해 허용하지 않는다). 사용자 설정의 거절과 사용자가
# '항상'으로 허락한 규칙만 그대로 쓴다. BEOM_WORKBENCH_PERMISSION_STYLE=toolkit 이면 예전처럼 툴킷 규칙이 정한다 (비교 실험: 묻는 수는 같고, 편집마다 처리기를 거치지 않아 더 빠르다).
CLAUDE_PERMISSION_MODE = {"edits": "acceptEdits", "auto": "auto"}  # 모두 묻기는 기본 모드 (옵션 없음)


def native_permissions(run: dict) -> bool:
    """이 실행의 권한을 에이전트 자체 모드가 정하나 — 편집 자동 허용·모두 묻기·자동 (직접 설정한 규칙은 툴킷 규칙 그대로)."""
    if os.environ.get("BEOM_WORKBENCH_PERMISSION_STYLE", "native") == "toolkit":
        return False
    return mode_of(run.get("policy") or {}) in ("edits", "ask", "auto")


def mode_of(policy: dict) -> str:
    """규칙이 어느 모드와 같은지 — 어느 것과도 다르면 custom. 사용자만 정하는 일(USER_ONLY)은 모드와 상관없이 같은 기준이라 견주지
    않는다 (예전 실행·저장된 기본값에는 'refuse' 로 남아 있다 — 그것 때문에 '사용자 지정'으로 보이면 권한 처리 방식이 바뀐다)."""
    for k, m in PERMISSION_MODES.items():
        if all(policy.get(kind) == v for kind, v in m["policy"].items() if kind not in USER_ONLY):
            return k
    return "custom"


# 정확히 이 줄만 '빌드'로 바로 허용 — 덧붙인 인자는 실행기를 바꿀 수 있다 (go test -exec, yarn dlx, pytest -p 등).
# 그 밖의 줄은 '그 밖의 명령'으로 규칙에 따라 묻는다.
# node 테스트 실행기가 받는 출력·고르기 옵션 (다른 코드를 불러오지 않는 것만)
_NODE_TEST_OPT = (r"(?:--test-isolation=none|--experimental-test-coverage|--enable-source-maps|--test-reporter=[\w-]+"
                  r"|--test-reporter-destination=(?!\S*\.\.)[\w./\-]+|--test-name-pattern=[\w.-]+|--test-concurrency=\d+"
                  r"|--test-coverage-(?:include|exclude)=(?!\S*\.\.)[\w./*\-]+|--test-coverage-(?:lines|branches|functions)=\d+)")
# 대상 폴더 안 가상 환경의 파이썬(.venv\Scripts\python.exe 등)도 같은 실행기다 — 상위 경로(..)로 나가는 것은 아니다
_PY = (r"(?:python3?|py|(?:\.[\\/])?(?!\.\.)(?:[\w.-]+[\\/])*[\w.-]*venv[\\/](?:Scripts|bin)[\\/]python(?:3|\.exe)?)"
       r"(?: -B| -u| -X utf8)*")
# 커버리지 옵션 — 고를 파일·기록 위치만 (따옴표로 감싸도 같다). 기록 위치는 상위 경로(..)로 나가지 않는다
_COV_OPT = (r"(?:\"?--include=[\w./\\*,-]+\"?|\"?--omit=[\w./\\*,-]+\"?|--source=[\w./\\,-]+|--branch|--parallel-mode"
            r"|--data-file=(?!\S*\.\.)[\w./\\-]+|--rcfile=(?:NUL|/dev/null))")
# cargo 에서 출력·대상만 고르는 옵션 (다른 설정 파일을 끼우는 --config 나 상위 폴더의 Cargo.toml 은 아니다)
_CARGO_OPT = (r"(?: (?:-q|--quiet|--release|--offline|--locked|--frozen|--all-targets|--lib|--bins|--tests|--no-fail-fast|--workspace"
              r"|--color(?:=| )(?:never|always|auto)|-j ?\d+|--manifest-path(?:=| )(?:\.[\\/])?(?:[\w-]+[\\/])*Cargo\.toml"
              r"|--(?:test|bin|example) [\w-]+))*"
              # -- 뒤는 테스트 실행 파일에 넘기는 것 — 출력·고르기만
              r"(?: --(?: (?:--nocapture|--quiet|--test-threads=\d+|--include-ignored|--ignored|--exact|--show-output|[\w:]+))+)?")
# TypeScript 타입 검사·빌드, vitest 한 번 실행 — npm test 와 같은 '프로젝트 빌드·테스트' (npx 는 프로젝트에 깔린 것일 때만: _is_build)
_TS_TOOLS = (r"(?:npx )?tsc(?: (?:--noEmit|--pretty(?: false)?|(?:-p|--project) (?!\S*\.\.)[\w./\\-]+))*|"
             r"(?:npx )?vitest (?:run|--run)(?: (?:--reporter(?:=| )[\w-]+|--silent|--passWithNoTests|--run"
             r"|(?!\.\.)(?![\w.\\/-]*[\\/]\.\.)[\w][\w./\\-]*))*|")
BUILD_COMMANDS = re.compile(
    # npm·pnpm·yarn: 출력만 줄이거나 보고·설치 스크립트를 끄는 옵션은 같은 명령이다 (실행하는 것을 바꾸지 않는다)
    # 프로젝트의 관리자(pnpm·yarn·bun — 깔려 있지 않으면 corepack 을 거쳐)로 같은 스크립트를 돌리는 것도 같은 명령이다
    r"^((?:npm (ci|install|test|run (build|test|lint|typecheck))|(?:corepack )?(?:pnpm|yarn) (install|test|build|run (build|test|lint|typecheck))"
    r"|bun (install|test|run (build|test|lint|typecheck)))"
    r"(?: --(?:no-audit|no-fund|silent|prefer-offline|no-progress|ignore-scripts|loglevel=(?:error|warn|silent)))*|"
    # 빌드 스크립트에 출력 위치만 넘기는 옵션 (npm run build -- --outDir .beom/tmp/build) — 다른 코드를 불러오는 옵션(--require 등)이나
    # 테스트 실행기에 넘기는 옵션은 아니다. 경로는 상위(..)로 나가지 않는다
    r"npm run build -- (?:(?:--outDir|--out-dir|--base)(?:=| )(?!\S*\.\.)[\w./\\-]+|--emptyOutDir|--mode [\w-]+)"
    r"(?: (?:(?:--outDir|--out-dir|--base)(?:=| )(?!\S*\.\.)[\w./\\-]+|--emptyOutDir|--mode [\w-]+))*|"
    r"cargo (build|test|check|fmt|clippy)" + _CARGO_OPT + r"|" + _TS_TOOLS + r"go (build|test|vet)( \./\.\.\.)?|(?:mvn|mvnw|mvnw\.cmd|\./mvnw|\.\\mvnw\.cmd)( -q)? (test|package|verify|compile)|(?:gradlew?|gradlew\.bat|\.\\gradlew\.bat) (test|build)|"
    r"\./gradlew (test|build)|pip install -e \.|dotnet (build|test)|"
    # 의존성 설치(requirements 파일·현재 패키지)와 대상 폴더 안 가상 환경 만들기
    r"(?:pip|" + _PY + r" -m pip) install(?: -q| --quiet| -U| --upgrade)* (?:-r requirements[\w.-]*\.txt|-e \.(?:\[[\w,-]+\])?)(?: -q| --quiet)*|"
    r"" + _PY + r" -m venv (?!\S*\.\.)[\w.\\/-]+|"
    # pytest 는 실행기를 바꾸지 않는 인자만 (출력·멈춤·고르기·테스트 파일) — -p(플러그인)·-c·--rootdir 같은 것은 묻는다
    # 파이썬 실행기 옵션 중 실행하는 것을 바꾸지 않는 것(-B 캐시 안 씀 · -u 버퍼 없음 · -X utf8)은 같은 명령이다
    r"(?:" + _PY + r" -m coverage run (?:" + _COV_OPT + r" )*"
    r"-m (?:pytest|unittest)|"
    r"pytest|" + _PY + r" -m pytest|uv run pytest|" + _PY + r" -m unittest)"
    r"(?: (?:-q|-qq|-v|-vv|-x|-s|-rA|-ra|-b|-f|--no-header|--tb=\w+|--maxfail=\d+|-k [\w.]+|discover|-s [\w./\\-]+|-p no:[\w.-]+"
    # 테스트 파일·폴더 (pricing · tests/unit · test_a.py::test_b) — '-' 로 시작하지 않는 경로 낱말만, .. 는 아니다
    r"|[\w./\\-]+\.py(?:::[\w:\[\]-]+)?|(?!\.\.)(?![\w.\\/-]*[\\/]\.\.)(?:\.[\\/])?[\w][\w.\\/-]*))*|"
    r"" + _PY + r" -m coverage (?:report|json|html|xml)(?: -m| " + _COV_OPT + r"| --show-missing| -o (?!\S*\.\.)[\w./\\-]+)*|"
    # Node 내장 테스트 실행기 — 결과·커버리지 출력만 고르는 인자 (--import·--require 처럼 다른 코드를 불러오는 것은 묻는다).
    # 옵션은 --test 앞뒤 어디에 와도 되고, 대상은 테스트 폴더·파일. --test 없이 테스트 파일(*.test.js)을 바로 돌리는 것도 같다
    r"node(?: " + _NODE_TEST_OPT + r")*(?: --test(?: (?:" + _NODE_TEST_OPT + r"|(?!\.\.)(?![\w.\\/-]*[\\/]\.\.)[\w.][\w./\\-]*))*"
    r"|(?: [\w./\\-]+\.test\.[cm]?js)+(?: " + _NODE_TEST_OPT + r")*))\s*$")
# 끝에 붙여 출력만 줄이는 것 — 무엇을 실행하는지는 바꾸지 않는다 (따옴표·다른 연결 기호가 들어가면 떼지 않는다)
OUTPUT_FILTER = re.compile(r"(?:\s*2>&1)?(?:\s*\|\s*(?:Select-Object|select|Select-String|sls|Out-String|Out-Null|head|tail|more)\b"
                           r"[^|;&<>`$()\"'{}@=%]*)+$|\s*2>&1\s*$", re.I)  # 스크립트 블록({ }·@{ })·대입은 떼지 않는다
# 명령마다 새 셸이라 에이전트는 'cd <대상 폴더 안>; 명령' 으로 쓴다 (격리 실행 규칙이 그렇게 시킨다) — 앞의 이동만 떼고 나머지로 판단한다
CD_PREFIX = re.compile(r"^(?:cd|chdir|Set-Location|sl|Push-Location|pushd)\s+(?:-LiteralPath\s+|-Path\s+)?"
                       r"(?:\"([^\"$`;|&<>]*)\"|'([^'$`;|&<>]*)'|([^\s\"'$`;|&<>]+))"
                       r"(?:\s+2>\s*(?:&1|/dev/null|\$null))?\s*(?:;|&&)\s*", re.I)  # 'cd 경로 2>&1 &&' 도 같은 이동
# git push 는 여기서 낱말로 찾지 않고 workbranch.pushes(하위 명령 해석)로 본다 — 'git log --grep push' 를 push 로 잡았다
PUBLISH = re.compile(r"\b(?:npm|pnpm|yarn|bun)\s+publish\b|\bcargo\s+publish\b|\btwine\s+upload\b"
                     r"|\bdocker\s+push\b|\bgh\s+(?:release|pr\s+(?:create|merge)|repo\s+create)\b|\bkubectl\s+apply\b|\bhelm\s+(?:install|upgrade)\b", re.I)
# 시스템·설정 — 레지스트리·예약 작업·서비스, git 설정 바꾸기(훅 경로·fsmonitor 로 앱의 커밋 때 명령을 심을 수 있다)
SYSTEM = re.compile(r"\b(?:setx|reg(?:\.exe)?\s+(?:add|delete|import)|sudo|chmod\s+-R\s+/|systemctl|launchctl|netsh|Set-ExecutionPolicy"
                    r"|schtasks|sc(?:\.exe)?\s+(?:create|config|delete|start|stop)|bcdedit|(?:New|Set|Remove)-ItemProperty|BEOM_WORKBENCH_)\b"
                    r"|HKCU:|HKLM:|Registry::"
                    # macOS — 키체인(로그인 토큰이 여기 있다)·설정 쓰기·보안 설정·예약 작업
                    r"|\bsecurity\s+(?:find|dump|add|delete|import|export|set|unlock)-?\w*|\bdefaults\s+(?:write|delete|import)\b"
                    r"|\bosascript\b|\bxattr\s+-[dwcr]|\b(?:spctl|csrutil|networksetup|dscl|tccutil|nvram|pmset|scutil|systemsetup)\b"
                    r"|\bcrontab\b(?!\s+-l\b)"
                    r"|\bgit(?:\.exe)?\s+(?:-C\s+\S+\s+)?config\s+(?!(?:--get|--get-all|--get-regexp|--list|-l)\b)\S+\s+\S", re.I)
# 대상 폴더 안이라도 에이전트가 쓰면 안 되는 곳 — 에이전트 자신의 권한·훅 설정, git 내부(HEAD·hooks·config)
CONFIG_PATHS = re.compile(r"(^|/)(\.claude|\.git|\.codex|\.gemini|\.cursor)(/|$)|(^|/)\.mcp\.json$", re.I)
CHAINING = re.compile(r"[\n\r&|;`<>]|\$\(|\$\{")
# 검증(wb_port_verify)이 툴킷 홈에 남기는 화면 그림 — 에이전트가 결과를 보도록 읽기만 허용 (.. 로 빠져나가는 경로는 아님)
VERIFY_SHOT = re.compile(r"[\\/]projects[\\/][\w.-]+[\\/]ports[\\/][\w.-]+[\\/]screens[\\/](?:[\w.-]+[\\/])*[\w.-]+\.(?:png|jpe?g|webp)$", re.I)
FILE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
READ_TOOLS = {"Read", "Glob", "Grep", "LS", "NotebookRead"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_MADE: set[str] = set()  # 만들어 둔 실행 폴더 — 화면이 1.5초마다 실행마다 두 번씩 묻는다 (그때마다 mkdir 을 하면 실행 30개에 한 번 갱신마다 60번)


def runs_dir(settings: Settings) -> Path:
    d = settings.home / "runs"
    if str(d) not in _MADE:
        d.mkdir(parents=True, exist_ok=True)
        _MADE.add(str(d))
    return d


def run_dir(settings: Settings, run_id: str) -> Path:
    if not re.fullmatch(r"run_[0-9a-f]{12}", run_id):
        raise ToolError("invalid_request", f"실행 id 형식이 아님: {run_id}")
    return runs_dir(settings) / run_id


def new_run(settings: Settings, meta: dict) -> dict:
    run_id = "run_" + secrets.token_hex(6)
    d = run_dir(settings, run_id)
    (d / "inbox").mkdir(parents=True)
    run = {"id": run_id, "schema": RUN_SCHEMA, "created_at": _now(), "status": "created", "round": 0,
           "policy": {**DEFAULT_POLICY, **(meta.pop("policy", None) or {})}, **meta}
    save_run(settings, run)
    return run


def _retry(fn, tries: int = 40, wait: float = 0.025):
    """Windows 는 다른 프로세스가 읽는 중인 파일을 바꾸거나(replace) 바뀌는 중인 파일을 읽으면 실패한다 — 잠깐 뒤 다시."""
    for i in range(tries):
        try:
            return fn()
        except (PermissionError, json.JSONDecodeError):
            if i == tries - 1:
                raise
            time.sleep(wait)


def load_run(settings: Settings, run_id: str) -> dict:
    f = run_dir(settings, run_id) / "run.json"
    if not f.exists():
        raise ToolError("not_found", f"실행 없음: {run_id}")
    return _retry(lambda: json.loads(f.read_text(encoding="utf-8")))


def save_run(settings: Settings, run: dict) -> None:
    f = run_dir(settings, run["id"]) / "run.json"
    tmp = f.with_name(f"run.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        _retry(lambda: os.replace(tmp, f))
    finally:
        tmp.unlink(missing_ok=True)


class _RunLock:
    """run.json 을 읽고-고치고-쓰는 동안 다른 프로세스(앱·실행기·MCP 서버)가 끼어들지 않게 하는 짧은 잠금."""

    def __init__(self, settings: Settings, run_id: str, timeout: float = 10.0, stale: float = 15.0):
        self.path = run_dir(settings, run_id) / "run.json.lock"
        self.timeout, self.stale = timeout, stale

    def __enter__(self):
        end = time.monotonic() + self.timeout
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > self.stale:
                        self.path.unlink(missing_ok=True)  # 잡은 쪽이 죽었다
                        continue
                except OSError:
                    pass  # 시각을 읽지 못했다 (막 지워짐·잠김) — 쉬지 않고 다시 돌면 시간 제한도 보지 않고 끝없이 돌았다
                if time.monotonic() > end:
                    raise ToolError("timeout", "실행 상태 파일 잠금을 얻지 못함") from None
                time.sleep(0.02)
            except PermissionError:
                if time.monotonic() > end:
                    raise ToolError("timeout", "실행 상태 파일 잠금을 얻지 못함") from None
                time.sleep(0.02)

    def __exit__(self, *exc):
        try:
            self.path.unlink()
        except OSError:
            pass


def update_run(settings: Settings, run_id: str, fn) -> dict:
    """run.json 을 잠근 채로 읽어 fn(run) 으로 고치고 저장한다 — 여러 곳에서 동시에 고쳐도 서로의 변경을 잃지 않는다."""
    with _RunLock(settings, run_id):
        run = load_run(settings, run_id)
        fn(run)
        save_run(settings, run)
        return run


class _Reads(dict):
    """판정이 실행 기록의 어느 칸을 읽었나 기록하는 사본. 통째로 훑으면(keys·items·복사) '*'(전부)."""

    def __init__(self, src: dict):
        super().__init__(src)
        self.read: set[str] = set()

    def __getitem__(self, k):
        self.read.add(k)
        return super().__getitem__(k)

    def get(self, k, default=None):
        self.read.add(k)
        return super().get(k, default)

    def __contains__(self, k):
        self.read.add(k)
        return super().__contains__(k)

    def setdefault(self, k, default=None):
        self.read.add(k)
        return super().setdefault(k, default)

    def _all(self):
        self.read.add("*")

    def keys(self):
        self._all()
        return super().keys()

    def items(self):
        self._all()
        return super().items()

    def values(self):
        self._all()
        return super().values()

    def __iter__(self):
        self._all()
        return super().__iter__()

    def copy(self):
        self._all()
        return dict(super().items())


def _deps_view(run: dict, keys: frozenset) -> str:
    """판정이 읽은 칸들의 지금 값 — 이것이 그대로면 판정 결과도 그대로다."""
    pick = run if "*" in keys else {k: run.get(k) for k in keys}
    return json.dumps(pick, ensure_ascii=False, sort_keys=True, default=str)


def judge(settings, run_id: str, tool: str, tool_input: dict) -> tuple[str | None, tuple[frozenset, str] | None]:
    """allowed_now 와 같은 판정 + 그 판정이 읽은 실행 기록의 칸과 값(deps). 떠 있는 권한 카드는 deps 가 바뀔 때만 다시 판정한다 —
    몇 초마다 다시 판정하지 않는다 (기준이 그대로면 결과도 그대로). 칸 목록을 따로 적어 두지 않고 판정이 실제로 읽은 칸을 쓰므로,
    판정 코드가 새 칸을 읽게 되어도 따라간다. 실행 기록 밖의 사실(시작 때 파일 목록·프로젝트 설정)이 바뀐 것은 보지 않는다."""
    try:
        run = load_run(settings, run_id)
        tr = _Reads(run)
        kind = action_kind(settings, tr, tool, tool_input or {})
        ok = kind if kind not in USER_ONLY and decide(tr, kind) == "allow" else None
        keys = frozenset(tr.read)
        return ok, (keys, _deps_view(run, keys))
    except (ToolError, OSError, ValueError, KeyError):
        return None, None


def deps_changed(run: dict, deps: tuple[frozenset, str] | None) -> bool:
    return deps is None or _deps_view(run, deps[0]) != deps[1]


_LIST: dict[str, tuple[int, dict]] = {}


def list_runs(settings: Settings, copy: bool = True) -> list[dict]:
    """실행 목록 (최근 것 먼저). 화면이 몇 초마다 부르므로 run.json 이 그대로면 지난번 읽은 것을 쓴다.
    도중에 휴지통으로 옮겨진 폴더·쓰는 중인 파일은 건너뛴다 (목록 전체가 실패하지 않게).
    copy=False: 읽기만 하는 쪽(화면 목록)에 캐시의 것을 그대로 준다 — 고치면 안 된다. 실행 기록은 수백 KB 까지 커져서, 1.5초마다
    모든 실행을 통째로 복사하는 일이 화면 갱신 시간의 절반이었다. run.json 이 그대로면 같은 객체가 다시 나온다."""
    rows = []
    try:
        dirs = list(runs_dir(settings).iterdir())
    except FileNotFoundError:  # 도는 중에 폴더가 지워졌다 — 다시 만든다
        _MADE.discard(str(settings.home / "runs"))
        dirs = list(runs_dir(settings).iterdir())
    for d in dirs:
        if not re.fullmatch(r"run_[0-9a-f]{12}", d.name):  # 실행 폴더가 아니다 — 목록의 다른 실행까지 못 열게 하지 않는다
            continue
        f = d / "run.json"
        try:
            st = f.stat()
        except OSError:
            continue
        key = str(f)
        hit = _LIST.get(key)
        if hit and hit[0] == st.st_mtime_ns:
            run = hit[1]
        else:
            try:
                run = _retry(lambda f=f: json.loads(f.read_text(encoding="utf-8")), tries=4)
            except (OSError, json.JSONDecodeError):
                continue
            _LIST[key] = (st.st_mtime_ns, run)
        if not isinstance(run, dict) or run.get("id") != d.name:  # 다른 실행을 복사한 폴더 — 같은 id 가 둘 보이면 엉뚱한 것을 연다
            continue
        rows.append((max(st.st_mtime, _mtime(d)), run))
    rows.sort(key=lambda x: x[0], reverse=True)
    return [json.loads(json.dumps(r)) if copy else r for _, r in rows]  # 부르는 쪽이 고쳐도 캐시는 그대로


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def log(settings: Settings, run_id: str, kind: str, **data) -> None:
    # 실행기와 MCP 서버(다른 프로세스)가 같은 파일에 덧붙인다 — 한 줄을 한 번의 쓰기로 (버퍼를 거치면 긴 줄이 여러 번에
    # 나뉘어 쓰이고 그 사이에 다른 프로세스의 줄이 끼어 둘 다 깨진다)
    line = (json.dumps({"at": _now(), "kind": kind, **data}, ensure_ascii=False) + "\n").encode("utf-8")
    _append(run_dir(settings, run_id) / "events.jsonl", line)


def _append(path: Path, data: bytes) -> None:
    """여러 프로세스가 같은 파일 끝에 덧붙여도 줄이 겹쳐 쓰이지 않게. Windows 의 O_APPEND 는 '끝으로 옮기고 쓰기' 두 단계라
    프로세스끼리 같은 자리에 덮어쓸 수 있다 — '덧붙이기 권한만'으로 열면 운영체제가 한 번에 끝에 붙인다."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                    wintypes.DWORD, wintypes.HANDLE]
        k32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        # FILE_APPEND_DATA | SYNCHRONIZE, 공유 읽기·쓰기·지우기, OPEN_ALWAYS
        h = k32.CreateFileW(str(path), 0x0004 | 0x00100000, 0x7, None, 4, 0x80, None)
        if h and h != ctypes.c_void_p(-1).value:
            try:
                n = wintypes.DWORD()
                if k32.WriteFile(h, data, len(data), ctypes.byref(n), None) and n.value == len(data):
                    return
            finally:
                k32.CloseHandle(h)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def _parse_lines(data: bytes) -> tuple[list[dict], int]:
    """Parse complete JSON lines; returns (events, bytes consumed up to the last newline)."""
    cut = data.rfind(b"\n") + 1  # 쓰는 중인 마지막 줄은 다음에 — 위치는 완성된 줄 끝까지만 옮긴다
    out = []
    for line in data[:cut].splitlines():
        try:
            out.append(json.loads(line.decode("utf-8", "replace")))
        except json.JSONDecodeError:
            continue
    return out, cut


# Whole-file event cache per events.jsonl path. The file is append-only (log() is the only writer), so a later
# call reads only the bytes appended since the last one. Entry: (ino, offset, tail, objs, blob) where offset is
# the byte position after the last complete line, tail the bytes just before it (to detect a rewritten file of
# equal or larger size) and blob a marshal snapshot of objs, so every caller gets its own deep copy cheaply.
_EV_CACHE: dict[str, tuple[int, int, bytes, list, bytes | None]] = {}
_EV_LOCK = threading.Lock()
_EV_TAIL = 64


def events(settings: Settings, run_id: str, offset: int = 0) -> tuple[list[dict], int]:
    f = run_dir(settings, run_id) / "events.jsonl"
    if not f.exists():
        return [], offset
    if offset:
        # Callers that keep their own position already read incrementally.
        with open(f, "rb") as fh:
            fh.seek(offset)
            out, cut = _parse_lines(fh.read())
        return out, offset + cut
    key = str(f)
    with _EV_LOCK:
        ent = _EV_CACHE.get(key)
        try:
            with open(f, "rb") as fh:
                ino = os.fstat(fh.fileno()).st_ino
                size = os.fstat(fh.fileno()).st_size
                if ent is not None:
                    c_ino, c_off, c_tail, objs, blob = ent
                    same = c_ino == ino and size >= c_off
                    if same and c_tail:
                        fh.seek(c_off - len(c_tail))
                        same = fh.read(len(c_tail)) == c_tail
                    if not same:
                        ent = None
                if ent is None:
                    c_off, objs, blob = 0, [], None
                if size > c_off:
                    fh.seek(c_off)
                    new, cut = _parse_lines(fh.read(size - c_off))
                    if cut:
                        objs = objs + new
                        blob = None
                        c_off += cut
                tail = b""
                if c_off:
                    fh.seek(max(0, c_off - _EV_TAIL))
                    tail = fh.read(c_off - max(0, c_off - _EV_TAIL))
        except OSError:
            _EV_CACHE.pop(key, None)
            return [], offset
        if blob is None:
            blob = marshal.dumps(objs)
        if len(_EV_CACHE) > 64 and key not in _EV_CACHE:
            _EV_CACHE.clear()
        _EV_CACHE[key] = (ino, c_off, tail, objs, blob)
    # A fresh deep copy per call: callers may mutate the events they get without touching the cache.
    return marshal.loads(blob), c_off


def tighten(policy: dict, changes: dict) -> dict:
    """에이전트가 바꾸는 규칙 — 더 엄격한 쪽만 받아들인다."""
    out = dict(policy)
    for k, v in changes.items():
        if k in KINDS and v in DECISIONS and STRICTNESS[v] > STRICTNESS[out.get(k, "ask")]:
            out[k] = v
    return out


def _scratch(path: str | None) -> bool:
    """에이전트 자신의 임시 작업 폴더 (Claude Code 는 %TEMP%/claude/… 에 메모·스크립트를 둔다) — 대상 폴더처럼 다룬다.
    macOS·Linux 에서는 판에 따라 $TMPDIR/claude 또는 /tmp/claude-<사용자 번호> 를 쓴다 — 둘 다 (claude 로 시작하는 폴더만)."""
    if not path:
        return False
    if _inside(path, Path(tempfile.gettempdir()) / "claude"):
        return True
    return os.name != "nt" and _posix_claude_tmp(str(path))


def _posix_claude_tmp(path: str) -> bool:
    """/tmp/claude… 아래인가 — /tmp/claude 또는 /tmp/claude-<숫자> 폴더만 (claudette 같은 남의 폴더는 아니다). .. 로 빠져나가면 아니다."""
    m = re.match(r"^(?:/private)?/tmp/(claude(?:-\d+)?)(/.*)?$", path.replace("\\", "/"))
    return bool(m) and ".." not in (m.group(2) or "").split("/")


def _from_git_bash(path: str) -> str:
    """Windows 에서 에이전트가 Git Bash 꼴로 쓴 경로(/d/work/…, /c/Users/…)를 드라이브 경로(D: 의 work/…)로. 그대로 두면
    D: 의 d/work 로 읽혀 기획 기준 폴더를 읽는 'cd /d/work/… && ls' 가 모두 '그 밖의 명령'으로 사용자에게 물었다 (실험: 한 기획에 40번 넘게)."""
    if sys.platform == "win32":
        m = re.match(r"^/([A-Za-z])(?:/(.*))?$", path)
        if m:
            return m.group(1).upper() + ":\\" + (m.group(2) or "").replace("/", "\\")
    return path


def _inside(path: str | None, root: Path) -> bool:
    """path 가 root 안(또는 root 자체)인지. 문자열 앞부분 비교가 아니라 경로 단위 — app 과 app2 를 구분한다."""
    if not path:
        return False
    path = _from_git_bash(str(path))
    try:
        p = Path(path)
        p = (root / p) if not p.is_absolute() else p
        import unicodedata  # macOS 한글 이름은 NFD 일 수 있다 — 같은 폴더를 '밖'으로 보지 않게 모아 쓴 꼴로 맞춘다
        a, b = (unicodedata.normalize("NFC", os.path.normcase(str(x.resolve()))) for x in (p, Path(root)))
        return a == b or a.startswith(b.rstrip("\\/") + os.sep)
    except (OSError, ValueError):
        return False


def shared_target(run: dict, tool: str, tool_input: dict) -> int:
    """편집 도구가 승인 안 된 기존 공통 부품을 고치려 하면 그 부품을 쓰는 파일 수 (아니면 0)."""
    if tool not in FILE_TOOLS:
        return 0
    path = (tool_input or {}).get("file_path") or (tool_input or {}).get("notebook_path")
    root = Path(run["target_root"])
    if not path or not _inside(path, root):
        return 0
    from beom_workbench.core import runner
    try:
        rel = Path(path).resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return 0
    return runner.shared_locked(run).get(rel, 0)


def files_at_start(settings, run: dict) -> set[str] | None:
    """실행을 시작할 때 대상 폴더에 있던 파일들(대상 폴더 기준 경로) — 모르면 None. 사실로만:
    - 시작 전 체크포인트의 파일. 폴더 안의 다른 git 저장소(여러 저장소 작업 공간·별도 작업 폴더)는 체크포인트가 그 저장소의 그때 커밋
      하나로만 남기므로, 그 커밋의 파일 목록을 읽는다 (예전엔 저장소 속 파일을 하나도 몰라 기존 코드를 근거로 든 계획을 돌려보냈다).
    - 실행 중에 들어온 저장소(툴킷이 더한 것·에이전트가 받은 것)는 원격 기본 브랜치의 파일 — 에이전트가 쓴 것이 아니다 (원격에 올리려면
      push 를 사용자가 허락해야 한다).
    체크포인트는 바뀌지 않으므로 실행 폴더에 기억해 둔다 (편집마다 다시 읽지 않게) — 저장소 구성이 바뀌면 다시 읽는다."""
    from beom_workbench.core import checkpoints, tasks
    cid = tasks._start_checkpoint(settings, run)
    if not cid:
        return None
    root = Path(run["target_root"])
    kids = sorted(p.relative_to(root).as_posix() for p in workbranch.child_repos(root) if p.is_relative_to(root))
    cache = run_dir(settings, run["id"]) / "start_files.json"
    try:
        c = json.loads(cache.read_text(encoding="utf-8"))
        if c.get("cid") == cid and c.get("repos") == kids:
            return set(c.get("files") or [])
    except (OSError, ValueError):
        pass
    try:
        out = checkpoints._git(run_dir(settings, run["id"]) / "shadow.git", root, "ls-tree", "-r", cid, check=False).stdout
    except Exception:  # noqa: BLE001
        return None
    files: set[str] = set()
    for ln in out.splitlines():
        meta, _, path = ln.partition("\t")
        parts = meta.split()
        if not path or len(parts) < 3:
            continue
        path = path.strip()
        if parts[0] != "160000":
            files.add(path)
            continue
        sub = workbranch._git(root / path, "ls-tree", "-r", "--name-only", parts[2])
        if sub.returncode == 0:
            files |= {f"{path}/{x.strip()}" for x in sub.stdout.splitlines() if x.strip()}
    have = {f.split("/", 1)[0] for f in files if "/" in f}
    for rel in kids:
        if rel.split("/", 1)[0] in have:
            continue
        top = root / rel
        ref = next((r for r in ("origin/HEAD", "origin/main", "origin/master")
                    if workbranch._git(top, "rev-parse", "-q", "--verify", r).returncode == 0), None)
        if ref:
            sub = workbranch._git(top, "ls-tree", "-r", "--name-only", ref)
            if sub.returncode == 0:
                files |= {f"{rel}/{x.strip()}" for x in sub.stdout.splitlines() if x.strip()}
    try:
        cache.write_text(json.dumps({"cid": cid, "repos": kids, "files": sorted(files)}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return files


def plan_key(plan: dict) -> str:
    """승인한 계획 하나를 가리키는 값 — 승인 시각(없으면 단계·파일의 지문). 다시 내고 다시 승인한 계획은 다른 값이다."""
    if plan.get("approved_at"):
        return str(plan["approved_at"])
    import hashlib
    return hashlib.sha1(json.dumps([[s.get("title"), s.get("files")] for s in plan.get("steps") or []], ensure_ascii=False,
                                   sort_keys=True).encode("utf-8")).hexdigest()[:16]


def existing_ok(run: dict, rel: str) -> bool:
    """계획에 없던 기존 파일 rel 을 사용자가 '지금 승인된 계획' 아래에서 허락했나. 허락은 그때 계획의 범위다 — 기준을 바꿔 새 계획을
    승인하면 앞 계획 때의 허락은 쓰지 않는다 (실험: 기획서를 바꿔 다시 낸 계획에 기존 파일 여럿이 빠졌는데, 앞 계획 때 허락이 남아
    카드 없이 고칠 수 있었다). 어느 계획 아래 허락인지 적히지 않은 예전 기록도 지금 계획의 허락으로 보지 않는다."""
    if rel not in (run.get("existing_approved") or []):
        return False
    return (run.get("existing_approved_plan") or {}).get(rel) == plan_key(run.get("plan") or {})


def unplanned_existing(settings, run: dict, tool: str, tool_input: dict) -> str | None:
    """승인한 계획에 없던 기존 파일을 고치려 하는가 — 그 파일(대상 폴더 기준 경로), 아니면 None.
    기존 코드는 요구사항에 필요한 곳만 고친다 — 계획에 적힌 파일(사용자가 계획 카드에서 본 것)은 묻지 않고, 그 밖의 기존 파일을 고치면
    다른 기능에 영향이 갈 수 있으니 사용자에게 묻는다 (실행마다 '기존 것은 건드리지 말라'고 적지 않아도 앱이 지킨다).
    계획 전·승인 전에는 제품 파일 편집 자체가 막혀 있으므로 보지 않는다. 사용자가 한 번 허락한 파일은 다시 묻지 않는다."""
    if tool not in FILE_TOOLS:
        return None
    plan = run.get("plan") or {}
    if not plan.get("steps") or not plan.get("approved"):
        return None
    path = (tool_input or {}).get("file_path") or (tool_input or {}).get("notebook_path")
    root = Path(run["target_root"])
    if not path or not _inside(path, root):
        return None
    try:
        rel = Path(path).resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return None
    if rel.startswith(".beom/") or existing_ok(run, rel):
        return None
    planned = [str(f).replace("\\", "/").strip().removeprefix("./") for s in plan.get("steps") or [] for f in s.get("files") or [] if f]
    if rel in planned:
        return None
    # 계획에 적은 폴더는 그 아래에 새로 만들 파일의 자리다 — 이미 있는 파일까지 허락하는 것이 아니다. 폴더 한 줄(심지어 저장소 이름
    # 하나)이 그 아래 기존 파일 전부를 카드 없이 고치게 열어 주면, 사용자가 계획 카드에서 본 것과 허락한 범위가 달라진다.
    # 이미 있는 파일은 파일 경로로 적어야 계획의 허락이고, 아니면 아래처럼 사용자에게 묻는다
    before = files_at_start(settings, run)
    if before is None or rel not in before:
        return None  # 새로 만드는 파일·시작 때 없던 파일 — 기존 기능이 쓰던 것이 아니다
    return rel


def decide(run: dict, kind: str) -> str:
    """종류별 규칙으로 허용·물어보기·거절. 'branch' 는 작업 브랜치가 있을 때만 — 새 프로젝트(저장소 아님)나
    사용자가 '새 브랜치에서 작업'을 끈 실행에서는 그 밖의 명령과 같이 본다."""
    if kind == "branch" and not run.get("work_branch"):
        kind = "commands"
    if kind in USER_ONLY:
        # 허용·'항상'은 없다 — 그때마다 묻는다. 거절은 사용자가 직접 고른 것만: schema 1 실행의 'refuse' 는 고를 수 없던 고정값이었다
        v = run["policy"].get(kind)
        return "refuse" if v == "refuse" and int(run.get("schema") or 1) >= 2 else "ask"
    if kind in READ_KINDS and kind not in run["policy"]:
        # 읽기만 하는 일(대상 폴더 밖 파일 읽기·개발 DB 읽기 전용 조회) — 사용자가 따로 정하지 않았으면 모드를 따른다: '모두 묻기'만 묻고
        # 편집 자동 허용·자동은 묻지 않는다. 읽기는 일을 제대로 하는 데 필요하고 아무것도 바꾸지 않는다 (비밀 값 파일·운영 DB 는 따로 막는다)
        return "allow" if kind in (run.get("always_allow") or []) or mode_of(run["policy"]) in ("edits", "auto") else "ask"
    if kind in ("shared", "existing", "db", "db_write"):  # 바꾸는 일은 어느 모드에서도 묻는다 — 사용자가 '항상'(허용)이나 '거절'로 정했을 때만 그대로
        v = run["policy"].get(kind)
        if v not in ("allow", "refuse"):
            v = "allow" if kind in (run.get("always_allow") or []) else "ask"
        return v
    v = run["policy"].get(kind, "ask")
    # 카드에서 '이 프로젝트에서 항상' — 규칙(모드)은 그대로 두고 그 종류만 허용으로 (규칙을 바꾸면 모드가 '사용자 지정'이 되어
    # 에이전트가 자기 권한 모드로 돌지 않고 툴킷 분류로 바뀌었다)
    return "allow" if v == "ask" and kind in (run.get("always_allow") or []) else v


def allow_always(settings, run_id: str, kind: str) -> None:
    """사용자가 카드에서 '항상'을 골랐다 — 그 종류를 이 실행에서 묻지 않는다 (권한 규칙·모드는 바꾸지 않는다).
    사용자만 정하는 일(USER_ONLY)은 '항상'이 없다 — 한 번 허락이 다음 push·병합까지 넘어가지 않게."""
    if kind in USER_ONLY:
        return
    update_run(settings, run_id, lambda r: r.update(always_allow=sorted(set(r.get("always_allow") or []) | {kind})))


def repo_roots(run: dict) -> list[str]:
    """작업 폴더가 저장소의 하위 폴더일 때 그 저장소 맨 위 — 같은 저장소의 다른 폴더는 읽기·저장소 맨 위에서 돌리는 빌드를 묻지 않는다."""
    return [r["repo"] for r in ((run.get("work_branch") or {}).get("repos") or []) if r.get("repo") and (r.get("path") or ".") != "."]


def read_roots(run: dict, settings=None, home=None) -> list[str]:
    """묻지 않고 읽어도 되는 곳 — 대상 폴더를 품은 저장소, 그리고 오픈소스 참고 모드의 원본 (옮길 코드를 읽는 것이 그 모드의 일이다).
    원본이 주소(git URL)면 툴킷이 받아 둔 사본 폴더. 고치기는 그대로 '대상 폴더 밖'으로 묻는다."""
    roots = repo_roots(run)
    if run.get("base_dir") and Path(str(run["base_dir"])).is_dir():  # 기획 기준 폴더 — 읽기만 묻지 않는다
        roots.append(str(Path(str(run["base_dir"])).resolve()))
    if run.get("mode") == "reference" and run.get("source"):
        src = Path(str(run["source"]))
        if src.is_dir():
            roots.append(str(src.resolve()))
        # 툴킷이 고정해 둔 사본 — 지시가 '원본은 여기서 읽는다'고 가리키는 곳이다. 원본이 로컬 폴더여도 사본을 넣는다
        # (실험 183: 원래 위치만 허용해, 사본을 읽으려다 '시스템 변경'으로 막혀 원본을 한 줄도 못 읽고 4라운드를 썼다)
        pid = run.get("source_project_id") or run.get("project_id")
        if settings is not None and pid:
            try:
                from beom_workbench.core import project
                _conn, proj = project.load(settings, pid)  # 연결은 프로세스가 함께 쓴다 — 닫지 않는다 (닫으면 이후 원장 작업이 깨졌다)
                if proj.get("repo_dir") and Path(proj["repo_dir"]).is_dir():
                    roots.append(str(Path(proj["repo_dir"]).resolve()))
            except (ToolError, OSError, ValueError):
                pass
    roots += own_outputs(run, settings.home if settings is not None else home)
    return roots


def own_outputs(run: dict, home=None) -> list[str]:
    """이 실행의 에이전트가 지금 대화에서 남긴 출력 파일 폴더 — 출력이 길면 Claude Code 가 결과를 <대화 폴더>/projects/<폴더>/<세션>/
    tool-results/ 에 저장하고 '이 파일을 읽으라'고 한다. 대화 폴더가 툴킷 홈(agent-home) 아래라 '툴킷 기록'으로, 사용자 홈(~/.claude)이면
    '대상 폴더 밖'으로 분류돼 자기 출력을 다시 읽지 못했다. 이 실행의 세션 것만 — 같은 대화 폴더의 로그인 파일·다른 실행의 기록은 그대로 막는다."""
    sid = str(run.get("session_id") or "")
    if not re.fullmatch(r"[\w-]{8,}", sid):
        return []
    from beom_workbench.core import agenthome
    agent = run.get("agent") or "claude"
    bases = [agenthome.user_home(agent)]
    if home:
        bases.append(Path(str(home)) / "agent-home" / agent)
    out = []
    for b in bases:
        if not b:
            continue
        try:
            out += [str(p.resolve()) for p in (Path(b) / "projects").glob(f"*/{sid}/tool-results") if p.is_dir()]
        except OSError:
            continue
    return out


def action_label(kind: str, tool: str, tool_input: dict, target_root: Path, read_roots: list | tuple = ()) -> str:
    """카드에 적을 말 — 종류(규칙)는 같아도 읽기는 읽기로. 'edit' 규칙은 대상 폴더 안 읽기·같은 저장소 읽기도 따르는데,
    카드에 '대상 폴더 안 파일 수정: Read …' 로 적혀 사람이 무엇을 허락하는지 헷갈렸다."""
    if kind == "edit":
        path = tool_input.get("file_path") or tool_input.get("path") or tool_input.get("notebook_path")
        if tool in READ_TOOLS:
            return "대상 폴더 안 파일 읽기" if not path or _inside(path, target_root) else "같은 저장소·원본 파일 읽기 (대상 폴더 밖)"
        if tool in ("Bash", "PowerShell"):
            cmd = _strip_cd(_unwrap_shell(_strip_cd(str(tool_input.get("command", "")).strip(), target_root)), target_root)
            if _read_only_shell(cmd, target_root):
                return "대상 폴더 안 읽기 (목록·내용·검색 명령)"
            for r in read_roots:
                cmd = _strip_cd(cmd, Path(r))
            if _read_only_shell(cmd, target_root, read_roots):
                return "같은 저장소·원본 읽기 (목록·내용·검색 명령, 대상 폴더 밖)"
    if kind == "commands" and tool in ("Bash", "PowerShell"):
        cmd = str(tool_input.get("command", "")).strip()
        if any(_read_only_shell(_strip_cd(_unwrap_shell(cmd), Path(r)), Path(r)) for r in read_roots):
            return "같은 저장소·원본 읽기 (목록·내용·검색 명령, 대상 폴더 밖)"
    return KINDS.get(kind, kind)


# DB 에 쓰는 명령 — DB 클라이언트·드라이버·마이그레이션 도구를 부르면서 바꾸는 말이 있는 줄 (읽기 조회는 wb_db_query 로 한다).
# 실험: DB 에 없는 공통 코드를 '시드'로 만들어 python sqlite3 로 개발 DB 에 바로 넣었다 — 그 밖의 명령으로 묻는 카드에서는 DB 를 바꾸는
# 일인지 보이지 않았다
DB_CLIENT = re.compile(r"\b(psql|mysql|mariadb|sqlcmd|sqlplus|sqlite3|clickhouse-client|mongosh|redis-cli)\b|sqlite3\.connect|pg8000|"
                       r"psycopg2?|pymysql|mysql\.connector|oracledb|cx_Oracle|\bknex\b|\bprisma\b|\bflyway\b|\bliquibase\b|\balembic\b|"
                       r"manage\.py|\brake\b|\bsequelize\b|\btypeorm\b|\bdrizzle-kit\b", re.I)
DB_WRITE = re.compile(r"\b(insert|update|delete|merge|create|alter|drop|truncate|grant|revoke|executescript|upgrade|migrate|"
                      r"push|seed|db:\w+|deploy|reset)\b", re.I)


def writes_db(cmd: str) -> bool:
    return bool(DB_CLIENT.search(cmd) and DB_WRITE.search(cmd))


SECRET_SCAN_MAX = 2 * 1024 * 1024  # read size per block of the secret scan (memory), not a limit on what is scanned


def secret_content(path) -> bool:
    """파일 내용에 비밀 값(토큰·비밀번호·개인 키·접속 문자열의 비밀번호)이 보이나 — 기록·명령을 가릴 때 쓰는 규칙(mask)과 같은 기준.
    이름이 아니라 내용(사실)으로 본다: 이름만 보면 .mcp.json(토큰)·accounts.local.md(계정) 같은 파일이 빠진다.
    폴더·없는 파일은 볼 수 없어 False (폴더 검색의 출력은 미리 거를 수 없다 — 남는 위험). 큰 파일도 끝까지 본다 — 예전에는 2MB 를 넘으면
    보지 않고 '비밀 없음'으로 통과시켰다. SECRET_SCAN_MAX 씩 나눠 읽어 메모리는 그만큼만 쓴다."""
    try:
        p = Path(str(path))
        if not p.is_file():
            return False
        from beom_workbench.core import mask
        # 확실한 신호만 (guess=False) — 무작위처럼 보이는 문자열 짐작은 기획서의 긴 경로·해시에도 걸려 읽기마다 묻게 했다
        with p.open("r", encoding="utf-8", errors="replace") as fh:
            while True:  # bound: ends at the end of the file
                block = fh.readlines(SECRET_SCAN_MAX)
                if not block:
                    return False
                if any(changed for _, changed in mask.mask_lines(p.as_posix(), [x.rstrip(chr(10)) for x in block], guess=False)):
                    return True
    except (OSError, ValueError):
        return False


def git_tracked(path) -> bool:
    """git 저장소가 추적하는(커밋된) 파일인가 — 팀과 함께 쓰는 파일이다."""
    try:
        p = Path(str(path))
        if not p.is_file():
            return False
        out = workbranch._git(p.parent, "ls-files", "--error-unmatch", "--", p.name)
        return out.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def private_secret(path) -> bool:
    """읽기 전에 물어야 할 비밀 보관 파일인가 — 저장소에 커밋되지 않은(이 PC 에만 있는) 파일이면서 내용에 비밀 값이 보일 때.
    커밋된 파일은 이미 팀에 공유된 것이라 비밀 보관 파일이 아니다 — 내용만 보면 규칙 문서의 '금지 예시'(API_SECRET = \"sk-…\")까지
    걸려 기준 폴더의 문서를 읽을 때마다 물었다. 실제 비밀은 .mcp.json·*.local.md·.env 처럼 커밋하지 않는 파일에 둔다."""
    return not git_tracked(path) and secret_content(path)


def allowed_now(settings, run_id: str, tool: str, tool_input: dict) -> str | None:
    """이 권한 요청이 지금 규칙으로는 묻지 않고 허용되나 — 그 종류(kind), 아니면 None. 카드가 떠 있는 동안 사용자가 규칙을 바꾸면
    (기준 폴더 지정·'항상'·모드) 기다리던 카드를 거두는 데 쓴다 (실행기의 남은 카드 정리와 MCP 서버의 카드 대기가 같은 기준).
    사용자만 정하는 일(USER_ONLY)은 규칙으로 거두지 않는다."""
    return judge(settings, run_id, tool, tool_input)[0]


def action_kind(settings, run: dict, tool: str, tool_input: dict) -> str:
    """에이전트가 하려는 일 하나의 권한 종류 — 권한 처리기(wb_action_approve)·떠 있는 카드 다시 판정(allowed_now)·사전 검사가 모두
    이것 하나로 본다. 기본 분류(classify) 위에, 편집이면 '다른 화면들이 쓰는 기존 공통 부품'(shared)·'승인한 계획에 없던 기존 파일'
    (existing) 을 가린다. 따로 판정하던 탓에, 카드 다시 판정이 이 둘을 모르고 '그냥 편집이라 허용'으로 보고 아무도 답하지 않은 카드를
    거둬 편집이 진행됐다 (실험: 계획에 없던 기존 파일 카드 다섯 장이 5초씩 뒤 스스로 거둬졌다)."""
    kind = classify(tool, tool_input or {}, Path(run["target_root"]), [Path(settings.home)], read_roots=read_roots(run, settings))
    if kind == "edit":
        if shared_target(run, tool, tool_input or {}):
            return "shared"
        if unplanned_existing(settings, run, tool, tool_input or {}):
            return "existing"
    return kind


def classify(tool: str, tool_input: dict, target_root: Path, protected: list[Path], read_roots: list | tuple = ()) -> str:
    """권한 요청을 종류로 나눈다. protected: 툴킷 홈·실행 폴더 — 여기 닿으면 system.
    read_roots: 대상 폴더를 품은 저장소 — 작업 폴더가 저장소의 하위 폴더일 때 같은 저장소의 다른 폴더는 읽기만 묻지 않는다
    (예: api/search 를 고치며 api/goods 를 참고). 고치기는 그대로 '대상 폴더 밖'으로 묻는다."""
    path = tool_input.get("file_path") or tool_input.get("path") or tool_input.get("notebook_path")
    if tool == "Read" and path and VERIFY_SHOT.search(os.path.normpath(str(path))) and ".." not in Path(os.path.normpath(str(path))).parts \
            and any(_inside(path, p) for p in protected):
        return "edit"  # 검증이 찍은 화면 그림을 보기만 — 툴킷 홈의 다른 것(원장·골든·질문함)은 그대로 막는다
    in_read_root = bool(tool in READ_TOOLS and path and any(_inside(path, Path(r)) for r in read_roots))
    # 에이전트 자신의 명령 출력(tool-results — own_outputs 가 돌려주는 폴더)은 그 명령을 돌린 에이전트가 이미 본 결과다 — 다시 읽는다고
    # 새로 드러나는 값이 없으니 비밀 값 내용 검사를 하지 않는다 (실험: 합격 케이스 출력의 'goodsNm': '…' 줄을 비밀 값으로 보고 물었다)
    own_out = in_read_root and any(_inside(path, Path(r)) for r in read_roots if Path(r).name == "tool-results")
    if own_out or (in_read_root and not (not _inside(path, target_root) and private_secret(path))):
        return "edit"  # 원본·같은 저장소·참고 폴더 읽기 — 툴킷이 받아 둔 원본 사본이 툴킷 홈 아래 있어도 읽기만은 된다
    if in_read_root:
        return "outside"  # 참고 폴더여도 내용에 토큰·비밀번호가 보이는 파일은 묻는다 (값이 대화 기록에 남는다)
    if path and any(_inside(path, p) for p in protected) and tool not in READ_TOOLS:
        # 툴킷 기록(원장·질문함·실행 기록)을 고치는 것만 막는다 — 읽기는 위조가 아니다(사람 결정은 쓰기로만 바뀐다). 읽기는 아래 폴더 밖
        # 읽기와 같게 보고, 비밀 값 파일(에이전트 로그인 파일 등)은 이름·내용으로 따로 묻는다
        return "system"
    if tool in FILE_TOOLS:
        if path and CONFIG_PATHS.search(str(path).replace("\\", "/")) and not _scratch(path):
            return "system"
        return "edit" if _inside(path, target_root) or _scratch(path) else "outside"
    if tool in READ_TOOLS:
        if not path or _inside(path, target_root) or _scratch(path):
            return "edit"
        # 대상 폴더 밖 읽기 — 쓰기와 따로 (읽기는 모드를 따른다: decide). 비밀 값이 든 로컬 파일은 쓰기와 같은 '대상 폴더 밖'으로 묻는다
        from beom_workbench.core import classify as _cls
        secret_name = _cls.classify(Path(str(path)).as_posix())[0] == "secret"
        return "outside" if secret_name or private_secret(path) else "outside_read"
    if tool in ("WebFetch", "WebSearch"):
        return "web"
    if tool in ("Bash", "PowerShell"):
        cmd = str(tool_input.get("command", "")).strip()
        if _touches(cmd, protected) and not SYSTEM.search(cmd):
            # 툴킷 홈을 읽기만 하는 명령(목록·내용·검색) — 읽기는 위조가 아니다. 읽기 도구와 같게 폴더 밖 읽기로 본다 (비밀 값이 든 파일은
            # _read_only_shell 이 내용으로 걸러 묻는다). 쓰거나 실행할 수 있는 명령만 아래에서 '시스템'으로 막는다
            ro = _strip_cd(_unwrap_shell(_strip_cd(cmd, target_root)), target_root)
            if _read_only_shell(ro, target_root, [*read_roots, *[str(p) for p in protected]]):
                return "outside_read"
        if _touches(cmd, protected) or SYSTEM.search(cmd):
            return "system"
        if PUBLISH.search(cmd) or workbranch.pushes(cmd):
            return "publish"
        if writes_db(cmd):
            return "db_write"
        cmd = _strip_cd(_unwrap_shell(_strip_cd(cmd, target_root)), target_root)
        # npm.cmd·npx.cmd 는 PowerShell 실행 정책을 피해 같은 프로그램을 부르는 이름이다 — 같은 명령으로 본다
        cmd = re.sub(r"\b(npm|npx|pnpm|yarn)\.cmd\b", r"\1", cmd, flags=re.I)
        # PowerShell 호출 연산자(& "경로" …)는 같은 명령이다 — 떼고 본다 (낱말의 따옴표는 빌드 명령인지 볼 때만 뗀다: _unquote)
        cmd = re.sub(r"^&\s+", "", cmd)
        for r in read_roots:  # 같은 저장소의 맨 위로 옮겨 돌리는 테스트(cd <저장소>; python -m pytest)도 같은 기준으로 본다
            cmd = _strip_cd(cmd, Path(r))
        if workbranch.moves_branch(cmd):
            return "branch"
        if DELETE_CMD.search(cmd) and not _deletes_inside(cmd, target_root):
            return "delete"
        # 이어 붙이기·치환·리다이렉트가 있으면 빌드 명령 뒤에 다른 명령이 숨을 수 있다 — 물어보는 쪽으로.
        # 다만 끝에 붙인 출력 거르기(2>&1 | Select-Object -Last 8)는 떼고 보고, ; · && 로 이은 조각이 하나하나 모두 빌드·확인
        # 명령이면 빌드로 본다 (조각마다 따로 검사 — 거르기 말고 다른 연결이 남아 있으면 그대로 묻는다)
        core = OUTPUT_FILTER.sub("", cmd).strip()
        if _is_build(core, target_root):
            return "build"
        parts = [x.strip() for x in re.split(r"\s*(?:;|&&)\s*", cmd) if x.strip()]
        if len(parts) > 1 and all(_safe_piece(x, target_root) for x in parts) and not _read_only_shell(cmd, target_root):
            return "build"  # 빌드·실행이 섞인 줄 — 읽기만 하는 줄은 아래에서 읽기(edit)로
        # 버전·설치 여부만 보는 명령(node --version; Test-Path …)은 아무것도 바꾸지 않는다 — 묻지 않고 빌드와 같이 둔다
        if _inspect_only(core):
            return "build"
        # 읽기만 하는 셸 명령(목록·내용·검색)은 Read 도구와 같게 — 대상 폴더 안, 또는 읽어도 되는 곳(같은 저장소·참고 원본·기획 기준
        # 폴더)이면 묻지 않는다 (기획·탐색이 묻는 창으로 막히지 않게)
        if _read_only_shell(cmd, target_root, read_roots):
            return "edit"
        # 대상 폴더 안에 폴더 만들기(+ 읽기)뿐인 줄도 편집과 같다
        if parts and all(_mkdir_inside(OUTPUT_FILTER.sub("", x).strip(), target_root) or _read_only_shell(x, target_root) for x in parts) \
                and any(_mkdir_inside(OUTPUT_FILTER.sub("", x).strip(), target_root) for x in parts):
            return "edit"
        return "commands"
    if tool.startswith("mcp__beom-workbench__"):
        return "other" if tool.endswith(("port_approve",)) else "edit"
    return "other"


INSPECT_COMMANDS = re.compile(
    r"^(?:(?:node|npm|npx|pnpm|yarn|bun|deno|python3?|py|pip3?|uv|git|java|javac|dotnet|cargo|rustc|go|gcc|cmake|docker|code)"
    r"(?:\.exe)? (?:--version|-v|-V|version)"
    r"|(?:python3?|py) -m (?:coverage|pytest|pip) --version"
    r"|(?:where(?:\.exe)?|which|command -v|type) [\w.\-]+"
    r"|\(?Get-Command [\w.\-]+(?: -ErrorAction (?:SilentlyContinue|Ignore))?\)?(?:\.(?:Source|Path|Version))?"
    r"|Test-Path (?:-LiteralPath |-Path )?(?:\"[^\"$`;|&<>]*\"|'[^'$`;|&<>]*'|[^\s\"'$`;|&<>]+)"
    r"|\$PSVersionTable(?:\.PSVersion)?|uname(?: -[a-z]+)?|echo \$env:[A-Z_]+)$", re.I)


# 에이전트가 PowerShell 로 한 번 더 감싸 보내는 명령 — 안쪽 명령으로 판단한다 (안에 다른 따옴표가 없을 때만)
SHELL_WRAP = re.compile(r'^(?:powershell|pwsh)(?:\.exe)?(?:\s+-(?:NoProfile|NonInteractive|NoLogo|ExecutionPolicy\s+Bypass))*'
                        r'\s+-(?:Command|c)\s+"([^"`]*)"\s*$', re.I)


# 끝나지 않는 개발 서버·감시 명령 — 앞에서(포그라운드) 돌리면 명령이 돌아오지 않아 라운드가 멈춘다
DEV_SERVER = re.compile(
    r"(?:^|[;&|]\s*)(?:"
    r"(?:npm|pnpm|yarn|bun)(?:\s+run)?\s+(?:dev|start|serve|preview|watch)\b"
    r"|npx\s+(?:vite(?!\s+build)|next\s+dev|serve|http-server|live-server|nodemon|webpack\s+serve)\b"
    r"|vite(?:\.cmd)?(?:\s+(?:dev|serve|preview))?\s*(?:$|[;&|]|--)"
    r"|next\s+dev\b|ng\s+serve\b|webpack(?:-dev-server|\s+serve)\b|nodemon\b|live-server\b|http-server\b"
    r"|(?:python3?|py)\s+-m\s+http\.server\b|uvicorn\s|flask\s+run\b|php\s+-S\b|rails\s+s(?:erver)?\b"
    r"|(?:python3?|py)\s+manage\.py\s+runserver\b|dotnet\s+(?:watch|run)\b(?!.*--no-launch)"
    r")", re.I)
SERVER_HINT = ("개발 서버처럼 끝나지 않는 명령은 앞에서 돌리면 돌아오지 않아 라운드가 멈춥니다. "
               "셸에서 서버를 띄우지 마세요 (띄운 서버는 남습니다). 화면은 wb_screen_shot(url·cmd), 동작 확인은 검증(wb_port_verify 의 "
               "target_cmd·target_url·화면 케이스)으로 하세요 — 툴킷이 서버를 띄우고 확인한 뒤 끝냅니다.")


# Windows 격리(쓰기 제한 토큰)에서는 Node 가 파이프로 자식 프로세스를 띄우지 못한다 (spawn EPERM) — 이름 있는 파이프의
# 기본 권한이 쓰기를 Everyone 에게 주지 않아서다. npm 설치 스크립트·vite·esbuild·node --test 같은 Node 도구가 모두 여기에 걸린다.
NODE_TOOLS = re.compile(r"(?:^|[;&|(]\s*)(?:npm|npx|pnpm|yarn|bun|corepack|node|vite|next|nuxt|astro|webpack|esbuild|rollup|vitest|jest|"
                        r"playwright|ng|turbo|tsx|ts-node)(?:\.cmd|\.exe)?(?=$|[\s;&|)])", re.I)


_TASK_LIKE = [
    ("typecheck", re.compile(r"(?:^|[\s;&|(])(?:npx\s+)?tsc(?:\.cmd)?\b|\bnpm\s+run\s+typecheck\b|\bcargo\s+check\b|\bmypy\b", re.I)),
    ("lint", re.compile(r"\bnpm\s+run\s+lint\b|\beslint\b|\bcargo\s+clippy\b|\bruff\b", re.I)),
    ("build", re.compile(r"\bnpm\s+run\s+build\b|\bcargo\s+build\b|\bgo\s+build\b|\bmvn\b.*\bpackage\b|\bdotnet\s+build\b", re.I)),
    ("test", re.compile(r"\bpytest\b|-m\s+unittest\b|\b(?:npm|pnpm|yarn)\s+(?:run\s+)?test\b|\bvitest\b|\bjest\b|\bmocha\b|"
                        r"\bnode(?:\.exe)?\s+(?:[^;&|]*\s)?--test\b|\bcargo\s+test\b|\bgo\s+test\b|\bmvn\b.*\btest\b|"
                        r"\bgradlew?\b.*\btest\b|\bdotnet\s+test\b", re.I)),
]


def task_like(cmd: str) -> str | None:
    """테스트·타입 검사·빌드·린트를 돌리는 명령이면 그 작업 이름 — 여럿이면 테스트가 먼저 (npm test; tsc → test)."""
    found = [name for name, rx in _TASK_LIKE if rx.search(cmd or "")]
    return "test" if "test" in found else (found[0] if found else None)


def needs_unsandboxed(cmd: str) -> bool:
    """Windows 격리 안에서는 돌지 않는 Node 도구를 쓰는 명령인가. 버전만 보는 것(node --version)은 자식 프로세스가 없어 해당 없다."""
    for seg in re.split(r"[;&|\n]+", cmd or ""):
        seg = seg.strip().lstrip("(").strip()
        if NODE_TOOLS.search(seg) and not re.fullmatch(r"[\w.-]+(?:\.cmd|\.exe)?\s+(?:--version|-v|-V|version)\)?", seg, re.I):
            return True
    return False


def foreground_server(tool_input: dict) -> bool:
    """개발 서버를 백그라운드가 아니라 앞에서 돌리려 하는가 (빌드·테스트 명령의 'build'·'test' 는 해당 없음)."""
    if tool_input.get("run_in_background"):
        return False
    cmd = str(tool_input.get("command") or "")
    return bool(cmd) and bool(DEV_SERVER.search(cmd)) and not re.search(r"(?:^|\s)(?:--help|-h|--version)\b", cmd) \
        and not re.search(r"\bStart-Process\b|\bstart\s+/b\b|&\s*$|\bnohup\b", cmd, re.I)  # 따로 띄우는 것은 돌아온다


# '이 명령은 항상' — 사람이 한 번 허락한 명령의 앞부분(실행기 + 첫 대상)을 기억해 같은 꼴은 다시 묻지 않는다 (Claude Code 의
# 'npm run test:*' 규칙처럼). 한 줄짜리 명령만: 이어 붙이기·치환·리다이렉트가 있거나 인라인 코드(-c·-e)면 기억하지 않는다.
_INLINE = {"-c", "-e", "--eval", "-p", "--print", "-Command", "-EncodedCommand", "/c"}


def command_key(cmd: str, root) -> str:
    """같은 명령의 다른 표기를 하나로 — 허락한 명령과 견줄 때만 쓴다 (돌리는 명령은 그대로).
    대상 폴더 절대 경로·.\\·역슬래시·빈칸 없는 낱말의 따옴표·& 호출 연산자: 'C:\\…\\proj\\.beom\\venv\\Scripts\\python.exe app.py'
    와 '.beom/venv/Scripts/python.exe app.py' 는 같은 명령이다 (실험에서 같은 서버 명령을 표기만 바꿔 두 번 물었다)."""
    s = _unquote(re.sub(r"^&\s+", "", str(cmd or "").strip())).replace("\\", "/")
    for r in {str(Path(root)), str(Path(root).resolve())}:
        s = re.sub(re.escape(r.replace("\\", "/").rstrip("/") + "/"), "", s, flags=re.I)
    s = re.sub(r"(?<![\w.])\./", "", s)
    return " ".join(s.split())


def approved_command(run: dict, cmd: str) -> bool:
    """이 실행에서 사람이 이미 허락한 명령인가 — 표기가 달라도 같은 명령이면."""
    seen = run.get("approved_cmds") or []
    if cmd in seen:
        return True
    key = command_key(cmd, run["target_root"])
    return any(command_key(x, run["target_root"]) == key for x in seen)


def command_rule(cmd: str, root: Path) -> str | None:
    core = OUTPUT_FILTER.sub("", _strip_cd(_unwrap_shell(_strip_cd(str(cmd or "").strip(), root)), root)).strip()
    core = command_key(core.replace("{port}", "0"), root)  # 표기가 달라도 같은 규칙 · 포트 자리는 툴킷이 채운다
    if not core or CHAINING.search(core) or re.search(r"[$`{}()]", core):  # 치환·스크립트 블록이 있으면 기억하지 않는다
        return None
    words = core.split()
    # 코드·명령을 직접 넘기는 옵션(-c·-e·/c·-p …)은 명령 전체에서 본다 — 규칙에 들어가는 낱말만 보면 규칙 뒤 인자에 숨은 것이 통과한다
    # (`cmd /d /c <아무 명령>` 이 규칙 `cmd /d` 로, `pytest -p 플러그인` 이 규칙 `python -m pytest` 로 앞서 허락한 명령과 같게 통과했다)
    inline = {x.lower() for x in _INLINE}
    if any(w in _INLINE or w.lower() in inline for w in words[1:]):
        return None
    out = [words[0]]
    for w in words[1:]:
        out.append(w)
        if w == "-m" or w.startswith("-"):
            continue  # python -m pkg · node --test 처럼 실행기 옵션 다음의 첫 대상까지
        break
    rule = " ".join(out)
    return rule if len(out) >= 2 else None  # 실행기 이름 하나만(python·node)으로는 기억하지 않는다


def matches_rule(run: dict, cmd: str, root: Path) -> bool:
    rule = command_rule(cmd, root)
    stored = run.get("cmd_rules") or []
    return bool(rule) and (rule in stored or rule in {command_key(x, root) for x in stored})


def _unwrap_shell(cmd: str) -> str:
    m = SHELL_WRAP.match(cmd)
    return m.group(1).strip() if m else cmd


def _rel_root(cmd: str, root) -> str:
    """대상 폴더의 절대 경로를 .\\ 로 — 빌드 명령인지 볼 때만 (에이전트가 대상 폴더 안의 venv 파이썬·테스트 폴더를 절대 경로로 쓴다)."""
    for r in {str(Path(root)), str(Path(root).resolve())}:
        for form in {r.rstrip("\\/") + "\\", r.rstrip("\\/").replace("\\", "/") + "/"}:
            cmd = re.sub(re.escape(form), lambda _m: ".\\", cmd, flags=re.I)
        # 대상 폴더 자체 (끝에 구분자 없이 — git -C <대상 폴더> status) — 낱말 끝일 때만 (다른 폴더 이름의 앞부분이 아니게)
        for form in {r.rstrip("\\/"), r.rstrip("\\/").replace("\\", "/")}:
            cmd = re.sub(re.escape(form) + r"""(?=["']?(?:\s|$))""", lambda _m: ".", cmd, flags=re.I)
    return cmd


def _unquote(cmd: str) -> str:
    """빈칸 없는 낱말의 따옴표를 뗀다 — 빌드 명령인지 볼 때만 (".\\.beom\\venv\\Scripts\\python.exe" -m pytest ".\\tests").
    읽기 전용 판정에는 쓰지 않는다 ($p = '경로' 의 따옴표는 문자열이라는 표시다)."""
    return re.sub(r"""(?<![\w=])(["'])([^"'\s;|&<>`$(){}]+)\1""", r"\2", cmd)


def _is_build(core: str, root) -> bool:
    """빌드·테스트 명령인가. npx 는 프로젝트 node_modules/.bin 에 그 도구가 있을 때만 — 없으면 npx 가 같은 이름의 다른 패키지를
    내려받아 돌린다 (npx tsc 는 typescript 가 아닌 'tsc' 패키지)."""
    c = _unquote(_rel_root(core, root))
    if not BUILD_COMMANDS.match(c) or CHAINING.search(core):
        return False
    m = re.match(r"npx (\S+)", c)
    if not m:
        return True
    b = Path(root) / "node_modules" / ".bin"
    return any((b / (m.group(1) + ext)).is_file() for ext in ("", ".cmd", ".ps1"))


def _safe_piece(piece: str, root: Path) -> bool:
    """; · && 로 이은 조각 하나 — 끝의 출력 거르기를 떼고 빌드·확인·읽기만 하는 명령인가.
    (프로젝트 코드를 직접 돌리는 명령은 여기 들지 않는다 — 편집 자동 허용에서는 그 밖의 명령으로 묻는다)"""
    core = OUTPUT_FILTER.sub("", re.sub(r"^&\s+", "", piece.strip())).strip()
    if not core:
        return False
    if _is_build(core, root):
        return True
    return _inspect_only(core) or _read_only_shell(piece, root) or _mkdir_inside(core, root)


_MKDIR = re.compile(r"^(?:mkdir|md|New-Item\s+(?:-ItemType|-Type)\s+Directory)\b(?P<rest>.*)$", re.I)


def _mkdir_inside(cmd: str, root: Path) -> bool:
    """대상 폴더 안에 폴더만 만드는 명령 — 파일 편집과 같은 수준 (에이전트의 '편집 자동 허용'도 폴더 만들기는 편집으로 친다)."""
    m = _MKDIR.match(cmd.strip())
    if not m or re.search(r"[|&;<>`$(){}]", m.group("rest")):
        return False
    words = [w for w in re.findall(r'"[^"]*"|\'[^\']*\'|\S+', m.group("rest"))
             if w.lower() not in ("-force", "-p", "-path", "--parents", "-erroraction", "silentlycontinue")]
    return bool(words) and all(_inside(w.strip("\"'"), root) for w in words)


def _strip_cd(cmd: str, target_root: Path) -> str:
    """'cd <대상 폴더 안>; 나머지' → '나머지'. 대상 폴더 밖으로 가는 이동이면 그대로 둔다 (그 명령은 그대로 묻는다)."""
    m = CD_PREFIX.match(cmd)
    if not m:
        return cmd
    where = next(g for g in m.groups() if g is not None)
    return cmd[m.end():].strip() if _inside(where, target_root) else cmd


def _inspect_only(cmd: str) -> bool:
    """세미콜론·줄바꿈으로 이은 조각이 모두 버전·설치 확인뿐인가. 파이프·리다이렉트·치환이 있으면 아니다."""
    if re.search(r"[|&<>`]|\$\(|\$\{", cmd):
        return False
    parts = [p.strip() for p in re.split(r"[;\n\r]+", cmd) if p.strip()]
    return bool(parts) and all(INSPECT_COMMANDS.match(p) for p in parts)


def _work_base() -> Path:
    """툴킷이 사용자 대신 만드는 작업 폴더의 자리 — runner.user_work_dir 와 같은 규칙 (문서\\beom-workbench, 문서 폴더가 없으면 홈 아래)."""
    docs = Path.home() / "Documents"
    return (docs if docs.is_dir() else Path.home()) / "beom-workbench"


def _strip_work_base(low: str) -> str:
    """명령(소문자·/ 로 바꾼 것)에서 툴킷 작업 폴더 경로를 지운다 — 드라이브(c:/·/c/)·~·$home·%userprofile%·$env:userprofile 표기 모두.
    작업 폴더가 툴킷 홈 안이면(설정으로 홈을 옮긴 경우) 지우지 않는다."""
    base = _work_base()
    try:
        if _inside(str(base), Path(os.environ.get("BEOM_WORKBENCH_HOME") or Path.home() / ".beom-workbench")):
            return low
        rel = base.relative_to(Path.home()).as_posix().lower()  # documents/beom-workbench
    except (ValueError, OSError):
        return low
    home = Path.home().as_posix().lower()  # c:/users/beom
    drive_rest = re.sub(r"^([a-z]):", r"/\1", home)  # /c/users/beom (Git Bash)
    prefixes = [home, drive_rest, "~", "$home", "%userprofile%", "$env:userprofile", "${home}", "$userprofile"]
    alt = "|".join(re.escape(p) for p in prefixes)
    # 뒤에 / 나 경로 끝이 올 때만 (beom-workbench2 같은 다른 폴더는 지우지 않는다)
    return re.sub(rf"(?:{alt})/{re.escape(rel)}(?=/|[\s\"'`;|&)]|$)", " <work> ", low)


def _touches(cmd: str, protected: list[Path]) -> bool:
    """명령이 툴킷 홈(원장·질문함)을 건드리는지 — 슬래시 방향·~·환경 변수 표기까지."""
    low = cmd.lower().replace("\\", "/")
    # 툴킷이 작업 폴더를 두는 자리(문서\beom-workbench\…)는 툴킷 홈이 아니다 — 그 경로만 정확히 지운 뒤 아래 넓은 검사를 한다.
    # 예전엔 'beom…workbench' 글자만 보고 그 작업 폴더의 ls·cat 까지 '툴킷 기록 변경'으로 막았다. 검사를 좁히지 않고(돌려 적은 것도 그대로
    # 잡는다) 사실로 알려진 작업 폴더 경로만 뺀다
    low = _strip_work_base(low)
    # 이어 붙인 문자열('.beom-'+'workbench')·8.3 짧은 이름(BEOM-W~1)으로 돌려 적은 것도
    if ".beom-workbench" in low or "beom_workbench_home" in low or "beom-w~" in low or re.search(r"beom.{0,8}workbench", low):
        return True
    if CONFIG_PATHS.search(re.sub(r"[\"']", " ", low).replace(" ", "/")) and re.search(r"[>]|set-content|out-file|add-content|copy|move|mv |cp |tee", low):
        return True  # .claude/·.git/ 안에 명령으로 쓰기
    for p in protected:
        s = str(p).lower().replace("\\", "/")
        if s in low:
            return True
    return False


DELETE_CMD = re.compile(r"\brm\s+(?:-{1,2}[\w-]+\s+)*(?:-[a-zA-Z]*[rR][a-zA-Z]*\b|--recursive\b)|\brmdir\b|\bRemove-Item\b"
                        r"|\b(?:ri|erase|del|rd|rm)\b[^;&|\n]*(?:-Recurse\b|\s/s\b)", re.I)


# 읽기만 하는 명령 — 명령 자리에 오는 낱말이 모두 여기 있어야 한다 (PowerShell 별칭 포함, 대소문자 무시).
# git 은 넣지 않는다: 저장소 설정(fsmonitor·diff 드라이버)으로 git status 조차 다른 프로그램을 돌릴 수 있다
READ_ONLY_WORDS = {
    "get-childitem", "gci", "ls", "dir", "get-content", "gc", "cat", "type", "select-string", "sls", "select-object", "select",
    "where-object", "where", "?", "sort-object", "sort", "measure-object", "measure", "group-object", "group", "format-table", "ft",
    "format-list", "fl", "format-wide", "out-string", "test-path", "get-item", "gi", "resolve-path", "split-path", "join-path",
    "convertfrom-json", "convertto-json", "get-date", "write-output", "echo", "write-host", "get-filehash", "get-location", "pwd",
    "head", "tail", "wc", "grep", "rg", "findstr", "tree", "file", "stat", "du", "realpath", "basename", "dirname", "true",
    "if", "elseif", "else", "foreach",  # 제어문 자체는 실행이 아니다 — 안의 명령은 따로 검사된다
    # Bash 의 읽기 (Windows 에서 격리를 끄면 Claude 가 Bash 를 쓴다 — PowerShell 읽기만 알아봐 cat·wc·for 반복에도 카드가 떴다)
    "nl", "cut", "uniq", "printf", "comm", "diff", "find", "for", "done", "fi", "test", "[",
}
_SED_PRINT = re.compile(r"""^['"]?(?:\d+(?:,(?:\d+|\$))?|\$|/[^/'"]*/(?:,/[^/'"]*/)?)p['"]?$""")
_RO_BAD = re.compile(r"[>`]|\$\(|@\(|(?<!&)&(?!&)|::|\$env:|\$home\b|(?:^|[\s'\"(])~(?:[\\/]|$)|\\\\\\\\|-(?:delete|exec|execdir|ok)\b|\b(?:iex|icm)\b", re.I)
_RO_SPLIT = re.compile(r"\|\||&&|[|;{}()\n=]")
# 검색 결과를 줄 번호와 함께 찍기만 하는 꼴 — | ForEach-Object { "$($_.LineNumber): $($_.Line)" }. 블록 안이 문자열 하나뿐이고 그 안에
# $_ 와 그 속성만 있을 때만 (다른 변수·하위 식·명령·`는 안 된다). 그 밖의 스크립트 블록은 그대로 묻는다
_FORMAT_EACH = re.compile(r'\s*\|\s*(?:ForEach-Object|foreach|%)\s*\{\s*"(?:[^"$`\\]|\$\(\$_\.\w+\)|\$_\.\w+\b|\$_\b)*"\s*\}', re.I)
_RO_ABS = re.compile(r"(?<![\w$])(?:[A-Za-z]:[\\/][^\s'\"`;|(){}]*|/(?:[\w.-]+/)*[\w.-]+)")


def _read_only_shell(cmd: str, root: Path, also: list | tuple = ()) -> bool:
    """명령 전체가 읽기만 하는가 — 쓰기·실행으로 이어질 수 있는 것(리다이렉트, 하위 식, 호출 연산자, .NET 정적 호출,
    목록에 없는 명령)이 하나라도 있으면 아니다. 절대 경로는 모두 대상 폴더(또는 에이전트 임시 폴더, also: 읽어도 되는 곳 —
    같은 저장소·참고 원본·기획 기준 폴더) 안이어야 한다."""

    def ok(p: str) -> bool:
        # 참고 폴더(also)의 파일이어도 내용에 비밀 값이 보이면 읽기 도구와 같게 묻는다 (cat 으로 돌아가지 않게)
        return _inside(p, root) or _scratch(p) or (any(_inside(p, Path(a)) for a in also) and not private_secret(p))
    cmd = _FORMAT_EACH.sub("", cmd or "")
    # 오류 출력 버리기(2>/dev/null · 2>$null · 2>&1)는 아무것도 쓰지 않는다 — 리다이렉트로 보아 읽기에도 카드가 떴다
    cmd = re.sub(r"\s2>\s*(?:/dev/null|\$null|&1)(?=\s|$|[;|&)])", " ", cmd, flags=re.I)
    if not cmd or len(cmd) > 4000 or _RO_BAD.search(cmd):
        return False
    # 따옴표 안의 | ; ( 는 명령 구분이 아니다 (-Pattern '^(a|b)'). 큰따옴표 안의 $ 는 뒤에 이름·{·( 가 올 때만 변수다 ("^\s*$" 는 글자)
    bare = re.sub(r"'[^']*'|\"(?:[^\"$`\\]|\\.|\$(?![\w{(]))*\"", "''", cmd)
    # 옵션 값의 '='(grep --include=*.ts)는 변수 대입이 아니다 — 쪼개면 '*.ts' 가 모르는 명령으로 보여 기준 폴더 검색까지 물었다
    bare = re.sub(r"(\s--?[A-Za-z][\w-]*)=", r"\1 ", bare)
    for seg in _RO_SPLIT.split(bare):
        seg = seg.strip()
        if re.match(r"''\s*\S", seg) or seg.startswith('"'):  # 남은 "…" 는 $·` 가 든 문자열 — 무엇이 될지 모른다
            return False  # "경로\\프로그램.exe" 인자 — 따옴표로 감싼 실행 파일을 돌리는 명령이다 (문자열 하나만 있는 조각이 아니다)
        if not seg or seg.startswith(("$", "'", '"', "-", "#")) or re.fullmatch(r"[\d.,\s]+", seg):
            continue  # 변수·문자열·인자 조각·숫자 — 명령이 아니다 ($x = 'a' 의 오른쪽도 여기서 다시 본다)
        words = seg.split()
        if words[0] in ("do", "then", "else") and len(words) > 1:  # for … ; do cat "$f"; done — do 뒤의 명령을 본다
            words = words[1:]
        first = words[0].lower().strip("'\"")
        if first == "sed":
            # 줄 범위·패턴 찍기만 (sed -n 10,25p 파일) — -i(제자리 고치기)·w(파일 쓰기) 꼴은 아니다
            if "-n" not in words or any(w.startswith("-i") or w == "--in-place" for w in words) \
                    or not any(_SED_PRINT.match(w) for w in words[1:]):
                return False
            continue
        if first not in READ_ONLY_WORDS:
            return False
        if first in ("sort", "tail", "head") and any(w in ("-o", "--output", "-f", "--follow") for w in words):
            return False
    # 슬래시로 시작하는 낱말 — 맨 루트 '/' 하나(find / …)는 위 정규식에 걸리지 않아 '안쪽 읽기'로 넘어갔고, Windows 의 Git Bash 경로
    # (/c/Users/…)는 PowerShell 옵션(/s)으로 보고 건너뛰어 집 폴더 전체를 훑는 명령이 '대상 폴더 안 읽기' 카드로 나갔다 (전체 기능 시험 164)
    for tok in re.findall(r"""(?:(?<=[\s'"=(])|^)(/[^\s'"`;|&()]*)""", cmd):
        if tok == "/":
            return False
        drive = re.match(r"^/([A-Za-z])(/.*)$", tok)  # /c/… 꼴만 — /s · /i 같은 옵션 한 글자는 드라이브가 아니다
        if drive and sys.platform == "win32":
            win = drive.group(1).upper() + ":\\" + (drive.group(2) or "/").lstrip("/").replace("/", "\\")
            if not ok(win):
                return False
        elif sys.platform == "win32" and tok.count("/") >= 2 and not tok.startswith("//"):
            return False  # /usr/bin · /proc/1 — Git Bash 의 맨 위 폴더들, 대상 폴더가 아니다
    for m in _RO_ABS.finditer(cmd):
        path = m.group(0).rstrip(".,")
        if path.startswith("/") and sys.platform == "win32":
            continue  # PowerShell 안의 /옵션 따위 — Windows 경로가 아니다 (Git Bash 경로는 위에서 따로 본다)
        if not ok(path):
            return False
    # 위 검사는 절대 경로만 본다 — 드라이브·루트로 시작하지 않는 경로는 걸리지 않아 `cat ../../.ssh/config` 같은 명령이 '대상 폴더 안 읽기'로
    # 카드 없이 통과했다 (같은 경로를 읽기 도구로 읽으면 대상 폴더 밖이라 묻는다 — 셸이 더 넓었다). 대상 폴더 안이라고 말할 수 없는 것은 묻는다:
    # %VAR% (무엇으로 풀리는지 모른다) · UNC (\\host\share, //host/share — 네트워크 공유) · '..' 로 나가는 상대 경로
    if re.search(r"%\w+%", cmd) or re.search(r"""(?:(?<=[\s'"=(])|^)(?:\\\\|//)[^\\/\s'"]+[\\/][^\\/\s'"]""", cmd):
        return False
    for w in re.findall(r"""[^\s'"`;|&()=]+""", cmd):
        if re.search(r"(?:^|[\\/])\.\.(?:[\\/]|$)", w) and not ok(str((root / w.replace("\\", "/")).resolve())):
            return False
    return True


def _deletes_inside(cmd: str, root: Path) -> bool:
    """명령을 ; && || | 줄바꿈으로 나눠 지우는 조각만 본다 — 그 조각이 지우는 경로가 모두 대상 폴더 안이면 안쪽 정리다.
    (앞뒤에 다른 명령이 이어져 있다고 대상 폴더 안 임시 폴더 정리까지 '밖 삭제'로 막지 않게. 변수·와일드카드는 알 수 없어 밖으로 본다.)"""
    segs = [x.strip() for x in re.split(r"[;\n\r|]+|&&", cmd) if x.strip()]
    dels = [x[DELETE_CMD.search(x).start():] for x in segs if DELETE_CMD.search(x)]
    return bool(dels) and all(_cmd_inside(x, root) for x in dels)


def _cmd_inside(cmd: str, root: Path) -> bool:
    try:
        parts = shlex.split(cmd, posix=os.name != "nt")
    except ValueError:
        return False
    paths = [p for p in parts[1:] if not p.startswith("-") and p.lower() not in ("/s", "/q")]
    if any(re.search(r"[$`]|%\w+%", p) for p in paths):
        return False  # 변수·치환 — 실제로 무엇을 지울지 모른다

    def ok(p: str) -> bool:
        if re.search(r"[*?]", p):  # 와일드카드는 그 앞 폴더가 대상 폴더 '안쪽'(대상 폴더 자체는 아님)일 때만
            head = re.split(r"[*?]", p, 1)[0]
            base = head.rstrip("\\/") if head.endswith(("\\", "/")) else str(Path(head).parent) if head else ""
            if base in ("", ".") or not _inside(base, root):
                return False
            full = Path(base) if Path(base).is_absolute() else root / base
            return os.path.normcase(str(full.resolve())) != os.path.normcase(str(root.resolve()))
        return _inside(p, root)
    return bool(paths) and all(ok(p) for p in paths)


# ---------------------------------------------------------------- 질문함

def ask(settings: Settings, run_id: str, kind: str, payload: dict, timeout: float = 24 * 3600, poll: float = 0.5) -> dict:
    """사람에게 묻고 답을 기다린다. kind: permission | question.
    timeout 이 지나도 답이 없으면 묻던 쪽(에이전트 도구 호출 — 그 CLI 의 도구 시간 한도가 있다)만 기다림을 멈춘다: 카드는 닫지 않고 거절로
    적지도 않는다. 답은 사람이 정한다 — 나중에 온 답은 실행기가 받아 다음 라운드에 그대로 적용한다 (runner._settle_orphans)."""
    rid = secrets.token_hex(6)
    d = run_dir(settings, run_id) / "inbox"
    req = {"id": rid, "kind": kind, "at": _now(), **payload}
    (d / f"{rid}.json").write_text(json.dumps(req, ensure_ascii=False, indent=2), encoding="utf-8")
    # 누가 물었나 — 에이전트의 질문(빈 값)·툴킷의 질문(사용량 등)·사람 단계. 리뷰·결정 관문은 에이전트가 물은 질문의 답만 센다
    origin = payload.get("origin") or ("step" if payload.get("step") else "")
    log(settings, run_id, "ask", id=rid, ask_kind=kind, summary=payload.get("summary") or payload.get("question"),
        **({"permission_kind": payload["permission_kind"]} if payload.get("permission_kind") else {}),
        **({"origin": origin} if origin else {}))
    ans_f = d / f"{rid}.answer.json"
    end = time.monotonic() + timeout
    # 권한 카드를 기다리는 동안 사용자가 규칙을 바꾸면(기준 폴더 지정·'항상'·모드·계획 승인) 지금 규칙으로 다시 판정해 거둔다 — 사람이
    # 대신 누르는 것이 아니라 사용자가 정한 규칙이 답한다. 판정이 읽은 칸이 바뀐 때(judge 의 deps)만 다시 판정한다: 카드를 띄울 때 이미 판정했고, 기준이
    # 그대로면 결과도 그대로다. 같은 판정을 실행기가 끝난 라운드의 남은 카드에도 쓴다 (judge)
    rechecks = kind == "permission" and payload.get("tool") and not str(payload["tool"]).startswith("mcp:")
    run_f = run_dir(settings, run_id) / "run.json"
    seen_mtime, deps = _mtime(run_f), None
    if rechecks:
        _, deps = judge(settings, run_id, str(payload["tool"]), payload.get("input") or {})  # 카드를 띄운 판정이 읽은 칸
    while time.monotonic() < end:
        if rechecks and not ans_f.exists() and _mtime(run_f) != seen_mtime:  # run.json 이 바뀌었을 때만 본다
            seen_mtime = _mtime(run_f)
            try:
                changed = deps_changed(load_run(settings, run_id), deps)
            except (ToolError, OSError, ValueError):
                changed = False
            if changed:  # 판정이 읽은 칸이 바뀌었다 — 그때만 다시 판정한다
                now, deps = judge(settings, run_id, str(payload["tool"]), payload.get("input") or {})
                if now:
                    # 규칙 판정은 편집 직전 확인(계획 순서 — 계획 승인 전의 제품 파일·승인 안 된 공통 부품)을 보지 않는다. 카드를 기다리는 사이 계획
                    # 승인이 풀렸는데 규칙만으로 허용해 버리면 그 확인을 건너뛴다 — 확인에 걸리면 자동으로 거두지 않고 사람의 답을 기다린다
                    try:
                        from beom_workbench import hookgate
                        if hookgate.verdict(load_run(settings, run_id), str(payload["tool"]), payload.get("input") or {}):
                            now = None
                    except Exception:  # noqa: BLE001 — 확인하지 못하면 자동으로 허용하지 않는다
                        now = None
                if now and (d / f"{rid}.json").exists():
                    (d / f"{rid}.json").unlink(missing_ok=True)
                    log(settings, run_id, "withdrawn", id=rid, why="지금 규칙으로 허용됨", permission_kind=now)
                    return {"allow": True, "by_rule": True}
        if ans_f.exists():
            ans = take_answer(ans_f)
            if ans is None:
                if not (d / f"{rid}.json").exists():  # 실행기가 먼저 받아 갔다 (이 MCP 서버가 늦게 깨어남)
                    return {"timeout": True, "taken": True}
                time.sleep(poll)
                continue
            (d / f"{rid}.json").unlink(missing_ok=True)
            # via: 이 답을 어디서 받았는지 — 툴킷 코드가 정한다 (답 파일 내용이 아니다: 위조한 답에 timeout·by_rule 을 적어도 그대로 믿지 않게)
            log(settings, run_id, "answer", id=rid, answer=ans, via="file")
            return ans
        time.sleep(poll)
    # the card stays open for the person; only this wait ends (not a refusal, not 'no answer' recorded as an answer)
    log(settings, run_id, "note", tone="warn",
        text=f"질문·권한 카드에 {int(timeout // 3600) or 1}시간 넘게 답이 없어 에이전트는 기다림을 멈췄습니다. 카드는 그대로 열려 있고, "
             "답하시면 다음 라운드에 그대로 반영됩니다")
    return {"timeout": True, "open": True}


def take_answer(f: Path) -> dict | None:
    """답 파일을 한쪽만 가져가게 — 이름을 바꿔(원자적) 차지한 쪽이 읽고 지운다. 다른 쪽이 먼저 가져갔거나 쓰는 중이면 None."""
    mine = f.with_name(f"{f.name}.{os.getpid()}.{secrets.token_hex(3)}.taken")
    try:
        os.replace(f, mine)
    except OSError:
        return None
    try:
        return json.loads(mine.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        try:
            os.replace(mine, f)  # 아직 쓰는 중이던 답 — 되돌려 둔다
        except OSError:
            pass
        return None
    finally:
        mine.unlink(missing_ok=True)


def pending(settings: Settings, run_id: str) -> list[dict]:
    d = run_dir(settings, run_id) / "inbox"
    out = []
    for f in sorted(d.glob("*.json")):
        if f.name.endswith(".answer.json"):
            continue
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def answer(settings: Settings, run_id: str, request_id: str, data: dict) -> None:
    if not re.fullmatch(r"[0-9a-f]{12}", request_id):
        raise ToolError("invalid_request", "요청 id 형식이 아님")
    d = run_dir(settings, run_id) / "inbox"
    if not (d / f"{request_id}.json").exists():
        raise ToolError("not_found", "이미 답했거나 없는 요청")
    tmp = d / f"{request_id}.answer.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, d / f"{request_id}.answer.json")


# ---------------------------------------------------------------- MCP 서버가 대신 실행하는 명령

def _norm_cmd(c: str) -> str:
    return " ".join(str(c).strip().lstrip("$").split())


def planned_command(run: dict, cmd: str) -> bool:
    """사람이 승인한 계획에 그대로 적혀 있던 명령인가 — 승인할 때 본 명령은 실행할 때 다시 묻지 않는다.
    (규칙상 '거절'인 종류는 계획에 있어도 거절한다 — 호출하는 쪽에서 먼저 거른다.)"""
    plan = run.get("plan") or {}
    if not plan.get("approved") or not cmd:
        return False
    want = _norm_cmd(cmd)
    return any(_norm_cmd(c) == want for st in plan.get("steps") or [] for c in st.get("commands") or [])


def gate_commands(settings: Settings, commands: dict[str, str | None]) -> None:
    """자동 실행 중에 에이전트가 MCP 도구(캡처·검증·커버리지)로 넘긴 명령을 규칙대로 거른다.

    이 명령들은 MCP 서버 프로세스에서 돌아 에이전트 쪽 샌드박스·권한 확인을 거치지 않는다. 그래서 여기서 같은 규칙
    (build 허용 · 그 밖은 물어보기 · 시스템/게시는 거절)을 적용하고, 사람이 허용한 명령 문자열은 이 실행 동안 기억한다.
    자동 실행 밖(사람이 직접 CLI·대화로 돌릴 때)은 대상이 아니다.
    """
    run_id = os.environ.get("BEOM_WORKBENCH_RUN")
    if not run_id:
        return
    run = load_run(settings, run_id)
    todo = []
    for field, cmd in commands.items():
        if not cmd or approved_command(run, cmd):
            continue
        kind = classify("Bash", {"command": cmd}, Path(run["target_root"]), [settings.home], read_roots=read_roots(run, settings))
        decision = decide(run, kind)
        if decision == "ask" and kind == "commands" and matches_rule(run, cmd, run["target_root"]):
            # '이 명령은 항상'으로 기억한 꼴 — 에이전트가 셸로 돌릴 때와 같은 규칙
            log(settings, run_id, "permission", tool=f"mcp:{field}", permission_kind=kind, decision="allow", why="cmd_rule")
            continue
        if decision == "ask" and planned_command(run, cmd):
            decision = "allow"  # 승인한 계획에 있던 명령
            log(settings, run_id, "permission", tool=f"mcp:{field}", permission_kind=kind, decision="allow", why="approved_plan")
            continue
        log(settings, run_id, "permission", tool=f"mcp:{field}", permission_kind=kind, decision=decision)
        if decision != "allow" and decision != "ask":
            raise ToolError("denied", f"{field} 명령이 규칙상 허용되지 않음 ({KINDS.get(kind, kind)}): {cmd[:200]}",
                            recovery="다른 방법을 쓰거나 wb_person_ask 로 사용자에게 이유와 함께 묻는다")
        todo.append((field, cmd, kind, decision))
    asks = [t for t in todo if t[3] == "ask"]
    if asks:  # 한 번의 도구 호출에 들어 있는 명령은 카드 하나로 묻는다
        cmds = [c for _, c, _, _ in asks]
        rule = command_rule(cmds[0], run["target_root"]) if len(cmds) == 1 and asks[0][2] == "commands" else None
        ans = ask(settings, run_id, "permission", {
            "summary": "검증 도구가 실행할 명령: " + " / ".join(f"{f}: {c[:200]}" for f, c, _, _ in asks),
            "tool": "mcp:" + ",".join(f for f, _, _, _ in asks), "input": {"command": cmds[0], "commands": cmds},
            "permission_kind": asks[0][2], **({"rule": rule} if rule else {})})
        if not ans.get("allow"):
            raise ToolError("denied", "사용자가 명령 실행을 거절함: " + " / ".join(c[:120] for c in cmds),
                            recovery="다른 방법을 쓰거나 wb_person_ask 로 사용자에게 이유와 함께 묻는다")
    new = [c for _, c, _, d in todo if d == "ask"]  # 규칙이 허용한 명령은 기억하지 않는다 — 나중에 규칙을 조이면 다시 거른다
    if new:
        update_run(settings, run_id, lambda r: r.update(approved_cmds=list(dict.fromkeys((r.get("approved_cmds") or []) + new))))
