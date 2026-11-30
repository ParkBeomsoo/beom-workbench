"""사용자가 정하는 규칙 — 저장소의 규칙(이름 사전·업무 문서 등)이 이번 작업에 맞는지는 사용자가 정한다.

툴킷이 규칙을 강제하지 않는다. 규칙이 있다는 사실을 계획 카드의 결정(또는 질문 카드)으로 보여 주고 "이런 규칙이 있는데 이렇게 할까요?"라고
묻는다. 선택지는 툴킷이 정한 문구라 고른 결과를 문구 그대로 견주어 읽고(글의 뜻을 짐작하지 않는다), 그 규칙에 기대는 점검은 고른 답을 따른다.
에이전트가 미리 물었으면(wb_person_ask 의 질문에 rule 칸) 그 답이 카드에 그대로 실리고, 사용자는 카드에서 바꿀 수 있다.
"""
from __future__ import annotations

RULES: dict[str, dict] = {
    "naming": {
        "topic": "이름 사전",
        "question": "저장소에 이름 사전(용어·단어 사전)이 있습니다 — 새로 짓는 이름(파일·함수·변수·컬럼·화면 문구)에 이 사전을 따를까요?",
        "labels": {"follow_add": "사전 약어로 짓고, 사전에 없는 단어는 사전에 더한다",
                   "follow": "사전 약어로 짓고, 사전은 고치지 않는다 (새 단어는 인계에)",
                   "free": "이번 작업은 사전을 따르지 않는다"},
        "default": "follow_add",
        "why": "저장소가 정해 둔 이름 규칙이라 따르는 편이 기존 코드와 맞는다 — 이번 작업에 맞지 않으면 바꾼다",
    },
    "policy_docs": {
        "topic": "업무 문서 반영",
        "question": "이번 작업의 결정이 저장소의 업무·운영 문서와 다르거나 그 문서에 없는 규칙을 더합니다 — 그 문서도 고칠까요?",
        "labels": {"update": "그 문서에도 이번 결정을 반영한다", "note": "문서는 그대로 두고 인계에 적는다"},
        "default": "note",
        "why": "업무 문서는 사람이 정하는 규칙이라 고치기 전에 묻는다",
    },
    "mockups": {
        "topic": "디자인 시안",
        "question": "새로 만드는 화면은 방향이 다른 시안 2~3개를 먼저 보고 고르는 것이 기본입니다 — 이번에는 어떻게 할까요?",
        "labels": {"show": "시안 2~3개를 먼저 보고 고른다", "skip": "시안 없이 추천 방향으로 바로 만든다"},
        "default": "show",
        "why": "고른 방향으로 만들면 다시 만드는 일이 준다 — 빨리 보는 것이 더 중요하면 건너뛴다",
    },
    "project_tests": {
        "topic": "프로젝트 테스트",
        "question": "이번 변경을 확인하는 테스트를 저장소의 테스트 방식대로 남길까요? (툴킷의 합격 확인은 따로 하고, 저장소에는 남지 않습니다)",
        "labels": {"add": "저장소 방식대로 테스트를 남긴다", "skip": "테스트 파일은 남기지 않는다 (합격 확인으로만)"},
        "default": "add",
        "why": "나중에 다시 돌려 볼 수 있는 확인은 저장소의 테스트뿐이다",
    },
    "lockfile": {
        "topic": "잠금 파일",
        "question": "의존성 버전을 고정하는 잠금 파일이 .gitignore 에 걸려 커밋되지 않습니다 — 커밋할까요?",
        "labels": {"commit": "잠금 파일을 커밋한다 (.gitignore 에서 뺀다)", "ignore": "지금처럼 커밋하지 않는다"},
        "default": "commit",
        "why": "앱은 보통 잠금 파일을 커밋해 같은 버전으로 설치되게 한다 — 라이브러리는 일부러 빼기도 한다",
    },
    "layout": {
        "topic": "폴더 구조",
        "question": "새 프로젝트의 파일 배치가 그 언어의 흔한 구조와 다릅니다 — 어떻게 할까요?",
        "labels": {"standard": "흔한 구조로 바꾼다", "keep": "계획한 배치 그대로 간다"},
        "default": "standard",
        "why": "흔한 구조면 다른 사람과 도구가 바로 알아본다",
    },
    "language": {
        "topic": "글의 말",
        "question": "사용자 지침은 저장소 글(코드 주석·README)을 다른 말로 쓰라고 하는데, 이 저장소는 이미 다른 말로 쓰여 있습니다 — 어느 쪽으로 쓸까요?",
        "labels": {"existing": "저장소에 이미 쓰인 말을 따른다", "guide": "사용자 지침의 말을 따른다"},
        "default": "existing",
        "why": "한 파일·저장소 안에서 말이 섞이면 읽기 어렵다",
    },
}


def labels(key: str) -> list[str]:
    return list(RULES[key]["labels"].values())


def key_of(rule: str, label) -> str | None:
    """고른 문구 → 선택 키 (툴킷이 정한 문구만 — 그 밖의 글은 None)."""
    want = str(label or "").strip()
    return next((k for k, v in RULES.get(rule, {}).get("labels", {}).items() if v == want), None)


def decision(rule: str, key: str, user: bool = False, why: str = "") -> dict:
    """계획 카드에 실을 결정 — 고른 것(choice)과 나머지 선택지."""
    r = RULES[rule]
    lab = r["labels"]
    d = {"topic": r["topic"], "choice": lab[key], "options": [v for k, v in lab.items() if k != key],
         "why": why or r["why"], "kind": "rule:" + rule}
    if user:
        d["changed_by_user"] = True
    return d


def choice(run: dict, rule: str) -> str:
    """지금 정해진 선택 — 계획 카드의 결정(사용자가 바꾼 것 포함) → 질문 카드의 답 → 기본값."""
    for d in (run.get("plan") or {}).get("decisions") or []:
        if d.get("kind") == "rule:" + rule:
            k = key_of(rule, d.get("choice"))
            if k:
                return k
    said = (run.get("rule_choices") or {}).get(rule)
    return said if _valid(rule, said) else RULES[rule]["default"]


def _valid(rule: str, key) -> bool:
    return key in RULES.get(rule, {}).get("labels", {})


def answered(run: dict, rule: str) -> str | None:
    """질문 카드로 사용자가 고른 선택 (없으면 None)."""
    said = (run.get("rule_choices") or {}).get(rule)
    return said if _valid(rule, said) else None
