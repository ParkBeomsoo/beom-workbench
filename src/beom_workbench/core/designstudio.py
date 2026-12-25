"""디자인 스튜디오 — 새 화면의 디자인을 전담 디자이너(새 맥락의 에이전트)들과 독립 리뷰어가 디자인 팀처럼 만든다.

한 에이전트가 요구사항·합격 기준·조사·질문·시안·계획을 한 라운드에 다 하면서 시안을 곁다리로 그리면 시안이 '일반 개발자가 만든 화면'에
머물렀다. 브랜드를 먼저 세우니 제품마다 얼굴이 생겼지만, 구조는 디자이너의 기본값(관리 화면 틀)에 맡겨져 브랜드가 껍데기로 남았다
(맥락 없는 비평: '정보 구조는 템플릿, 개념은 위젯 하나나 장식에만 산다 — 데이터 순서로 짠 화면, 같은 정보를 여러 번, 상태 설계 없음').
디자인 팀이 일하는 순서를 툴킷이 진행한다:

1) 동시에 — (가) 구조: 디자이너 한 명이 핵심 과업·정보의 우선순위를 정하고 구조가 서로 다른 흑백 초안 여럿을 만든다.
            (나) 브랜드: 디자이너 한 명이 겹치지 않는 출발점을 정하고, 디자이너 넷이 하나씩 맡아 동시에 브랜드 보드를 만든다.
            (다) 견줄 화면: 리서처가 같은 과업을 실제로 잘 푸는 제품의 실제 사용 화면을 찾아 찍고 그 구성을 적는다.
2) 동시에 — 독립 리뷰어(core/designreview)가 구조 초안을 기준별로(과업·초점·절제·상태), 브랜드 보드를 아트 디렉터처럼 평가한다.
   실제 제품과 구성 및 표현을 비교하고, 화면에서 확인한 결함과 취향을 구분한다.
3) 화면 — 디자이너 둘이 고른 구조 위에 고른 브랜드를 하나씩 맡아 동시에 디자인 시스템(*-system.css)과 핵심 화면을 만든다.
4) 다듬기 — 필수 결함을 한 번 수정하고 실제 변경본을 확인한다. 남은 결함은 명시한다.

지시에는 예시를 두지 않는다 — 분야·색·배치를 예로 들면 결과가 그쪽으로 쏠렸다 (실험: 출발점 예로 든 '인쇄물'에서 두 제품 모두 미색 종이
바탕이 나왔다). 무엇이 흔한 기본값인지는 툴킷이 잰 사실(외부 검출기·가짓수)로 리뷰어에게 준다.
방향과 모습은 툴킷이 정하지 않는다 — 디자이너가 brief·디자인 스킬(방향 찾기, AI 티·흔한 기본 모습 목록)·실제 제품 화면을 보고 정하고,
AI 티와 흔한 모습은 스킬의 기준과 외부 검출기·리뷰가 잡아 디자이너가 고친다. 툴킷이 축의 값을 무작위로 뽑아 강제하고 색 계산 인자와
부품 팩까지 정하던 때는, 스킬의 중립 바탕 규칙보다 그 자리가 앞섰고 리뷰어는 자리를 고치라 할 수도 없어 분야에 맞지 않는 어두운 바탕과
형광 강조색이 그대로 남았다 (request5). 툴킷은 잰 사실을 건넨다 — 실제 제품 화면의 바탕·색 면적, 방향끼리 얼마나 다른가, 검출기의 결과.
디자이너는 대상 폴더의 .beom/design 에서만 파일을 쓰고, 툴킷의 화면 찍기·디자인 지침·참고 화면 도구와 웹 검색만 쓴다 (제품 코드는 건드리지 않는다).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from beom_workbench.core import designparts, imagegen
from beom_workbench.core.designreview import PUBLIC_PAGE
from beom_workbench.common import jsonlines

EXPLORE = 4       # 브랜드 방향 수
KEEP = 2           # 화면까지 만들 방향 수 (계획 카드의 선택지)
STRUCTURES = 3     # 구조 초안 수
BENCH = 5          # 견줄 실제 제품 화면의 상한 — 이미 찍은 화면으로 모자랄 때만 더 찾는다
RANK_POOL = 10     # 블라인드 순위에 섞는 실제 제품 수 — 이번 실행의 견줄 화면에 앞 실행들이 찍어 둔 화면(PC 전체 모음)을 더해 채운다.
                   # 4~5개로는 같은 그림의 몫이 묶음에 따라 0.67↔0.25 로 흔들렸다 (실험; 10개 이상 묶음에서 판정이 안정)
RANK_MIN = 6       # 블라인드 순위를 매길 실제 제품 수의 하한 — 이보다 적으면 매기지 않고 리뷰의 잣대(견줄 화면의 가운데 점수)로 본다.
                   # 4~5개 묶음의 몫은 흔들림이라 통과·나아짐을 가르지 못했고, 실제 제품 3~4개(같은 제품 둘 포함)로 매긴 일곱 번의
                   # 스튜디오에서는 판마다 1달러 남짓 들여 몫이 거의 늘 0 이었다 (실험)
LIBRARY_MAX = 60   # PC 전체 모음에 두는 실제 제품 화면 수 — 넘으면 오래된 것부터 뺀다
# 디자이너는 시간으로 끊지 않는다: 출력(부분 메시지 포함)도 프로세스 트리의 CPU·디스크 사용도 사용자의 무응답 규칙(round_idle_min) 동안
# 없을 때만 멈춘 것으로 보고 끊어 한 번 더 시도한다 — 같은 멈춤이 다시 나면 같은 실패로 보고 알린다 (폭주는 사용자의 비용 상한이 막는다)

TOOLS = ["Read", "Glob", "Grep", "Write", "Edit", "MultiEdit", "WebSearch",
         "mcp__beom-workbench__wb_screen_shot", "mcp__beom-workbench__wb_design_skill", "mcp__beom-workbench__wb_design_refs",
         "mcp__beom-workbench__wb_design_tokens", "mcp__beom-workbench__wb_design_parts", "mcp__beom-workbench__wb_design_icons",
         "mcp__beom-workbench__wb_design_image"]
PLAN_TOOLS = ["Read", "Glob", "WebSearch", "mcp__beom-workbench__wb_design_skill"]
# 리서처의 바깥 페이지 읽기는 툴킷의 문서 받기로 — 사설 주소를 거르고 웹 규칙을 따른다 (WebFetch 와 경로 제한 없는 Read 가 같이 있으면
# 읽은 페이지 속 숨은 지시로 로컬 파일을 주소에 실어 내보낼 수 있었다). Read 자체도 경로 제한이 없으므로 모든 디자이너의 읽기는 툴킷 문지기가
# 제품 폴더·툴킷 디자인 파일로 막는다 (_read_gate)
BENCH_TOOLS = ["Read", "Glob", "WebSearch", "mcp__beom-workbench__wb_fetch_doc", "mcp__beom-workbench__wb_design_refs"]

# 일하는 방법 — 실험: 다듬기 한 번에 55차례가 들었는데 그 가운데 17차례가 한 줄씩 한 고침, 20여 차례가 찍기와 그림 열기를 따로 한 것이었다.
# 차례마다 맥락 전체를 다시 읽으므로 차례 수가 곧 시간과 비용이다
# 디자이너가 스스로 찍어 보고 고치는 횟수의 상한 — 그 뒤에 남은 것은 리뷰가 본다. 상한이 없을 때 보드 하나에 찍기 9번·고치기 28번까지
# 되풀이했는데, 보드 71장에서 차례를 45번 넘게 쓴 보드의 리뷰 점수(6.1)는 30번 아래로 끝낸 보드(6.2)와 같고 비용은 1.8배였다 (실험)
SELF_CHECK = "찍어 보고 고치기는 두 번까지 — 그 뒤에 남은 것은 리뷰가 본다."
ROLE = ("첫 화면에서 주 사용자가 누구이고 어떤 결정을 하는지 읽히게 한다. 그 결정에 필요한 실제 내용과 동작을 먼저 배치한다. "
        "브랜드만 바꿔 다른 업종에도 그대로 쓸 수 있다면, 이 작업 고유의 정보와 조작 방식에서 시각적 중심을 다시 찾아라. "
        "기존 제품을 다듬을 때는 잘 작동하는 구성과 관례를 보존한다. 사용자에게 없는 통계나 장식용 기능을 만들지 않는다.\n"
        "너는 브랜드·제품 디자인 스튜디오의 시니어 디자이너다. 결과는 디자인을 보여 주는 파일이다 (제품 코드가 아니다 — 지금 폴더 안에만 쓴다).\n"
        "일하는 방법: 차례마다 지금까지의 내용을 모두 다시 읽으므로 차례 수가 곧 시간이다 — 한 파일의 고침은 모아서 한 번의 호출로 하고 "
        "(여러 군데면 한 번에 묶거나 파일을 다시 쓴다), 서로 기다릴 필요가 없는 호출(여러 그림 열기·여러 파일 읽기)은 한 차례에 함께 부른다.\n"
        "시안이 정하는 것은 brief 의 화면·기능이 어떤 모습으로 보이는가다 — 무엇을 만드는가는 설계(brief·요구사항)가 정하고, 구현은 설계에 "
        "시안의 디자인 시스템을 입힌다. 그래서 brief 에 없는 기능(새 열·단추·상태 기록 같은 것)은 그리지 않는다: 사용자는 시안을 보고 그것까지 "
        "만든다고 읽는데 구현은 설계대로라 둘이 어긋난다 (실험: 시안의 '연락함' 체크 열과 '오늘 연락 끝' 묶음이 설계에 없어 만들어지지 않았다). "
        "더하면 좋겠다고 보는 기능도 그리지 않는다 — 제품에 필요하면 리뷰어가 요청에 대한 의견으로 사용자에게 전하고, 넣을지는 설계에서 정한다.")

# 방향을 적는 말 — 디자이너가 방향마다 이 축에서의 자리를 적고, 툴킷은 방향끼리 얼마나 다른지 잴 때와 화면이 그 자리를 지켰는지 잴 때 쓴다
AXES = [("바탕", "밝다", "어둡다"), ("색 온도", "따뜻하다", "차갑다"), ("색의 세기", "절제한다 — 무채색에 가깝다", "선명하다"),
        ("형태", "곧고 각지다", "둥글고 부드럽다"), ("밀도", "촘촘하다", "넉넉하다"), ("태도", "차분하고 진지하다", "활기차고 가볍다"),
        ("빗댐", "없다 — 글꼴·색·여백의 체계만으로 성격을 낸다", "있다 — 하나의 대상·세계에 빗댄다")]

# 단계마다 건넬 디자인 스킬 글은 툴킷이 잠금 파일의 recipe 대로 골라 지시에 넣는다 (designskills.guide) — 실험: 스킬 이름만 알려 주면 디자이너는
# SKILL.md 만 읽고 참고 문서(마감 점검표·AI 티 목록·사용성 잣대)는 열지 않았다. 넣을 글이 없으면(스킬이 설치되지 않음) 예전처럼 스스로 찾게 한다
SKILL_MORE = ("그 밖의 디자인 지침이 더 필요하면 mcp__beom-workbench__wb_design_skill() 로 목록, wb_design_skill(name, file) 로 본문을 받는다 — "
              "분야별로 정해 둔 스타일·색 조합 추천은 출발점으로 삼지 않는다 (같은 분야면 늘 같은 답이 나온다).")


def _skill_step(guide: str) -> str:
    """START·BOARD 의 1단계 글."""
    if guide:
        return "위 <guide>에서 실제 과업에 도움이 되는 방법만 참고한다. 기존 제품을 고칠 때는 원래의 시각 체계를 존중한다. " + SKILL_MORE
    return ("디자인 지침이 있으면 mcp__beom-workbench__wb_design_skill() 로 목록, wb_design_skill(name) 으로 본문을 받아 방법·원칙·점검 목록을 쓴다 — "
            "분야별로 정해 둔 스타일·색 조합 추천은 출발점으로 삼지 않는다 (같은 분야면 늘 같은 답이 나온다).")


def _skill_line(guide: str) -> str:
    """구조·화면·다듬기 지시에 붙는 한 줄 — 넣은 글이 있을 때만."""
    return ("위 <guide>에서 이 과업에 맞는 방법만 참고한다. 핵심 과업에 맞는 정보 배치와 시각적 장치를 설계하고, 색만 바꾼 범용 카드 배열과 "
            "같은 수치의 장식용 반복을 피한다. 실제 데이터가 없을 때도 필요한 계층과 여백이 남는지 확인한다.\n") if guide else ""


KIT_RULE = ("부품(.btn .input .select .badge .tabs .seg .panel .row .table .progress ...)을\n"
            "   다시 정의하지 않는다 — 변형은 변수 값을 바꾸거나 파일 끝에 더한다.")


def _parts_rule(settings) -> str:
    """부품을 어떻게 쓰나 — 부품 라이브러리가 설치되어 있으면 그 부품 목록(설치된 문서에서)과 문서 받는 법, 아니면 손으로 짠 세트의 규칙."""
    names = designparts.components(settings)
    if not names:
        return KIT_RULE
    icons = designparts.installed(settings, "icons") is not None
    return ("부품은 공개 부품 라이브러리(shadcn/ui 와 같은 부품) — 시스템 파일이 그 스타일 팩을 불러오고 색을 이 방향의 색 역할에 이어 두었다.\n"
            f"   있는 부품: {', '.join(names)}.\n"
            "   쓰기 전에 mcp__beom-workbench__wb_design_parts(name) 으로 그 부품의 문서(구조·변형·예시 마크업)를 받아 그 마크업대로 쓴다 (쓸 부품을\n"
            "   한 차례에 함께 받는다) — 단추·입력칸·선택 상자·메뉴·대화 상자·알림을 손으로 짜지 않는다. 부품을 다시 정의하지 않고, 브랜드에 맞춘\n"
            "   변형은 시스템 파일 끝에서 부품 클래스에 더한다. 배치(격자·간격)는 화면의 CSS 로 — 문서 예시의 배치 클래스는 여기서 작동하지 않는다."
            + ("\n   아이콘은 mcp__beom-workbench__wb_design_icons(query) 로 찾은 한 벌을 인라인 SVG 로 쓴다 (로고·브랜드 그림만 직접 그린다)."
               if icons else ""))


def _tokens_again(stem: str, board: str) -> str:
    """How a screen designer remakes a missing system file — with the arguments the brand board used."""
    return f'mcp__beom-workbench__wb_design_tokens(..., write_to="{stem}-system.css") — 브랜드 보드의 {board}-system.css 와 같은 인자로'


def _parts_arg(measured: dict[str, dict]) -> str:
    """The style packs the designer may pick for wb_design_tokens(parts=) — with what the toolkit measured of each (button height and radius,
    card radius), so the choice follows the direction's shape and density. Empty without a parts library."""
    if not measured:
        return ""
    looks = "; ".join(f"{k} (단추 높이 {m.get('btn_h')}px·모서리 {m.get('btn_r')}px, 카드 모서리 {m.get('card_r')}px)" for k, m in sorted(measured.items()))
    return f"·parts(부품 스타일 팩 — {looks})"


def _place_images(work: Path, looks_dir: Path, stem: str) -> list[str]:
    """The generated pictures a look really uses, copied next to it under the same relative path (img/) — [paths from the target root]."""
    text = "".join((work / n).read_text(encoding="utf-8", errors="replace") for n in (f"{stem}.html", f"{stem}-system.css") if (work / n).is_file())
    out = []
    for name in sorted(set(re.findall(rf"\b{imagegen.DIR}/([\w-][\w.-]*)", text))):
        src = work / imagegen.DIR / name
        if src.is_file():
            (looks_dir / imagegen.DIR).mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, looks_dir / imagegen.DIR / name)
            out.append(f".beom/looks/{imagegen.DIR}/{name}")
    return out


def _imports_parts(system: Path) -> bool:
    """시스템 파일이 부품 라이브러리 파일을 불러오나 (구현이 그 파일들도 함께 옮겨야 한다)."""
    try:
        return f'@import url("{designparts.PARTS_DIR}/' in system.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _shot_colors(path: Path) -> dict | None:
    """One captured product screen → its page background (lightness L and chroma C in OKLCH) and the share of clearly colored pixels,
    over the first screenful. None when the picture cannot be read (no Qt image support in this process, or a broken file)."""
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage
    except ImportError:
        return None
    im = QImage(str(path))
    if im.isNull() or im.width() < 100:
        return None
    w = im.width()
    h = min(im.height(), int(w * 0.8))
    small = im.copy(0, 0, w, h).scaled(160, max(1, int(160 * h / w)), Qt.AspectRatioMode.IgnoreAspectRatio,
                                        Qt.TransformationMode.FastTransformation)
    from beom_workbench.core.designtokens import oklch_of
    count: dict[int, int] = {}
    for y in range(small.height()):
        for x in range(small.width()):
            rgb = small.pixel(x, y) & 0xFFFFFF
            count[rgb] = count.get(rgb, 0) + 1
    total = sum(count.values())
    bg = max(count, key=count.get)
    colored = 0
    for rgb, n in count.items():
        lightness, chroma, _ = oklch_of(f"#{rgb:06x}")
        if chroma > 0.06 and 0.2 < lightness < 0.97:
            colored += n
    lightness, chroma, _ = oklch_of(f"#{bg:06x}")
    return {"L": lightness, "C": chroma, "colored": colored / total}


def _field_facts(root: Path, refs: list[dict]) -> str:
    """What the captured product screens of this field look like, measured — a fact for the designer, not a position to take: how many
    have a light, dark or middle page and how much of the first screenful is clearly colored. Empty when no screen can be read."""
    got = [m for m in (_shot_colors(root / str(r.get("shot") or "")) for r in refs if r.get("shot")) if m]
    if not got:
        return ""
    light = sum(m["L"] > 0.6 for m in got)
    dark = sum(m["L"] < 0.4 for m in got)
    calm = sum(m["colored"] < 0.05 for m in got)
    loud = sum(m["colored"] > 0.15 for m in got)
    return (f"찍어 둔 화면 {len(got)}개를 잰 것 — 바탕: 밝다 {light} · 어둡다 {dark} · 그 사이 {len(got) - light - dark} / "
            f"색이 든 면적: 5% 미만 {calm} · 15% 넘음 {loud} · 그 사이 {len(got) - calm - loud} (화면의 첫 한 장 기준)")


