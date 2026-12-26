"""화면 케이스 실행 — 페이지를 보이지 않는 브라우저 엔진에 띄워 확인하고 스크린샷을 남긴다 (app/shot.py 를 한 번 띄워 여러 장).

케이스: {"name": "home", "description": "첫 화면", "screen": {"path": "/"} 또는 {"file": "index.html"},
         "expect": {"visible": ["주문하기"], "selectors": ["form button"], "no_errors": true}}
선택: screen.width·height (기본 1280×800), screen.mobile=true (390×844), screen.wait_ms.
file 에 #조각·?질의 를 붙일 수 있다 ({"file": "index.html#q=패딩"}).
screen.actions — 열고 나서 차례로: {"fill": "CSS 선택자", "value": "글자"}, {"click": "선택자"},
{"press": "Enter", "on": "선택자"(생략하면 포커스된 요소)}, {"wait_ms": 300}. 그 뒤의 모습을 확인·촬영한다.
브라우저 기본 대화 상자(alert·confirm·prompt)는 툴킷이 답한다 — confirm 은 '확인'이 기본이고, 누르기 전에 {"dialog": "dismiss"} 를
두면 '취소', {"dialog": "넣을 글"} 은 prompt 의 답. 대화 상자에 뜬 글은 visible 로 확인할 수 있다 (결과의 dialogs 에도 남는다).
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from beom_workbench.common.response import ToolError
from beom_workbench.common import jsonlines

MOBILE = (390, 844)
DESKTOP = (1280, 800)


def available() -> bool:
    return importlib.util.find_spec("PySide6") is not None and importlib.util.find_spec("PySide6.QtWebEngineWidgets") is not None


def output_path(path: Path, reserve: int = 0) -> Path:
    """Use the Windows extended path only on local output paths at risk of MAX_PATH."""
    if os.name != "nt":
        return path
    name = os.path.abspath(path)
    if len(name.encode("utf-16-le")) // 2 + reserve < 230 or name.startswith(("\\\\?\\", "\\\\.\\")):
        return path
    prefix = "\\\\?\\"
    if name.startswith("\\\\"):
        return Path(prefix + "UNC" + name[1:])
    return Path(prefix + name)


def page_spec(spec: dict, url: str | None, root, out: str, file_base: str | None = None) -> dict:
    """file_base: 대상 폴더를 내보내는 로컬 주소 (serve_folder) — 파일 화면은 file:// 이 아니라 이 주소로 연다."""
    w, h = MOBILE if spec.get("mobile") else DESKTOP
    if spec.get("file"):
        import re
        from urllib.parse import quote
        m = re.match(r"([^#?]*)(.*)$", str(spec["file"]))
        path, suffix = m.group(1), m.group(2)  # index.html#q=패딩 — 조각·질의는 주소에 붙인다
        full = (root / path).resolve()
        if not full.is_relative_to(root.resolve()) or not full.is_file():
            raise ToolError("invalid_request", f"screen.file 은 대상 폴더 안의 파일이어야 함: {spec['file']}")
        rel = full.relative_to(root.resolve()).as_posix()
        if file_base:
            target = f"{file_base}/{quote(rel)}{quote(suffix, safe='#?=&/%+:,;@')}"
        else:
            target = full.as_uri() + quote(suffix, safe="#?=&/%+:,;@")
    elif url is not None:
        from beom_workbench.core.port import check_url
        target = url.rstrip("/") + (spec.get("path") or "/")
        check_url(target)
    else:
        raise ToolError("invalid_request", "화면 케이스에는 screen.file(로컬 파일) 또는 screen.path + 서버 주소(*_url)가 필요함")
    acts = spec.get("actions") or []
    if isinstance(acts, list):  # 선택 칸 고르기 — fill 이 select 의 값도 바꾼다 (실험 177: 고르는 동작이 없다고 보고 키보드 ↓ 로 돌아갔다)
        acts = [{**{k: v for k, v in a.items() if k != "select"}, "fill": a["select"]} if isinstance(a, dict) and "select" in a else a
                for a in acts]
    if not isinstance(acts, list) or any(not isinstance(a, dict) or not (set(a) & {"fill", "click", "dblclick", "press", "wait_ms", "dialog", "reload"})
                                         or set(a) - {"fill", "value", "click", "dblclick", "press", "on", "wait_ms", "dialog", "reload"} for a in acts):
        raise ToolError("invalid_request", "웹 화면의 actions 는 [{fill, value} (선택 칸도, {select, value} 도 된다) | {click} | {dblclick} | {press, on?} | {wait_ms} | "
                                           "{dialog: accept·dismiss·prompt 에 넣을 글} | {reload: true} (같은 브라우저 저장소를 둔 채 페이지를 다시 연다. "
                                           "새로고침 뒤에도 남는지)] 목록")
    # every action is kept — no count limit (it came from a whole-capture clock that is gone); the case's own waits are part of
    # its page time (see the page's progress window in app/shot.py)
    now = _now_of(spec.get("now"))
    return {"url": target, "out": out, "width": int(spec.get("width") or w), "height": int(spec.get("height") or h),
            "wait_ms": int(spec.get("wait_ms") or 800), "actions": acts, **({"audit": True} if spec.get("audit") else {}),
            # between: also measure the layout at the widths where the page's own layout changes between the phone width
            # and this one (app/shot.py WIDTHS_JS) — the design check asks for it on its desktop pass
            **({"audit_from": MOBILE[0]} if spec.get("audit") and spec.get("between") and not spec.get("mobile") else {}),
            **({"now": now} if now else {})}


