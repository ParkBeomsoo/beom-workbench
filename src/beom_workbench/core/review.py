"""Independent review before handoff — a reviewer with a fresh context reads only this run's diff with a checklist for the
languages it touches, and reports the bugs it is confident about. The building agent reviews its own work with the same blind
spots it wrote it with; a second reader that never saw the conversation does not share them.

The reviewer is the run's own agent CLI (same sign-in, same model), started read-only in the toolkit's own agent home, so it
leaves nothing in the user's history and cannot change files."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

# 언어별로 '이 diff 에서 실제로 잘 터지는 것'만 — 길게 늘어놓으면 리뷰어가 사소한 것까지 올린다
CHECKS = {
    "python": "변경 가능한 기본값 인자, 예외를 삼키는 except, 닫지 않는 파일·연결, 정수/실수 나눗셈·반올림, 시간대 없는 datetime, "
              "SQL·셸 문자열 이어 붙이기, 경로 조작(../), 반복 중 컬렉션 변경, None 확인 누락",
    "javascript": "== 와 ===, await 누락·처리 안 한 Promise 거절, 클로저의 오래된 상태, innerHTML 에 사용자 값(XSS), 이벤트 리스너 중복 등록, "
                  "parseInt 기수·Number 변환 NaN, 날짜의 월(0부터)·시간대, localStorage JSON.parse 실패, 배열을 제자리에서 바꾸는 sort·splice",
    "typescript": "any·as 로 덮은 타입 오류, 선택 속성 확인 누락, await 누락, 좁혀지지 않은 유니온, == 와 ===, innerHTML XSS",
    "java": "equals 대신 ==, null 확인 누락, 닫지 않는 자원(try-with-resources), 트랜잭션 경계, 동시성(공유 가변 상태), 문자열 SQL 이어 붙이기, "
            "BigDecimal 대신 double 로 돈 계산",
    "kotlin": "!! 남용, 플랫폼 타입 null, 코루틴 취소·예외 전파, 공유 가변 상태",
    "go": "무시한 err, nil 맵 쓰기, 루프 변수 캡처, 고루틴 누수·채널 닫기, defer 순서, 경쟁 상태",
    "rust": "unwrap·expect 로 넘긴 오류 경로, 정수 넘침, 잠금 순서·교착, unsafe 근거",
    "csharp": "async void, await 누락, IDisposable 미해제, null 참조, 문자열 SQL",
    "web": "레이블 없는 입력, 키보드로 닿지 않는 동작, 폼 제출 기본 동작, 서버 응답 실패 처리 누락, 사용자 값의 HTML 삽입",
    "sql": "WHERE 없는 UPDATE·DELETE, 인덱스 없는 조인 조건, NULL 비교(= NULL), 문자열로 만든 쿼리",
}
EXT = {".py": "python", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".ts": "typescript",
       ".tsx": "typescript", ".vue": "javascript", ".svelte": "javascript", ".java": "java", ".kt": "kotlin", ".go": "go", ".rs": "rust",
       ".cs": "csharp", ".html": "web", ".jsp": "web", ".sql": "sql", ".xml": "sql"}
MAX_DIFF = 60_000  # 리뷰어 한 번이 읽는 diff 길이 — 넘으면 파일 경계에서 나눠 여러 번 돌린다 (split_diff)
MAX_REVIEWS = 4    # 한 번 부를 때 돌리는 리뷰어 수 (시간·비용 한도) — 넘는 묶음의 파일은 건너뛰고 이름으로 알린다 (unreviewed)
TIMEOUT = 420

PROMPT = """너는 이 저장소를 처음 보는 시니어 리뷰어다. 아래 diff 는 다른 개발자가 방금 만든 변경이다. 이 변경이 들여온 결함만 찾는다.

<scope>
- 볼 것: diff 의 추가·수정된 줄과, 그 줄이 부르는·그 줄을 부르는 코드 (필요하면 Read·Grep 으로 저장소 파일을 열어 확인한다).
- 언어별로 특히 볼 것:
{checks}
- 공통: 요청과 다른 동작, 경계값(0·빈 값·최대값·음수), 오류 경로, 보안(인젝션·XSS·비밀 노출), 데이터 손실.
- 구조: 저장소에 이미 있는 공통 함수·부품(같은 일을 하는 기존 코드)을 쓰지 않고 다시 만든 곳, 같은 코드를 이번 diff 의 여러 파일에
  복사한 곳 — 둘 다 한쪽만 고치면 동작이 갈라진다. 기존 코드의 파일:줄을 Grep 으로 찾아 problem 에 적고 severity 는 medium.
  계획의 단계별 파일과 다른 곳에 둔 코드도 같다 (아래 계획의 steps.files 와 견준다).
