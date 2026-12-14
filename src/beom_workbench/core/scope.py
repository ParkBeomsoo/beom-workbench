"""작업 범위 — 이번 작업이 어디에 닿는지(작업 공간의 어느 프로젝트·새 폴더), 화면 작업인지, 디자인을 어디까지 바꾸는지.

판단은 에이전트가 한다 — 요청을 읽고(혼자 일할 때처럼) wb_scope 로 알리거나 계획의 파일로 보인다. 툴킷은 글의 뜻을 짐작하지 않는다
(낱말 목록으로 '신규'·'별개'·'디자인 바꿔'를 가려 정하지 않는다). 사실만 본다: 알린 프로젝트가 실제로 있나, 새 폴더가 기존 프로젝트가
아닌가, 규칙 문서를 빼라는 사용자 말이 실제로 있나, 계획·import 가 알린 범위 안인가. 규칙은 파일이 든 곳으로 정한다 — 고치는 파일이
든 프로젝트의 구조·화면·규칙 문서를 따른다 (가까운 규칙이 먼저, 다른 에이전트 도구들의 AGENTS.md 와 같다).
범위를 알리면 툴킷이 기존 자산·규칙 묶음·화면 규칙·제품 모양을 그 범위로 다시 맞춰 바로 돌려준다. 계획의 파일이 알린 범위 밖이면
범위를 넓혀 기록하고 알린다. 사용자는 계획 카드의 '작업 범위'에서 보고, 다르면 말로 바꾼다.
"""
from __future__ import annotations

from pathlib import Path

DESIGNS = ("keep", "restyle", "redesign")
TOPIC = "작업 범위"
from beom_workbench.common.agentfiles import agent_files  # noqa: E402


_NAMES: dict[str, list[str]] = {}


def names(run: dict | None) -> list[str]:
    """작업을 시작할 때 있던 기존 프로젝트의 이름(기준 폴더·대상 폴더에서 본 상대 경로) — 처음 본 것을 실행 기록(base_ui)이나 이 실행의
    기억에 두고 그대로 쓴다. 실행 중에 새 프로그램 폴더에 프로젝트 파일이 생겨도 '기존 프로젝트'가 되지 않는다 (리뷰: 그 폴더가 범위 밖
    기존 프로젝트로 잡혀 범위가 넓어졌다). 지시를 짤 때마다 폴더를 다시 훑지 않는다 (리뷰: 계획을 낼 때마다 몇 초씩 걸렸다)."""
    if not run:
        return []
    if isinstance(run.get("base_ui"), list):
        return list(run["base_ui"])
    key = "|".join(str(run.get(k) or "") for k in ("id", "mode", "target_root", "base_dir"))
    if run.get("id") and key in _NAMES:
        return list(_NAMES[key])
    from beom_workbench.core import runner
    got = runner.basis_names(run)
    if run.get("id"):
        _NAMES[key] = got
    return list(got)


def remember(settings, run: dict) -> list[str]:
    """처음 본 기존 프로젝트 목록을 실행 기록(base_ui)에 — 프로젝트가 없거나 하나여도 (빈 목록도) 남긴다. 툴킷 도구 서버는 에이전트를 부를
    때마다 새로 떠서 이 실행의 기억이 이어지지 않는다 (리뷰: 빈 폴더에서 시작해 에이전트가 하위 프로젝트 둘을 만들자 다음 라운드에 '작업
    공간'으로 바뀌어 범위를 요구했다). 훅도 같은 목록을 읽는다."""
    from beom_workbench.core import inbox
    if isinstance(run.get("base_ui"), list):
        return list(run["base_ui"])
    got = names(run)
    try:
        inbox.update_run(settings, run["id"], lambda r: r.setdefault("base_ui", got))
    except OSError:  # 기록하지 못해도 지시는 짠다 — 이 실행의 기억(names)으로 이어 간다
        return got
    run["base_ui"] = got
    return got


def candidates(run: dict | None) -> list[Path]:
    """범위로 고를 수 있는 기존 프로젝트의 폴더 — 기획: 기획 기준 폴더의 화면 프로젝트, 요청·레퍼런스: 대상 폴더가 작업 공간이면 그 안의
    프로젝트 (시작할 때 있던 것만)."""
    from beom_workbench.core import runner
    keep = set(names(run))
    return [c for c in runner.basis_candidates(run) if runner.basis_name(run, c) in keep]