def _declared_position(d: dict) -> dict:
    """The position the designer wrote for a direction, in the axes' own words — {axis: value}, only axes it named with one of the two values."""
    raw = d.get("position") if isinstance(d.get("position"), dict) else {}
    out = {}
    for name, lo, hi in AXES:
        v = " ".join(str(raw.get(name) or "").split())
        hit = next((x for x in (lo, hi) if v and (x.startswith(v) or v.startswith(x.split(" — ")[0]))), None)
        if hit:
            out[name] = hit
    return out


def _apart(p: dict | None, q: dict | None) -> int:
    """How many axes two positions differ on (0 when either is unknown)."""
    if not p or not q:
        return 0
    return sum(str(p.get(name) or "").startswith(lo) != str(q.get(name) or "").startswith(lo) for name, lo, _hi in AXES)


def _keep_directions(graded: list[dict], position_of: dict, keep: int) -> list[dict]:
    """The directions carried on to screens. The best board first; each next one is the best of the rest, except that among the boards
    the review cannot tell apart from that one (designreview.better: not clearly worse) the one farthest from those already kept goes on.
    The kept directions exist to be compared as different answers (the plan's choice). Taking the top scores alone kept the two dark
    boards in two runs in a row while a light board was within the review's own noise — a choice between two of the same face."""
    from beom_workbench.core import designreview
    rest = sorted(graded, key=lambda x: x["overall"], reverse=True)
    out: list[dict] = []
    while rest and len(out) < keep:
        top = rest[0]
        tied = [x for x in rest if not designreview.better(top, x)] if out else [top]
        pick = max(tied, key=lambda x: (min(_apart(position_of.get(x["label"]), position_of.get(o["label"])) for o in out) if out else 0,
                                        x["overall"]))
        out.append(pick)
        rest.remove(pick)
    return out


def _position_text(p: dict | None) -> str:
    """화면 디자이너·리뷰어에게 주는 자리 — 후보 번호 같은 출발점 단계의 지시는 뺀다."""
    return " · ".join(f"{k} — {str(v).split(' (')[0]}" for k, v in (p or {}).items())


LIGHT, DARK = 60, 40  # 바탕의 밝기(L* 평균) — 지각 밝기의 한가운데(50) ±10 밖이면 그 쪽이라고 본다. 사이는 판정하지 않는다


def _off_position(p: dict | None, v: dict | None) -> list[str]:
    """디자이너가 정한 방향의 자리와 화면에서 잰 바탕의 밝기가 어긋난 곳 — 잰 사실로 알린다 (바탕의 밝기는 그림에서 분명히 잴 수 있다).
    실험: 어둡고 차가운 자리로 만든 브랜드 보드가 화면에서 미색 바탕으로 바뀌어, 서로 다른 자리의 두 시안이 같은 얼굴이 되었다."""
    if not p or not v or v.get("bg_light") is None:
        return []
    out = []
    light = v["bg_light"]
    want_light = str(p.get("바탕") or "").startswith(AXES[0][1])
    if (want_light and light <= DARK) or (not want_light and light >= LIGHT):
        out.append(f"바탕 — 자리는 '{AXES[0][1] if want_light else AXES[0][2]}'인데 잰 밝기가 {light}% 다")
    return ["방향의 자리와 다르다 — " + x for x in out]


def _progressed(look: dict, prior_best: dict, blocking_before: int) -> bool:
    """다듬은 판이 나아졌나 — 앞의 가장 좋은 판(같은 순위에서 다시 잰 값)보다 분명히 낫거나(designreview.better), 툴킷 점검(AI 티·깨짐)이 줄었다."""
    from beom_workbench.core import designreview
    return designreview.better(look, prior_best) or len(_blocking(look.get("lint"))) < blocking_before


def _image_rule(settings, *, board: bool = False) -> str:
    """How pictures get into a look — the generator when this PC has it, and what a picture may not pretend either way. The bench
    showed both sides: pages with no picture lost to every real site, and stock-looking photos of a real office cost its trust."""
    honest = ("그림은 사실처럼 보이는 거짓을 만들지 않는다 — 실제로 있는 가게·사무실·상품·사람(고객·직원·후기 얼굴)을 찍은 사진인 척하는 그림은 "
              "넣지 않는다. 그런 사진이 들어갈 자리는 비율이 맞는 자리 표시로 두고 무엇을 찍어 넣을지 적는다. 화면 속 제품 UI 는 그림이 아니라 "
              "HTML 로 만들고 (실제 제품처럼 보이게 — 도형 몇 개로 줄인 도식은 제품을 보여 주지 못한다), 로고와 글자는 그림에 맡기지 않는다.")
    if not imagegen.installed(settings):
        return honest + " 이 PC 에는 그림 생성기가 없다 — 그림은 인라인 SVG·CSS 로 만들 수 있는 것만 쓴다."
    return ("그림은 mcp__beom-workbench__wb_design_image(prompt, file, width, height) 로 만든다 (이 PC 에서 만든다 — 무료, 한 장에 2분 안쪽, 다른 작업이 그래픽 카드를 쓰면 그 작업이 끝날 때까지 기다린다 — 쓸 자리와 그림을 모두 정한 뒤 한 번에 함께 주문해 한 차례에 이어 만들게 한다). "
            "이 브랜드의 세계에 있는 장면·재료·물건을 그리고, 그림체 하나를 정해 화면 끝까지 지킨다. 그림은 한 벌이다 — 만든 그림과 코드로 그린 "
            "도형·아이콘·도식이 한 화면에서 같은 손으로 읽혀야 한다 (사진 같은 그림 옆에 납작한 도형 그림을 섞으면 둘 다 빌려 온 것으로 보인다 — "
            "한쪽으로 정하거나, 색·선·질감을 둘이 함께 쓰게 한다). 여러 그림에 다시 나오는 물건·사람은 같은 것으로 보여야 한다: prompt 마다 그 "
            "생김새(모양·색·재질)를 같은 말로 적고, 받은 그림들을 나란히 열어 견준 뒤 다르면 다시 만들거나 그 물건을 한 그림에만 둔다 "
            "(실험: 이름을 가린 비교의 판정자들이 화풍이 섞인 것과 같은 물건이 장면마다 다르게 그려진 것을 기계가 만든 티로 거듭 짚었다). 업무 화면·대시보드에는 장식 그림을 넣지 "
            "않는다 — 빈 상태처럼 그림이 할 일이 있는 곳에만. 공개 페이지는 다르다: 첫 화면만이 아니라 구획마다 그림이 맡을 일(무엇을 받는지, "
            "어떻게 진행되는지, 이 분야의 세계)을 정해 페이지 끝까지 가져간다 — 브랜드 보드에서 만든 그림을 화면에서 버리지 않는다. 뜻을 글자 "
            "그대로 옮긴 흔한 비유 그림은 쓰지 않는다. 받은 그림은 Read 로 열어 모양이 어긋난 곳이 없는지, 색이 바탕과 맞는지 보고, 어긋나면 무엇이 어긋났는지 적고 prompt 를 고쳐 다시 만든다 — 다시 만들어도 "
            "같은 곳이 어긋나면 이 생성기가 못 그리는 것이다: 같은 주문을 조금씩 바꿔 되풀이하지 않고 구도를 바꾸거나 코드로 그린다 "
            "(실험: 같은 첫 화면 그림을 네 번 다시 만든 실행이 다른 실행의 세 배 가까이 걸렸다). " + honest
            # a board shows a direction; only some boards go on to screens, and every picture waits its turn on one graphics card
            + (" 브랜드 보드에서는 이 방향의 그림체를 보여 줄 견본만 만든다 — 화면에 쓸 그림 한 벌은 이 방향이 뽑힌 뒤 화면 단계에서 만든다 "
               "(보드 가운데 일부만 화면으로 가고, 그림은 그래픽 카드 한 대가 차례로 만든다 — 실험: 보드 단계에서 만든 그림 22장이 최종 "
               "화면에 한 장도 쓰이지 않았고, 그 단계가 실행 시간의 절반을 넘었다)." if board else ""))


# What a visitor meets while scrolling — checked frame by frame. Defects the first full-page look missed in the bench (12 pages): a
# pinned scene that leaves empty screens, a section shown twice, questions with no answer, controls that do nothing, invented specifics
# The step that moved pages from last to first beside real sites in the bench (blind three-way rank, four briefs: 2.6 -> 1.25): look at
# the real pages whole, name what they have that ours lacks and what reads machine-made, then close that gap inside our own concept
# the judge names screens by number; one of three orderings once described the other look's page (a bear on a page that has none)
RANK_LACK = "[견줌] 이름을 가리고 실제 제품과 나란히 놓고 본 판정자가 이 시안에서 모자라다고 본 것 (이 화면에 없는 것을 말하면 다른 화면과 헷갈린 것이니 넘긴다) —"

ART_DIRECT = ("견줄 화면에 '페이지 전체' 그림이 있으면 그것부터 끝까지 본다 (가까이 볼 곳은 그 그림 옆의 …-partN.png 조각), 그다음 내 화면을 끝까지 "
              "본다. 아트 디렉터로서 두 가지를 적는다 — 실제 페이지에는 있고 내 화면에는 없는 것(그림과 그 쓰임, 글자 크기의 폭과 대비, 구획마다 "
              "달라지는 짜임과 리듬, 브랜드가 드러나는 방식, 여는 법과 맺는 법, 밀도와 마감), 그리고 내 화면에서 기계가 만든 티가 나는 것. 그 차이를 "
              "메운다: 그들의 배치·브랜드·문구·주장은 옮기지 않고, 이 시안의 개념과 세계를 지킨 채 실제 페이지의 마감까지 끌어올린다 (개념이 "
              "나타나는 모습을 구획마다 바꾸고, 자리를 주고, 그림과 맺음까지 가져간다). 더 매끈해졌지만 어느 회사 것이어도 되는 화면은 더 나쁘다.")

FRAME_CHECK = ("찍은 그림은 parts 까지 PC·휴대폰 모두 열어 한 장씩 본다 (사람이 스크롤하며 보는 순서다 — 고정된 요소가 여러 장에 보이는 것은 중복이 "
               "아니다): 비었거나 거의 빈 화면, 겹치거나 잘린 글, 끝까지 가지 않는 스크롤 연출, 두 번 나오는 구획·단추, 답이 없는 질문·눌러도 아무 "
               "일 없는 조작, brief 에 없는 숫자·이름·기능. 스크롤로 움직이는 연출은 내용을 앞으로 보내는 곳 하나까지만 — 빨리 넘기거나 "
               "휴대폰·동작 줄이기에서도 내용이 다 읽혀야 하고, 그렇지 못하면 뺀다.")

START_PROMPT = ROLE + """
이 제품의 브랜드 방향 {n}개를 정한다 — 그리지 않는다 (다른 디자이너들이 하나씩 맡아 브랜드 보드를 만든다).

<brief>
{brief}
</brief>

<references>
만든 사람이 찍어 둔 같은 분야 서비스 화면 (Read 로 그림을 열어 볼 수 있다):
{refs}
</references>

<field>
{field}
</field>
{guide}
1. {skill_step}
2. 서로 다른 방향 {n}개를 정한다 — 이 제품을 쓰는 사람과 쓰는 상황(누가 언제 어떤 마음으로 쓰는가)에서 성격을 찾는다. 디자인 지침의 AI 티·흔한
   기본 모습 목록에 걸리는 방향은 내지 않는다. 이 분야 실제 제품들의 관습(위 field 와 references)을 지키는 방향과 벗어나는 방향을 어떻게
   섞을지도 이 제품과 쓰는 사람에 맞게 네가 정한다.
3. 방향끼리 겹치지 않는다 — 방향마다 아래 축에서의 자리를 적고, 어느 두 방향도 같은 자리가 되지 않게 한다. 자리가 다르면 색·글꼴·그림도
   달라야 한다. 빗대는 방향끼리는 빗대는 대상의 종류가 서로 달라야 한다.
   축: {axes}
4. brief 가 정한 것(색·밝기·분위기·형태)은 모든 방향에서 따른다.
마지막에 JSON 하나로만:
{{"directions": [{{"name": "방향 이름", "story": "이 방향에서 이 제품이 어떤 성격이 되는가 — 한두 줄", "position": {{"축 이름": "그 축의 두 값 가운데 하나"}},
"colors": "바탕의 밝기, 강조색의 색상과 세기, 무채색에 섞을 기운 — 왜 이 제품에 맞는가",
"type": "글꼴 성격",
"imagery": "그림·무늬·아이콘을 어떻게 쓰는가 (빗대는 방향이면 그 대상에 왜·어떻게)"}}]}}
"""

BOARD_PROMPT = ROLE + """
아래 방향 하나로 이 제품의 브랜드 보드 한 장을 만든다 — 파일 {file}.

<brief>
{brief}
</brief>

<direction>
{direction}
</direction>
{guide}
1. {skill_step}
2. 실제 모습을 확인해야 할 것이 있으면 WebSearch 로 찾아 mcp__beom-workbench__wb_design_refs(urls=[...]) 로 찍어 본다 (실제 사진·화면이 있는 페이지).
3. 디자인 시스템 — mcp__beom-workbench__wb_design_tokens(..., write_to="{sysfile}") 로 시스템 파일을 만든다 (색 역할·글자·간격·모서리·
   그림자 단계와 부품이 한 파일에 이어진다). 인자는 이 방향에서 네가 정한다 — accent_hue·chroma·dark·neutral_hue·tint·radius·density·
   elevation{parts_arg}. 값을 바꿔 여러 번 받아 보고 견줘 정한다. 받은 색이 이 방향에 맞지 않으면 시스템 파일 끝에서 역할 값을 바꾸고 까닭을 적는다.
   파일 {sysfile} 이 만들어진다 — Read 로 열어 클래스·변수 이름을 보고, 보드 HTML 은 <link rel="stylesheet" href="{sysfile}"> 로 쓴다.
   {parts_rule}
4. 브랜드 보드: 이름과 로고(인라인 SVG 워드마크·심볼), 받은 역할별 색의 견본(역할 이름과 함께)과 그 색상을 고른 까닭, 제목·본문 글꼴 짝(한글 웹 글꼴 CDN —
   시스템 파일의 --font-display·--font-ui 를 이 파일 끝에서 바꾼다)과 크기 단계 견본, 그림·아이콘 견본(한 벌), 이 브랜드로 만든
   UI 조각 — 부품으로 만든 단추·입력칸·목록 한 줄·배지, 빈 상태, 그리고 이 제품의 핵심 정보를 이 브랜드는 어떻게 보여 주는가.
   {image_rule}
   첫 줄 <!-- 방향 이름: 한 줄 생각 --> 주석.
5. mcp__beom-workbench__wb_screen_shot(files=[".beom/design/{file}"]) 로 찍어 직접 보고, 디자인 지침의 AI 티·마감 점검 목록에 하나씩 맞춰 걸리는 것을 고친다.
   """ + SELF_CHECK + """
마지막에 JSON 하나로만: {{"file": "{file}", "name": "브랜드 이름"}}
"""

STRUCTURE_PROMPT = ROLE + """
이 제품의 핵심 화면 구조를 정한다 — 색·글꼴·장식 없이 흑백 초안(와이어프레임)으로. 브랜드는 다른 디자이너들이 따로 만든다.

<brief>
{brief}
</brief>

<references>
같은 분야 서비스 화면 (이 분야가 과업을 어떻게 푸는지 볼 때만 — 그대로 옮기지 않는다):
{refs}
</references>
{guide}
{skill_line}1. 정한다: 이 화면에서 사용자가 하러 오는 일(핵심 과업) 하나, 보조 과업 둘셋, 화면에 놓을 정보의 우선순위. 기능 목록이나 데이터의
   필드 순서가 아니라 사용자가 하는 일에서 시작한다. 정보 하나는 한 번, 한 방식으로만 보인다. 자주 하는 일일수록 동작이 적어야 한다 —
   단계 하나하나가 정말 필요한지 따진다.
   """ + PUBLIC_PAGE + """ 공개 페이지면 초안도 끝까지 그린다 — 구획의 차례와 각 구획이 푸는 물음까지가 구조다.
2. 구조가 서로 다른 초안 {n}개 — struct-1.html … struct-{n}.html. '서로 다르다'는 핵심 과업을 푸는 방식(무엇을 어디에 어떤 순서로
   놓고 어떻게 다음 행동으로 가는가)이 다르다는 뜻이다 — 같은 배치의 변형이 아니다. 실제에 가까운 문구·숫자로 채운다 (brief 의 것).
   내용에 딸린 그림(사용자 데이터의 사진·이미지)이 있는 제품이면 그 자리와 크기도 구조의 일부로 정한다 (회색 상자로).
   흑백·회색과 시스템 글꼴만, 장식·아이콘 없이 상자와 글자로 — 구조만 보이게.
3. 상태와 극단값을 따져 본다 — 0개·1개·많음·긴 글·서로 맞지 않는 상태에서 각 초안이 어떻게 되는지.
4. mcp__beom-workbench__wb_screen_shot(files=[초안 파일들], both=true) 한 번으로 모든 초안의 PC·휴대폰을 찍어 직접 보고 다듬는다.
   """ + SELF_CHECK + """
마지막에 JSON 하나로만:
{{"task": "핵심 과업", "secondary": ["보조 과업"], "priority": ["정보 우선순위 — 위가 먼저"],
"structures": [{{"file": "struct-1.html", "idea": "이 구조가 과업을 푸는 방식 한두 줄", "states": "상태·극단값에서 어떻게 되는지"}}]}}
"""

