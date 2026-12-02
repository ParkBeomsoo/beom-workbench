"""화면을 예쁘게 만드는 일은 디자인 스킬에 맡긴다 — 툴킷은 에이전트 환경에 실제로 설치된 디자인 스킬을 찾아 알려 주고, 지침을 건넨다.

툴킷은 에이전트를 '--disable-slash-commands' 로 띄운다 (요청마다 사용자 스킬 목록 2만 토큰 남짓이 붙지 않게). 그래서 사용자가
frontend-design 같은 디자인 스킬을 설치해 두어도 에이전트는 그 존재를 몰랐고, 툴킷 규칙 글의 예시(도서 앱의 책등 목록 등)로
디자인을 정해 같은 분야의 요청마다 같은 화면이 나왔다 (실험). 이제 화면 디자인이 필요한 실행에만 설치된 디자인 스킬을 알려 주고
(라운드 지시의 [디자인 도구] 줄), 에이전트가 wb_design_skill 로 그 지침을 받아 시안·화면을 만든다. 무엇이 디자인 스킬인지는
스킬이 스스로 적은 이름·설명으로만 본다 (툴킷이 특정 스킬 이름을 알지 않는다).

BEOM_WORKBENCH_DESIGN_SKILL: 쓸 디자인 스킬 폴더(SKILL.md 가 든 곳)를 하나로 정한다 — 여러 스킬을 견주는 실험이나 사용자가 고른 스킬.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

# 스킬이 스스로 적은 설명에 이런 말이 있으면 화면(UI) 디자인 스킬로 본다 — 고르는 것은 에이전트다. '화면'·'design' 만으로는 보지 않는다
# (화면 기획서를 쓰는 스킬, 그림·포스터를 만드는 스킬이 함께 잡혔다)
_DESIGN = re.compile(r"front-?end|user interface|\bui\b|\bux\b|web design|interface design|design system|ui 디자인|화면 디자인", re.I)
_MAX_FILE = 200_000


def _frontmatter(text: str) -> dict:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    out = {}
    for line in (m.group(1).splitlines() if m else []):
        k, sep, v = line.partition(":")
        if sep and k.strip() in ("name", "description"):
            out[k.strip()] = v.strip().strip("\"'")
    return out


def _skill_dirs(base: Path) -> list[Path]:
    """SKILL.md 가 든 폴더 — base 아래 두 단계까지 (플러그인은 skills/<이름>/SKILL.md)."""
    if not base.is_dir():
        return []
    found = []
    for f in list(base.glob("SKILL.md")) + list(base.glob("*/SKILL.md")) + list(base.glob("*/*/SKILL.md")) + list(base.glob("*/*/*/SKILL.md")):
        rel = f.parent.relative_to(base).parts
        if any(p.startswith(".") for p in rel):
            continue  # 휴지통(.trash)·숨김 폴더 — 지운 스킬이다
        if f.is_file() and f.parent not in found:
            found.append(f.parent)
    return found


def _plugin_roots(o_home: Path, u_home: Path | None = None) -> list[Path]:
    """에이전트 환경에 설치되고 켜진 플러그인의 폴더. 툴킷 환경에는 설치 목록만 옮겨 오고 파일은 받지 않는다 — 그 자리에 파일이 없으면
    사용자 환경의 같은 자리를 본다 (실험: 목록엔 frontend-design 이 있었지만 파일이 없어 에이전트가 쓸 수 없었다)."""
    try:
        installed = json.loads((o_home / "plugins" / "installed_plugins.json").read_text(encoding="utf-8")).get("plugins") or {}
    except (OSError, ValueError):
        return []
    try:
        enabled = json.loads((o_home / "settings.json").read_text(encoding="utf-8")).get("enabledPlugins") or {}
    except (OSError, ValueError):
        enabled = {}
    roots = []
    for key, entries in installed.items():
        if enabled and enabled.get(key) is False:
            continue
        for e in entries if isinstance(entries, list) else []:
            p = Path(str(e.get("installPath") or ""))
            if not p.is_dir() and u_home is not None:
                try:
                    p = u_home / p.relative_to(o_home)
                except ValueError:
                    pass
            if p.is_dir():
                roots.append(p)
    return roots


def find(settings, run: dict | None = None, agent_id: str = "claude") -> list[dict]:
    """쓸 수 있는 디자인 스킬 — [{name, description, path}]. 지정한 스킬(BEOM_WORKBENCH_DESIGN_SKILL)이 있으면 그것 하나."""
    pinned = os.environ.get("BEOM_WORKBENCH_DESIGN_SKILL", "").strip()
    if pinned:  # 여러 개면 경로 구분자(Windows ';', 그 밖 ':')로 — 방향을 잡는 스킬과 다듬는 스킬을 함께 쓸 때
        out = []
        for one in [x.strip() for x in pinned.split(os.pathsep) if x.strip()]:
            dirs = _skill_dirs(Path(one))
            if dirs:
                e = _entry(dirs[0])
                if e and e["name"] not in {x["name"] for x in out}:
                    out.append(e)
        return out
    from beom_workbench.core import agenthome
    o_home = agenthome.home(settings, agent_id, run)
    if o_home is None:
        return []
    dirs = _skill_dirs(o_home / "skills")
    for root in _plugin_roots(o_home, agenthome.user_home(agent_id)):
        dirs += [d for d in _skill_dirs(root / "skills") if d not in dirs]
    out = []
    for d in dirs:
        e = _entry(d)
        if e and _DESIGN.search(f"{e['name']} {e['description']}") and e["name"] not in {x["name"] for x in out}:
            out.append(e)
    return out[:8]


def _entry(d: Path) -> dict:
    try:
        meta = _frontmatter((d / "SKILL.md").read_text(encoding="utf-8", errors="replace")[:4000])
    except OSError:
        return {}
    return {"name": meta.get("name") or d.name, "description": " ".join(str(meta.get("description") or "").split())[:300], "path": str(d)}


def read(skill: dict, file: str = "") -> dict:
    """스킬의 지침 — SKILL.md (또는 그 폴더 안의 file) 글과 함께 읽을 수 있는 다른 글 파일 목록."""
    base = Path(skill["path"]).resolve()
    target = (base / (file or "SKILL.md")).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        return {"ok": False, "error": f"스킬 폴더 안에 그 파일이 없음: {file}", "files": _files(base)}
    text = target.read_text(encoding="utf-8", errors="replace")[:_MAX_FILE]
    return {"ok": True, "skill": skill["name"], "file": target.relative_to(base).as_posix(), "text": text, "files": _files(base)}


def _files(base: Path) -> list[str]:
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*")
                  if p.is_file() and p.suffix.lower() in (".md", ".txt", ".csv", ".json") and p.stat().st_size < _MAX_FILE)[:80]
