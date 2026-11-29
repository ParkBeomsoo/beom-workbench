"""Process kills the agent asks for — only processes this run started may be ended.

The permission card for a shell command shows only the command text, so nothing on it says that the command ends someone else's
process (every process of a name, a process the agent never started, a whole process group). The toolkit reads the command the way
each kill tool reads it — PIDs, name patterns with that tool's own matching (wildcards, substring regexes), process groups — and
checks the processes it would hit against this run's own processes (the agent's tree, processes this run left running in the work
folder, its long jobs). A kill whose targets cannot be read from the command (piped input, variables, filters, command-line
patterns, port killers) is sent back to name the PIDs. The check runs before every shell command (PreToolUse hook) and on the
toolkit's own command paths.
"""
from __future__ import annotations

import fnmatch
import os
import re

_SPLIT = re.compile(r"\|\||&&|[;&|\n]")
_TOKEN = re.compile(r"\"[^\"]*\"|'[^']*'|\S+")
_UNREADABLE = re.compile(r"\$|`")


def _tokens(segment: str) -> list[str]:
    return _TOKEN.findall(segment)


def _unq(tok: str) -> str:
    return tok[1:-1] if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in "\"'" else tok


KILL_VERBS = {"taskkill", "kill", "pkill", "killall", "stop-process", "spps", "wmic", "fuser", "kill-port", "xargs"}
LIST_VERBS = {"get-process", "gps", "ps"}


def _name(tok: str) -> str:
    return os.path.basename(_unq(tok).strip("{}()\"'").replace("\\", "/")).lower().removesuffix(".exe")


def _verb(toks: list[str], verbs: set[str] = KILL_VERBS) -> tuple[str, list[str]]:
    """조각 안에서 처음 나오는 종료 명령 이름(소문자, .exe 뗀 것)과 그 뒤 낱말 — 맨 앞이 아니어도 (sudo·npx·
    powershell -Command "… { Stop-Process … }" 안)."""
    for i, t in enumerate(toks):
        if _name(t) in verbs:
            return _name(t), [x.strip("{}") for x in toks[i + 1:] if x.strip("{}")]
    return "", []


