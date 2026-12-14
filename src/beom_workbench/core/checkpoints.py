"""체크포인트 — 라운드마다 대상 폴더의 스냅샷을 남기고, 변경 사항(diff)을 보여 주고, 되돌린다.

사용자의 git 저장소(.git, 인덱스, 브랜치)는 건드리지 않는다. 실행 폴더 안에 따로 둔 숨은 저장소
(<run>/shadow.git)를 GIT_DIR 로, 대상 폴더를 작업 트리로 쓴다. 대상의 .gitignore 는 그대로 존중된다.
"""
from __future__ import annotations

import contextlib
import os
import re
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

from beom_workbench.common.response import ToolError

_SCOPE = threading.local()  # 도구 호출 하나 동안 같은 변경 계산을 다시 하지 않는 메모 (scope())


@contextlib.contextmanager
def scope():
    """한 번의 도구 호출 동안 같은 변경 계산(Checkpoints.changes)의 결과를 다시 쓴다. 인계 한 번이 '바뀐 파일'을 일곱 곳에서 따로 구해 한 번에 5초씩
    같은 계산을 되풀이했다. 에이전트는 도구 결과를 기다리는 중이라 호출 동안 작업 폴더는 그대로이고, 그 호출이 폴더를 바꾸면(snapshot·되돌리기)
    메모를 비운다. 호출이 끝나면 버린다 — 시간으로 재사용하지 않아 다음 호출은 언제나 지금 폴더를 본다."""
    prev = getattr(_SCOPE, "memo", None)
    _SCOPE.memo = {} if prev is None else prev
    try:
        yield
    finally:
        if prev is None:
            _SCOPE.memo = None


def _forget() -> None:
    memo = getattr(_SCOPE, "memo", None)
    if memo is not None:
        memo.clear()

# 프로그램 설명서 — 툴킷이 작업 폴더 맨 위에 만드는 공유용 문서(app/manual.py). 프로그램이 아니라서 스냅샷·변경 탭·작업 브랜치 커밋에서
# 뺀다 (그림이 든 큰 파일이 저장소에 커밋되거나, 설명서가 자기 '바뀐 파일' 목록에 오르지 않게)
MANUAL_TAG = "프로그램 설명서"
MANUAL_GLOBS = (f"*{MANUAL_TAG}.html", f"*{MANUAL_TAG}.pdf")
# 스냅샷에 넣지 않는 것 — 빌드 결과·의존성·캐시, 그리고 툴킷의 임시 폴더(명령 스크립트·내보내기). 라운드마다 쌓여 숨은 저장소가 불지 않게.
# The owner files an office app keeps beside a document while it is open (Word/Excel "~$name", LibreOffice ".~lock.name#") are not the work:
# they come and go with the window and are held open, so they are left out like other temporary files.
EXCLUDE = [".git/", ".beom-workbench/", "node_modules/", "target/", "__pycache__/", ".venv/", "venv/", "dist/", "build/",
           ".beom/tmp/", ".next/", ".nuxt/", ".turbo/", ".gradle/", ".pytest_cache/", "coverage/", ".cache/", "~$*", ".~lock.*#", *MANUAL_GLOBS]
# 변경 탭·파일 되돌리기에서 빼는 것 — 프로그램이 아닌 툴킷 작업 파일(.beom/: 합격 케이스·첨부)과 검증이 남기는 커버리지 데이터.
# 작업 브랜치 커밋과 같은 기준이다 (프로그램만). 예전 실행의 숨은 저장소가 이미 추적하는 파일도 여기서 걸러진다.
HIDDEN = [":(exclude).beom", ":(exclude,glob)**/.beom/**", ":(exclude,glob)**/.coverage", ":(exclude,glob)**/.coverage.*", ":(exclude,glob)**/htmlcov/**",
          ":(exclude,glob)**/.nyc_output/**", *(f":(exclude,glob)**/{g}" for g in MANUAL_GLOBS)]
MAX_DIFF = 400_000


