"""External design anti-pattern detector — a maintained open-source rule set (deterministic, 60+ rules for the 'generated look'
and for craft problems such as occluded text or one-word lines), run by the toolkit on the screens the design check opens.

The toolkit owns the installation: an npm package pinned to one version, installed once into the toolkit's own folder (its engine
is a native binary — no Node is needed to run it afterwards), and its settings folder points inside the toolkit's home so nothing
is written to the user's home. When it cannot be installed (no npm, offline), the design check runs on with its own rules."""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

from beom_workbench.core import procjob

PACKAGE = "impeccable@4.13.2"   # the detector, pinned (4.13.2: same rules and JSON as 4.10.0 on our mockups, checked 2026-12-04)
_TARGET = ({"win32": "windows", "darwin": "darwin"}.get(sys.platform, "linux") + "-"
           + ("arm64" if __import__("beom_workbench.common.arch", fromlist=["is_arm64"]).is_arm64() else "x64"))
_EXE = "impeccable.exe" if sys.platform == "win32" else "impeccable"
# Rules about the generated look (the rest are craft problems)
SLOP = "slop"


def folder(settings) -> Path:
    return Path(settings.home) / "tools" / "design-detector"


def binary(settings) -> Path | None:
    exe = folder(settings) / "node_modules" / "@impeccable" / f"cli-{_TARGET}" / "bin" / _EXE
    return exe if exe.is_file() else None


def _env(settings) -> dict:
    home = folder(settings) / "home"
    home.mkdir(parents=True, exist_ok=True)
    cfg = home / "config.json"
    if not cfg.is_file():
        cfg.write_text(json.dumps({"telemetry": False}), encoding="utf-8")  # no usage data leaves the machine
    env = {**os.environ, "IMPECCABLE_HOME": str(home), "DO_NOT_TRACK": "1"}
    return env


def _installed_version(settings) -> str:
    try:
        return json.loads((folder(settings) / "node_modules" / "impeccable" / "package.json").read_text(encoding="utf-8")).get("version") or ""
    except (OSError, ValueError):
        return ""


def _npm_sig(npm: str) -> str:
    try:
        st = os.stat(npm)
        return f"{npm}|{st.st_mtime_ns}|{PACKAGE}"
    except OSError:
        return f"{npm}|{PACKAGE}"