def parse(cmd: str) -> tuple[set[int], list[tuple[str, str]], list[str]]:
    """명령이 끝낼 대상 — (PID 들, 이름 패턴 [(방식, 패턴)], 알 수 없는 까닭들). 방식: glob(와일드카드·정확한 이름) · regex(부분 일치)."""
    pids: set[int] = set()
    pats: list[tuple[str, str]] = []
    why: list[str] = []
    segs = [s.strip() for s in _SPLIT.split(cmd or "")]
    raw = _SPLIT.findall(cmd or "")
    for i, seg in enumerate(segs):
        if not seg:
            continue
        toks = _tokens(seg)
        verb, args = _verb(toks)
        piped_in = i > 0 and i - 1 < len(raw) and raw[i - 1] == "|"
        low = [_unq(a).lower() for a in args]
        if verb == "taskkill":
            j = 0
            while j < len(low):
                a = low[j].lstrip("/-")
                if a == "pid" and j + 1 < len(low):
                    if low[j + 1].isdigit():
                        pids.add(int(low[j + 1]))
                    else:
                        why.append("taskkill /PID 에 숫자가 아닌 값")
                    j += 2
                    continue
                if a == "im" and j + 1 < len(low):
                    pats.append(("glob", low[j + 1]))
                    j += 2
                    continue
                if a == "fi":
                    why.append("taskkill /FI 필터")
                j += 1
        elif verb == "kill" and not any(a.lower() in ("-id", "-name", "-processname", "-inputobject") for a in args):
            j, opts_done = 0, False
            while j < len(args):
                a = _unq(args[j])
                if not opts_done and a == "--":
                    opts_done = True
                elif not opts_done and a in ("-s", "-n", "--signal"):
                    j += 1                                    # 다음 낱말은 신호
                elif not opts_done and a in ("-l", "-L", "--list", "--table"):
                    break                                     # 신호 목록 보기 — 끝내지 않는다
                elif not opts_done and re.fullmatch(r"-[A-Za-z]\w*|-\d+", a) and not pids and j == 0:
                    pass                                      # 첫 낱말의 -9·-KILL 은 신호
                elif a.startswith("%"):
                    pass                                      # 셸 자신의 작업 번호
                elif _UNREADABLE.search(a):
                    why.append("kill 대상이 변수·명령 치환")
                elif re.fullmatch(r"-\d+", a):
                    why.append("kill 음수 번호 — 프로세스 그룹 전체(-1 이면 사용자의 모든 프로세스)")
                elif a.isdigit():
                    pids.add(int(a))
                j += 1
            if piped_in:
                why.append("kill 대상이 파이프로 들어옴")
        elif verb == "pkill":
            j, pat = 0, None
            while j < len(args):
                a = _unq(args[j])
                if a in ("-f", "--full"):
                    why.append("pkill -f — 명령줄 패턴")
                elif a in ("-u", "-U", "-g", "-G", "-P", "-s", "-t", "--signal", "--uid", "--euid", "--group", "--parent", "--session"):
                    if a in ("-u", "-U", "-g", "-G", "-s", "-t", "--uid", "--euid", "--group", "--session"):
                        why.append(f"pkill {a} — 사용자·그룹·세션 단위")
                    j += 1
                elif a.startswith("-"):
                    pass
                else:
                    pat = a
                j += 1
            if pat is not None:
                exact = "-x" in args or "--exact" in args
                pats.append(("regex", f"^(?:{pat})$" if exact else pat))
        elif verb == "killall":
            regex = any(_unq(a) in ("-m", "-r", "--regexp") for a in args)
            for j, a in enumerate(args):
                a = _unq(a)
                if a in ("-u", "--user"):
                    why.append("killall -u — 사용자의 모든 프로세스")
                elif a.startswith("-"):
                    continue
                elif j > 0 and _unq(args[j - 1]) in ("-s", "--signal", "-u", "--user", "-o", "-y"):
                    continue
                else:
                    pats.append(("regex", a) if regex else ("glob", a.lower()))
        elif verb in ("stop-process", "spps") or (verb == "kill" and any(a.lower() in ("-id", "-name", "-processname") for a in args)):
            got = False
            j = 0
            while j < len(args):
                a = _unq(args[j]).lower()
                if a in ("-id",) and j + 1 < len(args):
                    vals = _unq(args[j + 1])
                    if _UNREADABLE.search(vals):
                        why.append("Stop-Process -Id 가 변수")
                    else:
                        pids |= {int(x) for x in re.findall(r"\d+", vals)}
                    got = True
                    j += 2
                    continue
                if a in ("-name", "-processname") and j + 1 < len(args):
                    vals = _unq(args[j + 1])
                    if _UNREADABLE.search(vals):
                        why.append("Stop-Process -Name 이 변수")
                    else:
                        pats += [("glob", x.lower()) for x in re.split(r"\s*,\s*", vals) if x]
                    got = True
                    j += 2
                    continue
                if a == "-inputobject":
                    why.append("Stop-Process -InputObject")
                j += 1
            if not got:
                prev = segs[i - 1] if piped_in else ""
                pverb, pargs = _verb(_tokens(prev), LIST_VERBS) if prev else ("", [])
                simple = pverb in ("get-process", "gps", "ps") and pargs and all(
                    not x.startswith("-") or x.lower() == "-name" for x in pargs)
                if simple and not any(_UNREADABLE.search(x) for x in pargs):
                    pats += [("glob", _unq(x).lower()) for x in pargs if x.lower() != "-name"]
                else:
                    why.append("Stop-Process 대상이 파이프로 들어옴")
        elif verb == "wmic" and re.search(r"\b(?:delete|terminate)\b", seg, re.I):
            w = seg
            ids = re.findall(r"processid\s*=\s*(\d+)", w, re.I)
            names = re.findall(r"\bname\s*=\s*['\"]?([\w.*-]+)", w, re.I)
            if re.search(r"commandline|like", w, re.I) or not (ids or names):
                why.append("wmic 조건 — 대상을 알 수 없음")
            pids |= {int(x) for x in ids}
            pats += [("glob", x.lower()) for x in names]
        elif verb in ("fuser",) and "-k" in low:
            why.append("fuser -k — 파일·포트를 쓰는 프로세스")
        elif verb == "kill-port":
            why.append("kill-port — 포트를 쓰는 프로세스")
        elif verb == "xargs" and any(_unq(a).lower() in ("kill", "pkill", "taskkill") for a in args):
            why.append("xargs 로 넘긴 대상")
        if ".Kill()" in seg or re.search(r"\.Kill\(\s*\$?\w*\s*\)", seg):
            why.append(".Kill() — 프로세스 객체")
    return pids, pats, list(dict.fromkeys(why))


def targets(cmd: str) -> tuple[set[int], set[str]]:
    """(PID 들, 이름 패턴들) — 패턴의 방식은 parse() 에 있다."""
    pids, pats, _ = parse(cmd)
    return pids, {p for _, p in pats}


