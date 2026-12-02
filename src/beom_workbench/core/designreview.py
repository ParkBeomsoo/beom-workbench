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
REVIEW_TIMEOUT = 240  # 리뷰어 한 번을 기다리는 시간(초) — 넘으면 한 번 더
MAX_ROUNDS = 3  # 이만큼 리뷰를 받아도 기준을 넘지 못하면 막지 않는다 — 점수를 계획 카드에 그대로 보여 사용자가 판단한다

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
    },
}
AXES = tuple(RUBRICS["screen"]["axes"])
AXIS_KO = {"task": "과업", "focus": "초점", "economy": "절제", "states": "상태", "typography": "글꼴", "spacing": "여백·정렬", "color": "색",
           "craft": "마감", "identity": "정체성", "flow": "흐름", "concept": "개념", "hierarchy": "위계"}

PROMPT = """너는 제품 디자인 팀의 시니어 디자인 디렉터다. 다른 사람이 만든 {what}을 처음 본다. 아래 그림 파일을 Read 로 직접 열어 본다
(시안마다 PC·휴대폰 그림, 그리고 참고한 실제 서비스 화면). 이 대화의 다른 맥락은 없다.

<request>
{request}
</request>

<looks>
{looks}
</looks>

<references>
{refs}
</references>
{bench}
평가 — 시안마다 항목별 1~10점. 기준점: {anchors}. {compare}후하게 주지 않는다 — '깨진 데가 없다'·
'개념이 보인다'는 7 의 근거가 아니다. 보는 방법: 흐리게 보기(무엇이 먼저 보이나), 5초 보기(무엇을 하는 화면인지 말할 수 있나), 요소마다
'지우면 무엇을 잃나', 브랜드를 바꿔 끼운다고 생각해 보기. 툴킷이 잰 것은 사실이다 — 판단에 쓴다.
{axes}
{core_note}

고칠 점 — 시안마다 점수를 가장 많이 올릴 고침 3~6개, 심각한 것부터. 각 고침은 "[필수]"(통과를 막는 결함) 또는 "[권장]"(다듬기)으로 시작하고 하나의
고침에는 하나의 일만 담는다. {fix_note}이 시안 안의 요소(화면의 어디인지)를 가리키고, 어느 기준 때문인지와 무엇을 이루어야 하는지를 쓴다
(정해진 모양을 처방하지 않는다 — 방법은 그 시안의 디자인 시스템 안에서 디자이너가 정한다). 추상적인 말('더 세련되게')은 쓰지 않는다.

결과는 마지막에 JSON 하나로만:
{out_json}
"""


def passed(look: dict, kind: str = "screen") -> bool:
    """기준을 넘었나 — 총점이 PASS 이상이면서 같은 리뷰에서 같은 잣대로 매긴 실제 제품 화면(견줄 화면)의 가운데 점수(bar) 이상이고,
    구조 기준이 모두 FLOOR 이상. 점수 없이 기록된 옛 리뷰는 총점만 본다."""
    if (look.get("overall") or 0) < max(PASS, look.get("bar") or 0):
        return False
    sc = look.get("scores") or {}
    core = [sc[k] for k in RUBRICS.get(kind, RUBRICS["screen"])["core"] if k in sc]
    return all(v >= FLOOR for v in core)


def weak(look: dict, kind: str = "screen") -> list[str]:
    """기준 아래인 구조 항목 — 사람이 읽는 이름으로."""
    sc = look.get("scores") or {}
    return [f"{AXIS_KO.get(k, k)} {sc[k]:g}" for k in RUBRICS.get(kind, RUBRICS["screen"])["core"] if k in sc and sc[k] < FLOOR]


def fingerprint(files: list[Path]) -> str:
    h = hashlib.sha256()
    for f in sorted(files):
        try:
            h.update(f.name.encode() + b"\0" + f.read_bytes())
        except OSError:
            h.update(f.name.encode() + b"\0missing")
    return h.hexdigest()[:16]


