"""화면 단추가 '같은 단추'인지 — 어느 화면 케이스도 누르지 않은 단추를 셀 때 쓰는 하나의 판단.

화면 엔진(app/shot.py)·데스크톱 앱 확인(core/native.py)은 본 그대로를 '모양|글' 열쇠로 남긴다. 모양은 태그·id·data 속성 이름
(데스크톱은 컨트롤 종류), 글은 보이는 글(숫자는 #). 그 글이 프로그램이 쓴 문구인지, 프로그램이 보여 준 데이터인지는 여기서
사실로 가른다:

1) 케이스가 입력한 값(화면 동작의 fill·대화 상자 값)이 글에 들어 있으면 데이터다 — 툴킷이 직접 넣은 값이다.
2) 글의 낱말이 프로그램 소스(화면·스크립트·서버 코드·번역 파일 — 테스트와 .beom 은 빼고)에 없으면 데이터다 — 프로그램이
   쓴 문구라면 소스 어딘가에 있다.

데이터 글을 가진 단추는 글이 아니라 모양으로 센다 — 책 목록의 '데미안'·'모모' 책등은 '책등 단추' 하나다.
(실험: 글로 세니 케이스가 책을 더 넣을 때마다 그 책 제목이 '누르지 않은 단추'로 새로 잡혀, 케이스를 더하고 다시 검증하는 일이
끝나지 않았다. 앞서 숫자를 지우고 data 값과 견주는 규칙을 더해 왔지만, 제목처럼 data 속성에 없는 데이터는 그 규칙으로 못 가렸다.)
"""
from __future__ import annotations

import html
import re
from pathlib import Path

DATA = "*"

# 프로그램 문구가 들어 있을 수 있는 파일 — 화면·스크립트·서버 코드·번역/설정 값
_TEXT_EXTS = (".html", ".htm", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".py", ".json", ".yaml", ".yml",
              ".properties", ".xml", ".xaml", ".cs", ".java", ".kt", ".swift", ".dart", ".go", ".rs", ".rb", ".php", ".erb",
              ".jinja", ".j2", ".hbs", ".ejs", ".twig", ".jsp", ".sql", ".strings", ".resx", ".po", ".ini", ".toml", ".txt")
_TEST = re.compile(r"(?:^|/)(?:tests?|__tests__|spec|e2e)/|(?:^|/)test_[^/]+\.py$|_test\.(?:py|go)$|\.(?:test|spec)\.[cm]?[jt]sx?$")
_SKIP = re.compile(r"(?:^|/)(?:\.beom|node_modules|dist|build|\.venv|venv|__pycache__)/|(?:^|/)[^/]*lock[^/]*\.(?:json|yaml)$", re.I)
_MAX_BYTES = 24 * 1024 * 1024
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)  # 글자로 된 낱말 (숫자·기호·#·* 제외)
_UESC = re.compile(r"\\u([0-9a-fA-F]{4})")

_CORPUS: dict[str, tuple[tuple, str]] = {}


