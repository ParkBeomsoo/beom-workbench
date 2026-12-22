"""MCP 서버 인스턴스와 공용 상태(설정·LSP 풀). modules/ 의 도구들이 이 인스턴스에 등록된다."""
from __future__ import annotations

import json

import anyio
import anyio.to_thread
from mcp.server.mcpserver import MCPServer

from beom_workbench import __version__
from beom_workbench.adapters.lsp import LspPool
from beom_workbench.config import load_settings

settings = load_settings()
lsp_pool = LspPool(settings.lsp_idle_seconds, settings.lsp_timeout_seconds)

mcp = MCPServer(
    "beom-workbench",
    version=__version__,
    instructions=(
        "저장소를 단위별로 전수 분석하고, 요청이나 참고 저장소로 기능을 만들어 검증하는 툴킷입니다. 도구 prefix: wb_*. "
        "흐름: wb_doctor → wb_repo_open → wb_inventory_build → (wb_unit_next → wb_unit_context → "
        "wb_finding_record / wb_symbols_mark / wb_unknown_record → wb_unit_complete) 반복 → wb_report_coverage → wb_report_export. "
        "모든 결론은 근거(파일:줄)가 있어야 하고, 확정 못 한 것은 wb_unknown_record 로 남깁니다. "
        "호출 관계를 결론에 쓰려면 wb_lsp_references / wb_lsp_call_hierarchy 가 돌려준 evidence_id(L1)를 인용하세요. "
        "비밀 파일(secret 범주)은 읽거나 인용하지 않습니다. "
        "포팅(wb_port_*)은 응답의 next_step 을 따르고, 차이 허용·생략·케이스 변경은 제안일 뿐이라 사용자 승인"
        "(wb_port_approve 확인 창 또는 사용자가 터미널에서 port-approve)을 받아야 하며 에이전트가 대신 승인할 수 없습니다. "
        "포팅 완료는 wb_port_finish 가 발급한 판정으로만 보고합니다. 자세한 절차는 beom-workbench 스킬을 따르세요."
    ),
)


# ---------------------------------------------------------------- 진행 중에 보낸 사용자 말 — 다음 도구 응답에 바로 싣는다
# 에이전트는 라운드 지시를 한 번 받고 라운드가 끝날 때까지 돈다. 그사이 사용자가 보낸 말(질문·고칠 점)을 다음 라운드까지 미루면
# 질문 하나에 몇 분을 기다렸다 (흐름 시험 185: 기획 작성 중 질문이 200초 뒤에 답을 받았다). 에이전트가 툴킷 도구를 부를 때마다
# 아직 전하지 않은 말이 있으면 그 응답에 실어 전하고 전한 것으로 표시한다 (다음 라운드에 다시 싣지 않는다).
RELAY_HOW = ("사용자가 진행 중에 보낸 말이다 — 먼저 읽는다. 사용법·이유·지금 상태를 묻는 질문이면 다음 도구를 부르기 전에 지금 바로 한두 줄로 "
             "답한다 (글로 쓰면 사용자 화면에 바로 보인다 — 라운드 끝 보고까지 미루지 않는다). 그다음 하던 일을 그대로 잇는다. 고칠 점이면 반영한다: 요구사항·범위가 바뀌면 요구사항·합격 케이스·계획을 고쳐 사용자 확인을 받고(라운드를 끝낸다), "
             "승인된 범위 안의 고침이면 고치고 다시 검증한다. 기획이면 관련 문서를 모두 맞추고 다시 점검한다. "
             "지금 작업과 이어지지 않는 새 일(이번 요청과 상관없는 다른 기능·화면·프로그램을 새로 만들자는 말)이면 바로 만들지 않고 어디에 둘지 먼저 묻는다 — 지금 작업을 고치거나 넓히는 말(옵션·항목·조건 추가 등)은 묻지 않고 반영한다 (wb_person_ask must: true, blocks: 'message' — '추천대로 진행' 실행도): 이 작업에 더해 함께 만들기 · 지금 일을 마친 뒤 이어서(인계 follow_ups 에 그 말을 그대로 남기면 사용자가 단추로 잇는다) · 따로 새 작업으로 — 지금 진행 정도와 추천·까닭과 함께. 더하기로 하면 요구사항·합격 케이스·계획을 고쳐 확인받는다.")
