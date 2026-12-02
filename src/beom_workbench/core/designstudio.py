"""디자인 스튜디오 — 새 화면의 디자인을 전담 디자이너(새 맥락의 에이전트)들과 독립 리뷰어가 디자인 팀처럼 만든다.

한 에이전트가 요구사항·합격 기준·조사·질문·시안·계획을 한 라운드에 다 하면서 시안을 곁다리로 그리면 시안이 '일반 개발자가 만든 화면'에
머물렀다. 브랜드를 먼저 세우니 제품마다 얼굴이 생겼지만, 구조는 디자이너의 기본값(관리 화면 틀)에 맡겨져 브랜드가 껍데기로 남았다
(맥락 없는 비평: '정보 구조는 템플릿, 개념은 위젯 하나나 장식에만 산다 — 데이터 순서로 짠 화면, 같은 정보를 여러 번, 상태 설계 없음').
디자인 팀이 일하는 순서를 툴킷이 진행한다:

1) 동시에 — (가) 구조: 디자이너 한 명이 핵심 과업·정보의 우선순위를 정하고 구조가 서로 다른 흑백 초안 여럿을 만든다.
            (나) 브랜드: 디자이너 한 명이 겹치지 않는 출발점을 정하고, 디자이너 넷이 하나씩 맡아 동시에 브랜드 보드를 만든다.
            (다) 견줄 화면: 리서처가 같은 과업을 실제로 잘 푸는 제품의 실제 사용 화면을 찾아 찍고 그 구성을 적는다.
2) 동시에 — 독립 리뷰어(core/designreview)가 구조 초안을 기준별로(과업·초점·절제·상태), 브랜드 보드를 아트 디렉터처럼 평가한다.
   구조와 화면은 견줄 화면과 같은 잣대로 함께 매겨 그 가운데 점수를 넘어야 통과다 — 말로 된 기준점('7 = 숙련 디자이너')만으로는
   리뷰어가 후했고 사람 눈에는 여전히 개발자가 만든 화면이었다. 디자이너가 일하는 방식처럼 실제 제품 옆에 놓고 견준다.
3) 화면 — 디자이너 둘이 고른 구조 위에 고른 브랜드를 하나씩 맡아 동시에 디자인 시스템(*-system.css)과 핵심 화면을 만든다.
4) 다듬기 — 기준(총점과 구조 기준 모두)을 넘으면 멈춘다. 못 넘은 시안만 동시에 고치고 다시 리뷰한다 (정해진 횟수 안에서 — 넘지 못하면
   점수 그대로 사용자에게 보인다).

지시에는 예시를 두지 않는다 — 분야·색·배치를 예로 들면 결과가 그쪽으로 쏠렸다 (실험: 출발점 예로 든 '인쇄물'에서 두 제품 모두 미색 종이
바탕이 나왔다). 무엇이 흔한 기본값인지는 툴킷이 잰 사실(외부 검출기·가짓수)로 리뷰어에게 준다.
방향의 다양함은 모델에게 맡기지 않는다 — '서로 다르게'라고만 하면 같은 요청에 같은 출발점이 되풀이되었고(실험: 다섯 분야를 세 번씩 —
같은 분야에서 넷 중 둘셋이 겹쳤다), 출발점을 '사물·장면'에서 찾으라 하니 분야가 달라도 옛 기록물(장부·전표·일지·전광판)에 빗댄 방향만
나왔다. 디자인 공간의 축(밝기·온도·세기·형태·밀도·태도·빗댐)에서 방향마다의 자리를 툴킷이 실행마다 무작위로 뽑아 주고(_positions),
디자이너는 그 자리에서 이 제품에 맞는 방향을 찾는다.
디자이너는 대상 폴더의 .beom/design 에서만 파일을 쓰고, 툴킷의 화면 찍기·디자인 지침·참고 화면 도구와 웹 검색만 쓴다 (제품 코드는 건드리지 않는다).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

EXPLORE = 4        # 브랜드 방향 수
KEEP = 2           # 화면까지 만들 방향 수 (계획 카드의 선택지)
STRUCTURES = 3     # 구조 초안 수
BENCH = 5          # 견줄 실제 제품 화면 후보 수 — 잣대로 쓸 수 없다고 판정된 것은 빠진다 (많아야 6)
REFINE_ROUNDS = 2  # 화면을 만든 뒤 고치는 최대 횟수
TIMEOUT = 1800     # 디자이너 한 명이 한 가지 일을 하는 시간

TOOLS = ["Read", "Glob", "Grep", "Write", "Edit", "MultiEdit", "WebSearch",
         "mcp__beom-workbench__wb_screen_shot", "mcp__beom-workbench__wb_design_skill", "mcp__beom-workbench__wb_design_refs",
         "mcp__beom-workbench__wb_design_tokens"]
PLAN_TOOLS = ["Read", "Glob", "WebSearch", "mcp__beom-workbench__wb_design_skill"]
BENCH_TOOLS = ["Read", "Glob", "WebSearch", "WebFetch", "mcp__beom-workbench__wb_design_refs"]

# 일하는 방법 — 실험: 다듬기 한 번에 55차례가 들었는데 그 가운데 17차례가 한 줄씩 한 고침, 20여 차례가 찍기와 그림 열기를 따로 한 것이었다.
# 차례마다 맥락 전체를 다시 읽으므로 차례 수가 곧 시간과 비용이다
ROLE = ("너는 브랜드·제품 디자인 스튜디오의 시니어 디자이너다. 결과는 디자인을 보여 주는 파일이다 (제품 코드가 아니다 — 지금 폴더 안에만 쓴다).\n"
        "일하는 방법: 차례마다 지금까지의 내용을 모두 다시 읽으므로 차례 수가 곧 시간이다 — 한 파일의 고침은 모아서 한 번의 호출로 하고 "
        "(여러 군데면 한 번에 묶거나 파일을 다시 쓴다), 서로 기다릴 필요가 없는 호출(여러 그림 열기·여러 파일 읽기)은 한 차례에 함께 부른다.")

# 브랜드 방향이 놓이는 디자인 공간의 축 — 분야와 상관없는 모습의 성질. 값은 툴킷이 실행마다 뽑는다 (_positions)
AXES = [("바탕", "밝다", "어둡다"), ("색 온도", "따뜻하다", "차갑다"), ("색의 세기", "절제한다 — 무채색에 가깝다", "선명하다"),
        ("형태", "곧고 각지다", "둥글고 부드럽다"), ("밀도", "촘촘하다", "넉넉하다"), ("태도", "차분하고 진지하다", "활기차고 가볍다"),
        ("빗댐", "없다 — 글꼴·색·여백의 체계만으로 성격을 낸다", "있다 — 하나의 대상·세계에 빗댄다")]
APART = 3  # 두 방향은 적어도 이만큼의 축에서 갈린다
CANDIDATES = 6  # 빗대는 방향은 대상 후보를 이만큼 적고 툴킷이 뽑은 차례의 것을 쓴다


def _positions(n: int, rng=None) -> list[dict]:
    """방향 n개의 자리 — 축마다 두 값을 방향들에 고르게 나눠 무작위로 섞는다 (한 실행 안에서 방향끼리 겹치지 않고, 실행마다 조합이 달라진다).
    어느 두 방향도 APART 개 이상의 축에서 갈릴 때까지 다시 뽑는다."""
    import random
    rng = rng or random.Random()
    best = None
    for _ in range(200):
        cols = []
        for _axis in AXES:
            col = [i % 2 for i in range(n)]
            rng.shuffle(col)
            cols.append(col)
        rows = [tuple(c[i] for c in cols) for i in range(n)]
        near = min((sum(a != b for a, b in zip(rows[i], rows[j])) for i in range(n) for j in range(i + 1, n)), default=len(AXES))
        if best is None or near > best[0]:
            best = (near, rows)
        if near >= APART:
            break
    out = [{name: (lo, hi)[v] for (name, lo, hi), v in zip(AXES, row)} for row in best[1]]
    # 빗대는 대상도 모델에게 맡기면 늘 먼저 떠오르는 것이 나왔다 (실험: 자리를 뽑아 준 뒤에도 분야가 다른 세 제품에서 전광판이 다섯 번).
    # 후보를 떠오르는 차례대로 적게 하고 몇 번째를 쓸지는 툴킷이 뽑는다
    for p in out:
        if p["빗댐"] == AXES[-1][2]:
            p["빗댐"] += f" (떠오르는 대상 후보 {CANDIDATES}개를 차례대로 적고 그 가운데 {rng.randint(1, CANDIDATES)}번째를 쓴다 — 번호는 툴킷이 뽑았다)"
    return out


WARM_HUE, COOL_HUE = 70, 250  # 무채색에 섞는 기운의 OKLCH 색상 — 따뜻한 쪽(주황·노랑)과 차가운 쪽(파랑)


def _token_args(p: dict | None) -> dict:
    """방향의 자리 → 디자인 시스템 인자 — 바탕·세기·온도·형태·밀도·태도가 토큰 값이 된다 (자리가 화면까지 이어지는 길: 디자이너가
    값을 마음대로 바꿔 흔한 쪽으로 돌아가지 못하게 툴킷이 정한다). 강조색의 색상만 디자이너의 몫이다."""
    p = p or {}

    def is_(axis: str, value: str) -> bool:
        return str(p.get(axis) or "").startswith(value)
    return {"dark": not is_("바탕", AXES[0][1]), "chroma": "low" if is_("색의 세기", "절제한다") else "high",
            "neutral_hue": WARM_HUE if is_("색 온도", AXES[1][1]) else COOL_HUE, "tint": "low",
            "radius": "sharp" if is_("형태", "곧고") else "soft", "density": "compact" if is_("밀도", "촘촘") else "comfortable",
            "elevation": "border" if is_("태도", "차분하고") else "shadow"}


def _token_call(p: dict | None, write_to: str) -> str:
    a = _token_args(p)
    return "mcp__beom-workbench__wb_design_tokens(accent_hue=<정한 색상>, " + ", ".join(
        f"{k}={json.dumps(v)}" for k, v in a.items()) + f', write_to="{write_to}")'


def _position_text(p: dict | None) -> str:
    """화면 디자이너·리뷰어에게 주는 자리 — 후보 번호 같은 출발점 단계의 지시는 뺀다."""
    return " · ".join(f"{k} — {str(v).split(' (')[0]}" for k, v in (p or {}).items())


LIGHT, DARK = 60, 40  # 바탕의 밝기(L* 평균) — 지각 밝기의 한가운데(50) ±10 밖이면 그 쪽이라고 본다. 사이는 판정하지 않는다


def _off_position(p: dict | None, v: dict | None) -> list[str]:
    """방향의 자리와 화면에서 잰 바탕의 밝기가 어긋난 곳 — 온도·세기·형태·밀도는 디자인 시스템 인자로 이어져(_token_args) 만들 때 정해지므로
    잰 값으로 판정하지 않는다 (밝기만 디자이너가 파일 끝에서 손으로 뒤집을 수 있다).
    실험: 어둡고 차가운 자리로 만든 브랜드 보드가 화면에서 미색 바탕으로 바뀌어, 서로 다른 자리의 두 시안이 같은 얼굴이 되었다."""
    if not p or not v or v.get("bg_light") is None:
        return []
    out = []
    light = v["bg_light"]
    want_light = str(p.get("바탕") or "").startswith(AXES[0][1])
    if (want_light and light <= DARK) or (not want_light and light >= LIGHT):
        out.append(f"바탕 — 자리는 '{AXES[0][1] if want_light else AXES[0][2]}'인데 잰 밝기가 {light}% 다")
    return ["방향의 자리와 다르다 — " + x for x in out]


def _position_lines(positions: list[dict]) -> str:
    return "\n".join(f"- 방향 {i + 1}: " + " · ".join(f"{k} — {v}" for k, v in p.items()) for i, p in enumerate(positions))


START_PROMPT = ROLE + """
이 제품의 브랜드 방향 {n}개를 정한다 — 그리지 않는다 (다른 디자이너들이 하나씩 맡아 브랜드 보드를 만든다).

