"""첨부 문서를 에이전트가 읽을 수 있는 글로 — 추가 설치 없이 (표준 라이브러리만).

docx · pptx · xlsx · hwpx 는 압축된 XML 이라 글을 바로 뽑는다. PDF·이미지는 원본을 그대로 두고 에이전트가 읽는다
(Claude Code 는 PDF·이미지를 읽는다). 웹 주소는 공개 페이지면 글로 저장하고, 로그인이 필요하면 알려 준다.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

from beom_workbench.common.response import ToolError

CONVERTIBLE = {".docx", ".pptx", ".xlsx", ".hwpx"}
# 예전 바이너리 형식(OLE 복합 문서) — 글을 뽑을 수 없고 에이전트도 못 읽는다. 받지 않고 새 형식으로 저장하라고 안내한다.
LEGACY = {
    ".hwp": "한글 .hwp 는 읽을 수 없습니다 — 한글에서 [파일 → 다른 이름으로 저장 → 파일 형식: HWPX(*.hwpx)]로 저장해 첨부해 주세요",
    ".doc": "Word 97-2003 .doc 는 읽을 수 없습니다 — Word 에서 .docx 로 저장해 첨부해 주세요",
    ".ppt": "PowerPoint 97-2003 .ppt 는 읽을 수 없습니다 — .pptx 로 저장해 첨부해 주세요",
    ".xls": "Excel 97-2003 .xls 는 읽을 수 없습니다 — .xlsx 로 저장해 첨부해 주세요",
}
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def check_attachable(path: Path) -> None:
    """첨부할 수 있는 파일인지 — 읽을 수 없는 예전 형식이면 ToolError (확장자를 바꿔 붙여도 내용으로 알아본다)."""
    path = Path(path)
    why = LEGACY.get(path.suffix.lower())
    if why is None:
        try:
            with open(path, "rb") as fh:
                head = fh.read(512)
        except OSError:
            return
        if head.startswith(b"HWP Document File"):  # 한글 3.0 형식
            why = LEGACY[".hwp"]
        elif head.startswith(_OLE) and path.suffix.lower() not in (".msg",):
            why = (LEGACY[".hwp"] if b"H\x00W\x00P\x00" in head else
                   f"{path.name} 은 예전 오피스·한글 바이너리 형식이라 읽을 수 없습니다 — docx·pptx·xlsx·hwpx 로 저장해 첨부해 주세요")
    if why:
        raise ToolError("invalid_request", f"{path.name}: {why}")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


PART_LIMIT = 50 * 1024 * 1024  # 압축 폭탄 막기 — 문서 한 부분이 이보다 크면 읽지 않는다
TOTAL_LIMIT = 200 * 1024 * 1024  # 문서 전체로도 이만큼까지만 풀어 본다
_budget = {"left": TOTAL_LIMIT}


def _xml(z: zipfile.ZipFile, name: str) -> ET.Element | None:
    """신뢰할 수 없는 문서의 XML — DTD·엔티티 선언이 있으면 거절한다 (OOXML·HWPX 는 쓰지 않는다: 엔티티 폭탄·XXE 차단)."""
    try:
        info = z.getinfo(name)
        if info.file_size > PART_LIMIT or info.file_size > _budget["left"]:
            return None
        _budget["left"] -= info.file_size
        data = z.read(name)
    except KeyError:
        return None
    head = data.replace(b"\x00", b"")  # UTF-16 으로 감춘 선언도 본다
    if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
        raise ToolError("invalid_request", f"문서 안에 허용하지 않는 선언(DTD·엔티티)이 있음: {name}")
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        return None


def _docx(z: zipfile.ZipFile) -> str:
    root = _xml(z, "word/document.xml")
    if root is None:
        return ""
    out = []
    for el in root.iter():
        name = _local(el.tag)
        if name == "tbl":
            for tr in (e for e in el.iter() if _local(e.tag) == "tr"):
                cells = ["".join(t.text or "" for t in tc.iter() if _local(t.tag) == "t").strip()
                         for tc in tr if _local(tc.tag) == "tc"]
                out.append("| " + " | ".join(cells) + " |")
            el.clear()  # 표 안의 문단을 다시 세지 않게
        elif name == "p":
            text = "".join(t.text or "" for t in el.iter() if _local(t.tag) == "t").strip()
            if not text:
                continue
            style = next((s.get(next(iter(s.attrib), ""), "") for s in el.iter() if _local(s.tag) == "pStyle"), "")
            m = re.search(r"(?:Heading|제목)\s*(\d)", style)
            out.append(("#" * int(m.group(1)) + " " if m else "") + text)
    return "\n\n".join(out)


def _pptx(z: zipfile.ZipFile) -> str:
    slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                    key=lambda n: int(re.search(r"(\d+)", n).group(1)))
    out = []
    for i, name in enumerate(slides, 1):
        root = _xml(z, name)
        paras = []
        for p in (e for e in (root.iter() if root is not None else []) if _local(e.tag) == "p"):
            t = "".join(x.text or "" for x in p.iter() if _local(x.tag) == "t").strip()
            if t:
                paras.append(t)
        out.append(f"## 슬라이드 {i}\n\n" + "\n".join(f"- {p}" for p in paras))
    return "\n\n".join(out)


def _xlsx(z: zipfile.ZipFile) -> str:
    shared = []
    sroot = _xml(z, "xl/sharedStrings.xml")
    if sroot is not None:
        for si in (e for e in sroot if _local(e.tag) == "si"):
            shared.append("".join(t.text or "" for t in si.iter() if _local(t.tag) == "t"))
    out = []
    sheets = sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
    for name in sheets:
        root = _xml(z, name)
        rows = []
        for row in (e for e in (root.iter() if root is not None else []) if _local(e.tag) == "row"):
            cells = []
            for c in (e for e in row if _local(e.tag) == "c"):
                v = next((x.text for x in c.iter() if _local(x.tag) in ("v", "t")), "") or ""
                if c.get("t") == "s" and v.isdigit() and int(v) < len(shared):
                    v = shared[int(v)]
                cells.append(v.strip())
            if any(cells):
                rows.append("| " + " | ".join(cells) + " |")
            if len(rows) >= 2000:
                break
        out.append(f"## {Path(name).stem}\n\n" + "\n".join(rows))
    return "\n\n".join(out)


def _hwpx(z: zipfile.ZipFile) -> str:
    sections = sorted(n for n in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n))
    out = []
    for name in sections:
        root = _xml(z, name)
        for p in (e for e in (root.iter() if root is not None else []) if _local(e.tag) == "p"):
            t = "".join(x.text or "" for x in p.iter() if _local(x.tag) == "t").strip()
            if t:
                out.append(t)
    return "\n\n".join(out)


def xlsx_append(path: Path, rows: list[list[str]]) -> dict:
    """엑셀 첫 시트 끝에 줄을 더한다 — 다른 시트·서식·수식은 그대로 두고, 새 칸은 바로 위 줄의 서식을 따른다. 이미 있는 줄(칸의 글이 모두
    같은 줄)은 건너뛴다. 표(Table)·시트 보호가 있는 파일은 고치지 않는다 (범위·보호가 깨진다). → {"added": [...], "skipped": [...]}"""
    path = Path(path)
    try:
        return _xlsx_append(path, rows)
    except (KeyError, zipfile.BadZipFile, UnicodeDecodeError, OSError) as e:  # 깨진 파일 — 오류 글 없이 도구가 죽지 않게 까닭을 돌려준다
        raise ToolError("invalid_request", f"{path.name} 을(를) 엑셀 파일로 고칠 수 없다 ({type(e).__name__}: {e}) — 인계에 '사전에 더할 단어'로 남긴다") from e


def _xlsx_append(path: Path, rows: list[list[str]]) -> dict:
    import html
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        wb = z.read("xl/workbook.xml").decode("utf-8") if "xl/workbook.xml" in names else ""
        rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8") if "xl/_rels/workbook.xml.rels" in names else ""
        first = re.search(r"<(?:\w+:)?sheet\b[^>]*?r:id=\"([^\"]+)\"", wb)
        target = None
        if first and rels:
            m = re.search(r'<Relationship\b[^>]*Id="' + re.escape(first.group(1)) + r'"[^>]*Target="([^"]+)"', rels) or \
                re.search(r'<Relationship\b[^>]*Target="([^"]+)"[^>]*Id="' + re.escape(first.group(1)) + r'"', rels)
            if m:
                t = m.group(1).lstrip("/")
                target = t if t.startswith("xl/") else "xl/" + t
        target = target if target in names else next((n for n in sorted(names) if re.match(r"xl/worksheets/sheet\d+\.xml$", n)), None)
        if not target:
            raise ToolError("invalid_request", f"{path.name} 에서 시트를 찾지 못함")
        sheet = z.read(target).decode("utf-8")
        if "<tableParts" in sheet or "<sheetProtection" in sheet:
            raise ToolError("invalid_request", f"{path.name} 의 시트에 표(Table)나 시트 보호가 있어 툴킷이 고치지 않는다 — 인계에 '사전에 더할 단어'로 남긴다")
        existing = {tuple(x.strip() for x in ln.split("|") if x.strip()) for ln in (to_text(path) or "").splitlines()}
        blob = to_text(path) or ""
        nums = [int(n) for n in re.findall(r"<(?:\w+:)?row\b[^>]*\br=\"(\d+)\"", sheet)]
        last_n = max(nums) if nums else len(re.findall(r"<(?:\w+:)?row\b", sheet))  # 줄 번호(r)를 생략한 파일 — 줄 수로 센다
        last_row = re.findall(r"<(?:\w+:)?row\b[^>]*\br=\"" + str(last_n) + r"\"[^>]*>(.*?)</(?:\w+:)?row>", sheet, re.S)
        styles = {}
        for col, st in re.findall(r"<(?:\w+:)?c\b[^>]*\br=\"([A-Z]+)\d+\"[^>]*?\bs=\"(\d+)\"", last_row[0] if last_row else ""):
            styles[col] = st
        prefix = (re.search(r"<(\w+:)?sheetData", sheet).group(1) or "") if re.search(r"<(\w+:)?sheetData", sheet) else ""
        added, skipped, xml = [], [], []
        n = last_n
        for row in rows:
            cells = [str(c).strip() for c in row]
            if not any(cells):
                continue
            if any(all(c in ln for c in cells if c) for ln in blob.splitlines()) or tuple(c for c in cells if c) in existing:
                skipped.append(cells)
                continue
            n += 1
            cs = []
            for i, c in enumerate(cells):
                col = chr(ord("A") + i) if i < 26 else "A" + chr(ord("A") + i - 26)
                st = f' s="{styles[col]}"' if col in styles else ""
                cs.append(f'<{prefix}c r="{col}{n}" t="inlineStr"{st}><{prefix}is><{prefix}t xml:space="preserve">{html.escape(c, quote=False)}'
                          f'</{prefix}t></{prefix}is></{prefix}c>')
            xml.append(f'<{prefix}row r="{n}">' + "".join(cs) + f"</{prefix}row>")
            added.append(cells)
        if not added:
            return {"added": [], "skipped": skipped}
        if re.search(r"<(\w+:)?sheetData\s*/>", sheet):
            sheet = re.sub(r"<(\w+:)?sheetData\s*/>", lambda m: f"<{m.group(1) or ''}sheetData>" + "".join(xml) + f"</{m.group(1) or ''}sheetData>", sheet, 1)
        else:
            sheet = re.sub(r"</(\w+:)?sheetData>", lambda m: "".join(xml) + m.group(0), sheet, 1)
        sheet = re.sub(r'(<(?:\w+:)?dimension\b[^>]*\bref="[A-Z]+\d+:[A-Z]+)(\d+)"', lambda m: m.group(1) + str(max(int(m.group(2)), n)) + '"', sheet, 1)
        data = {nm: (sheet.encode("utf-8") if nm == target else z.read(nm)) for nm in names}
        infos = {i.filename: i for i in z.infolist()}
    tmp = path.with_suffix(path.suffix + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
        for nm in names:
            out.writestr(infos[nm], data[nm])
    tmp.replace(path)
    return {"added": added, "skipped": skipped}


def js_strings(src: str) -> list[str]:
    """자바스크립트 소스의 글자열 — "…" '…' `…`(템플릿의 고정 부분은 ${…} 자리를 ' … ' 로 이어 한 덩어리). 실행하지 않고 읽기만 한다.
    주석은 건너뛰고, 템플릿 안 ${…} 식 속의 글자열도 따로 모은다. 정규식으로는 따옴표가 섞인 템플릿(HTML 조각)을 끊어 읽었다."""
    out: list[str] = []
    i, n = 0, len(src)

    def read_quoted(q: str, j: int) -> tuple[str, int]:
        buf = []
        while j < n and src[j] != q and src[j] != "\n":
            if src[j] == "\\" and j + 1 < n:
                if src[j + 1] == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", src[j + 2:j + 6]):
                    buf.append(chr(int(src[j + 2:j + 6], 16)))
                    j += 6
                    continue
                buf.append(_js_unescape(src[j:j + 2]))
                j += 2
                continue
            buf.append(src[j])
            j += 1
        return "".join(buf), j + 1

    def read_template(j: int) -> int:
        parts, buf = [], []
        while j < n and src[j] != "`":
            if src[j] == "\\" and j + 1 < n:
                buf.append(src[j + 1])
                j += 2
                continue
            if src.startswith("${", j):
                parts.append("".join(buf))
                buf = []
                j = read_code(j + 2, "}")
                continue
            buf.append(src[j])
            j += 1
        parts.append("".join(buf))
        out.append(" … ".join(p for p in parts if p.strip()) if len(parts) > 1 else parts[0])
        return j + 1

    def read_code(j: int, close: str | None) -> int:
        depth = 0
        while j < n:
            c = src[j]
            if src.startswith("//", j):
                j = src.find("\n", j)
                j = n if j < 0 else j
            elif src.startswith("/*", j):
                k = src.find("*/", j + 2)
                j = n if k < 0 else k + 2
            elif c in "\"'":
                s, j = read_quoted(c, j + 1)
                out.append(s)
            elif c == "`":
                j = read_template(j + 1)
            elif c == "{":
                depth += 1
                j += 1
            elif c == "}":
                if close == "}" and depth == 0:
                    return j + 1
                depth -= 1
                j += 1
            else:
                j += 1
        return j

    read_code(0, None)
    return out


def _js_unescape(esc: str) -> str:
    return {"\\n": "\n", "\\t": " ", "\\r": "", "\\\"": "\"", "\\'": "'", "\\\\": "\\", "\\/": "/"}.get(esc, esc[1:])


def script_text(html: str) -> str:
    """페이지 안 스크립트(src 없는 <script>)에 든 사람이 읽을 글 — 화면 목업·주석을 스크립트가 그리는 기획서는 그 내용이 HTML 본문에
    없어 변환본에서 통째로 빠졌다 (실험: 기획서의 화면 목업 15만 자가 스크립트에 있어 에이전트가 직접 뽑아야 했다).
    HTML 조각인 글은 글로 바꾸고, 짧은 코드 같은 글(키·클래스 이름 등)은 뺀다. 같은 글은 한 번만."""
    seen, lines = set(), []
    for m in re.finditer(r"(?is)<script(?![^>]*\bsrc\s*=)[^>]*>(.*?)</script>", html or ""):
        for s in js_strings(m.group(1)):
            if "<" in s and re.search(r"<\s*[a-zA-Z][^>]*>", s):
                s = _tidy_text(html_to_md(s, "")[0])
            s = re.sub(r"[ \t]+", " ", re.sub(r"\x00IMG\d+\x00", "", s)).strip()
            # 사람이 읽는 글만: 한글·한자·가나 같은 글자가 있거나, 낱말이 셋 이상인 문장
            if not s or s in seen or not (re.search(r"[^\x00-\x7f]", s) or len(re.findall(r"[A-Za-z]{2,}", s)) >= 3 and " " in s):
                continue
            seen.add(s)
            lines.append(s)
    return "\n".join(lines)


def to_text(path: Path) -> str | None:
    """문서에서 글만 — 바꿀 수 없는 형식이면 None."""
    ext = path.suffix.lower()
    check_attachable(path)
    if ext in (".html", ".htm"):
        # 내려받은 기획서·정책서 HTML — 원본(그림·스크립트가 든 수 MB)을 그대로 주면 에이전트가 읽기 어렵고, 요구사항 출처(인용) 확인도
        # 글(.md·.txt)만 보므로 기획서 문장을 인용한 요구사항이 모두 '사용자의 말에 없다'로 돌아갔다. 표·목록·제목을 살려 마크다운으로.
        # 탭으로 가려 둔 문서(display:none)도 내용이므로 페이지 전체를 바꾼다
        try:
            html = path.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            raise ToolError("invalid_request", f"{path.name} 을 읽지 못함 ({e})") from None
        md, images, _title = html_to_md(html, "", whole_page=True)
        md = re.sub(r"\x00IMG(\d+)\x00",
                    lambda m: f"[그림: {(images[int(m.group(1))][1] if int(m.group(1)) < len(images) else '') or '본문 그림'}]", md)
        extra = "\n".join(ln for ln in script_text(html).splitlines() if ln not in md)  # 본문에 이미 있는 글은 다시 싣지 않는다
        if extra:
            md += ("\n\n## 페이지 스크립트에 든 글 (화면 목업·주석처럼 페이지가 열릴 때 스크립트가 그리는 내용 — 스크립트는 실행하지 않고 "
                   "글자만 뽑았다. 순서·묶음은 스크립트에 적힌 그대로)\n\n" + extra)
        # No length cut: the text goes to a file the agent reads in parts and to the quote/duplicate checks, which must see
        # the whole document — a silent 400k cut made the tail (and the attachment list at the end) read as absent.
        return _tidy_text(md)
    if ext not in CONVERTIBLE:
        return None
    _budget["left"] = TOTAL_LIMIT
    try:
        with zipfile.ZipFile(path) as z:
            text = {".docx": _docx, ".pptx": _pptx, ".xlsx": _xlsx, ".hwpx": _hwpx}[ext](z)
    except (zipfile.BadZipFile, OSError) as e:
        raise ToolError("invalid_request", f"{path.name} 을 읽지 못함 ({e})") from None
    return text


# ---------------------------------------------------------------- 웹 페이지 · 링크 문서
#
# 기획서·정책 문서는 표·목록·제목 구조와 그림(화면 설계·흐름도)이 내용의 절반이다. 화면 글(innerText)로 납작하게 베끼면
# 표가 무너지고 접힌 내용(펼치기 블록)은 빠진다. 그래서 HTML 을 마크다운으로 바꿔 구조를 살리고, 그림·첨부 파일은 받아서
# 같은 폴더에 둔다 (에이전트가 그림·PDF 도 직접 읽는다).

_VOID = {"br", "img", "hr", "input", "meta", "link", "col", "source", "wbr", "area", "base", "embed", "param", "track"}
_SKIP = {"script", "style", "noscript", "template", "head", "svg", "button", "form", "nav", "footer", "aside", "iframe",
         "select", "textarea", "canvas", "object"}
_BLOCK = {"p", "div", "section", "article", "main", "header", "figure", "figcaption", "details", "summary", "address",
          "dl", "dt", "dd", "center", "fieldset", "legend", "body", "html", "root", "tbody", "thead", "tfoot", "caption"}
_IMG = "\x00IMG{}\x00"
FILE_MAX = 15 * 1024 * 1024      # 파일 하나
FILES_MAX = 60 * 1024 * 1024     # 링크 하나에서 받는 파일 전체
FILES_COUNT = 40
_DOC_EXT = {".pdf", ".docx", ".pptx", ".xlsx", ".hwpx", ".csv", ".txt", ".md", ".json", ".yaml", ".yml"}
_IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}


class _Node:
    __slots__ = ("tag", "attrs", "kids")

    def __init__(self, tag: str, attrs: dict | None = None):
        self.tag, self.attrs, self.kids = tag, attrs or {}, []

    def cls(self) -> str:
        return self.attrs.get("class") or ""


class _Tree(HTMLParser):
    """느슨한 HTML 트리 — 닫는 태그가 빠진 p·li·td 도 견딘다."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root")
        self.stack = [self.root]
        self.title = ""
        self._title = False

    def _close_implied(self, tag: str) -> None:
        top = self.stack[-1].tag
        if tag == "li" and top == "li" or tag == "p" and top == "p" or tag in ("dt", "dd") and top in ("dt", "dd"):
            self.stack.pop()
        elif tag in ("td", "th", "tr"):
            # 열린 칸·줄을 닫는다 — 단, 이 표 바깥(바깥 표의 칸)까지는 올라가지 않는다
            for i in range(len(self.stack) - 1, 0, -1):
                t = self.stack[i].tag
                if t in ("table", "tbody", "thead", "tfoot"):
                    break
                if t == "tr" and tag in ("td", "th"):
                    break
                if t in ("td", "th", "tr"):
                    del self.stack[i:]
                    if t == "tr" or tag in ("td", "th"):
                        break

    def handle_starttag(self, tag, attrs):
        if tag == "title" and not self.title:  # 문서 제목 하나만 — 그림(SVG) 안의 <title> 이 붙어 'MDNMDNMDN' 같은 이름이 됐다
            self._title = True
            return
        self._close_implied(tag)
        node = _Node(tag, {k: (v or "") for k, v in attrs})
        self.stack[-1].kids.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].kids.append(_Node(tag, {k: (v or "") for k, v in attrs}))

    def handle_endtag(self, tag):
        if tag == "title":
            self._title = False
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if self._title:
            self.title += data
        else:
            self.stack[-1].kids.append(data)