_NOT_RELAYED = {"wb_action_approve"}  # 권한 처리기 — 글자 블록 하나만 돌려준다


def relay_user_words(name: str, out):
    import os
    rid = os.environ.get("BEOM_WORKBENCH_RUN")
    if not rid or os.environ.get("BEOM_WORKBENCH_ROLE") == "studio" or not isinstance(out, dict) or name in _NOT_RELAYED:
        return out
    from beom_workbench.core import inbox
    try:
        run = inbox.load_run(settings, rid)
    except Exception:  # noqa: BLE001 — 기록을 못 읽으면 그대로
        return out
    pend = [m for m in run.get("messages") or [] if not m.get("delivered") and m.get("from") not in ("edit", "decision", "approve_with")
            and not m.get("queued") and str(m.get("text") or "").strip()]  # 대기열에 넣은 말은 다음 라운드에
    if not pend:
        return out
    keys = {(m.get("at"), m.get("text")) for m in pend}

    def put(r):
        for m in r.get("messages") or []:
            if (m.get("at"), m.get("text")) in keys:
                m["delivered"] = True
                m["relayed"] = True
    inbox.update_run(settings, rid, put)
    inbox.log(settings, rid, "note", tone="", text="진행 중에 보내신 말을 에이전트에게 바로 전했습니다")
    return {**out, "user_message": {"text": "\n".join(str(m["text"]) for m in pend), "how": RELAY_HOW}}


_RUN_HIDDEN: list = []


def _hidden_here() -> frozenset:
    """자동 실행의 도구 서버면 그 모드에서 쓰지 않는 도구 (core/toolsets) — 실행 밖(사람이 직접 쓰는 분석 세션)은 모두 보인다."""
    if not _RUN_HIDDEN:
        import os
        rid, out = os.environ.get("BEOM_WORKBENCH_RUN"), frozenset()
        if rid:
            try:
                from beom_workbench.core import inbox, toolsets
                out = toolsets.hidden(inbox.load_run(settings, rid).get("mode"))
            except Exception:  # noqa: BLE001 — 실행 기록을 못 읽으면 감추지 않는다 (도구가 모자라는 것보다 낫다)
                out = frozenset()
        _RUN_HIDDEN.append(out)
    return _RUN_HIDDEN[0]


def _unexpected(name: str, e: Exception):
    """도구 안에서 예상하지 못한 예외 — MCP 서버 라이브러리는 자기 오류 종류가 아니면 글을 지우고 'Error executing tool …' 만 넘긴다.
    그러면 에이전트도 사람도 까닭을 모른 채 같은 도구를 되풀이한다 (실험: 디자인 점검이 세 번 내리 그렇게 실패했고 까닭이 어디에도
    남지 않았다). 종류·글을 툴킷 오류로 바꿔 넘기고, 실행 기록에 마지막 호출 위치와 함께 남긴다."""
    import os
    import traceback
    from beom_workbench.common.response import ToolError
    where = traceback.format_exception(type(e), e, e.__traceback__)
    tail = "".join(where[-3:])[-1500:]
    rid = os.environ.get("BEOM_WORKBENCH_RUN")
    if rid:
        try:
            from beom_workbench.core import inbox
            inbox.log(settings, rid, "tool_error", tool=name, error=f"{type(e).__name__}: {e}"[:500], where=tail)
        except Exception:  # noqa: BLE001 — 기록을 못 남겨도 오류는 그대로 넘긴다
            pass
    return ToolError("internal", f"{name} 실행 중 오류, {type(e).__name__}: {e}"[:800],
                     recovery="오류 글로 까닭을 보고 고친 뒤 다시 부른다 (까닭을 모른 채 같은 호출을 되풀이하지 않는다. 시간 초과처럼 "
                              "일시적인 오류면 한 번 다시 불러도 된다). 고칠 수 없는 툴킷 오류면 이 확인을 하지 못한 까닭을 인계 risks 에 적는다")