def _now_of(v) -> str:
    """screen.now — 페이지의 '지금' 시각 (그 시각에서 시계가 흐른다). 날짜·시각에 따라 달라지는 동작(지난 것·기한·주가 바뀜)을 실제
    오늘 날짜에 기대지 않고 정한 시각으로 확인한다 — 오늘에 기대는 케이스는 날마다 결과가 바뀌고, 지난 날짜의 동작은 시험할 수 없었다."""
    if v in (None, ""):
        return ""
    from datetime import datetime
    try:
        datetime.fromisoformat(str(v))
    except ValueError:
        raise ToolError("invalid_request", f"screen.now 는 ISO 날짜·시각이어야 함 (예: \"2026-12-07T09:00\", 시간대 없이 쓰면 그 PC 의 현지 시각): {v}")
    return str(v)


class serve_folder:
    """대상 폴더만 127.0.0.1 로 내보낸다 — 페이지가 file:// 로 디스크의 다른 파일을 읽지 못하게."""

    def __init__(self, root):
        import functools
        from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

        class Quiet(SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def parse_request(self):  # 이 서버 주소로 온 요청만 — 다른 이름으로 우회(DNS rebinding)해 오는 페이지는 거절
                ok = super().parse_request()
                if ok and (self.headers.get("Host") or "") != f"127.0.0.1:{self.server.server_address[1]}":
                    self.send_error(403)
                    return False
                return ok

            def translate_path(self, path):  # 심볼릭 링크로 대상 폴더 밖 파일을 읽지 못하게 — 실제 위치가 밖이면 없는 파일로
                full = super().translate_path(path)
                real, base = os.path.realpath(full), os.path.realpath(root_str)
                if real != base and not real.startswith(base.rstrip(os.sep) + os.sep):
                    return os.path.join(base, "__outside__")
                # 화면에 필요 없는 비밀·기록은 내보내지 않는다 — git 내부, .env, 툴킷 기록(.beom 의 brief 화면 설계·looks 디자인 시안·
                # design 디자인 스튜디오의 작업 시안은 예외 — 막혀 있어 스튜디오의 디자이너·리뷰어가 시안을 보지 못한 채 점수를 냈다)
                parts = [x.lower() for x in os.path.relpath(real, base).split(os.sep)]
                # .beom/tmp/baseline-… 는 시작 전 모습 그대로 꺼낸 대상 폴더 — 고친 기존 화면을 그때 모습으로 견줄 때 연다
                start = parts[:2] == [".beom", "tmp"] and len(parts) > 2 and parts[2].startswith("baseline-")
                if ".git" in parts or any(x.startswith(".env") for x in parts) or (
                        parts[:1] == [".beom"] and parts[1:2] not in (["brief"], ["looks"], ["design"]) and not start):
                    return os.path.join(base, "__hidden__")
                return full

            def guess_type(self, path):  # 글자 파일은 UTF-8 이라고 알려 준다 (meta charset 이 없는 페이지의 한글이 깨지지 않게)
                t = super().guess_type(path)
                if t.startswith("text/") or t in ("application/javascript", "application/json", "image/svg+xml"):
                    t += "; charset=utf-8"
                return t

        root_str = str(root)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=root_str))
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def __enter__(self):
        import threading
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.srv.shutdown()
        self.srv.server_close()


