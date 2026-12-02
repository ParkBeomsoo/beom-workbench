"""사람 결정의 무결성 — 에이전트가 앱을 거치지 않고 승인·규칙을 바꾸면 알아채고 되돌린 뒤 멈춘다.

에이전트는 사용자와 같은 계정으로 돌아서, 테스트·빌드 명령으로 자기가 쓴 코드를 실행하면 툴킷 기록 파일(run.json, 원장)에 직접
쓸 수 있다. 서명·암호로는 막을 수 없다 (같은 계정이면 열쇠도 읽는다). 그래서 앱(실행기와 같은 프로세스)을 유일한 권한자로 둔다:

- 앱이 사람의 결정을 기록할 때(승인·계획 승인·규칙 바꾸기·항상 허용·수락) 이 프로세스의 메모리에 남긴다 (`record`).
- 라운드 앞에 사람 결정 상태를 찍어 두고(`snapshot`), 라운드 뒤에 바뀐 것 중 앱이 하지 않은 것을 찾는다(`changes`).
- 찾으면 계획 승인·규칙·수락은 찍어 둔 값으로 되돌리고, 실행을 멈춘 채 사용자가 확인할 때까지 다시 돌지 않는다.

OS 샌드박스(Codex 의 workspace-write, macOS·Linux 의 Claude Code 샌드박스)가 1차 방어이고, 이것은 샌드박스가 없는 경로
(Windows 의 Claude Code, 툴킷 도구 서버가 대신 돌리는 검증 명령)까지 덮는 2차 방어다. 실행기가 앱 밖(CLI)에서 돌면 앱의 기록을
볼 수 없어 쓰지 않는다.
"""
from __future__ import annotations

import threading
import time

from beom_workbench.core import inbox

IN_APP = {"on": False}            # 앱(브리지)이 켜져 있고 실행기가 같은 프로세스에서 돈다
_ACTIONS: dict[str, list[tuple[str, float]]] = {}
_LOCK = threading.Lock()


def enable() -> None:
    IN_APP["on"] = True


def record(run_id: str, kind: str) -> None:
    """앱이 사람의 결정을 기록했다 — kind: reviews · plan · policy · accept."""
    with _LOCK:
        _ACTIONS.setdefault(run_id, []).append((kind, time.time()))
        _ACTIONS[run_id] = _ACTIONS[run_id][-2000:]  # 카드 답도 남긴다 — 긴 실행에서 앞 기록이 밀려나지 않게


def _done_since(run_id: str, kind: str, since: float) -> bool:
    with _LOCK:
        return any(k == kind and t >= since - 1 for k, t in _ACTIONS.get(run_id, []))


def _forged_answers(settings, run_id: str, since: float) -> list[str]:
    """찍어 둔 뒤 받아 간 카드 답 중 앱이 쓰지 않은 것 — 카드 번호들 (시간 초과로 닫힌 카드는 사람 답이 아니라 뺀다)."""
    from datetime import datetime
    out = []
    for e in inbox.events(settings, run_id)[0]:
        if e.get("kind") != "answer":
            continue
        # 사람 답이 아닌 것은 툴킷 코드가 남긴 표시(via)로만 가른다 — 답 내용(timeout·by_rule)은 답 파일을 쓴 쪽이 정하므로 믿지 않는다.
        # 시간 초과로 닫힌 카드만 via="timeout" (그 답은 거절로 쓰인다). 규칙으로 거둔 카드는 답 이벤트를 남기지 않는다 (withdrawn)
        if e.get("via") == "timeout":
            continue
        try:
            at = datetime.fromisoformat(str(e.get("at"))).timestamp()
        except ValueError:
            continue
        rid = str(e.get("id") or "")
        if at >= since - 1 and rid and not _done_since(run_id, f"answer:{rid}", 0):
            out.append(rid)
    return out


def _approvals(settings, run: dict) -> int | None:
    if not (run.get("project_id") and run.get("port_id")):
        return None
    try:
        from beom_workbench.core import project
        conn, _ = project.load(settings, run["project_id"])
        return conn.execute("SELECT COUNT(*) FROM port_log WHERE port_id = ? AND action IN ('approve', 'license_ack')", (run["port_id"],)).fetchone()[0]
    except Exception:  # noqa: BLE001 — 원장이 아직 없으면 비교하지 않는다
        return None


def snapshot(settings, run: dict) -> dict:
    plan = run.get("plan") or {}
    return {"at": time.time(), "plan_approved": bool(plan.get("approved")), "plan_approved_at": plan.get("approved_at"),
            "policy": dict(run.get("policy") or {}), "accepted": bool(run.get("accepted")), "cmd_rules": list(run.get("cmd_rules") or []),
            "port_id": run.get("port_id"), "approvals": _approvals(settings, run),
            "shared_approved": sorted(run.get("shared_approved") or []), "always_allow": sorted(run.get("always_allow") or []),
            "existing_approved": sorted(run.get("existing_approved") or []),
            "existing_approved_plan": dict(run.get("existing_approved_plan") or {})}