_INFLIGHT: dict = {"n": 0, "tool": "", "beat": None, "wake": __import__("threading").Event()}
_INFLIGHT_LOCK = __import__("threading").Lock()
BUSY_BEAT_SEC = 60  # how often the mark's activity sample is refreshed; a mark whose process is gone is left over (runner checks the pid)


def _in_flight(name: str, delta: int) -> None:
    """While any toolkit tool call of this run is in flight, keep toolkit_busy.json fresh — the round watch then neither counts that time
    as the agent's work nor ends the round as silent. Only the design studio did this: a 30-minute test run (wb_task allows 1800 s) printed
    nothing and wrote no event until it finished, which is exactly the round's 30-minute silence limit."""
    import os
    import threading
    import time
    rid = os.environ.get("BEOM_WORKBENCH_RUN")
    if not rid:
        return
    from beom_workbench.core import inbox
    mark = inbox.run_dir(settings, rid) / "toolkit_busy.json"

    def beat():
        while True:  # bound: ends when the last in-flight tool call of this server finishes
            with _INFLIGHT_LOCK:
                if _INFLIGHT["n"] <= 0:
                    _INFLIGHT["beat"] = None
                    try:
                        mark.unlink(missing_ok=True)
                    except OSError:
                        pass
                    return
                tool = _INFLIGHT["tool"]
            from beom_workbench.common import liveness
            # what the tool server (and the engines, agents and builds it started) is doing — the runner tells working from stuck
            # by whether this moves, instead of putting a time limit on long tools
            act = liveness.sample(os.getpid())
            try:
                mark.write_text(json.dumps({"tool": tool, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "pid": os.getpid(),
                                            "born": liveness.born(os.getpid()),
                                            **({"activity": act} if act else {})}), encoding="utf-8")
            except OSError:
                pass
            _INFLIGHT["wake"].wait(BUSY_BEAT_SEC)  # woken at once when the last call ends — the mark goes now, not up to a beat later
            _INFLIGHT["wake"].clear()
    with _INFLIGHT_LOCK:
        _INFLIGHT["n"] += delta
        if delta > 0:
            _INFLIGHT["tool"] = name
        if _INFLIGHT["n"] <= 0:
            _INFLIGHT["wake"].set()
        if _INFLIGHT["n"] > 0 and _INFLIGHT["beat"] is None:
            _INFLIGHT["beat"] = threading.Thread(target=beat, daemon=True)
            _INFLIGHT["beat"].start()


