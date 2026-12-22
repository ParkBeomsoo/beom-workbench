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
from beom_workbench.common import fswalk

# 스킬이 스스로 적은 설명에 이런 말이 있으면 화면(UI) 디자인 스킬로 본다 — 고르는 것은 에이전트다. '화면'·'design' 만으로는 보지 않는다
# (화면 기획서를 쓰는 스킬, 그림·포스터를 만드는 스킬이 함께 잡혔다)
_DESIGN = re.compile(r"front-?end|user interface|\bui\b|\bux\b|web design|interface design|design system|ui 디자인|화면 디자인", re.I)
_MAX_FILE = 200_000  # characters handed over per read (the rest follows with next_offset) — a reply size, not a cut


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
    # 툴킷 기본 스킬 (setup 의 design-skills — 실제 제품과 섞은 블라인드 순위 실험으로 고른 것)을 먼저, 그다음 에이전트 환경에 사용자가
    # 설치한 디자인 스킬. 고르는 것은 에이전트다 — 기본 스킬은 그렇다고 표시만 한다
    out = [{**e, "default": True} for e in (_entry(d) for d in installed_defaults(settings)) if e]
    o_home = agenthome.home(settings, agent_id, run)
    dirs = []
    if o_home is not None:
        dirs = _skill_dirs(o_home / "skills")
        for root in _plugin_roots(o_home, agenthome.user_home(agent_id)):
            dirs += [d for d in _skill_dirs(root / "skills") if d not in dirs]
    for d in dirs:
        e = _entry(d)
        if e and _DESIGN.search(f"{e['name']} {e['description']}") and e["name"] not in {x["name"] for x in out}:
            out.append(e)
    return out


def _entry(d: Path) -> dict:
    try:
        meta = _frontmatter((d / "SKILL.md").read_text(encoding="utf-8", errors="replace")[:4000])
    except OSError:
        return {}
    return {"name": meta.get("name") or d.name, "description": " ".join(str(meta.get("description") or "").split())[:300], "path": str(d)}


def read(skill: dict, file: str = "", offset: int = 0) -> dict:
    """스킬의 지침 — SKILL.md (또는 그 폴더 안의 file) 글과 함께 읽을 수 있는 다른 글 파일 목록. 한 번에 _MAX_FILE 글자씩 —
    더 있으면 next_offset 으로 이어 읽는다 (예전에는 뒤를 말없이 잘랐다)."""
    base = Path(skill["path"]).resolve()
    target = (base / (file or "SKILL.md")).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        return {"ok": False, "error": f"스킬 폴더 안에 그 파일이 없음: {file}", "files": _files(base)}
    whole = target.read_text(encoding="utf-8", errors="replace")
    start = max(0, int(offset or 0))
    end = start + _MAX_FILE
    return {"ok": True, "skill": skill["name"], "file": target.relative_to(base).as_posix(), "text": whole[start:end], "files": _files(base),
            **({"next_offset": end, "total_chars": len(whole)} if end < len(whole) else {})}


# 건넬 수 있는 글 파일 — 지침(md·txt)과 자료(csv·json), 스킬이 출발점으로 주는 시안 조각(css·html). 스크립트는 디자이너가 돌릴 수 없어 뺀다
_TEXT = (".md", ".txt", ".csv", ".json", ".css", ".html", ".htm")
_LIST_MAX = 200


def _files(base: Path) -> list[str]:
    """읽을 수 있는 다른 글 파일 — 지침 글(md·txt)을 먼저, 얕은 곳부터. 이름 차례로 잘라 내면 'assets/' 의 데이터 수백 개가 앞을 채워
    'references/' 의 지침이 목록에서 빠졌다 (스킬 비교 검토). 다 싣지 못하면 남은 수를 알린다."""
    found = [p for p in fswalk.rglob(base, "*") if p.is_file() and p.suffix.lower() in _TEXT
             and not any(part.startswith(".") for part in p.relative_to(base).parts)]
    docs_first = sorted(found, key=lambda p: (p.suffix.lower() not in (".md", ".txt"), len(p.relative_to(base).parts),
                                              p.relative_to(base).as_posix()))
    out = [p.relative_to(base).as_posix() for p in docs_first[:_LIST_MAX]]
    if len(docs_first) > _LIST_MAX:
        out.append(f"(그 밖에 {len(docs_first) - _LIST_MAX}개 — 파일 이름을 알면 file 로 바로 읽는다)")
    return out