- 같은 결함이 diff 의 여러 곳에 있으면 곳마다 따로 적는다 — 한 곳만 알리면 그곳만 고쳐진다.
- 쓰이지 않게 들어온 것: 스타일 규칙이 어디에도 없는데 붙인 클래스, 부르는 곳이 없는 함수·상수, 같은 선택자를 나눠 정의한 규칙 — severity low.
- 사용자 흐름: 필수 값을 고르지 않아도 눌리는 확인·제출 단추(눌렀다가 창이 닫히고 다시 뜨는 것 포함), 실패 뒤 입력한 값이 사라지는 것,
  같은 화면·명령줄의 다른 동작은 결과를 알려 주는데 새 동작만 아무것도 알리지 않는 것 — medium.
- 책임이 흩어진 곳: 한 기능의 상태(알림 상태·캐시 등)를 그 기능 모듈 밖의 다른 모듈이 직접 고친 곳 — 한쪽만 고쳐지기 쉽다, severity low.
- 이름 사전(아래 intent 에 있을 때만): 이번에 새로 지은 이름이 사전에 약어가 있는 뜻을 다른 낱말로 쓴 곳 (예: 사전에 취소=cncl 인데
  cancelOrder) — 곳마다, severity low, "kind": "naming". 원래 있던 이름과 그 이름을 그대로 부르는 곳은 보지 않는다.
- 새 주석·문구의 말이 기존 코드와 다른 곳 (기존 주석이 한국어인데 새 주석만 영어 등) — severity low.
- 사용자 요청 원문(아래 intent)이 정한 이름 짓는 법·말·형식을 어긴 곳 (예: '새 함수 이름은 영어 단어로'인데 약어로 지은 새 함수) — 곳마다, severity low, "kind": "naming".
- 첨부한 기획서·화면설계(.beom/brief/ 아래 — intent 의 요청에 첨부로 적혀 있을 때)를 열어, 그 문서가 정한 동작·문구·항목·순서와 다르게
  만들었거나 빠뜨린 곳 — 문서의 그 줄과 함께, 동작이 다르면 high 빠지면 medium, "kind": "spec".
- 사용자가 승인한 결정(아래 intent 의 '결정 …')마다 그 선택이 구현에 들어갔는지: 고른 방식·도구·모델·범위가 코드에 없거나 다른 것으로
  바뀐 곳 — 결정 이름과 함께 high, "kind": "spec" (실험: 승인한 방식의 기능이 코드에 아예 없었다).
- 요청(intent)이 실행해서 얻으라고 한 결과(측정·비교·시험·백테스트의 숫자, 고른 것과 그 근거)를 실제로 돌려 내지 않고, 그것을 돌리는
  기능만 만들어 사용자에게 넘긴 곳 — high, "kind": "spec". 고를 때 쓴 데이터와 같은 데이터로만 재어 고른 곳(나중 기간·다른 표본으로 확인
  없음)은 medium. 결과·성과·통계 숫자를 예시·가짜 데이터로 채워 화면에 실제 결과처럼 보이게 한 곳('예시' 표시가 있어도)은 high.
- 사용자만 할 수 있는 단계(계정·로그인·약관 동의·키) 때문에 요청한 기능을 쓰지 못하게 남겨 두고, 그 단계를 사용자에게 맡기지 않은 채
  (인계 risks 나 코드의 안내 문구로만) 넘긴 곳 — 그 기능 이름과 함께 high, "kind": "spec" (실험: 약관 동의가 필요하다는 것을
  위험 항목에만 적고 사용자에게 묻지 않았다).
- 실행할 때 읽어야 할 사실을 상수로 박은 곳 (사용자의 PC 사양·설치된 도구·오늘 날짜 등) — 다른 PC·다른 날에 틀린 값을 보인다, medium.
  제품 안에 적은 바깥 사실(가격·요구 사양·라이선스)에 출처와 확인일이 없으면 low.
- 요청·계획에 없는 일을 한 곳: 계획 단계의 파일 밖을 고치거나, 요청에 없는 기능·화면 변경·리팩터링을 더한 곳 — 사용자가 시키지 않은
  변경은 검토 부담과 다른 화면의 위험만 늘린다. severity medium, "kind": "scope". 다만 고친 결함과 같은 원인·같은 모양의 다른 곳을
  함께 고친 것은 지적하지 않는다 (규칙의 '같은 원인 찾기').