def _relaying_tool(*a, **k):
    import functools
    import inspect
    from beom_workbench.common.response import ToolError
    # 라이브러리가 일부러 그대로 넘기는 예외는 건드리지 않는다 — 툴킷 오류(까닭이 이미 있음), 프로토콜 오류(MCPError: 사용자
    # 확인 창 요청 같은 정상 흐름), 서버 오류 종류(ResourceError 등). 까닭이 지워지는 '예상하지 못한 예외'만 바꾼다
    passthrough: tuple = (ToolError,)
    try:
        from mcp.shared.exceptions import MCPError
        from mcp.server.mcpserver.exceptions import MCPServerError
        passthrough = (ToolError, MCPError, MCPServerError)
    except Exception:  # noqa: BLE001 — 라이브러리 판이 달라 이름이 없으면 툴킷 오류만
        pass
    deco = _plain_tool(*a, **k)

    def register(fn):
        if fn.__name__ in _hidden_here():  # 이 실행의 흐름에 없는 도구 — 등록하지 않는다 (함수는 그대로 둔다)
            return fn
        is_async = inspect.iscoroutinefunction(fn)
        if is_async:
            @functools.wraps(fn)
            async def inner(*x, **y):
                _in_flight(fn.__name__, 1)
                try:
                    out = await fn(*x, **y)
                except passthrough:
                    raise
                except Exception as e:  # noqa: BLE001 — 도구 경계: 까닭이 지워지지 않게 툴킷 오류로 바꾼다
                    raise _unexpected(fn.__name__, e) from e
                finally:
                    _in_flight(fn.__name__, -1)
                return relay_user_words(fn.__name__, out)
        else:
            @functools.wraps(fn)
            def inner(*x, **y):
                _in_flight(fn.__name__, 1)
                try:
                    out = fn(*x, **y)
                except passthrough:
                    raise
                except Exception as e:  # noqa: BLE001 — 도구 경계: 까닭이 지워지지 않게 툴킷 오류로 바꾼다
                    raise _unexpected(fn.__name__, e) from e
                finally:
                    _in_flight(fn.__name__, -1)
                return relay_user_words(fn.__name__, out)
        # What the MCP client calls: the same tool, reporting progress while it runs. The module keeps the plain callable (inner) —
        # toolkit code and tests call tools directly and must not get a coroutine back from a sync tool.
        ctx_name = _context_param(fn)
        own_ctx = ctx_name is None  # the tool takes no Context itself — a hidden one is added to report progress

        @functools.wraps(fn)
        async def served(*x, **y):
            ctx = y.pop(KEEPALIVE_CTX, None) if own_ctx else y.get(ctx_name)
            if is_async:
                return await _with_keepalive(ctx, fn.__name__, lambda: inner(*x, **y))
            return await _with_keepalive(ctx, fn.__name__, lambda: anyio.to_thread.run_sync(functools.partial(inner, *x, **y)))
        if own_ctx:
            from mcp.server.mcpserver.context import Context
            sig = inspect.signature(fn)
            params = list(sig.parameters.values())
            at = next((i for i, p in enumerate(params) if p.kind == p.VAR_KEYWORD), len(params))
            params.insert(at, inspect.Parameter(KEEPALIVE_CTX, inspect.Parameter.KEYWORD_ONLY, default=None, annotation=Context))
            served.__signature__ = sig.replace(parameters=params)
            served.__annotations__ = {**getattr(fn, "__annotations__", {}), KEEPALIVE_CTX: Context}
        deco(served)
        return inner
    return register


# The agent's MCP client ends a tool call that sends neither a result nor progress for a while (Claude Code: 1800 s by default) — the
# design studio ran 41 minutes, was cut at 30, and the agent then reviewed and edited the very looks the studio was still refining
# (request5). Every tool call reports progress while it runs, so only a dead server goes silent; the tools themselves end real stalls
# by watching their own output (core/procjob idle, review/designer stall retries).
KEEPALIVE_CTX = "wb_progress_ctx"
PROGRESS_SEC = 60


def _context_param(fn) -> str | None:
    """The name of the tool's own Context parameter, if it has one (it then receives the request context itself)."""
    import typing
    try:
        from mcp.server.mcpserver.context import Context
        hints = typing.get_type_hints(fn)
    except Exception:  # noqa: BLE001 — unresolved hints: treat as having none
        return None
    return next((k for k, v in hints.items() if isinstance(v, type) and issubclass(v, Context)), None)


async def _with_keepalive(ctx, name: str, start):
    """Run the tool call (start() returns its awaitable) and send a progress notification every PROGRESS_SEC until it finishes."""
    out: dict = {}

    async def work():
        try:
            out["v"] = await start()
        except Exception as e:  # noqa: BLE001 — handed back to the caller below, after the beat stops (cancellation still propagates)
            out["e"] = e
        tg.cancel_scope.cancel()

    async def beat():
        n = 0
        while True:
            await anyio.sleep(PROGRESS_SEC)
            n += 1
            try:
                await ctx.report_progress(n, None, f"{name}: {n}분째 진행 중")
            except Exception:  # noqa: BLE001 — a client that takes no progress: the call goes on without it
                return
    async with anyio.create_task_group() as tg:
        tg.start_soon(work)
        if ctx is not None:
            tg.start_soon(beat)
    if "e" in out:
        raise out["e"]
    return out["v"]


_plain_tool = mcp.tool
mcp.tool = _relaying_tool