<brief>
{brief}
</brief>

<references>
만든 사람이 찍어 둔 같은 분야 서비스 화면 (Read 로 그림을 열어 볼 수 있다):
{refs}
</references>

<positions>
방향마다 디자인 공간의 자리가 정해져 있다 — 툴킷이 이번 실행에서 무작위로 뽑았다 (고르게 맡기면 같은 요청에 늘 같은 방향이 나온다):
{positions}
</positions>

1. 디자인 지침이 있으면 mcp__beom-workbench__wb_design_skill() 로 목록, wb_design_skill(name) 으로 본문을 받아 방법·원칙·점검 목록을 쓴다 — 분야별로 정해 둔 스타일·색 조합 추천은 출발점으로 삼지 않는다 (같은 분야면 늘 같은 답이 나온다).
2. 방향마다 주어진 자리에서, 이 제품을 쓰는 사람과 쓰는 상황(누가 언제 어떤 마음으로 쓰는가)에 맞는 성격을 찾는다. 자리의 값은 모두
   지킨다 — 자리가 이 분야에 낯설수록 이 제품만의 얼굴이 된다. 이 분야 앱들이 공통으로 쓰는 색·배치는 출발점이 아니다.
3. 방향끼리 겹치지 않는다 — 자리가 다르니 색·글꼴·그림도 달라야 한다. 빗댐이 '있다'인 방향끼리도 빗대는 대상의 종류가 서로 달라야 한다.
마지막에 JSON 하나로만 (자리의 순서대로):
{{"directions": [{{"name": "방향 이름", "story": "이 자리에서 이 제품이 어떤 성격이 되는가 — 한두 줄",
"colors": "강조색의 색상과 세기, 무채색에 섞을 기운 — 왜 이 제품에 맞는가 (색 값은 정하지 않는다 — 브랜드 보드에서 툴킷이 계산한다)",
"type": "글꼴 성격", "candidates": ["빗댐이 있는 방향만 — 떠오른 차례대로 적은 대상 후보"],
"imagery": "그림·무늬·아이콘을 어떻게 쓰는가 (빗댐이 있으면 뽑힌 차례의 대상에 왜·어떻게)"}}]}}
"""

BOARD_PROMPT = ROLE + """
아래 방향 하나로 이 제품의 브랜드 보드 한 장을 만든다 — 파일 {file}. 방향의 자리(position)는 지킨다.