def _main_part(root: _Node) -> _Node:
    """일반 웹 페이지는 본문 영역만 — 없으면 전체."""
    def find(n: _Node):
        for k in n.kids:
            if isinstance(k, _Node):
                if k.tag in ("main", "article") or k.attrs.get("role") == "main" or k.attrs.get("id") == "main-content":
                    return k
                got = find(k)
                if got is not None:
                    return got
        return None
    got = find(root)
    return got if got is not None and len(_plain(got).strip()) > 200 else root


def _plain(n) -> str:
    if isinstance(n, str):
        return n
    if n.tag in _SKIP:
        return ""
    return "".join(_plain(k) for k in n.kids)


def _int(v: str, hi: int) -> int:
    d = re.sub(r"\D", "", v or "")
    return max(1, min(int(d) if d else 1, hi))


class _MD:
    """트리 → 마크다운. 그림은 자리표(_IMG)로 두고 받은 뒤 경로로 바꾼다."""

    def __init__(self, base: str, images: list):
        self.base, self.images = base, images

    def url(self, u: str) -> str:
        from urllib.parse import urljoin
        u = (u or "").strip()
        return urljoin(self.base, u) if self.base and u and not u.startswith(("data:", "javascript:", "#", "mailto:")) else u

    def inline(self, n: _Node, pre: bool = False) -> str:
        return "".join(self.node(k, pre) for k in n.kids)

    def node(self, n, pre: bool = False, depth: int = 0) -> str:  # noqa: C901 — 태그별 분기
        if isinstance(n, str):
            return n if pre else re.sub(r"\s+", " ", n)
        t, c = n.tag, n.cls()
        if t in _SKIP:
            return ""
        if re.fullmatch(r"h[1-6]", t):
            return f"\n\n{'#' * int(t[1])} {_tidy(self.inline(n))}\n\n"
        if t == "br":
            return "\n"
        if t == "hr":
            return "\n\n---\n\n"
        if t == "img":
            src = n.attrs.get("data-image-src") or n.attrs.get("src") or ""
            alt = (n.attrs.get("alt") or n.attrs.get("title") or "").strip()
            if "emoticon" in c or "emoji" in c or not src or src.startswith("data:"):
                return alt
            self.images.append((self.url(src), alt))
            return _IMG.format(len(self.images) - 1)
        if t == "a":
            text = _tidy(self.inline(n))
            href = self.url(n.attrs.get("href") or "")
            if not href or href.startswith(("#", "javascript:")) or not text or "\x00IMG" in text:
                return text
            return f"<{href}>" if text == href else f"[{text}]({href})"
        if t in ("strong", "b", "em", "i", "s", "del", "strike"):
            s = self.inline(n)
            mark = "**" if t in ("strong", "b") else "*" if t in ("em", "i") else "~~"
            return f"{mark}{s.strip()}{mark}" if s.strip() and "\n" not in s.strip() else s
        if t == "pre":
            code = _plain(n).strip("\n")
            return f"\n\n```\n{code}\n```\n\n"
        if t == "code":
            s = _plain(n)
            return f"`{s}`" if s.strip() and "\n" not in s else s
        if t in ("ul", "ol"):
            return "\n\n" + self.list(n, depth) + "\n\n"
        if t == "table":
            return "\n\n" + self.table(n) + "\n\n"
        if t == "blockquote" or "information-macro" in c or "panel" in c.split() or "aui-message" in c:
            body = self.blocks(n)
            return "\n\n" + "\n".join("> " + ln if ln else ">" for ln in body.splitlines()) + "\n\n" if body else ""
        if "status-macro" in c or "aui-lozenge" in c:
            return f"[{_plain(n).strip()}]"
        if t in ("p", "summary", "figcaption", "dt"):
            return "\n\n" + self.inline(n) + "\n\n"
        if t in _BLOCK or t in ("li", "tr"):
            return "\n" + self.inline(n) + "\n"
        return self.inline(n, pre)

    def blocks(self, n: _Node) -> str:
        return _tidy(self.inline(n))

    def list(self, n: _Node, depth: int) -> str:
        out, i = [], _int(n.attrs.get("start", "1"), 100000) if n.tag == "ol" else 1
        task_list = "task-list" in n.cls() or "inline-task-list" in n.cls()
        for k in n.kids:
            if not isinstance(k, _Node) or k.tag != "li":
                continue
            subs = [x for x in k.kids if isinstance(x, _Node) and x.tag in ("ul", "ol")]
            body = _Node("li", k.attrs)
            body.kids = [x for x in k.kids if x not in subs]
            text = re.sub(r"\n{2,}", "\n", _tidy(self.inline(body)))
            mark = f"{i}." if n.tag == "ol" else "-"
            if "checked" in k.cls().split() or k.attrs.get("data-inline-task-status") == "complete":
                mark += " [x]"
            elif task_list:
                mark += " [ ]"
            pad = "  " * depth
            lines = text.splitlines() or [""]
            out.append(pad + mark + " " + lines[0] + "".join("\n" + pad + "   " + ln for ln in lines[1:]))
            out += [self.list(s, depth + 1) for s in subs]
            i += 1
        return "\n".join(x for x in out if x.strip())

    def table(self, n: _Node) -> str:
        rows: list[list[str]] = []
        spans: dict[int, int] = {}  # 열 → 위 칸이 아래로 더 덮는 줄 수

        def fill(row: list, col: int) -> int:
            while col in spans:
                row.append("")
                spans[col] -= 1
                if spans[col] <= 0:
                    del spans[col]
                col += 1
            return col

        def walk(x: _Node):
            for k in x.kids:
                if not isinstance(k, _Node) or k.tag == "table":
                    continue
                if k.tag != "tr":
                    walk(k)
                    continue
                row, col = [], 0
                for cell in (c for c in k.kids if isinstance(c, _Node) and c.tag in ("td", "th")):
                    col = fill(row, col)
                    txt = self.cell(cell)
                    cs, rs = _int(cell.attrs.get("colspan", "1"), 50), _int(cell.attrs.get("rowspan", "1"), 500)
                    for j in range(cs):
                        row.append(txt if j == 0 else "")
                        if rs > 1:
                            spans[col] = rs - 1
                        col += 1
                fill(row, col)
                rows.append(row)
        walk(n)
        rows = [r for r in rows if any(c.strip() for c in r)]
        if not rows:
            return ""
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        out = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
        out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
        return "\n".join(out)

    def cell(self, c: _Node) -> str:
        inner = []
        for k in c.kids:
            if isinstance(k, _Node) and k.tag == "table":  # 칸 안의 표 — 줄은 ' / ', 칸은 ' · ' 로 한 줄에
                rows = [ln.strip("| ").split(" | ") for ln in self.table(k).splitlines() if not ln.startswith("|---")]
                inner.append(" " + " / ".join(" · ".join(c for c in r if c) for r in rows) + " ")
            else:
                inner.append(self.node(k))
        s = _tidy("".join(inner))
        return s.replace("|", "\\|").replace("\n\n", "<br>").replace("\n", "<br>")