def program_text(root: Path) -> str | None:
    """프로그램 소스의 글 (소문자, HTML·\\u 이스케이프를 푼 것). 파일 목록·수정 시각이 그대로면 다시 읽지 않는다."""
    from beom_workbench.core import port_guard as guard
    root = Path(root)
    files = guard._git_files(root)
    if files is None:
        files = guard._walk_files(root)
    picked = [f for f in files if f.lower().endswith(_TEXT_EXTS) and not _TEST.search(f) and not _SKIP.search(f)]
    stamp = []
    for rel in picked:
        try:
            st = (root / rel).stat()
        except OSError:
            continue
        stamp.append((rel, st.st_size, st.st_mtime_ns))
    key = str(root.resolve())
    hit = _CORPUS.get(key)
    if hit and hit[0] == tuple(stamp):
        return hit[1]
    parts, total = [], 0
    for rel, size, _ in stamp:
        if total + size > _MAX_BYTES:
            # a partial corpus would call a program word found only in an unread file 'data' and fold that button away — say
            # 'could not read the program' instead (None: buttons are counted by their text, as before), never judge on a part
            _CORPUS[key] = (tuple(stamp), None)
            return None
        try:
            text = (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        total += size
        parts.append(_UESC.sub(lambda m: chr(int(m.group(1), 16)), html.unescape(text)))
    corpus = "\n".join(parts).lower()
    _CORPUS[key] = (tuple(stamp), corpus)
    return corpus


def input_values(cases: list[dict]) -> list[str]:
    """케이스가 화면에 넣은 값 — 화면 동작의 fill 값과 대화 상자에 넣은 값. 글자가 든 두 글자 이상만 (숫자만 든 값은 # 로 지워진다)."""
    out: set[str] = set()

    def walk_actions(acts):
        for a in acts or []:
            if not isinstance(a, dict):
                continue
            for k in ("value", "dialog"):
                v = a.get(k)
                if isinstance(v, (str, int, float)) and k in a and (k != "dialog" or str(v).lower() not in ("accept", "dismiss")):
                    s = " ".join(str(v).split())
                    if len(s) >= 2 and _WORD.search(s):
                        out.add(s)

    for c in cases or []:
        scr = c.get("screen") if isinstance(c, dict) else None
        if isinstance(scr, dict):
            walk_actions(scr.get("actions"))
            for p in scr.get("pages") or []:
                if isinstance(p, dict):
                    walk_actions(p.get("actions"))
    return sorted(out)


def _norm(s: str) -> str:
    return re.sub(r"[0-9]+", "#", " ".join(str(s).split())).lower()


def is_data(text: str, corpus: str | None, inputs: list[str] | tuple = ()) -> bool:
    """단추 글이 프로그램 문구가 아니라 데이터인가 (모듈 설명의 두 사실)."""
    t = _norm(text)
    if not t or t == DATA:
        return t == DATA
    for v in inputs:
        n = _norm(v)
        if len(n) >= 2 and n in t:
            return True
    if not corpus:
        return False  # 소스를 못 읽었으면 가르지 않는다 (예전처럼 글로 센다)
    words = [w for w in _WORD.findall(t) if len(w) >= 2 or not w.isascii()]
    return any(w not in corpus for w in words)


def identity(key: str, corpus: str | None, inputs: list[str] | tuple = ()) -> str:
    """'모양|글' 열쇠를 같은 단추끼리 같은 값이 되게 — 데이터 글이면 '모양|*'."""
    shape, sep, text = str(key).partition("|")
    if not sep:
        return str(key)
    return f"{shape}|{DATA}" if is_data(text, corpus, inputs) else str(key)


def untouched(rows: list[dict], corpus: str | None, inputs: list[str] | tuple = ()) -> list[dict]:
    """화면 케이스들에 보였지만 어느 케이스도 누르지 않은 단추 — [{name, shape, example, data}] (보인 차례대로, 같은 단추는 하나)."""
    seen: dict[str, str] = {}
    used: set[str] = set()
    for r in rows or []:
        c = r.get("controls") if isinstance(r, dict) else None
        if not isinstance(c, dict):
            continue
        for k, text in (c.get("seen") or {}).items():
            seen.setdefault(identity(k, corpus, inputs), str(text))
        used.update(identity(k, corpus, inputs) for k in c.get("used") or [])
    out = []
    for k, text in seen.items():
        if k in used:
            continue
        shape, _, t = k.partition("|")
        if t == DATA:
            out.append({"name": f"{shape} 목록 항목 (예: {text[:30]})", "shape": shape, "example": text, "data": True})
        else:
            # 같은 글의 다른 단추를 가르게 — id 가 있는 모양이면 함께 적는다
            out.append({"name": f"{text} ({shape})" if "#" in shape and not text.startswith("#") else text,
                        "shape": shape, "example": text, "data": False})
    return out