<brief>
{brief}
</brief>

<direction>
{direction}
</direction>

1. 디자인 지침이 있으면 mcp__beom-workbench__wb_design_skill() 로 목록, wb_design_skill(name) 으로 본문을 받아 방법·원칙·점검 목록을 쓴다 — 분야별로 정해 둔 스타일·색 조합 추천은 출발점으로 삼지 않는다 (같은 분야면 늘 같은 답이 나온다).
2. 실제 모습을 확인해야 할 것이 있으면 WebSearch 로 찾아 mcp__beom-workbench__wb_design_refs(urls=[...]) 로 찍어 본다 (실제 사진·화면이 있는 페이지).
3. 디자인 시스템 — 색과 부품을 손으로 만들지 않는다. 방향의 자리가 정한 값은 툴킷이 이미 인자로 바꿔 두었다. 강조색의 색상(0~360)만
   이 방향의 성격에서 정해 이대로 부른다 (색상을 바꿔 몇 번 받아 견줘 고른다):
   {tokens}
   파일 {sysfile} 이 만들어진다 — Read 로 열어 클래스·변수 이름을 보고, 보드 HTML 은 <link rel="stylesheet" href="{sysfile}"> 로 쓴다.
   사물의 색을 그대로 옮기지 않는다 — 성격은 색상의 선택과 글꼴·그림에 담는다. 그림에만 쓸 색이 더 필요하면 받은 색과 어울리는 범위에서 정하고 까닭을 적는다.
4. 브랜드 보드: 이름과 로고(인라인 SVG 워드마크·심볼), 받은 역할별 색의 견본(역할 이름과 함께)과 그 색상을 고른 까닭, 제목·본문 글꼴 짝(한글 웹 글꼴 CDN —
   시스템 파일의 --font-display·--font-ui 를 이 파일 끝에서 바꾼다)과 크기 단계 견본, 그림·아이콘 견본(인라인 SVG 한 벌), 이 브랜드로 만든
   UI 조각 — 부품 세트의 클래스로 만든 단추·입력칸·목록 한 줄·배지, 빈 상태, 그리고 이 제품의 핵심 정보를 이 브랜드는 어떻게 보여 주는가.
   첫 줄 <!-- 방향 이름: 한 줄 생각 --> 주석.
5. mcp__beom-workbench__wb_screen_shot(files=[".beom/design/{file}"]) 로 찍어 직접 보고 다듬는다.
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

1. 정한다: 이 화면에서 사용자가 하러 오는 일(핵심 과업) 하나, 보조 과업 둘셋, 화면에 놓을 정보의 우선순위. 기능 목록이나 데이터의
   필드 순서가 아니라 사용자가 하는 일에서 시작한다. 정보 하나는 한 번, 한 방식으로만 보인다. 자주 하는 일일수록 동작이 적어야 한다 —
   단계 하나하나가 정말 필요한지 따진다.
2. 구조가 서로 다른 초안 {n}개 — struct-1.html … struct-{n}.html. '서로 다르다'는 핵심 과업을 푸는 방식(무엇을 어디에 어떤 순서로
   놓고 어떻게 다음 행동으로 가는가)이 다르다는 뜻이다 — 같은 배치의 변형이 아니다. 실제에 가까운 문구·숫자로 채운다 (brief 의 것).
   내용에 딸린 그림(사용자 데이터의 사진·이미지)이 있는 제품이면 그 자리와 크기도 구조의 일부로 정한다 (회색 상자로).
   흑백·회색과 시스템 글꼴만, 장식·아이콘 없이 상자와 글자로 — 구조만 보이게.
3. 상태와 극단값을 따져 본다 — 0개·1개·많음·긴 글·서로 맞지 않는 상태에서 각 초안이 어떻게 되는지.
4. mcp__beom-workbench__wb_screen_shot(files=[초안 파일들], both=true) 한 번으로 모든 초안의 PC·휴대폰을 찍어 직접 보고 다듬는다.
마지막에 JSON 하나로만:
{{"task": "핵심 과업", "secondary": ["보조 과업"], "priority": ["정보 우선순위 — 위가 먼저"],
"structures": [{{"file": "struct-1.html", "idea": "이 구조가 과업을 푸는 방식 한두 줄", "states": "상태·극단값에서 어떻게 되는지"}}]}}
"""

BENCH_PROMPT = """너는 제품 디자인 팀의 디자인 리서처다. 디자이너들이 만든 시안을 실제 제품 화면 옆에 놓고 견줄 수 있게, 견줄 화면을
찾아 찍는다 (파일은 만들지 않는다).

<brief>
{brief}
</brief>

1. 이 제품의 핵심 과업을 한 줄로 정한다 — 사용자가 이 화면에 와서 가장 자주 하는 일.
2. 견줄 제품을 두 종류로 찾는다 (WebSearch) — 서로 다른 제품 {n}개, 두 종류 모두 있어야 한다:
   (가) 같은 과업을 실제로 푸는 제품 (role "task") — 사용자 평이 좋은 것. 같은 분야에 한정하지 않는다.
   (나) 과업은 달라도 위계·글자·여백·색의 마감으로 인정받은 제품 (role "craft") — 디자이너들이 본보기로 꼽는 실제 서비스.
3. 제품마다 실제 사용 화면 — 과업을 하는 화면에 실제 데이터가 든 것 — 이 보이는 주소를 mcp__beom-workbench__wb_design_refs(urls=[...]) 로 찍는다.
   제품 소개 페이지의 큰 광고 그림·문구, 로그인·가입 화면, 배경 그림 위에 앱 창을 얹은 홍보용 연출은 견줄 화면이 아니다.