def _tidy(s: str) -> str:
    """\ube48\uce78\u00b7\ube48 \uc904 \uc815\ub9ac \u2014 \ucf54\ub4dc \ube14\ub85d(```) \uc548\uc740 \uadf8\ub300\ub85c."""
    parts = re.split(r"(\n```\n.*?\n```\n)", "\n" + s + "\n", flags=re.S)
    return re.sub(r"\n{3,}", "\n\n", "".join(p if p.startswith("\n```\n") else _tidy_text(p) for p in parts)).strip()


def _tidy_text(s: str) -> str:
    s = s.replace("\u200b", "").replace("\u00a0", " ")
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n[ \t]+(?=[^\s\-0-9])", "\n", s)
    s = re.sub(r"(?<=\S)[ \t]{2,}", " ", s)
    return re.sub(r"\n{3,}", "\n\n", s)


def html_to_md(html: str, base: str = "", *, whole_page: bool = False) -> tuple[str, list[tuple[str, str]], str]:
    """HTML → (마크다운, [(그림 주소, 설명)], 제목). 그림 자리는 _IMG 자리표."""
    t = _Tree()
    t.feed(html or "")
    t.close()
    images: list = []
    root = _main_part(t.root) if whole_page else t.root
    return _MD(base, images).blocks(root), images, re.sub(r"\s+", " ", t.title).strip()