def base(run: dict) -> Path:
    """프로젝트 이름(상대 경로)을 푸는 폴더 — 기획은 기준 폴더, 요청·레퍼런스는 대상 폴더."""
    return Path(run.get("base_dir") if run.get("mode") == "plan" and run.get("base_dir") else run.get("target_root") or "")


def get(run: dict | None) -> dict | None:
    """알린 범위 — 없으면 None. 예전 실행의 기준 프로젝트 답(rule_choices.screen_basis)도 같은 모양으로 읽는다."""
    if not run:
        return None
    sc = run.get("scope")
    if isinstance(sc, dict):
        return sc
    old = str((run.get("rule_choices") or {}).get("screen_basis") or "")
    if old.startswith("follow:"):
        return {"projects": [x for x in old[7:].split("|") if x], "legacy": True}
    if old in ("new", "new_bare"):
        return {"projects": [], "new": True, **({"rule_docs": "skip"} if old == "new_bare" else {}), "legacy": True}
    if old == "all":
        return {"projects": names(run), "legacy": True}
    return None


def is_new(sc: dict | None) -> bool:
    """새 프로그램을 따로 만든다 — 새 폴더를 알렸다 (기존 프로젝트를 함께 고쳐도 제품은 새것이다)."""
    return bool(sc and (sc.get("new_folder") or sc.get("new")))


def projects(sc: dict | None) -> list[str]:
    return list((sc or {}).get("projects") or [])


def needed(run: dict | None) -> bool:
    """범위를 알려야 지시·점검이 맞는 실행인가 — 프로젝트 여럿을 모은 폴더(사실)."""
    return bool(run) and len(names(run)) > 1


def _rel(run: dict, path: str) -> str:
    """대상(기획은 기준) 폴더 기준 경로로 — './b/x.ts'·절대 경로·역슬래시도 같은 모양으로 (리뷰: 그런 경로가 범위 확인을 지나쳤다)."""
    p = str(path).replace("\\", "/")
    b = str(base(run)).replace("\\", "/").rstrip("/")
    if b and p.lower().startswith(b.lower() + "/"):
        p = p[len(b) + 1:]
    while p.startswith("./"):
        p = p[2:]
    return p.strip("/")


def top_of(run: dict, path: str, known: list[str] | None = None) -> str | None:
    """파일이 든 기존 프로젝트 — 모노레포의 앱은 'apps/admin' 처럼 여러 칸이다. 이름은 대소문자를 가리지 않는다 (Windows)."""
    p = _rel(run, path).lower()
    return next((n for n in sorted(names(run) if known is None else known, key=len, reverse=True)
                 if p == n.lower() or p.startswith(n.lower() + "/")), None)


def in_new_folder(run: dict, path: str, sc: dict | None = None) -> bool:
    nf = str((sc if sc is not None else get(run) or {}).get("new_folder") or "").strip("/").lower()
    p = _rel(run, path).lower()
    return bool(nf) and (p == nf or p.startswith(nf + "/"))


def product_root(run: dict) -> Path:
    """새 프로그램을 따로 만드는 범위면 그 새 폴더, 아니면 대상 폴더 — 새 프로젝트의 구조·잠금 파일 점검은 여기서 한다 (리뷰: 작업 공간
    맨 위에 README·.gitignore 를 요구해 범위 밖에 파일을 쓰게 몰았다)."""
    root = Path(run["target_root"])
    nf = str((get(run) or {}).get("new_folder") or "").strip("/")
    return root / nf if nf and run.get("mode") in ("request", "reference") else root


def said(run: dict) -> str:
    from beom_workbench.core import runner
    return runner.said_text(run)


