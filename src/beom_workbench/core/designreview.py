"""독립 디자인 리뷰 — 시안 그림과 찍어 본 참고 화면을 이 대화를 모르는 리뷰어가 디자이너의 눈으로 본다.

디자인 점검(wb_design_check)은 대비·크기·겹침처럼 잴 수 있는 결함만 본다. '디자이너가 만든 화면인가'는 재지 못해, 결함은 없지만
일반 개발자가 만든 관리 화면 같은 시안이 그대로 사용자에게 갔다 (실험: 디자인 스킬 여섯 가지를 견준 시안 대부분이 그랬다). 만든
에이전트가 스스로 평가하면 만들 때와 같은 눈으로 본다 — 코드 리뷰(core/review)처럼 처음 보는 리뷰어가 그림만 보고 점수와 고칠 점을 낸다.

리뷰어는 실행의 에이전트 CLI 그대로(같은 로그인·모델), 읽기 전용 — 그림 파일을 열어 볼 뿐 파일을 바꾸지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

PASS = 7   # 숙련 디자이너의 작업 — 구조가 과업을 위해 짜여 있고 상태·마감까지 끝남
FLOOR = 6  # 구조 기준(과업·초점·절제·상태)은 하나라도 이 아래면 통과가 아니다 — 평균이 넘어도 (실험: 개념은 좋지만 관리 화면 틀에
           # 색만 입힌 시안이 평균 7점을 받았고, 맥락 없는 비평가는 같은 시안을 4.5~6점으로 봤다 — 취향 점수가 구조의 결함을 가렸다)

# 리뷰는 세 가지 — 브랜드 보드(방향), 구조 초안(흑백 와이어프레임), 화면. 평가 기준만 적는다 — 예시·고침 예를 적으면 모든 결과가 그쪽으로
# 쏠렸다 (실험: 고침 예로 든 배치가 리뷰마다 되풀이되었다)
RUBRICS = {
    "screen": {
        "what": "제품 화면 시안",
        "axes": {
            "task": "이 화면에서 사용자가 하러 온 일(핵심 과업)이 화면에서 이기는가, 가장 적은 동작으로 끝나는가 — 데이터 모델 순서대로 "
                    "늘어놓은 화면·필드를 채우고 저장하는 양식이 과업을 대신하고 있지 않은가",
            "focus": "초점이 하나인가 — 흐리게 봐도 무엇이 주인공인지 보이는가, 무게(크기·굵기·대비·여백)의 차이가 분명한가",
            "economy": "정보 하나를 한 번, 한 방식으로만 보이는가 — 장식마다 '지우면 무엇을 잃나'에 답할 수 있는가, 장식이 정보를 이기지 않는가",
            "states": "상태와 예외를 설계했나 — 상태마다 보일 것과 안 보일 것, 0개·1개·많음·긴 글, 숫자끼리 맞는가",
            "typography": "제목·본문 글꼴의 성격과 대비, 크기 단계, 한글 조판(줄 간격·자간·낱말 끊김)",
            "spacing": "여백의 리듬(간격 단계), 정렬선, 밀도",
            "color": "색마다 의미가 하나인가, 절제와 대비 — 넓은 면의 색이 내용과 강조를 이기지 않는가, 색들이 한 체계에서 나온 것처럼 "
                     "밝기 단계가 고르고 서로 어울리는가 (사물의 색을 그대로 옮겨 칠한 것이 아닌가)",
            "craft": "아이콘·그림이 한 벌인가, 선·모서리·그림자의 가짓수와 일관성, 마감",
            "identity": "브랜드를 다른 것으로 바꿔도 배치가 그대로 성립하면 개념이 구조에 들어가지 못한 것이다 — 흑백으로 봐도 이 제품인가, "
                        "모델이 기본으로 만드는 모습이 아닌가",
        },
        "core": ("task", "focus", "economy", "states"),
        "anchors": "3 = 도구 기본값 그대로, 5 = 일반 개발자가 기능을 넣은 화면(기본 틀에 색을 입힌 것), 7 = 숙련 디자이너의 작업 — 구조가 "
                   "과업을 위해 짜여 있고 상태·세부 마감까지 끝남, 9 = 수상작 수준",
    },
    "structure": {
        "what": "핵심 화면의 구조 초안(흑백 와이어프레임 — 색·글꼴·장식은 보지 않는다)",
        "axes": {
            "task": "핵심 과업이 화면에서 이기는가 — 사용자가 가장 자주 하는 일이 가장 가깝고 가장 적은 동작으로 끝나는가",
            "focus": "초점이 하나인가, 정보의 우선순위가 배치·크기로 드러나는가",
            "economy": "정보 하나를 한 번만 보이는가, 필요 없는 영역·반복이 없는가",
            "states": "빈 상태·하나·많음·긴 글·모순되는 상태에서도 성립하는가",
            "flow": "다음 행동으로 가는 길이 짧고 분명한가, 화면 크기(PC·휴대폰)가 바뀌어도 우선순위가 지켜지는가",
        },
        "core": ("task", "focus", "economy", "states"),
        "anchors": "3 = 필드를 늘어놓은 기본 틀, 5 = 흔한 관리 화면 구조, 7 = 이 제품의 과업을 위해 짠 구조, 9 = 그 분야의 기준이 될 구조",
    },
    "brand": {
        "what": "브랜드 보드(이름·로고·색·글꼴·모티프·UI 조각)",
        "axes": {
            "identity": "로고와 글을 가려도 이 분야·이 사용자의 것으로 느껴지나, 모델이 기본으로 고르는 모습이 아닌가",
            "concept": "성격이 하나로 이어지나 — 색·글꼴·그림이 같은 생각에서 나왔나, 화면의 핵심 정보를 보여 주는 방식까지 이끌 힘이 있나 "
                       "(무엇에 빗댔는가·빗대지 않았는가는 우열이 아니다 — 체계만으로 낸 성격도 같은 잣대로 본다)",
            "typography": "글꼴 짝의 성격·대비, 한글 조판",
            "color": "색마다 역할이 분명한가, 절제와 대비 — 밝기 단계가 고르고 서로 어울리는가, 화면의 넓은 면에 깔아도 내용을 이기지 않겠는가",
            "craft": "로고·그림·조각의 마감",
        },
        "core": ("identity", "concept"),
        "anchors": "3 = 기본 팔레트·시스템 글꼴, 5 = 어디서나 볼 법한 무난한 브랜드, 7 = 이 제품만의 분명한 성격, 9 = 수상작 수준",
        # 항목에 화면 크기에 따른 배치가 없다 — 휴대폰은 첫 화면만 (긴 보드의 휴대폰 조각은 PC 조각의 서너 배라 그림만 늘린다)
        "whole": ("pc",),
    },
}
WHOLE = ("pc", "mobile")  # 페이지 끝까지 조각으로 보여 줄 너비 — 기준표에 "whole" 이 없으면 둘 다
AXES = tuple(RUBRICS["screen"]["axes"])
AXIS_KO = {"task": "과업", "focus": "초점", "economy": "절제", "states": "상태", "typography": "글꼴", "spacing": "여백·정렬", "color": "색",
           "craft": "마감", "identity": "정체성", "flow": "흐름", "concept": "개념", "hierarchy": "위계"}

# A page that must win over a first-time visitor is not a work screen. Judged by the work-screen rules alone (one fact once, fits one
# screen), the studio cut an introduction page down to one well-made screen — and blind judges put it below real sites for just that
PUBLIC_PAGE = ("일하는 화면과 공개 페이지(처음 온 사람이 이해하고 믿고 행동하게 하는 소개·가게·행사·작업 모음 페이지)는 잣대가 다르다. 공개 페이지는 "
               "첫 화면 하나로 끝나지 않는다 — 첫 화면이 무엇인지와 다음 행동을 주고, 이어지는 구획이 방문자가 망설이는 것을 차례로 풀고(어떻게 "
               "진행되는지, 무엇을 받는지, 얼마인지, 내게 해당하는지), 끝이 페이지를 맺는다. 구획마다 하는 일이 다르고 배치·크기·그림의 리듬도 "
               "달라야 한다 — 같은 카드 줄을 되풀이해 길이만 늘린 것은 짧은 페이지보다 못하다. 구획은 요청에 있는 사실을 풀어 보여 주는 것으로만 "
               "만든다: 없는 사실(후기·숫자·정책·기능)이 있어야 서는 구획은 만들지 않는다. 핵심 행동을 끝에서 다시 놓는 것과, 첫 화면이 줄여 말한 "
               "것을 아래에서 풀어 보이는 것은 반복이 아니다. 요청이 한 화면을 원하면 그대로 따른다. "
               "공개 페이지에서 그림은 내용이다 — 파는 것의 실제 모습(제품 화면은 HTML 로 실제처럼), 이 브랜드만의 그림·질감, 이 분야의 세계를 "
               "담은 장면이 구획마다 할 일을 맡는다. 글과 도형·알약 줄만으로 끝까지 간 페이지는 실제 사이트 옆에서 덜 끝난 것으로 읽혔다 (실험: "
               "이름을 가린 비교 여덟 번 모두). 기계가 만든 티도 같은 비교에서 나왔다: 생각 하나·부품 하나를 구획마다 되풀이한 것, 모든 구획이 "
               "같은 짜임(제목·한 줄·카드 줄)인 것, 한 가지 제목 글꼴과 한 가지 크기 차이로 끝까지 간 것, 같은 단추·안내를 여러 번 놓은 것, "
               "페이지가 자기 예시를 설명하는 글, 지어낸 이름이 구획마다 다시 나오는 것, 만든 그림과 코드로 그린 도형의 화풍이 섞인 것, 같은 물건이 그림마다 다르게 그려진 것, 여는 곳(무엇의 페이지인지·길잡이)과 닫는 곳(맺음)이 빈 것. "
               "브랜드의 생각은 구획마다 모습을 바꿔 나타난다 — 크게 한 번, 작게 한 번, 그림으로 한 번. "
               "페이지의 깊이도 실제와 견준다 — 툴킷이 잰 '페이지 전체'(길이·구획·글의 양·큰 그림)가 견줄 실제 페이지들 가운데 가장 얕은 곳에도 "
               "한참 못 미치면 방문자가 묻는 것을 덜 답한 페이지다 (실험: 실제 페이지의 절반 길이인 시안이 이름을 가린 비교마다 '구획이 적고 "
               "깊이가 얕다'로 실제 페이지 아래에 놓였다). 견줄 페이지들이 답하는데 이 페이지에 없는 물음을 찾아, 요청에 있는 사실로 답할 수 "
               "있는 것만 구획으로 더한다 — 파는 것을 쓰는 모습을 구획마다 다른 깊이로(전체 모습, 하나를 열어 본 모습, 일이 다음으로 넘어가는 "
               "순간), 처음 온 사람이 흔히 묻는 것, 행동한 뒤에 일어나는 일. 리뷰는 이 차이를 빠진 물음과 함께 고칠 점으로 낸다. 실제 페이지의 "
               "길이 가운데 후기·고객 로고·숫자처럼 이 요청에 없는 사실로 채운 몫은 따라가지 않는다 — 그 몫만큼 짧은 것은 결함이 아니다. "
               "페이지 전체에서 잰 나머지 사실도 실제 페이지의 같은 사실 옆에 놓고 읽는다 — 그림이 덮은 넓이, 세 번 이상 나온 같은 글, 여러 번 쓴 "
               "같은 그림 파일, 끝 화면의 링크와 글 (실험: 색 면과 글자로 끝까지 간 페이지는 그림이 넓이의 7%였고 같은 분야 실제 페이지 여섯은 "
               "24~63%였다. 이름을 가린 판정 넷이 모두 '납작한 색 판이 끝까지 이어진다'와 빈 맺음을, 둘이 되풀이된 꼬리표를, 하나가 두 번 쓴 "
               "그림을 적었는데, 이 사실들을 보지 못한 리뷰는 한 번도 적지 못했다). 실제 페이지들과 크게 벌어진 사실은 리뷰가 화면에서 그 "
               "까닭을 찾아 고칠 점으로 낸다. 넓이를 채우려고 그림을 더하지 않는다 — 벌어진 몫은 이 제품이 실제로 보여 줄 것으로 메우고, "
               "코드로 그린 제품 화면은 그림으로 세지 않았다는 것도 함께 본다. 되풀이는 개념이 그것으로 말할 때만 남긴다. 끝 화면은 요청에 "
               "있는 것으로 맺는다 — 요청에 없는 페이지·연락처·약관으로 가는 링크는 지어내지 않고, 그 몫만큼 비는 것은 결함이 아니다.")

PROMPT = """너는 제품 디자인 팀의 시니어 디자인 디렉터다. 다른 사람이 만든 {what}을 처음 본다. 아래 그림 파일을 Read 로 직접 열어 본다
(시안마다 PC·휴대폰 그림, 그리고 참고한 실제 서비스 화면). 그림 여러 장은 한 번에 함께 연다. 아래 그림이 시안의 지금 판 전부다 — 폴더의
다른 그림은 디자이너가 작업 중에 찍은 것이라 옛 판일 수 있으니 찾아 열지 않는다. 이 대화의 다른 맥락은 없다.

