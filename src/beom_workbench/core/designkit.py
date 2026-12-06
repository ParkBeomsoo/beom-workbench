"""디자인 시스템 부품 세트 — 글자·간격·모서리·그림자·움직임 단계와 기본 부품(단추·입력칸·배지·탭·목록·표)을 토큰만 쓰는 CSS 로 만든다.

색만 계산하고 단추·입력칸·목록·탭을 디자이너가 매번 손으로 짜면 마감이 고르지 않고 투박했다 (맥락 없는 비평: 단추 모양 여러 가지, 같은
열에 섞인 값, 모서리·간격 제각각). 조사: 잘 만든 도구(v0 등)는 모델이 부품을 처음부터 짜지 않고 다듬어진 부품 세트(shadcn/ui 같은)
위에서 토큰만 바꿔 생성한다 — 그래서 마감이 고르다. 디자이너는 이 위에 구조(배치)와 브랜드(글꼴·그림·시그니처 요소)를 얹고, 부품은
다시 정의하지 않는다. 방향의 자리(모서리·밀도·바탕·세기)가 토큰 값으로 이어져 방향마다 다른 모습이 나온다.
공개 부품 라이브러리(designparts — Basecoat)가 설치되어 있으면 손으로 짠 부품 대신 그 팩을 불러오고 색 역할을 그 부품 변수에 잇는다
(아래 TEMPLATE 의 '단추' 이후는 라이브러리가 없을 때만 쓴다).
"""
from __future__ import annotations

from beom_workbench.core.designtokens import css, palette

RADIUS = {"sharp": (2, 4, 6), "soft": (4, 8, 14)}
DENSITY = {"compact": {"control": 32, "row": 40, "base": 14}, "comfortable": {"control": 40, "row": 52, "base": 15}}
ELEVATION = ("shadow", "border")


def _rgb(hex_: str) -> str:
    return ",".join(str(int(hex_[i:i + 2], 16)) for i in (1, 3, 5))


def kit(colors: dict[str, str], dark: bool = False, radius: str = "soft", density: str = "compact", elevation: str = "shadow",
        parts: dict | None = None) -> str:
    """토큰(:root)과 부품 CSS — 색은 palette() 의 역할 이름, 나머지 단계는 여기서. 글꼴은 --font-ui·--font-display 로 디자이너가 바꾼다.
    parts={"css": 부품 팩 CSS 경로, "measured": 그 팩의 잰 모습} 이면 부품은 그 라이브러리(designparts)의 것을 쓴다 — 손으로 짠 부품은
    넣지 않고(클래스 이름이 겹친다), 모서리·조작 크기 단계는 팩의 잰 값을 따라 디자이너가 짜는 면도 부품과 같은 모양이 된다."""
    r1, r2, r3 = RADIUS.get(radius, RADIUS["soft"])
    d = dict(DENSITY.get(density, DENSITY["compact"]))
    c = colors
    m = (parts or {}).get("measured") or {}
    if parts:
        r2, r3 = int(m.get("btn_r", r2)), int(m.get("card_r", r3))
        r1 = min(r2, r3) // 2
        d["control"] = int(m.get("btn_h", d["control"]))
    sh = _rgb("#000000" if dark else c["text"])
    if elevation == "border":
        sh1, sh2 = "none", f"0 6px 16px -4px rgba({sh},{.5 if dark else .14})"
    else:
        sh1 = f"0 1px 2px rgba({sh},{.45 if dark else .07})"
        sh2 = f"0 8px 24px -6px rgba({sh},{.6 if dark else .16}), 0 2px 6px -2px rgba({sh},{.5 if dark else .08})"
    wash = "rgba(255,255,255,.10)" if dark else "rgba(0,0,0,.07)"
    chevron = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 16 16' fill='none' stroke='%23"
               + c["text-2"][1:] + "' stroke-width='1.6' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m4 6 4 4 4-4'/%3E%3C/svg%3E")
    if parts:
        from beom_workbench.core import designparts
        head, body = TEMPLATE.split(_PARTS_START, 1)[0].split("\n", 1)  # 첫 줄은 글꼴 @import — 부품 @import 도 그 바로 뒤 (맨 앞이어야 한다)
        bridge = designparts.bridge().replace("{", "{{").replace("}", "}}")
        body = body.replace("  /* 조작 크기 */", bridge + "\n  /* 조작 크기 */", 1)
        # 요소 기본 규칙(바탕·글꼴·링크 색·초점 테두리…)은 부품 라이브러리의 base 층에 넣는다 — 층 밖의 규칙은 층 안의 부품 규칙을 늘 이겨서
        # <a class="btn"> 의 글자가 링크 색으로 바뀌고 초점 테두리가 부품의 초점 고리와 겹쳤다. 변수(:root)와 배치 도우미는 층 밖에 둔다
        cut, end = body.index(_ELEMENTS_START), body.index(_HELPERS_START)
        body = body[:cut] + "@layer base {{\n" + body[cut:end] + "}}\n" + body[end:]
        tmpl = head + f'\n@import url("{parts["css"]}");\n' + body
    else:
        tmpl = TEMPLATE
    return tmpl.format(colors=css(c), r1=r1, r2=r2, r3=r3, sh1=sh1, sh2=sh2, wash=wash, base=d["base"], base2=d["base"] + 2,
                       control=d["control"], row=d["row"], chevron=chevron)