BENCH_PROMPT = """너는 제품 디자인 팀의 디자인 리서처다. 디자이너들이 만든 시안을 실제 제품 화면 옆에 놓고 견줄 수 있게, 견줄 화면을
찾아 찍는다 (파일은 만들지 않는다).

<brief>
{brief}
</brief>

{have}1. 이 제품의 핵심 과업을 한 줄로 정한다 — 사용자가 이 화면에 와서 가장 자주 하는 일.
2. 견줄 화면은 두 가지다 — 모든 사이트를 찾아 견줄 일이 아니다, 많아야 {n}개:
   (가) 같은 과업을 실제로 푸는 제품 (role "task") — 사용자 평이 좋은 것. 같은 분야에 한정하지 않는다. 과업·구성·상태의 잣대다.
   (나) 과업은 달라도 위계·글자·여백·색의 마감으로 인정받은 제품 (role "craft") — 디자이너들이 본보기로 꼽는 실제 서비스. 마감의 잣대다.
   먼저 위의 이미 찍은 화면을 Read 로 열어 본다 — 실제 사용 화면(4번의 기준)인 것은 그대로 쓰되, 1번의 과업을 실제로 푸는 화면이면 (가),
   아니면 (나)로 적는다 (화면의 부품 하나가 닮았다고 (가)가 아니다). (가)가 하나라도 있고 모두 두세 개면 더 찾지 않는다. (가)가 없으면 (가)를
   찾는다 (WebSearch) — 이미 찍은 화면은 만든 사람이 부품이나 분위기를 보려고 고른 것이라, 그것만으로 견주면 리뷰가 과업이 다른 제품의
   모습을 잣대로 삼는다 (실험: 운동 기록 화면을 GitHub 프로필·Stripe 문서와만 견주어, 리뷰가 세트 입력 줄을 API 속성 줄에 견주었다).
   같은 과업 제품의 실제 사용 화면이 공개되어 있지 않으면(소개 페이지·로그인 뒤) 데모를 찾아 헤매지 않는다 — 검색 세 번 안에 못 찾으면
   (나)로 채운다 (실험: 공개 데모를 찾아 30여 곳을 찍느라 12분이 걸려 나머지 디자이너가 기다렸다).
3. 새로 찾은 제품은 실제 사용 화면 — 과업을 하는 화면에 실제 데이터가 든 것 — 이 보이는 주소를 mcp__beom-workbench__wb_design_refs(urls=[...]) 로 찍는다.
   제품 소개 페이지의 큰 광고 그림·문구, 로그인·가입 화면, 배경 그림 위에 앱 창을 얹은 홍보용 연출은 견줄 화면이 아니다.
   만들 것이 공개 페이지(소개·가게·행사·작업 모음)면 반대다 — 같은 분야에서 실제로 쓰이는 공개 페이지가 (가)이고, 앱 안의 화면은 견주지 않는다.
   공개 페이지는 wb_design_refs(urls=[...], whole=true) 로 끝까지 찍는다 — 결과의 whole(페이지 전체를 차례로 줄여 놓은 한 장)을 열어, 첫 화면
   뒤에 무엇을 이어 놓았는지(구획마다 달라지는 짜임, 그림의 쓰임, 맺음)까지 5번의 구성에 적는다. bench 의 shot 은 그대로 첫 화면 그림이다.
   공개 페이지는 같은 분야의 실제 페이지를 이미 찍은 것까지 모두 {rank_min}곳 모은다 (2번의 '두세 개면 더 찾지 않는다'와 '{n}개'는 일하는 화면의
   기준이다) — 시안을 이름을 가리고 실제 페이지와 섞어 줄 세우는 비교는 실제 페이지가 그만큼 있어야 매겨지고, 그 비교가 없으면 실제보다
   뒤처진 시안이 고칠 것 없이 나간다 (실험: 리뷰에서 필수 고칠 점이 없던 시안이 실제 두 곳 옆에서 두 번 다 꼴찌였다). 공개 페이지는 로그인
   뒤에 있지 않아 찾기 쉽다 — 4번에서 버린 것은 세지 않고, 5번의 구성은 잣대로 삼을 두세 곳만 자세히, 나머지는 한 줄로 적는다.
4. 찍힌 그림을 Read 로 열어 확인한다 — 실제 제품 화면이 알아볼 만큼 크게, 잘리지 않고 보이지 않으면 버리고 다른 것을 찾는다. 해상도가 낮거나 일부만
   잘린 그림도 버린다 (이런 그림이 잣대가 되면 시안이 실제보다 높아 보인다).
5. 남긴 화면마다 이 제품이 어떻게 구성했는지 적는다 — 무엇을 어디에 얼마나 크게 두었나, 정보의 밀도, 부품과 상태 표현, 마감에서 잘한 점.
   화면에서 본 것만 쓴다.
마지막에 JSON 하나로만:
{{"task": "핵심 과업", "bench": [{{"product": "제품 이름", "role": "task 또는 craft", "url": "찍은 주소", "shot": "wb_design_refs 가 돌려준 그림 경로",
"composition": "구성", "why": "평이 좋다는 근거"}}]}}
"""

# The blind rank needs RANK_MIN real pages. The researcher gathers that many, then the structure review drops the captures it
# cannot use (cut, covered, staged) — and nothing replaced them: a whole app run lost two of six, the rank never ran, and the
# looks went out with no word on how they stand beside real pages. This asks for the missing ones, told what was dropped and why.
MORE_BENCH_PROMPT = """너는 제품 디자인 팀의 디자인 리서처다. 디자이너들의 시안을 같은 분야의 실제 공개 페이지와 이름을 가리고 섞어 줄 세우려는데
실제 페이지가 모자란다 — {need}곳을 더 찾아 찍는다 (파일은 만들지 않는다).

<brief>
{brief}
</brief>

<have>
이미 있는 실제 페이지 (다시 찍지 않는다):
{have}
</have>

<dropped>
리뷰어가 잣대로 쓸 수 없다고 뺀 것과 그 까닭 (같은 제품을 다시 내지 않는다 — 같은 까닭으로 빠질 페이지도 고르지 않는다):
{lost}
</dropped>

1. 같은 분야에서 실제로 쓰이는 제품의 공개 페이지를 찾는다 (WebSearch) — 위에 없는 제품으로, 사용자 평이 좋은 것부터. 같은 분야에서 더 찾을 수
   없으면 가까운 분야의 같은 종류 페이지로 넓힌다. 검색 결과·기사·목록 사이트는 제품의 페이지가 아니다.
2. mcp__beom-workbench__wb_design_refs(urls=[...], whole=true) 로 끝까지 찍는다.
3. 찍힌 그림(첫 화면과 whole)을 Read 로 열어 확인한다 — 중간에서 끊겼거나, 팝업·채팅창이 내용을 가렸거나, 해상도가 낮거나, 로그인·차단 화면이면
   버리고 다른 것을 찾는다. 쓸 만한 것이 {need}곳이 되면 멈춘다. 찾을 수 없으면 찾은 만큼만 낸다 (채우려고 맞지 않는 것을 넣지 않는다).
마지막에 JSON 하나로만:
{{"bench": [{{"product": "제품 이름", "role": "task 또는 craft", "url": "찍은 주소", "shot": "wb_design_refs 가 돌려준 그림 경로",
"composition": "구성 한 줄", "why": "평이 좋다는 근거"}}]}}
"""

BENCH_BLOCK = """<benchmarks>
견줄 화면 — 실제 제품의 화면이다 (Read 로 연다). 같은 과업을 푸는 제품은 과업·구성·정보 밀도·상태의 잣대, 마감 본보기는 글자·여백·색·
화면의 정보 위계, 상호작용과 표현의 완성도를 견준다. 제품의 개성은 유지한다.
(모습은 브랜드에서 나온다):
{lines}
</benchmarks>
"""

SCREEN_PROMPT = ROLE + """
고른 구조 위에 고른 브랜드로 제품의 핵심 화면을 만든다 — 화면 {stem}.html, 디자인 시스템 {stem}-system.css.

<brief>
{brief}
</brief>

<structure>
구조 초안: {struct} (Read 로 HTML 을 연다) — {idea}
핵심 과업: {task} / 정보 우선순위: {priority}
상태·극단값: {states}
구조 리뷰 {sscore}점: {sverdict} — 고칠 것: {sfixes}
</structure>

<brand>
브랜드 보드: {board} (Read 로 HTML 을 연다) — '{name}', 보드 평가 {score}점: {verdict}
아트 디렉터 의견: {fixes}
이 방향의 자리: {position} — 화면에서도 지킨다 (다른 시안과 갈리는 까닭이다. 툴킷이 화면 바탕의 밝기와 온도를 재어 확인한다).
</brand>
{bench}{guide}{skill_line}1. 디자인 시스템 {stem}-system.css — 툴킷이 이미 만들어 두었다 (브랜드 보드의 시스템 파일과 같다: 색 역할·글자·간격·모서리·그림자 단계와
   부품 세트). Read 로 열어 클래스와 변수 이름을 보고, 그 위에 쓴다. {parts_rule}
   브랜드의 글꼴은 --font-display·--font-ui 를 파일 끝에서 바꾼다.
   넓은 면은 바탕·면 역할이 맡고 강조색은 가장 중요한 행동과 지금 상태에만 쓴다 — 색은 내용(사진·그림)과 강조가 낸다
   (툴킷이 바탕에 든 색의 세기를 실제 제품과 같은 방법으로 잰다). 파일이 없으면 이 방향의 자리가 정한 값으로 만든다:
   {tokens}
2. 핵심 화면 {stem}.html — 이 파일이 곧 제품의 첫 화면이다 (구현이 이 파일을 옮긴다 — 화면을 소개하는 글·범례·가짜 창 틀로 감싼 발표용
   페이지가 아니다). <link rel="stylesheet" href="{stem}-system.css"> 만 써서 (값을 흩뿌리지 않는다). 구조 초안의 과업·우선순위를
   지키고 구조 리뷰가 고칠 것이라 한 것을 푼다. 브랜드의 개념은 핵심 정보를 보여 주는 방식에서 산다 — 겉에 바르는 장식이 아니다.
   요소마다 무엇을 알려 주는지 답할 수 있어야 남긴다. 색 하나에는 의미 하나. 글자 크기·선·모서리·그림자는 정해 둔 단계만 쓴다 (툴킷이 가짓수를 잰다).
   구획은 여백과 바탕의 톤으로 먼저 나누고 선은 그것으로 안 될 때만 — 툴킷이 테두리 두른 상자 수를 실제 제품과 같은 방법으로 잰다.
   상태마다 보일 것과 안 보일 것을 정한다.
   """ + PUBLIC_PAGE + """
   실제 내용으로 디자인한다 — 실제 문구·숫자, 그리고 이 제품이 실제로 보여 줄 내용에 딸린 그림(사용자 데이터의 사진·이미지)은 실제 제품이
   그것을 얻는 곳(사용자가 넣는 것·공개 자료)에서 온 실제 그림으로 넣고, 그 그림이 없을 때의 모습도 정한다. 내용이 빠져 글자와 선만 남은
   화면은 실제 제품 옆에서 버티지 못한다 (툴킷이 그림이 차지한 면적을 잰다). 장식·아이콘은 인라인 SVG 한 벌.
   {image_rule} 브랜드 보드의 그림(img/ 폴더)은 맞으면 그대로 다시 쓴다.
3. mcp__beom-workbench__wb_screen_shot(files=[".beom/design/{stem}.html"], both=true, measure=true) 한 번으로 PC·휴대폰을 찍고 툴킷이
   잰 것(measured — 리뷰어가 보는 것과 같은 사실)을 받는다. 그림을 직접 보고 다듬는다 — 견줄 화면이 있으면 그것과 나란히 보고 마감이
   모자란 곳을 찾고, 잰 것에 걸린 것은 리뷰 전에 고친다. """ + ART_DIRECT + " " + FRAME_CHECK + " " + SELF_CHECK + """
마지막에 JSON 하나로만: {{"file": "{stem}.html", "system": "{stem}-system.css", "name": "{name}"}}
"""

REFINE_PROMPT = ROLE + """
아트 디렉터의 의견대로 화면을 다듬는다 — {stem}.html 과 {stem}-system.css (값은 시스템 파일에서 고친다).

<brief>
{brief}
</brief>

<review>
화면 관찰: {verdict}
고칠 것: {fixes}
툴킷이 이 시안에서 잰 것: {measured}
이 방향의 자리: {position} — 고치는 동안에도 지킨다.
</review>
{history}
{bench}{guide}{skill_line}{image_rule}
고칠 것이 brief 가 보이라고 한 내용을 지우게 되면 지우지 않는다 — brief 가 우선한다. 그 내용을 한 단위로 묶거나 무게를 나누어 지적을 푼다.
고칠 것을 모두 반영하고, mcp__beom-workbench__wb_screen_shot(files=[".beom/design/{stem}.html"], both=true, measure=true) 한 번으로
PC·휴대폰을 찍고 툴킷이 잰 것을 받아, 직접 보고 지적이 실제로 풀렸는지·새 문제가 없는지 확인한다 (""" + SELF_CHECK + """).
""" + ART_DIRECT + " " + FRAME_CHECK + """ 고침은 이 시안의 브랜드 개념 안에서 한다 — 지적을 풀려고 개념을 걷어 내 흔한 모습으로 돌아가면 다른 시안과 구분되지 않는다.
고치지 않은 고칠 점이 있으면 (brief 와 부딪히거나, 고치면 더 나빠진다고 본 것) declined 에 그 까닭과 함께 적는다 — 다음 리뷰가 그 까닭을 본다.
마지막에 JSON 하나로만: {{"file": "{stem}.html", "declined": [{{"fix": "고치지 않은 고칠 점", "why": "까닭"}}]}}
"""


def _read_gate(settings, run: dict, tmp: Path) -> list[str]:
    """Every designer opens web pages and also reads files, and Claude's Read reaches any path on this PC — keep its reads to the
    product and the toolkit's files (hookgate.scoped_settings)."""
    from beom_workbench import hookgate
    return hookgate.scoped_settings(getattr(settings, "home", None), run.get("id"), tmp)


def _codex_designer(settings, run: dict, cwd: Path, prompt: str, tools: list[str]) -> dict:
    """Read-only Codex. Writes are confined to the studio text tool and the existing design tools."""
    import time
    from beom_workbench.core import agenthome, agents, procjob
    from beom_workbench.core.runner import add_helper_tokens
    agent = agents.get("codex")
    env = agent.env(run)
    env.update(agenthome.prepare(settings, "codex", run))
    server = agents._mcp_server(settings, run)
    server["env"]["BEOM_WORKBENCH_ROLE"] = "studio"
    server["env"]["BEOM_WORKBENCH_STUDIO_WRITE"] = "1" if "Write" in tools else "0"
    allowed = ["wb_studio_file"] + [t.split("__")[-1] for t in tools if t.startswith("mcp__")]
    policy = run.get("policy") or {}
    cfg = agents.codex_mcp_config(server)
    cfg += agents.codex_isolation(policy, Path(env["CODEX_HOME"]) if env.get("CODEX_HOME") else None)
    cfg += [f"mcp_servers.{agents.MCP_NAME}.enabled_tools={json.dumps(allowed)}",
            'approval_policy="never"', 'features.shell_tool=false']
    if run.get("effort"):
        cfg.append("model_reasoning_effort=" + json.dumps(run["effort"]))
    argv = [*agent.base(), "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
            "-C", str(cwd), *(s for v in cfg for s in ("-c", v)), *(["-m", run["model"]] if run.get("model") else []), "-"]
    prompt = ("시안 폴더는 .beom/design 이다. Read·Glob·Write·Edit 은 wb_studio_file(file, content)로 한다. "
              "file 은 시안 폴더 기준, 쓰기는 전체 본문을 content 로 보낸다. 이미지는 view_image 로 본다. "
              "도구는 접두사를 뺀 도구 이름으로 찾는다. 셸을 쓰지 않는다.\n" + prompt.replace("mcp__beom-workbench__", ""))
    start = time.monotonic()
    try:
        out, err, cut = _run_timed(settings, run, argv, prompt, cwd, env, idle=procjob.idle_seconds(settings))
        res = agents.codex_helper_result(out)
        add_helper_tokens(settings, run, res)
        if cut or not res["ok"]:
            res.update(ok=False, error="디자이너 응답 중단" if cut else (err[-300:] if not out.strip() else res["error"]))  # cut: stderr tail for studio status
        res["secs"] = round(time.monotonic() - start)
        return res
    except OSError as exc:
        return {"ok": False, "cost_usd": 0, "error": str(exc)}
    finally:
        try:
            agenthome.sync_creds(settings, "codex")
        except OSError:
            pass



def _run_designer(settings, run: dict, cwd: Path, prompt: str, tools: list[str] | None = None, *, craft: bool = False) -> dict:
    """One designer call; tried once more when its sign-in was turned down (review.signed_out) — hours of the other designers' work hang on it.
    craft: the call draws or repairs a screen the person receives (agents.helper_run)."""
    from beom_workbench.core import review
    out = _designer_once(settings, run, cwd, prompt, tools, craft=craft)
    if review.signed_out(out):
        spent = float(out.get("cost_usd") or 0)
        out = _designer_once(settings, run, cwd, prompt, tools, craft=craft)
        out["cost_usd"] = round(float(out.get("cost_usd") or 0) + spent, 4)
    return out