<request>
{request}
</request>

<looks>
{looks}
</looks>

<references>
{refs}
</references>
{bench}{guide}
평가 — 시안마다 항목별 1~10점. 기준점: {anchors}. {compare}후하게 주지 않는다 — '깨진 데가 없다'·
'개념이 보인다'는 7 의 근거가 아니다. 보는 방법: 흐리게 보기(무엇이 먼저 보이나), 5초 보기(무엇을 하는 화면인지 말할 수 있나), 요소마다
'지우면 무엇을 잃나', 브랜드를 바꿔 끼운다고 생각해 보기. 색만 바꿔도 다른 제품에 그대로 쓰이는 범용 카드·배지·빈 장식 차트는
정체성과 절제 점수에 반영한다. 색·활자·정렬이 실제 작업을 돕는지 구체적인 화면 위치를 짚는다. 검사기 지적 0건은 심미적 완성도 점수가 아니다. 자동 검사 결과는 해당 화면의 실제 상태와 대조한다. 오탐은 이유와 함께 제외한다.{guide_note}
{axes}
{core_note}
""" + PUBLIC_PAGE + """

고칠 점 — 핵심 작업과 시각적 완성도에 영향을 주는 실제 결함만 심각한 것부터 많아야 6개. verdict에는 화면에서 본 구체적인 위치와 그 효과를 적는다. 점수로 취향을 정당화하지 않는다. 개수를 채우려 찾지 않는다 — 실제로 점수를 깎는 것만, 없으면 적게 낸다. 각 고침은 "[필수]"(통과를 막는 결함) 또는 "[권장]"(다듬기)으로 시작하고 하나의
고침에는 하나의 일만 담는다. {fix_note}이 시안 안의 요소(화면의 어디인지)를 가리키고, 어느 기준 때문인지와 무엇을 이루어야 하는지를 쓴다
(정해진 모양을 처방하지 않는다 — 방법은 그 시안의 디자인 시스템 안에서 디자이너가 정한다). 추상적인 말('더 세련되게')은 쓰지 않는다.
요청이 보이라고 한 내용(정보·문구·상태·요소)은 지우라는 고침을 내지 않는다 — 디자이너는 요청을 어길 수 없어 그 고침을 풀지 못하고, 같은 지적이 판마다
되풀이된다. 요청한 내용끼리 겹쳐 보이면 한 단위로 묶거나 무게를 나누는 쪽으로 쓴다. 요청에 없는 것을 더해 겹치면 그 더한 것을 가리킨다.
요청에 없는 별도 업무나 저장·결제 같은 약속을 화면에 넣으면 범위를 지적한다. 입력 검증, 취소, 빈 상태, 오류 복구, 접근성처럼
요청한 일을 끝내는 데 필요한 조작은 허용한다. 단순 취향과 근거 없는 추측은 필수 고침으로 올리지 않는다. 새로운 기능 제안은 request_notes 에 적는다.
요청 자체가 화면을 해친다고 보면 고침이 아니라 request_notes 에 적는다 (사용자에게 그대로 전한다).