def changes(settings, run_id: str, snap: dict) -> list[str]:
    """찍어 둔 뒤 앱을 거치지 않고 바뀐 사람 결정 — 사람이 읽는 문장 목록 (없으면 빈 목록)."""
    run = inbox.load_run(settings, run_id)
    since, out = snap["at"], []
    plan = run.get("plan") or {}
    if plan.get("approved") and not snap["plan_approved"] and not _done_since(run_id, "plan", since):
        out.append("계획이 앱 밖에서 '승인됨'으로 바뀌었습니다")
    strict = inbox.STRICTNESS
    loosened = [k for k, v in (run.get("policy") or {}).items()
                if strict.get(v, 1) < strict.get(snap["policy"].get(k, "ask"), 1)]
    if loosened and not _done_since(run_id, "policy", since):
        out.append(f"권한 규칙이 앱 밖에서 느슨해졌습니다 ({', '.join(inbox.KINDS.get(k, k) for k in loosened)})")
    always = sorted(set(run.get("always_allow") or []) - set(snap.get("always_allow") or []))
    if always and not _done_since(run_id, "policy", since):
        out.append(f"권한 규칙이 앱 밖에서 느슨해졌습니다 ('항상' {', '.join(inbox.KINDS.get(k, k) for k in always)})")
    added = [x for x in (run.get("cmd_rules") or []) if x not in (snap.get("cmd_rules") or [])]
    if added and not _done_since(run_id, "policy", since):
        out.append(f"명령 허락('이 명령은 항상')이 앱 밖에서 추가됐습니다 ({', '.join(added[:3])})")
    grown = sorted(set(run.get("shared_approved") or []) - set(snap.get("shared_approved") or []))
    if grown and not _done_since(run_id, "shared", since) and not _done_since(run_id, "plan", since):
        out.append(f"공통 부품 승인이 앱 밖에서 추가됐습니다 ({', '.join(grown[:3])})")
    # 허락 목록이 는 것, 그리고 어느 계획 아래 허락인지가 바뀐 것 — 뒤의 것을 바꾸면 앞 계획 때 허락이 지금 계획의 허락이 된다
    moved = {k for k, v in (run.get("existing_approved_plan") or {}).items() if (snap.get("existing_approved_plan") or {}).get(k) != v}
    more = sorted(set(run.get("existing_approved") or []) - set(snap.get("existing_approved") or []) | moved)
    if more and not _done_since(run_id, "shared", since):  # 계획에 없던 기존 파일 허락도 카드 답(앱)으로만 생긴다
        out.append(f"계획에 없던 기존 파일 수정 허락이 앱 밖에서 추가됐습니다 ({', '.join(more[:3])})")
    if run.get("accepted") and not snap["accepted"] and not _done_since(run_id, "accept", since):
        out.append("인수인계가 앱 밖에서 '수락'으로 바뀌었습니다")
    forged = _forged_answers(settings, run_id, since)
    if forged:
        # 카드 답(권한 허용·질문 답)은 앱만 쓴다 — 에이전트가 답 파일을 직접 쓰면 자기 카드에 스스로 '허용'할 수 있다 (push·DB 쓰기 등)
        out.append(f"카드 답 {len(forged)}건이 앱 밖에서 기록됐습니다 ({', '.join(forged[:3])})")
    if snap["approvals"] is not None and run.get("port_id") == snap["port_id"]:
        now = _approvals(settings, run)
        if now is not None and now > snap["approvals"] and not _done_since(run_id, "reviews", since):
            out.append(f"사람 확인(기준 승인·라이선스) {now - snap['approvals']}건이 앱 밖에서 기록됐습니다")
    return out


def restore(settings, run_id: str, snap: dict, found: list[str]) -> None:
    """되돌릴 수 있는 것(계획 승인·규칙·수락)은 찍어 둔 값으로, 실행은 멈춤 — 사용자가 확인하기 전에는 다시 돌지 않는다."""
    hit = lambda word: any(f.startswith(word) for f in found)  # noqa: E731 — 잡힌 것만 되돌린다 (같은 라운드에 앱에서 바꾼 것은 그대로)

    def put(r):
        plan = r.get("plan") or {}
        if hit("계획이") and plan and not snap["plan_approved"]:
            plan["approved"] = False
            plan.pop("approved_at", None)
            plan.pop("approved_by", None)
        if hit("권한 규칙"):
            strict = inbox.STRICTNESS
            for k, v in list((r.get("policy") or {}).items()):
                old = snap["policy"].get(k, "ask")
                if strict.get(v, 1) < strict.get(old, 1):  # 느슨해진 것만 — 더 엄격해진 것은 그대로
                    r["policy"][k] = old
            r["always_allow"] = list(snap.get("always_allow") or [])
        if hit("명령 허락"):
            r["cmd_rules"] = [x for x in (r.get("cmd_rules") or []) if x in (snap.get("cmd_rules") or [])]
        if hit("계획에 없던 기존 파일"):
            r["existing_approved"] = list(snap.get("existing_approved") or [])
            r["existing_approved_plan"] = dict(snap.get("existing_approved_plan") or {})
        if hit("공통 부품"):
            r["shared_approved"] = list(snap.get("shared_approved") or [])
        if hit("인수인계") and not snap["accepted"]:
            r["accepted"] = False
            r.pop("accepted_at", None)
        r["tampered"] = {"at": inbox._now(), "what": found}
        r["status"] = "stopped"

    inbox.update_run(settings, run_id, put)
    inbox.log(settings, run_id, "tampered", what=found)