def build_prompt(request: str, looks: list[dict], refs: list[dict], kind: str = "screen", bench: list[dict] | None = None,
                 fixed: list[dict] | None = None) -> str:
    rb = RUBRICS[kind]

    def facts(x: dict) -> str:
        out = [x["note"]] if x.get("note") else []
        if x.get("lint"):
            out.append("모델이 기본으로 고르는 모습·깨진 배치: " + " / ".join(x["lint"])[:600])
        v = x.get("variety") or {}
        for m in (v.get("mixed_slots") or [])[:4]:
            out.append(f"같은 자리에 다른 종류의 값 — 되풀이되는 줄 {m.get('row')} 의 {m.get('slot')}: {', '.join(map(str, m.get('values') or []))}")
        if x.get("hand_colors"):
            out.append(f"툴킷이 계산해 준 색이 아닌 손으로 만든 색 {len(x['hand_colors'])}개: " + ", ".join(x["hand_colors"][:8]))
        if x.get("off_system"):
            out.append(f"디자인 시스템 밖에 쓴 값 {len(x['off_system'])}곳: " + " / ".join(x["off_system"][:4]))
        if v:
            out.append(measured(v))
        return ("\n  툴킷이 잰 것 — " + " · ".join(out)) if out else ""
    look_lines = "\n".join(f"- {x['label']}: PC {x['pc']}" + (f" · 휴대폰 {x['mobile']}" if x.get("mobile") else "") + facts(x) for x in looks)
    ref_lines = "\n".join(f"- {r['url']}: {r['shot']}" for r in refs) or "- (없음)"
    axes = "\n".join(f"- {k}: {v}" for k, v in rb["axes"].items())
    core_note = (f"구조 기준({', '.join(rb['core'])})은 하나라도 {FLOOR}점 아래면 총점과 상관없이 통과가 아니다. 총점은 따로 매기지 않는다 — 항목 점수의 평균을 "
                 f"툴킷이 계산한다. 항목마다 소수 한 자리까지 매긴다 (6.5 같은 값도 쓴다)." if kind != "brand" else
                 "총점은 따로 매기지 않는다 — 항목 점수의 평균을 툴킷이 계산한다. 항목마다 소수 한 자리까지 매긴다.")
    keys = ", ".join(f'"{k}": 0' for k in rb["axes"])
    out_json = '{"looks": [{"label": "시안 이름", "scores": {' + keys + '}, "verdict": "한 줄 총평", "fixes": ["[필수] ...", "[권장] ..."]}]'
    bench_block, compare, fix_note = "", "참고 화면이 있으면 그 완성도와 견준다. ", ""
    held = {x["label"]: x for x in fixed or []}
    if bench:
        # 점수만으로는 잣대가 말뿐이다 ('7 = 숙련 디자이너') — 리뷰어가 시안에 후했고, 사람 눈에는 여전히 허접했다. 같은 과업을 푸는
        # 실제 제품 화면을 같은 리뷰에서 같은 항목으로 먼저 매기게 해 잣대를 실제에 묶는다
        bench_block = ("\n<benchmarks>\n견줄 화면 — 같은 과업을 푸는 실제 제품의 화면이다 (사람들이 실제로 쓰는 서비스):\n"
                       + "\n".join(f"- bench-{i + 1} ({b.get('product') or b.get('url')}"
                                   + (f", {'같은 과업을 푸는 제품' if b.get('role') == 'task' else '과업은 달라도 마감으로 인정받은 제품'}" if b.get("role") else "")
                                   + f"): {b['shot']}"
                                   + (f" — 리서처가 본 구성: {b['composition']}" if b.get("composition") else "")
                                   + (f"\n  툴킷이 같은 방법으로 잰 것 — {measured(b['variety'])}" if b.get("variety") else "")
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
        fix_note = ("견줄 화면보다 모자란 점부터 — 어느 견줄 화면의 무엇에 견주어 이 시안의 무엇이 모자란지 쓴다 (모습을 옮기라는 것이 "
                    "아니라 도달할 수준을 가리킨다). ")
        if not held:
            out_json += ', "bench": [{"label": "bench-1", "usable": true, "reason": "", "scores": {' + keys + '}}]'
    return PROMPT.format(what=rb["what"], request=request.strip()[:2000], looks=look_lines, refs=ref_lines, anchors=rb["anchors"],
                         axes=axes, core_note=core_note, bench=bench_block, compare=compare, fix_note=fix_note, out_json=out_json + "}")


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
                sc = {k: _num((x.get("scores") or {}).get(k)) for k in axes}
                overall = _overall(sc, x.get("overall"))
                out.append({"label": str(x.get("label") or "")[:120], "scores": sc, "overall": overall,
                            "verdict": " ".join(str(x.get("verdict") or "").split())[:200],
                            "fixes": [" ".join(str(f).split())[:240] for f in (x.get("fixes") or [])][:6]})
            return out
    return None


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
    parts.append(f"글자 크기 {len(v.get('sizes') or [])}가지 {v.get('sizes')}, 글자 색 {v.get('text_colors')}가지, 단추 모양 {v.get('buttons', '?')}가지, "
                 f"모서리 {len(v.get('radii') or [])}가지 {v.get('radii')}, 선 {len(v.get('lines') or [])}가지 {v.get('lines')}, 그림자 {v.get('shadows')}가지")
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
                sc = {k: _num((x.get("scores") or {}).get(k)) for k in axes}
                usable = x.get("usable") is not False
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
    """총점 — 항목 점수가 모두 있으면 그 평균 (리뷰어가 따로 부른 정수 총점은 쓰지 않는다: 같은 그림에 5↔6 으로 흔들렸다). 없으면 부른 값."""
    vals = list(scores.values())
    if vals and all(vals):
        return round(sum(vals) / len(vals), 1)
    return _num(given)


def _num(v) -> float:
    try:
        return max(0.0, min(10.0, float(v)))
    except (TypeError, ValueError):
        return 0.0


def run(settings, run_: dict, request: str, looks: list[dict], refs: list[dict], kind: str = "screen",
        bench: list[dict] | None = None, fixed: list[dict] | None = None) -> dict:
    """리뷰어를 띄워 점수를 받는다 — {ok, looks: [...], bench: [...], bar, cost_usd} (리뷰어 실행은 core/review 와 같은 방식).
    bench(견줄 실제 제품 화면)가 있으면 리뷰어가 그것부터 같은 잣대로 매기고, 시안마다 그 가운데 점수(bar)를 넘어야 통과다."""
    from beom_workbench.core import review
    root = Path(run_["target_root"])
    missing = [x["pc"] for x in looks if not (root / x["pc"]).is_file()]
    if missing:  # 그림 없이 돌리면 리뷰어가 보지도 않고 점수를 낸다 (실험: 찍지 못한 시안에 6점대를 매겼다)
        return {"ok": False, "error": "리뷰할 시안 그림이 없다: " + ", ".join(missing[:4]), "cost_usd": 0}
    bench = [b for b in bench or [] if (root / b["shot"]).is_file()]
    fixed = fixed if bench else None  # 앞 리뷰에서 견줄 화면에 매긴 점수 — 있으면 다시 매기지 않고 그대로 잣대로 쓴다
    prompt = build_prompt(request, looks, refs, kind, bench, fixed)
    # 리뷰 한 번은 보통 1~2분이다. 멈춘 호출을 7분 기다리고 실패하면 앞의 디자이너 작업(수십 분)이 함께 버려진다 (실험: 브랜드 리뷰가 한 번
    # 멈춰 17분의 작업을 잃었고 같은 리뷰를 다시 돌리니 44초에 끝났다) — 짧게 기다리고 한 번 더 시도한다
    out = {}
    for _ in range(2):
        out = review._run(settings, run_, prompt, timeout=REVIEW_TIMEOUT)
        if not out.get("timeout"):
            break
    # review._run 은 코드 리뷰 결과(findings)를 읽는다 — 디자인 리뷰는 원문을 다시 읽어야 해서 원문을 함께 받게 했다
    text = out.get("text") or ""
    found = parse(text, kind)
    if found is None:
        return {"ok": False, "error": out.get("error") or "디자인 리뷰 결과를 읽지 못함 (결과 JSON 이 없다)", "cost_usd": out.get("cost_usd", 0)}
    scored = (fixed or parse_bench(text, kind)) if bench else []
    bar = bar_of(scored)
    for x in found:
        x["bar"] = bar
    return {"ok": True, "looks": found, "bench": scored, "bar": bar, "cost_usd": out.get("cost_usd", 0)}