def check(run: dict, projects_: list[str] | None, new_folder: str = "", screens: bool | None = None, design: str = "",
          skip_rule_docs: str = "", why: str = "") -> tuple[dict | None, str]:
    """알린 범위를 사실로 본다 — (범위, 고칠 점). 뜻은 보지 않는다."""
    known = names(run) if needed(run) else []  # 프로젝트 하나뿐인 폴더는 그 폴더가 곧 프로젝트다 (리뷰: 이름이 폴더 이름으로 잡혔다)
    by_low = {k.lower(): k for k in known}
    picked = list(dict.fromkeys(by_low.get(_rel(run, p).lower(), _rel(run, p)) for p in projects_ or [] if str(p).strip()))
    if known:
        bad = [p for p in picked if p not in known]
        if bad:
            return None, ("이 폴더에 없는 프로젝트: " + ", ".join(bad[:6]) + " — 프로젝트는 " + ", ".join(known) + " 중에서 고른다 (여럿·전부 가능). "
                          "새 프로그램이면 new_folder 에 만들 새 폴더 이름을 준다")
    elif picked:
        return None, "이 실행의 대상 폴더는 프로젝트 하나다 — projects 는 비우고 (대상 폴더가 그 프로젝트다) 필요하면 new_folder 만 준다"
    nf = str(new_folder or "").strip().strip("/").replace("\\", "/")
    if nf:
        if run.get("mode") != "plan":  # 기획은 새로 그릴 프로그램의 이름일 뿐이다 (코드를 만들지 않는다)
            b = Path(run.get("target_root") or "")
            if nf.startswith("..") or Path(nf).is_absolute() or not (b / nf).resolve().is_relative_to(b.resolve()):
                return None, f"new_folder '{nf}' 는 대상 폴더 안의 새 폴더여야 한다"
        if nf in known or (known and top_of(run, nf)) or any(k.lower().startswith(nf.lower() + "/") for k in known):
            return None, (f"new_folder '{nf}' 는 기존 프로젝트이거나 기존 프로젝트를 담은 폴더다 — 새 프로그램은 기존 프로젝트와 겹치지 않는 "
                          "새 폴더에 두고, 기존 프로젝트를 고치면 projects 에 이름을 준다")
    if known and not picked and not nf:
        return None, "작업 공간이다 — 이번 작업이 닿는 프로젝트(projects, 여럿·전부 가능)나 새 프로그램을 둘 새 폴더(new_folder)를 준다"
    d = str(design or "").strip().lower()
    if d and d not in DESIGNS:
        return None, "design 은 keep(기존 디자인 그대로)·restyle(느낌만 바꿈)·redesign(새 방향으로 다시) 중 하나다"
    quote = " ".join(str(skip_rule_docs or "").split())
    if quote and quote not in " ".join(said(run).split()):
        return None, ("skip_rule_docs 에는 규칙 문서를 따르지 말라는 사용자의 말을 그대로 옮긴다 — 요청·보낸 말에 그 글이 없다. 사용자가 그렇게 "
                      "말하지 않았으면 비운다 (규칙 문서를 따른다)")
    if not str(why or "").strip():
        return None, "why 에 무엇을 보고 이 범위로 판단했는지(사용자의 말·README·같은 기능의 파일)를 적는다 — 계획 카드에 보인다"
    sc = {"projects": picked, **({"new_folder": nf} if nf else {}), **({"screens": bool(screens)} if screens is not None else {}),
          **({"design": d} if d else {}), **({"rule_docs": "skip", "skip_quote": quote} if quote else {}), "why": str(why).strip()[:300]}
    return sc, ""


def scoped_existing(run: dict, sc: dict | None) -> dict | None:
    """범위 안의 '기존 자산' — 고른 프로젝트 안의 것만, 새 프로그램이면 없음. 경로는 대상 폴더 기준 그대로 (디자인 점검이 견줄 화면을
    이 목록에서 고른다). 범위를 알리지 않았으면 처음 기록."""
    from beom_workbench.core import runner
    first = run.get("existing_all", run.get("existing"))
    if not sc or run.get("mode") not in ("request", "reference"):
        return first
    if is_new(sc):
        return {"files": 0, "stack": [], "docs": [], "screens": [], "code": 0, "styles": 0}
    if not names(run):
        return first
    out = {"files": 0, "stack": [], "docs": [], "screens": [], "code": 0, "styles": 0, "screens_n": 0}
    for name in projects(sc):
        ex = runner.existing_assets(Path(run["target_root"]) / name) or {}
        pre = name + "/"
        out["files"] += ex.get("files", 0)
        out["code"] += ex.get("code", 0)
        out["styles"] += ex.get("styles", 0)
        out["stack"] += [x for x in ex.get("stack") or [] if x not in out["stack"]]
        out["docs"] += [pre + x for x in ex.get("docs") or []]
        out["screens"] += [pre + x for x in ex.get("screens") or []]
        out["screens_n"] += ex.get("screens_n", len(ex.get("screens") or []))
    return out