def _safe_name(name: str, used: set) -> str:
    name = re.sub(r"[^\w가-힣.\-]+", "_", name).strip("._")[:80] or "file"
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    cand, n = name, 2
    while cand.lower() in used:
        cand = f"{stem}-{n}.{ext}" if ext else f"{stem}-{n}"
        n += 1
    used.add(cand.lower())
    return cand


def _ext_of(url: str, media: str = "") -> str:
    from urllib.parse import unquote, urlparse
    ext = Path(unquote(urlparse(url).path)).suffix.lower()
    if ext and len(ext) <= 6:
        return ext
    return {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp", "image/svg+xml": ".svg",
            "application/pdf": ".pdf"}.get((media or "").split(";")[0].strip().lower(), "")


class LinkDoc:
    """링크 하나를 읽을 거리 묶음으로 — 본문(마크다운) + 그림 + 첨부 파일. 받기는 바깥(urllib 또는 로그인한 브라우저)이 한다."""

    def __init__(self, url: str, title: str = "", how: str = "page"):
        self.url, self.title, self.how = url, title, how
        self.meta: list[str] = []
        self.parts: list[tuple[str, str]] = []     # (제목, 마크다운 — 그림 자리표 포함)
        self.images: list[tuple[str, str]] = []
        self.attachments: list[dict] = []          # {name, url, media, size}
        self.notes: list[str] = []

    def add_html(self, heading: str, html: str, base: str = "", whole_page: bool = False) -> str:
        offset = len(self.images)
        md, imgs, title = html_to_md(html, base or self.url, whole_page=whole_page)
        md = re.sub(r"\x00IMG(\d+)\x00", lambda m: _IMG.format(int(m.group(1)) + offset), md)
        self.images += imgs
        self.parts.append((heading, md))
        return title

    def add_text(self, heading: str, text: str) -> None:
        self.parts.append((heading, _tidy(text or "")))

    def wanted(self) -> list[dict]:
        """받을 파일 — 본문의 그림 먼저, 그다음 첨부(그림·문서). 중복 없이, 개수 한도 안."""
        out, seen = [], set()
        for u, alt in self.images:
            if u and u not in seen and re.match(r"https?://", u):
                seen.add(u)
                out.append({"url": u, "name": alt, "kind": "image"})
        for a in self.attachments:
            ext = _ext_of(a.get("name") or a["url"], a.get("media") or "")
            if a["url"] not in seen and (ext in _IMG_EXT or ext in _DOC_EXT) and (a.get("size") or 0) <= FILE_MAX:
                seen.add(a["url"])
                out.append({"url": a["url"], "name": a.get("name") or "", "kind": "attachment"})
        return out[:FILES_COUNT]

    def write(self, folder: Path, files: dict[str, tuple[bytes, str]]) -> Path:
        """folder/<제목>.md 와 folder/files/ 를 만든다. files: 주소 → (내용, media type)."""
        from urllib.parse import unquote, urlparse
        folder.mkdir(parents=True, exist_ok=True)
        used: set = set()
        local: dict[str, str] = {}
        total = 0
        for u, (data, media) in files.items():
            if not data or len(data) > FILE_MAX or total + len(data) > FILES_MAX:
                continue
            total += len(data)
            base_name = next((a.get("name") for a in self.attachments if a["url"] == u and a.get("name")), "") or \
                Path(unquote(urlparse(u).path)).name or "file"
            if not Path(base_name).suffix:
                base_name += _ext_of(u, media) or ".bin"
            name = _safe_name(base_name, used)
            (folder / "files").mkdir(exist_ok=True)
            (folder / "files" / name).write_bytes(data)
            local[u] = f"files/{name}"
            if Path(name).suffix.lower() in CONVERTIBLE:  # 첨부 문서는 글로도
                try:
                    text = to_text(folder / "files" / name)
                    if text:
                        (folder / "files" / f"{name}.md").write_text(text, encoding="utf-8")
                except ToolError:
                    pass

        def img(m):
            u, alt = self.images[int(m.group(1))]
            alt = re.sub(r"[\[\]\n]", "", alt or "") or "그림"
            return f"![{alt}]({local[u]})" if u in local else f"![{alt}]({u})"

        lines = [f"<!-- 출처: {self.url} · {self.via} -->", "", f"# {self.title or self.url}", ""]
        lines += [m for m in self.meta if m]
        if self.meta:
            lines.append("")
        for heading, md in self.parts:
            body = re.sub(r"\x00IMG(\d+)\x00", img, md).strip()
            if not body:
                continue
            if heading:
                lines += [f"## {heading}", ""]
            lines += [body, ""]
        if self.attachments:
            lines += ["## 첨부 파일", ""]
            for a in self.attachments:
                p = local.get(a["url"])
                size = f" ({max(1, a['size'] // 1024):,} KB)" if a.get("size") else ""
                if p:
                    extra = f" · 글로 바꾼 것: {p}.md" if (folder / f"{p}.md").exists() else ""
                    lines.append(f"- [{a.get('name') or p}]({p}){size}{extra}")
                else:
                    lines.append(f"- {a.get('name') or a['url']}{size} — 받지 않음 (원본: {a['url']})")
            lines.append("")
        uniq = {u for u, _ in self.images}
        got_imgs = sum(1 for u in uniq if u in local)
        if uniq and got_imgs < len(uniq):
            self.notes.append(f"본문 그림 {len(uniq)}개 중 {got_imgs}개를 받았습니다 — 나머지는 원래 주소로 남겼습니다.")
        if self.notes:
            lines += ["> " + n for n in self.notes] + [""]
        text = _tidy("\n".join(lines)) + "\n"
        slug = re.sub(r"[^\w가-힣-]+", "-", self.title or "page")[:50].strip("-") or "page"
        md_path = folder / f"{slug}.md"
        md_path.write_text(text, encoding="utf-8")  # whole — the attachment list and notes come last and must not be cut
        (folder / ".link.json").write_text(json.dumps({"url": self.url, "how": self.how, "title": self.title,
                                                       "files": len(local)}, ensure_ascii=False), encoding="utf-8")
        return md_path

    @property
    def via(self) -> str:
        return {"confluence-api": "위키 API(로그인한 세션)", "jira-api": "이슈 API(로그인한 세션)",
                "page-login": "앱 브라우저에서 로그인한 페이지", "page": "공개 페이지"}.get(self.how, self.how)