4. 찍힌 그림을 Read 로 열어 확인한다 — 실제 제품 화면이 알아볼 만큼 크게, 잘리지 않고 보이지 않으면 버리고 다른 것을 찾는다. 해상도가 낮거나 일부만
   잘린 그림도 버린다 (이런 그림이 잣대가 되면 시안이 실제보다 높아 보인다).
5. 남긴 화면마다 이 제품이 어떻게 구성했는지 적는다 — 무엇을 어디에 얼마나 크게 두었나, 정보의 밀도, 부품과 상태 표현, 마감에서 잘한 점.
   화면에서 본 것만 쓴다.
마지막에 JSON 하나로만:
{{"task": "핵심 과업", "bench": [{{"product": "제품 이름", "role": "task 또는 craft", "url": "찍은 주소", "shot": "wb_design_refs 가 돌려준 그림 경로",
"composition": "구성", "why": "평이 좋다는 근거"}}]}}
"""

BENCH_BLOCK = """<benchmarks>
견줄 화면 — 같은 과업을 푸는 실제 제품의 화면이다 (Read 로 연다). 리뷰는 시안을 이 화면들 옆에 놓고 같은 잣대로 매겨, 이들의 가운데
점수를 넘어야 통과다. 구성·정보 밀도·마감의 수준을 보고 모습은 옮기지 않는다 (모습은 브랜드에서 나온다):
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
{bench}
1. 디자인 시스템 {stem}-system.css — 툴킷이 이미 만들어 두었다 (브랜드 보드의 시스템 파일과 같다: 색 역할·글자·간격·모서리·그림자 단계와
   부품 세트). Read 로 열어 클래스와 변수 이름을 보고, 그 위에 쓴다. 부품(.btn .input .select .badge .tabs .seg .panel .row .table .progress ...)을
   다시 정의하지 않는다 — 변형은 변수 값을 바꾸거나 파일 끝에 더한다. 브랜드의 글꼴은 --font-display·--font-ui 를 파일 끝에서 바꾼다.
   넓은 면은 바탕·면 역할이 맡고 강조색은 가장 중요한 행동과 지금 상태에만 쓴다 — 색은 내용(사진·그림)과 강조가 낸다
   (툴킷이 바탕에 든 색의 세기를 실제 제품과 같은 방법으로 잰다). 파일이 없으면 이 방향의 자리가 정한 값으로 만든다:
   {tokens}
2. 핵심 화면 {stem}.html — 이 파일이 곧 제품의 첫 화면이다 (구현이 이 파일을 옮긴다 — 화면을 소개하는 글·범례·가짜 창 틀로 감싼 발표용
   페이지가 아니다). <link rel="stylesheet" href="{stem}-system.css"> 만 써서 (값을 흩뿌리지 않는다). 구조 초안의 과업·우선순위를
   지키고 구조 리뷰가 고칠 것이라 한 것을 푼다. 브랜드의 개념은 핵심 정보를 보여 주는 방식에서 산다 — 겉에 바르는 장식이 아니다.
   요소마다 무엇을 알려 주는지 답할 수 있어야 남긴다. 색 하나에는 의미 하나. 글자 크기·선·모서리·그림자는 정해 둔 단계만 쓴다 (툴킷이 가짓수를 잰다).
   구획은 여백과 바탕의 톤으로 먼저 나누고 선은 그것으로 안 될 때만 — 툴킷이 테두리 두른 상자 수를 실제 제품과 같은 방법으로 잰다.
   상태마다 보일 것과 안 보일 것을 정한다.
   실제 내용으로 디자인한다 — 실제 문구·숫자, 그리고 이 제품이 실제로 보여 줄 내용에 딸린 그림(사용자 데이터의 사진·이미지)은 실제 제품이
   그것을 얻는 곳(사용자가 넣는 것·공개 자료)에서 온 실제 그림으로 넣고, 그 그림이 없을 때의 모습도 정한다. 내용이 빠져 글자와 선만 남은
   화면은 실제 제품 옆에서 버티지 못한다 (툴킷이 그림이 차지한 면적을 잰다). 장식·아이콘은 인라인 SVG 한 벌.
3. mcp__beom-workbench__wb_screen_shot(files=[".beom/design/{stem}.html"], both=true, measure=true) 한 번으로 PC·휴대폰을 찍고 툴킷이
   잰 것(measured — 리뷰어가 보는 것과 같은 사실)을 받는다. 그림을 직접 보고 다듬는다 — 견줄 화면이 있으면 그것과 나란히 보고 마감이
   모자란 곳을 찾고, 잰 것에 걸린 것은 리뷰 전에 고친다.
마지막에 JSON 하나로만: {{"file": "{stem}.html", "system": "{stem}-system.css", "name": "{name}"}}
"""

REFINE_PROMPT = ROLE + """
아트 디렉터의 의견대로 화면을 다듬는다 — {stem}.html 과 {stem}-system.css (값은 시스템 파일에서 고친다).

<brief>
{brief}
</brief>