GUIDE_RULE_KEYS = ("hubs", "docs", "naming", "declared")


def apply(settings, run_id: str, sc: dict | None) -> tuple[dict, str]:
    """범위를 실행 기록에 — 기존 자산·규칙 문서·목업 테마가 범위만 가리키게. 지시·점검이 모두 이 기록을 읽으므로 한 곳에서 바꾼다.
    처음 기록은 *_all 에 남겨, 범위가 바뀌면 거기서 다시 자른다. sc=None 이면 처음 기록으로 (되돌리기)."""
    from beom_workbench.core import inbox

    def fix(r: dict) -> None:
        if sc is None:
            r.pop("scope", None)
        else:
            r["scope"] = {k: v for k, v in sc.items() if k != "legacy"}
        if r.get("mode") in ("request", "reference"):
            if "existing_all" not in r:
                r["existing_all"] = r.get("existing")
            r["existing"] = scoped_existing(r, sc)
        gk = "base_guides" if r.get("mode") == "plan" else "guides"
        if f"{gk}_all" not in r:
            r[f"{gk}_all"] = r.get(gk)
        g = dict(r.get(f"{gk}_all") or {})
        if (sc or {}).get("rule_docs") == "skip" and g:  # 사용자가 따르지 말라고 했다 — 참고로만 이름을 남긴다
            skipped = list(dict.fromkeys(x for k in GUIDE_RULE_KEYS for x in g.get(k) or []))
            g = {k: v for k, v in g.items() if k not in GUIDE_RULE_KEYS}
            if skipped:
                g["skipped_rules"] = skipped
        r[gk] = g or None

    run = inbox.update_run(settings, run_id, fix)
    return run, _theme(run, sc)


def _theme(run: dict, sc: dict | None) -> str:
    """기획 목업의 제품 모양 — 범위의 첫 화면 프로젝트에서만 뽑는다 (기준 폴더 전체를 훑으면 다른 시스템의 색·글꼴이 섞인다). 새 프로그램이거나
    디자인을 바꾸면(restyle·redesign) 기존 모양을 입히지 않는다."""
    if run.get("mode") != "plan" or sc is None:
        return ""
    try:
        from beom_workbench.core import brief as _brief_mod, wfkit
        bf = _brief_mod.folder(run["target_root"])
        if is_new(sc) or sc.get("design") in ("restyle", "redesign"):
            if wfkit.drop_theme(bf):
                return "기존 제품 테마(_theme.css)를 치웠다 — " + ("새 프로그램이라 새로 그린다" if is_new(sc) else "디자인을 바꾸는 작업이라 새 방향으로 그린다")
            return ""
        first = next((p for p in projects(sc) if (base(run) / p).is_dir()), "")
        if first:  # 프로젝트를 고르지 않았으면(기준 폴더가 프로젝트 하나) 첫 라운드에 깐 테마를 그대로 둔다
            th = wfkit.ensure_theme(bf, [base(run) / first])
            if not th:
                return ""
            return ("툴킷이 " + first + " 에서 " + (th["lib_name"] + " 모양과 " if th.get("lib_name") else "") + "테마 값을 뽑아 "
                    "wireframes/_theme.css 에 두었다 — 모든 화면은 <link href=\"_kit.css\"> 바로 다음에 <link href=\"_theme.css\"> 를 넣는다"
                    + (" · 메뉴·머리줄 레이아웃: " + ", ".join(th["layout_files"][:4]) if th.get("layout_files") else "")
                    + (" (다른 프로젝트에 들어갈 화면은 그 프로젝트의 모양으로 — _theme.css 는 첫 프로젝트의 것이다)" if len(projects(sc)) > 1 else ""))
    except OSError:
        pass
    return ""


def rebase(settings, run_id: str, sc: dict | None) -> dict:
    """진행 상태를 되돌린 뒤 — 범위를 그 시점의 것으로 (그 시점에 범위가 없었으면 처음 기록으로)."""
    return apply(settings, run_id, sc)[0]