def hidden(path: str) -> bool:
    """변경 탭에 보이지 않는(되돌리지 않는) 경로인가."""
    p = path.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    name = p.rsplit("/", 1)[-1]
    return p == ".beom" or p.startswith(".beom/") or "/.beom/" in "/" + p or name == ".coverage" or name.startswith(".coverage.") \
        or "/htmlcov/" in "/" + p or "/.nyc_output/" in "/" + p or name.endswith((f"{MANUAL_TAG}.html", f"{MANUAL_TAG}.pdf"))


_LIST_CACHE: dict[str, tuple] = {}


def _git(shadow: Path, root: Path, *args: str, check: bool = True, text: bool = True,
         index: Path | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ, GIT_DIR=str(shadow), GIT_WORK_TREE=str(root), GIT_TERMINAL_PROMPT="0",
               **({"GIT_INDEX_FILE": str(index)} if index else {}),
               GIT_AUTHOR_NAME="beom-workbench", GIT_AUTHOR_EMAIL="checkpoint@beom-workbench.local",
               GIT_COMMITTER_NAME="beom-workbench", GIT_COMMITTER_EMAIL="checkpoint@beom-workbench.local")
    from beom_workbench.core import procjob
    # no clock: a checkpoint of a big tree can take long — it runs while git works, ended only when nothing moves (idle rule)
    argv = ["git", "-c", "core.autocrlf=false", "-c", "core.quotepath=false", *args]
    proc = (procjob.run_live_text if text else procjob.run_live)(argv, cwd=root, env=env)
    if check and proc.returncode != 0:
        raise ToolError("internal", f"git {' '.join(args[:2])} 실패: {(proc.stderr or '')[-400:]}")
    return proc


_UNREADABLE = re.compile(r"^error: unable to index file '(.*)'$")


def _add_all(shadow: Path, root: Path, index: Path | None = None) -> list[str]:
    """Stage the whole folder. A file another program holds open with no sharing (a document open in Word on Windows) cannot be read;
    plain `git add -A` then fails the whole folder, so one open document broke every checkpoint and left the changes tab empty.
    --ignore-errors stages everything else and keeps that file as it was last read; the paths it could not read are returned so the
    caller can say so. Any other failure still raises."""
    proc = _git(shadow, root, "add", "-A", "--ignore-errors", ".", check=False, index=index)
    skipped = unreadable(proc)
    if skipped is None:
        raise ToolError("internal", f"git add 실패: {(proc.stderr or '')[-400:]}")  # cut: display only, git ends its error with the cause (same as _git)
    return skipped


def unreadable(proc: subprocess.CompletedProcess) -> list[str] | None:
    """For a `git add --ignore-errors` result: the paths git could not read ([] when it all went in), or None when it failed for any
    other reason (that failure is real and is reported as it is)."""
    if proc.returncode == 0:
        return []
    lines = (proc.stderr or "").splitlines()
    skipped = [m.group(1) for m in map(_UNREADABLE.match, lines) if m]
    other = [ln for ln in lines if ln.startswith(("fatal:", "error:")) and not _UNREADABLE.match(ln) and not ln.startswith("error: open(")]
    return skipped if skipped and not other else None


def _split_diff(out: str) -> tuple[dict[str, str], str, str]:
    """Split `git diff --raw --numstat -p` into ({path: status letter}, numstat text, patch text). git prints the raw lines
    (":<modes> <ids> <status>\\t<path>"), then the numstat lines, then one empty line, then the patch — the same paths, quoting and
    patch bytes as the separate --name-status, --numstat and plain diff calls. Paths never hold a raw newline (git quotes them),
    so the first empty line is the separator."""
    head, sep, patch = out.partition("\n\n")
    if not sep:
        head, patch = out, ""
    status: dict[str, str] = {}
    stat = []
    for line in head.splitlines():
        if line.startswith(":"):
            parts = line.split("\t")
            if len(parts) >= 2 and parts[0].split():
                status[parts[-1]] = parts[0].split()[-1][:1]
        elif line:
            stat.append(line)
    return status, "\n".join(stat), patch