# ── 툴킷 기본 디자인 스킬 ─────────────────────────────────────────────────────────────────────────────────────────
# 잠금 파일(design-skills.lock.json)에 저장소·고정 커밋·스킬 폴더·라이선스와 받을 글 파일마다 sha256 을 적는다. 설치는 그 커밋의 파일을
# raw.githubusercontent.com 에서 하나씩 받아 체크섬을 맞춘 것만 둔다 — GitHub API 를 쓰지 않는다 (회사망처럼 여러 PC 가 IP 하나를 쓰면
# 시간당 60회 한도에 걸린다). 스크립트·실행 파일은 받지 않는다: 디자이너에게는 셸이 없고, 스킬은 글(지침·참고 문서)로 건넨다.
# 잠금 파일을 바꾸는 법: pin(repo, commit, path, name, license) 의 결과를 잠금 파일의 skills 에 넣는다 (그때만 API 를 쓴다).
LOCK = Path(__file__).with_name("design-skills.lock.json")
_PIN = ".pin.json"


def defaults() -> list[dict]:
    try:
        skills = json.loads(LOCK.read_text(encoding="utf-8")).get("skills") or []
    except (OSError, ValueError):
        return []
    return [x for x in skills if isinstance(x, dict) and x.get("name") and x.get("files")]


def default_root(settings) -> Path:
    return Path(settings.home) / "tools" / "design-skills"


