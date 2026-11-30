"""Program manual — a shareable one-file HTML (and PDF) describing what a build run made, assembled from the toolkit's own
records: the request, the handoff, the requirements and where each one is implemented, the decisions and how they were made,
the acceptance cases and their results, the screens the checks captured, the review findings and the changed files.
Nothing here is written by the agent for the manual — every line comes from a record, so the manual says what the toolkit saw.

It is a run option (run["manual"], request and reference modes): when on, the runner writes it into the work folder each time the
agent hands off, and accepting the handoff refreshes it. The file sits at the top of the work folder, next to the program, but it is
not part of the program — snapshots, the changes tab and work-branch commits leave it out (core/checkpoints.MANUAL_GLOBS)."""
from __future__ import annotations

import base64
import html
import re
from datetime import datetime
from pathlib import Path

from beom_workbench.core import inbox
from beom_workbench.core.checkpoints import MANUAL_TAG

MAX_SHOTS = 12
MAX_SHOT_BYTES = 6 * 1024 * 1024
MAX_FILES = 120

STATUS_KO = {"ported": "구현됨", "pending": "아직", "omitted": "뺌", "replaced": "다른 방식으로 대신함"}
SEV_KO = {"high": "중요", "medium": "보통", "low": "낮음"}
STATE_KO = {"fixed": "고침", "explained": "고치지 않음 — 까닭을 남김", "open": "아직 그대로"}
CHANGE_KO = {"A": "추가", "M": "수정", "D": "삭제", "R": "이름 바꿈"}
MODES = ("request", "reference")  # 만드는 모드만 — 기획은 기획 패키지, 자유 대화는 절차 기록이 없어 설명서를 만들지 않는다
_CSS: list[str] = []


def export_css() -> str:
    """The app's export stylesheet (EXPORT_CSS in web/app.js) — the same look as the plan package export, one source."""
    if not _CSS:
        text = (Path(__file__).parent / "web" / "app.js").read_text(encoding="utf-8")
        m = re.search(r"const EXPORT_CSS = `(.*?)`;", text, re.S)
        _CSS.append(m.group(1) if m else "")
    return _CSS[0]


def _e(t) -> str:
    return html.escape(str(t if t is not None else ""), quote=True)


def _inline(t) -> str:
    """Escape, then the two marks handoff text uses: `code` and **bold**."""
    s = _e(t)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    return re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)


def _items(v) -> list[str]:
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return [ln.strip(" -•\t") for ln in str(v or "").splitlines() if ln.strip(" -•\t")]


def _table(head: list[str], rows: list[list[str]]) -> str:
    """rows are already HTML (escape before)."""
    if not rows:
        return ""
    th = "".join(f"<th>{_e(h)}</th>" for h in head)
    # 칸 내용을 상자로 감싼다 — 표 칸은 최소·최대 너비를 따르지 않아, 휴대폰에서 칸이 한두 글자 폭으로 줄었다
    body = "".join("<tr>" + "".join(f'<td><div class="c">{c}</div></td>' for c in r) + "</tr>" for r in rows)
    return f'<div class="tblwrap"><table class="mtab"><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


def _image(path: Path, allowed: list[Path]) -> str | None:
    """A png/jpg inside the toolkit home or the target's .beom/, as a data: URL."""
    try:
        p = path.resolve()
        if p.suffix.lower() not in (".png", ".jpg", ".jpeg") or not p.is_file() or p.stat().st_size > MAX_SHOT_BYTES:
            return None
        if not any(inbox._inside(str(p), a) for a in allowed):
            return None
        kind = "png" if p.suffix.lower() == ".png" else "jpeg"
        return f"data:image/{kind};base64," + base64.b64encode(p.read_bytes()).decode()
    except OSError:
        return None


def _changed_files(settings, run: dict) -> list[dict]:
    from beom_workbench.core import tasks
    from beom_workbench.core.checkpoints import Checkpoints
    base = tasks._start_checkpoint(settings, run)
    if not base or not run.get("target_root"):
        return []
    try:
        files = Checkpoints(inbox.run_dir(settings, run["id"]), run["target_root"]).changes(base).get("files") or []
    except Exception:  # noqa: BLE001 — the manual still has everything else
        return []
    return [f for f in files if not str(f.get("path", "")).startswith(".beom/")]


_QUOTED_EXE = re.compile(r'"[^"]*[\\/]((?:python|node|npm|npx|pytest|java|mvn|gradle|go|cargo|dotnet)[\w.]*?)(?:\.exe|\.cmd)?"', re.I)