<review>
지금 {score}점{bar} — {verdict}
기준 아래인 구조 항목: {weak}
고칠 것: {fixes}
툴킷이 이 시안에서 잰 것: {measured}
이 방향의 자리: {position} — 고치는 동안에도 지킨다.
</review>
{bench}
고칠 것을 모두 반영하고, mcp__beom-workbench__wb_screen_shot(files=[".beom/design/{stem}.html"], both=true, measure=true) 한 번으로
PC·휴대폰을 찍고 툴킷이 잰 것을 받아, 직접 보고 지적이 실제로 풀렸는지·새 문제가 없는지 확인한다. 고침은 이 시안의 브랜드 개념 안에서 한다 — 지적을 풀려고 개념을 걷어 내 흔한 모습으로 돌아가면 다른 시안과 구분되지 않는다. 마지막에 JSON 하나로만: {{"file": "{stem}.html"}}
"""


def _run_designer(settings, run: dict, cwd: Path, prompt: str, tools: list[str] | None = None) -> dict:
    """디자이너 에이전트를 한 번 돌린다 — {ok, text, cost_usd, error}."""
    from beom_workbench.core import agenthome, agents
    agent_id = run.get("agent") or "claude"
    if agent_id != "claude":
        return {"ok": False, "error": f"'{agent_id}' 에이전트는 디자인 스튜디오를 아직 돌리지 못한다 — 시안을 직접 만든다", "cost_usd": 0}
    agent = agents.get(agent_id)
    env = agent.env(run)
    env.update(agenthome.prepare(settings, "claude", run))
    tmp = Path(tempfile.mkdtemp(prefix="wb-studio-"))
    mcp_file = tmp / "mcp.json"
    mcp_file.write_text(json.dumps({"mcpServers": {agents.MCP_NAME: agents._mcp_server(settings, run)}}, ensure_ascii=False), encoding="utf-8")
    root = Path(run["target_root"]).resolve()
    # 결과만이 아니라 차례마다의 도구 호출을 받는다 (stream-json) — 디자이너가 무엇을 되풀이하느라 오래 걸리는지 기록으로 남긴다
    argv = [*agent.base(), "-p", "표준 입력의 디자인 요청을 따른다.", "--output-format", "stream-json", "--verbose", "--max-turns", "60",
            "--mcp-config", str(mcp_file), "--strict-mcp-config", "--allowedTools", ",".join(tools or TOOLS),
            "--add-dir", str(root / ".beom"), "--no-session-persistence",
            # 셸은 주지 않는다 — 시안은 파일과 툴킷 도구로 만든다 (실험: 디자이너가 셸로 글꼴을 내려받아 조각 내고, 긴 화면을 잘라 찍을
            # 임시 파일을 만들었다 — 긴 화면은 이제 찍기 도구가 잘라 준다. 글꼴은 웹 글꼴 CDN 으로 충분하다)
            "--disallowedTools", "Bash,PowerShell"]
    known = agents._claude_flags(agent.exe)
    if "--permission-mode" in known:
        argv += ["--permission-mode", "acceptEdits"]
    if "--disable-slash-commands" in known:
        argv.append("--disable-slash-commands")
    if run.get("model"):
        argv += ["--model", run["model"]]
    if "--effort" in known:
        argv += ["--effort", run.get("effort") or "high"]
    try:
        cp = subprocess.run(argv, input=prompt, cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"디자이너가 {TIMEOUT}초 안에 끝내지 못함", "cost_usd": 0}
    except OSError as e:
        return {"ok": False, "error": str(e), "cost_usd": 0}
    finally:
        try:
            agenthome.sync_creds(settings, "claude")
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(tmp, ignore_errors=True)
    j, calls = None, []
    for line in (cp.stdout or "").splitlines():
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
    if j is None:
        return {"ok": False, "error": (cp.stderr or cp.stdout or "")[-300:], "cost_usd": 0, "calls": calls}
    return {"ok": not j.get("is_error"), "text": str(j.get("result") or ""), "cost_usd": float(j.get("total_cost_usd") or 0),
            "secs": round(float(j.get("duration_ms") or 0) / 1000), "turns": j.get("num_turns"), "usage": _usage(j), "calls": calls,
            **({"error": f"디자이너가 끝까지 하지 못함 ({j.get('subtype')})"} if j.get("is_error") else {})}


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


def _lint(audit, det: list[dict] | None = None) -> list[str]:
    """툴킷의 시안 점검과 같은 판정 — AI 티와 PC 화면 깨짐 (계획을 받을 때 같은 것을 본다: 스튜디오에서 고치지 않으면 계획이 되돌아오고,
    에이전트가 시안을 고치면 리뷰를 다시 받아야 했다 — 실험)."""
    from beom_workbench.modules.run import DETECTOR_SAME, PAGE_ONLY_TELLS, SIAN_BROKEN, TELLS, _design_findings
    fix, adv = _design_findings(audit) if audit else ([], [])
    tells = [x[5:].strip(" :—") for x in adv if x.startswith("AI 티") and not any(TELLS[k] in x for k in PAGE_ONLY_TELLS)]
    broken = [x for x in fix if any(k in x for k in SIAN_BROKEN)]
    have = {k for k, label in TELLS.items() if any(label in t for t in tells)}
    seen, ext = set(), []
    for f in det or []:  # 외부 검출기 — 우리 점검기가 같은 것을 이미 잡았으면 겹쳐 싣지 않는다
        if f.get("rule") in seen or DETECTOR_SAME.get(f.get("rule")) in have:
            continue
        seen.add(f.get("rule"))
        ext.append(f"{f.get('name')} ({f.get('snippet') or f.get('rule')})"[:160])
    # 앞 둘은 계획을 받을 때 똑같이 걸리는 것(고쳐야 넘어간다), 검출기 사실은 아트 디렉터가 판단할 재료 — 브랜드가 일부러 고른 것일 수 있다
    return ["AI 티 — " + t for t in tells] + ["PC 화면 깨짐 — " + b for b in broken] + [DETECTED + t for t in ext]


DETECTED = "AI 기본값(검출기) — "


def _blocking(lint: list[str] | None) -> list[str]:
    return [x for x in lint or [] if not x.startswith(DETECTED)]


def _detect(settings, files: list[Path]) -> dict[str, list[dict]]:
    """외부 디자인 검출기(툴킷이 설치해 쓰는 오픈소스 규칙 모음)로 시안 파일을 정적으로 — 모델이 기본으로 고르는 모습(팔레트·장식)을
    예시 글이 아니라 잰 사실로 디자이너와 아트 디렉터에게 준다. 쓸 수 없으면 빈 결과 (점검은 화면 점검기로 이어 간다)."""
    import os
    if settings is None or os.environ.get("BEOM_WORKBENCH_DESIGN_DETECTOR") == "0":
        return {}
    from beom_workbench.core import designlint
    out: dict[str, list[dict]] = {}
    for f in files:
        system = f.with_name(f.stem + "-system.css")
        try:
            res = designlint.scan(settings, [str(f)] + ([str(system)] if system.is_file() else []))
        except Exception:  # noqa: BLE001
            continue
        if res.get("ok"):
            out[f.stem] = [x for x in res.get("findings") or [] if x.get("category") == designlint.SLOP]
    return out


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
    chunks = [b for s in sheets for b in re.findall(r"\{([^{}]*)\}", s)] + re.findall(r"\sstyle\s*=\s*\"([^\"]*)\"", text, re.I)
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
    except Exception:  # noqa: BLE001 — 재지 못해도 그림으로는 견준다
        return
    for i, g in zip(idx, got):
        v = ((g or {}).get("audit") or {}).get("variety")
        if v:
            bench[i]["variety"] = v


_HEX = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b")


def _off_palette(system: Path, computed: set[str]) -> list[str]:
    """디자인 시스템 파일에 든 색 가운데 툴킷이 계산해 준 색(wb_design_tokens)이 아닌 것 — 손으로 만든 색. 판정이 아니라 잰 사실."""
    if not computed:
        return []
    try:
        text = re.sub(r"/\*.*?\*/", "", system.read_text(encoding="utf-8", errors="replace"), flags=re.S)
    except OSError:
        return []
    out = []
    for h in _HEX.findall(text):
        h = h.lower()
        if len(h) == 4:
            h = "#" + "".join(ch * 2 for ch in h[1:])
        if h not in computed and h not in ("#ffffff", "#000000") and h not in out:
            out.append(h)
    return out


def _computed_colors(settings, run: dict) -> set[str]:
    """이 실행에서 툴킷이 계산해 준 색 모두."""
    from beom_workbench.core import inbox
    try:
        evs = inbox.events(settings, run["id"])[0]
    except Exception:  # noqa: BLE001
        return set()
    return {str(c).lower() for e in evs if e.get("kind") == "design_tokens" for c in e.get("colors") or []}


def _shoot(root: Path, files: list[Path], prefix: str, settings=None, screen: bool = True) -> list[dict]:
    """리뷰어가 볼 그림 — PC·휴대폰."""
    from beom_workbench.core import screens
    out_dir = root / ".beom" / "design" / "shots"
    out_dir.mkdir(parents=True, exist_ok=True)
    with screens.serve_folder(root) as srv:
        pages = []
        for f in files:
            for mobile in (False, True):
                spec = {"file": f.relative_to(root).as_posix(), "mobile": mobile, "wait_ms": 800, **({"audit": True} if screen and not mobile else {})}
                pg = screens.page_spec(spec, None, root, str(out_dir / f"{prefix}-{f.stem}{'-m' if mobile else ''}.png"), file_base=srv.base)
                pg["full_page"] = False
                pages.append(pg)
        got = screens.capture(pages)
    det = _detect(settings, files)
    items = [{"label": f.stem, "pc": (out_dir / f"{prefix}-{f.stem}.png").relative_to(root).as_posix(),
              "mobile": (out_dir / f"{prefix}-{f.stem}-m.png").relative_to(root).as_posix(),
              "lint": _lint((got[2 * i] or {}).get("audit"), det.get(f.stem)),
              "variety": ((got[2 * i] or {}).get("audit") or {}).get("variety") if screen else None,
              "off_system": _off_system(f) if screen else []} for i, f in enumerate(files)]
    missing = [it["pc"] for it in items if not (root / it["pc"]).is_file()]
    if missing:  # 그림 없이 리뷰를 돌리면 리뷰어가 보지도 않고 점수를 낸다 — 조용히 넘기지 않는다
        raise RuntimeError("리뷰할 시안 그림을 찍지 못함: " + ", ".join(missing[:4]))
    return items


def run_studio(settings, run: dict, brief: str, refs: list[dict], log=None) -> dict:
    """(구조 초안 ‖ 출발점 → 브랜드 ‖ 견줄 화면) → (구조 리뷰 ‖ 디렉션) → 화면(동시에) → 다듬기(필요한 것만, 동시에).
    결과: {ok, looks: [{file, system, name, overall, bar, scores, verdict, fixes}], bench: [...], cost_usd, steps}."""
    from beom_workbench.core import designreview
    root = Path(run["target_root"]).resolve()
    work = root / ".beom" / "design"
    if work.is_dir():  # 스튜디오마다 새로 — 지난 작업 시안이 섞이면 엉뚱한 파일에서 시작한다
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    ref_lines = "\n".join(f"- {r['url']}: {(root / r['shot']).as_posix()}" for r in refs) or "- (없음)"
    cost, steps = 0.0, []

    def note(step: str, **data):
        steps.append({"step": step, **data})
        if log:
            log(step, **data)

    def fail(error: str) -> dict:
        return {"ok": False, "error": error, "cost_usd": round(cost, 4), "steps": steps}

    # 1) 동시에 — (가) 구조 초안, (나) 출발점 → 브랜드 보드
    def structure() -> dict:
        res = _run_designer(settings, run, work, STRUCTURE_PROMPT.format(brief=brief, refs=ref_lines, n=STRUCTURES))
        info = _last_json(res.get("text") or "", "structures")
        meta = next((j for j in _objects_of(res.get("text") or "") if isinstance(j, dict) and "structures" in j), {})
        items = [x for x in (info or []) if isinstance(x, dict) and (work / str(x.get("file") or "")).is_file()]
        if not items:  # JSON 을 못 냈어도 만든 파일은 쓴다
            items = [{"file": f.name} for f in sorted(work.glob("struct-*.html"))]
        return {**res, "meta": meta, "items": items[:STRUCTURES]}

    def brands() -> dict:
        positions = _positions(EXPLORE)
        res = _run_designer(settings, run, work, START_PROMPT.format(brief=brief, refs=ref_lines, n=EXPLORE,
                                                                     positions=_position_lines(positions)), PLAN_TOOLS)
        dirs = [d for d in (_last_json(res.get("text") or "", "directions") or []) if isinstance(d, dict)][:EXPLORE]
        if not dirs:
            return {"error": res.get("error") or "디자이너가 방향을 정하지 못함", "cost_usd": res.get("cost_usd", 0), "start": res}
        for d, p in zip(dirs, positions):  # 자리는 툴킷이 뽑은 것을 그대로 붙인다 (디자이너가 바꿔 적어도)
            d["position"] = p
        note("start", directions=[d.get("name") for d in dirs], positions=[" · ".join(p.values()) for p in positions], took=_took([res]))

        def board(i: int, d: dict):
            sysfile = f"brand-{i + 1}-system.css"
            return lambda: _run_designer(settings, run, work, BOARD_PROMPT.format(
                brief=brief, file=f"brand-{i + 1}.html", direction=json.dumps(d, ensure_ascii=False, indent=1),
                tokens=_token_call(d.get("position"), sysfile), sysfile=sysfile))
        outs = _parallel([board(i, d) for i, d in enumerate(dirs)])
        return {"dirs": dirs, "outs": outs, "cost_usd": res.get("cost_usd", 0) + sum(o.get("cost_usd", 0) for o in outs)}

    def benchmarks() -> dict:
        res = _run_designer(settings, run, work, BENCH_PROMPT.format(brief=brief, n=BENCH), BENCH_TOOLS)
        got = []
        for b in _last_json(res.get("text") or "", "bench") or []:
            if not isinstance(b, dict) or not b.get("shot"):
                continue
            p = Path(str(b["shot"]))
            p = p if p.is_absolute() else root / p
            try:
                rel = p.resolve().relative_to(root).as_posix()
            except (ValueError, OSError):
                continue
            if p.is_file() and rel not in {g["shot"] for g in got}:  # 툴킷이 실제로 찍은 그림만
                got.append({"product": str(b.get("product") or "")[:60], "role": b.get("role") if b.get("role") in ("task", "craft") else "",
                            "url": str(b.get("url") or ""), "shot": rel,
                            "composition": " ".join(str(b.get("composition") or "").split())[:400], "why": str(b.get("why") or "")[:200]})
        _measure_bench(work, got[:6])
        return {**res, "bench": got[:6]}

    st, br, bn = _parallel([structure, brands, benchmarks])
    cost += st.get("cost_usd", 0) + br.get("cost_usd", 0) + bn.get("cost_usd", 0)
    bench = bn.get("bench") or []
    note("bench", products=[b["product"] for b in bench], shots=[b["shot"] for b in bench], took=_took([bn]), **({"error": bn.get("error")} if not bench else {}))
    def render_bench() -> str:
        lines = "\n".join(f"- {b['product']}" + (f" ({'같은 과업을 푸는 제품' if b.get('role') == 'task' else '마감 본보기'})" if b.get("role") else "")
                          + f": {(root / b['shot']).as_posix()} — {b['composition']}"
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

    # 2) 동시에 — 브랜드 디렉션 리뷰, 구조 리뷰
    sfiles = [work / x["file"] for x in st["items"]]

    def brand_review():
        shots = _shoot(root, files, "brand", settings, screen=False)
        for it in shots:  # 자리는 툴킷이 뽑아 준 조건이다 — 리뷰어가 자리를 탓해 흔한 쪽으로 되돌리지 않게
            p = position_of.get(it["label"])
            if p:
                it["note"] = f"툴킷이 정해 준 이 방향의 자리(주어진 조건 — 자리를 바꾸라는 고침은 쓰지 않는다): {_position_text(p)}"
        return designreview.run(settings, run, brief, shots, refs, kind="brand")

    def structure_review():
        if not sfiles:
            return {"ok": False, "error": "구조 초안이 없다", "cost_usd": 0}
        shots = _shoot(root, sfiles, "struct", None, screen=False)
        by_file = {x["file"]: x for x in st["items"]}
        for it in shots:  # 디자이너가 적은 구조의 생각·상태 처리 — 리뷰어가 그림과 함께 본다
            x = by_file.get(it["label"] + ".html") or {}
            it["note"] = f"디자이너의 설명 — {x.get('idea') or ''} / 상태·극단값: {x.get('states') or ''}" if x.get("idea") or x.get("states") else ""
        return designreview.run(settings, run, brief, shots, [], kind="structure", bench=bench)
    rv, sv = _parallel([brand_review, structure_review])
    cost += rv.get("cost_usd", 0) + sv.get("cost_usd", 0)
    if not rv.get("ok"):
        return fail(rv.get("error") or "디렉션 리뷰 실패")
    stems = [f.stem for f in files]
    graded = [{**x, "label": s} for x in rv["looks"] for s in [_stem_of(x["label"], stems)] if s]
    if not graded:
        return fail("디렉션 리뷰가 어느 브랜드 보드를 평가했는지 알 수 없음: " + ", ".join(x["label"] for x in rv["looks"])[:200])
    ranked = sorted(graded, key=lambda x: x["overall"], reverse=True)[:KEEP]
    note("direct", scores=[(x["label"], x["overall"]) for x in graded], keep=[x["label"] for x in ranked])
    sstems = [f.stem for f in sfiles]
    sgraded = [{**x, "label": s} for x in (sv.get("looks") or []) for s in [_stem_of(x["label"], sstems)] if s] if sv.get("ok") else []
    # 시안마다 다른 구조 — 한 구조에 브랜드만 두 벌 입히면 '서로 다른 방향 둘'이 아니라 '한 방향 두 벌'이었다 (맥락 없는 비평).
    # 기준에 못 미친 구조도 쓰되 그 리뷰의 고칠 것을 화면 디자이너가 함께 받는다
    sranked = sorted(sgraded, key=lambda x: (designreview.passed(x, "structure"), x["overall"]), reverse=True)
    picks = sranked[:KEEP] or ([{"label": sstems[0], "overall": 0, "verdict": "", "fixes": []}] if sstems else [])
    note("structure_review", scores=[(x["label"], x["overall"], designreview.weak(x, "structure")) for x in sgraded], bar=sv.get("bar"),
         bench=[(b["label"], b["overall"]) for b in sv.get("bench") or []],
         **({"error": sv.get("error")} if not sv.get("ok") else {}))
    # 구조 리뷰가 먼저 견줄 화면을 판정했다 — 잣대로 쓸 수 없다고 한 것(마케팅 연출·잘린 캡처)은 빼고 디자이너와 다음 리뷰는 쓸 수 있는 것만 본다
    # (실험: 잘린 저화질 캡처와 홍보 이미지가 잣대에 끼어 기준선이 실제 제품 수준보다 낮았다)
    verdict = {b["label"]: b for b in sv.get("bench") or []}
    keep_idx = [i for i in range(len(bench)) if verdict.get(f"bench-{i + 1}", {}).get("usable", True)]
    if sv.get("ok") and len(keep_idx) >= 2 and len(keep_idx) < len(bench):
        note("bench_vetted", dropped=[(bench[i]["product"], verdict[f"bench-{i + 1}"].get("reason")) for i in range(len(bench)) if i not in keep_idx])
        bench[:] = [bench[i] for i in keep_idx]
        bench_block = render_bench()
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
            tokens=_token_call(c.get("position"), f"{c['stem']}-system.css")))
    outs = _parallel([screen(c, x) for c, x in zip(chosen, ranked)])
    cost += sum(o.get("cost_usd", 0) for o in outs)
    note("screen", structs=[c["struct"] for c in chosen], took=_took(outs))

    def review(rnd: int) -> bool:
        nonlocal cost
        looks = [work / f"{c['stem']}.html" for c in chosen if (work / f"{c['stem']}.html").is_file()]
        if not looks:
            return False
        shots = _shoot(root, looks, f"screen{rnd}", settings)
        pos = {c["stem"]: c.get("position") for c in chosen}
        computed = _computed_colors(settings, run)
        for it in shots:
            hand = _off_palette(work / f"{it['label']}-system.css", computed)
            if hand:
                it["hand_colors"] = hand
        for it in shots:  # 자리에서 벗어난 것은 계획의 점검에는 없지만 여기서는 고쳐야 넘어간다 — 두 시안이 갈리는 까닭이기 때문이다
            it["lint"] = _off_position(pos.get(it["label"]), it.get("variety")) + (it.get("lint") or [])
            if pos.get(it["label"]):
                it["note"] = f"툴킷이 정해 준 이 방향의 자리(주어진 조건 — 자리를 바꾸라는 고침은 쓰지 않는다): {_position_text(pos[it['label']])}"
        # 견줄 화면이 있으면 그것이 잣대다 — 브랜드 분위기를 위해 찍은 참고 그림(사진·장소)은 화면의 완성도를 견줄 대상이 아니다.
        # 견줄 화면의 점수는 첫 리뷰에서 매긴 것을 끝까지 쓴다 (실험: 리뷰마다 다시 매기니 잣대가 6↔7 로 움직였다)
        rv = designreview.run(settings, run, brief, shots, [] if bench else refs, bench=bench, fixed=bench_scores or None)
        cost += rv.get("cost_usd", 0)
        if not rv.get("ok"):
            note("review", round=rnd, error=rv.get("error"))
            return False
        by = {s: x for x in rv["looks"] for s in [_stem_of(x["label"], [c["stem"] for c in chosen])] if s}
        lint = {it["label"]: it.get("lint") or [] for it in shots}
        variety = {it["label"]: it.get("variety") for it in shots}
        for c in chosen:
            if c["stem"] in by:
                c.update(overall=by[c["stem"]]["overall"], fixes=_blocking(lint.get(c["stem"])) + by[c["stem"]]["fixes"],
                         verdict=by[c["stem"]]["verdict"], lint=lint.get(c["stem"], []), scores=by[c["stem"]]["scores"],
                         bar=by[c["stem"]].get("bar") or 0, variety=variety.get(c["stem"]))
                c["round_now"] = rnd
                keep_if_best(c, rnd)
        note("review", round=rnd, scores=[(c["stem"], c["overall"], designreview.weak(c), len(_blocking(c.get("lint")))) for c in chosen],
             bar=rv.get("bar"), bench=[(b["label"], b["overall"]) for b in rv.get("bench") or []])
        if rv.get("bench"):
            bench_scores[:] = rv["bench"]
        return True

    # 다듬기가 시안을 나쁘게 만들기도 한다 (실험: 지적 목록대로 두 번 고치는 동안 브랜드가 씻겨 흔한 업무 앱이 되었는데 점수는 그대로였다).
    # 리뷰마다 판을 보관하고, 끝에는 가장 좋았던 판을 낸다 — 기준 통과 > 총점 > 구조 기준·정체성의 합
    hist = work / "history"
    bench_scores: list[dict] = []

    def rank(c: dict) -> tuple:
        sc = c.get("scores") or {}
        return (designreview.passed(c) and not _blocking(c.get("lint")), c.get("overall") or 0,
                sum(sc.get(k, 0) for k in (*designreview.RUBRICS["screen"]["core"], "identity")))

    def keep_if_best(c: dict, rnd: int) -> None:
        hist.mkdir(exist_ok=True)
        for name in (f"{c['stem']}.html", f"{c['stem']}-system.css"):
            if (work / name).is_file():
                shutil.copyfile(work / name, hist / f"r{rnd}-{name}")
        snap = {k: c.get(k) for k in ("overall", "scores", "verdict", "fixes", "lint", "bar")}
        if c.get("best") is None or rank(c) > rank(c["best"]):
            c["best"] = {**snap, "round": rnd}

    review(0)
    # 5) 다듬기 — 추천 시안이 기준을 넘으면 멈춘다. 못 넘은 시안만 동시에 고친다
    def done(c: dict) -> bool:  # 기준을 넘고 계획에서 걸릴 툴킷 점검(AI 티·깨짐)도 깨끗하다
        return designreview.passed(c) and not _blocking(c.get("lint"))

    # 추천 시안이 통과하면 점수를 더 올리려 다듬지 않는다. 다만 다른 시안에 남은 AI 티·깨짐은 계획을 받을 때 똑같이 걸리므로
    # (에이전트가 고치면 리뷰를 다시 받아야 한다) 그것만 여기서 고친다
    for rnd in range(1, REFINE_ROUNDS + 1):
        passed = any(done(c) for c in chosen)
        todo = [c for c in chosen if (_blocking(c.get("lint")) or (not passed and not done(c))) and (work / f"{c['stem']}.html").is_file()]
        if not todo:
            break

        def refine(c: dict):
            return lambda: _run_designer(settings, run, work, REFINE_PROMPT.format(
                brief=brief, stem=c["stem"], score=c["overall"], verdict=c["verdict"], weak=", ".join(designreview.weak(c)) or "없음",
                fixes=" / ".join(c["fixes"]) or "없음", bench=bench_block, position=_position_text(c.get("position")) or "(없음)",
                measured=designreview.measured(c["variety"]) if c.get("variety") else "(없음)",
                bar=f" (같은 잣대로 매긴 견줄 실제 제품의 가운데 점수 {c['bar']:g} — 이것을 넘어야 한다)" if c.get("bar") else ""))
        before = {c["stem"]: len(_blocking(c.get("lint"))) for c in todo}
        outs = _parallel([refine(c) for c in todo])
        cost += sum(o.get("cost_usd", 0) for o in outs)
        note("refine", round=rnd, looks=[c["stem"] for c in todo], took=_took(outs))
        review(rnd)
        # 지적 목록대로 고쳐도 나아지지 않으면 한 번 더 돌려도 같다 (실험: 실제 제품과 견주자 두 번 다듬는 동안 점수가 그대로였다 —
        # 모자란 것이 마감이 아니라 구성·내용이었다). 나아진 시안(가장 좋은 판이 이번 판이거나 툴킷 점검이 줄었다)이 없으면 멈춘다
        if not any((c.get("best") or {}).get("round") == rnd or len(_blocking(c.get("lint"))) < before[c["stem"]] for c in todo):
            note("refine_stalled", round=rnd)
            break

    # 가장 좋았던 판으로 되돌린다 — 마지막 판이 더 나빴으면
    for c in chosen:
        b = c.get("best")
        if b and b["round"] != c.get("round_now", b["round"]) and rank(b) > rank(c):
            for name in (f"{c['stem']}.html", f"{c['stem']}-system.css"):
                if (hist / f"r{b['round']}-{name}").is_file():
                    shutil.copyfile(hist / f"r{b['round']}-{name}", work / name)
            c.update({k: b.get(k) for k in ("overall", "scores", "verdict", "fixes", "lint", "bar")})
            note("keep_best", look=c["stem"], round=b["round"], overall=b["overall"])

    # 계획의 시안 자리(.beom/looks)로 — 시스템 파일과 함께
    looks_dir = root / ".beom" / "looks"
    looks_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for c in sorted(chosen, key=lambda c: (done(c), c["overall"]), reverse=True):  # 첫 것이 추천 — 점검까지 깨끗한 시안 먼저
        for name in (f"{c['stem']}.html", f"{c['stem']}-system.css"):
            if (work / name).is_file():
                shutil.copyfile(work / name, looks_dir / name)
        if (looks_dir / f"{c['stem']}.html").is_file():
            out.append({"file": f".beom/looks/{c['stem']}.html", "system": f".beom/looks/{c['stem']}-system.css"
                        if (looks_dir / f"{c['stem']}-system.css").is_file() else None,
                        "name": c["name"], "overall": c["overall"], "bar": c.get("bar") or 0, "verdict": c["verdict"], "fixes": c["fixes"],
                        "scores": c.get("scores") or {},
                        **({"lint": c["lint"]} if c.get("lint") else {})})
    scores_by = {f"bench-{i + 1}": x for i, x in enumerate(bench)}
    bench_out = [{**scores_by.get(s["label"], {}), "overall": s["overall"]} for s in bench_scores if s["label"] in scores_by] or bench
    return {"ok": bool(out), "looks": out, "bench": bench_out, "cost_usd": round(cost, 4), "steps": steps,
            **({} if out else {"error": "만든 시안이 없다"})}
