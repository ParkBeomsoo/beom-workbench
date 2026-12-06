"""화면 부품은 다듬어진 공개 부품 라이브러리에서 — 툴킷이 받아 고정해 두고, 브랜드 색을 그 위에 잇는다.

손으로 짠 부품 세트(designkit 의 .btn·.input…)는 백몇십 줄이라 실제 제품의 마감(눌림·초점·펼침 메뉴·알림·대화 상자)에 못 미쳤고
디자이너가 메뉴·팝업·토스트를 매번 새로 짰다. 잘 만든 도구들은 다듬어진 부품(shadcn/ui 같은) 위에서 토큰만 바꾼다. 여기서는
그 부품을 프레임워크 없이 클래스 이름으로 쓰는 Basecoat(MIT, shadcn/ui 와 같은 변수·같은 부품)와 아이콘 Lucide(ISC)를 쓴다.

- 받기: 잠금 파일(design-parts.lock.json)에 버전·출처·파일마다 sha256 을 적고, 설치는 그 파일만 받아 체크섬을 맞춘 것만 둔다.
- 스타일 팩: Basecoat 는 같은 부품을 모양이 다른 팩 여럿으로 낸다. 팩 이름을 툴킷이 알지 않는다 — 잠금 파일을 만들 때 엔진으로
  팩마다 단추·카드의 모서리와 높이를 재어 적어 두고(measured), 방향의 자리(형태·밀도)에 맞는 쪽을 그 잰 값의 가운데값으로 가른다.
- 색: 툴킷이 방향마다 계산한 색 역할(designtokens)을 부품이 읽는 변수(--primary·--background…)에 잇는다 — 부품은 같아도 제품마다 브랜드가 다르다.
- 문서: 부품마다 공식 문서(구조·변형 표·예시 마크업)를 디자이너에게 그대로 건넨다. 예시의 배치 클래스(flex·gap-2 같은 Tailwind)는
  여기서 작동하지 않으므로 무엇이 그런지 툴킷이 팩 CSS 와 견주어 알려 준다.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import statistics
from pathlib import Path

LOCK = Path(__file__).with_name("design-parts.lock.json")
_PIN = ".pin.json"
PARTS_DIR = "parts"  # 시안 폴더(.beom/design) 안에 부품 파일을 두는 곳 — 화면 HTML 이 상대 경로로 읽는다


def lock() -> dict:
    try:
        return json.loads(LOCK.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def entry(kind: str) -> dict:
    """잠금 파일에서 그 종류(components·icons)의 항목."""
    return next((x for x in lock().get("parts") or [] if isinstance(x, dict) and x.get("kind") == kind), {})


def root(settings) -> Path:
    return Path(settings.home) / "tools" / "design-parts"


def installed(settings, kind: str) -> Path | None:
    """잠금 파일과 같은 버전·같은 파일로 설치된 폴더 — 아니면 None (잠금 파일이 바뀌었으면 다시 받는다)."""
    x = entry(kind)
    if not x:
        return None
    d = root(settings) / x["name"]
    try:
        pin = json.loads((d / _PIN).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if pin.get("version") == x.get("version") and pin.get("digest") == _digest(x) else None


def _digest(x: dict) -> str:
    return hashlib.sha256(json.dumps(x.get("sources"), sort_keys=True).encode()).hexdigest()[:16]


def _safe_rel(rel: str) -> bool:
    p = Path(rel)
    return bool(rel) and not p.is_absolute() and ".." not in p.parts and not p.drive


def _fetch(url: str) -> bytes:
    from beom_workbench.core import setup
    return setup._get(url)


def install(settings, fetch=None) -> dict:
    """잠금 파일의 부품을 받는다 — 파일마다 sha256 을 맞춰 보고, 모두 맞으면 한꺼번에 제자리로 옮긴다 (반쯤 받은 폴더를 쓰지 않는다).
    {ok, results: [{name, ok, files | skipped | error}]}"""
    fetch = fetch or _fetch
    results = []
    for x in lock().get("parts") or []:
        if installed(settings, x.get("kind", "")):
            results.append({"name": x["name"], "ok": True, "skipped": "이미 같은 버전으로 설치됨"})
            continue
        dest = root(settings) / x["name"]
        part = dest.with_name(f".{x['name']}.part")
        shutil.rmtree(part, ignore_errors=True)
        try:
            n = 0
            for src in x.get("sources") or []:
                into = str(src.get("into") or "")
                for rel, want in (src.get("files") or {}).items():
                    if not _safe_rel(rel) or (into and not _safe_rel(into)):
                        raise ValueError(f"잠금 파일의 경로가 부품 폴더 밖을 가리킨다: {into}{rel}")
                    blob = fetch(src["base"] + rel)
                    got = hashlib.sha256(blob).hexdigest()
                    if got != want:
                        raise ValueError(f"체크섬이 맞지 않음: {rel} (기대 {want[:12]}…, 받은 것 {got[:12]}…)")
                    target = part / into / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(blob)
                    n += 1
            (part / _PIN).write_text(json.dumps({"version": x.get("version"), "digest": _digest(x)}), encoding="utf-8")
            shutil.rmtree(dest, ignore_errors=True)
            part.rename(dest)
            results.append({"name": x["name"], "ok": True, "files": n})
        except Exception as e:  # noqa: BLE001 — 네트워크·디스크·체크섬: 받다 만 폴더는 지우고 까닭을 돌려준다
            shutil.rmtree(part, ignore_errors=True)
            results.append({"name": x["name"], "ok": False, "error": f"{type(e).__name__}: {e}"})
    return {"ok": bool(results) and all(r["ok"] for r in results), "results": results}


# ── 스타일 팩 ────────────────────────────────────────────────────────────────────────────────────────────────────

def packs(settings) -> dict[str, dict]:
    """설치된 스타일 팩과 잠금 파일을 만들 때 잰 모습 — {팩: {btn_h, btn_r, card_r, card_pad, …}}."""
    d = installed(settings, "components")
    x = entry("components")
    if d is None:
        return {}
    return {k: v for k, v in (x.get("measured") or {}).items() if (d / x["pack_file"].format(pack=k)).is_file()}


def _shape(m: dict) -> float:
    return float(m.get("btn_r", 0)) + float(m.get("card_r", 0))


def _size(m: dict) -> float:
    return float(m.get("btn_h", 0))


def candidates(measured: dict[str, dict], radius: str, density: str) -> list[str]:
    """방향의 형태(sharp·soft)와 밀도(compact·comfortable)에 맞는 팩 — 팩들의 잰 값(모서리 합·단추 높이)을 가운데값으로 갈라
    그 쪽에 있는 것. 그런 팩이 없으면(다른 버전의 라이브러리) 잰 값이 가장 가까운 것 하나."""
    if not measured:
        return []
    mid_r = statistics.median(_shape(m) for m in measured.values())
    mid_h = statistics.median(_size(m) for m in measured.values())
    want_round, want_roomy = radius == "soft", density == "comfortable"
    hit = [k for k, m in measured.items() if (_shape(m) > mid_r) == want_round and (_size(m) > mid_h) == want_roomy]
    if hit:
        return sorted(hit)
    span_r = (max(_shape(m) for m in measured.values()) - min(_shape(m) for m in measured.values())) or 1
    span_h = (max(_size(m) for m in measured.values()) - min(_size(m) for m in measured.values())) or 1
    tr = max(_shape(m) for m in measured.values()) if want_round else min(_shape(m) for m in measured.values())
    th = max(_size(m) for m in measured.values()) if want_roomy else min(_size(m) for m in measured.values())
    return [min(measured, key=lambda k: (((_shape(measured[k]) - tr) / span_r) ** 2 + ((_size(measured[k]) - th) / span_h) ** 2, k))]


def pick(measured: dict[str, dict], radius: str, density: str, rng=None, avoid=()) -> str | None:
    """맞는 팩 가운데 하나 — rng 가 있으면 뽑고(실행마다 다르게), 이미 다른 방향이 쓴 팩(avoid)은 다른 것이 있을 때 피한다."""
    got = candidates(measured, radius, density)
    fresh = [k for k in got if k not in avoid] or got
    if not fresh:
        return None
    return rng.choice(fresh) if rng is not None else fresh[0]


# 툴킷 색 역할(designtokens, --c-*) → 부품이 읽는 변수. 역할을 변수로 잇는다 — 디자이너가 파일 끝에서 역할 값을 바꾸면 부품도 따라간다.
# --input is, depending on the pack, an input's border or its fill (mixed 30-50% into the background). It is the control boundary
# role (line-control, made for 3:1 against the background — WCAG 1.4.11): line-strong measured 1.78:1 (light) and 2.09:1 (dark)
# as a border, and the design check flagged the inputs; a studio designer replaced it with line-control on their own (request4).
# As a 50% fill neither reaches 3:1 (line-control 1.54 / 2.33, line-strong 1.28 / 1.54) — fill packs still need a visible edge.

VARS = {
    "background": "bg", "foreground": "text", "card": "surface", "card-foreground": "text", "popover": "surface", "popover-foreground": "text",
    "primary": "accent-solid", "primary-foreground": "on-accent", "secondary": "surface-2", "secondary-foreground": "text",
    "muted": "surface-2", "muted-foreground": "text-2", "accent": "accent-soft", "accent-foreground": "accent-text",
    "destructive": "danger-solid", "border": "line", "input": "line-control", "ring": "accent-line",
    "chart-1": "accent-solid", "chart-2": "success-solid", "chart-3": "warning-solid", "chart-4": "danger-solid", "chart-5": "text-3",
    "sidebar": "surface", "sidebar-foreground": "text", "sidebar-primary": "accent-solid", "sidebar-primary-foreground": "on-accent",
    "sidebar-accent": "accent-soft", "sidebar-accent-foreground": "accent-text", "sidebar-border": "line", "sidebar-ring": "accent-line",
}


def bridge() -> str:
    """:root 안에 넣을 줄 — 부품 변수를 색 역할에, 부품 글꼴을 --font-ui 에."""
    return "\n".join(f"  --{k}: var(--c-{v});" for k, v in VARS.items()) + "\n  --font-sans: var(--font-ui);"


def place(settings, out_dir: Path, pack: str) -> dict:
    """부품 파일을 시안 폴더의 parts/ 로 — 팩 CSS·스크립트·라이선스. {css, js, license} (out_dir 기준 상대 경로) 또는 {}."""
    d = installed(settings, "components")
    x = entry("components")
    if d is None or pack not in (x.get("measured") or {}):
        return {}
    dst = Path(out_dir) / PARTS_DIR
    dst.mkdir(parents=True, exist_ok=True)
    out = {}
    for key, src_rel, name in (("css", x["pack_file"].format(pack=pack), f"{x['name']}-{pack}.css"),
                               ("js", x["script"], f"{x['name']}.js"), ("license", x["license_file"], f"LICENSE-{x['name']}.md")):
        src = d / src_rel
        if src.is_file():
            shutil.copyfile(src, dst / name)
            out[key] = f"{PARTS_DIR}/{name}"
    return out


# ── 부품 문서 ────────────────────────────────────────────────────────────────────────────────────────────────────

def components(settings) -> list[str]:
    d = installed(settings, "components")
    if d is None:
        return []
    return sorted(p.stem for p in (d / entry("components")["docs"]).glob("*.mdx"))


def _defined(settings, pack: str | None) -> set[str]:
    d = installed(settings, "components")
    x = entry("components")
    names = sorted(x.get("measured") or {})
    pack = pack if pack in names else (names[0] if names else None)
    if d is None or pack is None:
        return set()
    css = (d / x["pack_file"].format(pack=pack)).read_text(encoding="utf-8", errors="replace")
    return set(re.findall(r"\.(-?[A-Za-z_][\w-]*)", css))


def doc(settings, name: str, pack: str | None = None) -> dict:
    """부품 하나의 공식 문서 — {ok, name, text, inert}. inert: 문서 예시에 나오지만 부품 CSS 에 없는 클래스 (배치용 Tailwind 클래스 — 여기서는
    아무 일도 하지 않으므로 배치는 화면 CSS 로 한다)."""
    d = installed(settings, "components")
    if d is None:
        return {"ok": False, "error": "부품 라이브러리가 설치되지 않음 (setup 의 design-parts)"}
    base = (d / entry("components")["docs"]).resolve()
    f = (base / f"{name}.mdx").resolve()
    if not re.fullmatch(r"[a-z0-9-]+", name or "") or not f.is_relative_to(base) or not f.is_file():
        return {"ok": False, "error": f"그런 부품 문서가 없음: {name}", "components": components(settings)}
    text = f.read_text(encoding="utf-8", errors="replace")
    used = {c for attr in re.findall(r'class="([^"]*)"', text) for c in attr.split()}
    defined = _defined(settings, pack)
    inert = sorted(c for c in used if c not in defined and not c.startswith("lucide"))
    return {"ok": True, "name": name, "text": text, "inert": inert}


# ── 아이콘 ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _icon_data(settings) -> tuple[dict, dict]:
    d = installed(settings, "icons")
    if d is None:
        return {}, {}
    x = entry("icons")
    try:
        nodes = json.loads((d / x["nodes"]).read_text(encoding="utf-8"))
        tags = json.loads((d / x["tags"]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, {}
    return nodes, tags


def icons(settings, query: str, limit: int = 12) -> list[dict]:
    """찾는 말(영어 낱말 여럿)에 맞는 아이콘 — 이름에 든 말을 태그에 든 말보다 앞에. [{name, svg}]"""
    nodes, tags = _icon_data(settings)
    words = [w for w in re.split(r"[\s,]+", (query or "").lower()) if w]
    if not nodes or not words:
        return []

    def score(name: str) -> int:
        parts = set(name.split("-"))
        t = " ".join(tags.get(name) or []).lower()
        return sum(3 if w in parts else 2 if w in name else 1 if w in t else 0 for w in words)
    ranked = sorted((n for n in nodes if score(n) > 0), key=lambda n: (-score(n), len(n), n))
    return [{"name": n, "svg": svg(nodes[n], n)} for n in ranked[:limit]]


def svg(node: list, name: str) -> str:
    """Lucide 아이콘 한 개 — 글자색(currentColor)을 따르는 24 격자 SVG."""
    def attrs(a: dict) -> str:
        return " ".join(f'{k}="{v}"' for k, v in a.items())
    inner = "".join(f"<{tag} {attrs(a)}/>" for tag, a in node)
    return (f'<svg class="lucide lucide-{name}" xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" '
            f'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{inner}</svg>')


def icon(settings, name: str) -> str | None:
    nodes, _ = _icon_data(settings)
    return svg(nodes[name], name) if name in nodes else None


# ── 잠금 파일 만들기 (관리자용 — 네트워크와 화면 엔진을 쓴다) ────────────────────────────────────────────────────────

PROBE_HTML = """<!doctype html><html><head><meta charset="utf-8"><link rel="stylesheet" href="{css}"></head><body>
<button id="b" class="btn">Save</button><input id="i" class="input" placeholder="x"><span id="g" class="badge">New</span>
<div id="c" class="card"><header><h2>Title</h2><p>Desc</p></header><section>Body</section></div>
<div class="tabs" id="t"><nav role="tablist"><button type="button" role="tab" aria-selected="true">A</button><button type="button" role="tab">B</button></nav></div>
<pre id="out"></pre><script>
(() => {{
  const px = (v) => parseFloat(v) || 0;
  const q = (s) => {{ const e = document.querySelector(s); return e ? [getComputedStyle(e), e.getBoundingClientRect()] : null; }};
  const b = q("#b"), i = q("#i"), c = q("#c"), g = q("#g"), t = q("#t [role=tab]"), s = q("#c > section");
  const out = {{ btn_h: b[1].height, btn_r: px(b[0].borderTopLeftRadius), btn_fs: px(b[0].fontSize), btn_weight: px(b[0].fontWeight),
    btn_upper: b[0].textTransform === "uppercase", btn_track: px(b[0].letterSpacing), input_h: i[1].height, input_r: px(i[0].borderTopLeftRadius),
    card_r: px(c[0].borderTopLeftRadius), card_pad: s ? px(s[0].paddingLeft) || px(c[0].paddingLeft) : px(c[0].paddingLeft),
    badge_r: Math.min(px(g[0].borderTopLeftRadius), 999), tab_h: t ? t[1].height : 0 }};
  document.getElementById("out").textContent = "PARTS-MEASURE" + JSON.stringify(out);
}})();
</script></body></html>"""


def measure(folder: Path, pack_files: dict[str, str]) -> dict[str, dict]:
    """팩마다 단추·입력칸·카드·배지·탭을 화면 엔진에 그려 잰 모습 — {팩: {...}}. folder 아래 pack_files 의 CSS 를 쓴다."""
    from beom_workbench.core import screens
    folder = Path(folder).resolve()
    probe = folder / ".probe"
    probe.mkdir(exist_ok=True)
    for k, rel in pack_files.items():
        (probe / f"{k}.html").write_text(PROBE_HTML.format(css="../" + rel), encoding="utf-8")
    out = {}
    with screens.serve_folder(folder) as srv:
        pages = []
        for k in pack_files:
            spec = screens.page_spec({"file": f".probe/{k}.html", "wait_ms": 300}, None, folder, "", file_base=srv.base)
            spec["dump"] = True
            spec.pop("out", None)
            pages.append(spec)
        for k, r in zip(pack_files, screens.capture(pages)):
            m = re.search(r"PARTS-MEASURE(\{.*\})", r.get("text") or "")
            if m:
                out[k] = json.loads(m.group(1))
    shutil.rmtree(probe, ignore_errors=True)
    return out


def _jsdelivr_files(spec: str) -> list[dict]:
    """jsDelivr 의 패키지 파일 목록 (npm/<이름>@<버전> 또는 gh/<저장소>@<태그>) — GitHub API 한도를 쓰지 않는다."""
    return json.loads(_fetch(f"https://data.jsdelivr.com/v1/packages/{spec}?structure=flat")).get("files") or []


def _sources(base: str, rels: list[str], into: str = "", keep: Path | None = None) -> dict:
    files = {}
    for rel in rels:
        blob = _fetch(base + rel)
        files[rel] = hashlib.sha256(blob).hexdigest()
        if keep is not None:
            (keep / into / rel).parent.mkdir(parents=True, exist_ok=True)
            (keep / into / rel).write_bytes(blob)
    return {"base": base, "into": into, "files": files}


def pin_basecoat(version: str, tag: str, work: Path) -> dict:
    """Basecoat 항목 — npm 배포본의 스타일 팩 전부·스크립트, 그 태그의 부품 문서·라이선스. 팩마다 화면 엔진으로 잰 모습을 함께 적는다."""
    work = Path(work)
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    npm = f"https://cdn.jsdelivr.net/npm/basecoat-css@{version}/"
    dist = [f["name"].lstrip("/") for f in _jsdelivr_files(f"npm/basecoat-css@{version}")]
    pack_rels = sorted(r for r in dist if re.fullmatch(r"dist/basecoat-[a-z]+\.cdn\.min\.css", r) and not re.search(r"-(base|compat)\.", r))
    gh = f"https://cdn.jsdelivr.net/gh/hunvreus/basecoat@{tag}/"
    docs = sorted(f["name"].lstrip("/") for f in _jsdelivr_files(f"gh/hunvreus/basecoat@{tag}")
                  if re.fullmatch(r"/site/src/docs/components/[a-z0-9-]+\.mdx", f["name"]))
    sources = [_sources(npm, pack_rels + ["dist/js/all.min.js"], keep=work),
               _sources(gh + "site/src/docs/components/", [Path(r).name for r in docs], into="docs/", keep=work),
               _sources(gh, ["LICENSE.md"], keep=work)]
    packs_ = {re.search(r"basecoat-([a-z]+)\.cdn", r).group(1): r for r in pack_rels}
    return {"kind": "components", "name": "basecoat", "version": version, "license": "MIT", "source": "https://github.com/hunvreus/basecoat",
            "pack_file": "dist/basecoat-{pack}.cdn.min.css", "script": "dist/js/all.min.js", "license_file": "LICENSE.md", "docs": "docs",
            "sources": sources, "measured": measure(work, packs_)}


def pin_lucide(version: str) -> dict:
    base = f"https://cdn.jsdelivr.net/npm/lucide-static@{version}/"
    return {"kind": "icons", "name": "lucide", "version": version, "license": "ISC", "source": "https://github.com/lucide-icons/lucide",
            "nodes": "icon-nodes.json", "tags": "tags.json", "sources": [_sources(base, ["icon-nodes.json", "tags.json", "LICENSE"])]}