_DOC_PY = re.compile(r"^\s*(?:#[^\n]*\n\s*)*[rbuRBU]?(\"{3}|'{3})\s*(.+?)\s*(?:\1|\n)", re.S)
_DOC_C = re.compile(r'^\s*(?:/\*\*?|<!--)\s*\**\s*([^\n]+?)\s*(?:\*/|-->|$)|^\s*(?://|#)\s*([^\n]+)', re.M)


_COMMENTED = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".java", ".kt", ".go", ".rs", ".cs", ".php", ".rb", ".swift",
              ".dart", ".scala", ".c", ".cpp", ".h", ".vue", ".svelte", ".sh", ".ps1"}


def _file_role(root: Path, rel: str) -> str:
    """파일 첫머리의 설명(모듈 docstring·머리 주석) 첫 문장 — 그 파일이 맡는 일을 코드가 스스로 말한 것."""
    p = root / rel
    if p.suffix.lower() not in _COMMENTED:  # 문서·설정(README 의 '# 제목' 등)은 첫 줄이 설명이 아니다
        return ""
    try:
        if not p.is_file() or p.stat().st_size > 2_000_000:
            return ""
        head = p.read_text(encoding="utf-8", errors="replace")[:3000]
    except OSError:
        return ""
    m = _DOC_PY.match(head) if p.suffix == ".py" else _DOC_C.match(head)
    text = (m.group(2) if p.suffix == ".py" else (m.group(1) or m.group(2))) if m else ""
    text = re.split(r"(?<=[.。])\s", text.strip())[0] if text else ""
    return "" if text.startswith(("!", "eslint", "@ts-", "prettier", "-*-")) else text[:140]


def _structure(plan: dict, files: list[dict], root: Path) -> str:
    """프로그램 구조 — 계획에서 정한 파일마다 맡는 일(파일 첫머리 설명), 만든 단계, 따른 기존 규칙과 근거, 구조를 정한 근거."""
    status = {f.get("path"): f.get("status") for f in files}
    seen: dict[str, tuple[int, str]] = {}
    for n, st in enumerate(s for s in plan.get("steps") or [] if isinstance(s, dict)):
        for f in st.get("files") or []:
            seen.setdefault(str(f), (n + 1, str(st.get("title") or "")))
    body = ""
    if plan.get("layout_basis"):
        body += f"<p>{_inline(plan['layout_basis'])}</p>"
    from beom_workbench.common.relpath import clean as _relclean
    planned = {_relclean(x.get("path")): x for x in plan.get("structure") or [] if isinstance(x, dict)}
    if seen:
        # 역할: 코드를 짜기 전에 계획에서 정한 역할(사용자의 말)이 먼저, 없으면 파일이 스스로 말한 설명, 그것도 없으면 그 파일을 만든
        # 계획 단계가 하려던 것(흐리게). 공통 부품은 표시한다
        def role(p: str, t: str) -> str:
            x = planned.get(_relclean(p)) or {}
            mark = ' <span class="dim">(공통)</span>' if x.get("shared") else ""
            if x.get("role"):
                return _inline(x["role"]) + mark
            return (_inline(_file_role(root, p)) or f'<span class="dim">{_inline(t)}</span>') + mark

        rows = [[f"<code>{_e(p)}</code>", role(p, t), _e(f"{k}단계"), _e(CHANGE_KO.get(status.get(p) or "", ""))]
                for p, (k, t) in sorted(seen.items(), key=lambda x: (x[0].count("/"), x[0]))]
        body += _table(["파일·폴더", "역할", "만든 단계", "변경"], rows)
    reused = [x for x in planned.values() if x.get("existing")]
    if reused:  # 새로 만들지 않고 그대로 쓴 기존 공통 부품
        body += "<h3>그대로 쓴 기존 공통 부품</h3>" + _table(["파일", "역할"], [
            [f"<code>{_e(x.get('path') or '')}</code>", _inline(x.get("role") or "")] for x in reused])
    follows = [f for f in plan.get("follows") or [] if isinstance(f, dict) and f.get("rule")]
    if follows:
        body += "<h3>따른 기존 규칙·공통 부품</h3>" + _table(["규칙", "근거"], [
            [_inline(f["rule"]), "<br>".join(f"<code>{_e(x)}</code>" for x in (f.get("evidence") or [])[:4])] for f in follows])
    shared = [s for s in plan.get("shared_changes") or [] if isinstance(s, dict)]
    if shared:
        body += "<h3>고친 공통 부품 (사용자 승인)</h3><ul>" + "".join(
            f"<li><code>{_e(s.get('file') or '')}</code> — {_inline(s.get('why') or s.get('change') or '')}</li>" for s in shared) + "</ul>"
    return body