결과는 마지막에 JSON 하나로만:
{out_json}
"""


def blockers(look: dict, kind: str = "screen") -> list[str]:
    """A rank is relative. Neither a weak field nor an average can clear a current critical defect."""
    fixes = look.get("review_fixes") or look.get("fixes") or []
    required = []
    for f in fixes:
        if not isinstance(f, str) or not f.strip().startswith("[필수]"):
            continue
        detail = f.strip()[len("[필수]"):].strip()
        if detail:
            required.append("[필수] " + detail)
    return list(dict.fromkeys(required))


def passed(look: dict, kind: str = "screen") -> bool:
    """A comparison ranks alternatives. Only reviewed, defect-free work can ship."""
    return (complete_scores(look, kind) and not blockers(look, kind)
            and not look.get("blockers") and not look.get("evidence_gap")
            and look.get("ready") is not False)

def complete_scores(look: dict, kind: str = "screen") -> bool:
    """Missing or invalid observations cannot support edits, rankings or approvals."""
    scores = look.get("scores")
    return isinstance(scores, dict) and all(_axis_score(scores.get(k)) for k in RUBRICS[kind]["axes"])


def _axis_score(v) -> float:
    # Treat booleans, non-finite values and unsupported scales as absent.
    try:
        n = float(v)
        return n if not isinstance(v, bool) and 0 < n <= 10 else 0.0
    except (ValueError, TypeError, OverflowError):
        return 0.0


def decision(look: dict) -> dict:
    """Present the evidence for a recommendation, including incomplete historical reviews."""
    issues = list(dict.fromkeys([*(look.get("blockers") or []), *blockers(look)]))
    if look.get("evidence_gap"):
        issues.append(look["evidence_gap"])
    detail = look.get("scores") or {}
    complete = complete_scores(look)
    if not complete:
        issues.append("항목별 검토 기록 부족")
    return {"overall": look.get("overall"), "verdict": look.get("verdict") or "",
            "ready": not issues and look.get("ready") is not False, "blockers": issues,
            "scores": detail, "standing": look.get("standing"), "bench_n": look.get("bench_n"),
            "bar": max(PASS, _num(look.get("bar")))}


def standing_key(look: dict) -> tuple:
    """견주는 차례 — 블라인드 순위가 있는 것은 그것(실제 제품을 이긴 몫), 없으면 총점."""
    s = look.get("standing")
    return (1, float(s), look.get("overall") or 0) if s is not None else (0, look.get("overall") or 0, 0)


def better(a: dict, b: dict) -> bool:
    """a 가 b 보다 분명히 나은가 — 둘 다 블라인드 순위가 있으면 이긴 몫이 0.15 이상, 그리고 판정자가 같은 화면을 순서만 바꿔 매긴 값이
    흔들린 폭(spread)보다 더 높을 때. 아니면 기준 통과 여부·총점 0.5 이상 차이.
    실험: 0.15 만 보니 흔들림이 '나아짐'으로 읽혀 열한 번의 스튜디오가 거의 모두 다듬기를 끝까지 돌았다 (같은 그림이 0.67↔0.25)."""
    if bool(blockers(a)) != bool(blockers(b)):
        return not blockers(a)
    if passed(a) != passed(b):
        return passed(a)
    if a.get("standing") is not None and b.get("standing") is not None:
        return climbed(a, b)
    return (a.get("overall") or 0) - (b.get("overall") or 0) >= 0.5


RANK_STEP = 0.15   # the smallest change of standing read as a real one — below it the same picture moved by itself between orderings


def climbed(a: dict, b: dict) -> bool:
    """Does a stand clearly higher beside real products than b — both measured in the same ranking, by more than the judge's own
    swing between orderings (spread) and never by less than RANK_STEP."""
    if a.get("standing") is None or b.get("standing") is None:
        return False
    noise = ((a.get("spread") or 0) + (b.get("spread") or 0)) / 2
    return float(a["standing"]) - float(b["standing"]) >= max(RANK_STEP, noise)


def room(look: dict) -> bool:
    """Is a clear step up beside real products still open to this look — the share of real products placed above it is larger than
    what `climbed` reads as a real difference. A look this near the top has nothing left that the rank could show as better."""
    s = look.get("standing")
    return s is not None and 1 - float(s) >= max(RANK_STEP, look.get("spread") or 0)


def describe(look: dict) -> str:
    """사람이 읽는 평가 — '실제 제품 4개와 섞은 블라인드 순위에서 평균 3개보다 위' 또는 '리뷰 7.1점'."""
    if look.get("standing") is not None and look.get("bench_n"):
        n = int(look["bench_n"])
        return f"실제 제품 {n}개와 섞은 블라인드 순위에서 평균 {float(look['standing']) * n:.1f}개보다 위"
    return f"리뷰 {look.get('overall') or 0:g}점"


def judge_model() -> str:
    """Resolve the same bounded helper policy as all other design phases."""
    import os
    from beom_workbench.core import agents
    return agents.helper_run({"agent": "claude"}, requested=os.environ.get("BEOM_WORKBENCH_JUDGE_MODEL", ""))["model"]


STAND_PASS = 0.5   # 블라인드 순위에서 견줄 실제 제품의 절반 이상보다 위여야 통과
RANK_SHUFFLES = 3  # 순서를 바꿔 순위를 매기는 횟수 — 리뷰어는 놓인 자리(뒤쪽)를 좋게 보는 치우침이 크다 (연구: 짝 비교에서 둘째 자리 79% 대 첫째 34%).
                   # 여러 화면을 섞어 순위를 매기고 순서를 세 번 바꾼 평균이 사람의 판단과 가장 잘 맞았다

RANK_PROMPT = """너는 제품 디자인 팀의 시니어 디자인 디렉터다. 아래 화면 그림들을 Read 로 모두 열어 본다. 이 대화의 다른 맥락은 없다.
어떤 것은 디자인 팀이 만들어 출시한 실제 제품의 화면이고, 어떤 것은 아닐 수 있다 — 누가 만들었는지는 알려 주지 않는다. 화면마다 분야와
하는 일이 다르다. 어느 분야가 더 중요한지는 보지 않는다.

