"""첨부 — 기획서·문서·링크를 대상 폴더의 .beom/brief/ 에 두고 요청에 '먼저 읽으라'고 적는다.
앱 화면(새 작업·메시지 첨부)과 명령줄(beom-workbench run --attach)이 같은 처리를 쓴다 — 화면에만 있던 탓에 명령줄로 만든 실행은
첨부를 손으로 복사·변환해야 했다."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from beom_workbench.common.response import ToolError
from beom_workbench.core.runner import ATTACH_DOCS_HEAD


def unique_dest(folder: Path, src: Path) -> Path:
    """folder 안에 src 를 둘 이름 — 같은 이름이 있고 내용이 다르면 name-2.ext, name-3.ext …"""
    import filecmp

    dest = folder / src.name
    n = 2
    while dest.exists() and not (dest.is_file() and filecmp.cmp(dest, src, shallow=False)):
        dest = folder / f"{src.stem}-{n}{src.suffix}"
        n += 1
    return dest


def attach(v: dict, *, follow_up: bool = False) -> tuple[str, list[str]]:
    """첨부한 기획서·문서·링크를 대상 폴더의 .beom/brief/ 에 두고 요청에 '먼저 읽으라'고 적는다 (에이전트 샌드박스 안).

    docx·pptx·xlsx·hwpx 는 글로 바꾼 .md 를 함께 둔다. 링크는 공개 페이지면 글로 저장하고,
    로그인이 필요한 링크는 화면이 먼저 앱 브라우저로 로그인을 요청해 글로 바꿔 둔다 — 그래도 남은 링크는 에이전트가 웹으로 읽게 한다.
    """
    from beom_workbench.core import docs, wfkit

    files = [Path(f) for f in v.get("attachments") or [] if f and not re.match(r"https?://", str(f))]
    urls = [str(f).strip() for f in (v.get("attachments") or []) + (v.get("urls") or []) if re.match(r"https?://", str(f))]
    request = (v.get("request") or "").strip()
    notes: list[str] = []
    if not files and not urls:
        return request, notes
    brief = Path(v["target_root"]) / ".beom" / "brief"
    names, links = [], []
    for f in files:  # 모두 확인한 뒤에 복사한다 — 하나가 잘못돼도 앞의 파일만 반쯤 복사된 채 남지 않게
        if not f.is_file():
            raise ToolError("not_found", f"첨부 파일이 없습니다: {f}")
        if f.stat().st_size > 20 * 1024 * 1024:
            raise ToolError("invalid_request", f"첨부 파일이 너무 큽니다 (20MB 까지): {f.name}")
        docs.check_attachable(f)  # .hwp 등 읽을 수 없는 형식은 복사하기 전에 거절
    brief.mkdir(parents=True, exist_ok=True)
    for f in files:
        if docs.is_link_package(f) and not f.resolve().is_relative_to(brief.resolve()):  # 로그인 창으로 가져온 문서 — 그림·첨부와 함께
            dest = brief / f"link-{f.parent.name}"
            shutil.copytree(f.parent, dest, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".link.json"))
            names.append(f".beom/brief/{dest.name}/{f.name} (로그인해 가져온 문서 · 그림·첨부는 같은 폴더의 files/)")
            continue
        if f.resolve().is_relative_to(brief.resolve()):  # 같은 폴더의 기획 패키지 — 그 자리에 있는 파일을 그대로 읽게
            names.append(".beom/brief/" + f.resolve().relative_to(brief.resolve()).as_posix())
            continue
        wireframe = f.suffix.lower() in (".html", ".htm") and f.parent.parts[-3:] == (".beom", "brief", "wireframes")
        content = (wfkit.inline(f.read_text(encoding="utf-8", errors="replace"), f.parent).encode("utf-8")
                   if wireframe else None)
        same = brief / f.name  # 같은 파일을 다시 첨부했다 — 내용이 같으면 또 복사하지 않고 있던 것을 쓴다
        size = len(content) if content is not None else f.stat().st_size
        if same.is_file() and same.stat().st_size == size and same.read_bytes() == (content if content is not None else f.read_bytes()):
            dest = same
        else:
            dest = unique_dest(brief, f)  # 같은 이름의 다른 파일(예: 두 번째 screenshot.png)이 앞의 첨부를 덮지 않게
            if content is not None:
                dest.write_bytes(content)
            else:
                shutil.copy2(f, dest)
        text = docs.to_text(f)
        if text:
            md = brief / f"{dest.name}.md"  # spec.docx → spec.docx.md (spec.md 나 기획 결과 기획서.md 와 겹치지 않게)
            md.write_text(f"<!-- {dest.name} 에서 뽑은 글 -->\n\n{text}", encoding="utf-8")
            if dest.suffix.lower() in docs.CONVERTIBLE:  # 에이전트가 직접 읽을 수 없는 묶음 파일 — 글로 바꾼 것이 읽을 거리다
                names.append(f".beom/brief/{md.name} ({dest.name} 을 글로 바꾼 것 — 원본은 .beom/brief/{dest.name})")
            else:
                # 에이전트가 읽을 수 있는 원문(HTML 등) — 원문이 기준이다. 앱이 뽑은 글을 앞세우면 변환이 빠뜨린 것(스크립트가 그리는
                # 화면 목업 등)을 에이전트가 놓친다 (실험: 화면 목업이 변환본에 없어 에이전트가 원문에서 다시 뽑았다)
                names.append(f".beom/brief/{dest.name} (원문 — 글만 뽑은 사본 .beom/brief/{md.name} 도 있다)")
        else:
            names.append(f".beom/brief/{dest.name}")
    for i, url in enumerate(dict.fromkeys(urls), 1):
        n = i
        while (brief / f"link-{n}").exists():
            n += 1
        got = docs.fetch_link(url, brief / f"link-{n}")  # 본문(표·목록 구조 그대로) + 그림
        if got.get("ok"):
            md = Path(got["path"])
            names.append(f".beom/brief/{md.parent.name}/{md.name} (출처 {url})")
        else:
            links.append(url)
            why = "로그인이 필요한 페이지" if got.get("needs_login") else got.get("error", "가져오지 못함")
            notes.append(f"{url} — {why}라 내용을 가져오지 못했습니다. 에이전트가 웹으로 읽으려 하면 권한을 묻습니다 "
                                      "(첨부한 링크 옆 '로그인'을 누르면 앱 브라우저로 로그인해 내용을 가져옵니다).")
    if follow_up:  # 진행 중·끝난 실행에 보내는 메시지의 첨부 — 기준을 새로 세우는 게 아니라 이 메시지의 근거
        head = request or "첨부한 파일을 보고 반영한다."
        out = head + "\n\n[이 메시지의 첨부 — 먼저 읽고 반영한다]\n" + "\n".join(f"- {n}" for n in names)
    else:
        head = request or "첨부한 기획서대로 만든다."
        out = head + "\n\n" + ATTACH_DOCS_HEAD + "\n" + "\n".join(f"- {n}" for n in names)
    if links:
        out += "\n[링크 — 내용을 미리 받지 못했다. 웹으로 읽을 수 있으면 읽고, 못 읽으면 사용자에게 내용을 요청한다]\n" + "\n".join(f"- {u}" for u in links)
    return out, notes