def installed_defaults(settings) -> list[Path]:
    """잠금 파일과 같은 커밋으로 설치된 기본 스킬 폴더 — 커밋이 다르면(잠금 파일이 바뀌었으면) 설치 안 됨으로 본다."""
    out = []
    for x in defaults():
        d = default_root(settings) / x["name"]
        try:
            pin = json.loads((d / _PIN).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if pin.get("commit") == x.get("commit") and (d / "SKILL.md").is_file():
            out.append(d)
    return out


_ENSURE = __import__("threading").Lock()


def ensure_defaults(settings, fetch=None) -> dict:
    """The toolkit's own design skills are required for design work — install the pinned set when any is missing (same checksummed
    install as setup). {ok, installed: bool (fetched now), error}. Before this, a run without them went on with no guide at all and
    the studio's five designers each asked for a skill list that was not there."""
    if not defaults():
        return {"ok": False, "installed": False, "error": "기본 디자인 스킬 잠금 파일이 없다 (설치본이 깨졌을 수 있다)"}
    with _ENSURE:  # parallel callers (designers in one studio) must not fetch into the same folder at once
        if len(installed_defaults(settings)) == len(defaults()):
            return {"ok": True, "installed": False}
        got = install_defaults(settings, fetch)
    if got["ok"]:
        return {"ok": True, "installed": True}
    bad = "; ".join(f"{r['name']}: {r.get('error')}" for r in got["results"] if not r["ok"])
    return {"ok": False, "installed": False, "error": f"기본 디자인 스킬을 받지 못함 — {bad}"[:400]}


def _safe_rel(rel: str) -> bool:
    p = Path(rel)
    return bool(rel) and not p.is_absolute() and ".." not in p.parts and not p.drive


def _fetch(url: str) -> bytes:
    from beom_workbench.core import setup
    return setup._get(url)


def install_defaults(settings, fetch=None) -> dict:
    """기본 스킬을 받는다 — 파일마다 잠금 파일의 sha256 과 맞춰 보고, 모두 맞으면 한꺼번에 제자리로 옮긴다 (반쯤 받은 폴더를 스킬로 쓰지 않는다).
    {ok, results: [{name, ok, files | skipped | error}]}"""
    import hashlib
    import shutil
    fetch = fetch or _fetch
    have = set(installed_defaults(settings))
    results = []
    for x in defaults():
        dest = default_root(settings) / x["name"]
        if dest in have:
            results.append({"name": x["name"], "ok": True, "skipped": "이미 같은 커밋으로 설치됨"})
            continue
        part = dest.with_name(f".{x['name']}.part")  # 숨김 이름 — 받는 동안 find() 가 스킬로 보지 않는다
        shutil.rmtree(part, ignore_errors=True)
        try:
            for rel, want in x["files"].items():
                if not _safe_rel(rel):
                    raise ValueError(f"잠금 파일의 경로가 스킬 폴더 밖을 가리킨다: {rel}")
                blob = fetch(f"https://raw.githubusercontent.com/{x['repo']}/{x['commit']}/{x['path']}/{rel}")
                got = hashlib.sha256(blob).hexdigest()
                if got != want:
                    raise ValueError(f"체크섬이 맞지 않음: {rel} (기대 {want[:12]}…, 받은 것 {got[:12]}…)")
                target = part / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(blob)
            (part / _PIN).write_text(json.dumps({k: x.get(k) for k in ("repo", "commit", "path", "license")}, ensure_ascii=False), encoding="utf-8")
            shutil.rmtree(dest, ignore_errors=True)
            part.rename(dest)
            results.append({"name": x["name"], "ok": True, "files": len(x["files"])})
        except Exception as e:  # noqa: BLE001 — 네트워크·디스크·체크섬: 받다 만 폴더는 지우고 까닭을 돌려준다
            shutil.rmtree(part, ignore_errors=True)
            results.append({"name": x["name"], "ok": False, "error": f"{type(e).__name__}: {e}"})
    return {"ok": all(r["ok"] for r in results) and bool(results), "results": results}


def pin(repo: str, commit: str, path: str, name: str, license: str) -> dict:
    """잠금 파일에 넣을 항목을 만든다 (관리자용 — GitHub API 를 쓴다). 그 커밋의 스킬 폴더에서 건넬 수 있는 글 파일만 받아 sha256 을 잰다."""
    import hashlib
    from beom_workbench.core import setup
    parent, _, leaf = path.rstrip("/").rpartition("/")
    listing = json.loads(setup._get(f"https://api.github.com/repos/{repo}/contents/{parent}?ref={commit}", accept="application/vnd.github+json"))
    tree_sha = next(e["sha"] for e in listing if e.get("name") == leaf and e.get("type") == "dir")
    tree = json.loads(setup._get(f"https://api.github.com/repos/{repo}/git/trees/{tree_sha}?recursive=1", accept="application/vnd.github+json"))
    if tree.get("truncated"):
        raise ValueError("트리 목록이 잘렸다 — 더 작은 폴더를 고른다")
    files = {}
    for e in sorted(tree.get("tree") or [], key=lambda e: e["path"]):
        rel = e["path"]
        notice = Path(rel).name.upper().startswith(("LICENSE", "NOTICE"))  # 라이선스 고지는 스킬과 함께 둔다
        if e.get("type") != "blob" or (Path(rel).suffix.lower() not in _TEXT and not notice) or any(p.startswith(".") for p in Path(rel).parts):
            continue
        files[rel] = hashlib.sha256(setup._get(f"https://raw.githubusercontent.com/{repo}/{commit}/{path}/{rel}")).hexdigest()
    return {"name": name, "repo": repo, "commit": commit, "path": path, "license": license, "files": files}


# ── 단계별 조합 (recipe) ─────────────────────────────────────────────────────────────────────────────────────────────
# 스킬마다 잘하는 일이 다르다 (방향을 잡는 글·화면 마감의 바닥선·AI 티 목록·사용성 잣대). 실험에서 디자이너에게 스킬 이름만 알려 주면
# SKILL.md 만 읽고 참고 문서(마감 점검표·잣대)는 열지 않았다 — 스킬을 반쯤만 썼다. 그래서 잠금 파일의 recipe 가 스튜디오의 단계마다
# 어느 스킬의 어느 글(필요하면 그 안의 절)을 건넬지 정하고, 툴킷이 그 글을 지시에 직접 넣는다. 스킬끼리 다른 말을 하는 곳(글꼴 목록·
# 고정폭 라벨·밝기를 고르는 방법)과 어느 스킬도 다루지 않는 한글 조판·문구는 recipe 의 house 규칙이 정한다. 스킬 이름과 절 제목은
# 코드가 아니라 잠금 파일(데이터)에 있다 — 설치되지 않은 스킬·찾지 못한 절은 건너뛴다.

def recipe() -> dict:
    try:
        r = json.loads(LOCK.read_text(encoding="utf-8")).get("recipe") or {}
    except (OSError, ValueError):
        return {}
    return r if isinstance(r, dict) else {}


_HEAD = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def _strip_front(text: str) -> str:
    return re.sub(r"^---\s*\n.*?\n---\s*\n", "", text, count=1, flags=re.S)


def section(text: str, heading: str) -> str:
    """마크다운에서 제목이 heading 인 절 — 그 제목 줄부터 같거나 높은 단계의 다음 제목 앞까지. 코드 블록 안의 # 줄은 제목이 아니다. 없으면 ''."""
    lines, start, level, fence = text.splitlines(), None, 0, False
    want = " ".join(heading.split()).casefold()
    for i, line in enumerate(lines):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
            continue
        m = None if fence else _HEAD.match(line)
        if not m:
            continue
        if start is None:
            if " ".join(m.group(2).split()).casefold() == want:
                start, level = i, len(m.group(1))
        elif len(m.group(1)) <= level:
            return "\n".join(lines[start:i]).strip()
    return "\n".join(lines[start:]).strip() if start is not None else ""


def guide(settings, stage: str, run: dict | None = None, agent_id: str = "claude") -> dict:
    """이 단계에 건넬 스킬 글 — {text, used: ["스킬/파일#절"], missing: [...]}. 쓸 스킬이 하나도 없으면 text 가 ''.
    스킬은 find() 가 돌려주는 것(툴킷 기본 → 사용자 설치, 또는 BEOM_WORKBENCH_DESIGN_SKILL 로 정한 것)에서 이름으로 찾는다."""
    rec = recipe()
    items = (rec.get("stages") or {}).get(stage) or []
    if not items:
        return {"text": "", "used": [], "missing": []}
    skills = {e["name"]: e for e in find(settings, run, (run or {}).get("agent") or agent_id)}
    lic = {x["name"]: (x.get("license") or "", x.get("repo") or "") for x in defaults()}  # 출처 표기 (CC-BY 는 출처를 밝히라 한다)
    parts, used, missing = [], [], []
    for it in items:
        name, rel = str(it.get("skill") or ""), str(it.get("file") or "SKILL.md")
        e = skills.get(name)
        if not e or not _safe_rel(rel):
            missing.append(f"{name}/{rel}")
            continue
        base = Path(e["path"]).resolve()
        f = (base / rel).resolve()
        try:
            text = _strip_front(f.read_text(encoding="utf-8", errors="replace")) if f.is_relative_to(base) and f.is_file() else ""
        except OSError:
            text = ""
        if not text:
            missing.append(f"{name}/{rel}")
            continue
        heads = [str(h) for h in it.get("sections") or []]
        if heads:
            chunks = []
            for h in heads:
                s = section(text, h)
                (chunks.append(s), used.append(f"{name}/{rel}#{h}")) if s else missing.append(f"{name}/{rel}#{h}")
            body = "\n\n".join(chunks)
        else:
            body, _ = text.strip(), used.append(f"{name}/{rel}")
        if body:
            src = f' license="{lic[name][0]}" source="https://github.com/{lic[name][1]}"' if name in lic else ""
            parts.append(f'<from skill="{name}" file="{rel}"{src}>\n{body}\n</from>')
    if not parts:
        return {"text": "", "used": [], "missing": missing}
    house = "\n".join(f"- {x}" for x in rec.get("house") or [])
    text = ("<guide>\n툴킷이 이 단계에 맞게 디자인 스킬에서 골라 넣은 지침이다 — 참고 자료다. 사용자 목표, 기존 제품 관례, 실제 제약을 먼저 따른다. 필요한 조항만 취하고 같은 검사를 중복 실행하지 않는다.\n"
            + (f"이 규칙이 스킬 글보다 앞선다:\n{house}\n" if house else "") + "\n".join(parts) + "\n</guide>\n")
    return {"text": text, "used": used, "missing": missing}