def system_css(accent_hue: float, dark: bool = False, chroma: str = "mid", neutral_hue: float | None = None, tint: str = "low",
               radius: str = "soft", density: str = "compact", elevation: str = "shadow", parts: dict | None = None) -> tuple[str, dict[str, str]]:
    """디자인 시스템 파일 한 벌 — (CSS, 색 역할). 토큰 + 부품. 디자이너가 이 파일을 시작점으로 글꼴·구조·브랜드 요소를 더한다."""
    colors = palette(accent_hue, dark, chroma, neutral_hue, tint)
    return kit(colors, dark, radius, density, elevation, parts), colors


_ELEMENTS_START = "*, *::before, *::after"  # 요소 기본 규칙의 시작과
_HELPERS_START = ".num {{"  # 배치·글자 도우미 클래스의 시작
_PARTS_START = "\n/* 단추 */"  # 여기부터가 손으로 짠 부품 — 부품 라이브러리를 쓸 때는 빼고 앞(토큰·바탕·글자 역할·배치 도우미)만 둔다
TEMPLATE = """@import url("https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css");
:root {{
{colors}
  --font-ui: "Pretendard Variable", Pretendard, -apple-system, BlinkMacSystemFont, "Segoe UI", "Malgun Gothic", "Apple SD Gothic Neo", sans-serif;
  --font-display: var(--font-ui);
  /* 글자 단계 */
  --fs-1: 12px; --fs-2: 13px; --fs-3: {base}px; --fs-4: {base2}px; --fs-5: 18px; --fs-6: 22px; --fs-7: 28px; --fs-8: 36px; --fs-9: 48px;
  --fw-regular: 400; --fw-medium: 500; --fw-semibold: 600; --fw-bold: 700;
  --lh-tight: 1.25; --lh-base: 1.55;
  /* 간격 단계 (4배수) */
  --s-1: 4px; --s-2: 8px; --s-3: 12px; --s-4: 16px; --s-5: 20px; --s-6: 24px; --s-8: 32px; --s-10: 40px; --s-12: 48px; --s-16: 64px;
  /* 모서리·그림자·움직임 */
  --r-1: {r1}px; --r-2: {r2}px; --r-3: {r3}px; --r-full: 999px;
  --shadow-1: {sh1}; --shadow-2: {sh2};
  --wash: {wash};
  --dur: 120ms; --ease: cubic-bezier(.2, 0, 0, 1);
  /* 조작 크기 */
  --control-h: {control}px; --row-h: {row}px;
}}
*, *::before, *::after {{ box-sizing: border-box; }}
html {{ -webkit-text-size-adjust: 100%; }}
body {{ margin: 0; background: var(--c-bg); color: var(--c-text); font: var(--fw-regular) var(--fs-3)/var(--lh-base) var(--font-ui);
  word-break: keep-all; overflow-wrap: break-word; -webkit-font-smoothing: antialiased; }}
h1, h2, h3, h4, p {{ margin: 0; }}
h1, h2, h3, h4 {{ font-family: var(--font-display); line-height: var(--lh-tight); letter-spacing: -0.012em; text-wrap: balance; }}
a {{ color: var(--c-accent-text); text-underline-offset: 3px; }}
::selection {{ background: var(--c-accent-soft); }}
:focus-visible {{ outline: 2px solid var(--c-accent-solid); outline-offset: 2px; }}
* {{ scrollbar-width: thin; scrollbar-color: var(--c-line-strong) transparent; }}
::-webkit-scrollbar {{ width: 10px; height: 10px; }}
::-webkit-scrollbar-thumb {{ background: var(--c-line-strong); border-radius: var(--r-full); border: 3px solid transparent; background-clip: content-box; }}
.num {{ font-variant-numeric: tabular-nums; }}
.muted {{ color: var(--c-text-2); }}
.faint {{ color: var(--c-text-3); }}
.truncate {{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
.grow {{ flex: 1; min-width: 0; }}
.stack {{ display: flex; flex-direction: column; gap: var(--gap, var(--s-4)); }}
.cluster {{ display: flex; flex-wrap: wrap; align-items: center; gap: var(--gap, var(--s-2)); }}
.divider {{ height: 1px; border: 0; background: var(--c-line); margin: 0; }}

/* 글자 역할 */
.t-title {{ font: var(--fw-semibold) var(--fs-7)/var(--lh-tight) var(--font-display); letter-spacing: -0.02em; }}
.t-heading {{ font: var(--fw-semibold) var(--fs-5)/var(--lh-tight) var(--font-display); letter-spacing: -0.012em; }}
.t-subheading {{ font: var(--fw-semibold) var(--fs-3)/var(--lh-tight) var(--font-ui); }}
.t-body {{ font: var(--fw-regular) var(--fs-3)/var(--lh-base) var(--font-ui); }}
.t-caption {{ font: var(--fw-regular) var(--fs-2)/1.4 var(--font-ui); color: var(--c-text-2); }}
.t-label {{ font: var(--fw-medium) var(--fs-2)/1.4 var(--font-ui); color: var(--c-text-2); }}
.t-stat {{ font: var(--fw-semibold) var(--fs-8)/1 var(--font-display); letter-spacing: -0.02em; font-variant-numeric: tabular-nums; }}

/* 단추 */
.btn {{ display: inline-flex; align-items: center; justify-content: center; gap: var(--s-2); height: var(--control-h); padding: 0 var(--s-4);
  border: 1px solid var(--c-line-control); border-radius: var(--r-2); background: var(--c-surface); color: var(--c-text);
  font: var(--fw-medium) var(--fs-3)/1 var(--font-ui); white-space: nowrap; cursor: pointer;
  transition: background var(--dur) var(--ease), border-color var(--dur) var(--ease), box-shadow var(--dur) var(--ease), transform var(--dur) var(--ease); }}
.btn:hover {{ background: var(--c-surface-2); }}
.btn:active {{ transform: translateY(.5px); }}
.btn-primary {{ background: var(--c-accent-solid); border-color: transparent; color: var(--c-on-accent); }}
.btn-primary:hover {{ background: var(--c-accent-solid); box-shadow: inset 0 0 0 999px var(--wash); }}
.btn-quiet {{ background: transparent; border-color: transparent; color: var(--c-text-2); }}
.btn-quiet:hover {{ background: var(--c-surface-2); color: var(--c-text); }}
.btn-danger {{ background: transparent; border-color: var(--c-danger-line); color: var(--c-danger-text); }}
.btn-danger:hover {{ background: var(--c-danger-soft); }}
.btn-sm {{ height: calc(var(--control-h) - 8px); padding: 0 var(--s-3); font-size: var(--fs-2); }}
.btn-lg {{ height: calc(var(--control-h) + 8px); padding: 0 var(--s-6); font-size: var(--fs-4); }}
.btn-icon {{ width: var(--control-h); padding: 0; }}
.btn[disabled], .btn[aria-disabled="true"] {{ opacity: .45; cursor: not-allowed; pointer-events: none; }}

/* 입력 */
.input, .select, .textarea {{ display: block; width: 100%; height: var(--control-h); padding: 0 var(--s-3); border: 1px solid var(--c-line-control);
  border-radius: var(--r-2); background: var(--c-surface); color: var(--c-text); font: var(--fw-regular) var(--fs-3)/1.4 var(--font-ui);
  transition: border-color var(--dur) var(--ease), box-shadow var(--dur) var(--ease); }}
.input::placeholder, .textarea::placeholder {{ color: var(--c-text-3); }}
.input:hover, .select:hover, .textarea:hover {{ border-color: var(--c-text-2); }}
.input:focus, .select:focus, .textarea:focus {{ outline: none; border-color: var(--c-accent-solid); box-shadow: 0 0 0 3px var(--c-accent-soft); }}
.select {{ appearance: none; padding-right: var(--s-8); background-image: url("{chevron}"); background-repeat: no-repeat; background-position: right var(--s-3) center; }}
.textarea {{ height: auto; min-height: calc(var(--control-h) * 2.5); padding: var(--s-2) var(--s-3); resize: vertical; }}
.input.num {{ text-align: right; }}
.field {{ display: flex; flex-direction: column; gap: var(--s-1); }}
.hint {{ font: var(--fw-regular) var(--fs-1)/1.4 var(--font-ui); color: var(--c-text-2); }}
.input[aria-invalid="true"] {{ border-color: var(--c-danger-solid); }}

/* 배지 */
.badge {{ display: inline-flex; align-items: center; gap: var(--s-1); height: 22px; padding: 0 var(--s-2); border-radius: var(--r-full);
  background: var(--c-surface-2); color: var(--c-text-2); font: var(--fw-medium) var(--fs-1)/1 var(--font-ui); white-space: nowrap; }}
.badge-accent {{ background: var(--c-accent-soft); color: var(--c-accent-text); }}
.badge-success {{ background: var(--c-success-soft); color: var(--c-success-text); }}
.badge-warning {{ background: var(--c-warning-soft); color: var(--c-warning-text); }}
.badge-danger {{ background: var(--c-danger-soft); color: var(--c-danger-text); }}
.dot {{ width: 6px; height: 6px; border-radius: 50%; background: currentColor; flex: none; }}

/* 탭·구간 선택 */
.tabs {{ display: flex; gap: var(--s-5); border-bottom: 1px solid var(--c-line); }}
.tab {{ padding: var(--s-3) 0; margin-bottom: -1px; border: 0; border-bottom: 2px solid transparent; background: none; color: var(--c-text-2);
  font: var(--fw-medium) var(--fs-3)/1 var(--font-ui); cursor: pointer; transition: color var(--dur) var(--ease); }}
.tab:hover {{ color: var(--c-text); }}
.tab[aria-selected="true"], .tab.is-on {{ color: var(--c-text); border-bottom-color: var(--c-accent-solid); }}
.seg {{ display: inline-flex; gap: 2px; padding: 2px; border-radius: var(--r-2); background: var(--c-surface-2); }}
.seg > button {{ height: calc(var(--control-h) - 8px); padding: 0 var(--s-3); border: 0; border-radius: calc(var(--r-2) - 2px); background: transparent;
  color: var(--c-text-2); font: var(--fw-medium) var(--fs-2)/1 var(--font-ui); cursor: pointer; transition: background var(--dur) var(--ease), color var(--dur) var(--ease); }}
.seg > button:hover {{ color: var(--c-text); }}
.seg > button[aria-pressed="true"], .seg > button.is-on {{ background: var(--c-surface); color: var(--c-text); box-shadow: var(--shadow-1); }}

/* 면과 목록 — 면 안에 면을 겹치지 않는다 (안쪽은 선과 여백으로) */
.panel {{ background: var(--c-surface); border: 1px solid var(--c-line); border-radius: var(--r-3); box-shadow: var(--shadow-1); }}
.panel-pad {{ padding: var(--s-5); }}
.list {{ margin: 0; padding: 0; list-style: none; }}
.row {{ display: flex; align-items: center; gap: var(--s-3); min-height: var(--row-h); padding: var(--s-2) var(--s-4); border-bottom: 1px solid var(--c-line);
  transition: background var(--dur) var(--ease); }}
.row:last-child {{ border-bottom: 0; }}
.row:hover {{ background: var(--c-surface-2); }}
.row[aria-selected="true"], .row.is-on {{ background: var(--c-accent-soft); }}
.table {{ width: 100%; border-collapse: collapse; font-size: var(--fs-3); }}
.table th {{ padding: var(--s-2) var(--s-4); border-bottom: 1px solid var(--c-line); color: var(--c-text-2); font: var(--fw-medium) var(--fs-1)/1.4 var(--font-ui); text-align: left; white-space: nowrap; }}
.table td {{ padding: var(--s-3) var(--s-4); border-bottom: 1px solid var(--c-line); }}
.table tr:last-child td {{ border-bottom: 0; }}
.table tbody tr:hover {{ background: var(--c-surface-2); }}
.table .num {{ text-align: right; }}

/* 표시 부품 */
.progress {{ height: 6px; border-radius: var(--r-full); background: var(--c-surface-2); overflow: hidden; }}
.progress > i {{ display: block; height: 100%; width: var(--v, 0%); border-radius: inherit; background: var(--c-accent-solid); }}
.avatar {{ display: grid; place-items: center; width: 32px; height: 32px; border-radius: 50%; background: var(--c-accent-soft); color: var(--c-accent-text);
  font: var(--fw-semibold) var(--fs-2)/1 var(--font-ui); flex: none; }}
.kbd {{ padding: 1px 6px; border: 1px solid var(--c-line-strong); border-bottom-width: 2px; border-radius: var(--r-1); background: var(--c-surface);
  color: var(--c-text-2); font: var(--fw-medium) var(--fs-1)/1.4 ui-monospace, "Cascadia Mono", Menlo, monospace; }}
.empty {{ display: grid; justify-items: center; gap: var(--s-2); padding: var(--s-12) var(--s-6); text-align: center; color: var(--c-text-2); }}
@media (prefers-reduced-motion: reduce) {{ * {{ transition: none !important; animation: none !important; }} }}
"""