class Checkpoints:
    def __init__(self, run_dir: Path, target_root: str | Path):
        self.shadow = Path(run_dir) / "shadow.git"
        self.root = Path(target_root)
        self.skipped: list[str] = []  # files the last snapshot could not read (held open by another program) — kept as before

    def _init(self) -> None:
        if not (self.shadow / "HEAD").exists():
            self.shadow.parent.mkdir(parents=True, exist_ok=True)
            from beom_workbench.core import procjob
            cp = procjob.run_live(["git", "init", "--bare", "-q", str(self.shadow)])
            if cp.returncode != 0:
                raise subprocess.CalledProcessError(cp.returncode, cp.args, cp.stdout, cp.stderr)
        info = self.shadow / "info"
        info.mkdir(exist_ok=True)
        want = "\n".join(EXCLUDE) + "\n"
        f = info / "exclude"
        try:
            if f.read_text(encoding="utf-8") == want:
                return
        except OSError:
            pass
        f.write_text(want, encoding="utf-8")  # 예전 실행의 숨은 저장소도 새 제외 목록을 쓰게

    def snapshot(self, label: str) -> str | None:
        """지금 대상 폴더 상태를 기록. 바뀐 게 없으면 새로 만들지 않고 마지막 것을 돌려준다."""
        self.root.mkdir(parents=True, exist_ok=True)
        _forget()  # 폴더 상태를 새로 기록한다 — 이 도구 호출에서 구해 둔 변경 계산은 낡았다
        self._init()
        self.skipped = _add_all(self.shadow, self.root)
        head = _git(self.shadow, self.root, "rev-parse", "-q", "--verify", "HEAD", check=False).stdout.strip()
        if head and not _git(self.shadow, self.root, "diff", "--cached", "--quiet", check=False).returncode:
            return head
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _git(self.shadow, self.root, "commit", "-q", "--allow-empty", "-m", f"{label}\n\n{stamp}")
        _git(self.shadow, self.root, "gc", "--auto", "--quiet", check=False)  # 라운드가 쌓여도 크기가 불지 않게 (필요할 때만 압축)
        return _git(self.shadow, self.root, "rev-parse", "HEAD").stdout.strip()

    def _stamp(self) -> tuple:
        """체크포인트가 새로 생겼는지 — 브랜치 참조 파일의 수정 시각 (앱이 자주 다시 읽어도 git 을 부르지 않게)."""
        out = []
        for p in (self.shadow / "refs" / "heads", self.shadow / "packed-refs"):
            try:
                if p.is_dir():
                    out += sorted((f.name, f.stat().st_mtime_ns, f.stat().st_size) for f in p.iterdir())
                else:
                    out.append((p.name, p.stat().st_mtime_ns))
            except OSError:
                pass
        return tuple(out)

    def list(self) -> list[dict]:
        if not (self.shadow / "HEAD").exists() or not Path(self.root).is_dir():  # 작업 폴더를 지웠으면 되돌릴 곳도 없다 (git 이 그 폴더에서 못 돈다)
            return []
        key = str(self.shadow)
        stamp = self._stamp()
        hit = _LIST_CACHE.get(key)
        if hit and hit[0] == stamp:
            return [dict(r) for r in hit[1]]
        # %T: the content of the snapshot — a folder put back to an earlier state is not a new state (runner._round_repeats)
        out = _git(self.shadow, self.root, "log", "--format=%H%x1f%s%x1f%cI%x1f%T", check=False).stdout
        rows = []
        for line in out.splitlines():
            h, s, at, tree = (line.split("\x1f") + ["", "", ""])[:4]
            if h:
                rows.append({"id": h, "label": s, "at": at, "tree": tree})
        _LIST_CACHE[key] = (stamp, rows)
        return [dict(r) for r in rows]

    def changes(self, base: str | None = None, detail: bool = True, limit: int | None = MAX_DIFF) -> dict:
        """처음(또는 base) 체크포인트 대비 지금 대상 폴더의 변경 — 파일 목록과 diff.
        detail=False: 어느 파일이 바뀌었나(경로·상태)만 — 줄 수·diff 본문은 만들지 않는다. 호출 열여섯 곳 중 열넷은 경로만 쓰는데(가드·린트 대상·
        새 대화 전달 등) 저장소 여덟 개의 diff 본문까지 만드느라 한 번에 11초가 걸렸다. 화면의 변경 탭과 코드 리뷰만 본문이 필요하다.
        limit: how much diff text to keep (None = all). The changes tab keeps MAX_DIFF; the code review takes all of it and picks the code
        files itself — capping first let a large lockfile diff push every code file out, and the review read as "nothing to review"."""
        cps = self.list()
        if not cps:
            return {"files": [], "diff": "", "base": None}
        base = base or cps[-1]["id"]
        memo = getattr(_SCOPE, "memo", None)
        key = (str(self.shadow), str(self.root), base, limit)
        if memo is not None:  # 이 도구 호출에서 이미 구한 같은 계산 — 본문까지 구한 것이 있으면 경로만 원하는 쪽도 그것을 쓴다
            full = memo.get(key + (True,))
            hit = full if full is not None else memo.get(key + (detail,))
            if hit is not None:
                files = [dict(f) if detail else {**f, "added": None, "removed": None} for f in hit["files"]]
                return {**hit, "files": files, **({} if detail else {"diff": "", "truncated": False})}
        out = self._changes(base, detail, limit)
        if memo is not None:
            memo[key + (detail,)] = out
        return {**out, "files": [dict(f) for f in out["files"]]}

    def _changes(self, base: str, detail: bool, limit: int | None = MAX_DIFF) -> dict:
        self._init()
        # 화면용 비교는 따로 둔 인덱스로 — 라운드 스냅샷(실행기)과 같은 인덱스를 동시에 잠그지 않게
        idx = self.shadow / "index.view"
        skipped = [p for p in _add_all(self.shadow, self.root, index=idx) if not hidden(p)]
        spec = ["--", ".", *HIDDEN]
        if detail:  # statuses, line counts and the patch from one git diff (--raw --numstat -p) instead of three
            status, stat, diff = _split_diff(_git(self.shadow, self.root, "diff", "--cached", "--no-renames", "--raw", "--numstat",
                                                  "-p", base, *spec, check=False, index=idx).stdout)
        else:
            names = _git(self.shadow, self.root, "diff", "--cached", "--name-status", "--no-renames", base, *spec, check=False,
                         index=idx).stdout
            stat, diff, status = "", "", {}
            for line in names.splitlines():
                parts = line.split("\t")
                if len(parts) >= 2:
                    status[parts[-1]] = parts[0][0]
        if skipped:  # a file that could not be read is not "deleted" or "unchanged" — it is reported apart, not guessed
            gone = set(skipped)
            status = {k: v for k, v in status.items() if k not in gone}
            stat = "\n".join(ln for ln in stat.splitlines() if ln.split("\t")[-1] not in gone)
            diff = "".join(part for part in re.split(r"(?m)^(?=diff --git )", diff)
                           if not any(part.startswith(f"diff --git a/{g} b/{g}\n") for g in gone))
        nested = self._nested(base)
        files = []
        if detail:
            for line in stat.splitlines():
                parts = line.split("\t")
                if len(parts) == 3:
                    add, rem, path = parts
                    path = path.split(" => ")[-1].rstrip("}") if " => " in path else path
                    if path in nested:
                        continue  # 안의 저장소는 커밋 하나(gitlink)로만 남는다 — 아래에서 파일로 펼친다
                    files.append({"path": path, "added": None if add == "-" else int(add), "removed": None if rem == "-" else int(rem),
                                  "status": status.get(path, "M")})
        else:
            files = [{"path": p, "added": None, "removed": None, "status": st} for p, st in status.items() if p not in nested]
        # 안의 저장소는 서로 독립이라 함께 돌려도 된다 (git 호출이 대부분 기다림 — 여덟 개를 차례로 돌리면 8배) — 결과 순서는 그대로
        items = list(nested.items())
        if len(items) > 1:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(4, len(items))) as pool:
                results = list(pool.map(lambda kv: self._nested_changes(kv[0], kv[1], detail), items))
        else:
            results = [self._nested_changes(rel, start, detail) for rel, start in items]
        for got, d in results:
            files += got
            if limit is None or len(diff) < limit:
                diff += d
        if limit is None:
            return {"files": files, "diff": diff, "truncated": False, "base": base, "skipped": skipped}
        return {"files": files, "diff": diff[:limit], "truncated": len(diff) > limit, "base": base, "skipped": skipped}

    def _nested(self, base: str) -> dict[str, str | None]:
        """대상 폴더 안의 다른 git 저장소(여러 저장소 작업 공간·별도 작업 폴더) — {상대 경로: 비교할 시작 커밋}.
        체크포인트는 이런 저장소를 그때 커밋 하나(gitlink)로만 남겨, 저장소 안의 파일 변경(특히 커밋하지 않은 것)이 '바뀐 파일'에 하나도
        나오지 않았다 (실험: 바꾼 파일만 린트하려다 목록이 비어 저장소 전체를 린트해 시간 초과, 라운드 끝 규칙 검사도 저장소 안을 못 봄).
        시작 커밋: 그 체크포인트의 gitlink, 그때 없던 저장소(실행 중에 받은 것)는 원격 기본 브랜치 (inbox.files_at_start 와 같은 기준)."""
        from beom_workbench.core import workbranch
        out: dict[str, str | None] = {}
        for p in workbranch.child_repos(self.root):
            try:
                rel = p.relative_to(self.root).as_posix()
            except ValueError:
                continue
            if hidden(rel):
                continue
            ls = _git(self.shadow, self.root, "ls-tree", base, "--", rel, check=False).stdout.split()
            sha = ls[2] if len(ls) >= 3 and ls[0] == "160000" else None
            if not sha:
                sha = next((r for r in ("origin/HEAD", "origin/main", "origin/master")
                            if workbranch._git(p, "rev-parse", "-q", "--verify", r).returncode == 0), None)
            out[rel] = sha
        return out

    def _nested_changes(self, rel: str, start: str | None, detail: bool = True) -> tuple[list[dict], str]:
        """안의 저장소 하나에서 시작 커밋 대비 지금 작업 트리의 변경 (커밋한 것·안 한 것·새 파일) — 대상 폴더 기준 경로로.
        detail=False 면 경로·상태만 (줄 수·diff 본문은 만들지 않는다)."""
        from beom_workbench.core import workbranch
        repo = self.root / rel
        files: list[dict] = []
        if not start:
            return files, ""
        diff = ""
        if detail:  # statuses, line counts and the patch from one git diff (--raw --numstat -p) instead of three
            status, stat, diff = _split_diff(workbranch._git(repo, "diff", "--no-renames", "--raw", "--numstat", "-p",
                                                             f"--src-prefix=a/{rel}/", f"--dst-prefix=b/{rel}/", start, "--").stdout)
        else:
            names = workbranch._git(repo, "diff", "--name-status", "--no-renames", start, "--").stdout
            status = {ln.split("\t")[-1]: ln.split("\t")[0][:1] for ln in names.splitlines() if "\t" in ln}
        if detail:
            for ln in stat.splitlines():
                parts = ln.split("\t")
                if len(parts) == 3:
                    add, rem, path = parts
                    files.append({"path": f"{rel}/{path}", "added": None if add == "-" else int(add),
                                  "removed": None if rem == "-" else int(rem), "status": status.get(path, "M")})
        else:
            files += [{"path": f"{rel}/{p}", "added": None, "removed": None, "status": st} for p, st in status.items()]
        for path in workbranch._git(repo, "ls-files", "--others", "--exclude-standard").stdout.splitlines():
            if path.strip():
                files.append({"path": f"{rel}/{path.strip()}", "added": None, "removed": 0, "status": "A"})
        return files, diff

    def found_at(self, base: str, needles: list[str]) -> set[str]:
        """그 체크포인트의 파일들에 있던 글자 — 찾는 글 중 어느 것이 그때 이미 있었나 (git grep 한 번)."""
        # Every needle is looked for (a cap left values past it reported as new). git grep reads all of them from a pattern file
        # in one call and prints the lines holding any of them; each needle is then checked against those lines — not with -o,
        # which prints one of two overlapping matches and so missed a needle inside a longer one. A needle with a line break can
        # never match a single line, so it is not passed to git.
        needles = [n for n in dict.fromkeys(needles) if n and "\n" not in n and "\r" not in n]
        if not needles or not (self.shadow / "HEAD").exists():
            return set()
        import tempfile
        fd, pat = tempfile.mkstemp(prefix="grep-", suffix=".txt", dir=str(self.shadow))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(("\n".join(needles) + "\n").encode("utf-8"))
            out = _git(self.shadow, self.root, "grep", "-h", "-F", "-I", "-f", pat, base, "--", ".", *HIDDEN, check=False).stdout
        finally:
            with contextlib.suppress(OSError):
                os.unlink(pat)
        text = "\n".join(ln[len(base) + 1:] if ln.startswith(base + ":") else ln for ln in out.splitlines())
        return {n for n in needles if n in text}

    def revert_paths(self, base: str, paths: list[str]) -> list[str]:
        """파일 몇 개만 그 체크포인트 상태로 — 그때 없던 파일은 지운다. 툴킷 작업 파일(.beom)은 건드리지 않는다."""
        done = []
        _forget()  # 파일을 되돌린다 — 구해 둔 변경 계산은 낡았다
        nested = self._nested(base) if any("/" in str(r) for r in paths) else {}
        for rel in paths:
            if hidden(rel):
                continue
            target = (self.root / rel).resolve()
            if not target.is_relative_to(self.root.resolve()) or target == self.root.resolve():  # 문자열 접두어가 아니라 경로 경계로 (app 과 app2 를 가른다)
                continue
            top = next((n for n in nested if str(rel).startswith(n + "/")), None)
            if top is not None:
                # 안의 저장소 파일 — 체크포인트에는 커밋 하나로만 있어 그 저장소의 시작 커밋에서 되살린다 (체크포인트에 없다고 지우면
                # 원래 있던 파일을 지운다). 시작 커밋을 모르면 손대지 않는다
                start, inner = nested[top], str(rel)[len(top) + 1:]
                if not start:
                    continue
                from beom_workbench.core import workbranch
                repo = self.root / top
                if workbranch._git(repo, "cat-file", "-e", f"{start}:{inner}").returncode == 0:
                    if workbranch._git(repo, "checkout", "-q", start, "--", inner).returncode == 0:
                        done.append(rel)
                elif target.is_file():
                    target.unlink()
                    done.append(rel)
                continue
            # 실제로 되돌린 것만 센다 — 폴더(따로 쓰는 저장소 등)처럼 되돌릴 수 없는 것을 '되돌렸다'고 알리면 에이전트가 없는 일을 믿는다
            if _git(self.shadow, self.root, "cat-file", "-e", f"{base}:{rel}", check=False).returncode == 0:
                if _git(self.shadow, self.root, "checkout", "-q", base, "--", rel, check=False).returncode == 0:
                    done.append(rel)
            elif target.is_file():
                target.unlink()
                done.append(rel)
        return done

    def restore(self, checkpoint: str) -> dict:
        """대상 폴더를 그 체크포인트 상태로 되돌린다. 되돌리기 전 상태도 체크포인트로 남겨 다시 되돌릴 수 있다."""
        known = {c["id"] for c in self.list()}
        if checkpoint not in known:
            raise ToolError("not_found", "없는 체크포인트")
        before = self.snapshot("되돌리기 전")
        # 툴킷 작업 폴더(.beom — 합격 케이스·보조 파일)와 커버리지 기록은 되돌리지 않는다 — 변경 탭·파일 되돌리기와 같은 기준
        added = _git(self.shadow, self.root, "diff", "--name-only", "--no-renames", "--diff-filter=A", checkpoint, before,
                     "--", ".", *HIDDEN).stdout.splitlines()
        added = [rel for rel in added if not hidden(rel)]
        for rel in added:
            p = (self.root / rel)
            if p.is_file() and p.resolve().is_relative_to(self.root.resolve()):  # 경로 경계로 — 접두어만 같은 옆 폴더의 파일을 지우지 않는다
                p.unlink()
        _git(self.shadow, self.root, "checkout", "-q", checkpoint, "--", ".", *HIDDEN)
        after = self.snapshot("되돌림")
        return {"restored": checkpoint, "removed_files": added, "undo": before, "now": after}