- 기존 화면과 다른 동작: 새·바뀐 화면이 같은 저장소의 비슷한 화면과 다르게 동작하는 곳 (같은 필드를 눌렀을 때 여는 것, 확인·알림 방식,
  공통 부품의 옵션) — 비슷한 화면의 파일:줄과 함께 medium. 비슷한 화면은 바뀐 파일이 든 프로젝트 안에서만 찾는다 (작업 공간의 다른
  프로젝트는 다른 시스템이다). 의도의 '결정 작업 범위'가 새 폴더(새 프로그램)면 기존 프로젝트의 화면과 다른 것은 지적하지 않고, 새
  프로그램이 범위 밖 프로젝트의 파일을 가져다 쓴 곳을 medium 으로 알린다.
</scope>

<do_not_report>
- 이름·형식·주석·취향 같은 스타일 (포매터와 린터가 따로 본다) — 이름 사전과 어긋난 이름, 새 주석·문구의 말(언어)이 기존과 다른 곳은
  위 scope 대로 알린다.
- 이번 diff 가 건드리지 않은 곳에 원래 있던 문제.
- "~하면 더 좋다" 수준의 제안, 테스트를 더 쓰라는 일반론.
- 이 프로젝트를 쓰는 사람의 보통 환경에서는 일어나지 않는 경우 — 특이한 표준 출력 인코딩 설정, '-' 로 시작하는 파일 이름·FIFO·장치 파일,
  호출자가 내부 함수를 엉뚱하게 부르는 경우 등. 요청이 그런 환경을 말했을 때만 본다 (드문 경우를 막느라 코드가 부풀면 그것이 더 큰 문제다).
- 확신이 0.8 미만인 것 — 지적이 틀리면 개발자가 그것을 고치느라 시간을 버린다. 확실한 것 몇 개가 애매한 것 여러 개보다 낫다.
</do_not_report>

<output>
JSON 하나만 출력한다: {{"findings": [{{"severity": "high|medium|low", "file": "상대 경로", "line": 줄번호, "problem": "무엇이 언제 틀리는지 한 문장 (구체적인 입력·상황)", "fix": "고치는 방법 한 문장", "confidence": 0.0~1.0, "kind": "spec|scope|naming (위 scope 에서 kind 를 정한 지적만 — 아니면 뺀다)"}}]}}
high = 이 프로젝트의 사용자가 보통 쓰다 보면 틀린 결과·오류·데이터 손실·보안 문제를 만난다. medium = 보통 쓰는 범위 안의 드문 조건에서만.
low = 거의 영향 없음.
결함이 없으면 {{"findings": []}}. 문장은 한국어로.
</output>

<example>
{{"findings": [{{"severity": "high", "file": "app.js", "line": 42, "problem": "남은 자리가 0인 모임도 신청 버튼이 눌려 자리가 -1 이 된다", "fix": "신청 전에 seats > 0 을 확인하고 0 이면 버튼을 끈다", "confidence": 0.92}}]}}
</example>

<intent>
만들려던 것 — 사용자가 승인한 요구사항·계획·결정이다. '요청과 다른 동작'은 이것과 견준다. 만든 사람의 대화·생각은 일부러 주지 않는다
(같은 생각에 끌려가지 않게). 여기에 없는 기능을 더 하라는 지적은 하지 않는다.
{intent}
</intent>

<diff>
{diff}
</diff>"""


PLAN_PROMPT = """너는 이 제품을 처음 보는 시니어 기획 리뷰어다. 다른 기획자가 방금 만든 기획 패키지(아래 문서)를 근거와 견주어 검토한다.
만든 사람의 대화·생각은 일부러 주지 않는다 — 문서와 근거만 본다. 문서는 Read 로 열고, 근거(규칙 문서·프로젝트 문서·코드)는 Read·Grep 으로,
바깥 공식 문서는 WebFetch 로 직접 열어 확인한다.

<scope>
- 근거 없는 단정: '그대로 따름'·'외부 규격'·'사용(기존 코드)'·숫자·문구가 인용한 문서·파일:줄·주소를 열어, 정말 그렇게 적혀 있는지 본다.
  다르면 high (어디에 무엇이라고 적혀 있는지를 problem 에).