def is_link_package(md: Path) -> bool:
    return (md.parent / ".link.json").is_file()


def public_url(url: str) -> bool:
    """공개 인터넷 주소인가 — 이름을 실제로 풀어 나온 주소가 하나라도 사설·루프백·링크로컬·예약 대역이면 아니다. 접두어 목록만 보면
    'intranet.corp.local' 같은 이름이나 사설 주소로 풀리는 공개 이름이 지나간다."""
    import ipaddress
    import socket
    from urllib.parse import urlsplit
    try:
        host = urlsplit(url).hostname or ""
        infos = socket.getaddrinfo(host, None) if host else []
    except (ValueError, OSError, UnicodeError):
        return False
    if not infos:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(str(info[4][0]).split("%")[0])
        except ValueError:
            return False
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


class _PublicRedirects(urllib.request.HTTPRedirectHandler):
    """에이전트가 고른 주소를 받을 때 — 공개 주소가 내부 주소로 넘겨주는(리다이렉트) 길도 막는다."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not public_url(newurl):
            raise urllib.error.URLError(f"내부 주소로 넘겨줌: {newurl[:120]}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class TooLarge(ValueError):
    """The response is bigger than the read limit. Only the head was read — callers must not treat it as the whole file
    (a 30MB PDF read to 25MB was saved and parsed as if complete). `head` holds what was read, `limit` the cap."""

    def __init__(self, url: str, limit: int, head: bytes = b"", final: str = "", ctype: str = ""):
        self.url, self.limit, self.head, self.final, self.ctype = url, limit, head, final or url, ctype
        super().__init__(f"{_mb(limit)} 를 넘는 파일이라 받지 않았다 (앞부분만 받아 온전한 문서처럼 읽지 않도록) — 원본: {url[:160]}")


def _mb(n: int) -> str:
    return f"{(n / 1_048_576 if n % 1_048_576 == 0 else n / 1_000_000):g}MB"  # FILE_MAX is 15 MiB, the fetch limits decimal


def _get(url: str, timeout: float, limit: int = 5_000_000, public_only: bool = False):
    """(final url, content type, body). A body over `limit` raises TooLarge (a ValueError) instead of returning a cut file."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (document fetch)", "Accept": "text/html,text/plain,*/*"})
    opener = urllib.request.build_opener(_PublicRedirects) if public_only else urllib.request.build_opener()
    with opener.open(req, timeout=timeout) as resp:
        final, ctype = resp.geturl(), resp.headers.get("Content-Type", "")
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise TooLarge(url, limit, data[:limit], final, ctype)
    return final, ctype, data