def _capture_results(stdout: bytes, count: int) -> list[dict]:
    """Restore completed pages after a child process exit. Never match results by arrival order."""
    rows = {}
    for line in jsonlines.split(stdout.decode("utf-8", "replace")):
        try:
            packet = json.loads(line)
        except ValueError:
            continue
        if not isinstance(packet, dict):
            continue
        if isinstance(packet.get("pages"), list):
            rows = {i: row for i, row in enumerate(packet["pages"][:count]) if isinstance(row, dict)}
            continue
        i = packet.get("shot_index")
        if type(i) is int and 0 <= i < count and isinstance(packet.get("shot"), dict):
            rows[i] = packet["shot"]
    if not rows:
        return []
    return [rows.get(i, {"ok": False, "errors": ["화면 엔진 종료로 결과 없음"], "partial": True, "partial_why": ["화면 엔진 종료로 결과 없음"]})
            for i in range(count)]


def engine_env(base: dict | None = None) -> dict:
    """The environment of every start of the toolkit's browser engine (the screen check, a page held open for the design detector):
    not shown, drawn without the graphics card, results in UTF-8."""
    # 결과는 UTF-8 로 받는다 — Windows 기본 코드 페이지(cp949)로 나오면 한글 확인 결과가 깨진다
    # QSG_RHI_PREFER_SOFTWARE_RENDERER: the engine draws without the graphics card already (--disable-gpu), but Qt still opened a
    # device on the card when the first page was made, and waited for the card while another job filled it (measured on a card kept
    # busy by a model job: 3-17 s per start, against a steady 2.5 s on the software adapter; the pictures are the same pixel for pixel)
    env = dict(os.environ if base is None else base, QT_QPA_PLATFORM="offscreen",
               QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --disable-lcd-text",
               QSG_RHI_PREFER_SOFTWARE_RENDERER="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    if sys.platform.startswith("linux"):
        # 사용자 네임스페이스가 막힌 배포판(Ubuntu 23.10+)·root 로 도는 컨테이너에서는 Chromium 샌드박스가 뜨지 못해 화면 엔진이
        # 시작하지 않는다 — 그때만 끈다 (찍는 것은 대상 폴더의 화면·툴킷이 고른 참고 화면이다)
        from beom_workbench.core import sandbox
        try:
            blocked = bool(sandbox._userns_blockers()[0]) or os.geteuid() == 0
        except Exception:  # noqa: BLE001
            blocked = False
        if blocked:
            env["QTWEBENGINE_DISABLE_SANDBOX"] = "1"
    return env


def capture(pages: list[dict], timeout: float | None = None, coverage_dir: Path | None = None) -> list[dict]:
    """여러 페이지를 브라우저 엔진 하나로 차례대로. 결과는 pages 와 같은 순서.
    coverage_dir: 검증 중 — 페이지 JS 의 실행 범위를 케이스마다 그 폴더에 남긴다 (브라우저 엔진의 개발자 도구 연결을 이 컴퓨터
    안(127.0.0.1)에서만, 이 실행 동안만 연다)."""
    if not pages:
        return []
    if not available():
        raise ToolError("capability_unavailable", "화면 케이스에는 앱 구성요소가 필요함",
                        recovery="pip install 'beom-workbench[app]' (PySide6 WebEngine)")
    env = engine_env()
    if coverage_dir is not None:
        import socket
        Path(coverage_dir).mkdir(parents=True, exist_ok=True)
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        env.update(BEOM_SHOT_COVERAGE=str(coverage_dir), QTWEBENGINE_REMOTE_DEBUGGING=f"127.0.0.1:{port}")
    else:
        env.pop("BEOM_SHOT_COVERAGE", None)
        env.pop("QTWEBENGINE_REMOTE_DEBUGGING", None)
    try:
        # 명세는 표준 입력으로 — 명령줄로 주면 케이스가 많을 때 Windows 명령줄 한도(32K)를 넘어 실행이 안 된다 (WinError 206)
        # The engine's helper processes (QtWebEngineProcess) end with the call: left holding subprocess.run's pipes after a
        # timeout, they would keep the call waiting with no limit
        from beom_workbench.core import procjob
        # no whole-capture clock: each page has its own progress window inside the engine; the engine itself is ended only when it
        # does nothing at all (timeout: a caller's own limit, none by default)
        if timeout is None:
            proc = procjob.run_live([sys.executable, "-m", "beom_workbench.app.shot"], input=json.dumps({"pages": pages, "stream_pages": True}).encode("utf-8"),
                                    env=env)
        else:
            proc = procjob.run([sys.executable, "-m", "beom_workbench.app.shot"], input=json.dumps({"pages": pages, "stream_pages": True}).encode("utf-8"),
                               timeout=timeout, env=env)
    except subprocess.TimeoutExpired as e:
        rows = _capture_results(e.stdout or b"", len(pages))
        if rows:
            return rows
        raise ToolError("timeout", f"화면 확인 엔진이 {procjob.stalled_text(e)} (페이지 {len(pages)}개)") from None
    rows = _capture_results(proc.stdout, len(pages))
    if rows:
        return rows
    tail = proc.stderr.decode("utf-8", "replace").strip()[-300:]
    if sys.platform == "win32" and (proc.returncode & 0xFFFFFFFF) == 0x80000003:
        # Chromium can abort during initialization in a restricted Windows session. Never
        # silently retry with less isolation or ask the designer to regenerate the page.
        raise ToolError("capability_unavailable",
                        "Windows 화면 확인 엔진이 결과를 남기기 전에 종료됨 (0x80000003). 화면 품질은 미확인.",
                        recovery="같은 환경에서 시안을 다시 만들지 말고 기존 파일을 브라우저에서 확인하거나 Qt 실행 환경을 점검하세요.",
                        data={"exit_code": proc.returncode, "stderr_tail": tail})
    raise ToolError("internal", f"화면 확인 실패 (exit {proc.returncode}): {tail}")


# Names of the screen check's lists, for saying how many were cut (app/shot.py AUDIT_JS: issues._totals)
_LIST_NAMES = {"contrast": "대비 부족", "tiny_targets": "누르기 너무 작음", "small_targets": "모바일에서 누르기 작음", "clipped": "잘린 글자",
               "broken_wrap": "한두 글자씩 줄바꿈", "overlap": "겹친 단추", "small_text": "너무 작은 글자", "control_border": "흐린 입력칸 경계",
               "focus_hidden": "보이지 않는 포커스", "placeholder": "흐린 안내 글자", "name_mismatch": "보이는 글자와 다른 이름",
               "unlabeled": "이름 없는 입력칸", "nameless": "이름 없는 단추·링크", "button_mismatch": "같은 버튼의 다른 글자"}


SHEET_COLS = 4     # frames in one row of a page sheet (layout only — every frame of the page is on the sheet)
SHEET_FRAME = 480  # width of one frame on the sheet, px


def parts_of(shot: Path) -> list[Path]:
    """The frames shot of this page top to bottom (…-partN.png beside the picture, see app/shot.py), in scroll order."""
    got = []
    for f in shot.parent.glob("*-part*.png"):
        m = re.fullmatch(re.escape(shot.stem) + r"-part(\d+)", f.stem)
        if m:
            got.append((int(m.group(1)), f))
    return [f for _, f in sorted(got)]


def page_sheet(shot: Path, parts: list[Path] | None = None) -> Path | None:
    """A whole page on one picture: its frames scaled down and laid left to right, row after row, on grey (so a frame's edge is not read
    as part of the page). For whoever must weigh the page past its first screen — a judge ranking it beside other pages, a designer
    studying a real site — without opening every frame. None when the page is one screen, or this process cannot draw pictures."""
    parts = parts_of(shot) if parts is None else parts
    if len(parts) < 2:
        return None
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QImage, QPainter
    except ImportError:
        return None
    out = shot.with_name(f"{shot.stem}-sheet.png")
    try:
        if out.is_file() and out.stat().st_mtime >= max(p.stat().st_mtime for p in parts):
            return out
    except OSError:
        pass
    frames = []
    for p in parts:
        im = QImage(str(p))
        if not im.isNull():
            frames.append(im.scaledToWidth(min(SHEET_FRAME, im.width()), Qt.TransformationMode.SmoothTransformation))
    if len(frames) < 2:
        return None
    gap, cols = 10, min(SHEET_COLS, len(frames))
    cell = max(f.width() for f in frames)
    rows = [frames[i:i + cols] for i in range(0, len(frames), cols)]
    heights = [max(f.height() for f in row) for row in rows]
    sheet = QImage(cols * cell + (cols + 1) * gap, sum(heights) + (len(rows) + 1) * gap, QImage.Format.Format_RGB32)
    sheet.fill(QColor(128, 128, 128))
    painter = QPainter(sheet)
    y = gap
    for row, h in zip(rows, heights):
        for i, f in enumerate(row):
            painter.drawImage(gap + i * (cell + gap), y, f)
        y += h + gap
    painter.end()
    return out if sheet.save(str(out)) else None


def coverage_notes(r: dict) -> list[str]:
    """What a capture result did not cover, one Korean line each — for a caller to show next to the result so a clean list from
    part of a page is not read as the whole page being fine. From app/shot.py: partial_why (the picture or a stage left part
    of the page out), the screen check's unseen (what it could not see) and _totals (lists cut to their first 15)."""
    out = list(r.get("partial_why") or [])
    audit = r.get("audit") or {}
    u = audit.get("unseen") or {}
    if u.get("sheets_unread"):
        out.append(f"스타일시트 {u['sheets_unread']}개를 읽지 못해 (다른 곳의 파일 등) 그 안의 규칙(포커스 표시·브라우저 부품 모양)은 점검하지 못함")
    if u.get("frames"):
        out.append(f"화면 안에 든 다른 페이지(iframe 등) {u['frames']}개는 점검하지 않음")
    if u.get("shadow"):
        out.append(f"셰도 DOM {u['shadow']}곳의 안쪽은 점검하지 않음")
    if u.get("points"):
        out.append(f"화면으로 끌어오지 못한 글 {u['points']}곳은 덮인 글자·실제 바탕 대비를 화면에서 재지 못함")
    if u.get("targets_unchecked"):
        out.append(f"누르는 곳 {u['targets_unchecked']}개는 겹침 점검 한도(150개)를 넘어 겹침을 보지 않음")
    if u.get("focus_kinds_unchecked"):
        out.append(f"컨트롤 {u['focus_kinds_unchecked']}가지는 포커스 점검 한도(12가지)를 넘어 포커스 표시를 보지 않음")
    totals = (audit.get("issues") or {}).get("_totals") or {}
    cut = [f"{_LIST_NAMES.get(k, k)} {n}개 중 {len((audit.get('issues') or {}).get(k) or [])}개" for k, n in totals.items() if not k.startswith("tells.")]
    if cut:
        out.append("목록을 앞 15개로 줄임 — " + ", ".join(cut))
    return out


def to_result(r: dict) -> dict:
    """케이스 결과 모양으로 — status 는 열림(200)/못 염(None), body 는 확인 결과, screenshot 은 이미지 경로."""
    loaded = r.get("ok") and "페이지를 열지 못함" not in (r.get("errors") or [])
    return {"status": 200 if loaded else None,
            "body": {"title": r.get("title"), "visible": r.get("found", []), "missing": r.get("missing", []),
                     "selectors_missing": r.get("selectors_missing", []), "errors": (r.get("errors") or [])[:5],
                     **({"dialogs": r["dialogs"][:5]} if r.get("dialogs") else {})},
            "screenshot": r.get("out") if loaded else None,
            **({"controls": r["controls"]} if loaded and r.get("controls") else {}),  # 화면에 보인 단추와 동작이 누른 단추
            **({} if loaded else {"error": "; ".join(r.get("errors") or ["페이지를 열지 못함"])[:300]})}