def project_rules(run: dict, sc: dict | None) -> list[str]:
    """범위 프로젝트마다 그 안의 에이전트 지시(AGENTS.md·CLAUDE.md) — 그 프로젝트의 파일을 고칠 때 따른다 (가까운 것이 먼저)."""
    out = []
    for p in projects(sc):
        d = base(run) / p
        out += [f"{p}/{f.relative_to(d).as_posix()}" for f in agent_files(d)]  # the same instruction files the guide walk finds
    return out


def title(sc: dict | None) -> str:
    """계획 카드에 보일 범위 한 줄."""
    if not sc:
        return ""
    bits = []
    if projects(sc):
        bits.append(" · ".join(projects(sc)))
    if sc.get("new_folder"):
        bits.append(f"새 폴더 {sc['new_folder']}" + (" (새 프로그램)" if not projects(sc) else ""))
    elif sc.get("new"):
        bits.append("새 프로그램")
    if sc.get("rule_docs") == "skip":
        bits.append("작업 공간 규칙 문서는 따르지 않음 (사용자 말)")
    return " + ".join(bits) or "대상 폴더"


def line(run: dict) -> str:
    """지시에 실을 범위 줄 — 알린 범위와 그에 따른 규칙 (파일이 든 프로젝트를 따른다)."""
    sc = get(run)
    if not sc or not needed(run):
        return ""
    picked = projects(sc)
    rest = [n for n in names(run) if n not in picked]
    parts = [f"[작업 범위: {title(sc)} — 네가 알림, 계획 카드에서 사용자가 본다]"]
    if is_new(sc):
        where = f"새 폴더 {sc['new_folder']}" if sc.get("new_folder") else "작업 공간의 새 폴더"
        parts.append(f"새 프로그램은 {where} 안에 둔다 — 기존 프로젝트의 구조·화면·디자인을 이번 프로그램의 기준으로 쓰지 않는다")
        if picked:
            parts.append("함께 고치거나 쓰는 기존 프로젝트(" + ", ".join(picked) + ")의 파일은 그 프로젝트의 구조·규칙을 따른다")
    elif picked:
        parts.append("파일마다 그 파일이 든 프로젝트의 구조·화면·규칙을 따른다 — 한 프로젝트의 방식을 다른 프로젝트로 옮기지 않는다"
                     + (". 프로젝트 사이의 약속(API 주소·요청·응답 모양·코드 값)은 계획에 적어 양쪽을 같게 맞춘다" if len(picked) > 1 else ""))
    rules = project_rules(run, sc)
    if rules:
        parts.append("프로젝트의 에이전트 지시(그 프로젝트 파일을 고칠 때 따른다): " + ", ".join(rules))
    if rest:
        parts.append("범위 밖 프로젝트(" + ", ".join(rest[:12]) + (" …" if len(rest) > 12 else "") + ")의 파일을 가져다 쓰거나 고쳐야 하면 "
                     "계획에 적는다 (structure 의 existing: true, 단계 files) — 툴킷이 범위를 넓혀 기록하고 계획 카드에 보인다. 알리지 않고 "
                     "가져다 쓰면 인계가 막힌다")
    if sc.get("rule_docs") == "skip":
        parts.append("작업 공간의 규칙 문서는 이번 작업에 따르지 않는다 (사용자 말: '" + str(sc.get("skip_quote") or "")[:80] + "')")
    return " · ".join(parts)