def fetch_url(url: str, timeout: float = 20) -> dict:
    """공개 웹 페이지를 마크다운으로. 로그인이 필요한 페이지(401·403·로그인 화면으로 이동)는 needs_login 으로 알린다."""
    if not re.match(r"https?://", url):
        raise ToolError("invalid_request", "http(s) 주소만 됩니다")
    cut = ""
    try:
        final, ctype, raw = _get(url, timeout)
    except TooLarge as e:  # a page past the read limit — use what arrived, but say the rest is missing
        final, ctype, raw = e.final, e.ctype, e.head
        cut = (f"이 페이지는 {_mb(e.limit)} 를 넘어 앞 {_mb(e.limit)} 만 받아 바꿨다 — 그 뒤 내용은 이 글에 없다 "
               f"(없다고 판단하지 말고 원래 주소 {url} 에서 확인한다).")
    except urllib.error.HTTPError as e:
        return {"ok": False, "needs_login": e.code in (401, 403), "error": f"HTTP {e.code}"}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        return {"ok": False, "needs_login": False, "error": str(getattr(e, "reason", e))[:200]}
    charset = re.search(r"charset=([\w-]+)", ctype)
    try:
        body = raw.decode(charset.group(1) if charset else "utf-8", "replace")
    except LookupError:  # 모르는 문자 집합 이름
        body = raw.decode("utf-8", "replace")
    # 로그인 화면 — 넘겨받은 주소의 경로 한 칸이 로그인 길이거나 화면에 비밀번호 칸이 있을 때 ('auth' 가 들어간 아무 주소 — /author·
    # /oauth-guide — 를 로그인으로 보던 곳)
    from urllib.parse import urlsplit
    path = urlsplit(final).path.lower()
    if final != url and (re.search(r"/(?:login|log-in|signin|sign-in|auth|sso)(?:[/.?#]|$)|login\.action", path)
                         or re.search(r"<input[^>]+type=[\"']?password", body, re.I)):
        return {"ok": False, "needs_login": True, "error": "로그인 화면으로 이동함"}
    extra = {"truncated": cut} if cut else {}
    if "html" not in ctype and not body.lstrip().startswith("<"):
        return {"ok": True, "title": url, "text": body + (f"\n\n> {cut}" if cut else ""), "final_url": final, "html": None, **extra}
    md, _images, title = html_to_md(body, final, whole_page=True)
    text = re.sub(r"\x00IMG\d+\x00", "", md)
    if len(text) < 200 and re.search(r"(log ?in|sign ?in|로그인|type=.?password)", body, re.I):
        return {"ok": False, "needs_login": True, "error": "로그인이 필요한 페이지로 보임"}
    return {"ok": True, "title": title or url, "text": text + (f"\n\n> {cut}" if cut else ""), "final_url": final, "html": body, **extra}


def fetch_link(url: str, folder: Path, timeout: float = 20) -> dict:
    """공개 링크를 묶음(본문 마크다운 + 그림)으로 folder 에 저장 — {ok, path, title} 또는 fetch_url 의 실패."""
    got = fetch_url(url, timeout)
    if not got.get("ok"):
        return got
    doc = LinkDoc(url, got["title"], "page")
    if got.get("html") is None:
        doc.add_text("", got["text"])
    else:
        doc.add_html("", got["html"], got.get("final_url") or url, whole_page=True)
        if got.get("truncated"):
            doc.notes.append(got["truncated"])
    files, total = {}, 0
    for w in doc.wanted()[:20]:
        try:
            _, ctype, data = _get(w["url"], min(timeout, 15), FILE_MAX)
        except TooLarge as e:
            doc.notes.append(f"{w.get('name') or w['url'][:120]} 은 {_mb(e.limit)} 를 넘어 받지 않았다 — 원본: {w['url']}")
            continue
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            continue
        if len(data) <= FILE_MAX and total + len(data) <= FILES_MAX:
            files[w["url"]] = (data, ctype)
            total += len(data)
    return {"ok": True, "path": str(doc.write(folder, files)), "title": got["title"]}
