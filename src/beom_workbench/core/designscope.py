"""디자인 범위 — 기존 화면이 있는 제품에서 디자인을 어디까지 바꾸는가.

기능을 더하는 요청이면 기존 디자인을 따르고(새 화면은 기존 화면처럼), 디자인을 바꾸라는 요청이면 '느낌만'(배치·부품·문구는 두고
디자인 토큰만)과 '다시 디자인'(기능·문구·데이터는 두고 모습을 새로)이 하는 일이 다르다.

범위는 글을 읽어 짐작하지 않는다 — 에이전트가 계획의 design_scope 칸(keep·restyle·redesign)에 적고, 사용자가 계획 카드에서 고른다.
카드의 선택지는 툴킷이 정한 세 문구(SCOPE_LABELS)뿐이라 고른 결과는 문구를 그대로 견주어 읽는다. 계획 전에는 에이전트가 wb_scope 의
design 으로 알린 것을 쓴다 — 요청 글의 낱말로 짐작하지 않는다.
"""
from __future__ import annotations

SCOPES = ("keep", "restyle", "redesign")
SCOPE_TOPIC_LABEL = "디자인 범위"
SCOPE_KEEP, SCOPE_RESTYLE, SCOPE_REDESIGN = "기존 디자인 그대로", "기존 구조에 느낌만 바꿈", "새 방향으로 다시 디자인"
SCOPE_LABELS = {"keep": SCOPE_KEEP, "restyle": SCOPE_RESTYLE, "redesign": SCOPE_REDESIGN}
_BY_LABEL = {v: k for k, v in SCOPE_LABELS.items()}


def normalize(value) -> str | None:
    """design_scope 칸의 값 — 'keep'·'restyle'·'redesign' 또는 카드 문구 그대로. 그 밖의 값은 None (짐작하지 않는다)."""
    v = str(value or "").strip()
    if v.lower() in SCOPES:
        return v.lower()
    return _BY_LABEL.get(v)


def scope_of(choice: str) -> str | None:
    """카드에서 고른 선택지 → 범위. 선택지는 툴킷이 정한 세 문구라 그대로 견준다."""
    return _BY_LABEL.get(str(choice or "").strip())


def scope_decision(scope: str, why: str = "") -> dict:
    """계획 카드에 보일 '디자인 범위' 결정 — 선택지는 툴킷이 정한 세 문구 (사용자가 고르면 그 문구가 choice 가 된다)."""
    return {"topic": SCOPE_TOPIC_LABEL, "choice": SCOPE_LABELS[scope], "options": [SCOPE_LABELS[s] for s in SCOPES if s != scope],
            "why": str(why or "").strip()[:300], "kind": "design_scope"}


def design_scope(run: dict) -> str | None:
    """계획에서 정한 디자인 범위 — 'keep'·'restyle'·'redesign' (정하지 않았으면 None). 사용자가 카드에서 바꾼 결정이 먼저다."""
    plan = run.get("plan") or {}
    for d in plan.get("decisions") or []:
        if d.get("kind") == "design_scope" or str(d.get("topic", "")).strip() == SCOPE_TOPIC_LABEL:
            got = scope_of(d.get("choice"))
            if got:
                return got
    return normalize(plan.get("design_scope"))