def unknown(cmd: str) -> bool:
    """끝낼 대상을 명령만 보고 알 수 없는 종료 명령인가."""
    return bool(parse(cmd)[2])


def _matches(kind: str, pat: str, name: str) -> bool:
    base = name.lower().removesuffix(".exe")
    if kind == "glob":
        p = pat.lower()
        return fnmatch.fnmatchcase(name.lower(), p) or fnmatch.fnmatchcase(base, p.removesuffix(".exe"))
    try:
        return re.search(pat, base, re.I) is not None or re.search(pat, name, re.I) is not None
    except re.error:
        return True  # 읽을 수 없는 패턴 — 누구를 칠지 모르니 친다고 본다


def agent_tree(run: dict) -> set[int] | None:
    """이 실행이 띄운 프로세스 — 에이전트 아래(에이전트 자신·툴킷 도구 서버는 빼고), 앱의 백그라운드 목록(지난 라운드에 띄워 대상
    폴더에서 남아 도는 것 포함), wb_job 의 긴 작업과 모델 내려받기. 아무것도 볼 수 없으면 None."""
    from beom_workbench.core import jobs, procs
    ps = procs._psutil()
    if ps is None:
        return None
    out: set[int] = set()
    seen = False
    apid = run.get("agent_pid")
    if apid:
        try:
            ap = ps.Process(int(apid))
            ct = run.get("agent_ctime")
            if not ct or abs(ap.create_time() - float(ct)) < 2:  # 같은 번호를 다른 프로세스가 쓰면 에이전트가 이미 끝난 것
                out |= {k.pid for k in ap.children(recursive=True)}
                seen = True
        except Exception:  # noqa: BLE001 — 끝났거나 볼 권한 없음
            pass
    if run.get("target_root"):
        try:
            procs._MEMO.clear()
            out |= {r["pid"] for r in procs.list_for(run) if r.get("kind") in ("child", "left")}
            seen = True
        except Exception:  # noqa: BLE001
            pass
    for j in (run.get("jobs") or {}).values():
        out |= jobs.pids(j)
    if not seen and not out:
        return None
    return out - {os.getpid()} - ({int(apid)} if apid else set())


def outside(run: dict, cmd: str) -> list[str]:
    """명령이 끝낼 프로세스 가운데 이 실행이 띄우지 않은 것 — 설명 목록 (비었으면 막을 까닭 없음)."""
    pids, pats, why = parse(cmd)
    if why:
        return [f"대상을 명령에서 읽을 수 없는 종료 ({'; '.join(why[:3])}) — 먼저 찾아본 뒤 끝낼 프로세스의 PID 를 숫자로 적는다"]
    if not pids and not pats:
        return []
    from beom_workbench.core import procs
    ps = procs._psutil()
    tree = agent_tree(run)
    if tree is None:  # 사실을 볼 수 없다 — 이름 패턴은 누구 것인지 모르니 막는다 (PID 하나는 권한 규칙대로 묻는다)
        return [f"이름이 {p} 에 맞는 모든 프로세스" for _, p in pats]
    out: list[str] = []
    for pid in sorted(pids):
        if pid in tree:
            continue
        try:
            p = ps.Process(pid)
            line = " ".join(p.cmdline()[:3])[:120] or p.name()
        except Exception:  # noqa: BLE001 — 없는 번호면 끝낼 것도 없다
            continue
        out.append(f"PID {pid} ({line})")
    if pats:
        for p in ps.process_iter(["pid", "name"]):
            nm = p.info.get("name") or ""
            if p.pid in tree or p.pid == os.getpid() or not nm:
                continue
            if any(_matches(k, pat, nm) for k, pat in pats):
                out.append(f"PID {p.pid} ({nm} — 이 실행이 띄우지 않았는데 이름이 맞는 프로세스)")
                if len(out) >= 6:
                    break
    return out


def message(found: list[str]) -> str:
    return ("이 명령은 이 실행이 띄우지 않은 프로세스를 끝낼 수 있다: " + "; ".join(found[:6]) + " — 사용자의 다른 프로그램이나 툴킷일 수 "
            "있다. 네가 띄운 프로세스만 그 PID 로 끝낸다 (이름·패턴으로 끝내는 taskkill /IM·pkill·killall·Stop-Process -Name 은 이 실행의 "
            "것만 맞을 때만 된다). 다른 프로그램이 일을 막고 있으면 끄지 말고 wb_person_ask 로 사용자에게 묻는다.")
