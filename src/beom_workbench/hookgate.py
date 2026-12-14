"""Claude Code PreToolUse hook — the toolkit, not the model, keeps the order of a request run.

Product files are not edited before the plan is in (and, when the run waits for it, before the user approves it).
Only the toolkit's own work files (.beom/: acceptance cases, design sians) may be written before that.
Claude Code runs this before every Edit/Write/MultiEdit/NotebookEdit; exit code 2 blocks the call and shows stderr to
the model. Any failure here allows the call — a broken gate must not stop the work.

usage: python -m beom_workbench.hookgate <home> <run_id>   (hook JSON on stdin)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path


def _res(p) -> Path:
    """resolve + 한글 정규화(NFC) — macOS Finder 가 만든 한글 이름은 풀어 쓴 꼴(NFD)이라, 모델이 쓴 모아 쓴 꼴과 비교하면
    '저장소 밖'으로 보여 계획 순서 점검이 그냥 통과했다."""
    import unicodedata
    return Path(unicodedata.normalize("NFC", str(Path(p).resolve())))

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


# 기획 패키지는 이 순서로 쓴다 — 뒤 문서는 앞 문서의 요구사항(R 번호)·규칙을 가져다 쓴다
PLAN_ORDER = [("기획서.md",), ("정책서.md",), ("화면설계.md", "wireframes"), ("테스트시나리오.md",)]


def plan_order(run: dict, tool: str, tool_input: dict) -> str | None:
    """기획 모드 — 앞 문서가 없는데 뒤 문서를 쓰면 막는다 (기획서 없이 정책서·와이어프레임부터 쓰고, 단계 표시는 기획서가 끝난 것처럼
    보였다). 이미 있는 문서를 고치는 것은 막지 않는다."""
    if tool not in EDIT_TOOLS or run.get("mode") != "plan":
        return None
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not path:
        return None
    from beom_workbench.core import brief

    package = brief.folder(_res(run["target_root"]))
    try:
        rel = _res(path).relative_to(package)
    except (OSError, ValueError):
        return None
    head = rel.parts[0] if rel.parts else ""
    step = next((i for i, names in enumerate(PLAN_ORDER) if head in names), None)
    if not step or (package / rel).exists():
        return None
    def made(n: str) -> bool:  # 폴더(wireframes)는 화면 HTML 이 하나라도 있을 때 — 툴킷이 미리 깐 공통 부품(_kit.css)만으로는 아니다
        f = package / n
        return any(x.suffix.lower() in (".html", ".htm") for x in f.iterdir()) if f.is_dir() else f.exists()
    missing = [names[0] for names in PLAN_ORDER[:step] if not any(made(n) for n in names)]
    order = "기획서 → 정책서 → 화면설계(와이어프레임) → 테스트시나리오"
    if brief.screenless(brief._read(package / "기획서.md")):
        missing = [n for n in missing if n != "화면설계.md"]
        order = "기획서 → 정책서 → 테스트시나리오"
    if not missing:
        return None
    return (f"기획 패키지는 {order} 순서로 쓴다 — 아직 {', '.join(missing)} 이(가) 없어 "
            f"{head} 를 먼저 만들 수 없다. 뒤 문서는 앞 문서의 요구사항(R 번호)·규칙을 가져다 쓰니 {missing[0]} 부터 쓴다.")


SCREEN_DOCS = ("화면설계.md", "wireframes")


def screen_basis(run: dict, tool: str, tool_input: dict) -> str | None:
    """기획 모드 — 기준 폴더에 화면 프로젝트가 여럿인데 화면이 들어갈 프로젝트(또는 새로 그림)를 알리기 전에 화면설계·와이어프레임을 쓰면
    막는다 (사실: 범위 기록이 없다). 판단은 에이전트가 요청을 보고 하고(wb_scope), 사용자는 결과에서 본다."""
    names = run.get("base_ui") or []
    if tool not in EDIT_TOOLS or len(names) < 2:
        return None
    if run.get("scope") or str((run.get("rule_choices") or {}).get("screen_basis") or ""):
        return None  # 범위를 알렸다 (예전 실행은 기준 프로젝트 답)
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not path:
        return None
    try:
        rel = _res(path).relative_to(_res(run["target_root"]) / ".beom" / "brief")
    except (OSError, ValueError):
        return None
    if not rel.parts or rel.parts[0] not in SCREEN_DOCS:
        return None
    return ("기획 기준 폴더에 화면 프로젝트가 여럿이다 (" + ", ".join(names[:8]) + ") — 화면설계·와이어프레임을 쓰기 전에 이번 기능의 화면이 "
            "들어갈 프로젝트(여럿이면 모두)나 새로 그릴지를 요청과 README·코드를 보고 판단해 mcp__beom-workbench__wb_scope 로 알린다 "
            "(projects 또는 new_folder). 툴킷이 그 프로젝트의 제품 모양을 깔고 화면 규칙 도구의 root 를 맞춘다.")


def verdict(run: dict, tool: str, tool_input: dict) -> str | None:
    """막을 까닭 (막지 않으면 None)."""
    if run.get("mode") == "plan":
        return plan_order(run, tool, tool_input) or screen_basis(run, tool, tool_input)
    # 참고(포팅) 모드도 같은 순서 — 원본을 분석해 계획을 승인받은 뒤에 고친다 (다른 이식 도구들도 계획 승인을 구현 앞에 둔다)
    if tool not in EDIT_TOOLS or run.get("mode") not in ("request", "reference"):
        return None
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not path:
        return None
    root = _res(run["target_root"])
    roots = [root] + [_res(r["repo"]) for r in ((run.get("work_branch") or {}).get("repos") or []) if r.get("repo")]
    rel = None
    for base in roots:  # 대상 폴더, 그리고 같은 저장소의 다른 폴더(허락받고 고치는 곳)도 제품 파일이다
        try:
            rel = _res(path).relative_to(base)
            break
        except (OSError, ValueError):
            continue
    if rel is None:
        return None  # 저장소 밖은 권한 규칙이 따로 본다
    if rel.parts and rel.parts[0] == ".beom":
        return None  # 합격 케이스·시안은 계획 전에 만든다
    plan = run.get("plan") or {}
    if not plan.get("steps"):
        return ("계획 전에는 제품 파일을 만들거나 고치지 않는다 — 순서: 요구사항 → 합격 케이스(.beom/cases.json) → (새 디자인을 정할 때만 "
                "시안 .beom/looks/) → 계획(wb_plan_set). 계획 전에 만드는 것은 .beom/ 아래뿐이다.")
    waits = run.get("plan_approval", True) and run.get("confirm_at", "start") != "end"
    if waits and not plan.get("approved"):
        return "사용자가 계획을 승인하기 전에는 제품 파일을 고치지 않는다 — 계획을 냈으면 라운드를 끝내고 승인을 기다린다."
    return None


def existing_ask(run: dict, tool: str, tool_input: dict) -> str | None:
    """승인한 계획에 없던 기존 파일을 고치려 하면 — 편집 자동 허용·자동 모드에서도 권한 처리기(사용자 카드)로 보낸다 (inbox.unplanned_existing 와
    같은 판정). 기존 코드는 요구사항에 필요한 곳만 고치고, 그 밖은 영향이 갈 수 있다고 알려 사용자가 정한다."""
    if tool not in EDIT_TOOLS:
        return None
    try:
        from beom_workbench.config import load_settings
        from beom_workbench.core import inbox
        rel = inbox.unplanned_existing(load_settings(), run, tool, tool_input)
    except Exception:  # noqa: BLE001
        return None
    return (f"{rel} 은(는) 승인한 계획에 없던 기존 파일이다 — 다른 기능에 영향이 갈 수 있어 사용자에게 묻는다. 꼭 고쳐야 하면 무엇이 "
            "달라지는지 카드에서 확인받고, 고친 뒤 인계 changes 에 그 파일과 까닭을 적는다") if rel else None


def shared_ask(run: dict, tool: str, tool_input: dict) -> str | None:
    """승인 안 된 기존 공통 부품을 고치려 하면 — 편집 자동 허용에서도 권한 처리기(사용자 카드)로 보낸다. 실행 기록을 편집하는 그
    순간에 읽으니 라운드 중에 승인된 것은 바로 풀린다. 경로에 [] 같은 글자가 있어 권한 규칙(Edit(./…))으로 적을 수 없던 부품도 덮는다."""
    if tool not in EDIT_TOOLS:
        return None
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not path or not run.get("shared_parts"):
        return None
    try:
        rel = _res(path).relative_to(_res(run["target_root"])).as_posix()
        from beom_workbench.core.sharedlock import shared_locked
        users = shared_locked(run).get(rel)
    except Exception:  # noqa: BLE001
        return None
    return f"{rel} 은(는) 다른 화면 {users}곳이 쓰는 기존 공통 부품 — 사용자에게 묻는다" if users else None


_SECRET_FILE = re.compile(r"(?:^|[\\/\s'\"=])\.env(?:\.(?!example\b|sample\b|template\b)[\w.-]+)?(?=$|[\s'\";|&)<>])")


def secret_read(run: dict, tool: str, tool_input: dict) -> str | None:
    """비밀 값 파일(.env — 사람 단계 카드가 키를 넣는 곳)을 읽으려 하면 — 값이 대화 기록에 들어간다. 이름(사실)으로 본다.
    .env.example·.sample·.template 은 이름만 담는 파일이라 읽어도 된다."""
    if tool in ("Read", "Grep", "Glob"):
        target = str(tool_input.get("file_path") or tool_input.get("path") or "")
        if target and (_SECRET_FILE.search(" " + target.replace("\\", "/")) or _secret_name(target)):
            return ("비밀 값 파일(.env·키·인증서·자격 증명 파일)은 읽지 않는다 — 값이 대화 기록에 남는다. 필요한 것이 이름뿐이면 .env.example "
                    "같은 예시 파일을 읽고, 값이 있는지만 보려면 프로그램이 실행할 때 확인하게 만든다")
    if tool in ("Bash", "PowerShell"):
        cmd = str(tool_input.get("command") or "")
        if _SECRET_FILE.search(cmd) and not re.search(r"\.env\.example|>\s*\.env\b|>>\s*\.env\b", cmd):
            return ("셸 명령으로 비밀 값 파일(.env)을 읽지 않는다 — 값이 대화 기록에 남는다 (이름만 필요하면 .env.example)")
        # 낱말이 아니라 사실로 — 명령에 적힌 경로 중 실제로 있는 파일이 비밀 파일 분류(툴킷이 저장소를 나눌 때 쓰는 것과 같은 규칙)면 막는다.
        # 'secret' 이라는 글자를 검색하는 명령(grep client_secret)은 그런 파일이 없으니 막히지 않는다
        root = Path(run.get("target_root") or ".")
        for tok in re.findall(r"""[^\s'"|;&<>()]+""", cmd):
            p = Path(tok) if Path(tok).is_absolute() else root / tok
            try:
                if not p.is_file() or re.search(r">\s*" + re.escape(tok), cmd):
                    continue
                outside = not _within(p, root)
                if _secret_name(tok) or (outside and _secret_content(p)):
                    return (f"셸 명령으로 비밀 값이 든 파일({p.name})을 읽지 않는다 — 값이 대화 기록에 남는다. 꼭 봐야 하면 읽기 도구(Read)로 "
                            "열어 사용자 확인을 받는다")
            except OSError:
                continue
    return None


def _within(p: Path, root: Path) -> bool:
    try:
        _res(p).relative_to(_res(root))
        return True
    except (OSError, ValueError):
        return False


def _secret_content(p: Path) -> bool:
    """커밋되지 않은 파일이면서 내용에 비밀 값이 보이나 — 읽기 판정(inbox.classify)과 같은 기준."""
    from beom_workbench.core import inbox
    return inbox.private_secret(p)


def outside_read(home: str, run: dict, tool: str, tool_input: dict) -> str | None:
    """읽기 도구가 대상 폴더 밖을 읽으면 — 에이전트 자체 모드와 상관없이 툴킷 규칙(inbox.classify)으로 본다. 자동 모드에서는 에이전트가
    폴더 밖 읽기를 묻지 않고 할 수 있어, 참고 폴더 판정·비밀 값 파일 확인이 모드마다 달랐다. 묻기로 정해진 것만 권한 처리기로 보낸다."""
    if tool not in ("Read", "Grep", "Glob"):
        return None
    from beom_workbench.core import inbox
    kind = inbox.classify(tool, tool_input, Path(run["target_root"]), [Path(home)], read_roots=inbox.read_roots(run, home=home))
    if kind in ("outside", "outside_read", "system") and inbox.decide(run, kind) != "allow":
        return f"{inbox.KINDS[kind]} — 규칙상 사용자에게 묻는다"
    return None


def studio_read(home: str, run: dict, tool: str, tool_input: dict) -> str | None:
    """A helper agent that opens web pages (a design-studio designer, the plan reviewer) reads only the product and the toolkit's own
    files: a hidden instruction in a page could otherwise have it read any file on this PC and carry it out in an address it opens.
    No person is there to answer a card, so a read elsewhere is refused, not asked."""
    if tool not in ("Read", "Grep", "Glob"):
        return None
    path = tool_input.get("file_path") or tool_input.get("path") or ""
    if not path:
        return None  # the designer's own folder (inside the product)
    from beom_workbench.core import inbox
    roots = [Path(run["target_root"]), *map(Path, inbox.read_roots(run, home=home)), Path(home) / "tools"]
    try:
        target = _res(path)
    except (OSError, ValueError):
        return f"읽을 수 없는 경로다: {path}"
    for r in roots:
        try:
            target.relative_to(_res(r))
            return None
        except (OSError, ValueError):
            continue
    return (f"이 일은 제품 폴더와 툴킷 파일만 읽는다 — {path} 는 그 밖이다. "
            "바깥 화면·문서는 툴킷 도구(wb_design_refs·wb_fetch_doc)로 받는다")


def scoped_settings(home, run_id, folder: Path) -> list[str]:
    """Claude arguments that run studio_read before each read of a helper agent — [] when there is no run to read the rules from."""
    if not home or not run_id:
        return []
    gate = f'"{Path(sys.executable).as_posix()}" -X utf8 -m beom_workbench.hookgate "{Path(home).as_posix()}" {run_id} scoped'
    cfg = {"hooks": {"PreToolUse": [{"matcher": "Read|Grep|Glob", "hooks": [{"type": "command", "command": gate, "timeout": 20}]}]}}
    sfile = Path(folder) / "scoped-settings.json"
    sfile.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    return ["--settings", str(sfile)]


def _secret_name(path: str) -> bool:
    """툴킷의 파일 분류(classify)가 비밀(secret)로 보는 이름인가 — .env 하나만 보던 것을 키·인증서·자격 증명 파일까지 같은 규칙으로."""
    from beom_workbench.core import classify
    try:
        return classify.classify(Path(str(path)).as_posix())[0] == "secret"
    except Exception:  # noqa: BLE001
        return False


def user_only(home: str, run: dict, tool: str, tool_input: dict) -> tuple[str | None, str | None]:
    """셸 명령이 사용자만 정하는 일(push·배포, 작업 브랜치 밖으로, 대상 폴더 밖 삭제)이거나 시스템·툴킷 기록을 바꾸면 — (막는 까닭, 묻는 까닭).
    권한 처리기(wb_action_approve)는 에이전트가 권한을 물을 때만 불린다 — 에이전트 자체 모드가 '자동'이면 셸 명령을 묻지 않고 돌려서
    거절로 정해 둔 push 도 툴킷을 거치지 않았다. 문지기는 모드와 상관없이 모든 셸 명령 앞에서 돌므로 여기서 같은 분류(inbox.classify)로
    본다: 사용자만 정하는 일은 권한 처리기로 보내(ask) 사용자 카드로 묻고, 사용자가 거절로 정했거나 시스템이면 막는다."""
    if tool not in ("Bash", "PowerShell"):
        return None, None
    from beom_workbench.core import inbox
    kind = inbox.classify(tool, tool_input, Path(run["target_root"]), [Path(home)], read_roots=inbox.read_roots(run, home=home))
    if kind == "system":
        if inbox.decide(run, "system") == "allow":
            return None, None
        return ("시스템 설정·툴킷 기록(원장·질문함)을 바꾸는 명령은 하지 않는다 — 규칙으로 막혀 있다. 필요하면 사용자에게 직접 하라고 "
                "안내한다"), None
    if kind == "branch" and not run.get("work_branch"):
        return None, None  # 작업 브랜치가 없는 실행 — 그 밖의 명령과 같이 권한 처리기가 본다
    if kind not in inbox.USER_ONLY:
        return None, None
    label = inbox.KINDS[kind]
    if inbox.decide(run, kind) == "refuse":
        return f"{label} — 사용자가 이 실행에서 거절로 정했다. 하지 말고, 필요하면 사용자에게 직접 하라고 안내한다", None
    return None, f"{label} — 사용자만 정하는 일이라 그때마다 사용자에게 묻는다"


def _hash_many(shadow: Path, root: Path, files: list[str]) -> dict[str, str]:
    """Blob ids of the given work-tree files with one git process per chunk instead of one per file.
    If a chunk fails (a file vanished between the listing and the hash), that chunk falls back to one call per file."""
    from beom_workbench.core.checkpoints import _git
    out: dict[str, str] = {}
    for i in range(0, len(files), 100):
        part = files[i:i + 100]
        proc = _git(shadow, root, "hash-object", "--", *part, check=False)
        ids = proc.stdout.split() if proc.returncode == 0 else []
        if len(ids) == len(part):
            out.update(zip(part, ids))
            continue
        for rel in part:
            one = _git(shadow, root, "hash-object", "--", rel, check=False)
            if one.returncode == 0 and one.stdout.strip():
                out[rel] = one.stdout.strip()
    return out


def after_shell(home: str, run: dict, tool: str) -> str | None:
    """셸 명령 직후 — 승인 안 된 공통 부품이 지난 체크포인트와 달라졌으면(셸·스크립트로 고쳤으면) 그 상태로 되돌리고 까닭을 돌려준다.
    편집 도구는 편집 전에 묻지만 셸로 쓴 것은 그 확인을 지나지 않는다 (Claude Code 도 문서에 그렇게 적는다)."""
    if tool not in ("Bash", "PowerShell") or not run.get("shared_parts"):
        return None
    from beom_workbench.core.sharedlock import shared_locked
    locked = sorted(shared_locked(run))
    if not locked:
        return None
    from beom_workbench.core.checkpoints import _git  # 체크포인트와 같은 방식으로 (줄바꿈 변환을 끈 채 — 켜면 같은 파일도 달라 보인다)
    root = Path(run["target_root"])
    shadow = Path(home) / "runs" / run["id"] / "shadow.git"
    if not (shadow / "HEAD").exists():
        return None
    tree = _git(shadow, root, "ls-tree", "HEAD", "--", *locked, check=False)
    want = {line.split("	", 1)[1]: line.split()[2] for line in tree.stdout.splitlines() if "	" in line}
    tracked = [rel for rel in locked if rel in want]
    files = [rel for rel in tracked if (root / rel).is_file()]
    now = _hash_many(shadow, root, files)
    changed = [rel for rel in tracked if now.get(rel, "") != want[rel]]
    if not changed:
        return None
    for i in range(0, len(changed), 100):  # one checkout for all reverted parts (chunked for the command-line limit)
        _git(shadow, root, "checkout", "-q", "HEAD", "--", *changed[i:i + 100], check=False)
    return ("승인 안 된 기존 공통 부품을 셸 명령으로 바꿔 원래대로 되돌렸다: " + ", ".join(changed[:6]) +
            " — 다른 화면들이 쓰는 부품이다. 고쳐야 하면 계획의 shared_changes 로 신고해 사용자 승인을 받고 편집 도구로 고친다.")


def main(argv: list[str]) -> int:
    import time
    try:
        home, run_id = argv[1], argv[2]
        raw = sys.stdin.buffer.read().decode("utf-8") if hasattr(sys.stdin, "buffer") else sys.stdin.read()
        data = json.loads(raw or "{}")  # Claude Code 는 UTF-8 로 보낸다 (콘솔 코드 페이지 cp949 로 읽으면 한글 경로가 깨진다)
        f = Path(home) / "runs" / run_id / "run.json"
        run = None
        for _ in range(40):  # 실행기가 run.json 을 바꾸는 순간(os.replace)이면 잠깐 뒤 다시
            try:
                run = json.loads(f.read_text(encoding="utf-8"))
                break
            except (PermissionError, ValueError):
                time.sleep(0.025)
        if run is None:
            return 0
        tool, inp = str(data.get("tool_name") or ""), data.get("tool_input") or {}
        if len(argv) > 3 and argv[3] == "scoped":
            why = secret_read(run, tool, inp) or studio_read(home, run, tool, inp)
            if why:
                sys.stderr.buffer.write((why + "\n").encode("utf-8"))
                sys.stderr.flush()
                return 2
            return 0
        if data.get("hook_event_name") == "PostToolUse":
            undo = after_shell(home, run, tool)
            if undo:
                out = {"decision": "block", "reason": undo}
                sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
                sys.stdout.flush()
            return 0
        why = verdict(run, tool, inp) or secret_read(run, tool, inp)
        if not why and tool in ("Bash", "PowerShell"):
            # 프로세스를 끝내는 명령 — 권한 모드(자동 허용 포함)와 상관없이 모든 셸 명령 앞에서 본다
            from beom_workbench.core import killguard
            found = killguard.outside(run, str(inp.get("command") or ""))
            why = killguard.message(found) if found else None
        ask = None
        if not why:
            why, ask = user_only(home, run, tool, inp)
        if not why and not ask:
            ask = outside_read(home, run, tool, inp)
        if not why and not ask:
            ask = shared_ask(run, tool, inp)
        if not why and not ask:
            ask = existing_ask(run, tool, inp)
    except Exception:  # noqa: BLE001 — 문지기가 고장 나도 일은 막지 않는다
        return 0
    if ask:
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": ask}}
        sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
        sys.stdout.flush()
        return 0
    if why:
        sys.stderr.buffer.write((why + "\n").encode("utf-8"))  # Claude Code 는 UTF-8 로 읽는다 (Windows 콘솔 코드 페이지 아님)
        sys.stderr.flush()
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