def _decisions(plan: dict, run: dict) -> list[list[str]]:
    rows = []
    for d in plan.get("decisions") or []:
        if not isinstance(d, dict) or not d.get("topic"):
            continue
        if d.get("changed_by_user"):
            how = "직접 고름"
        elif plan.get("approved"):
            how = "추천안을 승인함"
        elif run.get("confirm_at") == "end":
            how = "추천대로 정함"
        else:
            how = "아직 승인 전"
        others = [o for o in d.get("options") or [] if o and o != d.get("choice")]
        rows.append([_e(d["topic"]), _inline(d.get("choice") or ""), _e(how), _e(", ".join(map(str, others[:3])))])
    return rows


def build(settings, run_id: str, detail: dict, css: str) -> dict:
    """→ {"html", "name"}. detail: view.detail() of the run (the same data the app shows)."""
    run = inbox.load_run(settings, run_id)
    if run.get("mode") == "plan":
        raise ValueError("기획 모드는 기획 패키지 내보내기를 씁니다")
    if run.get("mode") not in MODES:
        raise ValueError("프로그램 설명서는 요청사항·레퍼런스로 만든 작업에서만 만듭니다")
    ho = detail.get("handoff") or run.get("handoff") or {}
    plan = detail.get("plan") or run.get("plan") or {}
    root = Path(run.get("target_root") or ".")
    allowed = [Path(settings.home).resolve(), (root / ".beom").resolve()]
    name = run.get("name") or "프로그램"
    secs: list[tuple[str, str, str]] = []  # (id, title, html)

    # 1. 개요 — 요청 원문, 결과, 사용자가 체감하는 변화
    body = ""
    if run.get("request"):
        body += f"<h3>요청</h3><blockquote>{'<br>'.join(_e(x) for x in str(run['request']).strip().splitlines())}</blockquote>"
    if ho.get("summary"):
        body += f"<h3>만든 것</h3><p>{_inline(ho['summary'])}</p>"
    if plan.get("summary"):
        body += f"<h3>계획</h3><p>{_inline(plan['summary'])}</p>"
    if _items(ho.get("changes")):
        body += "<h3>주요 기능·변화</h3><ul>" + "".join(f"<li>{_inline(x)}</li>" for x in _items(ho["changes"])) + "</ul>"
    reqs = detail.get("requirements") or []
    cases = (detail.get("spec") or {}).get("cases") or []
    facts = []
    if reqs:
        facts.append(["요구사항", _e(f"{sum(1 for r in reqs if r.get('status') != 'pending')}/{len(reqs)} 구현")])
    if cases:
        facts.append(["합격 케이스", _e(f"{sum(1 for c in cases if c.get('ok'))}/{len(cases)} 통과")])
    gates = detail.get("gates") or []
    if gates:
        facts.append(["완료 조건", _e(f"{sum(1 for g in gates if g.get('ok'))}/{len(gates)} 채움")])
    facts += [["폴더", f"<code>{_e(run.get('target_root') or '')}</code>"]]
    wb = run.get("work_branch")
    if wb:  # 기록은 {"branch", "base", "repos": […]} — 이름과 어디서 만들었는지만
        if isinstance(wb, dict):
            repos = [r for r in wb.get("repos") or [] if isinstance(r, dict)]
            txt = ", ".join(f"{r.get('branch') or wb.get('branch')} ({r.get('name')}, {r.get('base') or '지금 커밋'}에서)"
                            for r in repos) or str(wb.get("branch") or "")
        else:
            txt = str(wb)
        if txt:
            facts.append(["작업 브랜치", f"<code>{_e(txt)}</code>"])
    facts.append(["진행 방식", _e("추천대로 진행" if run.get("confirm_at") == "end" else "계획 확인 후 개발")])
    facts.append(["상태", _e("수락함" if run.get("accepted") else "인계됨 — 수락 전" if ho else "진행 중")])
    body += _table(["항목", "내용"], facts)
    secs.append(("overview", "개요", body))

    # 2. 실행 방법
    steps = _items(ho.get("how_to_run"))
    if steps:
        secs.append(("run", "실행 방법", "<ol>" + "".join(f"<li>{_inline(x)}</li>" for x in steps) + "</ol>"))

    # 2-1. 프로그램 구조 — 폴더·파일이 맡는 일, 따른 기존 규칙(공통 부품)
    files = _changed_files(settings, run)
    body = _structure(plan, files, root)
    if body:
        secs.append(("structure", "프로그램 구조", body))

    # 3. 기능 명세 — 요구사항, 상태, 구현 위치
    if reqs:
        cover: dict[str, list[str]] = {}
        for c in cases:
            for rid in c.get("reqs") or []:
                cover.setdefault(rid, []).append(c.get("name") or "")
        rows = [[_e(r["id"]), _inline(r.get("text") or ""), _e(STATUS_KO.get(r.get("status"), r.get("status") or "")),
                 f"<code>{_e(r['target'])}</code>" if r.get("target") else "", _e(f"{len(cover.get(r['id'], []))}개")] for r in reqs]
        secs.append(("spec", "기능 명세 (요구사항)", "<p>사용자와 합의한 요구사항과, 각 요구사항을 구현한 코드 위치입니다.</p>"
                     + _table(["번호", "내용", "상태", "구현 위치", "확인 케이스"], rows)))

    # 4. 정한 것 — 결정과 정한 방식, 진행 단계
    rows = _decisions(plan, run)
    body = _table(["사항", "정한 값", "정한 방식", "다른 방안"], rows) if rows else ""
    plan_steps = [s for s in plan.get("steps") or [] if isinstance(s, dict)]
    if plan_steps:
        body += "<h3>진행한 단계</h3><ol>" + "".join(
            f"<li><b>{_e(s.get('title') or '')}</b>" + (f" — 요구사항 {_e(', '.join(s['requirements']))}" if s.get("requirements") else "")
            + "</li>" for s in plan_steps) + "</ol>"
    if body:
        secs.append(("decisions", "정한 것", body))

    # 5. 화면 — 검증이 찍은 화면(케이스별), 없으면 디자인 점검 화면
    figs, seen = [], set()
    for c in cases:
        if c.get("screenshot") and len(figs) < MAX_SHOTS:
            p = Path(str(c["screenshot"]))
            url = None if str(p) in seen else _image(p if p.is_absolute() else root / p, allowed)
            if url:
                seen.add(str(p))
                figs.append((url, c.get("description") or c.get("name") or p.stem))
    if not figs and (root / ".beom" / "shots").is_dir():
        shots = sorted((root / ".beom" / "shots").glob("*.png"), key=lambda f: f.stat().st_mtime, reverse=True)[:6]
        for f in shots:
            url = _image(f, allowed)
            if url:
                figs.append((url, f.stem))
    if figs:
        secs.append(("screens", "화면", '<div class="mgrid">' + "".join(
            f'<figure><img src="{u}" alt="{_e(cap)}"><figcaption>{_e(cap)}</figcaption></figure>' for u, cap in figs) + "</div>"))

    # 6. 검증 결과 — 합격 케이스, 툴킷이 돌린 확인, 완료 조건
    body = ""
    if cases:
        rows = [[_e(c.get("name") or ""), _inline(c.get("description") or ""), _e(", ".join(c.get("reqs") or [])),
                 _e("통과" if c.get("ok") else "실패" if c.get("ok") is False else "아직")] for c in cases]
        body += _table(["케이스", "확인하는 것", "요구사항", "결과"], rows)
    # 툴킷이 돌린 명령은 격리 환경의 실행 파일 경로("C:\…\.beomenv\Scripts\python.exe")를 담는다 — 사용자가 치는 모양으로
    checked = [_QUOTED_EXE.sub(lambda m: m.group(1), x) for x in _items(ho.get("verified")) + _items(ho.get("checked"))]
    if checked:
        body += "<h3>확인한 것</h3><ul>" + "".join(f"<li>{_inline(x)}</li>" for x in checked) + "</ul>"
    if gates:
        body += '<h3>완료 조건</h3><ul class="gl">' + "".join(f"<li>{'✔' if g.get('ok') else '✘'} {_e(g.get('label') or g.get('name'))}</li>" for g in gates) + "</ul>"
    if body:
        secs.append(("checks", "검증 결과", body))

    # 7. 남은 것 — 위험, 이어서 할 일, 독립 리뷰 지적
    body = ""
    if _items(ho.get("risks")):
        body += "<h3>남은 위험·확인 못 한 것</h3><ul>" + "".join(f"<li>{_inline(x)}</li>" for x in _items(ho["risks"])) + "</ul>"
    if _items(ho.get("follow_ups")):
        body += "<h3>이어서 할 일</h3><ol>" + "".join(f"<li>{_inline(x)}</li>" for x in _items(ho["follow_ups"])) + "</ol>"
    found = (ho.get("review") or {}).get("findings") or []
    if found:
        rows = [[_e(SEV_KO.get(f.get("severity"), f.get("severity") or "")), f"<code>{_e(f.get('file') or '')}{':' + _e(f['line']) if f.get('line') else ''}</code>",
                 _inline(f.get("problem") or ""), _e(STATE_KO.get(f.get("state"), f.get("state") or ""))] for f in found]
        body += "<h3>독립 리뷰어의 지적</h3>" + _table(["중요도", "위치", "지적", "처리"], rows)
    if body:
        secs.append(("left", "남은 것", body))

    # 8. 바뀐 파일
    if files:
        rows = [[f"<code>{_e(f['path'])}</code>", _e(CHANGE_KO.get(f.get("status") or "", f.get("status") or "")),
                 _e("" if f.get("added") is None else f"+{f['added']} / -{f.get('removed') or 0}")] for f in files[:MAX_FILES]]
        more = f"<p>외 {len(files) - MAX_FILES}개</p>" if len(files) > MAX_FILES else ""
        secs.append(("files", "바뀐 파일", _table(["파일", "변경", "줄"], rows) + more))

    day = datetime.now().strftime("%Y-%m-%d")
    toc = "".join(f'<a href="#{i}">{n + 1}. {_e(t)}</a>' for n, (i, t, _) in enumerate(secs))
    doc = "".join(f'<section class="doc" id="{i}"><div class="md"><h2>{_e(t)}</h2>{b}</div></section>' for i, t, b in secs)
    extra = (".mgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:18px}.mgrid figure{margin:0}"
             ".mgrid img{width:100%;height:auto;border:1px solid var(--l);border-radius:12px;display:block}"
             ".doc .md>h2:first-child{margin-top:0}"
             ".dim{color:var(--m)}.gl{list-style:none;padding-left:2px}.mtab th{white-space:nowrap}.mtab td>.c{min-width:4.5em;max-width:34em}"
             "@media (max-width:640px){.md table.mtab{width:max-content;min-width:100%}.mtab td>.c{max-width:15em}"
             ".mgrid{grid-template-columns:1fr}}"
             # 인쇄: 절마다 새 쪽이면 두 줄짜리 '실행 방법'도 한 쪽을 차지한다 — 이어서 싣고 표·그림만 쪽에 걸쳐 자르지 않는다
             "@media print{section.doc{break-before:auto!important;padding-top:18px}.md h2{break-after:avoid}.md table.mtab{width:100%}}")
    out = (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
           f"<title>{_e(name)} — 프로그램 설명서</title><style>{css}{extra}</style></head>"
           f'<body><div class="wrap"><header class="cover"><small>{_e(day)} · beom-workbench</small><h1>{_e(name)}</h1>'
           f"<p>프로그램 설명서 — 툴킷 기록(요구사항·검증·승인·변경)으로 만들었습니다</p>"
           f'<nav class="toc">{toc}</nav></header>{doc}</div></body></html>')
    return {"html": out, "name": name}