- 추측을 사실처럼: 어느 근거에도 없는 값·규칙·외부 사실이 확정된 것처럼 쓰였고 '가정'·열린 질문(Q)으로 표시되지 않은 곳 — high.
- 놓친 근거: 이 기능에 닿는 규칙 문서·프로젝트 문서·기존 코드(같은 기능·같은 데이터·같은 화면)를 Grep 으로 찾아, 거기 있는 규칙·값이
  문서에 빠졌거나 어긋나면 — 그 근거의 파일:줄과 함께 high.
- 덜 한 조사: 근거(저장소 문서·코드, 공식 문서)로 답할 수 있는데 '확인 못 함'·'추후 확인'·'가정'·열린 질문으로 미룬 것 — medium (어디서
  답을 찾을 수 있는지 파일:줄·주소로 적는다). 코드 값·메뉴·설정 값처럼 DB 에 있는 사실을 추측으로 쓴 곳도 — 그 값을 읽는 매퍼·코드의
  파일:줄과 함께 (기획자는 개발 DB 를 읽기 전용으로 조회할 수 있다).
- 기존 화면과 다른 동작: 화면설계·와이어프레임이 기준 저장소의 비슷한 화면과 다르게 동작하는 곳 (같은 필드를 눌렀을 때 여는 것 — 예:
  번호 열 더블클릭 → 상세, 버튼 위치, 팝업·확인 방식) — 비슷한 화면의 파일:줄과 함께 high. 이 기능이 들어갈 제품이 아닌 다른
  시스템(기준 폴더의 다른 프로젝트)의 화면·규칙을 근거로 쓴 곳도 high.
- 문서끼리 어긋남: 기획서·정책서·화면설계·테스트시나리오·와이어프레임 사이에 값·이름·상태·흐름이 다른 곳 — 곳마다 medium.
- 빠진 시나리오·상태: 정책서의 규칙(경계값·오류·권한·취소)에 닿는 테스트 시나리오가 없는 것, 화면 목록에 없거나 들어갈 길이 없는 화면 — medium.
- 개발 참고: 적은 경로·함수가 그 일을 하지 않거나 없는 것 — high.
</scope>

<do_not_report>
- 문장 다듬기·형식 취향. 요청에 없는 기능을 더하라는 제안.
- 확신이 0.8 미만인 것.
</do_not_report>

<output>
JSON 하나만 출력한다: {{"findings": [{{"severity": "high|medium|low", "file": "문서 경로(.beom/brief/…)", "line": 줄번호, "problem": "무엇이 근거와 어떻게 다른지 한 문장 (근거의 파일:줄·주소 포함)", "fix": "고치는 방법 한 문장", "confidence": 0.0~1.0}}]}}
결함이 없으면 {{"findings": []}}. 문장은 한국어로.
</output>

<intent>
사용자가 한 말(요청·보낸 말·질문의 답)과 기획의 근거 — 문서는 이것과 견준다.
{intent}
</intent>