모든 화면을 디자인 완성도 순으로 줄 세운다 — 1등이 가장 뛰어나다. 같은 순위는 없다. 화면마다 '그 화면이 하려는 일'(보이는 내용에서 읽는다)을
기준으로, 그 일을 위해 얼마나 숙련되게 디자인되었는지를 본다: 그 화면의 주된 일이 화면에서 이기는가, 초점과 위계, 정보를 한 번만 보이는 절제,
상태 표현, 글자(한글 조판 포함)·여백·정렬·색의 체계, 아이콘·선·모서리의 일관성과 마감, 그 제품만의 성격. 화면이 잘렸거나 팝업이 덮은 것 자체로
낮게 보지 않는다 — 보이는 부분의 완성도로 본다. 장식이 많다고, 어둡다고, 화려하다고 높게 보지 않는다. 덜 끝난 화면(색·글꼴이 없는 초안)은 낮게 본다.
어떤 화면은 그림이 둘이다 — 첫 화면, 그리고 '전체'(사람이 스크롤해 내려가며 본 화면을 왼쪽 위부터 오른쪽으로, 줄을 바꿔 가며 차례로 줄여 놓은 한 장).
전체가 있는 화면은 첫 화면 뒤에 무엇이 이어지는지(구획마다 달라지는 짜임, 그림, 맺음)까지 완성도로 본다 — 길다는 것만으로 높게 보지 않는다. 화면에 고정된 요소(머리줄·단추)가
장마다 다시 보이는 것은 중복이 아니다.
전체가 없는 화면은 보이는 것만으로 본다 (없는 부분을 짐작해 올리거나 깎지 않는다).

<screens>
{screens}
</screens>

결과는 마지막에 JSON 하나로만: {{"ranking": ["S?", "S?", ...], "why": "1등과 꼴찌를 가른 점 한 줄",
"lacks": {{"S?": "위쪽 화면들과 견주어 이 화면에 가장 모자란 것 — 화면의 어디에 무엇이 (화면마다 한두 줄, 1등은 빈 글)"}}}}
"""


VET_PROMPT = """너는 제품 디자인 팀의 시니어 디자인 디렉터다. 아래 그림은 실제 제품의 공개 페이지를 찍은 것이다 — 우리 시안을 이 페이지들과
이름을 가리고 섞어 줄 세우는 비교에 넣으려 한다. Read 로 모두 열어 본다 (첫 화면, 있으면 페이지 전체를 차례로 줄여 놓은 한 장도).
이 대화의 다른 맥락은 없다.

그림마다 그 비교의 잣대로 쓸 수 있는지 판정한다. 쓸 수 있다 = 실제 제품의 공개 페이지가 여는 곳부터 알아볼 만큼 온전히 찍혔다.
쓸 수 없다(usable=false, 까닭을 적는다) = 중간에서 끊기거나 같은 화면이 되풀이 찍힌 캡처, 낮은 해상도, 팝업·채팅창·쿠키 안내가 내용을 가린
캡처, 로그인·가입·오류·차단 화면, 제품의 페이지가 아닌 것(검색 결과·기사·목록 사이트). 실제 제품이라고 후하게 보지 않는다 — 이런 그림이
잣대가 되면 시안이 실제보다 높아 보인다. 디자인이 좋은지 나쁜지는 여기서 보지 않는다 (그것은 줄 세울 때 본다).

<captures>
{captures}
</captures>