def path_of(run: dict) -> Path:
    """<work folder>/<name> - 프로그램 설명서.html — the folder the user picked (or the new folder the toolkit made for the run)."""
    stem = re.sub(r'[\\/:*?"<>|]+', " ", (run.get("name") or "프로그램")).strip(" .")[:60] or "프로그램"
    return Path(run["target_root"]) / f"{stem} - {MANUAL_TAG}.html"


def save(run: dict, page: str, fmt: str = "html") -> Path:
    """Write the manual next to the program (pdf is printed from this file by the app)."""
    f = path_of(run)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(page, encoding="utf-8")
    return f


def write(settings, run_id: str, *, quiet: bool = False) -> Path | None:
    """Build and save the manual when the run asked for one and has a handoff → the file, or None. Never raises — a manual that
    could not be written is noted in the run log and the run goes on."""
    from beom_workbench.app import view
    try:
        run = inbox.load_run(settings, run_id)
        if not run.get("manual") or run.get("mode") not in MODES or not run.get("handoff"):
            return None
        f = save(run, build(settings, run_id, view.detail(settings, run_id), export_css())["html"])
        at = (run.get("handoff") or {}).get("at")
        first = run.get("manual_for") != at
        inbox.update_run(settings, run_id, lambda r: r.update(manual_file=str(f), manual_for=at))
        if first and not quiet:
            inbox.log(settings, run_id, "note", text=f"프로그램 설명서를 작업 폴더에 만들었습니다 — {f.name}")
        return f
    except Exception as e:  # noqa: BLE001
        try:
            inbox.log(settings, run_id, "note", tone="warn", text=f"프로그램 설명서를 만들지 못했습니다: {e}"[:300])
        except Exception:  # noqa: BLE001
            pass
        return None