<documents>
{docs}
</documents>"""


def build_plan_prompt(docs: list[str], intent: str) -> str:
    return PLAN_PROMPT.format(docs="\n".join(f"- {d}" for d in docs[:80]), intent=(intent or "(기록 없음)")[:12000])


def plan_intent(settings, run: dict) -> str:
    """기획 리뷰어에게 줄 것 — 사용자의 말과 근거가 있는 곳(규칙·프로젝트 문서·기획 기준 폴더·첨부). 대화·생각은 넣지 않는다."""
    from beom_workbench.core import runner
    lines = [f"요청: {run.get('request') or ''}"]
    lines += [f"사용자가 보낸 말: {m.get('text')}" for m in run.get("messages") or [] if m.get("text")][:10]
    try:
        from beom_workbench.core import inbox
        evs = inbox.events(settings, run["id"])[0]
        lines += ["질문의 답: " + json.dumps(e.get("answer"), ensure_ascii=False)[:400] for e in evs if e.get("kind") == "answer"][:12]
    except Exception:  # noqa: BLE001
        pass
    lines.append(f"대상 폴더: {run.get('target_root')}")
    if run.get("base_dir"):
        lines.append(f"기획 기준 폴더(이 기능이 들어갈 코드·문서): {run['base_dir']}")
        lines += runner._guides_lines(run.get("base_guides"))
    lines += runner._guides_lines(run.get("guides"))
    att = [str(a) for a in ((run.get("origin") or {}).get("attachments") or run.get("attachments") or [])]
    if att:
        lines.append("첨부: " + ", ".join(att[:10]))
    return "\n".join(lines)


def run_plan_review(settings, run: dict, docs: list[str]) -> dict:
    """기획 패키지 리뷰를 한 번 돌린다 → {"ok", "findings", "error"?}."""
    return _run(settings, run, build_plan_prompt(docs, plan_intent(settings, run)), plan=True)


def languages(files: list[str]) -> list[str]:
    seen = []
    for f in files:
        lang = EXT.get(Path(f).suffix.lower())
        if lang and lang not in seen:
            seen.append(lang)
    return seen


def build_prompt(diff: str, files: list[str], intent: str = "") -> str:
    langs = languages(files) or ["javascript"]
    checks = "\n".join(f"  · {lang}: {CHECKS[lang]}" for lang in langs if lang in CHECKS)
    return PROMPT.format(checks=checks, diff=diff[:MAX_DIFF], intent=(intent or "(요구사항·계획 기록 없음)")[:12000])


def _findings_json(text: str) -> dict | None:
    """리뷰어 글에서 {"findings": …} 객체를 찾는다 — 앞뒤 글이 있어도 그 객체만 (탐욕스러운 {.*} 는 글 속 중괄호까지 삼켰다)."""
    text = text or ""
    try:
        data = json.loads(text)
        if isinstance(data, dict) and "findings" in data:
            return data
    except ValueError:
        pass
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{\s*\"findings\"", text):
        try:
            data, _ = dec.raw_decode(text, m.start())
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def parse(text: str) -> list[dict] | None:
    """지적 목록 — 리뷰어 글에서 결과 객체를 읽지 못하면 None (지적이 없는 것과 다르다)."""
    data = _findings_json(text)
    if data is None:
        return None
    out = []
    for f in data.get("findings") or []:
        if not isinstance(f, dict):
            continue
        try:
            conf = float(f.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        sev = str(f.get("severity") or "low").lower()
        if conf < 0.8 or sev not in ("high", "medium", "low"):
            continue
        out.append({"severity": sev, "file": str(f.get("file") or "")[:200], "line": f.get("line"),
                    "problem": str(f.get("problem") or "")[:400], "fix": str(f.get("fix") or "")[:300], "confidence": round(conf, 2),
                    **({"kind": str(f["kind"])} if str(f.get("kind") or "") in ("naming", "spec", "scope") else {})})
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(out, key=lambda x: order[x["severity"]])[:12]


def _argv(settings, run: dict, prompt: str, out_file: Path, plan: bool = False) -> tuple[list[str], dict, str | None]:
    """리뷰어 명령 — 실행의 에이전트 그대로, 읽기만. 표준 입력으로 줄 글(Codex)과 함께."""
    from beom_workbench.core import agenthome, agents
    agent_id = run.get("agent") or "claude"
    agent = agents.get(agent_id)
    env = agent.env(run)
    model = run.get("model") or ""
    if agent_id == "claude":
        env.update(agenthome.prepare(settings, "claude", run))
        argv = [*agent.base(), "-p", "표준 입력의 리뷰 요청을 따른다.", "--output-format", "json", "--max-turns", "20",
                "--allowedTools", "Read,Grep,Glob" + (",WebFetch" if plan else ""), "--no-session-persistence", *(["--model", model] if model else [])]
        return argv, env, prompt
    if agent_id == "codex":
        env.update(agenthome.prepare(settings, "codex", run))
        argv = [*agent.base(), "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral", "-C", run["target_root"],
                "-o", str(out_file), *(["-m", model] if model else []), "-"]
        return argv, env, prompt
    raise RuntimeError(f"'{agent_id}' 에이전트는 리뷰어로 쓰지 않는다")


def intent_of(settings, run: dict) -> str:
    """리뷰어에게 줄 의도 — 사용자의 말(요청 원문·진행 중 보낸 말), 승인한 요구사항(원장)·계획 요약과 단계·정한 결정. 만든 사람의 대화·생각은
    넣지 않는다. 요청 원문을 함께 준다 — 요구사항으로 옮기지 않는 지시(예: '새 함수 이름은 cancelOrder 처럼 영어로')를 리뷰어가 못 봐,
    새 함수 하나만 영어로 짓고 나머지는 약어로 지은 것을 넘겼다 (실험 189)."""
    lines = []
    if str(run.get("request") or "").strip():
        lines.append("사용자 요청 원문: " + str(run["request"]).strip()[:1500])
    said = [str(m.get("text") or "").strip() for m in run.get("messages") or []
            if m.get("delivered") and not m.get("undone") and m.get("from") not in ("edit", "decision", "approve_with") and str(m.get("text") or "").strip()]
    if said:
        lines.append("진행 중에 사용자가 보낸 말: " + " / ".join(t[:300] for t in said[-6:]))
    try:
        from beom_workbench.core import make, project
        conn, _ = project.load(settings, run["project_id"])
        lines += [f"{r['id']} {r['text']}" for r in make.requirements(conn, run["port_id"])][:60]
    except Exception:  # noqa: BLE001 — 기록이 없어도 리뷰는 한다
        pass
    plan = run.get("plan") or {}
    if plan.get("summary"):
        lines.append("계획: " + str(plan["summary"]))
    lines += [f"{i + 1}단계 {s.get('title')}" + (f" — 파일: {', '.join(map(str, s['files'][:12]))}" if s.get("files") else "")
              for i, s in enumerate(plan.get("steps") or [])][:20]  # 파일까지 — 계획한 구조와 다른 곳에 둔 코드를 리뷰어가 견준다
    lines += [f"결정 {d.get('topic')}: {d.get('choice')}" for d in plan.get("decisions") or []][:12]
    if run.get("mode") == "reference":  # 원본과 결과가 갈리는 곳 — 케이스(expect)로 정해 승인받았어야 한다
        src = ""
        try:
            from beom_workbench.core import project as _project
            src = _project.load(settings, run.get("source_project_id") or run.get("project_id"))[1].get("repo_dir") or ""
        except Exception:  # noqa: BLE001
            pass
        lines.append(f"원본 파일: {src or run.get('source') or '(모름)'} — 옮긴 코드가 원본과 다른 결과를 내는 입력(아주 큰 값·빈 값·잘못된 형식·"
                     "경계)인데 .beom/cases.json 에 그 동작을 정한 케이스가 없는 곳을 medium 으로 알린다 (원본 함수를 열어 견준다)")
    g = run.get("guides") or {}
    from beom_workbench.core import rulechoice
    for n in (g.get("naming") or []) if rulechoice.choice(run, "naming") != "free" else []:  # 사용자가 사전을 따르기로 했을 때만
        lines.append(f"이름 사전 {(g.get('texts') or {}).get(n) or n} — 이번에 새로 지은 이름(파일·테이블·컬럼·변수·화면 문구)이 이 사전을 따르는지 본다")
    lines += [f"구조 {x.get('path')}: {x.get('role')}" + (" (기존 공통 부품 — 그대로 씀)" if x.get("existing") else " (공통 부품)" if x.get("shared") else "")
              for x in plan.get("structure") or []][:40]  # 코드 전에 정한 구조 — 다른 곳에 둔 코드·다시 만든 공통 부품을 견준다
    return "\n".join(lines)


_DECLS = [
    re.compile(r"\b(?:function|class|const|let|var|def|interface|enum|type|struct|fn)\s+\*?\s*([A-Za-z_$][\w$]*)"),
    re.compile(r"^\s*(?:async\s+|static\s+|public\s+|private\s+|protected\s+)*([A-Za-z_$][\w$]*)\s*\([^)]*\)\s*\{"),
    re.compile(r"\b(?:id|name|data-[\w-]+)=[\"']([A-Za-z][\w-]*)[\"']"),
    re.compile(r"(?i)\bcreate\s+table\s+(?:if\s+not\s+exists\s+)?[`\"\[]?(\w+)"),
    re.compile(r"(?i)\balter\s+table\s+\w+\s+add\s+(?:column\s+)?[`\"\[]?(\w+)"),
]
_NOT_NAMES = {"if", "for", "while", "switch", "catch", "return", "function", "else", "do", "try", "with", "new", "typeof", "await", "super",
              "constructor", "render", "main", "init"}


def _words(name: str) -> list[str]:
    """camelCase·snake_case·kebab-case 이름 → 낱말 (소문자)."""
    out = []
    for part in re.split(r"[_\-$]+", name):
        out += re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", part)
    return [w.lower() for w in out if not w.isdigit()]


def new_names(diff: str) -> list[str]:
    """이번 diff 가 새로 지은 이름 — 더한 줄의 선언(함수·변수·클래스·속성 id·테이블·컬럼)에서, 지운 줄·문맥 줄에 이미 있던 이름은 뺀다."""
    added, old = [], set()
    for line in (diff or "").splitlines():
        if line.startswith(("+++", "---")):
            continue
        if line.startswith("+"):
            for rx in _DECLS:
                added += rx.findall(line[1:])
        else:
            old.update(re.findall(r"[A-Za-z_$][\w$-]*", line[1:] if line[:1] in "- " else line))
    return [n for n in dict.fromkeys(added) if n not in old and n.lower() not in _NOT_NAMES and len(n) > 1][:60]


def _dict_words(run: dict) -> set[str]:
    """이름 사전의 영문 낱말·약어 (사전 문서 — 글로 바꿔 둔 것이 있으면 그것을 — 안의 영문 낱말 전부)."""
    g = run.get("guides") or {}
    root = Path(run.get("target_root") or ".")
    words: set[str] = set()
    for n in g.get("naming") or []:
        rel = (g.get("texts") or {}).get(n) or n
        try:
            text = (root / rel).read_text(encoding="utf-8", errors="replace")[:400_000]
        except OSError:
            continue
        words.update(w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9]{0,23}", text))
    return words


def naming_checklist(run: dict, diff: str) -> str:
    """리뷰어에게 줄 새 이름 목록 — 툴킷이 diff 에서 뽑은 사실(이름, 사전에 없는 낱말)이다. 사전을 따르는 실행이면 사전에 없는 낱말을
    붙이고, 아니면 이름만 준다 (요청이 이름을 정했으면 리뷰어가 요청 원문과 견준다)."""
    from beom_workbench.core import rulechoice
    names = new_names(diff)
    if not names:
        return ""
    if not (run.get("guides") or {}).get("naming") or rulechoice.choice(run, "naming") == "free":
        return ("이번 diff 에서 새로 지은 이름 (툴킷이 diff 의 선언에서 뽑은 것 — 사용자 요청이 이름 짓는 법을 정했으면 하나도 빼지 말고 견주어, "
                "어긋난 이름을 곳마다 low 로 알린다): " + "; ".join(names))
    known = _dict_words(run)
    rows = []
    for n in names:
        miss = [w for w in dict.fromkeys(_words(n)) if known and w not in known]
        rows.append(n + (f" [사전에 없는 낱말: {', '.join(miss)}]" if miss else ""))
    return ("이번 diff 에서 새로 지은 이름 (툴킷이 diff 의 선언에서 뽑은 것 — 하나도 빼지 말고 하나씩 사전과 견준다. [사전에 없는 낱말] 은 "
            "사전 문서에 없는 영문 낱말이라는 사실일 뿐이다 — 사전에 같은 뜻의 약어가 있으면 알리고, 흔한 접두어(is·has·get·set)·프레임워크 "
            "이름·사전에 없는 뜻이면 넘어간다): " + "; ".join(rows))


def run_review(settings, run: dict, diff: str, files: list[str], others: list[str] | None = None) -> dict:
    """리뷰어를 한 번 돌린다 → {"ok", "findings", "error"?, "langs"}. others: 코드가 아니라 diff 에 넣지 않은 바뀐 파일."""
    intent = intent_of(settings, run)
    if others:  # 실험 189: 계획의 README 단계를 'README 변경이 없다'고 잘못 짚었다 — diff 는 코드만 담는다
        intent += "\n이 diff 에 넣지 않은 바뀐 파일 (문서·설정 — 리뷰 대상은 아니지만 바뀌었다. '안 바꿨다'고 하지 않는다): " + ", ".join(others)
    # 리뷰어 한 번이 읽는 길이에는 한도가 있다 — 넘는 diff 를 앞부분만 보여 주고 '리뷰 받음'으로 처리하면 뒷부분은 아무도 보지 않은 채
    # 깨끗하게 통과한다. 파일 경계에서 나눠 묶음마다 리뷰어를 돌리고, 못 본 파일은 이름으로 돌려준다 (말없이 넘기지 않는다)
    chunks, cut = split_diff(diff)
    run_now, skipped = chunks[:MAX_REVIEWS], chunks[MAX_REVIEWS:]

    def one(chunk: str) -> dict:
        names = naming_checklist(run, chunk)
        mine = [f for f in cut if f in _diff_files(chunk)]
        note = (f"\n이 묶음의 {', '.join(mine)} 는 diff 가 길어 뒤쪽이 이 리뷰에 없다 (없는 부분은 '문제 없음'이라 하지 않는다)." if mine else "")
        return _run(settings, run, build_prompt(chunk, files, (names + "\n" if names else "") + intent + note))

    if len(run_now) == 1:
        results = [one(run_now[0])]
    else:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=len(run_now)) as pool:
            results = list(pool.map(one, run_now))
    good = [r for r in results if r.get("ok")]
    unreviewed = [f for c in skipped for f in _diff_files(c)] + [f for c, r in zip(run_now, results) if not r.get("ok") for f in _diff_files(c)]
    cost = round(sum(float(r.get("cost_usd") or 0) for r in results), 4)
    if not good:  # 한 묶음도 못 봤다 — 깨끗한 리뷰로 세지 않는다
        return {**results[0], "cost_usd": cost}
    seen, merged = set(), []
    for r in good:
        for f in r.get("findings") or []:
            key = (f.get("file"), f.get("line"), f.get("problem"))
            if key not in seen:
                seen.add(key)
                merged.append(f)
    merged.sort(key=lambda f: {"high": 0, "medium": 1}.get(f.get("severity"), 2))
    out = {"ok": True, "findings": merged, "cost_usd": cost, "langs": languages(files)}
    if unreviewed:
        out["unreviewed"] = list(dict.fromkeys(unreviewed))
    if cut:
        out["partly_reviewed"] = cut
    return out


def _diff_files(diff: str) -> list[str]:
    return [m.group(2) for m in re.finditer(r"(?m)^diff --git a/(\S+) b/(\S+)", diff or "")]


def split_diff(diff: str, limit: int = MAX_DIFF) -> tuple[list[str], list[str]]:
    """diff 를 파일 경계(diff --git)에서 limit 자 안의 묶음으로 나눈다 → (묶음들, 한 파일만으로 limit 를 넘어 앞부분만 담긴 파일들)."""
    chunks, cut, cur = [], [], ""
    for p in (x for x in re.split(r"(?m)^(?=diff --git )", diff or "") if x.strip()):
        if len(p) > limit:
            if cur:
                chunks.append(cur)
                cur = ""
            names = _diff_files(p)
            cut.append(names[0] if names else "(이름을 알 수 없는 파일)")
            chunks.append(p[:limit])
            continue
        if cur and len(cur) + len(p) > limit:
            chunks.append(cur)
            cur = ""
        cur += p
    if cur:
        chunks.append(cur)
    return chunks or [""], cut


def _run(settings, run: dict, prompt: str, plan: bool = False, timeout: int | None = None) -> dict:
    from beom_workbench.core import agenthome
    tmp = Path(tempfile.mkdtemp(prefix="wb-review-"))
    out_file = tmp / "last.txt"
    try:
        argv, env, stdin = _argv(settings, run, prompt, out_file, plan)
    except RuntimeError as e:
        shutil.rmtree(tmp, ignore_errors=True)
        return {"ok": False, "error": str(e), "findings": []}
    agent_id = run.get("agent") or "claude"
    try:
        cp = subprocess.run(argv, input=stdin, cwd=run["target_root"], env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout or TIMEOUT)
        text = out_file.read_text(encoding="utf-8", errors="replace") if out_file.is_file() else cp.stdout
        cost = 0.0
        if agent_id == "claude":  # 결과는 JSON — 글은 result, 비용은 total_cost_usd (실행 비용에 더한다)
            try:
                j = json.loads(cp.stdout or "{}")
                text, cost = str(j.get("result") or ""), float(j.get("total_cost_usd") or 0)
                if j.get("is_error"):  # 턴 한도·오류로 끝난 리뷰 — 깨끗한 리뷰로 세지 않는다
                    return {"ok": False, "error": f"리뷰어가 끝까지 하지 못함 ({j.get('subtype') or 'error'})", "findings": [],
                            "cost_usd": round(cost, 4), "text": text}
            except (ValueError, TypeError):
                pass
        if cp.returncode != 0 and not text.strip():
            return {"ok": False, "error": (cp.stderr or "")[-300:] or f"종료 코드 {cp.returncode}", "findings": []}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"{timeout or TIMEOUT}초 안에 끝나지 않음", "findings": [], "timeout": True}
    except OSError as e:
        return {"ok": False, "error": str(e), "findings": []}
    finally:
        try:
            agenthome.sync_creds(settings, agent_id)
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(tmp, ignore_errors=True)
    found = parse(text)
    if found is None:  # 결과 객체를 읽지 못했다 — '지적 없음'으로 넘기지 않고 사실대로 남긴다
        return {"ok": False, "error": "리뷰 결과를 읽지 못함 (결과 JSON 이 없다)", "findings": [], "cost_usd": round(cost, 4), "text": text}
    return {"ok": True, "findings": found, "cost_usd": round(cost, 4), "text": text}
