"""환경 점검 — 엔진 설치 여부·버전과 설치 안내. 분석 대상 언어를 주면 그 언어에 필요한 것만 본다."""
from __future__ import annotations

import shutil
import subprocess

from beom_workbench.adapters import git
from beom_workbench.adapters.astgrep import AstGrep
from beom_workbench.adapters.cbm import CodebaseMemory


def _cbm_version(settings) -> str | None:
    cbm = CodebaseMemory(settings)
    cbm.forget_refusals()  # the doctor re-checks from scratch — a folder permission the person fixed is tried again
    try:
        from beom_workbench.core import designlint
        designlint.forget_failure(settings)  # and a detector install that failed (network, npm) is tried again
    except Exception:  # noqa: BLE001
        pass
    return cbm.version()
from beom_workbench.adapters.lsp import language_available
from beom_workbench.config import Settings
from beom_workbench.core import container, runtime
from beom_workbench.core.levels import LSP_LANGUAGES
from beom_workbench.core import procjob  # long or cold commands: no clock, judged by activity

INSTALL_HINTS = {
    "git": ("xcode-select --install (macOS — 명령줄 도구에 git 이 들어 있다)" if __import__("sys").platform == "darwin"
            else "https://git-scm.com/downloads"),
    "codebase-memory-mcp": "https://github.com/DeusData/codebase-memory-mcp/releases 에서 OS 별 압축 파일(zip·tar.gz) → <home>/bin 에 배치 (checksums.txt 로 검증)",
    "ast-grep": "beom-workbench setup --apply ast-grep  (툴킷과 함께 설치되는 ast-grep-cli — 다시 넣기)",
    "lsp:rust": "rustup component add rust-analyzer",
    "lsp:typescript": "Node.js 설치 (typescript-language-server 는 multilspy 가 자동 설치)",
    "lsp:javascript": "Node.js 설치",
    "lsp:python": "multilspy 의존성(jedi-language-server)으로 설치됨",
    "lsp:go": "go install golang.org/x/tools/gopls@latest",
    "lsp:java": "JDK 17+ 설치 (jdtls 는 multilspy 가 자동 설치, EPL-2.0 — 외부 프로세스로만 사용)",
    "lsp:csharp": ".NET SDK 설치",
    "lsp:ruby": "Ruby 설치 (gem install solargraph)",
    "lsp:kotlin": "JDK 설치",
    "lsp:dart": "Dart SDK 설치",
    "lsp:cpp": "clangd 설치 (LLVM)",
    "lsp:c": "clangd 설치 (LLVM)",
    "docker": "격리 실행에 필요 — setup --apply sandbox (WSL 에 Docker Engine, Apache-2.0) 또는 네이티브 docker",
    "joern": "setup --apply joern (앱의 도구 → 필수 도구 [설치]) — 이 PC 용 joern-cli-<os>-<cpu>.zip 을 sha512 로 확인해 <home>/engines/joern-cli 로, "
             "JDK 21 이 없으면 툴킷 폴더에 함께 받는다",
}


def _version(cmd: list[str]) -> str | None:
    if not shutil.which(cmd[0]):
        return None
    try:
        proc = procjob.run_live(cmd)
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = (proc.stdout or proc.stderr).decode("utf-8", "replace").strip().splitlines()
    return text[0] if text and proc.returncode == 0 else None


def _integration() -> dict:
    from beom_workbench.core import integration

    st = integration.status()
    todo = [k for k in ("skill", "mcp") if st[k]["state"] in ("missing", "outdated")]
    if todo:
        st["fix"] = "beom-workbench setup --apply " + " ".join("skill" if k == "skill" else "mcp-register" for k in todo)
    return st


def run(settings: Settings, languages: list[str] | None = None) -> dict:
    from beom_workbench.adapters.joern import Joern

    checks = {
        "git": git.version(),
        "codebase-memory-mcp": _cbm_version(settings),
        "ast-grep": AstGrep(settings).version(),
        "joern": Joern(settings.home).version(),
        "docker": _version(["docker", "--version"]),
    }
    required = ["git", "codebase-memory-mcp", "ast-grep", "joern"]  # 툴킷이 쓰는 분석 엔진은 모두 필수 (앱의 [설치] 와 같게)
    langs = sorted(set(languages) if languages else LSP_LANGUAGES)
    lsp = {}
    for lang in langs:
        ok, reason = language_available(lang)
        lsp[lang] = {"ok": ok, "reason": reason}
    missing = [name for name in required if not checks[name]]
    hints = {name: INSTALL_HINTS[name] for name in missing}
    for lang, info in lsp.items():
        if not info["ok"] and f"lsp:{lang}" in INSTALL_HINTS:
            hints[f"lsp:{lang}"] = INSTALL_HINTS[f"lsp:{lang}"]
    return {
        "home": str(settings.home),
        "engines": checks,
        "lsp": lsp,
        "required_missing": missing,
        "ready": not missing,
        "install_hints": hints,
        "integration": _integration(),
        "runtime": {"docker_daemon": runtime.docker_available(),
                    "container_engine": (lambda e: e.label if e else None)(container.detect()),
                    "note": "L3: 커버리지 리포트 적재(runtime-ingest)는 항상 가능. 직접 실행(runtime-run)은 Docker 데몬이 있으면 "
                            "네트워크 차단 컨테이너, 없으면 trusted 저장소만 로컬 임시 사본에서"},
        "license": "내장 스캐너(SPDX 헤더·라이선스 문구·매니페스트). 의존성 라이선스·정밀 텍스트 비교가 필요하면 ScanCode 를 별도 설치",
        "notes": {"joern": "L2 데이터 흐름. JDK 21+ (BEOM_WORKBENCH_JAVA_HOME · ~/.jdks · 툴킷이 받은 JDK 순으로 찾음). "
                           "저장소마다 처음 CPG 생성이 오래 걸림(1만 줄 Java 약 15분) — dataflow --build-only 로 미리 생성"},
    }