def _designer_once(settings, run: dict, cwd: Path, prompt: str, tools: list[str] | None = None, *, craft: bool = False) -> dict:
    """디자이너 에이전트를 한 번 돌린다 — {ok, text, cost_usd, error}."""
    from beom_workbench.core import agenthome, agents, rounds
    agent_id = run.get("agent") or "claude"
    if rounds.helper_exhausted(settings, run):
        return {"ok": False, "cost_usd": 0, "error": "사용자가 설정한 작업 예산에 도달했습니다"}
    run = agents.helper_run(run, craft=craft)
    if agent_id == "codex":
        return _codex_designer(settings, run, cwd, prompt, tools or TOOLS)
    if agent_id != "claude":
        return {"ok": False, "error": f"'{agent_id}' 에이전트는 디자인 스튜디오를 아직 돌리지 못한다 — 시안을 직접 만든다", "cost_usd": 0}
    agent = agents.get(agent_id)
    env = agent.env(run)
    env.update(agenthome.prepare(settings, "claude", run))
    tmp = Path(tempfile.mkdtemp(prefix="wb-studio-"))
    mcp_file = tmp / "mcp.json"
    server = agents._mcp_server(settings, run)
    server["env"] = {**server.get("env", {}), "BEOM_WORKBENCH_ROLE": "studio"}  # 도구가 디자이너의 일(정적 시안)에 맞게 답한다
    mcp_file.write_text(json.dumps({"mcpServers": {agents.MCP_NAME: server}}, ensure_ascii=False), encoding="utf-8")
    root = Path(run["target_root"]).resolve()
    # 결과만이 아니라 차례마다의 도구 호출을 받는다 (stream-json) — 디자이너가 무엇을 되풀이하느라 오래 걸리는지 기록으로 남긴다
    argv = [*agent.base(), "-p", "표준 입력의 디자인 요청을 따른다.", "--output-format", "stream-json", "--verbose",
            # bounded by the person's cost cap, not a turn count of ours (one refine took 55 turns and was cut at 60)
            *rounds.helper_limit_flags(settings, run, agents._claude_flags(agent.exe)),
            "--mcp-config", str(mcp_file), "--strict-mcp-config", "--allowedTools", ",".join(tools or TOOLS),
            "--add-dir", str(root / ".beom"), "--no-session-persistence",
            # 셸은 주지 않는다 — 시안은 파일과 툴킷 도구로 만든다 (실험: 디자이너가 셸로 글꼴을 내려받아 조각 내고, 긴 화면을 잘라 찍을
            # 임시 파일을 만들었다 — 긴 화면은 이제 찍기 도구가 잘라 준다. 글꼴은 웹 글꼴 CDN 으로 충분하다)
            "--disallowedTools", "Bash,PowerShell"]
    argv += _read_gate(settings, run, tmp)
    known = agents._claude_flags(agent.exe)
    if "--permission-mode" in known:
        argv += ["--permission-mode", "acceptEdits"]
    if "--disable-slash-commands" in known:
        argv.append("--disable-slash-commands")
    if run.get("model"):
        argv += ["--model", run["model"]]
    if "--effort" in known:
        argv += ["--effort", run.get("effort") or "high"]
    # Partial messages keep the stream growing while the designer writes a long file or thinks, so a stall can be told from slow work
    # (a 1800-second clock on worked time cut slow but working designers and failed the studio with them)
    streams = "--include-partial-messages" in known
    if streams:
        argv.append("--include-partial-messages")
    from beom_workbench.core.runner import record_cut_helper
    first_cost = 0.0
    try:
        # without partial messages the stream is quiet while the designer thinks — the person's idle rule, with CPU/I-O, decides then
        from beom_workbench.core import procjob
        idle = procjob.idle_seconds(settings)
        out, err, timed_out = _run_timed(settings, run, argv, prompt, cwd, env, idle=idle)
        if timed_out == "stalled":  # the cut try spent tokens too — counted, not dropped
            first_cost = record_cut_helper(settings, run, out)
            left = rounds.budget_left(settings, run)
            if rounds.helper_exhausted(settings, run) or (left is not None and left <= first_cost):
                return {"ok": False, "error": "예산 소진으로 재시도 생략", "estimated": True, "cost_usd": first_cost}
            out, err, timed_out = _run_timed(settings, run, argv, prompt, cwd, env, idle=idle)
    except OSError as e:
        return {"ok": False, "error": str(e), "cost_usd": 0}
    finally:
        try:
            agenthome.sync_creds(settings, "claude")
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(tmp, ignore_errors=True)
    j, calls = None, []
    for line in jsonlines.split(out):
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "result":
            j = ev
        elif ev.get("type") == "assistant":
            for b in (ev.get("message") or {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    calls.append([str(b.get("name") or "").split("__")[-1], _call_note(b.get("input"))])
    from beom_workbench.core import review
    from beom_workbench.core.runner import add_helper_tokens
    add_helper_tokens(settings, run, j)
    if j is None:
        error = ("디자이너가 출력도 CPU·디스크 사용도 없이 멈춤 (두 번)" if timed_out else (err or out or "")[-300:])  # cut: error summary for status
        cut_cost = record_cut_helper(settings, run, out)
        return {"ok": False, "error": error, "cost_usd": round(first_cost + cut_cost, 4), "estimated": True, "calls": calls,
                "timed_out": timed_out}
    return {"ok": not j.get("is_error"), "text": str(j.get("result") or ""), "cost_usd": float(j.get("total_cost_usd") or 0) + first_cost,
            "secs": round(float(j.get("duration_ms") or 0) / 1000), "turns": j.get("num_turns"), "usage": _usage(j), "calls": calls,
            **({"error": f"디자이너가 끝까지 하지 못함 ({review.failure_text(j)})"} if j.get("is_error") else {})}


def _run_timed(settings, run: dict, argv: list[str], prompt: str, cwd: Path, env: dict, idle: float | None = None) -> tuple[str, str, bool | str]:
    """디자이너 프로세스를 돌린다 — 시간 제한은 없다. 출력(부분 메시지)이나 프로세스 트리의 CPU·디스크 사용이 있으면 일하는 것이고,
    도구 호출이 사용자 카드(웹 접속 허락 등)를 띄워 답을 기다리는 동안도 멈춤이 아니다 (실험: 리서처가 웹 접속 카드의 답을 기다리는
    동안 시계에 끊겼다 — 실행기 라운드의 감시와 같은 규칙이다). 끊기면 그때까지의 출력을 돌려준다 (어디까지 했는지 기록에 남는다).
    idle: 출력이 이만큼(사람 답을 기다린 시간은 빼고) 없으면 멈춤으로 끊는다 — 그때 세 번째 값은 "stalled". 부분 메시지 줄은 시계만
    움직이고 쌓지 않는다 (결과를 읽는 데 쓰지 않고, 쌓으면 수십 MB 가 된다)."""
    import threading
    import time

    from beom_workbench.core import inbox
    from beom_workbench.core.runner import kill_tree
    proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace")
    chunks: dict[str, list[str]] = {"out": [], "err": []}
    heard = [time.monotonic()]

    def pump(stream, key):
        for line in iter(stream.readline, ""):
            heard[0] = time.monotonic()
            if not line.startswith('{"type":"stream_event"'):
                chunks[key].append(line)
        stream.close()
    readers = [threading.Thread(target=pump, args=(proc.stdout, "out"), daemon=True),
               threading.Thread(target=pump, args=(proc.stderr, "err"), daemon=True)]
    for t in readers:
        t.start()
    try:
        proc.stdin.write(prompt)
        proc.stdin.close()
    except OSError:
        pass
    from beom_workbench.common import liveness
    timed_out, act, sampled_at = False, liveness.sample(proc.pid), time.monotonic()
    while proc.poll() is None:  # bound: ends when the designer exits or stalls (no output, no CPU/I-O, no card) for `idle`
        time.sleep(2)
        now = time.monotonic()
        try:
            waiting = bool(inbox.pending(settings, run["id"]))
        except Exception:  # noqa: BLE001 — unreadable: judged by output and activity alone
            waiting = False
        if waiting:
            heard[0] = now  # waiting on a person is not a stall
        if now - sampled_at >= 5:  # a long tool call (a screenshot, a build) prints nothing but works — its CPU/I-O counts
            nxt = liveness.sample(proc.pid)
            if liveness.moved(act, nxt):
                heard[0] = now
            act, sampled_at = nxt, now
        if idle and now - heard[0] > idle:
            timed_out = "stalled"
            kill_tree(proc)
            break
    proc.wait()
    for t in readers:
        t.join(timeout=10)
    if proc.returncode and run.get("agent") == "codex" and not timed_out:
        message = "".join(chunks["err"]).strip() or f"Codex 종료 코드 {proc.returncode}"
        chunks["out"].append("\n" + json.dumps({"type": "turn.failed", "error": {"message": message}}))
    return "".join(chunks["out"]), "".join(chunks["err"]), timed_out


REVIEW_FIELDS = ("evidence_gap", "overall", "scores", "verdict", "fixes", "review_fixes", "lint", "bar", "standing", "spread", "bench_n", "rank_lacks")  # one review of a look, kept per round


def _back_to_best(c: dict, work: Path, hist: Path, done) -> bool:
    """가장 좋았던 판으로 파일과 그 판의 리뷰를 되돌린다 — 지금 판이 그보다 분명히 못할 때만 (done: 기준 통과와 툴킷 점검이 깨끗한가).
    분명히 = 그 판은 통과했는데 지금 판은 못했거나, 둘이 같은 처지에서 designreview.better (다듬기가 나아졌는지 보는 잣대와 같다).
    흔들림 폭(±0.8) 안의 차이로 되돌리니, 둘째 다듬기가 리뷰의 [필수]와 검출기 지적(아이콘이 섞임)을 고친 판을 0.1점 차로 버리고
    고치기 전 판을 내어 계획 관문이 같은 지적으로 다시 돌려보냈다 (실험: 열람실 좌석 예약 6.8 → 6.7)."""
    from beom_workbench.core import designreview
    b = c.get("best")
    if not (b and b["round"] != c.get("round_now", b["round"])):
        return False
    if not ((done(b) and not done(c)) or (done(b) == done(c) and designreview.better(b, c))):
        return False
    for name in (f"{c['stem']}.html", f"{c['stem']}-system.css"):
        if (hist / f"r{b['round']}-{name}").is_file():
            shutil.copyfile(hist / f"r{b['round']}-{name}", work / name)
        elif name.endswith("-system.css"):
            (work / name).unlink(missing_ok=True)
    c.update({k: b.get(k) for k in REVIEW_FIELDS})
    c["round_now"] = b["round"]
    return True


def _edit_evidence(candidate: dict, *, required: bool = False) -> bool:
    """Only specific observations warrant edits."""
    for fix in candidate.get("review_fixes") or []:
        if not isinstance(fix, str):
            continue
        text = fix.strip()
        if required and not text.startswith("[필수]"):
            continue
        if text.removeprefix("[필수]").removeprefix("[권장]").strip():
            return True
    return False


def _refine_history(c: dict) -> str:
    """지난 다듬기가 무엇을 했나 — 다듬는 디자이너에게 주는 사실. 자기 고침으로 어느 항목이 내려갔는지 모르면 같은 방향의 고침을 되풀이한다.
    리뷰 점수는 같은 화면도 ±0.8 흔들리므로 1점 이상 움직인 항목만 적는다."""
    trail = c.get("trail") or []
    if len(trail) < 2:
        return ""
    a, b = trail[-2], trail[-1]
    sa, sb = a.get("scores") or {}, b.get("scores") or {}
    up = [f"{k} {sa[k]:g}→{sb[k]:g}" for k in sb if k in sa and sb[k] - sa[k] >= 1]
    down = [f"{k} {sa[k]:g}→{sb[k]:g}" for k in sb if k in sa and sa[k] - sb[k] >= 1]
    best = c.get("best") or {}
    lines = [f"<last_refine>\n지난 다듬기(판 {a['round']} → {b['round']}): 총점 {a.get('overall') or 0:g}→{b.get('overall') or 0:g}"
             + (f", 올라간 항목: {', '.join(up)}" if up else "") + (f", 내려간 항목: {', '.join(down)}" if down else "") + "."]
    if best.get("round") is not None and best["round"] != b["round"]:
        lines.append(f"판 {b['round']} 은 가장 좋았던 판 {best['round']} 보다 못해 판 {best['round']} 으로 되돌렸다 — 지금 파일이 그 판이다. "
                     "그때 고친 방법을 되풀이하지 말고 다른 방법으로 푼다.")
    return "\n".join(lines) + "\n</last_refine>\n"


def _why(looks: list[dict]) -> dict:
    """{시안: {verdict, fixes}} — 리뷰어가 점수를 매긴 까닭. 리뷰어는 세션을 남기지 않으므로 기록에 이것이 없으면 방향이 왜 떨어졌는지 알 길이 없다."""
    return {x["label"]: {"verdict": x.get("verdict") or "", "fixes": list(x.get("fixes") or [])} for x in looks if x.get("label")}


def _last_json(text: str, key: str):
    from beom_workbench.core.designreview import _objects
    for j in _objects(text):
        if isinstance(j, dict) and key in j:
            return j[key]
    return None


def _objects_of(text: str):
    from beom_workbench.core.designreview import _objects
    return _objects(text)


def _stem_of(label: str, stems: list[str]) -> str | None:
    """리뷰어가 돌려준 이름 → 시안 파일 이름. 리뷰어는 'brand-2 땀전표'·'look-a (원고지)' 처럼 파일 이름 뒤에 브랜드 이름을 붙이기도 한다
    (그대로 쓰니 없는 파일을 다음 디자이너에게 넘기고, 점수가 시안에 붙지 않아 기준을 넘은 시안도 다시 다듬었다). 긴 이름부터 맞춘다
    ('look-a' 가 'look-ab' 에 붙지 않게)."""
    low = str(label or "").strip().lower()
    for s in sorted(stems, key=len, reverse=True):
        t = s.lower()
        if low == t or low.startswith(t + " ") or low.startswith(t + "(") or low.startswith(t + ".") or low.startswith(t + ":"):
            return s
    hits = [s for s in stems if s.lower() in low]
    return hits[0] if len(hits) == 1 else None


def _call_note(inp) -> str:
    """도구 호출 하나를 한 줄로 — 어느 파일을 읽고 고치고 찍었나."""
    if not isinstance(inp, dict):
        return ""
    for k in ("file_path", "files", "urls", "query", "url", "pattern", "name"):
        if inp.get(k):
            v = inp[k]
            text = ", ".join(Path(str(x)).name for x in v) if isinstance(v, list) else (Path(str(v)).name if k == "file_path" else str(v))
            return (text + (" (휴대폰)" if inp.get("mobile") else ""))[:80]
    return ""


def _usage(j: dict) -> dict:
    """모델별 토큰(천 단위) — {모델: [입력, 캐시 읽기, 캐시 쓰기, 출력]}. 시간·비용이 뛰었을 때 어느 모델이 무엇을 많이 썼는지 본다."""
    out = {}
    for name, u in (j.get("modelUsage") or {}).items():
        if isinstance(u, dict):
            out[name] = [round((u.get(k) or 0) / 1000) for k in ("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens", "outputTokens")]
    return out


def _took(outs: list[dict]) -> list:
    """디자이너마다 걸린 시간(초)·차례 수·비용·모델별 토큰 — 어느 단계가 오래 걸리는지 기록으로 본다."""
    def tally(calls):
        n: dict[str, int] = {}
        for name, _ in calls or []:
            n[name] = n.get(name, 0) + 1
        return n
    return [[o.get("secs"), o.get("turns"), round(o.get("cost_usd") or 0, 2), o.get("usage") or {}, tally(o.get("calls"))] for o in outs]


def _parallel(jobs: list) -> list:
    """디자이너 여럿을 동시에 — 결과는 넣은 차례대로."""
    if not jobs:
        return []
    with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
        return list(ex.map(lambda f: f(), jobs))


def _lint(audit, det: list[dict] | None = None, audited: bool = True, why: str = "", det_error: str = "") -> list[str]:
    """툴킷의 시안 점검과 같은 판정 — AI 티와 PC 화면 깨짐 (계획을 받을 때 같은 것을 본다: 스튜디오에서 고치지 않으면 계획이 되돌아오고,
    에이전트가 시안을 고치면 리뷰를 다시 받아야 했다 — 실험).
    audited: the screen check was asked for. Asked for and missing (no audit), the look must not pass on checks that never ran —
    before, a missing audit gave no lines and the blocking check read it as clean. why: what the capture said (its first error).
    det_error: the external detector was asked for and did not run — said as material, not as a fix (the studio runs on with
    its own rules when the detector cannot be had)."""
    from beom_workbench.modules.run import DETECTOR_SAME, PAGE_ONLY_TELLS, SIAN_BROKEN, TELLS, _design_findings
    head = []
    if audited and not audit:
        head.append(NOT_CHECKED + (f"{why} — " if why else "")
                    + "시안 HTML 이 열린 채 그대로 머무는지(스스로 다른 주소로 가거나 끝나지 않는 스크립트가 없는지) 확인한다")
    if det_error:
        head.append(DETECTED + f"외부 검출기가 돌지 않아 그 규칙으로는 보지 못함 ({det_error})")
    fix, adv = _design_findings(audit) if audit else ([], [])
    tells = [x[5:].strip(" :—") for x in adv if x.startswith("AI 티") and not any(TELLS[k] in x for k in PAGE_ONLY_TELLS)]
    broken = [x for x in fix if any(k in x for k in SIAN_BROKEN)]
    have = {k for k, label in TELLS.items() if any(label in t for t in tells)}
    seen, ext = {}, []
    # 외부 검출기 — 우리 점검기가 같은 것을 이미 잡았으면 겹쳐 싣지 않는다. 같은 규칙이 여러 곳이면 검출기가 가장 무겁게 본 것 하나로
    for f in sorted(det or [], key=lambda f: f.get("severity") != "warning"):
        if f.get("rule") in seen or DETECTOR_SAME.get(f.get("rule")) in have:
            continue
        seen[f.get("rule")] = True
        ext.append((f.get("severity") == "warning", f"{f.get('name')} ({f.get('snippet') or f.get('rule')})"[:160]))
    # 앞 셋은 계획을 받을 때 똑같이 걸리는 것(고쳐야 넘어간다). 검출기 사실은 검출기의 심각도를 따른다 — 경고는 고칠 것, 참고는 아트 디렉터가
    # 판단할 재료(브랜드가 일부러 고른 것일 수 있다). 전에는 경고도 참고로만 넘겨, 점수를 쫓지 않는 다듬기에서는 제목과 본문이 같은 16px 인
    # 시안이 그대로 나갔다 (실험: 최종 시안 6개 중 3개에 검출기 경고가 남았다)
    return (head + ["AI 티 — " + t for t in tells] + ["PC 화면 깨짐 — " + b for b in broken]
            + [UNREADABLE + c for c in _color_defects(fix)]
            + [(DETECTED_WARN if warn else DETECTED) + t for warn, t in ext])


NOT_CHECKED = "화면 점검을 하지 못함 — "      # the look's screen check did not run — blocking: nothing was measured to pass it on
DETECTED = "AI 기본값(검출기) — "            # 검출기가 참고(advisory)로 본 것 — 고칠 것에 넣지 않는다
DETECTED_WARN = "AI 기본값(검출기 경고) — "  # 검출기가 경고(warning)로 본 것 — 고칠 것
UNREADABLE = "읽기 어려운 색 (구현 디자인 점검과 같은 판정) — "


def _color_defects(fix: list[str]) -> list[str]:
    """The design check's colour findings (text contrast, faint field edges, faint focus), one line per cause. The look's system.css
    becomes the product's token file, so a colour the look gets wrong comes back on every screen in the build's design check —
    request5: a muted-text token at 4.17:1 and a #c9d3c8 field edge were measured here but never shown to the designer, then
    surfaced as 504 findings over 88 screens and a fix pass that moved the approved colours. Same audit, so no extra load."""
    from beom_workbench.modules.run import _COLOR_CAUSE
    groups: dict[tuple, list[str]] = {}
    for f in fix:
        m = _COLOR_CAUSE.match(f)
        if m:
            key = (m.group(1), m.group(2).lower())
        elif f.startswith("대비 부족"):
            key = (f.split(" — ", 1)[0],)
        elif f.startswith("포커스 표시가 없음"):
            key = ("포커스 표시가 없음",)
        else:
            continue
        groups.setdefault(key, []).append(f)
    # Every cause, uncut: these lines are the look's blocking defects, and the pass gate and the 'fewer defects than before'
    # check count them — a cap at six hid causes past it and made 10 → 7 read as no progress. Repeats of one cause are already
    # folded into one line ('외 N곳'), so the list stays as long as the number of distinct causes.
    return [items[0] + (f" 외 {len(items) - 1}곳" if len(items) > 1 else "") for items in groups.values()]


def _blocking(lint: list[str] | None) -> list[str]:
    return [x for x in lint or [] if not x.startswith(DETECTED)]


def _detect(settings, files: list[Path]) -> tuple[dict[str, list[dict]], dict[str, str]]:
    """외부 디자인 검출기(툴킷이 설치해 쓰는 오픈소스 규칙 모음)로 시안 파일을 정적으로 — 모델이 기본으로 고르는 모습(팔레트·장식)을
    예시 글이 아니라 잰 사실로 디자이너와 아트 디렉터에게 준다. → (findings by look, why it did not run by look). A look the
    detector did not run on is named with the reason — before, it was dropped with no word and read as 'no generated look found'
    (점검은 화면 점검기로 이어 간다). Not asked for (no settings, turned off): both empty."""
    import os
    if settings is None or os.environ.get("BEOM_WORKBENCH_DESIGN_DETECTOR") == "0":
        return {}, {}
    from beom_workbench.core import designlint
    out: dict[str, list[dict]] = {}
    failed: dict[str, str] = {}
    for f in files:
        system = f.with_name(f.stem + "-system.css")
        try:
            res = designlint.scan(settings, [str(f)] + ([str(system)] if system.is_file() else []))
        except Exception as e:  # noqa: BLE001
            failed[f.stem] = f"{type(e).__name__}: {e}"[:160]
            continue
        if res.get("ok"):
            out[f.stem] = [x for x in res.get("findings") or [] if x.get("category") == designlint.SLOP]
        else:
            failed[f.stem] = str(res.get("error") or "결과 없음")[:160]
    return out, failed


_DECL = re.compile(r"([a-z-]+)\s*:\s*([^;\"'}]+)", re.I)
_RAW = re.compile(r"#[0-9a-f]{3,8}\b|\b(?:rgb|rgba|hsl|hsla|oklch)\(|(?<![\w.-])(?:[1-9]\d*|\d*\.\d+)(?:px|rem|em)\b", re.I)


def _off_system(html: Path) -> list[str]:
    """화면 파일(시스템 파일이 아닌 곳)에 직접 쓴 색·길이 값 — style 속성과 <style> 안. 디자인 시스템을 세워 두고도 화면에서 값을
    따로 쓰면 같은 부품이 여러 모양으로 갈라진다 (맥락 없는 비평: 단추 모양 다섯 가지). 판정이 아니라 잰 사실."""
    try:
        text = html.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    sheets = [re.sub(r"/\*.*?\*/", "", s, flags=re.S) for s in re.findall(r"<style[^>]*>(.*?)</style>", text, re.S | re.I)]
    chunks = [b for s in sheets for b in re.findall(r"\{([^{}]*)\}", s)] + [a or b for a, b in re.findall(r"\sstyle\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", text, re.I)]  # both quote styles
    out = []
    for ch in chunks:
        for prop, val in _DECL.findall(ch):
            if prop.startswith("--") or "var(" in val:
                continue
            if _RAW.search(val):
                out.append(f"{prop}: {val.strip()[:40]}")
    return out


def _measure_bench(work: Path, bench: list[dict]) -> None:
    """견줄 실제 제품 화면을 시안과 같은 점검기·같은 화면 크기로 잰다 (그림 면적·테두리 상자·가짓수) — 리뷰어와 디자이너가 '실제 제품은
    이만큼, 우리는 이만큼'을 같은 말로 본다. 그림 파일 주소나 열지 못한 곳은 재지 않는다."""
    from beom_workbench.core import screens
    (work / "shots").mkdir(parents=True, exist_ok=True)
    pages, idx = [], []
    for i, b in enumerate(bench):
        u = b.get("url") or ""
        if not u.startswith(("http://", "https://")) or re.search(r"\.(png|jpe?g|webp|gif|avif|svg)(\?|$)", u, re.I):
            continue
        pages.append({"url": u, "out": str(work / "shots" / f"bench-{i + 1}.png"), "width": screens.DESKTOP[0], "height": screens.DESKTOP[1],
                      "wait_ms": 2500, "full_page": False, "timeout_ms": 30000, "audit": True})
        idx.append(i)
    if not pages:
        return
    try:
        got = screens.capture(pages)
    except Exception as e:  # noqa: BLE001 — 재지 못해도 그림으로는 견준다
        # leave the reason on each product, so 'no measured facts' is not read as a product that has none
        for i in idx:
            bench[i]["variety_error"] = f"화면 엔진으로 재지 못함 ({type(e).__name__}: {str(e)[:120]})"
        return
    for i, g in zip(idx, got):
        v = ((g or {}).get("audit") or {}).get("variety")
        if v:
            bench[i]["variety"] = v
        else:
            bench[i]["variety_error"] = "재지 못함 — " + ("; ".join((g or {}).get("errors") or []) or "점검 결과 없음")[:160]


_HEX = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b")


def _shoot(root: Path, files: list[Path], prefix: str, settings=None, screen: bool = True, out_dir: Path | None = None,
           mobile: bool = True) -> list[dict]:
    """리뷰어가 볼 그림 — PC·휴대폰. pc·mobile 은 첫 화면(실제 제품 화면과 같은 틀 — 블라인드 순위가 이것으로 견준다), pc_parts·mobile_parts 는
    페이지 끝까지 화면 높이씩 이어 찍은 조각 (첫 화면보다 긴 페이지만). 첫 화면만 넘기던 때는 리뷰어가 보드의 위쪽 2할만 받아, 나머지를 보려고
    폴더를 뒤져 디자이너가 작업 중에 찍은 옛 판 조각을 열었다 (실험: 브랜드 리뷰가 그림 36장을 열다 턴 한도에 걸려 스튜디오가 멈췄다).
    Every design review takes its pictures here, so no review path can hand a reviewer only the top of a look (out_dir: where they go).
    mobile=False: the PC picture only (a caller that uses no phone picture, such as the rank anchor) — 'mobile' is then None."""
    from beom_workbench.core import screens
    out_dir = out_dir or root / ".beom" / "design" / "shots"
    out_dir.mkdir(parents=True, exist_ok=True)
    with screens.serve_folder(root) as srv:
        pages = []
        views = (False, True) if mobile else (False,)
        for f in files:
            for phone in views:
                out = out_dir / f"{prefix}-{f.stem}{'-m' if phone else ''}.png"
                out.unlink(missing_ok=True)  # a failed capture must not inherit an earlier screenshot
                for old in out_dir.glob(f"{out.stem}-part*.png"):  # 앞 판의 조각 — 이번 판이 더 짧으면 뒤쪽 조각이 옛 판으로 남는다
                    old.unlink(missing_ok=True)
                spec = {"file": f.relative_to(root).as_posix(), "mobile": phone, "wait_ms": 800, **({"audit": True} if screen else {})}
                pg = screens.page_spec(spec, None, root, str(out), file_base=srv.base)
                pg.update(parts=True, scroll=True)
                pages.append(pg)
        got = screens.capture(pages)
    n = len(views)
    if len(got) != len(pages):
        raise RuntimeError("시안 화면 점검 결과가 일부 누락됨")
    from beom_workbench.core.brief import retry_static
    retry_static(root, [f for f in files for _ in views], pages, got)
    # per look: its PC result and its phone result (None when the phone was not shot)
    pc_of = [got[n * i] for i in range(len(files))]
    m_of = [got[n * i + 1] if n > 1 else None for i in range(len(files))]
    det, det_failed = _detect(settings, files)

    def parts(r: dict | None) -> list[str]:
        return [Path(p).relative_to(root).as_posix() for p in (r or {}).get("parts") or [] if Path(p).is_file()]

    def coverage(i: int) -> str:
        # what the pictures and the screen check of this look did not cover (a timer that fired part-way, a box whose content
        # the picture does not hold, sheets the check could not read) — the reviewer and the designer read it in the look's note
        lines = []
        for r, view in ((pc_of[i], "PC"), (m_of[i], "휴대폰")):
            lines += [f"{view}: {x}" for x in screens.coverage_notes(r or {})]
        return " / ".join(dict.fromkeys(lines))

    def why(r: dict | None) -> str:
        return "; ".join((r or {}).get("errors") or [])[:160]
    items = [{"label": f.stem, "pc": (out_dir / f"{prefix}-{f.stem}.png").relative_to(root).as_posix(),
              "mobile": (out_dir / f"{prefix}-{f.stem}-m.png").relative_to(root).as_posix() if n > 1 else None,
              "pc_parts": parts(pc_of[i]), "mobile_parts": parts(m_of[i]),
              "lint": _lint((pc_of[i] or {}).get("audit"), det.get(f.stem), audited=screen, why=why(pc_of[i]),
                            det_error=det_failed.get(f.stem, "")),
              # a draft shot without the screen check still says how long the page is — its screen-high pieces, the unit the check uses
              "variety": ((pc_of[i] or {}).get("audit") or {}).get("variety") if screen
              else ({"page": {"screens": len((pc_of[i] or {}).get("parts") or [])}} if (pc_of[i] or {}).get("parts") else None),
              "off_system": _off_system(f) if screen else []} for i, f in enumerate(files)]
    for i, it in enumerate(items):
        if screen and m_of[i] is not None:
            # A desktop audit says nothing about narrow breakpoints. Share detector results across widths.
            phone = m_of[i]
            for issue in _lint(phone.get("audit"), why=why(phone)):
                mobile_issue = issue.replace("PC 화면", "휴대폰 화면")
                if mobile_issue not in it["lint"]:
                    it["lint"].append(mobile_issue if mobile_issue != issue else f"휴대폰 · {issue}")
        if any((r or {}).get("static_preview") for r in (pc_of[i], m_of[i])):
            it["static_preview"] = True
        incomplete = [f"{view} · {why}" for result, view in ((pc_of[i], "PC"), (m_of[i], "휴대폰"))
                      for why in (result or {}).get("partial_why") or []]
        for result, view in ((pc_of[i], "PC"), (m_of[i], "휴대폰")):
            if len(parts(result)) < len((result or {}).get("parts") or []):
                incomplete.append(f"{view} · 분할 화면 파일 누락")
        if incomplete:
            it["partial_capture"] = " / ".join(incomplete)
        cov = coverage(i)
        if cov:
            it["coverage"] = cov
            it["note"] = "점검·그림이 다 보지 못한 것 — " + cov
    missing = [it[key] for i, it in enumerate(items) for key, result in (("pc", pc_of[i]), ("mobile", m_of[i]))
               if it[key] and (not (root / it[key]).is_file() or (result or {}).get("ok") is False)]
    if missing:  # 그림 없이 리뷰를 돌리면 리뷰어가 보지도 않고 점수를 낸다 — 조용히 넘기지 않는다
        raise RuntimeError("리뷰할 시안 그림을 찍지 못함: " + ", ".join(missing[:4]))
    return items


def _evidence_gap(shot: dict, root: Path | None = None) -> str:
    """Unrendered content is not a design defect. Preserve the draft without ranking it."""
    if shot.get("static_preview"):
        return "정적 미리보기만 있어 실제 동작 화면 확인 필요"
    if not shot.get("pc") or not shot.get("mobile"):
        return "PC와 휴대폰 화면을 모두 확인하지 못함"
    if shot.get("partial_capture"):
        return "화면 일부 미확인 · " + str(shot["partial_capture"])
    if root is not None:
        for view in ("pc", "mobile"):
            for file in [shot[view], *(shot.get(view + "_parts") or [])]:
                try:
                    path = root / file
                    if not path.is_file() or not path.stat().st_size:
                        return "화면 파일이 없거나 비어 있음"
                except OSError:
                    return "화면 파일을 확인하지 못함"
    return ""


def _visual_key(root: Path, shot: dict) -> str | None:
    """Exact, run-local evidence only. Missing screens, previews and partial coverage need review."""
    import hashlib
    if not shot.get("pc") or not shot.get("mobile") or shot.get("coverage") or shot.get("static_preview"):
        return None
    digest = hashlib.sha256()
    try:
        for view in ("pc", "mobile"):
            paths = [shot[view], *(shot.get(view + "_parts") or [])]
            digest.update(f"{view}:{len(paths)}:".encode())
            for name in paths:
                data = (root / name).read_bytes()
                if not data:
                    return None
                digest.update(hashlib.sha256(data).digest())
    except OSError:
        return None
    return digest.hexdigest()


def _look_sig(work: Path, stem: str) -> str:
    """Fingerprint of a look's own files (screen and its system css) — to tell whether a refine call changed anything."""
    import hashlib
    h = hashlib.sha1()
    for name in (f"{stem}.html", f"{stem}-system.css"):
        try:
            h.update(name.encode() + b"|" + (work / name).read_bytes() + b"|")
        except OSError:
            h.update(name.encode() + b"|-|")
    return h.hexdigest()


def _unstyled_shot(root: Path, look: Path) -> str | None:
    """시안에서 스타일(<style>·스타일시트 링크·style 속성)을 걷어 낸 판을 찍는다 — 블라인드 순위의 '덜 끝난 화면' 기준."""
    try:
        html = look.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    bare = re.sub(r"<style\b[^>]*>.*?</style>", "", html, flags=re.S | re.I)
    bare = re.sub(r"<link\b[^>]*\bstylesheet\b[^>]*>", "", bare, flags=re.I)
    bare = re.sub(r"\sstyle\s*=\s*(\"[^\"]*\"|'[^']*')", "", bare, flags=re.I)
    tmp = look.with_name(f"{look.stem}-unstyled.html")
    # Each rank round used to start the screen engine for this picture although the unstyled page is often the same as last
    # round's. The picture is kept with a stamp of what it was taken from: the stripped HTML, the stat of the local files it
    # loads (images, scripts) and where it is served from. Same stamp and the picture untouched since -> reuse it.
    sig = _anchor_sig(root, tmp, bare)
    shots_dir = root / ".beom" / "design" / "shots"
    png, stamp = shots_dir / f"anchor-{tmp.stem}.png", shots_dir / f"anchor-{tmp.stem}.sig"
    try:
        if stamp.read_text(encoding="utf-8") == f"{sig}|{_file_stamp(png)}" and png.is_file():
            return png.relative_to(root).as_posix()
    except OSError:
        pass
    try:
        tmp.write_text(bare, encoding="utf-8")
        shots = _shoot(root, [tmp], "anchor", None, screen=False, mobile=False)  # rank_blind uses the PC picture only
        if not shots:
            return None
        if (root / shots[0]["pc"]).resolve() == png.resolve():
            part = stamp.with_name(f"{stamp.name}.{os.getpid()}.tmp")
            part.write_text(f"{sig}|{_file_stamp(png)}", encoding="utf-8")
            os.replace(part, stamp)  # one step — a concurrent reader sees the old stamp or the new one, never half
        return shots[0]["pc"]
    except (OSError, RuntimeError):
        return None
    finally:
        tmp.unlink(missing_ok=True)


def _file_stamp(p: Path) -> str:
    try:
        st = p.stat()
    except OSError:
        return "-"
    return f"{st.st_size}:{st.st_mtime_ns}"


_ANCHOR_VERSION = "1"  # bump when the anchor picture's capture settings change


def _anchor_sig(root: Path, page: Path, html: str) -> str:
    """Stamp of everything the unstyled anchor picture is drawn from — the page text, the local files it references (by size
    and modification time) and its place under the served folder."""
    import hashlib
    from urllib.parse import unquote
    h = hashlib.sha1(f"{_ANCHOR_VERSION}|{page.resolve().as_posix()}|{root.resolve().as_posix()}|".encode("utf-8"))
    h.update(html.encode("utf-8", "replace"))
    refs = set()
    for m in re.finditer(r"""\b(?:src|href|poster|data|srcset)\s*=\s*(?:"([^"]*)"|'([^']*)')""", html, re.I):
        for ref in re.split(r",\s*", m.group(1) if m.group(1) is not None else m.group(2)):
            ref = ref.strip().split(" ", 1)[0].split("#", 1)[0].split("?", 1)[0]
            if ref and not re.match(r"^(?:[a-z][a-z0-9+.-]*:|//)", ref, re.I):
                refs.add(unquote(ref))
    for ref in sorted(refs):
        p = (root / ref.lstrip("/")) if ref.startswith("/") else (page.parent / ref)
        h.update(f"|{ref}={_file_stamp(p)}".encode("utf-8", "replace"))
    return h.hexdigest()


def _have_block(root: Path, refs: list[dict]) -> str:
    """Reference screens the agent already captured for this product — the researcher checks these before searching anything."""
    lines = [f"- {r.get('url')}: {(root / str(r['shot'])).as_posix()}" for r in refs or [] if r.get("shot")]
    return ("<captured>\n이미 찍은 참고 화면 (주소: 그림):\n" + "\n".join(lines) + "\n</captured>\n\n") if lines else ""


def _product_keys(b: dict) -> set[str]:
    """같은 제품인지 가르는 열쇠 — 이름(글자·숫자만, 소문자)과 페이지 주소(호스트에서 www. 뺌 + 경로, 질의 뺌).
    호스트만으로 가르지 않는다 — 한 호스트에 여러 제품이 있다 (앱 스토어·갤러리)."""
    from urllib.parse import urlparse
    keys = set()
    name = re.sub(r"[\W_]+", "", str(b.get("product") or "")).lower()
    if name:
        keys.add("n:" + name)
    u = urlparse(str(b.get("url") or ""))
    host = (u.hostname or "").lower().removeprefix("www.")
    if host:
        keys.add("u:" + host + (u.path.rstrip("/") or ""))
    return keys


def _library(settings) -> Path | None:
    home = getattr(settings, "home", None)
    return Path(home) / "bench-library" if home else None


def _library_items(settings) -> list[dict]:
    lib = _library(settings)
    if lib is None:
        return []
    try:
        items = json.loads((lib / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [x for x in items if isinstance(x, dict) and x.get("file") and (lib / str(x["file"])).is_file()] if isinstance(items, list) else []


def _reference_scope(brief: str) -> str:
    """Keep prior, reviewed references only within the same design task."""
    import hashlib
    return hashlib.sha256(" ".join(brief.split()).encode("utf-8")).hexdigest()


def _library_add(settings, root: Path, bench: list[dict], *, scope: str = "") -> int:
    """리뷰어가 잣대로 쓸 수 있다고 본 이번 실행의 실제 제품 화면을 PC 전체 모음에 더한다 — 다음 실행의 블라인드 순위 묶음을 채운다.
    같은 그림(내용 해시)은 한 번만. 같은 제품은 새 그림으로 바꾼다. 넘치면 오래된 것부터 뺀다. 더한 수를 돌려준다."""
    import hashlib
    import time
    lib = _library(settings)
    if lib is None:
        return 0
    items = _library_items(settings)
    added = 0
    for b in bench:
        src = root / b["shot"]
        try:
            data = src.read_bytes()
        except OSError:
            continue
        digest = hashlib.sha1(data).hexdigest()[:16]
        if any(x.get("sha") == digest for x in items):
            continue
        keys = _product_keys(b)
        for old in [x for x in items if keys & _product_keys(x)]:
            items.remove(old)
            for f in filter(None, (old["file"], old.get("sheet"))):
                (lib / str(f)).unlink(missing_ok=True)
        lib.mkdir(parents=True, exist_ok=True)
        name = f"{digest}{src.suffix.lower() or '.png'}"
        (lib / name).write_bytes(data)
        entry = {"product": b.get("product") or "", "url": b.get("url") or "", "file": name, "sha": digest, "scope": scope, "added": time.time()}
        if b.get("sheet"):  # the page past its first screen — a later run ranks whole pages against whole pages
            try:
                shutil.copyfile(root / b["sheet"], lib / f"{digest}-sheet.png")
                entry["sheet"] = f"{digest}-sheet.png"
            except OSError:
                pass
        items.append(entry)
        added += 1
    if not added:
        return 0
    items.sort(key=lambda x: x.get("added") or 0)
    for old in items[:-LIBRARY_MAX]:
        for f in filter(None, (old["file"], old.get("sheet"))):
            (lib / str(f)).unlink(missing_ok=True)
    items = items[-LIBRARY_MAX:]
    tmp = lib / "index.json.tmp"
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(lib / "index.json")
    return added


def _sheet_of(root: Path, shot: str) -> str | None:
    """The whole-page sheet of a picture under the target folder (screens.page_sheet), as a path from that folder; None for one screen."""
    from beom_workbench.core import screens
    try:
        sheet = screens.page_sheet(root / shot)
        return sheet.relative_to(root).as_posix() if sheet else None
    except (OSError, ValueError):
        return None


def _rank_pool(settings, root: Path, work: Path, bench: list[dict], seed: str, n: int = RANK_POOL, *, scope: str = "") -> list[dict]:
    """블라인드 순위에 섞을 실제 제품 묶음 — 이번 실행의 견줄 화면 + 앞 실행들이 모아 둔 다른 제품 화면으로 n 개까지.
    실행 안에서는 한 번 골라 고정한다 (라운드마다 묶음이 바뀌면 판끼리의 몫을 견줄 수 없다). 고르는 순서는 실행 id 로 정해 다시 돌려도 같다.
    모음의 그림은 대상 폴더 안(work/pool)으로 복사한다 — 순위 판정은 대상 폴더 기준 경로를 읽는다."""
    import random
    pool = [dict(b) for b in bench]
    taken = set().union(*(_product_keys(b) for b in pool)) if pool else set()
    lib = _library(settings)
    cands = [x for x in _library_items(settings) if x.get("scope", "") == scope]
    random.Random(seed).shuffle(cands)
    for x in cands:
        if len(pool) >= n:
            break
        keys = _product_keys(x)
        if keys & taken:
            continue  # 같은 제품을 두 번 넣으면 그 제품의 무게가 두 배가 된다
        dest = work / "pool" / str(x["file"])
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(lib / str(x["file"]), dest)
        except OSError:
            continue
        taken |= keys
        item = {"product": x.get("product") or "", "url": x.get("url") or "", "shot": dest.relative_to(root).as_posix(), "library": True}
        if x.get("sheet"):
            try:
                shutil.copyfile(lib / str(x["sheet"]), dest.with_name(str(x["sheet"])))
                item["sheet"] = dest.with_name(str(x["sheet"])).relative_to(root).as_posix()
            except OSError:
                pass
        pool.append(item)
    return pool


def _capture_index(settings, run: dict, root: Path, refs: list[dict]) -> dict[str, set[str]]:
    """Keep URL and shot together. An unrelated file inside the project is not research."""
    from beom_workbench.core import inbox

    pairs = [(r.get("url"), r.get("shot")) for r in refs or []]
    try:
        events = inbox.events(settings, run["id"])[0]
    except Exception:  # noqa: BLE001
        events = []
    for event in events:
        if event.get("kind") != "design_refs":
            continue
        urls, shots = event.get("urls"), event.get("shots")
        if isinstance(urls, list) and isinstance(shots, list) and len(urls) == len(shots):
            pairs.extend(zip(urls, shots))
    result: dict[str, set[str]] = {}
    for url, shot in pairs:
        if not url or not shot:
            continue
        try:
            path = (root / str(shot)).resolve()
            rel = path.relative_to(root).as_posix()
            if path.is_file():
                result.setdefault(rel, set()).add(str(url))
        except (ValueError, RuntimeError, OSError):
            continue
    return result


_working_capture = set()


def _renderer_problem() -> str:
    """Verify the local Windows renderer before spending a model turn or moving a prior design."""
    import os, sys
    if sys.platform != "win32":
        return ""
    from beom_workbench.core import screens
    key = (sys.executable, os.getenv("QTWEBENGINE_DISABLE_SANDBOX"), os.getenv("QTWEBENGINEPROCESS_PATH"))
    if key in _working_capture:
        return ""
    try:
        with tempfile.TemporaryDirectory(prefix="beom-preview-") as directory:
            base = Path(directory)
            (base / "test.html").write_text("<!doctype html><title>Preview</title><h1>Preview</h1>", "utf8")
            png = base / "preview.png"
            spec = screens.page_spec({"file": "test.html"}, None, base, str(png))
            rows = screens.capture([spec])
            if not rows or not rows[0].get("ok") or not png.is_file() or not png.stat().st_size:
                return "화면 확인 엔진이 미리보기를 만들지 못했습니다. 시안 생성은 시작하지 않았습니다."
    except Exception as exc:
        return f"화면 확인 준비 실패. 시안 생성 전 중지했습니다. {exc}"
    _working_capture.add(key)
    return ""


def run_studio(settings, run: dict, brief: str, refs: list[dict], log=None, web: bool = True, budget: float | None = None) -> dict:
    """(구조 초안 ‖ 출발점 → 브랜드 ‖ 견줄 화면) → (구조 리뷰 ‖ 디렉션) → 화면(동시에) → 다듬기(필요한 것만, 동시에).
    web=False(사용자가 웹 접속을 허락하지 않음)면 견줄 화면을 찾지 않는다.
    budget: 이 실행의 비용 상한에서 남은 금액(달러, 없으면 None) — 다 쓰면 다듬기를 더 하지 않고 가장 좋았던 판을 낸다
    (다듬기는 더 낫게 하는 단계라 멈춰도 낼 시안이 있다. 앞 단계는 멈추면 낼 것이 없어 끝까지 간다).
    결과: {ok, looks: [{file, system, name, overall, bar, scores, verdict, fixes}], bench: [...], cost_usd, steps}."""
    root = Path(run["target_root"]).resolve()
    work = root / ".beom" / "design"
    if (run.get("agent") or "claude") not in ("claude", "codex"):
        return {"ok": False, "error": "선택한 에이전트는 스튜디오를 지원하지 않습니다"}
    if work.resolve() != work or (work.parent / "looks").resolve() != work.parent / "looks":
        return {"ok": False, "error": "시안 폴더가 다른 경로로 연결되어 있습니다"}
    if budget is not None and budget <= 0:
        return {"ok": False, "error": "남은 작업 예산이 없어 새 시안을 시작하지 않았습니다.", "cost_usd": 0.0, "steps": []}
    problem = _renderer_problem()
    if problem:
        return {"ok": False, "error": problem, "cost_usd": 0.0, "steps": [], "retryable": False}
    backup = None
    if work.is_dir() and any(work.iterdir()):
        # Preserve previous work even on cancellation, partial output, quota or setup failure.
        backup = Path(tempfile.mkdtemp(prefix="design-history-", dir=work.parent))
        work.rename(backup / "design")
    result = {}
    try:
        result = _make_studio(settings, run, brief, refs, log, web, budget, root, work)
        return result
    finally:
        if backup is not None and not result.get("ok"):
            if work.exists():
                work.rename(backup / "incomplete")
                if result.get("error"):
                    result["error"] = result["error"].replace(work.as_posix(), (backup / "incomplete").as_posix())
            (backup / "design").rename(work)


def _make_studio(settings, run, brief, refs, log, web, budget, root, work):
    from beom_workbench.core import designreview
    work.mkdir(parents=True, exist_ok=True)
    ref_lines = "\n".join(f"- {r['url']}: {(root / r['shot']).as_posix()}" for r in refs) or "- (없음)"
    cost, steps = 0.0, []

    def note(step: str, **data):
        steps.append({"step": step, **data})
        if log:
            log(step, **data)

    from beom_workbench.core import designskills
    guides = {st: designskills.guide(settings, st, run) for st in ("structure", "brand", "board", "screen")}
    gtext = {st: g["text"] for st, g in guides.items()}
    measured = designparts.packs(settings)  # 설치된 부품 스타일 팩과 잰 모습 (없으면 손으로 짠 부품 세트)
    parts_rule = _parts_rule(settings)
    image_rule = _image_rule(settings)
    note("skill_guide", used={st: g["used"] for st, g in guides.items()},
         **({"missing": sorted({m for g in guides.values() for m in g["missing"]})} if any(g["missing"] for g in guides.values()) else {}))

    def fail(error: str) -> dict:
        # Say what was already made: told only "240초 안에 끝나지 않음", the agent called the studio again, which cleared these files
        # and redrew everything from zero (another 15 minutes of designers)
        made = sorted(f.name for f in work.glob("*.html"))
        if made:
            error += (f" — 이 스튜디오가 만든 시안은 {work.as_posix()} 에 남아 있다 ({', '.join(made)}). 다시 부르면 이 시안을 보관하고 처음부터"
                      " 다시 만든다")
        return {"ok": False, "error": error, "cost_usd": round(cost, 4), "steps": steps}

    # 1) 동시에 — (가) 구조 초안, (나) 출발점 → 브랜드 보드
    def spent(stage: str, pending: float = 0.0) -> bool:
        if budget is None or cost + pending < budget:
            return False
        note("budget_stop", stage=stage, spent=round(cost + pending, 4), limit=budget)
        return True

    cap_error = "작업 예산을 사용했습니다. 검토가 끝나지 않은 시안에는 통과 표시를 붙이지 않습니다."

    def structure() -> dict:
        res = _run_designer(settings, run, work, STRUCTURE_PROMPT.format(brief=brief, refs=ref_lines, n=STRUCTURES,
                                                                         guide=gtext["structure"], skill_line=_skill_line(gtext["structure"])))
        info = _last_json(res.get("text") or "", "structures")
        meta = next((j for j in _objects_of(res.get("text") or "") if isinstance(j, dict) and "structures" in j), {})
        items = [x for x in (info or []) if isinstance(x, dict) and (work / str(x.get("file") or "")).is_file()]
        if not items:  # JSON 을 못 냈어도 만든 파일은 쓴다
            items = [{"file": f.name} for f in sorted(work.glob("struct-*.html"))]
        return {**res, "meta": meta, "items": items[:STRUCTURES]}

    def brands() -> dict:
        axes = " / ".join(f"{name} — {lo.split(' — ')[0]} 또는 {hi.split(' — ')[0]}" for name, lo, hi in AXES)
        res = _run_designer(settings, run, work, START_PROMPT.format(brief=brief, refs=ref_lines, n=EXPLORE, axes=axes,
                                                                     field=_field_facts(root, refs) or "(잰 화면 없음)", guide=gtext["brand"],
                                                                     skill_step=_skill_step(gtext["brand"])), PLAN_TOOLS)
        dirs = [d for d in (_last_json(res.get("text") or "", "directions") or []) if isinstance(d, dict)][:EXPLORE]
        if res.get("ok") is False or not dirs:
            return {"error": res.get("error") or "디자이너가 방향을 정하지 못함", "cost_usd": res.get("cost_usd", 0), "start": res}
        for d in dirs:
            d["position"] = _declared_position(d)
        near = [(i + 1, j + 1) for i in range(len(dirs)) for j in range(i + 1, len(dirs))
                if dirs[i]["position"] and dirs[j]["position"] and not _apart(dirs[i]["position"], dirs[j]["position"])]
        note("start", directions=[d.get("name") for d in dirs], positions=[" · ".join(d["position"].values()) for d in dirs], took=_took([res]),
             **({"same_position": near} if near else {}))

        def board(i: int, d: dict):
            sysfile = f"brand-{i + 1}-system.css"
            return lambda: _run_designer(settings, run, work, BOARD_PROMPT.format(
                brief=brief, file=f"brand-{i + 1}.html", direction=json.dumps(d, ensure_ascii=False, indent=1),
                parts_arg=_parts_arg(measured), sysfile=sysfile, parts_rule=parts_rule, image_rule=_image_rule(settings, board=True),
                guide=gtext["board"], skill_step=_skill_step(gtext["board"])))
        if spent("boards", res.get("cost_usd", 0)):
            return {"error": cap_error, "cost_usd": res.get("cost_usd", 0)}
        outs = _parallel([board(i, d) for i, d in enumerate(dirs)])
        return {"dirs": dirs, "outs": outs, "cost_usd": res.get("cost_usd", 0) + sum(o.get("cost_usd", 0) for o in outs)}

    def benchmarks() -> dict:
        if not web:
            return {"bench": [], "cost_usd": 0, "error": "웹 접속을 허락하지 않아 견줄 화면 없이 진행"}
        res = _run_designer(settings, run, work, BENCH_PROMPT.format(brief=brief, n=BENCH, rank_min=RANK_MIN, have=_have_block(root, refs)), BENCH_TOOLS)
        got = found(res)
        _measure_bench(work, got[:6])
        return {**res, "bench": got[:6]}

    def found(res: dict) -> list[dict]:
        """The real product screens a researcher's answer names — only the ones the toolkit itself captured in this run."""
        # 참고 화면(refs)도 툴킷이 찍은 것이다 (그림이 있다) — 그 주소를 버리면 모음에 주소 없이 쌓여, 같은 제품이 이름만 달리
        # ('GitHub 프로필 (기여 달력)' · 'GitHub (프로필 페이지 — 기여 달력)') 순위 묶음에 두 번 들어갔다 (실험: 일곱 번 모두)
        captured = _capture_index(settings, run, root, refs)
        got = []
        for b in _last_json(res.get("text") or "", "bench") or []:
            if not isinstance(b, dict) or not b.get("shot"):
                continue
            p = Path(str(b["shot"]))
            p = p if p.is_absolute() else root / p
            try:
                rel = p.resolve().relative_to(root).as_posix()
            except (ValueError, RuntimeError, OSError):
                continue
            urls = captured.get(rel, set())
            url = str(b.get("url") or "")
            if not url and len(urls) == 1:
                url = next(iter(urls))
            if url in urls and not any(g["shot"] == rel or g["url"] == url for g in got):
                got.append({"product": str(b.get("product") or "")[:60],  # cut: a product name is a short label
                            "role": b.get("role") if b.get("role") in ("task", "craft") else "",
                            # 다시 열어 잴 주소는 툴킷이 찍은 기록에 있는 것만 — 디자이너가 적은 아무 주소나 브라우저로 열지 않는다
                            "url": url, "shot": rel,
                            "composition": " ".join(str(b.get("composition") or "").split())[:400],  # cut: the researcher's note beside the picture, which holds the whole page
                            "why": str(b.get("why") or "")[:200]})  # cut: a one-line reason for the record
        for g in got:  # a page shot to its end (wb_design_refs whole=true) — its sheet goes to designers, reviewer and the blind rank
            sheet = _sheet_of(root, g["shot"])
            if sheet:
                g["sheet"] = sheet
        return got

    def brand_review(files: list[Path], position_of: dict):
        shots = _shoot(root, files, "brand", settings, screen=False)
        for it in shots:  # 디자이너가 정한 방향의 자리 — 리뷰어가 그 자리가 이 제품에 맞는지까지 본다
            p = position_of.get(it["label"])
            if p:
                it["note"] = " / ".join(x for x in (f"디자이너가 정한 이 방향의 자리: {_position_text(p)}", it.get("note")) if x)
        return designreview.run(settings, run, brief, shots, refs, kind="brand")

    def brands_reviewed() -> dict:
        # 브랜드 보드 리뷰는 견줄 화면이 필요 없다 — 견줄 화면을 찾는 동안(실험: 13분, 구조·브랜드는 4분에 끝남) 바로 리뷰한다
        b = brands()
        if b.get("error"):
            return b
        files = [work / f"brand-{i + 1}.html" for i in range(len(b["dirs"])) if (work / f"brand-{i + 1}.html").is_file()]
        if not files:
            return b
        if spent("brand_review", b.get("cost_usd", 0)):
            return {**b, "error": cap_error}
        return {**b, "review": brand_review(files, {f"brand-{i + 1}": d.get("position") for i, d in enumerate(b["dirs"])})}

    st, br, bn = _parallel([structure, brands_reviewed, benchmarks])
    cost += st.get("cost_usd", 0) + br.get("cost_usd", 0) + bn.get("cost_usd", 0)
    bench = bn.get("bench") or []
    note("bench", products=[b["product"] for b in bench], shots=[b["shot"] for b in bench], took=_took([bn]), **({"error": bn.get("error")} if not bench else {}))
    def render_bench() -> str:
        lines = "\n".join(f"- {b['product']}" + (f" ({'같은 과업을 푸는 제품' if b.get('role') == 'task' else '마감 본보기'})" if b.get("role") else "")
                          + f": {(root / b['shot']).as_posix()}"
                          + (f" (첫 화면) · 페이지 전체: {(root / b['sheet']).as_posix()}" if b.get("sheet") else "") + f" — {b['composition']}"
                          + (f"\n  툴킷이 잰 것 — {designreview.measured(b['variety'])}" if b.get("variety") else "") for b in bench)
        return BENCH_BLOCK.format(lines=lines) if bench else ""
    bench_block = render_bench()
    if br.get("error"):
        return fail(br["error"])
    note("structure", files=[x["file"] for x in st["items"]], task=(st.get("meta") or {}).get("task"), took=_took([st]))
    dirs = br["dirs"]
    files = [work / f"brand-{i + 1}.html" for i in range(len(dirs)) if (work / f"brand-{i + 1}.html").is_file()]
    if not files:
        return fail("디자이너가 브랜드 보드를 만들지 못함")
    names = {f"brand-{i + 1}": str(d.get("name") or f"brand-{i + 1}") for i, d in enumerate(dirs)}
    position_of = {f"brand-{i + 1}": d.get("position") for i, d in enumerate(dirs)}
    note("brand", files=[f.name for f in files], took=_took(br["outs"]))

    # 2) 구조 리뷰 (견줄 화면과 함께) — 브랜드 디렉션 리뷰는 1단계에서 이미 돌았다
    sfiles = [work / x["file"] for x in st["items"]]

    def structure_review():
        if not sfiles:
            return {"ok": False, "error": "구조 초안이 없다", "cost_usd": 0}
        shots = _shoot(root, sfiles, "struct", None, screen=False)
        by_file = {x["file"]: x for x in st["items"]}
        for it in shots:  # 디자이너가 적은 구조의 생각·상태 처리 — 리뷰어가 그림과 함께 본다
            x = by_file.get(it["label"] + ".html") or {}
            said = f"디자이너의 설명 — {x.get('idea') or ''} / 상태·극단값: {x.get('states') or ''}" if x.get("idea") or x.get("states") else ""
            it["note"] = " / ".join(y for y in (said, it.get("note")) if y)  # keep what the capture could not see
        return designreview.run(settings, run, brief, shots, [], kind="structure", bench=bench)
    rv = br.get("review") or {"ok": False, "error": "디렉션 리뷰를 돌리지 못함", "cost_usd": 0}
    cost += rv.get("cost_usd", 0)
    if not rv.get("ok"):
        return fail(rv.get("error") or "디렉션 리뷰 실패")
    if spent("structure_review"):
        return fail(cap_error)
    sv = structure_review()
    cost += sv.get("cost_usd", 0)
    stems = [f.stem for f in files]
    graded = [{**x, "label": s} for x in rv["looks"] for s in [_stem_of(x["label"], stems)] if s]
    if not graded:
        return fail("디렉션 리뷰가 어느 브랜드 보드를 평가했는지 알 수 없음: " + ", ".join(x["label"] for x in rv["looks"])[:200])  # cut: diagnostic label preview only
    ranked = _keep_directions(graded, position_of, KEEP)
    # the reviewer's reasons go into the record too — without them nobody can tell why a direction was dropped (the reviewer keeps no session)
    note("direct", scores=[(x["label"], x["overall"]) for x in graded], keep=[x["label"] for x in ranked], why=_why(graded))
    sstems = [f.stem for f in sfiles]
    sgraded = [{**x, "label": s} for x in (sv.get("looks") or []) for s in [_stem_of(x["label"], sstems)] if s] if sv.get("ok") else []
    # 시안마다 다른 구조 — 한 구조에 브랜드만 두 벌 입히면 '서로 다른 방향 둘'이 아니라 '한 방향 두 벌'이었다 (맥락 없는 비평).
    # 기준에 못 미친 구조도 쓰되 그 리뷰의 고칠 것을 화면 디자이너가 함께 받는다
    sranked = sorted(sgraded, key=lambda x: (designreview.passed(x, "structure"), x["overall"]), reverse=True)
    picks = sranked[:KEEP] or ([{"label": sstems[0], "overall": 0, "verdict": "", "fixes": []}] if sstems else [])
    note("structure_review", scores=[(x["label"], x["overall"], designreview.weak(x, "structure")) for x in sgraded], bar=sv.get("bar"), why=_why(sgraded),
         bench=[(b["label"], b.get("overall")) for b in sv.get("bench") or []],
         **({"error": sv.get("error")} if not sv.get("ok") else {}))
    # 구조 리뷰가 먼저 견줄 화면을 판정했다 — 잣대로 쓸 수 없다고 한 것(마케팅 연출·잘린 캡처)은 빼고 디자이너와 다음 리뷰는 쓸 수 있는 것만 본다
    # (실험: 잘린 저화질 캡처와 홍보 이미지가 잣대에 끼어 기준선이 실제 제품 수준보다 낮았다)
    verdict = {b["label"]: b for b in sv.get("bench") or []}
    # An omitted or ambiguous verdict does not approve a reference. A small set
    # is still useful to the designer, but never pad it with unrelated screenshots.
    vetted, dropped, seen = [], [], set()
    found_all = [dict(b) for b in bench]
    for i, item in enumerate(bench, 1):
        rating = verdict.get(f"bench-{i}") or {}
        keys = _product_keys(item)
        if not sv.get("ok") or rating.get("usable") is not True:
            dropped.append((item["product"], rating.get("reason") or "비교 적합성 미확인"))
        elif keys & seen:
            dropped.append((item["product"], "같은 제품 중복"))
        else:
            vetted.append(item)
            seen.update(keys)
    if dropped:
        note("bench_vetted", dropped=dropped)
        bench[:] = vetted
        bench_block = render_bench()
    scope = _reference_scope(brief)
    pool = _rank_pool(settings, root, work, bench, seed=str(run.get("id") or ""), scope=scope) if brief.strip() else list(bench)
    if vetted and brief.strip():
        _library_add(settings, root, vetted, scope=scope)
    if len(pool) > len(bench):
        note("rank_pool", products=[b["product"] for b in pool], from_library=len(pool) - len(bench))
    # pages shot to their end = the researcher was gathering a field of public pages for the rank; a working screen's few
    # benchmarks sit behind logins and are not chased (the researcher once spent 12 minutes hunting public demos)
    topup = bool(web and brief.strip() and len(pool) < RANK_MIN and any(b.get("sheet") for b in found_all))
    if 0 < len(pool) < RANK_MIN and not topup:
        note("rank_skipped", products=len(pool), need=RANK_MIN)

    def more_bench() -> dict:
        """Find the real pages the blind rank still lacks, while the screens are being drawn (it costs the run no waiting).
        Each find gets its own verdict before it joins the pool — an unvetted capture is not a yardstick."""
        added, lost, outs_, spent_, err = [], [], [], 0.0, ""
        known = [*found_all, *pool]
        try:
            while len(pool) + len(added) < RANK_MIN:  # bound: a pass that brings no usable real page ends the search
                have = "\n".join(f"- {b.get('product') or ''} ({b.get('url') or ''})" for b in [*pool, *added]) or "(없음)"
                gone = "\n".join(f"- {p}: {why}" for p, why in [*dropped, *lost]) or "(없음)"
                res = _run_designer(settings, run, work, MORE_BENCH_PROMPT.format(
                    brief=brief, need=RANK_MIN - len(pool) - len(added), have=have, lost=gone), BENCH_TOOLS)
                outs_.append(res)
                spent_ += res.get("cost_usd", 0)
                taken = set().union(*(_product_keys(b) for b in known)) if known else set()
                new = []
                for g in found(res):
                    keys = _product_keys(g)
                    if not keys & taken:  # a product already in the pool, or already dropped, is not found again
                        new.append(g)
                        taken |= keys
                if not new:
                    break
                known += new
                vr = designreview.vet_bench(settings, run, new)
                spent_ += vr.get("cost_usd", 0)
                good = [g for g, v in zip(new, vr["verdicts"]) if v["usable"]]
                lost += [(g["product"], v["reason"] or "비교 적합성 미확인") for g, v in zip(new, vr["verdicts"]) if not v["usable"]]
                if not good:
                    break
                added += good
        except Exception as e:  # noqa: BLE001 — the screens drawn beside this search must not be lost to it
            err = str(e)[:200]  # cut: diagnostic preview only
        return {"added": added[:RANK_POOL - len(pool)], "lost": lost, "cost_usd": spent_, "outs": outs_, "error": err}
    meta = st.get("meta") or {}
    sinfo = {Path(x["file"]).stem: x for x in st["items"]}

    # 3) 화면 — 고른 브랜드마다 디자이너 한 명, 동시에 (고른 구조 위에)
    chosen = [{"stem": "look-" + "abcdefg"[i], "name": names.get(x["label"], x["label"]), "overall": 0.0, "verdict": "", "fixes": [],
               "scores": {}, "struct": (picks[i % len(picks)]["label"] if picks else None),
               "position": position_of.get(x["label"])} for i, x in enumerate(ranked)]
    for c, x in zip(chosen, ranked):  # 브랜드 보드의 디자인 시스템 파일에서 시작 — 화면이 보드와 같은 토큰·부품 위에 선다
        src = work / f"{x['label']}-system.css"
        if src.is_file():
            shutil.copyfile(src, work / f"{c['stem']}-system.css")

    def screen(c: dict, x: dict):
        sp = next((y for y in picks if y["label"] == c["struct"]), {})
        si = sinfo.get(c["struct"] or "", {})
        return lambda: _run_designer(settings, run, work, SCREEN_PROMPT.format(
            brief=brief, stem=c["stem"], board=f"{x['label']}.html", name=c["name"], score=x["overall"], verdict=x["verdict"],
            fixes=" / ".join(x["fixes"]) or "없음", struct=f"{c['struct']}.html" if c["struct"] else "(없음 — 핵심 과업에서 직접 정한다)",
            idea=si.get("idea") or "", task=meta.get("task") or "", priority=" > ".join(map(str, meta.get("priority") or [])),
            states=si.get("states") or "", sscore=sp.get("overall", 0), sverdict=sp.get("verdict") or "", sfixes=" / ".join(sp.get("fixes") or []) or "없음",
            bench=bench_block, position=_position_text(c["position"]) or "(없음)",
            tokens=_tokens_again(c["stem"], x["label"]),
            parts_rule=parts_rule, image_rule=image_rule,
            guide=gtext["screen"], skill_line=_skill_line(gtext["screen"])), craft=True)
    if spent("screen"):
        return fail(cap_error)
    outs = _parallel([screen(c, x) for c, x in zip(chosen, ranked)] + ([more_bench] if topup else []))
    more = outs.pop() if topup else None
    cost += sum(o.get("cost_usd", 0) for o in outs)
    note("screen", structs=[c["struct"] for c in chosen], took=_took(outs))
    if more is not None:
        cost += more["cost_usd"]
        pool.extend(more["added"])
        if more["added"]:
            _library_add(settings, root, more["added"], scope=scope)
        note("bench_more", added=[b["product"] for b in more["added"]], dropped=more["lost"], products=len(pool), took=_took(more["outs"]),
             **({"error": more["error"]} if more["error"] else {}))
        if len(pool) < RANK_MIN:
            note("rank_skipped", products=len(pool), need=RANK_MIN)

    visual_keys: dict[tuple[str, int], str] = {}

    def review(rnd: int, only: list[dict] | None = None) -> bool:
        """Review (and rank) the looks of this round — only the ones that changed: re-reviewing an untouched look cost a review and a
        rank and let the judge's noise flip a pass into a fail (request5: an unchanged pass went 0.67 -> 0.42)."""
        nonlocal cost
        cost0 = cost  # 리뷰·순위 판정에 든 비용을 기록에 따로 남긴다 (디자이너 비용은 took 에 있다)
        looks = [work / f"{c['stem']}.html" for c in (only if only is not None else chosen) if (work / f"{c['stem']}.html").is_file()]
        if not looks:
            return False
        shots = _shoot(root, looks, f"screen{rnd}", settings)
        # A "checks only" instruction says nothing about what the designer actually changed.
        # Capture all changes once, then batch only genuinely new evidence into the CLI request.
        current = {c["stem"]: c for c in chosen}
        pending = []
        for it in shots:
            stem = it["label"]
            c = current[stem]
            gap = _evidence_gap(it, root)
            if gap:
                # A failed capture cannot be repaired by asking the designer for another
                # style. On later rounds the caller restores the last verified files.
                note("capture_incomplete", round=rnd, look=stem, why=gap)
                if not rnd:
                    c.update(evidence_gap=gap, lint=it.get("lint") or [], round_now=0, verdict=gap)
                    keep_if_best(c, 0)
                continue
            key = _visual_key(root, it)
            if key:
                visual_keys[stem, rnd] = key
            if rnd and key and key == visual_keys.get((stem, c.get("round_now"))):
                previous = set(_blocking(c.get("lint")))
                lint = it.get("lint") or []
                c.update(lint=lint, variety=it.get("variety"), round_now=rnd,
                         fixes=_blocking(lint) + [f for f in c.get("fixes") or [] if f not in previous])
                keep_if_best(c, rnd)
                note("review_reused", round=rnd, look=stem, why="same_desktop_mobile_and_parts")
            else:
                pending.append(it)
        if not pending:
            return True
        shots = pending
        labels = {it["label"] for it in shots}
        looks = [f for f in looks if f.stem in labels]
        pos = {c["stem"]: c.get("position") for c in chosen}
        for it in shots:  # the direction the designer chose, and where the screen measured off it — facts for the reviewer to weigh, not a gate
            if pos.get(it["label"]):
                off = _off_position(pos[it["label"]], it.get("variety"))
                mine = f"디자이너가 정한 이 방향의 자리: {_position_text(pos[it['label']])}" + (f" ({'; '.join(off)})" if off else "")
                it["note"] = " / ".join(y for y in (mine, it.get("note")) if y)  # keep what the capture could not see
        # 견줄 화면이 있으면 그것이 잣대다 — 브랜드 분위기를 위해 찍은 참고 그림(사진·장소)은 화면의 완성도를 견줄 대상이 아니다.
        # 견줄 화면의 점수는 첫 리뷰에서 매긴 것을 끝까지 쓴다 (실험: 리뷰마다 다시 매기니 잣대가 6↔7 로 움직였다)
        # 다듬은 판은 앞 판의 고칠 점과 디자이너의 답(고치지 않은 것과 까닭)을 함께 넘겨 이어서 본다 — 처음 보는 리뷰어가 판마다 새 목록을 내지 않게
        prior = {c["stem"]: {"fixes": c.get("review_fixes") or [], "declined": c.get("declined") or []}
                 for c in chosen if c.get("review_fixes") and any(f.stem == c["stem"] for f in looks)}
        rv = designreview.run(settings, run, brief, shots, [] if bench else refs, bench=bench, fixed=bench_scores or None,
                              noted=request_notes or None, prior=prior or None)
        cost += rv.get("cost_usd", 0)
        sent = {f.stem for f in looks}

        def unscored(stems: set[str]) -> None:
            # A look changed this round but got no new score keeps the score of the version it had — so it gets that version back too.
            # Left as it was, the edited file shipped with the earlier version's verdict (the reviewer had left it out, or the review failed)
            for c in chosen:
                if c["stem"] in stems and c.get("round_now", rnd) != rnd:
                    back = []
                    for n in (f"{c['stem']}.html", f"{c['stem']}-system.css"):
                        original = hist / f"r{c['round_now']}-{n}"
                        if original.is_file():
                            shutil.copyfile(original, work / n)
                            back.append(n)
                        elif n.endswith(".css"):
                            (work / n).unlink(missing_ok=True)
                    note("review_missing", round=rnd, look=c["stem"], restored=c["round_now"] if back else None)
        if not rv.get("ok"):
            note("review", round=rnd, error=rv.get("error"))
            unscored(sent)
            return False
        # Ignore ambiguous labels instead of letting the last answer win.
        matches = [(_stem_of(x["label"], sorted(sent)), x) for x in rv["looks"]]
        by = {label: x for label, x in matches if label in sent and sum(k == label for k, _ in matches) == 1}
        # An incomplete reviewer response is not a low-quality design. Do not ask
        # the designer to change an unobserved attribute or discard a verified version.
        incomplete = {stem for stem, item in by.items() if not designreview.complete_scores(item)}
        for stem in sorted(incomplete):
            del by[stem]
            note("review_incomplete", round=rnd, look=stem)
            if not rnd:
                candidate = current[stem]
                reason = "항목별 검토 기록이 불완전해 화면 수정 보류"
                candidate.update(evidence_gap=reason, round_now=0, verdict=reason)
                keep_if_best(candidate, 0)
        unscored(sent - set(by) - (incomplete if not rnd else set()))
        lint = {it["label"]: it.get("lint") or [] for it in shots}
        variety = {it["label"]: it.get("variety") for it in shots}
        for c in chosen:
            if c["stem"] in by:
                # A new review may have no valid rank. Never inherit one from the previous HTML.
                for metric in ("standing", "spread", "bench_n"):
                    c.pop(metric, None)
                c.update(overall=by[c["stem"]]["overall"], fixes=_blocking(lint.get(c["stem"])) + by[c["stem"]]["fixes"],
                         review_fixes=by[c["stem"]]["fixes"], declined=[],
                         verdict=by[c["stem"]]["verdict"], lint=lint.get(c["stem"], []), scores=by[c["stem"]]["scores"],
                         bar=by[c["stem"]].get("bar") or 0, variety=variety.get(c["stem"]))
                c["round_now"] = rnd
        # Optional comparison of eligible directions, never a release criterion.
        review_cost = cost - cost0
        # First resolve objective defects. A blind vote cannot rescue an ineligible candidate.
        candidates = [c for c in chosen if c["stem"] in by]
        # A look with open defects is ranked too, so that what the blind judge sees missing beside real products joins its repair
        # and a repair can be measured (trial: a look kept out of the first rank by a toolkit finding was ranked only after its
        # repair, stood at 0.28 of the real pages, and had no round left). The standing never makes it ready and never puts it
        # above a ready look (see rank()).
        eligible = [c for c in candidates if not c.get("evidence_gap") and designreview.complete_scores(c)]
        if len(pool) >= RANK_MIN and len(candidates) != len(eligible):
            note("rank_filtered", round=rnd, skipped=[c["stem"] for c in candidates if c not in eligible])
        ranked_now = rank_round(rnd, eligible)
        for c in chosen:
            if c["stem"] in by:
                # the blind judge's words on what a look lacks beside real products stay with the look (rank_lacks) and reach the
                # person with the result — a comparison, not a defect: it neither blocks the look nor asks for an edit by itself
                keep_if_best(c, rnd)
        note("review", round=rnd, scores=[(c["stem"], c["overall"], designreview.weak(c), len(_blocking(c.get("lint")))) for c in chosen],
             why=_why([{**by[c["stem"]], "label": c["stem"]} for c in chosen if c["stem"] in by]),
             bar=rv.get("bar"), bench=[(b["label"], b.get("overall")) for b in rv.get("bench") or []],
             **({"standing": ranked_now} if ranked_now else {}),
             # what the blind judge said each look lacks, round by round — the result carries the last round's words only, and a
             # run's record could not say which gap the repair before it had been asked to close
             **({"lacks": {c["stem"]: c["rank_lacks"] for c in chosen if c["stem"] in by and c.get("rank_lacks")}} if ranked_now else {}),
             cost={"review": round(review_cost, 3), "rank": round(cost - cost0 - review_cost, 3)})
        if rv.get("bench"):
            bench_scores[:] = rv["bench"]
        for n in rv.get("request_notes") or []:
            if n not in request_notes:
                request_notes.append(n)
        return True

    # 다듬기가 시안을 나쁘게 만들기도 한다 (실험: 지적 목록대로 두 번 고치는 동안 브랜드가 씻겨 흔한 업무 앱이 되었는데 점수는 그대로였다).
    # 리뷰마다 판을 보관하고, 끝에는 가장 좋았던 판을 낸다 — 기준 통과 > 총점 > 구조 기준·정체성의 합
    hist = work / "history"
    bench_scores: list[dict] = []
    request_notes: list[str] = []  # 리뷰어가 요청 자체에 단 의견 — 시안을 고쳐서는 풀 수 없으니 끝에 사용자에게 전한다

    def rank(c: dict) -> tuple:
        sc = c.get("scores") or {}
        ready = designreview.decision(c)["ready"] and not _blocking(c.get("lint"))
        # a standing measured on a version with open defects feeds its repair only — it must not put that version above a later one
        # that was not ranked because it still has a defect
        place = designreview.standing_key(c) if ready else (0, c.get("overall") or 0, 0)
        return (ready, not designreview.blockers(c), place,
                sum(sc.get(k, 0) for k in (*designreview.RUBRICS["screen"]["core"], "identity")))

    def rank_round(rnd: int, looks: list[dict]) -> dict:
        """이번 판(과 가장 좋았던 앞 판)을 견줄 실제 제품과 섞어 블라인드로 줄 세운다 — 견줄 화면이 둘 이상일 때만."""
        nonlocal cost
        if len(pool) < RANK_MIN or not looks:
            return {}
        if budget is not None and cost >= budget:
            note("rank_skipped", round=rnd, why="budget_spent")
            return {}
        def item(label: str, n: int, stem: str) -> dict:
            pc = f".beom/design/shots/screen{n}-{stem}.png"
            sheet = _sheet_of(root, pc)  # a look longer than one screen is ranked as the whole page — what follows the first screen counts
            return {"label": label, "pc": pc, **({"sheet": sheet} if sheet else {})}
        items = [item(c["stem"], rnd, c["stem"]) for c in looks]
        for c in looks:
            c.pop("rank_lacks", None)
            b = c.get("best")
            if b and b["round"] != rnd:
                items.append(item(f"{c['stem']}@r{b['round']}", b["round"], c["stem"]))
        # 기준 화면 — 이번 시안에서 스타일을 걷어 낸 판(브라우저 기본 모습)은 덜 끝난 화면이 분명하다. 판정자가 이것을 실제 제품보다 위에
        # 두면 그 순위는 버린다 (구조 초안의 흑백 와이어프레임은 이미 정돈된 화면이라 일부 실제 제품보다 낫게 보여 기준이 되지 못했다)
        anchor = _unstyled_shot(root, work / f"{looks[0]['stem']}.html")
        rk = designreview.rank_blind(settings, run, (st.get("meta") or {}).get("task") or brief, items, pool, anchor=anchor)
        cost += rk.get("cost_usd", 0)
        if not rk.get("ok"):
            note("rank", round=rnd, error=rk.get("error"))
            return {}
        got, spread = rk["standing"], rk.get("spread") or {}
        for c in looks:
            if c["stem"] in got:
                c.update(standing=got[c["stem"]], spread=spread.get(c["stem"], 0), bench_n=rk["bench_n"])
                c["rank_lacks"] = list((rk.get("lacks") or {}).get(c["stem"]) or [])
            b = c.get("best")
            key = f"{c['stem']}@r{b['round']}" if b else ""
            if b and key in got:  # 앞 판도 같은 순위에서 다시 잰 값으로 — 다른 순위의 값과 섞어 견주지 않는다
                b.update(standing=got[key], spread=spread.get(key, 0), bench_n=rk["bench_n"])
        return got

    def keep_if_best(c: dict, rnd: int) -> None:
        hist.mkdir(exist_ok=True)
        for name in (f"{c['stem']}.html", f"{c['stem']}-system.css"):
            if (work / name).is_file():
                shutil.copyfile(work / name, hist / f"r{rnd}-{name}")
        snap = {k: c.get(k) for k in REVIEW_FIELDS}
        c.setdefault("trail", []).append({**snap, "round": rnd})
        if c.get("best") is None or rank(c) > rank(c["best"]):
            c["best"] = {**snap, "round": rnd}

    # Never send failed or unreviewed output to the chooser, even when an old file still exists.
    chosen[:] = [c for c, result in zip(chosen, outs) if result.get("ok") is not False and
                 (work / f"{c['stem']}.html").is_file()]
    if spent("screen_review"):
        return fail(cap_error)
    if not chosen or not review(0):
        reason = next((item["error"] for item in reversed(steps) if item.get("step") == "review" and item.get("error")), None)
        reason = reason or next((o["error"] for o in outs if o.get("error")), "시안 파일 또는 검토 결과 없음")
        return fail(f"시안 제작 또는 첫 화면 검토를 완료하지 못했습니다. {reason}")
    chosen[:] = [c for c in chosen if c.get("round_now") == 0 and c.get("best")]
    if not chosen:
        return fail("현재 시안과 일치하는 화면 검토 결과가 없습니다.")
    # 5) 다듬기 — 추천 시안이 기준을 넘으면 멈춘다. 못 넘은 시안만 동시에 고친다
    def done(c: dict) -> bool:  # 기준을 넘고 계획에서 걸릴 툴킷 점검(AI 티·깨짐)도 깨끗하다
        return not c.get("evidence_gap") and designreview.decision(c)["ready"] and not _blocking(c.get("lint"))

    # 추천 시안이 통과하면 점수를 더 올리려 다듬지 않는다. 다만 다른 시안에 남은 AI 티·깨짐은 계획을 받을 때 똑같이 걸리므로
    # (에이전트가 고치면 리뷰를 다시 받아야 한다) 그것만 여기서 고친다
    def back_to_best(c: dict) -> bool:
        return _back_to_best(c, work, hist, done)

    # Track each design independently. A sibling's progress must never fund repeated failed edits.
    seen = {c["stem"]: {_look_sig(work, c["stem"])} for c in chosen}
    closed: set[str] = set()  # looks that have had their closing repair (repair())
    def restore(c):
        for name in (f"{c['stem']}.html", f"{c['stem']}-system.css"):
            src = hist / f"r{c['round_now']}-{name}"
            if src.is_file():
                shutil.copyfile(src, work / name)
            else:
                (work / name).unlink(missing_ok=True)

    def repair(rnd: int, only: list[dict] | None = None) -> list[dict]:
        """Fix the visible defects together, verify once and report unresolved items. Returns the looks that earned another round:
        the ones this round left clearly higher beside real products and that real products still stand clearly above, and the
        ones still behind that have not had their one closing repair.
        only: the looks a later round is for (the ones the round before returned) — a defect alone gets the first round and no more."""
        nonlocal cost
        if budget is not None and cost >= budget:  # the run's cost cap is spent — deliver the best version so far instead of refining more
            note("refine_budget", round=rnd, spent=round(cost, 2), left=round(budget, 2))
            return []
        def must(c: dict) -> bool:
            return _edit_evidence(c, required=True)
        def behind(c: dict) -> list[str]:
            # A look can clear its review and still sit behind the real products it was ranked with (trial: a help-desk page with no
            # must-fix placed last of three beside two real sites, twice; one round on the judge's notes moved it to second, twice).
            # It stays ready - the rank is not a release rule - but what the judge saw missing is an observed gap, so it is repaired
            # like a defect. Behind = a clear step up is still open (designreview.room), not "below the middle of the field": looks
            # that stood above two thirds of the field's products were still placed last beside its two best, three runs in a row.
            if not designreview.room(c):
                return []
            return [f"{RANK_LACK} {x}" for x in c.get("rank_lacks") or []]
        todo = [c for c in (chosen if only is None else only) if not c.get("evidence_gap")
                and (behind(c) if only is not None else _blocking(c.get("lint")) or must(c) or behind(c))
                and (work / f"{c['stem']}.html").is_file()]
        if not todo:
            # 스튜디오가 다듬기를 마친 까닭을 남긴다 (기록 — 고칠 것이 남지 않았다)
            note("refine_settled", round=rnd, why="nothing_left")
            return []
        if only is not None:
            for c in todo:  # what the round before did to this look — without it the designer repeats the same kind of edit
                c["history"] = _refine_history(c)
        # the version each look has to beat: its best so far, re-measured in the ranking this round's version is measured in
        prior = {c["stem"]: c.get("best") or {} for c in todo}
        # Restrict the requested edit, but re-evaluate changed visual evidence even in checks-only mode.
        if "refine" not in gtext:
            g = designskills.guide(settings, "refine", run)
            gtext["refine"] = g["text"]
            note("skill_guide", used={"refine": g["used"]}, missing=g["missing"])
        checks_only = {c["stem"] for c in todo if not must(c) and not behind(c)}
        trailing = sorted(c["stem"] for c in todo if behind(c))

        def refine(c: dict):
            return lambda: _run_designer(settings, run, work, REFINE_PROMPT.format(
                brief=brief, stem=c["stem"], verdict=c["verdict"],
                fixes=" / ".join(dict.fromkeys(_blocking(c.get("lint")) + designreview.blockers(c) + behind(c))),
                bench=bench_block, position=_position_text(c.get("position")) or "(없음)",
                measured=designreview.measured(c["variety"]) if c.get("variety") else "(없음)",
                guide=gtext["refine"], skill_line=_skill_line(gtext["refine"]), image_rule=image_rule, history=c.get("history") or ""),
                craft=True)
        sig0 = {c["stem"]: _look_sig(work, c["stem"]) for c in todo}
        outs = _parallel([refine(c) for c in todo])
        cost += sum(o.get("cost_usd", 0) for o in outs)
        # a look the designer did not change (no edit, or the call failed) is not shot, reviewed or ranked again — the same files
        # give the same checks, and a second judge pass only adds noise and cost
        same = set()
        for c, result in zip(todo, outs):
            stem = c["stem"]
            sig = _look_sig(work, stem)
            if result.get("ok") is False or not (work / f"{stem}.html").is_file() or sig in seen[stem]:
                if sig != sig0[stem]:
                    restore(c)
                same.add(stem)
                note("refine_skip", round=rnd, look=stem, why=result.get("error") or "unchanged_or_repeated")
            seen[stem].add(sig)
        if same:
            note("refine_no_change", round=rnd, looks=sorted(same))
        for c, o in zip(todo, outs):  # 디자이너가 고치지 않은 고칠 점과 까닭 — 다음 리뷰가 그 까닭을 보고 같은 지적을 되풀이할지 정한다
            got = _last_json(o.get("text") or "", "declined")
            c["declined"] = [{"fix": str(d.get("fix") or "")[:200], "why": str(d.get("why") or "")[:200]}  # cut: short decline reasons for next review
                             for d in (got if isinstance(got, list) else []) if isinstance(d, dict) and d.get("fix")][:6]  # cut: reviewer context, not a limit on fixes
        note("refine", round=rnd, looks=[c["stem"] for c in todo], took=_took(outs), **({"checks_only": sorted(checks_only)} if checks_only else {}),
             **({"behind_real": trailing} if trailing else {}))
        changed = [c for c in todo if c["stem"] not in same]
        if changed and spent("refine_review"):
            for c in changed:
                restore(c)
            return []
        if changed:
            review(rnd, changed)
        again, closing = [], []
        for c in changed:
            if c.get("round_now") != rnd:
                restore(c)
                continue
            if not done(c):
                note("refine_unresolved", round=rnd, look=c["stem"])
            if behind(c):
                # Another round only on a measured step: the round before must have left the look clearly higher beside real
                # products (trial, same brief: three such rounds took a page from 2.5th of three beside two real sites to 1.75th,
                # one round left it between 2nd and 3rd four runs in a row). A round that did not earns no more of the same.
                if designreview.climbed(c, prior[c["stem"]]):
                    again.append(c)
                elif c["stem"] not in closed:
                    # The closing repair, once per look. The judge's notes on this version are new observations — written about a
                    # page no repair has seen — and they were dropped with the round (trial: a page ended its one repair at the
                    # same standing; all three orderings then named its unbroken dark slabs and its shallow product views, and
                    # nobody was asked to fix them. One more repair on those notes took it from 2nd to 1st of three beside two
                    # real sites in both orders, and won a blind before/after on every count, 4 of 4; the same brief's other
                    # look went from 2nd twice to 1st and 2nd and won its before/after 4 of 4). Its own notes go to the person
                    # with the result: a second round that did not lift the look earns no third.
                    closed.add(c["stem"])
                    closing.append(c)
                else:
                    note("rank_behind", round=rnd, look=c["stem"], standing=c["standing"])
        if again:
            note("refine_again", round=rnd, looks=[(c["stem"], prior[c["stem"]].get("standing"), c["standing"]) for c in again])
        if closing:
            note("refine_closing", round=rnd, looks=[(c["stem"], c["standing"]) for c in closing])
        return again + closing

    rnd, again = 1, repair(1)
    while again:  # bound: each further round needs a clear measured rise in standing (at least RANK_STEP of a share that ends at 1) or is a look's one closing repair, or the run's cost cap ends it
        rnd += 1
        again = repair(rnd, again)
    # 가장 좋았던 판으로 되돌린다 — 마지막 판이 더 나빴으면
    for c in chosen:
        if back_to_best(c):
            note("keep_best", look=c["stem"], round=c["round_now"], overall=c["overall"])

    # 계획의 시안 자리(.beom/looks)로 — 시스템 파일과 함께
    looks_dir = root / ".beom" / "looks"
    looks_dir.mkdir(parents=True, exist_ok=True)
    if (work / designparts.PARTS_DIR).is_dir():  # 시스템 파일이 불러오는 부품 파일(스타일 팩·스크립트·라이선스) — 시안이 같은 상대 경로로 읽는다
        shutil.copytree(work / designparts.PARTS_DIR, looks_dir / designparts.PARTS_DIR, dirs_exist_ok=True)
    images = {c["stem"]: _place_images(work, looks_dir, c["stem"]) for c in chosen}
    out = []
    def ready(c: dict) -> bool:
        return done(c)

    for c in sorted(chosen, key=lambda c: (ready(c), not designreview.blockers(c), designreview.standing_key(c)), reverse=True):  # 첫 것이 추천 — 점검까지 깨끗한 시안 먼저
        for name in (f"{c['stem']}.html", f"{c['stem']}-system.css"):
            if (work / name).is_file():
                shutil.copyfile(work / name, looks_dir / name)
        if (work / f"{c['stem']}.html").is_file():
            previous_css = looks_dir / f"{c['stem']}-system.css"
            if not (work / previous_css.name).is_file() and previous_css.is_file():
                hist.mkdir(exist_ok=True)
                previous_css.replace(hist / f"prior-{previous_css.name}")
            out.append({"file": f".beom/looks/{c['stem']}.html", "system": f".beom/looks/{c['stem']}-system.css"
                        if (looks_dir / f"{c['stem']}-system.css").is_file() else None,
                        "ready": ready(c), "blockers": list(dict.fromkeys(([c["evidence_gap"]] if c.get("evidence_gap") else []) + _blocking(c.get("lint")) + designreview.blockers(c))),
                         "name": c["name"], "overall": c["overall"], "bar": c.get("bar") or 0, "verdict": c["verdict"], "fixes": c["fixes"],
                        "scores": c.get("scores") or {},
                        **({"standing": c["standing"], "bench_n": c.get("bench_n")} if c.get("standing") is not None else {}),
                        **({"lacks": c["rank_lacks"]} if c.get("rank_lacks") else {}),
                        **({"lint": c["lint"]} if c.get("lint") else {}),
                        **({"images": images[c["stem"]]} if images.get(c["stem"]) else {}),
                        **({"parts": f".beom/looks/{designparts.PARTS_DIR}/"} if _imports_parts(looks_dir / f"{c['stem']}-system.css") else {})})
    scores_by = {f"bench-{i + 1}": x for i, x in enumerate(bench)}
    bench_out = [{**scores_by.get(s["label"], {}), "overall": s["overall"]} for s in bench_scores if s["label"] in scores_by] or bench
    return {"ok": bool(out), "looks": out, "bench": bench_out, "cost_usd": round(cost, 4), "steps": steps,
            **({"request_notes": request_notes} if request_notes else {}),
            **({} if out else {"error": "만든 시안이 없다"})}