def workspace_line(run: dict) -> str:
    """범위를 알리기 전 — 작업 공간의 프로젝트를 사실과 함께 싣고, 판단은 에이전트가 하게 한다."""
    from beom_workbench.core import runner
    if get(run) or not needed(run):
        return ""
    cands = candidates(run)
    nm = names(run)
    rows = runner.basis_rows(run, cands, nm)
    where = "기획 기준 폴더의 화면 프로젝트" if run.get("mode") == "plan" else "작업 공간의 프로젝트"
    what = ("화면설계·와이어프레임을 쓰기 전에, 이번 기능의 화면이 들어갈 프로젝트(여럿이면 모두)나 기존 화면을 따르지 않고 새로 그릴지"
            if run.get("mode") == "plan" else
            "계획 전에, 이번 작업이 닿는 프로젝트(여럿·전부 가능)나 새 프로그램이면 둘 새 폴더를")
    return (f"[{where}] " + "; ".join(rows) + " — 프로젝트 여럿을 모은 폴더다 (다른 시스템·외부에서 들여온 도구가 섞여 있을 수 있다). "
            f"요청과 각 프로젝트의 README·코드를 보고 {what} 혼자 일할 때처럼 판단해 mcp__beom-workbench__wb_scope 로 알린다 — 툴킷이 그 범위의 "
            "기존 자산·규칙·화면 규칙·제품 모양을 바로 돌려준다. 알리기 전에는 어느 프로젝트의 구조·화면·디자인도 기준으로 정하지 않는다. "
            "요청과 사실만으로 정할 수 없을 때만 사용자에게 묻는다 (wb_person_ask). 정한 범위는 계획 카드에 보여 사용자가 바꿀 수 있다")


def plan_line(run: dict) -> str:
    """기획 — 정한 범위를 한 줄로 (새 대화로 이어 갈 때). 기획 규칙의 '현재 제품을 기준으로'가 무엇을 가리키는지."""
    sc = get(run)
    if not sc or run.get("mode") != "plan":
        return ""
    picked = projects(sc)
    rest = [n for n in names(run) if n not in picked]
    if is_new(sc):
        return ("[작업 범위: 새로 그림] 기준 폴더의 화면 프로젝트(" + ", ".join(names(run)[:12]) + ")의 화면·디자인·부품을 따르지 않고 새로 "
                "그린다 — 기획 규칙의 '현재 제품을 기준으로'는 업무 규칙·데이터(DB·API·코드 값)에만 쓴다. 기존 화면·부품을 쓰자는 것은 기획서 "
                "열린 질문(Q)으로 묻는다" + (" · 작업 공간의 규칙 문서도 이번 기획에는 따르지 않는다 (참고로만)" if sc.get("rule_docs") == "skip" else ""))
    what = (f"이 프로젝트의 화면 규칙(wb_ui_conventions root={picked[0]})과 화면을 따른다" if len(picked) == 1 else
            "화면마다 그 화면이 들어갈 프로젝트의 화면 규칙(wb_ui_conventions root=그 프로젝트)과 화면을 따른다 — 프로젝트끼리 모양을 섞지 않고, "
            "화면설계의 화면마다 어느 프로젝트에 들어가는지 적는다")
    if sc.get("design") in ("restyle", "redesign"):
        what += " · 디자인은 바꾸는 작업이다 — 기존 모양을 입히지 않고 새 방향으로 그린다 (메뉴 이름·기능 배치는 기존 소스를 따른다)"
    return (f"[작업 범위: {', '.join(picked)}] " + what
            + (" · 다른 프로젝트(" + ", ".join(rest[:12]) + ")는 다른 시스템이다 — 따르지 않는다" if rest else ""))


def missing(run: dict) -> str | None:
    """작업 공간인데 범위를 알리지 않았다 — 사실로만 본다."""
    if get(run) or not needed(run):
        return None
    what = ("화면설계·와이어프레임을 쓰기 전에 이번 기능의 화면이 들어갈 프로젝트(또는 새로 그림)를" if run.get("mode") == "plan"
            else "계획을 내기 전에 이번 작업이 닿는 프로젝트(여럿·전부 가능)나 새 프로그램을 둘 새 폴더를")
    return ("프로젝트 여럿을 모은 폴더다 (" + ", ".join(names(run)[:8]) + (" …" if len(names(run)) > 8 else "") + ") — " + what
            + " mcp__beom-workbench__wb_scope 로 알린다 (요청과 README·코드를 보고 네가 판단한다. 정할 수 없을 때만 사용자에게 묻는다)")


def outside(run: dict, files: list[str]) -> list[str]:
    """범위 밖의 프로젝트에 든 파일 — 작업 공간에서만 (사실: 파일이 든 프로젝트)."""
    sc = get(run)
    if not sc or not needed(run):
        return []
    known = names(run)
    picked = set(projects(sc))
    return [f for f in files if not in_new_folder(run, f, sc) and (t := top_of(run, f, known)) and t not in picked]