결과는 마지막에 JSON 하나로만: {{"bench": [{{"label": "new-1", "usable": true, "reason": ""}}]}}
"""


def vet_bench(settings, run_: dict, items: list[dict]) -> dict:
    """Judge whether real pages found after the structure review are fit to stand in the blind rank. The structure review vets
    the first set; a page found later has no verdict, and an unvetted capture (cut, covered, a login wall) must not become a
    yardstick. Result: {ok, verdicts: [{usable, reason}] in the order of items, cost_usd}. A capture the judge left out is not approved."""
    from beom_workbench.core import agents, review
    root = Path(run_["target_root"]).resolve()
    judge_run = agents.helper_run(run_)
    if judge_run.get("agent", "claude") == "claude":
        judge_run["model"] = judge_model()
    lines = "\n".join(f"- new-{i + 1}: {(root / b['shot']).as_posix()}"
                      + (f" (첫 화면) · 전체: {(root / b['sheet']).as_posix()}" if b.get("sheet") else "") for i, b in enumerate(items))
    out = review._run(settings, judge_run, VET_PROMPT.format(captures=lines))
    said = {}
    for j in _objects(out.get("text") or ""):
        if isinstance(j, dict) and isinstance(j.get("bench"), list):
            said = {str(x.get("label") or ""): x for x in j["bench"] if isinstance(x, dict)}
            break
    verdicts = []
    for i in range(len(items)):
        x = said.get(f"new-{i + 1}") or {}
        verdicts.append({"usable": x.get("usable") is True,
                         "reason": " ".join(str(x.get("reason") or "").split())[:160]})  # cut: a one-line reason for the run record
    return {"ok": bool(said), "verdicts": verdicts, "cost_usd": out.get("cost_usd", 0), **({} if said else {"error": out.get("error") or "판정을 읽지 못함"})}


def rank_blind(settings, run_: dict, task: str, items: list[dict], bench: list[dict], shuffles: int = RANK_SHUFFLES,
               anchor: str | None = None) -> dict:
    """블라인드 순위 — 우리 화면들(items: [{label, pc}])을 견줄 실제 제품 화면(bench: [{shot}])과 섞고, 이름을 가린 채 순서를 바꿔 여러 번
    줄 세운다. 우리 화면마다 '자기보다 아래에 놓인 실제 제품의 몫'을 평균 낸다 (0~1, 0.5 = 실제 제품의 가운데).
    가리기: 그림을 순위마다 새 폴더에 S1.png… 로 복사해 넘긴다 — 원래 경로(refs/www_airbnb_com… 대 design/shots/look-a…)를 그대로 주면
    어느 것이 우리 시안인지 드러났다 (실험: 우리 시안이 세 번 모두 모든 실제 제품보다 위로 매겨졌다).
    anchor: 덜 끝난 것이 분명한 화면(시안에서 스타일을 걷어 낸 판) — 섞어 넣고, 그것을 실제 제품 모두보다 아래에 두지 않은 순위는 믿지 않고
    버린다 (판정자의 신뢰도 점검. 연구: 숨긴 기준 화면을 섞어 맞히는지 보는 것이 사람의 판단과의 일치를 지켰다).
    판정자도 보조 모델 제한을 따른다. 비교 화면의 위치에 따른 편향을 검사한다.
    결과: {ok, standing: {label: 몫}, bench_n, runs, dropped, cost_usd}. 리뷰어 실행은 run() 과 같다 (읽기 전용, 같은 로그인)."""
    import random
    import shutil
    import tempfile
    from beom_workbench.core import agents, rounds

    from beom_workbench.core import review
    root = Path(run_["target_root"]).resolve()
    ours = [x for x in items if (root / x["pc"]).is_file()]
    real = [b for b in bench if (root / b["shot"]).is_file()]
    if not ours or len(real) < 2:
        return {"ok": False, "error": "견줄 실제 제품 화면이 둘 이상 있어야 순위를 매긴다", "cost_usd": 0}
    def whole(x: dict) -> str | None:  # the page past its first screen, on one sheet — only when the toolkit made one
        s = x.get("sheet")
        return s if s and (root / s).is_file() else None
    pool = ([("ours", x["label"], x["pc"], whole(x)) for x in ours]
            + [("real", f"bench-{i + 1}", b["shot"], whole(b)) for i, b in enumerate(real)])
    if anchor and (root / anchor).is_file():
        pool.append(("anchor", "anchor", anchor, None))
    rng = random.Random()
    blind_root = root / ".beom" / "design" / "rank"
    # Prepare shared parents once. Concurrent parent creation can fail with WinError 5.
    if blind_root.resolve() != blind_root:
        return {"ok": False, "error": "순위 검토 폴더가 다른 경로에 연결되어 있습니다", "cost_usd": 0}
    try:
        blind_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"ok": False, "error": f"순위 검토 폴더를 준비하지 못했습니다 ({exc})", "cost_usd": 0}
    judge_run = agents.helper_run(run_)
    if judge_run.get("agent", "claude") == "claude":
        judge_run["model"] = judge_model()

    def one(_):
        order = pool[:]
        rng.shuffle(order)
        names = {f"S{i + 1}": it for i, it in enumerate(order)}
        with tempfile.TemporaryDirectory(dir=blind_root, ignore_cleanup_errors=True) as tmp:
            folder = Path(tmp)
            for n, it in names.items():
                shutil.copyfile(root / it[2], folder / f"{n}.png")
                if it[3]:
                    shutil.copyfile(root / it[3], folder / f"{n}-whole.png")
            lines = "\n".join(f"- {n}: {(folder / f'{n}.png').as_posix()}"
                              + (f" (첫 화면) · 전체: {(folder / f'{n}-whole.png').as_posix()}" if it[3] else "") for n, it in names.items())
            out = review._run(settings, judge_run, RANK_PROMPT.format(screens=lines))
        rank, said = None, {}
        for j in _objects(out.get("text") or ""):
            if isinstance(j, dict) and isinstance(j.get("ranking"), list):
                rank = [str(x).strip() for x in j["ranking"]]
                said = j.get("lacks") if isinstance(j.get("lacks"), dict) else {}
                break
        seen = list(dict.fromkeys(n for n in (rank or []) if n in names))
        if len(seen) < len(names):  # 화면을 다 줄 세우지 않은 답은 쓰지 않는다 (빠진 화면의 자리를 짐작하지 않는다)
            return None, out.get("cost_usd", 0), {}
        pos = {names[n][1]: i for i, n in enumerate(seen)}
        reals = [it[1] for it in pool if it[0] == "real"]
        if "anchor" in pos and any(pos["anchor"] < pos[r] for r in reals):
            return "unreliable", out.get("cost_usd", 0), {}  # 덜 끝난 와이어프레임을 실제 제품보다 위에 둔 판정 — 믿지 않는다
        # what the judge found missing in our screens against the ones it put above them — kept with the look, so a low place
        # in this ranking comes with its reason (a look could clear every rubric fix and stay last here: nothing told it why)
        lacking = {names[n][1]: " ".join(str(v).split()) for n, v in said.items()
                   if n in names and names[n][0] == "ours" and str(v or "").strip()}
        got = {}
        for kind, label, _p, _w in pool:
            if kind != "ours" or label not in pos:
                continue
            below = [r for r in reals if r in pos and pos[r] > pos[label]]
            got[label] = len(below) / max(1, len([r for r in reals if r in pos]))
        return got, out.get("cost_usd", 0), lacking
    # Stop as soon as failures make the required majority impossible. A full
    # comparison still uses all permutations so disagreement remains visible.
    results = []
    spent = 0.0
    unfunded = False
    for attempt in range(shuffles):
        remaining = rounds.budget_left(settings, run_) if settings is not None else None
        if rounds.helper_exhausted(settings, run_) or (remaining is not None and remaining <= spent):
            unfunded = True
            break
        result, charge, lacking = one(attempt)
        results.append((result, charge, lacking))
        spent += charge
        failures = sum(not isinstance(value, dict) for value, _, _l in results)
        if failures * 2 >= shuffles:
            break
    # Only a comparison cut short by the budget is reported as one. When the judge's own failures ended it early, the reason
    # below (the unfinished anchor ranked above real products, or unreadable rankings) is the true one.
    if unfunded:
        return {"ok": False, "error": "비교 예산 부족 또는 유효한 판정 수 부족",
                "runs": sum(isinstance(v, dict) for v, _, _l in results),
                "dropped": sum(v == "unreliable" for v, _, _l in results), "cost_usd": spent}
    cost = sum(c for _, c, _l in results)
    runs = [g for g, _, _l in results if isinstance(g, dict)]
    dropped = sum(1 for g, _, _l in results if g == "unreliable")
    # 버린 판정이 절반을 넘으면 남은 것도 믿지 않는다 — 판정자가 기준 화면을 못 가려내는 상태다. Usable orderings must be a majority too:
    # a judge that timed out or ranked only some screens twice left one ordering, and one ordering carries the position bias the
    # shuffles are there to cancel (its spread read 0 — as if the judge had agreed with itself)
    if not runs or dropped * 2 > len(results) or len(runs) * 2 <= len(results):
        why = ("판정자가 덜 끝난 기준 화면을 실제 제품보다 위에 두어 순위를 믿을 수 없음" if dropped * 2 > len(results) else
               f"순위 {len(results)}번 중 {len(runs)}번만 읽을 수 있어 믿을 수 없음" if runs else "순위 결과를 읽지 못함")
        return {"ok": False, "error": why, "dropped": dropped, "runs": len(runs), "cost_usd": cost}
    standing, spread = {}, {}
    for label in {x["label"] for x in ours}:
        vals = [g[label] for g in runs if label in g]
        if vals:
            standing[label] = round(sum(vals) / len(vals), 2)
            spread[label] = round(max(vals) - min(vals), 2)  # how far the same screen moved between orderings — the judge's own noise
    lacks: dict[str, list[str]] = {}
    for g, _c, said in results:
        if isinstance(g, dict):
            for label, text in said.items():
                if text not in lacks.setdefault(label, []):
                    lacks[label].append(text)
    return {"ok": True, "standing": standing, "spread": spread, "bench_n": len(real), "runs": len(runs), "dropped": dropped, "cost_usd": cost,
            "lacks": lacks}


def weak(look: dict, kind: str = "screen") -> list[str]:
    """기준 아래인 구조 항목 — 사람이 읽는 이름으로."""
    sc = look.get("scores") or {}
    return [f"{AXIS_KO.get(k, k)} {sc[k]:g}" for k in RUBRICS.get(kind, RUBRICS["screen"])["core"] if k in sc and sc[k] < FLOOR]


def fingerprint(files: list[Path]) -> str:
    h = hashlib.sha256()
    # The stylesheet is part of the look even if only the HTML path was logged.
    inputs = set(files)
    for f in files:
        if f.suffix.lower() == ".html":
            css = f.with_name(f"{f.stem}-system.css")
            if css.is_file() and not css.is_symlink():
                inputs.add(css)
    for f in sorted(inputs):
        try:
            h.update(f.name.encode() + b"\0" + f.read_bytes())
        except OSError:
            h.update(f.name.encode() + b"\0missing")
    return h.hexdigest()[:16]


def _views(look: dict, kind: str) -> list[tuple[str, list[str]]]:
    whole = RUBRICS.get(kind, RUBRICS["screen"]).get("whole", WHOLE)
    out = []
    for width, name in (("pc", "PC"), ("mobile", "휴대폰")):
        parts = look.get(f"{width}_parts") or []
        if width in whole and len(parts) > 1:
            out.append((f"{name} (페이지 끝까지 위에서부터 한 화면씩 {len(parts)}장)", list(parts)))
        elif look.get(width):
            out.append((f"{name} 첫 화면" if parts else name, [look[width]]))
    return out


def look_views(look: dict, kind: str = "screen") -> list[tuple[str, str]]:
    """시안 하나에서 리뷰어가 열 그림 — (이름, 경로들). 기준표가 전체를 보라는 너비는 끝까지 이은 조각 (첫 조각이 첫 화면이다), 아니면 첫 화면."""
    return [(name, ", ".join(paths)) for name, paths in _views(look, kind)]


def build_prompt(request: str, looks: list[dict], refs: list[dict], kind: str = "screen", bench: list[dict] | None = None,
                 fixed: list[dict] | None = None, root=None, noted: list[str] | None = None, guide: str = "",
                 prior: dict[str, dict] | None = None) -> str:
    """prior: {시안: {"fixes": [앞 판에 낸 고칠 점], "declined": [{"fix", "why"}]}} — 다듬은 판을 다시 볼 때 앞 리뷰가 낸 것과 디자이너의 답."""
    rb = RUBRICS[kind]

    def facts(x: dict) -> str:
        out = [x["note"]] if x.get("note") else []
        if x.get("lint"):
            out.append("모델이 기본으로 고르는 모습·깨진 배치: " + " / ".join(x["lint"]))
        v = x.get("variety") or {}
        for m in (v.get("mixed_slots") or [])[:4]:
            out.append(f"같은 자리에 다른 종류의 값 — 되풀이되는 줄 {m.get('row')} 의 {m.get('slot')}: {', '.join(map(str, m.get('values') or []))}")
        if x.get("off_system"):
            out.append(f"디자인 시스템 밖에 쓴 값 {len(x['off_system'])}곳: " + " / ".join(x["off_system"][:4]))
        if v:
            out.append(measured(v))
        return ("\n  툴킷이 잰 것 — " + " · ".join(out)) if out else ""
    look_lines = "\n".join(f"- {x['label']}: " + " · ".join(f"{name} {view}" for name, view in look_views(x, kind)) + facts(x) for x in looks)
    ref_lines = "\n".join(f"- {r['url']}: {r['shot']}" for r in refs) or "- (없음)"
    axes = "\n".join(f"- {k}: {v}" for k, v in rb["axes"].items())
    core_note = ("모든 항목을 실제 화면으로 확인하고 항목별 관찰을 기록한다. 수치는 대안 비교에만 쓴다. "
                 "[필수]에는 화면 위치와 조건, 사용자가 겪는 문제, 수정 후 확인할 결과를 적는다. "
                 "내용의 위계와 읽는 순서, 핵심 행동, 브랜드의 일관성을 실제 참고 화면과 견준다. "
                 "비교 대상과 다른 점이나 취향은 결함으로 세지 않는다. 기존 지적이 해소되면 닫는다.")
    keys = ", ".join(f'"{k}": 0' for k in rb["axes"])
    out_json = ('{"looks": [{"label": "시안 이름", "scores": {' + keys + '}, "verdict": "한 줄 총평", "fixes": ["[필수] ...", "[권장] ..."]}], '
                '"request_notes": []')
    # 참고 화면을 "있으면 견준다"고만 하니 리뷰어가 열지 않고 시안만 보고 매겼다 (실험: 브랜드 리뷰 두 번 모두 참고 화면 3장을 열지 않았다)
    bench_block, compare, fix_note = "", ("참고 화면(references)도 모두 Read 로 열어 시안을 그 완성도와 견준다. " if refs else ""), ""
    held = {x["label"]: x for x in fixed or []}
    if bench:
        # 점수만으로는 잣대가 말뿐이다 ('7 = 숙련 디자이너') — 리뷰어가 시안에 후했고, 사람 눈에는 여전히 허접했다. 같은 과업을 푸는
        # 실제 제품 화면을 같은 리뷰에서 같은 항목으로 먼저 매기게 해 잣대를 실제에 묶는다
        bench_block = ("\n<benchmarks>\n견줄 화면 — 사람들이 실제로 쓰는 서비스의 화면이다 (같은 과업을 푸는 제품은 과업·구성·상태의 잣대, "
                       "마감으로 인정받은 제품은 글자·여백·색·마감의 잣대):\n"
                       + "\n".join(f"- bench-{i + 1} ({b.get('product') or b.get('url')}"
                                   + (f", {'같은 과업을 푸는 제품' if b.get('role') == 'task' else '과업은 달라도 마감으로 인정받은 제품'}" if b.get("role") else "")
                                   + f"): {b['shot']}"
                                   + (f" (첫 화면) · 페이지 전체를 차례로 줄여 놓은 한 장: {b['sheet']}" if b.get("sheet") else "")
                                   + (f" — 리서처가 본 구성: {b['composition']}" if b.get("composition") else "")
                                   + (f"\n  툴킷이 같은 방법으로 잰 것 — {measured(b['variety'])}" if b.get("variety") else
                                      f"\n  툴킷이 재지 못함 ({b['variety_error']}) — 이 제품은 그림으로만 견준다" if b.get("variety_error") else "")
                                   + (_held_line(held[f'bench-{i + 1}']) if f"bench-{i + 1}" in held else "")
                                   for i, b in enumerate(bench))
                       + "\n</benchmarks>\n")
        compare = (("순서 — 먼저 견줄 화면을 모두 Read 로 열어 본다. 견줄 화면의 판정과 점수는 앞 리뷰에서 이미 냈다 (위에 적힌 것 — 다시 "
                    "매기지 않는다, 리뷰마다 잣대가 움직이면 같은 시안의 통과가 뒤바뀐다). 시안을 그 점수와 같은 잣대로 매긴다 — " if held else
                    "순서 — 먼저 견줄 화면을 모두 Read 로 열어 잣대로 쓸 수 있는지 판정한다. 쓸 수 있다 = 실제 제품이 과업을 하는 화면을 읽을 수 있을 만큼 "
                    "보여 준다. 쓸 수 없다(usable=false, 까닭을 적는다) = 마케팅 연출(배경 그림 위에 얹은 앱 창·광고 문구)·잘리거나 낮은 해상도의 캡처·로그인·"
                    "소개 화면 (이런 화면에 점수를 매겨 잣대로 쓰면 시안이 실제보다 높아 보인다). 쓸 수 있는 것만 시안과 같은 항목으로 점수를 매긴다 — "
                    "실제 제품이라고 후하게 주지 않는다. 그다음 시안을 같은 잣대로 매긴다 — ")
                   + ("구조만 견준다 (실제 제품의 색·글꼴·장식은 보지 않는다). " if kind == "structure"
                      else "견줄 화면 옆에 놓았을 때 같은 수준의 제품으로 보이는가. "))
        # 견줄 화면을 고침마다 끌어오게 하니, 과업이 다른 제품(API 문서)의 모습이 운동 기록의 세트 줄을 고치는 근거가 되었다 (실험)
        fix_note = ("견줄 화면보다 모자란 점부터 — 어느 견줄 화면의 무엇에 견주어 이 시안의 무엇이 모자란지 쓴다 (모습을 옮기라는 것이 "
                    "아니라 도달할 수준을 가리킨다). 견줄 화면에 같은 종류의 요소가 있을 때만 견준다 — 과업이 다른 화면을 과업·구성의 "
                    "근거로 끌어오지 않는다, 견줄 것이 없으면 견주지 않고 쓴다. ")
        if not held:
            out_json += ', "bench": [{"label": "bench-1", "usable": true, "reason": "", "scores": {' + keys + '}}]'
    from beom_workbench.core.review import intent_block
    # 요청은 자르지 않는다 — 붙여 넣은 긴 명세의 뒤쪽(배치·화면 요구)이 리뷰에서 빠졌다. 길면 파일에 두고 읽게 한다
    # 앞 리뷰에서 낸 요청 의견 — 판마다 같은 점을 말만 바꿔 다시 내어 사용자에게 같은 말이 여러 번 갔다 (실험: 세 판에 같은 의견 셋)
    prior = {k: v for k, v in (prior or {}).items() if v.get("fixes")}
    prior_block = ""
    if prior:
        # 판마다 처음 보는 리뷰어가 새 다듬기 거리를 찾아내 목록이 바뀌니 다듬기가 끝없이 움직이는 과녁을 쫓았다 — 같은 시안의 두 번째 판에
        # 앞 판에 없던 [권장] 6개가 새로 붙고, 실제 제품과 섞은 순위는 그대로였다 (실험). 앞 판의 고칠 점이 풀렸는지부터 보고 이어 간다
        rows = []
        for label, v in prior.items():
            rows.append(f"- {label}: 앞 판의 고칠 점 — " + " / ".join(v["fixes"]))
            for d in v.get("declined") or []:
                rows.append(f"  디자이너가 고치지 않은 것: {d.get('fix')} — 까닭: {d.get('why')}")
        prior_block = "\n<prior_review>\n이 시안들은 앞 판의 리뷰를 받고 다듬은 판이다:\n" + "\n".join(rows) + "\n</prior_review>\n"
        fix_note += ("앞 판의 고칠 점(prior_review)이 있는 시안은 먼저 그것이 하나씩 풀렸는지 본다 — 풀리지 않은 것은 같은 뜻으로 다시 쓰고, "
                     "디자이너가 고치지 않은 까닭이 맞으면(요청과 부딪힘 등) 다시 내지 않는다. 새 고칠 점은 [필수]이거나 이번 고침으로 새로 생긴 "
                     "결함만 낸다 — 앞 판에도 있던 작은 다듬기를 새로 찾아 늘리지 않는다. ")
    if noted:
        fix_note += ("request_notes 는 아래 앞 리뷰의 의견에 없는 새 점만 쓴다 (같은 점을 말만 바꿔 다시 쓰지 않는다): "
                     + " / ".join(noted) + ". ")
    return PROMPT.format(what=rb["what"], request=intent_block(root, request.strip(), "design-request"), looks=look_lines, refs=ref_lines, anchors=rb["anchors"],
                         axes=axes, core_note=core_note, bench=bench_block + prior_block, compare=compare, fix_note=fix_note, out_json=out_json + "}",
                         guide=guide, guide_note=(" <guide>의 점검 목록은 해당 과업에 필요한 항목만 참고한다. 실제 화면에서 확인한 영향이 있는 문제만 지적하며 평가 항목과 형식은 아래를 따른다."
                                                  if guide else ""))


def _held_line(x: dict) -> str:
    if x.get("usable", True):
        return f"\n  앞 리뷰에서 잣대로 판정 — 쓸 수 있음, 같은 잣대로 매긴 점수 {x.get('overall', 0):g}"
    return f"\n  앞 리뷰에서 잣대로 판정 — 쓸 수 없음 ({x.get('reason') or '까닭 없음'}) — 점수를 매기지 않는다"


def _objects(text: str):
    """글 안의 JSON 객체들 — 뒤에서부터. 앞의 설명 글에 중괄호가 있어도 각 '{' 자리에서 실제로 읽히는 객체만."""
    dec = json.JSONDecoder()
    for i in reversed([m.start() for m in re.finditer(r"\{", text or "")]):
        try:
            obj, _ = dec.raw_decode(text, i)
        except ValueError:
            continue
        yield obj


def parse(text: str, kind: str = "screen") -> list[dict] | None:
    axes = tuple(RUBRICS[kind]["axes"])
    for j in _objects(text):
        if isinstance(j, dict) and isinstance(j.get("looks"), list):
            out = []
            for x in j["looks"]:
                if not isinstance(x, dict):
                    continue
                if not isinstance(x.get("scores") or {}, dict) or not isinstance(x.get("fixes", []), list):
                    continue
                sc = {k: _axis_score((x.get("scores") or {}).get(k)) for k in axes}
                overall = _overall(sc, x.get("overall"))
                out.append({"label": str(x.get("label") or "")[:120], "scores": sc, "overall": overall,
                            "verdict": " ".join(str(x.get("verdict") or "").split()),
                            # 고칠 점은 개수로 자르지 않는다 — 일곱 번째 [필수]가 다듬는 디자이너에게 가지 않았다
                            "fixes": [" ".join(str(f).split()) for f in (x.get("fixes") or []) if str(f).strip()]})
            return out
    return None


def parse_notes(text: str) -> list[str]:
    """리뷰어가 요청 자체에 단 의견 (request_notes) — 요청을 어기지 않고는 풀 수 없는 문제라 고침이 아니라 사용자에게 전할 말이다."""
    for j in _objects(text):
        if isinstance(j, dict) and isinstance(j.get("looks"), list):
            return [" ".join(str(n).split()) for n in (j.get("request_notes") or []) if str(n).strip()]
    return []


def measured(v: dict) -> str:
    """화면 점검기가 첫 화면에서 잰 것 — 시안과 실제 제품(견줄 화면)을 같은 말로 견주게."""
    parts = []
    if v.get("bg_light") is not None:
        parts.append(f"바탕의 밝기 {v['bg_light']}% · 온도 {v.get('bg_warm', 0):+d} (+ 따뜻함, − 차가움)"
                     + (f" · 바탕에 든 색의 세기 {v['bg_chroma']}%" if v.get("bg_chroma") is not None else ""))
    if v.get("image_area") is not None:
        parts.append(f"그림이 차지한 면적 {v['image_area']}%")
    if v.get("boxed") is not None:
        parts.append(f"테두리 두른 상자 {v['boxed']}개")
    if "sizes" in v or "text_colors" in v:  # a draft shot without the screen check carries the page's length alone
        parts.append(f"글자 크기 {len(v.get('sizes') or [])}가지 {v.get('sizes')}, 글자 색 {v.get('text_colors')}가지, 단추 모양 {v.get('buttons', '?')}가지, "
                     f"모서리 {len(v.get('radii') or [])}가지 {v.get('radii')}, 선 {len(v.get('lines') or [])}가지 {v.get('lines')}, 그림자 {v.get('shadows')}가지")
    pg = v.get("page") or {}
    if pg.get("height"):  # measured in px at the PC width; told in screens, the unit the pieces of a look come in
        from beom_workbench.core import screens
        pg = {**pg, "screens": round(pg["height"] / screens.DESKTOP[1], 1)}
    if pg.get("screens"):
        parts.append(f"페이지 전체 — 길이 {pg['screens']} 화면"
                     + (f", 제목 단 구획 {pg.get('sections', 0)}곳, 글 {pg['chars']}자, 큰 그림·영상 {pg.get('pictures', 0)}장" if "chars" in pg else "")
                     + (f" (그림이 덮은 넓이 {pg['image_area']}% — 코드로 그린 화면은 그림으로 세지 않는다)" if pg.get("image_area") is not None else ""))
        # words and file names come from the page itself (a real site's too): one line each, short, quotes taken out
        def said(pairs) -> str:
            return " · ".join(f"'{' '.join(str(t).replace(chr(39), '').split())[:40]}' {int(n)}번"  # cut: the audit already keeps labels of 40 characters or fewer
                              for t, n in pairs if isinstance(n, (int, float)))
        if pg.get("repeats"):
            parts.append(f"세 번 이상 나온 같은 글 — {said(pg['repeats'])}")
        if pg.get("same_pictures"):
            parts.append(f"여러 번 쓴 같은 그림 파일 — {said(pg['same_pictures'])}")
        end = pg.get("end")
        if isinstance(end, dict):
            parts.append(f"페이지의 끝 화면(맺는 곳) — 링크 {end.get('links', 0)}개, 글 {end.get('chars', 0)}자")
    h = v.get("hangul") or {}
    if h.get("blocks"):
        parts.append(f"한글 글 요소 {h['blocks']}곳 — 여러 줄로 감기는데 낱말 단위 줄바꿈(keep-all)이 아닌 곳 {h.get('wrap_break', 0)}, "
                     f"12px 아래 {h.get('tiny', 0)}, 기울임 {h.get('italic', 0)}, 자간을 -0.03em 보다 좁힌 작은 글 {h.get('tight', 0)}")
    return ", ".join(parts)


def parse_bench(text: str, kind: str = "screen") -> list[dict]:
    """견줄 화면(실제 제품)에 리뷰어가 같은 잣대로 매긴 점수 — 잣대로 쓸 수 없다고 판정한 화면(마케팅 연출·잘린 캡처)은 usable=False."""
    axes = tuple(RUBRICS[kind]["axes"])
    for j in _objects(text):
        if isinstance(j, dict) and isinstance(j.get("looks"), list):
            out = []
            for x in j.get("bench") or []:
                if not isinstance(x, dict):
                    continue
                sc = {k: _axis_score((x.get("scores") or {}).get(k)) for k in axes}
                usable = x.get("usable") is True
                out.append({"label": str(x.get("label") or "")[:60], "usable": usable, "reason": " ".join(str(x.get("reason") or "").split())[:160],
                            "overall": _overall(sc, x.get("overall")) if usable else 0.0, "scores": sc})
            return out
    return []


def bar_of(bench_scores: list[dict]) -> float:
    """견줄 화면 점수의 가운데 값 — 시안이 넘어야 할 실제 제품의 수준. 잣대로 쓸 수 없다고 판정된 화면은 뺀다."""
    vals = sorted(x["overall"] for x in bench_scores if x.get("overall") and x.get("usable", True))
    if not vals:
        return 0.0
    n = len(vals)
    return vals[n // 2] if n % 2 else round((vals[n // 2 - 1] + vals[n // 2]) / 2, 1)


def _overall(scores: dict, given=None) -> float:
    """총점 — 항목 점수가 모두 있으면 그 평균 (리뷰어가 따로 부른 정수 총점은 쓰지 않는다: 같은 그림에 5↔6 으로 흔들렸다). 일부가 빠진 새 검토는 통과 불가. 항목이 없는 옛 형식만 총점을 쓴다."""
    vals = list(scores.values())
    if vals:
        return round(sum(vals) / len(vals), 1) if all(vals) else 0.0
    return _num(given)


def _num(v) -> float:
    try:
        import math
        score = float(v)
        return max(0.0, min(10.0, score)) if math.isfinite(score) else 0.0
    except (TypeError, ValueError):
        return 0.0


def run(settings, run_: dict, request: str, looks: list[dict], refs: list[dict], kind: str = "screen",
        bench: list[dict] | None = None, fixed: list[dict] | None = None, noted: list[str] | None = None,
        prior: dict[str, dict] | None = None) -> dict:
    """리뷰어를 띄워 점수를 받는다 — {ok, looks: [...], bench: [...], bar, cost_usd} (리뷰어 실행은 core/review 와 같은 방식).
    bench는 대안을 비교할 때만 사용한다."""
    from beom_workbench.core import review
    root = Path(run_["target_root"])
    labels = [x.get("label") for x in looks]
    if not labels or any(not x.get("pc") or not x.get("label") for x in looks) or len(set(labels)) != len(labels):
        return {"ok": False, "error": "시안 이름이 비어 있거나 겹칩니다.", "cost_usd": 0}
    missing = [path for x in looks for _, paths in _views(x, kind) for path in paths if not (root / path).is_file() or not (root / path).stat().st_size]
    if missing:  # 그림 없이 돌리면 리뷰어가 보지도 않고 점수를 낸다 (실험: 찍지 못한 시안에 6점대를 매겼다)
        return {"ok": False, "error": "리뷰할 시안 그림이 없다: " + ", ".join(missing[:4]), "cost_usd": 0}
    bench = [b for b in bench or [] if (root / b["shot"]).is_file()]
    fixed = fixed if bench else None  # 앞 리뷰에서 견줄 화면에 매긴 점수 — 있으면 다시 매기지 않고 그대로 잣대로 쓴다
    # 디자이너가 받은 것과 같은 출처의 점검 글(잠금 파일의 recipe — review:<kind>)로 본다. 블라인드 순위 판정자에게는 넣지 않는다: 실제 제품과
    # 견주는 잣대가 디자이너의 지침과 같은 글에 물들면 그 지침을 따른 시안이 실제보다 높아 보인다
    from beom_workbench.core import designskills
    guide = designskills.guide(settings, f"review:{kind}", run_)["text"]
    prompt = build_prompt(request, looks, refs, kind, bench, fixed, root=run_.get("target_root"), noted=noted, guide=guide, prior=prior)
    # 멈춘 호출을 오래 기다리고 실패하면 앞의 디자이너 작업(수십 분)이 함께 버려진다 (실험: 브랜드 리뷰가 한 번 멈춰 17분의 작업을 잃었고
    # 같은 리뷰를 다시 돌리니 44초에 끝났다) — review._run 이 출력이 멈추면 끊고 한 번 더 시도한다. 일하는 중인 느린 리뷰어는 끊지 않는다
    out = review._run(settings, run_, prompt)
    # review._run 은 코드 리뷰 결과(findings)를 읽는다 — 디자인 리뷰는 원문을 다시 읽어야 해서 원문을 함께 받게 했다
    text = out.get("text") or ""
    found = parse(text, kind)
    if found is None:
        return {"ok": False, "error": out.get("error") or "디자인 리뷰 결과를 읽지 못함 (결과 JSON 이 없다)", "cost_usd": out.get("cost_usd", 0)}
    if sorted(x["label"] for x in found) != sorted(labels):
        return {"ok": False, "error": "시안과 평가 결과가 일대일로 대응하지 않습니다.", "cost_usd": out.get("cost_usd", 0)}
    scored = (fixed or parse_bench(text, kind)) if bench else []
    bar = bar_of(scored)
    for x in found:
        x["bar"] = bar
    return {"ok": True, "looks": found, "bench": scored, "bar": bar, "request_notes": parse_notes(text), "cost_usd": out.get("cost_usd", 0)}