def last_failure(settings) -> dict | None:
    """The last failed install, if it still holds ({"at", "error"}) — shown to the person with the scan's error."""
    try:
        return json.loads((folder(settings) / ".install-failed").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def forget_failure(settings) -> None:
    """wb_doctor re-checks from scratch: a network or npm problem the person fixed is tried again."""
    (folder(settings) / ".install-failed").unlink(missing_ok=True)


def ensure(settings, timeout: int | None = None) -> Path | None:
    """The detector's binary — installs it once if npm is there (and again when the pinned version changes; if that update cannot be
    installed now, the installed older version keeps working). None when it cannot be had now.
    A failed install is not repeated on every check while what decided it is the same (the npm and the pinned version); a changed
    npm, a new pin or wb_doctor tries again — not a fixed day. The install runs while it works (no clock)."""
    exe = binary(settings)
    if exe and _installed_version(settings) == PACKAGE.split("@", 1)[1]:
        return exe
    old = exe
    root = folder(settings)
    mark = root / ".install-failed"
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        return old
    if (last_failure(settings) or {}).get("sig") == _npm_sig(npm):
        return old
    root.mkdir(parents=True, exist_ok=True)
    if not (root / "package.json").is_file():
        (root / "package.json").write_text(json.dumps({"name": "beom-design-detector", "private": True}), encoding="utf-8")
    why = ""
    try:
        argv = [npm, "install", PACKAGE, "--no-audit", "--no-fund", "--ignore-scripts", "--loglevel", "error"]
        cp = (procjob.run_live(argv, cwd=root, env=_env(settings), shell=sys.platform == "win32", settings=settings) if timeout is None
              else procjob.run(argv, cwd=root, timeout=timeout, env=_env(settings), shell=sys.platform == "win32"))
        ok = cp.returncode == 0
        why = (cp.stdout + cp.stderr).decode("utf-8", "replace").strip()[-300:]  # cut: the end of npm's error is shown; the rest is npm's log
    except subprocess.TimeoutExpired as e:
        ok, why = False, f"npm install 이 {procjob.stalled_text(e)}"
    except (OSError, subprocess.SubprocessError) as e:
        ok, why = False, str(e)
    exe = binary(settings)
    if not (ok and exe):
        try:
            mark.write_text(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "sig": _npm_sig(npm), "error": why or "설치 뒤 실행 파일이 없음"},
                                       ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return old if old and old.is_file() else None
    try:
        mark.unlink()
    except OSError:
        pass
    return exe


def is_address(target: str) -> bool:
    return str(target).lower().startswith(("http://", "https://"))


def _rows(stdout: str) -> list | None:
    """The detector's findings from its JSON, None when it wrote none that can be read."""
    try:
        raw = json.loads(stdout or "[]")
    except ValueError:
        return None
    rows = raw if isinstance(raw, list) else raw.get("findings") if isinstance(raw, dict) else None
    return rows if isinstance(rows, list) else None


def _notes(stderr: str) -> list[str]:
    """What the detector says it did not read (its "note:" lines, e.g. a pixel pass it gave up) — never dropped: the caller shows it."""
    return list(dict.fromkeys(line.strip() for line in stderr.splitlines() if line.strip().lower().startswith("note:")))


def _held(settings, argv: list[str], urls: list[str], viewport: str | None, timeout: int | None) -> list[dict] | None:
    """Each address opened in the toolkit's own browser engine and read there by the detector (app/hold.py says why: the detector's
    own browser stalls for minutes while another job fills the graphics card). → the pages in the order of urls, or None when
    the engine is not installed or ended without a result — then the detector's own browser reads the addresses, as before."""
    from beom_workbench.core import screens
    if not screens.available():
        return None
    size = [int(x) for x in viewport.lower().split("x")] if viewport else [1280, 800]
    spec = json.dumps({"urls": urls, "argv": argv, "size": size}).encode("utf-8")
    cmd = [sys.executable, "-m", "beom_workbench.app.hold"]
    env = screens.engine_env(_env(settings))
    try:
        # no clock, like the direct scan below: the tree (engine and detector) is ended only when it does nothing at all
        cp = (procjob.run_live(cmd, input=spec, env=env, settings=settings) if timeout is None
              else procjob.run(cmd, input=spec, timeout=timeout, env=env))
    except (subprocess.TimeoutExpired, OSError):
        return None
    for line in reversed(cp.stdout.decode("utf-8", "replace").splitlines()):
        try:
            got = json.loads(line)
        except ValueError:
            continue
        if isinstance(got, dict) and isinstance(got.get("pages"), list) and len(got["pages"]) == len(urls):
            return got["pages"]
    return None


def scan(settings, targets: list[str], viewport: str | None = None, timeout: int | None = None) -> dict:
    """Run the detector on files or URLs → {"ok", "findings": [{rule, name, category, severity, where, snippet}], "error"?,
    "unscanned"?: the addresses it could not read (not checked — never clean), "notes"?: what it says it left unread}.
    ok is False only when nothing was read."""
    targets = [t for t in targets if t]
    if not targets:
        return {"ok": True, "findings": []}
    exe = ensure(settings)
    if not exe:
        fail = last_failure(settings)
        return {"ok": False, "findings": [], "error": "외부 디자인 검출기를 설치하지 못함 — "
                + (f"{fail.get('at')} 설치 실패: {fail.get('error')} (npm 을 고친 뒤 wb_doctor 로 다시 시도)" if fail else "npm 이 없음")}
    # The same address once: screens that differ only by clicks share one URL, and the detector only loads the page
    targets = list(dict.fromkeys(targets))
    base = [str(exe), "detect", "--json", "--no-config"]
    urls = [t for t in targets if is_address(t)]
    rows, notes, unscanned, errors, read = [], [], [], [], 0
    held = _held(settings, base, urls, viewport, timeout) if urls else []
    direct = targets if held is None else [t for t in targets if not is_address(t)]
    for page in held or []:
        got = _rows(page.get("out") or "") if page.get("loaded") and page.get("code") is not None else None
        notes += _notes(page.get("err") or "")
        if got is None:
            unscanned.append(page.get("url"))
            said = (page.get("err") or "결과를 읽지 못함").strip()[-200:]  # cut: the end of the detector's error says what failed
            errors.append(f"{page.get('url')}: " + ("페이지가 열리지 않음" if not page.get("loaded") else said))
            continue
        read += 1
        rows += got
    if direct:
        argv = [*base, *(["--viewport", viewport] if viewport else []), *direct]
        try:
            # It drives a headless browser: run as a tree that ends with the call (a browser left holding subprocess.run's pipes kept
            # a design check waiting 20 minutes past this limit)
            # no clock: many pages take long; the detector is ended only when its tree (and its browser) does nothing at all
            cp = (procjob.run_live(argv, env=_env(settings), settings=settings) if timeout is None
                  else procjob.run(argv, timeout=timeout, env=_env(settings)))
            stdout, stderr = cp.stdout.decode("utf-8", "replace"), cp.stderr.decode("utf-8", "replace")
            got = _rows(stdout)
            notes += _notes(stderr)
            if got is None:
                errors.append((stderr or "결과를 읽지 못함")[-200:])
            else:
                read += 1
                rows += got
        except subprocess.TimeoutExpired as e:
            errors.append(f"검출기가 {procjob.stalled_text(e)}")
        except OSError as e:
            errors.append(str(e)[:200])
    error = "; ".join(dict.fromkeys(e for e in errors if e))
    if not read:
        return {"ok": False, "findings": [], "error": error or "결과를 읽지 못함", **({"notes": notes} if notes else {})}
    out = []
    for f in rows:
        if not isinstance(f, dict):
            continue
        where = str(f.get("file") or "")
        if f.get("line"):
            where += f":{f['line']}"
        out.append({"rule": str(f.get("antipattern") or f.get("rule") or ""), "name": str(f.get("name") or "")[:120],
                    "category": str(f.get("category") or ""), "severity": str(f.get("severity") or ""),
                    "where": where[-160:], "snippet": str(f.get("snippet") or f.get("selector") or "")[:120],
                    "description": str(f.get("description") or "")[:240]})
    # Keep every generated-look finding (the studio keeps only those) and cut the rest to fit 60 — cutting first dropped
    # generated-look findings that came after 60 craft ones. total: how many the detector reported before the cut.
    slop = [f for f in out if f["category"] == SLOP]
    rest = [f for f in out if f["category"] != SLOP][:max(0, 60 - len(slop))]
    return {"ok": True, "findings": slop + rest, **({"total": len(out)} if len(slop) + len(rest) < len(out) else {}),
            **({"unscanned": unscanned} if unscanned else {}), **({"error": error} if error else {}),
            **({"notes": list(dict.fromkeys(notes))} if notes else {})}
