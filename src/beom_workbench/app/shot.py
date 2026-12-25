"""화면 확인 — 페이지를 보이지 않는 창(Qt WebEngine)에 띄워 글자·요소가 있는지 보고 스크린샷을 남긴다.

    python -m beom_workbench.app.shot  < '{"pages": [{"url": "...", "out": "a.png", "width": 1280, "height": 800,
                                                    "visible": ["주문하기"], "selectors": ["form button"], "wait_ms": 800}]}'

명세는 표준 입력으로 받는다 — 명령줄 인자로 주면 화면 케이스가 많을 때 Windows 명령줄 한도(32K 글자)를 넘어 실행 자체가
안 된다 (WinError 206). 인자로 준 것도 받는다 (손으로 한 장 찍을 때).

여러 페이지를 브라우저 엔진 하나로 차례대로 연다 (엔진 시작이 가장 오래 걸린다). 페이지마다 새 비공개 프로필이라 앞 케이스가
저장한 것(localStorage·쿠키)이 다음 케이스로 넘어가지 않는다 — 케이스는 서로 독립이다. 결과는 표준 출력 마지막 줄 JSON:
{"pages": [{"ok", "title", "found", "missing", "selectors_missing", "errors", "out", "height"}]}.
따로 설치할 것 없이 앱 구성요소(PySide6 WebEngine)만 쓴다.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

SETTLE_MS = 150      # between two looks at a page that may still be moving
SETTLE_LOOKS = 20    # limit: a page that never stands still (looping animation) is shot after about 3 s
LOADING_JS = ("[...document.images].some((i) => { const r = i.getBoundingClientRect(); "
              "return !i.complete && r.width > 0 && r.bottom > 0 && r.top < innerHeight; })")
SLAB = 6000  # 창 하나의 최대 높이(px) — 큰 창은 그래픽 버퍼를 넘긴다. 더 긴 페이지는 스크롤하며 이 높이씩 이어 찍는다

# The widths between the two measured ones where the page's own layout changes. Each layout the stylesheet defines is
# narrowest at the low edge of its width range, so that is where it squeezes or overflows: for a rule that applies up to
# 900px the wider layout begins at 901px. Read from the page's media rules (same-origin sheets; em in a media query is
# the initial 16px), so a page with no breakpoint between the two widths costs nothing more.
# request4: a five-column task row in a two-pane layout fit at 1280px and was stacked at 390px, while at 901–1100px
# (the range its own 1100px rule set) every title was 18px wide, one letter per line; nothing measured that range.
WIDTHS_JS = r"""((lo, hi) => {
  const out = new Set();
  let unread = 0;  // sheets whose rules could not be read (other origin, still loading): their breakpoints are not known
  const at = (op, v, flip) => {
    if (flip) op = { "<": ">", "<=": ">=", ">": "<", ">=": "<=" }[op];
    return op === "<=" || op === ">" ? Math.floor(v) + 1 : Math.ceil(v);
  };
  const px = (n, u) => parseFloat(n) * (u === "px" ? 1 : 16);
  const add = (w) => { if (w > lo && w < hi) out.add(w); };
  // a media condition anywhere: @media rules, the media list of an @import, and a <link media> / <style media> sheet
  const media = (t) => {
    for (const m of t.matchAll(/\b(min|max)-width\s*:\s*([\d.]+)(px|em|rem)/g)) add(at(m[1] === "max" ? "<=" : ">=", px(m[2], m[3])));
    for (const m of t.matchAll(/\bwidth\s*(<=|>=|<|>)\s*([\d.]+)(px|em|rem)/g)) add(at(m[1], px(m[2], m[3])));
    for (const m of t.matchAll(/([\d.]+)(px|em|rem)\s*(<=|>=|<|>)\s*width\b/g)) add(at(m[3], px(m[1], m[2]), true));
  };
  const seen = new Set();
  const sheet = (s, depth) => {
    if (!s || seen.has(s) || depth > 4) return;
    seen.add(s);
    if (s.media && s.media.mediaText) media(s.media.mediaText);
    let rules = null; try { rules = s.cssRules; } catch (e) { rules = null; }
    if (!rules) { unread++; return; }
    walk(rules, depth);
  };
  const walk = (rules, depth) => {
    for (const r of rules) {
      if (r instanceof CSSMediaRule) media(r.media.mediaText);
      if (r.styleSheet) {  // @import: its media list, and its rules in its own sheet
        if (r.media && r.media.mediaText) media(r.media.mediaText);
        sheet(r.styleSheet, depth + 1);
        continue;
      }
      let inner = null;
      try { inner = r.cssRules; } catch (e) { inner = null; }
      if (inner) walk(inner, depth);
    }
  };
  for (const s of document.styleSheets) sheet(s, 0);
  return JSON.stringify({ widths: [...out].sort((a, b) => a - b), unread });
})(%d, %d)"""
BETWEEN_KEYS = ("overflow", "broken_wrap", "clipped", "overlap")  # what breaks when a layout is squeezed
# Boxes the user scrolls inside the page (an app shell's overflow:auto main, a chat log, a wide table's wrapper) whose content
# is longer than the box. A picture of the page holds only the part each box shows, and the page height (the document's)
# does not count the rest — so the picture of an app shell is its first screen however long main is. Measured at the size the
# picture is taken; only elements already overflowing pay for a style read. Form fields scroll their own text and are left out.
SCROLLERS_JS = r"""(() => {
  const name = (el) => el.id ? "#" + el.id : el.tagName.toLowerCase() + (el.classList.length ? "." + [...el.classList].slice(0, 2).join(".") : "");
  const list = [];
  for (const e of (document.body ? document.body.querySelectorAll("*") : [])) {
    const dy = e.scrollHeight - e.clientHeight, dx = e.scrollWidth - e.clientWidth;
    if ((dy <= 2 && dx <= 2) || /^(TEXTAREA|SELECT|INPUT)$/.test(e.tagName)) continue;
    const st = getComputedStyle(e), y = dy > 2 && /(auto|scroll)/.test(st.overflowY), x = dx > 2 && /(auto|scroll)/.test(st.overflowX);
    if (!x && !y) continue;
    const r = e.getBoundingClientRect();
    if (r.width < 8 || r.height < 8 || st.visibility === "hidden" || !e.getClientRects().length) continue;
    list.push({ el: name(e), axis: y && x ? "xy" : y ? "y" : "x", shown: y ? e.clientHeight : e.clientWidth,
                content: y ? e.scrollHeight : e.scrollWidth });
  }
  list.sort((a, b) => (b.content - b.shown) - (a.content - a.shown));  // the most left out first
  return JSON.stringify({ list: list.slice(0, 8), total: list.length });
})()"""
# Which screen is drawn: the address with its numbers folded (/students/16 and /students/1 are one screen) and the open dialog.
# Two states of one screen squeeze at the same widths; another route or an open dialog is other content.
SCREEN_JS = r"""(() => {
  // a value someone typed is data, not another screen — a list searched for one name and for another is the same screen (request6
  // measured the students screen again for each search word). Only a value standing in a text field is folded: ?view=list against
  // ?view=grid, or ?status=left, may draw another layout and stays apart. A typed word the page does not show in a field is measured
  // again — the safe side: an extra measurement, never a screen left unmeasured
  const typed = new Set([...document.querySelectorAll("input:not([type]), input[type=text], input[type=search], textarea")]
    .map((e) => e.value.trim()).filter(Boolean));
  const word = (v) => { try { return decodeURIComponent(v.replace(/\+/g, " ")).trim(); } catch (e) { return v; } };
  const names = (q) => q.replace(/=([^&#]*)/g, (all, v) => typed.has(word(v)) ? "=" : all);
  const h = location.hash.replace(/\?.*$/, (q) => names(q));
  const u = (location.host + location.pathname + names(location.search) + h).replace(/\d+/g, "#");
  const d = [...document.querySelectorAll("dialog[open], [role=dialog], [aria-modal=true]")].filter((e) => e.getClientRects().length)
    .map((e) => e.id || e.getAttribute("aria-labelledby") || e.className || e.tagName).join(",");
  return u + "|" + d;
})()"""


# 화면 점검 — 대비·누르는 곳 크기·넘침·잘림·겹침·글꼴 등. 앱 자신의 화면 점검(tests/ui_audit)도 같은 것을 쓴다
AUDIT_JS = r"""(() => {
      const vw = innerWidth, mobile = vw <= 480, cap = (a) => a.slice(0, 15);
      // What this pass could not see — returned with the result so a clean list is never read as 'all of the page was fine'.
      // frames / shadow: iframes and shadow roots present but not entered; sheets_unread: stylesheets whose rules could not be
      // read (other origin, still loading) — rule-based checks (focus cues, native parts) did not see them; font_sheets_unread:
      // the same for font-service sheets (the font check below tells them apart the same way); points: elements whose
      // on-screen checks (covered text, the background under text) could not be brought into view; targets_unchecked: controls
      // past the overlap check's limit; focus_kinds_unchecked: kinds of control past the focus check's limit
      const unseen = { frames: 0, shadow: 0, sheets_unread: 0, font_sheets_unread: 0, points: 0, targets_unchecked: 0, focus_kinds_unchecked: 0 };
      const FONT_SHEET = /font|family=/i;
      // Every readable rule list, @import-ed sheets included (CSSImportRule.styleSheet — its rules are not in cssRules)
      const sheetRules = [];
      { const seenSheets = new Set();
        const enter = (sh, depth) => {
          if (!sh || seenSheets.has(sh) || depth > 4) return;
          seenSheets.add(sh);
          let rules = null; try { rules = sh.cssRules; } catch (e) { rules = null; }
          if (!rules) { if (FONT_SHEET.test(sh.href || "")) unseen.font_sheets_unread++; else unseen.sheets_unread++; return; }
          sheetRules.push(rules);
          for (const r of rules) if (r.styleSheet) enter(r.styleSheet, depth + 1);
        };
        for (const sh of document.styleSheets) enter(sh, 0); }
      // 닫힌 접기 상자(details) 안 — 브라우저에 따라 크기가 남아 보이지 않는 단추를 겹침·크기로 쟀다 (앱 자신의 인계 카드: 접힌 '이어서 할 일'의 단추)
      const inClosed = (el) => { const d = el.closest("details:not([open])"); if (!d) return false; const sm = el.closest("summary"); return !(sm && sm.parentElement === d); };
      const vis = (el) => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none" && parseFloat(s.opacity) > 0.05 && !inClosed(el)
          && (!el.checkVisibility || el.checkVisibility()); };
      // 스크롤 상자 밖으로 밀려난 요소는 지금 그 자리에 보이지 않는다 — 화면의 다른 것과 겹침을 견주지 않는다 (대화 흐름 위로 스크롤된
      // 카드의 단추를 머리 띠의 단추와 겹친다고 잘못 알렸다). Scrolling brings it back, so it is still measured (reach below).
      // Per axis: "scroll" (auto·scroll — the user can scroll it), "cut" (hidden·clip — they cannot), "" (visible). The box
      // moves when anything scrolls, so the cache is cleared whenever this pass scrolls.
      const clipBox = new Map();
      const clipOf = (e) => {
        let c = clipBox.get(e);
        if (c === undefined) {
          const st = getComputedStyle(e), ax = (v) => /(auto|scroll)/.test(v) ? "scroll" : /(hidden|clip)/.test(v) ? "cut" : "";
          const x = ax(st.overflowX), y = ax(st.overflowY);
          c = x || y ? { x, y, box: e.getBoundingClientRect(), rtl: st.direction === "rtl" } : null;
          clipBox.set(e, c);
        }
        return c;
      };
      // Where the element can be seen. An element scrolled out of a box the user can scroll (an app shell's overflow:auto main,
      // a chat log) is still read and pressed by scrolling that box — it is measured like the part of a long page below the
      // first screen (scrolled: true; its on-screen checks wait until it is brought into view). Before, everything below such a
      // box's first screen was skipped with no word, so an app shell read as one clean screen. Only a box the user cannot
      // scroll (hidden·clip), or a place before the start of the scrolled content, hides an element for good (null).
      const reach = (el, r0) => {
        let r = { left: r0.left, top: r0.top, right: r0.right, bottom: r0.bottom }, scrolled = false;
        for (let e = el.parentElement; e && e !== document.body && e !== document.documentElement; e = e.parentElement) {
          const c = clipOf(e);
          if (!c) continue;
          const b = c.box;
          for (const [kind, lo, hi, blo, bhi, start, size] of [
              [c.x, "left", "right", b.left, b.right, b.left + e.clientLeft - e.scrollLeft, e.scrollWidth],
              [c.y, "top", "bottom", b.top, b.bottom, b.top + e.clientTop - e.scrollTop, e.scrollHeight]]) {
            if (!kind) continue;
            if (r[hi] > blo + 1 && r[lo] < bhi - 1) { r[lo] = Math.max(r[lo], blo); r[hi] = Math.min(r[hi], bhi); continue; }
            // out of this box on this axis: reachable only by scrolling a box the user can scroll, inside its scrolled content
            const inside = (lo === "left" && c.rtl) || (r[hi] > start + 1 && r[lo] < start + size - 1);
            if (kind !== "scroll" || !inside) return null;
            r[lo] = blo; r[hi] = bhi; scrolled = true;  // stands in the box once scrolled there
          }
          if (r.right - r.left <= 1 || r.bottom - r.top <= 1) return null;
        }
        return { r: { ...r, width: r.right - r.left, height: r.bottom - r.top }, scrolled };
      };
      // 보이는 부분 — 넘침을 자르는 조상들의 영역과 겹친 곳 (지금 보이지 않으면 null)
      const shownRect = (el, r0) => { const rc = reach(el, r0); return rc && !rc.scrolled ? rc.r : null; };
      // the nearest box the user can scroll — two elements in the same one move together when it scrolls
      const scrollerOf = (el) => { for (let e = el.parentElement; e && e !== document.body && e !== document.documentElement; e = e.parentElement) {
          const c = clipOf(e); if (c && (c.x === "scroll" || c.y === "scroll")) return e; } return null; };
      // A point can be read off the screen only where the element is shown now: inside the window and inside every box that
      // clips it. Elsewhere elementFromPoint returns whatever is drawn there (a header over the scrolled-out part of main),
      // so such a check is put off until the element is scrolled into view (LATER)
      const LATER = {};
      const inView = (x, y, sr) => !!sr && x >= Math.max(0, sr.left) && y >= Math.max(0, sr.top) && x < Math.min(innerWidth, sr.right) && y < Math.min(innerHeight, sr.bottom);
      // 넘침을 숨기는(hidden·clip — 스크롤 상자는 아님) 조상에 일부가 가려진 글자 — 높이가 모자란 칸에서 아래 줄이 반쯤 잘린 것.
      // 가로 넘침(scrollWidth)만 보던 때 시간표 칸의 두 번째 줄(예약자 이름)이 잘린 목업이 그대로 인계됐다
      const hiddenCut = (el) => {
        const r0 = el.getBoundingClientRect();
        if (r0.width <= 2 || r0.height <= 2) return false;  // 화면 읽기 전용(1px) 글
        const r = { left: r0.left, top: r0.top, right: r0.right, bottom: r0.bottom };
        for (let e = el.parentElement; e && e !== document.body && e !== document.documentElement; e = e.parentElement) {
          const k = clipOf(e);
          if (!k) continue;
          const c = k.box;
          if (k.x === "scroll" || k.y === "scroll") {
            // A box the user scrolls shows the rest by scrolling — not cut. Past it, the text stands where that box shows it:
            // a hidden box around an app shell's scrolling main does not cut the part of main scrolled out of view
            for (const [kind, lo, hi] of [[k.x, "left", "right"], [k.y, "top", "bottom"]]) {
              if (kind !== "scroll") continue;
              if (r[hi] > c[lo] && r[lo] < c[hi]) { r[lo] = Math.max(r[lo], c[lo]); r[hi] = Math.min(r[hi], c[hi]); }
              else { r[lo] = c[lo]; r[hi] = c[hi]; }
            }
            continue;
          }
          if (c.width <= 2 || c.height <= 2) return false;
          if (r.bottom > c.bottom + 2 || r.top < c.top - 2 || r.right > c.right + 2 || r.left < c.left - 2) return true;
        }
        return false;
      };
      // 뒤에 그려진 칸에 덮여 안 보이는 글자 — 칸보다 긴 블록(두 칸에 걸친 예약 등)이 다음 칸 바탕 아래에 깔린 것. 글 줄마다 가운데에서
      // 맨 위에 그려진 요소를 본다. 누르지 못하게(pointer-events:none) 한 칸도 그려지기는 하므로 재는 동안만 누를 수 있게 둔다
      let pe = null;
      const COVER_OK = "[role=dialog],[role=alertdialog],[aria-modal=true],dialog,[role=menu],[role=listbox],[role=tooltip],[popover],"
        + "[class*=modal],[class*=popup],[class*=popover],[class*=dropdown],[class*=tooltip],[class*=toast],[class*=menu]";
      const ancestry = function* (e) { for (; e && e.nodeType === 1 && e !== document.body; e = e.parentElement) yield e; };
      // true: covered · false: not · LATER: some of its lines are not on screen now (checked again once scrolled into view)
      const covered = (el) => {
        if (!pe) { pe = document.createElement("style"); pe.textContent = "*{pointer-events:auto!important}"; document.head.appendChild(pe); }
        const rg = document.createRange(); rg.selectNodeContents(el);
        const sr = shownRect(el, el.getBoundingClientRect());
        let missed = false;
        for (const rr of rg.getClientRects()) {
          if (rr.width < 4 || rr.height < 4) continue;
          // 줄의 위·가운데·아래 — 칸 경계에 걸친 줄은 가운데는 보이고 아래 절반만 덮인다 (시간표의 둘째 줄)
          for (const fy of [0.25, 0.5, 0.8]) {
            const x = rr.left + rr.width / 2, y = rr.top + rr.height * fy;
            if (!inView(x, y, sr)) { missed = true; continue; }
            const top = document.elementFromPoint(x, y);
            if (!top || top === el || el.contains(top) || top.contains(el)) continue;
            // 일부러 위에 띄운 것(열린 메뉴·대화 상자·툴팁·고정 띠)이 덮은 것은 잘림이 아니다
            if (top.closest(COVER_OK) || [...ancestry(top)].some((e) => /fixed|sticky/.test(getComputedStyle(e).position))) continue;
            const c = parse(getComputedStyle(top).backgroundColor);
            if (c && c.a > 0.5) return true;
          }
        }
        return missed ? LATER : false;
      };
      const name = (el) => el.id ? "#" + el.id : el.tagName.toLowerCase() + (el.classList.length ? "." + [...el.classList].slice(0, 2).join(".") : "");
      // 글자 단위로 자른다 — UTF-16 단위로 자르면 이모지가 반쪽(외톨이 서로게이트)이 되어 결과 JSON 전체를 쓰지 못했다
      const txt = (el) => [...(el.innerText || el.value || el.getAttribute("aria-label") || "").trim().replace(/\s+/g, " ")].slice(0, 30).join("");
      // A computed colour is not always rgb(): color-mix() comes back as color(srgb ...), and oklch()/lab()/display-p3 keep their own
      // notation. Reading those as "no colour" hid real borders and skipped contrast checks (the app's own request box, bordered with
      // color-mix, was reported as having no border). The browser paints any colour it accepts - one canvas pixel gives its sRGB value.
      const paint = (() => { try { const cv = document.createElement("canvas"); cv.width = cv.height = 1;
        return cv.getContext("2d", { willReadFrequently: true }); } catch (e) { return null; } })();
      const painted = new Map();
      const parse = (c) => { c = String(c); const m = c.match(/rgba?\(([^)]+)\)/);
        if (m) { const p = m[1].split(/[ ,\/]+/).filter(Boolean).map(parseFloat); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; }
        if (painted.has(c)) return painted.get(c);
        let got = null;
        try { if (paint && window.CSS && CSS.supports("color", c)) { paint.clearRect(0, 0, 1, 1); paint.fillStyle = c; paint.fillRect(0, 0, 1, 1);
          const d = paint.getImageData(0, 0, 1, 1).data; got = { r: d[0], g: d[1], b: d[2], a: +(d[3] / 255).toFixed(3) }; } } catch (e) { got = null; }
        painted.set(c, got); return got; };
      const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
        return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
      const bgOf = (el) => { const layers = []; for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
          const s = getComputedStyle(e); if (s.backgroundImage && s.backgroundImage !== "none") return null;  // 그림 위 글자는 계산하지 않는다
          const c = parse(s.backgroundColor); if (c && c.a > 0) { layers.push(c); if (c.a >= 0.99) break; } }
        let b = { r: 255, g: 255, b: 255 };
        for (let i = layers.length - 1; i >= 0; i--) { const c = layers[i]; b = { r: c.r * c.a + b.r * (1 - c.a), g: c.g * c.a + b.g * (1 - c.a), b: c.b * c.a + b.b * (1 - c.a) }; }
        return b; };
      const t0 = performance.now(), white = { r: 255, g: 255, b: 255 };
      // 글자 밑에 실제로 그려진 바탕 — 조상이 아닌 요소(겹쳐 올라온 머리 띠 등) 위에 놓인 글자는 조상의 바탕만 보면 대비를 잘못 잰다
      // (실험 148: 어두운 머리 띠에 걸친 회색 안내 글을 '통과'로 쟀다). 화면에 보이는 자리에서만 잰다
      const HIDDEN = {};
      const paintedUnder = (el) => {
        // 자기 바탕을 칠한 요소의 글자는 그 바탕 위에 있다 — 아래 깔린 요소를 보면 안 된다 (실험: 어두운 알림의 흰 글을 그 아래 밝은 카드와
        // 견줘 '대비 1.05:1'로 알렸고, 고칠 수 없는 지적이라 에이전트가 디자인 점검을 네 번 되풀이하다 알림을 바꿔 피했다)
        const own = parse(getComputedStyle(el).backgroundColor); if (own && own.a > 0.5) return null;
        const r = el.getBoundingClientRect(), x = r.left + Math.min(r.width / 2, 24), y = r.top + Math.min(r.height / 2, 10);
        if (!inView(x, y, shownRect(el, r))) return LATER;  // off screen now — read again once scrolled into view
        if (!pe) { pe = document.createElement("style"); pe.textContent = "*{pointer-events:auto!important}"; document.head.appendChild(pe); }
        const stack = document.elementsFromPoint(x, y), at = stack.findIndex((e) => e === el || el.contains(e));
        // 글자 위에 칠한 다른 요소(알림·떠 있는 판)가 덮고 있으면 그 글자는 지금 보이지 않는다 — 덮은 판의 색을 바탕으로 재지 않는다
        // (실험: 저장 알림 아래 깔린 회색 글을 알림의 어두운 바탕과 견줘 '대비 1.86:1'로 알렸다). 바탕은 글자 아래에 있는 것만 본다
        if (at > 0 && stack.slice(0, at).some((e) => !e.contains(el) && (parse(getComputedStyle(e).backgroundColor) || { a: 0 }).a > 0.5)) return HIDDEN;
        for (const e of (at >= 0 ? stack.slice(at + 1) : stack)) {
          if (e === el || el.contains(e)) continue;
          const c = parse(getComputedStyle(e).backgroundColor);
          if (!c || c.a <= 0.5) continue;
          return e.contains(el) ? null : bgOf(e);  // 처음 만난 칠한 요소가 조상이면 원래 계산 그대로
        }
        return null;
      };
      const ratioOf = (a, b) => (Math.max(lum(a), lum(b)) + 0.05) / (Math.min(lum(a), lum(b)) + 0.05);
      const mix = (c, b, a) => ({ r: c.r * a + b.r * (1 - a), g: c.g * a + b.g * (1 - a), b: c.b * a + b.b * (1 - a) });
      const hex = (c) => "#" + [c.r, c.g, c.b].map((v) => Math.round(v).toString(16).padStart(2, "0")).join("");
      const outerOf = (el) => (el.parentElement && bgOf(el.parentElement)) || null;
      // 입력칸 (글자를 넣는 칸·고르는 칸) — 체크박스·버튼 모양 입력은 뺀다
      const FIELD = (el) => /^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName) && !/^(checkbox|radio|range|color|file|button|submit|reset|image|hidden)$/.test(el.type);
      const BTN = "button,[role=button],input[type=button],input[type=submit],input[type=reset],a[class*=btn],a[class*=button]";
      const out = { contrast: [], small_text: [], tiny_targets: [], small_targets: [], clipped: [], overlap: [], broken_wrap: [], overflow: null,
                    control_border: [], focus_hidden: [], placeholder: [], button_mismatch: [], font_missing: [], font_fallback: [],
                    name_mismatch: [], unlabeled: [], nameless: [] };
      const fonts = new Set(), sizes = new Set(), colors = new Set(), hits = [], fields = [], ctrls = [], btns = Object.create(null), fontUse = {};
      // 시각 요소의 가짓수 — 디자이너는 글자 크기·테두리·모서리·그림자의 가짓수를 정해 두고 쓴다. 정답이 아니라 잰 사실로 리뷰어에게 준다
      const radii = new Set(), lines = new Set(), shadows = new Set(), buttonLooks = new Set();
      let boxed = 0;  // 첫 화면 안에서 셋 이상의 변에 테두리를 두른 상자 — 실제 제품은 구획을 여백·톤으로 나누고 선을 아낀다 (잰 사실로 견준다)
      // 팝업이 열려 있으면 그 뒤(어둡게 가린 배경)는 지금 누를 수도 읽을 수도 없다 — 재지 않는다 (겹침·작은 버튼으로 잘못 알렸다)
      const layers = [...(document.body ? document.body.querySelectorAll("*") : [])].filter((e) => {
        if (!vis(e)) return false;
        const st = getComputedStyle(e); if (st.position !== "fixed") return false;
        const r = e.getBoundingClientRect(); return r.width >= vw * 0.9 && r.height >= innerHeight * 0.9; });
      const zOf = (e) => parseInt(getComputedStyle(e).zIndex) || 0;
      const POP = "[role=dialog],[role=alertdialog],[aria-modal=true],dialog,[class*=modal],[class*=popup],[class*=dialog]";
      const pops = layers.filter((e) => e.matches(POP) || e.querySelector(POP) || /modal|popup|dim|overlay|backdrop|dialog/i.test(e.className || ""));
      // 기본 팝업(<dialog> 를 showModal 로 연 것)은 화면을 덮는 상자가 없고 브라우저가 나머지 문서를 못 누르게 만든다 — 브라우저의
      // 판단(:modal) 그대로 쓴다 (실험: 책 추가 창 뒤의 책 카드를 입력칸과 겹친다고, 가려진 아래 메뉴를 대비 1:1 이라고 알렸다)
      const modal = (() => { try { return document.querySelector(":modal"); } catch (e) { return null; } })();
      const layer = modal || (pops.length ? pops.reduce((a, b) => (zOf(b) >= zOf(a) ? b : a)) : null);
      const behind = (el) => (layer && !layer.contains(el) && !el.contains(layer)) || !!(el.closest && el.closest("[inert]"));
      // 입력칸의 경계 (WCAG 1.4.11) — 가장 또렷한 쪽 테두리, 또는 칸 바탕이 바깥 바탕과 3:1 이어야 칸이 어디 있는지 보인다
      const edge = (el, s) => {
        const outer = outerOf(el), inner = bgOf(el); if (!outer || !inner) return null;
        let best = ratioOf(inner, outer), line = "테두리 없음";
        for (const side of ["Top", "Right", "Bottom", "Left"]) {
          if (parseFloat(s["border" + side + "Width"]) < 1 || /none|hidden/.test(s["border" + side + "Style"])) continue;
          const c = parse(s["border" + side + "Color"]); if (!c || c.a <= 0.05) continue;
          const r = ratioOf(mix(c, outer, c.a), outer);
          if (line === "테두리 없음" || r > best) line = "테두리 " + hex(c);
          best = Math.max(best, r);
        }
        return { ratio: +best.toFixed(2), line };
      };
      // 안내 글자(placeholder) — 칸이 비어 보일 때만, 칸과 그 위 요소의 투명도까지 넣어 잰다 (opacity .5 인 꺼진 칸)
      const hint = (el) => {
        if (!el.placeholder || el.value || !el.matches(":placeholder-shown")) return null;
        const ps = getComputedStyle(el, "::placeholder"), fg = parse(ps.color), inner = bgOf(el), outer = outerOf(el) || inner;
        if (!fg || !inner) return null;
        let op = 1; for (let e = el; e && e.nodeType === 1; e = e.parentElement) op *= parseFloat(getComputedStyle(e).opacity);
        const po = parseFloat(ps.opacity), text = mix(mix(fg, inner, fg.a * (isNaN(po) ? 1 : po)), outer, op);
        return { ratio: +ratioOf(text, mix(inner, outer, op)).toFixed(2) };
      };
      // 포커스가 보이나 — 만든 사람이 외곽선(outline)을 없앤 요소만 본다 (기본 포커스 표시는 브라우저가 그린다). 화면 엔진의 페이지는
      // 창 포커스가 없어 :focus 스타일이 걸리지 않는다 — 그래서 페이지 스타일의 :focus·:focus-visible 규칙에 적힌 대신할 표시를 읽어 잰다
      const focusRules = [], withinRules = [], noSel = [], strip = (one) => one.replace(/:focus(-visible|-within)?/g, "").trim() || "*";
      // @media·@layer·@supports 안의 규칙까지 (Tailwind 4 처럼 @layer 안에 outline 을 없애는 규칙이 있다)
      const walk = (rules, depth) => {
        for (const r of rules || []) {
          if (r.cssRules && !r.selectorText && depth < 4) { walk(r.cssRules, depth + 1); continue; }
          if (!r.selectorText || !r.style) continue;
          const parts = r.selectorText.split(",");
          if (/none|hidden/.test(r.style.outlineStyle) || /^(0|none)\b/.test(String(r.style.outline || "").trim()) || r.style.outlineWidth === "0px")
            for (const one of parts) noSel.push(strip(one));
          for (const one of parts) if (/:focus(?!-within)/.test(one)) focusRules.push({ sel: strip(one), st: r.style });
          for (const one of parts) if (/:focus-within/.test(one)) withinRules.push({ sel: strip(one), st: r.style });
        }
      };
      for (const rules of sheetRules) walk(rules, 0);  // a sheet that could not be read is counted in unseen.sheets_unread
      const matches = (el, sel) => { try { return el.matches(sel); } catch (e) { return false; } };
      const noOutline = (el) => /outline\s*:\s*(0|none)/.test(el.getAttribute("style") || "") || noSel.some((sel) => matches(el, sel));
      // 테두리 없는 칸이 테두리 있는 상자 안에 있으면(대화 입력창·검색 막대) 그 상자가 칸의 경계다 — 세 단계 위까지
      const frameOf = (el) => {
        const own = getComputedStyle(el);
        if (["Top", "Right", "Bottom", "Left"].some((sd) => parseFloat(own["border" + sd + "Width"]) >= 1 && !/none|hidden/.test(own["border" + sd + "Style"]))) return null;
        const r = el.getBoundingClientRect();
        for (let a = el.parentElement, i = 0; a && i < 3; a = a.parentElement, i++) {
          const st = getComputedStyle(a), q = a.getBoundingClientRect();
          if (q.width > r.width * 3 || q.height > r.height * 8) break;  // 칸을 감싼 상자이지, 화면 전체 판이 아니다
          if (["Top", "Right", "Bottom", "Left"].some((sd) => parseFloat(st["border" + sd + "Width"]) >= 1 && !/none|hidden/.test(st["border" + sd + "Style"])))
            return a;
        }
        return null;
      };
      const ring = (el) => {
        if (!noOutline(el)) return null;
        const fr = frameOf(el);
        if (fr) {  // 상자의 :focus-within 표시가 있으면 그것이 포커스 표시다
          const outer = outerOf(fr) || white, cs = getComputedStyle(fr);
          // 규칙에 적힌 값은 var(--x) 그대로다 — 그 상자에서 풀린 색으로 바꿔 잰다
          const hexRgb = (h) => { const x = h.length <= 4 ? h.split("").map((c) => c + c).join("") : h;
            return `rgba(${parseInt(x.slice(0, 2), 16)}, ${parseInt(x.slice(2, 4), 16)}, ${parseInt(x.slice(4, 6), 16)}, ${x.length >= 8 ? parseInt(x.slice(6, 8), 16) / 255 : 1})`; };
          const rv = (v) => String(v || "").replace(/var\((--[\w-]+)[^)]*\)/g, (m0, n) => cs.getPropertyValue(n).trim() || m0)
            .replace(/#([0-9a-f]{3,8})\b/gi, (m0, h) => hexRgb(h));
          for (const { sel, st: raw } of withinRules) {
            if (!matches(fr, sel)) continue;
            // var() 가 든 줄임 속성은 낱개 속성(borderTopColor)이 비어 나온다 — 규칙 글에서 직접 읽는다
            const ct = raw.cssText || "", pick = (re) => (ct.match(re) || [])[1] || "";
            const st = { boxShadow: rv(raw.boxShadow || pick(/box-shadow\s*:\s*([^;]+)/)),
                         borderColor: rv(raw.borderColor || raw.borderTopColor || pick(/border(?:-top)?-color\s*:\s*([^;]+)/) || pick(/border\s*:[^;]*?(var\([^)]+\)|#[0-9a-f]{3,8}\b|rgba?\([^)]+\))/i)),
                         outlineColor: rv(raw.outlineColor), outlineStyle: raw.outlineStyle };
            for (const m of String(st.boxShadow || "").matchAll(/rgba?\([^)]+\)|#[0-9a-f]{3,8}\b/gi)) {
              const c = parse(m[0]); if (c && c.a > 0.05 && ratioOf(mix(c, outer, c.a), outer) >= 1.3) return null;
            }
            const bc = parse(st.borderColor); if (bc && bc.a > 0.05 && ratioOf(mix(bc, outer, bc.a), outer) >= 1.5) return null;
            const oc = parse(st.outlineColor); if (st.outlineStyle && !/none|hidden/.test(st.outlineStyle) && oc && oc.a > 0.05) return null;
          }
        }
        const outer = outerOf(el) || white, base = getComputedStyle(el), vs = (c) => ratioOf(mix(c, outer, c.a), outer);
        // 규칙에 var(--x) 가 있으면 그 칸에서 풀린 색으로 — 줄임 속성(outline: 2px solid var(--x))은 낱개 속성이 비어 나와 규칙 글에서 읽는다
        // (전에는 변수로 쓴 포커스 표시를 '없음'으로 잘못 잡았다)
        const hexRgb2 = (h) => { const x = h.length <= 4 ? h.split("").map((c) => c + c).join("") : h;
          return `rgba(${parseInt(x.slice(0, 2), 16)}, ${parseInt(x.slice(2, 4), 16)}, ${parseInt(x.slice(4, 6), 16)}, ${x.length >= 8 ? parseInt(x.slice(6, 8), 16) / 255 : 1})`; };
        const rvEl = (v) => String(v || "").replace(/var\((--[\w-]+)[^)]*\)/g, (m0, n) => base.getPropertyValue(n).trim() || m0)
          .replace(/#([0-9a-f]{3,8})\b/gi, (m0, h) => hexRgb2(h));
        const seen = [[0, "표시 없음"]];
        for (const { sel, st: raw } of focusRules) {
          if (!matches(el, sel)) continue;
          const ct = raw.cssText || "", pick = (re) => (ct.match(re) || [])[1] || "";
          const oShort = pick(/(?:^|;)\s*outline\s*:\s*([^;]+)/);
          const colorIn = (t) => (rvEl(t).match(/rgba?\([^)]+\)/) || [])[0] || "";
          const st = { outlineStyle: raw.outlineStyle || ((oShort.match(/\b(solid|dashed|dotted|double|auto|groove|ridge|inset|outset)\b/) || [])[1]) || (/\bnone\b/.test(oShort) ? "none" : ""),
                       outlineColor: rvEl(raw.outlineColor) || colorIn(oShort), outlineWidth: raw.outlineWidth || (oShort.match(/(\d+(?:\.\d+)?)px/) || [])[1] || "",
                       boxShadow: rvEl(raw.boxShadow || pick(/box-shadow\s*:\s*([^;]+)/)),
                       borderBottomColor: rvEl(raw.borderBottomColor || pick(/border-bottom-color\s*:\s*([^;]+)/) || colorIn(pick(/border-bottom\s*:\s*([^;]+)/))),
                       borderColor: rvEl(raw.borderColor || pick(/border-color\s*:\s*([^;]+)/) || colorIn(pick(/(?:^|;)\s*border\s*:\s*([^;]+)/))),
                       textDecoration: raw.textDecoration, textDecorationLine: raw.textDecorationLine, backgroundColor: rvEl(raw.backgroundColor) };
          const oc = parse(st.outlineColor);
          if (st.outlineStyle && !/none|hidden/.test(st.outlineStyle) && oc && oc.a > 0.05 && (parseFloat(st.outlineWidth) || 1) >= 1)
            seen.push([vs(oc), "외곽선 " + hex(oc)]);
          for (const m of String(st.boxShadow || "").matchAll(/rgba?\([^)]+\)|#[0-9a-f]{3,8}\b/gi)) {
            const c = parse(m[0]); if (c && c.a > 0.05) seen.push([vs(c), "그림자 " + hex(c)]);
          }
          const bc = parse(st.borderBottomColor || st.borderColor), ac = parse(base.borderBottomColor);
          if (bc && ac && (parseFloat(base.borderBottomWidth) || 0) >= 1) {  // 테두리 색만 바뀌는 표시 — 밝기나 색이 뚜렷이 달라져야 보인다
            const nb = mix(bc, outer, bc.a), ob = mix(ac, outer, ac.a);
            if (ratioOf(nb, ob) >= 1.5 || Math.hypot(nb.r - ob.r, nb.g - ob.g, nb.b - ob.b) >= 80) seen.push([vs(bc), "테두리 " + hex(bc)]);
          }
          if (/underline/.test(st.textDecoration || st.textDecorationLine || "") && !/underline/.test(base.textDecorationLine)) seen.push([3, "밑줄"]);
          const bb = parse(st.backgroundColor), ab = parse(base.backgroundColor);
          if (bb && ab) seen.push([ratioOf(mix(bb, outer, bb.a), mix(ab, outer, ab.a)), "바탕 " + hex(bb)]);
        }
        const best = seen.reduce((x, y) => (y[0] > x[0] ? y : x));
        return best[0] >= 3 ? null : { el: name(el), text: txt(el), ratio: +best[0].toFixed(2), cue: best[1] };
      };
      const rings = (els) => {
        const kinds = new Set(), found = [], unchecked = new Set();
        for (const el of els) {
          const k = el.tagName + "." + (el.classList[0] || "") + "." + (el.type || "");
          if (kinds.has(k)) continue;
          if (kinds.size >= 12) { unchecked.add(k); continue; }
          kinds.add(k);
          const r = ring(el); if (r) found.push(r);
        }
        unseen.focus_kinds_unchecked = unchecked.size;
        return found;
      };
      // 같은 부품(첫 클래스가 같은 버튼)이 한 화면에서 다른 크기·굵기 — font: inherit 가 둘레(제목 등)의 글자를 받아 온 흔적
      const mismatch = (items) => {
        const big = items.reduce((x, y) => (y.fs > x.fs ? y : x)), small = items.reduce((x, y) => (y.fs < x.fs ? y : x));
        if (big.fs - small.fs > 2) return { a: big, b: small };
        // An active tab or a pressed toggle can intentionally use a bolder label.
        // Compare weight only among peers in the same semantic state.
        const peers = new Map();
        for (const item of items) {
          const previous = peers.get(item.state);
          if (previous && previous.fw !== item.fw) return { a: previous, b: item };
          peers.set(item.state, item);
        }
        return null;
      };
      // 글 줄 수 — 한 줄 안에서도 대체 글꼴 조각은 위치가 조금씩 다르다: 줄 높이의 절반 넘게 떨어져야 다른 줄
      const lineCount = (node, s) => {
        const rg = document.createRange(); rg.selectNodeContents(node);
        const lh = parseFloat(s.lineHeight) || parseFloat(s.fontSize) * 1.2;
        const tops = [...rg.getClientRects()].filter((r) => r.width > 0).map((r) => r.top).sort((a, b) => a - b);
        let lines = tops.length ? 1 : 0;
        for (let i = 1; i < tops.length; i++) if (tops[i] - tops[i - 1] > lh * 0.5) lines++;
        return lines;
      };
      const valueLines = (el, s) => {
        const d = document.createElement("div");
        const w = el.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight);
        Object.assign(d.style, { position: "absolute", left: "-99999px", top: "0", visibility: "hidden", width: Math.max(0, w) + "px",
          fontFamily: s.fontFamily, fontSize: s.fontSize, fontWeight: s.fontWeight, fontStyle: s.fontStyle, letterSpacing: s.letterSpacing,
          wordSpacing: s.wordSpacing, textTransform: s.textTransform, lineHeight: s.lineHeight, whiteSpace: "pre-wrap",
          wordBreak: s.wordBreak, overflowWrap: s.overflowWrap, padding: "0", border: "0" });
        d.textContent = el.value; document.body.appendChild(d);
        const n = d.firstChild ? lineCount(d.firstChild, s) : 0;
        d.remove();
        return n;
      };
      // checks that read a point off the screen, put off for elements not on screen now: run after the rest, scrolled into view
      const later = [];
      const contrastOf = (el, s, fs, fw, under) => {
        const fg = parse(s.color), bg = under === HIDDEN ? null : under || bgOf(el);
        if (fg && bg && fg.a > 0.05) {
          const ratio = (Math.max(lum(fg), lum(bg)) + 0.05) / (Math.min(lum(fg), lum(bg)) + 0.05);
          const need = fs >= 24 || (fs >= 18.66 && fw >= 700) ? 3 : 4.5;
          if (ratio < need) out.contrast.push({ el: name(el), text: txt(el), ratio: +ratio.toFixed(2), need });
        }
      };
      for (const el of (document.body ? document.body.querySelectorAll("*") : [])) {
        const seenNow = vis(el);
        if (seenNow && el.shadowRoot) unseen.shadow++;  // its inside is not in querySelectorAll — not measured
        if (!seenNow || ["SCRIPT", "STYLE", "SVG", "PATH"].includes(el.tagName.toUpperCase()) || behind(el)) continue;
        const rc = reach(el, el.getBoundingClientRect());
        if (!rc) continue;  // hidden by a box the user cannot scroll
        const s = getComputedStyle(el);
        { const rr = parseFloat(s.borderTopLeftRadius); if (rr > 0) radii.add(rr >= 999 ? "pill" : Math.round(rr));
          const bw = parseFloat(s.borderTopWidth) || parseFloat(s.borderLeftWidth); const bs = parseFloat(s.borderTopWidth) ? s.borderTopStyle : s.borderLeftStyle;
          if (bw >= 1 && !/none|hidden/.test(bs)) lines.add(Math.round(bw) + "px " + bs);
          if (s.boxShadow && s.boxShadow !== "none") shadows.add(s.boxShadow.replace(/rgba?\([^)]*\)/g, "c"));
          if (el.matches(BTN)) buttonLooks.add([s.backgroundColor, s.borderTopWidth, s.borderTopColor, Math.round(parseFloat(s.borderTopLeftRadius) || 0),
                                                 Math.round(parseFloat(s.fontSize))].join("|"));
          const sides = ["Top", "Right", "Bottom", "Left"].filter((k) => parseFloat(s["border" + k + "Width"]) >= 1 && !/none|hidden/.test(s["border" + k + "Style"])).length;
          if (sides >= 3 && !rc.scrolled) { const r = el.getBoundingClientRect(); if (r.width >= 24 && r.height >= 16 && r.bottom > 0 && r.top < innerHeight) boxed++; } }
        const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
        const off = el.disabled || el.closest("[disabled],[aria-disabled='true']");
        if (own) {
          const fs = parseFloat(s.fontSize), fw = parseInt(s.fontWeight) || 400;
          const ff = s.fontFamily.split(",")[0].replace(/["']/g, "").trim();
          fonts.add(ff); sizes.add(Math.round(fs)); colors.add(s.color);
          (fontUse[s.fontFamily] = fontUse[s.fontFamily] || { n: 0, el }).n++;
          if (!off) {
            const under = paintedUnder(el);
            if (under === LATER) later.push({ kind: "contrast", el, s, fs, fw });
            else contrastOf(el, s, fs, fw, under);
          }
          if (fs < 12) out.small_text.push({ el: name(el), text: txt(el), size: fs });
          // 말줄임(…)으로 줄이고 전체 글을 title 로 보여 주면 잘린 것이 아니다 (좁은 목록의 긴 이름)
          // 여러 줄 말줄임(line-clamp)도 전체 글을 title 로 보여 주면 잘린 것이 아니다
          const clamp = s.webkitLineClamp && s.webkitLineClamp !== "none" && (el.title || "").trim();
          if ((/(hidden|clip)/.test(s.overflow + s.overflowX) && el.scrollWidth > el.clientWidth + 1 && !(s.textOverflow === "ellipsis" && (el.title || "").trim()))
              || (/(hidden|clip)/.test(s.overflow + s.overflowY) && !/(auto|scroll)/.test(s.overflowY) && el.scrollHeight > el.clientHeight + 2 && !clamp)
              || hiddenCut(el)) out.clipped.push({ el: name(el), text: txt(el) });
          else {
            const cv = covered(el);
            if (cv === LATER) later.push({ kind: "cover", el });
            else if (cv) out.clipped.push({ el: name(el), text: txt(el) });
          }
          // 한두 글자씩 줄이 바뀜 (칸이 좁아 '꽃다/발'처럼 낱말이 쪼개짐) — 글 줄 상자를 실제로 센다
          // A bold word or a link inside a paragraph that crosses a line end ('시험 / 모드') is the sentence wrapping, not a
          // squeezed box: an inline element whose block holds many characters a line is not counted.
          const flowing = s.display === "inline" && (() => { let b = el.parentElement;
            while (b && getComputedStyle(b).display === "inline") b = b.parentElement;  // bound: up the tree
            return !!b && b.clientWidth >= parseFloat(s.fontSize) * 10; })();
          if (!flowing) for (const n of el.childNodes) {
            if (n.nodeType !== 3) continue;
            const t = n.textContent.replace(/\s+/g, "");
            if (t.length < 3) continue;
            const lines = lineCount(n, s);
            if (lines >= 2 && t.length / lines < 3) out.broken_wrap.push({ el: name(el), text: txt(el), lines });
            break;
          }
        }
        // A textarea's value has no text node to measure, so a title edited in place that a squeezed grid column
        // stacks one letter per line went unseen (request4: 18px-wide titles between the two measured widths).
        // Lay the value out in an unseen copy of the field's text box and count its lines the same way.
        if (el.tagName === "TEXTAREA" && el.value.replace(/\s+/g, "").length >= 3) {
          const t = el.value.replace(/\s+/g, ""), lines = valueLines(el, s);
          if (lines >= 2 && t.length / lines < 3) out.broken_wrap.push({ el: name(el), text: txt(el), lines });
        }
        if (el.matches("a[href],button,input:not([type=hidden]),select,textarea,[role=button],[onclick],summary") && !off) {
          let r = el.getBoundingClientRect();
          // 체크박스·라디오는 연결된 글자(label)를 눌러도 고른다 — 실제로 누르는 곳은 둘을 합친 영역이다 (실험 129: 상자만 재어
          // '너무 작음'이 나오자 체크박스를 Ctrl+클릭 다중 선택 상자로 바꿔 쓰기 더 나빠졌다)
          if (el.matches("input[type=checkbox],input[type=radio]") && el.labels && el.labels.length) {
            let [l, t, rr, b] = [r.left, r.top, r.right, r.bottom];
            for (const lab of el.labels) { const q = lab.getBoundingClientRect(); if (q.width && q.height) { l = Math.min(l, q.left); t = Math.min(t, q.top); rr = Math.max(rr, q.right); b = Math.max(b, q.bottom); } }
            r = { left: l, top: t, right: rr, bottom: b, width: rr - l, height: b - t };
          }
          const inline = s.display === "inline" && el.closest("p,li,td,blockquote,dd,figcaption");  // 문장 안 링크는 크기 기준에서 뺀다 (WCAG 예외)
          if (!inline) {
            const sz = { el: name(el), text: txt(el), w: Math.round(r.width), h: Math.round(r.height) };
            if (r.width < 24 || r.height < 24) out.tiny_targets.push(sz);
            else if (mobile && (r.width < 44 || r.height < 44)) out.small_targets.push(sz);
            // 겹침은 보이는 부분끼리 — 스크롤로 반쯤 가려진 단추. One scrolled out of a box is compared, whole, only with the
            // others in that same box (they move together); against the rest of the screen its place depends on the scroll
            if (hits.length < 150) hits.push([el, rc.scrolled ? null : shownRect(el, r) || r, r, scrollerOf(el)]);
            else unseen.targets_unchecked++;
          }
          ctrls.push(el);  // names and focus cues are cheap per control (focus is read once per kind of control)
          // A button or link with nothing to read — an icon alone: a screen reader says only "button" (WCAG 4.1.2 / 2.4.4). Its name
          // comes from its words, a <label>, aria-label(ledby), title, or the alt / <title> of a picture inside. Fields are checked below.
          if (!el.matches("input,select,textarea")) {
            const pic = [...el.querySelectorAll("img[alt],svg title,[aria-label]")].some((x) => (x.getAttribute("alt") || x.getAttribute("aria-label") || x.textContent || "").trim());
            const spoken = (el.innerText || el.value || "").replace(/[\s×✕✖+\-…<>‹›«»|]/g, "");
            const labelled = el.labels && [...el.labels].some((l) => (l.innerText || "").trim());  // a button inside or for a <label> takes its words
            if (!spoken && !pic && !labelled && !(el.getAttribute("aria-label") || "").trim() && !el.getAttribute("aria-labelledby") && !(el.title || "").trim()) {
              out.nameless_total = (out.nameless_total || 0) + 1;
              if (out.nameless.length < 40) out.nameless.push({ el: name(el), glyph: (el.innerText || "").trim().slice(0, 4) });
            }
          }
        }
        if (FIELD(el)) fields.push([el, s, off]);
        if (el.classList.length && el.matches(BTN))
          (btns[el.classList[0]] = btns[el.classList[0]] || []).push({
            state: [el.getAttribute("role") || "button", el.getAttribute("aria-selected"),
                    el.getAttribute("aria-pressed"), el.getAttribute("aria-current"),
                    el.matches(":disabled,[aria-disabled=true]")].join("|"), el: name(el), text: txt(el), fs: Math.round(parseFloat(s.fontSize) * 10) / 10, fw: parseInt(s.fontWeight) || 400 });
      }
      for (const [el, s, off] of fields) {
        if (!off) {
          const fr = frameOf(el), e = fr ? edge(fr, getComputedStyle(fr)) : edge(el, s);
          if (e && e.ratio < 3) out.control_border.push({ el: name(fr || el), text: txt(el) || el.placeholder || "", ...e });
        }
        const h = hint(el); if (h && h.ratio < 4.5) out.placeholder.push({ el: name(el), text: (el.placeholder || "").trim().replace(/\s+/g, " ").slice(0, 30), ratio: h.ratio, off: !!off });
        // A field with no name of its own: a screen reader announces only its kind ("edit text") or the placeholder, which goes
        // away once the user types (WCAG 1.3.1 / 4.1.2). A visible <label for> / wrapping label, aria-label(ledby) or title names it.
        if (!(el.labels && el.labels.length) && !(el.getAttribute("aria-label") || "").trim() && !el.getAttribute("aria-labelledby")
            && !(el.title || "").trim()) {
          out.unlabeled_total = (out.unlabeled_total || 0) + 1;
          if (out.unlabeled.length < 8) out.unlabeled.push({ el: name(el), text: (el.placeholder || "").trim().replace(/\s+/g, " ").slice(0, 30) });
        }
      }
      // The name a screen reader announces does not contain the words on the control: a voice user who says what they see
      // ("click 수정") cannot reach it (WCAG 2.5.3). request5: buttons showing 수정·삭제 were named '… 고치기'·'… 지우기'.
      {
        const norm = (t) => (t || "").toLowerCase().replace(/\s+/g, "");
        for (const el of ctrls) {
          const label = (el.getAttribute("aria-label") || "").trim();
          if (!label) continue;
          // A native select's options are values, not its visible label. Compare any external label separately.
          let visibleText = el.innerText || "";
          if (el.tagName === "SELECT") {
            visibleText = Array.from(el.labels || []).filter(e => e.getClientRects().length).map(e => {
              const copy = e.cloneNode(true);
              copy.querySelectorAll("select, option, [hidden]").forEach(node => node.remove());
              return copy.textContent || "";
            }).join(" ");
          }
          const shown = visibleText.trim().replace(/\s+/g, " ");
          // a glyph standing for an icon (x, ×, +) is not a word anyone says — only words of two letters or more
          if (!label || (shown.match(/\p{L}/gu) || []).length < 2 || norm(label).includes(norm(shown))) continue;
          out.name_mismatch.push({ el: name(el), text: shown.slice(0, 30), label: label.slice(0, 60) });
        }
      }
      out.focus_hidden = rings(ctrls);
      for (const [cls, items] of Object.entries(btns)) { const m = mismatch(items); if (m) out.button_mismatch.push({ cls, ...m }); }
      // 떠 있는 판(펼친 메뉴·팝오버 — fixed·absolute 이고 큰 것)이 그 아래 화면을 덮은 곳은 일부러 겹친 것이다. 겹친 자리에서 위에 보이는
      // 것이 그런 판 안에 있고 둘 중 하나만 그 판 안이면 겹침으로 세지 않는다 (판 안의 단추끼리 겹친 것은 그대로 센다)
      const floatPanel = (p) => {
        for (let e = p; e && e !== document.body; e = e.parentElement) {
          const st = getComputedStyle(e);
          if (st.position !== "fixed" && st.position !== "absolute") continue;
          const r = e.getBoundingClientRect();
          if (r.width * r.height >= 40000) return e;
        }
        return null;
      };
      for (let i = 0; i < hits.length; i++) for (let j = i + 1; j < hits.length; j++) {
        const [a, sa, wa, ka] = hits[i], [b, sb, wb, kb] = hits[j];
        if (a.contains(b) || b.contains(a)) continue;
        const both = sa && sb, ra = both ? sa : wa, rb = both ? sb : wb;
        if (!both && !(ka && ka === kb)) continue;
        const w = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left), h = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
        if (!(w > 4 && h > 4)) continue;
        const top = both ? document.elementFromPoint(Math.max(ra.left, rb.left) + w / 2, Math.max(ra.top, rb.top) + h / 2) : null;
        const L = top && floatPanel(top);
        if (L && L.contains(a) !== L.contains(b)) continue;
        out.overlap.push({ a: name(a), b: name(b) });
      }
      // The put-off on-screen checks: scroll each element into view (the window and any box it sits in, at once — no smooth
      // scrolling), read the point, and put every scroll back as it was. Elements come in page order and land mid-screen, so
      // the ones after them are mostly in view already: about one scroll per half screen. A time limit keeps a huge page
      // from stalling the check; what it did not reach is counted (unseen.points), and its contrast falls back to the
      // background of its own boxes as before.
      if (later.length) {
        const saved = [], keep = (e) => { if (e && !saved.some((x) => x[0] === e)) saved.push([e, e.scrollLeft, e.scrollTop]); };
        const jump = (e, left, top) => { try { e.scrollTo({ left, top, behavior: "instant" }); } catch (x) { e.scrollLeft = left; e.scrollTop = top; } };
        keep(document.scrollingElement || document.documentElement);
        const t1 = performance.now();
        const run = (job) => job.kind === "cover" ? covered(job.el) : paintedUnder(job.el);
        for (let i = 0; i < later.length; i++) {
          const job = later[i];
          if (performance.now() - t1 > 2500) { unseen.points += later.length - i; for (const j of later.slice(i)) if (j.kind === "contrast") contrastOf(j.el, j.s, j.fs, j.fw, null); break; }
          let res = run(job);
          if (res === LATER) {
            for (let a = job.el.parentElement; a && a !== document.body; a = a.parentElement) { const c = clipOf(a); if (c && (c.x === "scroll" || c.y === "scroll")) keep(a); }
            const tall = job.el.getBoundingClientRect().height > innerHeight * 0.6;
            try { job.el.scrollIntoView({ block: tall ? "start" : "center", inline: "nearest", behavior: "instant" }); }
            catch (x) { job.el.scrollIntoView(tall); }
            clipBox.clear();  // every box moved
            res = run(job);
          }
          if (res === LATER) { unseen.points++; res = job.kind === "cover" ? false : null; }
          if (job.kind === "cover") { if (res) out.clipped.push({ el: name(job.el), text: txt(job.el) }); }
          else contrastOf(job.el, job.s, job.fs, job.fw, res);
        }
        for (const [e, left, top] of saved.reverse()) jump(e, left, top);
        clipBox.clear();
      }
      const sw = document.documentElement.scrollWidth;
      if (sw > vw + 1) {
        const past = [...document.body.querySelectorAll("*")].filter((e) => vis(e) && e.getBoundingClientRect().right > vw + 1);
        out.overflow = { page: sw, viewport: vw, wide: past.slice(0, 5).map(name), ...(past.length > 5 ? { wide_total: past.length } : {}) };
      }
      // 'AI 티' — 모델이 기본값으로 만드는 모습 (여러 디자인 도구의 금지 목록이 겹치는 것만): 제목 위 작은 라벨, 둥근 상자 한쪽의 색 띠,
      // 그라데이션 글자, 이모지 아이콘, 카드 안 카드, 같은 모양 카드 나열, 장식 유리·빛 번짐, 굵은 오프셋 그림자, 튀는 움직임, 시스템
      // 글꼴 제목, 가운데 정렬 남발. 취향이라 '고칠 것'과 따로 알린다.
      const tells = [], seenT = new Set();
      const tellCount = {};  // places found per kind — only three of each are listed
      const tell = (kind, el, detail) => {
        const k = kind + "|" + (el ? name(el) : "");
        if (seenT.has(k)) return;
        seenT.add(k); tellCount[kind] = (tellCount[kind] || 0) + 1;
        if (tells.filter((t) => t.kind === kind).length >= 3) return;
        seenT.add(k); tells.push({ kind, el: el ? name(el) : "", text: el ? txt(el) : "", detail: detail || "" }); };
      const everyEl = [...(document.body ? document.body.querySelectorAll("*") : [])]
        .filter((e) => vis(e) && !behind(e) && !["SCRIPT", "STYLE", "NOSCRIPT"].includes(e.tagName.toUpperCase()));
      const ownText = (e) => [...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join("").trim();
      const solid = (c) => c && c.a > 0.3;
      const boxy = (e, st) => {  // 따로 떨어진 상자로 보이나 — 네 변 테두리·그림자·다른 바탕 중 하나 + 모서리나 안쪽 여백
        const bw = ["Top", "Right", "Bottom", "Left"].filter((x) => parseFloat(st["border" + x + "Width"]) >= 1 && !/none|hidden/.test(st["border" + x + "Style"])).length;
        if (e.matches("input,button,select,textarea,a,label,summary,[role=button]") || !e.firstElementChild) return false;  // 입력·버튼은 상자가 아니다
        const outer = outerOf(e), r = e.getBoundingClientRect(), inner = bgOf(e);
        const filled = solid(parse(st.backgroundColor)) && outer && inner && ratioOf(inner, outer) > 1.04;
        return r.width >= 120 && r.height >= 48 && (bw === 4 || st.boxShadow !== "none" || filled)
          && (parseFloat(st.borderTopLeftRadius) >= 4 || parseFloat(st.paddingTop) >= 12);
      };
      const EMOJI = /[\u{1F300}-\u{1FAFF}\u{1F000}-\u{1F2FF}☀-➿⭐✅]/u;
      const heads = everyEl.filter((e) => /^H[1-3]$/.test(e.tagName.toUpperCase()) || (parseFloat(getComputedStyle(e).fontSize) >= 24 && ownText(e).length >= 2));
      for (const hd of heads) {
        const p = hd.previousElementSibling, hs = parseFloat(getComputedStyle(hd).fontSize);
        if (!p || !vis(p)) continue;
        const ps = getComputedStyle(p), t = (p.textContent || "").trim(), fs = parseFloat(ps.fontSize);
        if (t && t.length <= 30 && fs <= 14.5 && fs <= hs * 0.62 && p.children.length <= 1
            && (ps.textTransform === "uppercase" || parseFloat(ps.letterSpacing) >= 0.5 || (parseInt(ps.fontWeight) || 400) >= 600))
          tell("eyebrow", p, "제목 '" + (hd.textContent || "").trim().slice(0, 20) + "' 위");
      }
      const cards = [];
      for (const e of everyEl) {
        const st = getComputedStyle(e), r = e.getBoundingClientRect();
        // 한쪽 색 띠 — 한 변만 굵은 테두리, 또는 상자 끝에 붙은 가는 막대(자식·::before·::after)
        const sides = ["Top", "Right", "Bottom", "Left"].map((x) => [x, parseFloat(st["border" + x + "Width"]) || 0]);
        const thick = sides.filter(([, v]) => v >= 3), thin = sides.filter(([, v]) => v <= 1.5);
        if (thick.length === 1 && thin.length === 3 && thick[0][0] !== "Bottom" && r.height >= 32
            && solid(parse(st["border" + thick[0][0] + "Color"])) && (parseFloat(st.borderTopLeftRadius) >= 3 || boxy(e, st)))
          tell("side_stripe", e, (thick[0][0] === "Top" ? "위쪽" : "한쪽") + " 테두리 " + thick[0][1] + "px");
        for (const pe of ["::before", "::after"]) {
          const ps = getComputedStyle(e, pe);
          if (!ps.content || ps.content === "none" || ps.content === "normal" || ps.position !== "absolute") continue;
          const pw = parseFloat(ps.width), ph = parseFloat(ps.height);
          if (pw > 0 && pw <= 8 && (ph >= r.height * 0.5 || (ps.top === "0px" && ps.bottom === "0px")) && solid(parse(ps.backgroundColor)) && r.height >= 32)
            tell("side_stripe", e, "가장자리 막대(" + pe + ")");
        }
        const par = e.parentElement;
        if (par && r.width > 0 && r.width <= 24 && r.height >= 32 && solid(parse(st.backgroundColor)) && !ownText(e) && !e.firstElementChild) {
          const pr = par.getBoundingClientRect();
          if (r.width <= pr.width * 0.1 && (Math.abs(r.left - pr.left) <= 3 || Math.abs(r.right - pr.right) <= 3) && r.height >= pr.height * 0.5 && boxy(par, getComputedStyle(par)))
            tell("side_stripe", par, "가장자리 막대");
        }
        if (/text/.test(String(st.backgroundClip) + " " + String(st.webkitBackgroundClip || "")) && /gradient/.test(st.backgroundImage)) tell("gradient_text", e);
        if (st.backdropFilter && st.backdropFilter !== "none" && !/fixed|sticky/.test(st.position)) tell("glass", e, st.backdropFilter);
        for (const sh of String(st.boxShadow || "").split(/,(?![^(]*\))/)) {
          if (/inset/.test(sh) || sh.trim() === "none") continue;
          const c = parse((sh.match(/rgba?\([^)]+\)/) || [""])[0]);
          const nums = sh.replace(/rgba?\([^)]+\)/, "").match(/-?[\d.]+px/g) || [];
          const [x, y, blur] = nums.map(parseFloat);
          if (nums.length >= 2 && Math.abs(x) >= 2 && Math.abs(y) >= 2 && !(blur > 0) && c && c.a > 0.5) tell("hard_shadow", e, sh.trim());
          if (nums.length >= 3 && !x && !y && blur >= 12 && c && c.a > 0.25 && Math.max(c.r, c.g, c.b) - Math.min(c.r, c.g, c.b) > 60) tell("glow", e, sh.trim());
        }
        if (boxy(e, st)) cards.push([e, st, r]);
      }
      // 안쪽 카드는 바깥 상자 안에 떠 있는 상자다 — 바깥의 양옆 끝까지 닿는 띠(대화 상자의 머리·발 줄, 표 머리)는 구역 나눔이지 카드가
      // 아니다 (실험: 책 추가 창의 단추 줄을 '카드 안의 카드'로 알렸다)
      const band = (ir, or) =>
        (Math.abs(ir.left - or.left) <= 3 && Math.abs(ir.right - or.right) <= 3) ||
        // A full-height pane anchored to an outer edge is a column, like a header turned sideways.
        (Math.abs(ir.top - or.top) <= 3 && Math.abs(ir.bottom - or.bottom) <= 3 &&
          (Math.abs(ir.left - or.left) <= 3 || Math.abs(ir.right - or.right) <= 3));
      for (const [e, , r] of cards) {
        const inner = cards.find(([c, , cr]) => c !== e && e.contains(c) && !band(cr, r));
        if (inner) tell("nested_cards", e, name(inner[0]) + " 을 감쌈");
      }
      // 같은 모양 카드 나열 — 같은 부모 아래 3개 이상, 폭·모서리·그림자가 같고 각각 작은 아이콘·제목이 있다
      const groups = new Map();
      for (const it of cards) { const k = it[0].parentElement; if (!k) continue; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(it); }
      for (const [par, g] of groups) {
        if (g.length < 3) continue;
        const same = g.filter(([, st, r]) => Math.abs(r.width - g[0][2].width) <= 4 && st.borderTopLeftRadius === g[0][1].borderTopLeftRadius && st.boxShadow === g[0][1].boxShadow);
        // 기록 목록(같은 꼴의 데이터 하나하나에 사용자가 동작하는 목록)은 같은 모양이 맞다 — 카드마다 자기 조작 요소(단추·입력)가 있으면
        // '기능 소개 카드 나열'이 아니다. 내용의 낱말로 짐작하지 않고 화면의 구조로만 본다
        // (실험: 수업 시간표의 수업 카드를 AI 티로 알려, 디자이너가 맞는 목록을 깨뜨리고 점수가 내려갔다)
        const record = (e) => !!e.querySelector("button,input,select,textarea,[role=button],[role=checkbox],[role=switch],[role=radio]");
        const iconish = same.filter(([e]) => !record(e) && e.querySelector("h2,h3,h4,strong,b") && [...e.querySelectorAll("svg,img,i,span")].some((x) => {
          const q = x.getBoundingClientRect();
          return q.width > 0 && q.width <= 64 && q.height <= 64 && (x.tagName.toUpperCase() !== "SPAN" || EMOJI.test(x.textContent || "")); }));
        if (same.length >= 3 && iconish.length >= 3) tell("card_grid", par, same.length + "개의 같은 아이콘·제목·글 카드");
      }
      for (const e of everyEl) { const t = ownText(e); if (t && EMOJI.test(t)) tell("emoji_icon", e); }
      for (const e of everyEl) {  // every element — a capped walk missed a bounce further down the page
        const st = getComputedStyle(e), tf = st.transitionTimingFunction + " " + st.animationTimingFunction;
        for (const m of tf.matchAll(/cubic-bezier\(([^)]+)\)/g)) {
          const v = m[1].split(",").map(parseFloat);
          if (v[1] > 1.05 || v[3] > 1.05 || v[1] < -0.05 || v[3] < -0.05) { tell("bounce", e, m[0]); break; }
        }
      }
      const topHead = heads.reduce((a, b) => (!a || parseFloat(getComputedStyle(b).fontSize) > parseFloat(getComputedStyle(a).fontSize) ? b : a), null);
      if (topHead) {
        const f = getComputedStyle(topHead).fontFamily.split(",")[0].replace(/["']/g, "").trim();
        if (/^(system-ui|-apple-system|BlinkMacSystemFont|Segoe UI|Arial|Helvetica|Helvetica Neue|sans-serif|serif|Malgun Gothic|맑은 고딕|Apple SD Gothic Neo|Roboto|Inter)$/i.test(f))
          tell("system_display", topHead, f);
      }
      const blocks = everyEl.filter((e) => ownText(e).length >= 12 && e.getBoundingClientRect().width >= 240);
      const centered = blocks.filter((e) => getComputedStyle(e).textAlign === "center");
      if (blocks.length >= 6 && centered.length / blocks.length > 0.6) tell("all_centered", null, centered.length + "/" + blocks.length + " 덩어리");
      // 파비콘 — 없으면 탭에 기본 아이콘이 뜨고, 이모지 글자 파비콘은 만든 티가 난다
      const icoLink = document.querySelector('link[rel~="icon" i]');
      if (!icoLink) tell("no_favicon", null, "");
      else {
        let href = icoLink.getAttribute("href") || "";
        try { href = decodeURIComponent(href); } catch (e) { /* 그대로 */ }
        if (/<text/i.test(href) && EMOJI.test(href)) tell("emoji_favicon", null, "");
        const hexes = [...href.replace(/%23/g, "#").matchAll(/#([0-9a-f]{6}|[0-9a-f]{3})(?![0-9a-f])/gi)].map((m) => {
          const x = m[1].length === 3 ? m[1].split("").map((c) => c + c).join("") : m[1];
          return { r: parseInt(x.slice(0, 2), 16), g: parseInt(x.slice(2, 4), 16), b: parseInt(x.slice(4, 6), 16), hex: "#" + x }; })
          .filter((c) => Math.max(c.r, c.g, c.b) - Math.min(c.r, c.g, c.b) > 40);  // 흰색·검정·회색은 어느 화면에나 맞는다
        if (hexes.length) {
          const used = new Set();
          // every element's colours — with the first 1500 only, a favicon colour used further down read as "off the page's palette"
          for (const e of everyEl) { const st = getComputedStyle(e); [st.color, st.backgroundColor, st.borderTopColor, st.fill, st.stroke].forEach((v) => used.add(v)); }
          const pc = [...used].map(parse).filter((c) => c && c.a > 0.3);
          const near = (a, b) => Math.abs(a.r - b.r) + Math.abs(a.g - b.g) + Math.abs(a.b - b.b) <= 60;
          if (!hexes.some((x) => pc.some((c) => near(x, c)))) tell("favicon_off_palette", null, [...new Set(hexes.map((x) => x.hex))].slice(0, 3).join(" "));
        }
      }
      // 아이콘 한 벌 — 작은 SVG 아이콘의 선 굵기(보이는 크기로 환산)나 선·채움 방식이 섞였나
      const icons = [...document.querySelectorAll("svg")].filter((sv) => { const q = sv.getBoundingClientRect(); return vis(sv) && q.width >= 10 && q.width <= 40 && q.height <= 40; });
      const outline = [], filled = [];
      for (const sv of icons) {
        const shape = sv.querySelector("path,circle,rect,line,polyline,polygon,ellipse");
        if (!shape) continue;
        const st = getComputedStyle(shape), q = sv.getBoundingClientRect();
        const vb = sv.viewBox && sv.viewBox.baseVal && sv.viewBox.baseVal.width ? sv.viewBox.baseVal.width : q.width;
        const swd = parseFloat(st.strokeWidth) || 0;
        const seen = st.vectorEffect === "non-scaling-stroke" ? swd : swd * q.width / vb;
        if (st.stroke !== "none" && swd > 0 && st.fill === "none") outline.push([sv, Math.round(seen * 4) / 4]);
        else if (st.fill !== "none" && (st.stroke === "none" || !swd)) filled.push(sv);
      }
      if (outline.length >= 3) {
        const ws = outline.map((x) => x[1]).sort((a, b) => a - b);
        if (ws[0] > 0 && ws[ws.length - 1] / ws[0] >= 1.6) tell("mixed_icons", outline[0][0], `선 굵기 ${ws[0]}–${ws[ws.length - 1]}px`);
      }
      const few = Math.min(outline.length, filled.length);
      if (few >= 2 && few / (outline.length + filled.length) >= 0.25) tell("mixed_icons", filled[0], `선 아이콘 ${outline.length}개 · 채운 아이콘 ${filled.length}개`);
      // 고른 글꼴이 실제로 왔는가 — CSS 에 이름만 있고 받지 못하면 화면은 대체 글꼴로 보인다 (이름이 있는지가 아니라 브라우저가 쓴 것을 본다)
      const GENERIC = /^(serif|sans-serif|monospace|cursive|fantasy|system-ui|ui-sans-serif|ui-serif|ui-monospace|ui-rounded|-apple-system|blinkmacsystemfont|emoji|math|fangsong|inherit|initial)$/i;
      const famOf = (f) => String(f.family || "").replace(/["']/g, "").trim().toLowerCase();
      const faces = document.fonts ? [...document.fonts] : [];
      const came = [...new Set(faces.filter((f) => f.status === "loaded").map((f) => String(f.family).replace(/["']/g, "").trim()))];
      // 글꼴 스타일시트를 받았는가 — 같은 곳의 파일은 응답 코드로, 다른 곳(글꼴 서비스)은 받은 크기가 0 인지로 본다.
      // 다른 곳은 받았어도 크기를 숨길 수 있어 '받지 못했거나 그 안에 이 이름이 없음'으로만 말한다
      const fontLinks = [...document.querySelectorAll("link[rel~=stylesheet][href]")].filter((l) => /font|family=/i.test(l.href)).map((l) => {
        const e = performance.getEntriesByName(l.href).pop(), same = new URL(l.href, location.href).origin === location.origin;
        const dead = !e || (e.responseStatus >= 400) || (!e.responseStatus && !e.transferSize && !e.decodedBodySize);
        return { href: l.href.slice(0, 120), dead, sure: !e || e.responseStatus >= 400 || same, code: e && e.responseStatus };
      });
      const deadLink = fontLinks.find((l) => l.dead);
      // 이 컴퓨터에 깔린 글꼴인가 — 찍기 전에 local() 로 물어본 결과. 물어보지 못했으면(페이지가 바뀜) 깔린 것으로 본다 (모르면 지적하지 않는다)
      const probed = (window.__wbFontProbe && window.__wbFontProbe.local) || {};
      const installed = (f) => probed[f] !== false;
      // 한 이름이 왜 안 보이는가 — 보이면 빈 글자
      const whyNot = (f) => {
        const mine = faces.filter((x) => famOf(x) === f.toLowerCase());
        if (mine.some((x) => x.status === "loaded")) return "";
        if (mine.some((x) => x.status === "error")) return "@font-face 의 글꼴 파일을 받지 못함 (주소가 틀렸거나 파일이 없음)";
        if (mine.length) return "글꼴 파일을 4초 안에 받지 못함 (너무 크거나 느린 주소)";
        if (installed(f)) return "";
        return deadLink ? (deadLink.sure ? `글꼴 주소를 받지 못함${deadLink.code ? " (응답 " + deadLink.code + ")" : ""} — ${deadLink.href}`
                                         : `글꼴 주소를 받지 못했거나 그 안에 이 이름이 없음 — ${deadLink.href}`)
          : `이 이름을 불러오는 곳이 없음 (글꼴 링크·@font-face 에 없고 이 컴퓨터에도 없음${came.length ? " — 실제로 온 글꼴: " + came.slice(0, 4).join(", ") : ""})`;
      };
      // 글꼴 목록을 앞에서부터 — 처음 보이는 이름이 실제로 쓰인 글꼴이다. 이름 붙은 글꼴이 하나도 안 보여 기본 글꼴로 떨어지면 고칠 것,
      // 앞 이름은 없지만 뒤 이름으로 보이면 참고(다른 컴퓨터용 이름일 수 있다 — 고른 글꼴이 맞는지만 확인)
      for (const [stack, use] of Object.entries(fontUse)) {
        const fams = stack.split(",").map((x) => x.replace(/["']/g, "").trim()).filter(Boolean);
        const missing = [];
        let shown = null;
        for (const f of fams) {
          if (GENERIC.test(f)) { shown = { generic: f }; break; }
          const w = whyNot(f);
          if (!w) { shown = { font: f }; break; }
          missing.push({ font: f, why: w });
        }
        if (!missing.length) continue;
        const row = { font: missing[0].font, why: missing[0].why, count: use.n, el: name(use.el), text: txt(use.el),
                      shown: shown && shown.font ? shown.font : "", missing: missing.map((m) => m.font) };
        (shown && shown.font ? out.font_fallback : out.font_missing).push(row);
      }
      out.tells = tells;
      // 같은 자리에 같은 종류의 값 — 되풀이되는 줄(같은 모양 형제 셋 이상)에서 같은 이름의 자리에 비율·수·글이 섞였나.
      // 줄마다 같은 자리를 훑어 값을 견주는 사용자는 섞이면 읽기를 멈춘다 (맥락 없는 비평). 판정이 아니라 잰 사실
      const mixedSlots = [];
      { const kindOf = (t) => /^[-+−]?[\d,.]+\s*%$/.test(t) ? "rate" : /^[-+−]?[\d,.:/]+\s*[^\s\d]{0,3}$/.test(t) ? "num" : "text";
        const sig = (e) => e.tagName + "." + [...e.classList].sort().join(".");
        for (const p of (document.body ? document.body.querySelectorAll("*") : [])) {
          if (mixedSlots.length >= 6) break;
          const kids = [...p.children].filter((k) => vis(k) && k.classList.length);
          if (kids.length < 3) continue;
          const groups = {};
          for (const k of kids) (groups[sig(k)] = groups[sig(k)] || []).push(k);
          for (const [g, rows] of Object.entries(groups)) {
            if (rows.length < 3) continue;
            const slots = {};
            for (const r of rows) for (const d of r.querySelectorAll("[class]")) {
              if (d.children.length || !vis(d)) continue;
              const t = d.textContent.trim(); if (!t || t.length > 24) continue;
              const key = [...d.classList].sort().join(".");
              (slots[key] = slots[key] || []).push([kindOf(t), t]);
            }
            for (const [k, vals] of Object.entries(slots)) {
              if (new Set(vals.map((v) => v[0])).size > 1 && mixedSlots.length < 6)
                mixedSlots.push({ row: g.toLowerCase(), slot: "." + k, values: [...new Set(vals.map((v) => v[1]))].slice(0, 5) });
            }
          }
        } }
      // 한글 조판 — 디자인 스킬들은 라틴 글 기준이라 다루지 않는다. 한글이 든 글 요소마다: 여러 줄로 감기는데 word-break 가 keep-all 이
      // 아니면 낱말 가운데서 줄이 바뀐다, 12px 아래 글, 기울임, 20px 아래 글에서 -0.03em 보다 좁힌 자간. 견줄 실제 제품도 같은 방법으로 잰다 (판정이 아니라 사실)
      const hangul = { blocks: 0, wrap_break: 0, tiny: 0, italic: 0, tight: 0 };
      { const HAN = /[가-힣]/, rng = document.createRange();
        for (const e of (document.body ? document.body.querySelectorAll("*") : [])) {
          if (e instanceof SVGElement || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(e.tagName)) continue;
          const texts = [...e.childNodes].filter((n) => n.nodeType === 3 && HAN.test(n.textContent));
          if (!texts.length || !vis(e)) continue;
          const st = getComputedStyle(e), fs = parseFloat(st.fontSize) || 16;
          hangul.blocks++;
          const wraps = texts.some((n) => { rng.selectNodeContents(n); return n.textContent.trim().length >= 8 && rng.getClientRects().length > 1; });
          if (wraps && st.wordBreak !== "keep-all") hangul.wrap_break++;
          if (fs < 12) hangul.tiny++;
          if (st.fontStyle === "italic") hangul.italic++;
          if (fs < 20 && parseFloat(st.letterSpacing) / fs < -0.03) hangul.tight++;  // 한글 본문의 -0.01~-0.02em 은 흔한 조판이다
        } }
      // Every list is cut to its first 15 — _totals keeps how many were found in each list that was cut (and per kind of
      // 'AI tell', tells.<kind>), so a reader can say how many more there are instead of reading the 15 as all of them
      const totals = {};
      const counted = { nameless: out.nameless_total || 0, unlabeled: out.unlabeled_total || 0 };  // listed fewer than found
      for (const k of Object.keys(out)) if (Array.isArray(out[k])) {
        const n = Math.max(out[k].length, counted[k] || 0);
        out[k] = cap(out[k]);
        if (n > out[k].length) totals[k] = n;
      }
      for (const [kind, n] of Object.entries(tellCount)) if (n > out.tells.filter((t) => t.kind === kind).length) totals["tells." + kind] = n;
      out._totals = totals;
      // 첫 화면에서 그림(사진·이미지·그림 판·큰 SVG)이 차지한 면적 — 실제 제품은 내용에 딸린 그림이 화면의 큰 몫을 채운다 (잰 사실로 견준다)
      // The same pictures over the whole page (picWhole) and which file each large one shows (picUse) — the first screen alone hid
      // both: a page built from colour slabs and type had 7% of its area in pictures against 24-63% on six real pages of its
      // field, and one picture file in two sections; four blind verdicts named "flat slabs to the end" and the repeated mug
      let picShare = 0, picWhole = 0; const picUse = new Map();
      { let area = 0; const vh = innerHeight;
        for (const e of (document.body ? document.body.querySelectorAll("*") : [])) {
          const t = e.tagName.toUpperCase();
          const pic = /^(IMG|VIDEO|CANVAS)$/.test(t) || (t === "SVG" && !e.ownerSVGElement)
                      || (!(e instanceof SVGElement) && /url\(/.test(getComputedStyle(e).backgroundImage) && e.children.length === 0 && !(e.innerText || "").trim());
          // 그림 = 그림을 담는 요소(img·video·canvas·svg)나 안에 아무것도 없는 요소의 바탕 이미지. 내용을 담은 요소 뒤에 깐 바탕 무늬는 내용의 그림이 아니다
          if (!pic || !vis(e) || behind(e)) continue;
          const r = e.getBoundingClientRect();
          const w = Math.min(r.right, vw) - Math.max(r.left, 0), h = Math.min(r.bottom, vh) - Math.max(r.top, 0);
          if (w >= 48 && h >= 48) area += w * h;
          if (w >= 48 && r.height >= 48) picWhole += w * r.height;
          if (r.width >= 160 && r.height >= 160) {  // 내용으로 읽히는 크기 — 아래 page.pictures 와 같은 잣대
            const u = e.currentSrc || e.src || ((getComputedStyle(e).backgroundImage.match(/url\(["']?([^"')]+)/) || [])[1]) || "";
            if (u && typeof u === "string") picUse.set(u, (picUse.get(u) || 0) + 1);
          }
        }
        picShare = Math.min(1, area / (vw * vh)); }
      // 페이지 전체의 깊이 — 길이(화면 수)·제목 단 구획·글의 양·큰 그림. 첫 화면만 재면 실제 페이지의 절반 길이인 시안이 같아 보인다
      // (실험: 공개 페이지 시안은 4.3~4.8 화면·구획 4~6곳, 같은 분야 실제 페이지 여덟 곳은 모두 8.9 화면 이상 — 리뷰가 이 차이를 볼 사실이 없었다)
      // height: px — the window may be as tall as the page when it is shot whole, so the reader divides by the screen's height
      // image_area: 그림이 덮은 몫(%) — 첫 화면의 image_area 와 같은 방법, 페이지 전체에서. repeats: 세 번 넘게 나온 같은 글(두 번은 여는 곳과
      // 맺는 곳의 같은 행동이다). same_pictures: 큰 그림 여럿이 보이는 같은 파일. end: 페이지의 끝 화면(맺는 곳)에 놓인 링크와 글 —
      // footer 표시가 없는 페이지도 같은 방법으로 잰다 (실제 페이지 셋 가운데 하나는 footer 요소 없이 맺었다)
      const page = { height: 0, sections: 0, chars: 0, pictures: 0, image_area: 0, repeats: [], same_pictures: [], end: { links: 0, chars: 0 } };
      if (document.body) {
        page.height = Math.max(document.documentElement.scrollHeight, document.body.scrollHeight);
        page.sections = [...document.querySelectorAll("h1,h2")].filter(vis).length;
        page.image_area = Math.round(Math.min(1, picWhole / Math.max(1, vw * page.height)) * 100);
        const fileOf = (u) => (/^data:/.test(u) ? "(inline)" : (u.split(/[?#]/)[0].split("/").filter(Boolean).pop() || u)).slice(0, 40);
        page.same_pictures = [...picUse].filter(([, n]) => n > 1).sort((a, b) => b[1] - a[1]).slice(0, 6).map(([u, n]) => [fileOf(u), n]);
        // one screen at the PC size (1280x800), kept in that proportion at any width: the window is as tall as the page when it is
        // shot whole, so its own height cannot say where the last screen starts
        const endTop = page.height - Math.round(vw * 0.625), said = new Map();
        const tw = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        while (tw.nextNode()) {
          const el = tw.currentNode.parentElement, t = tw.currentNode.textContent.trim();
          if (!(t && el && !/^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(el.tagName) && vis(el))) continue;
          page.chars += t.length;
          if (el.getBoundingClientRect().top + scrollY >= endTop) page.end.chars += t.length;
          const k = t.replace(/\s+/g, " ");
          if (k.length >= 2 && k.length <= 40) said.set(k, (said.get(k) || 0) + 1);  // a label or a short line — a long sentence said twice is caught by reading
        }
        page.repeats = [...said].filter(([, n]) => n >= 3).sort((a, b) => b[1] - a[1]).slice(0, 6);  // the six most repeated — facts for the reader, not a count of defects
        for (const a of document.body.querySelectorAll("a[href]"))
          if (vis(a) && a.getBoundingClientRect().top + scrollY >= endTop) page.end.links++;
        for (const e of document.body.querySelectorAll("img,video,canvas,svg")) {
          if (e.ownerSVGElement || !vis(e) || behind(e)) continue;
          const r = e.getBoundingClientRect();
          if (r.width >= 160 && r.height >= 160) page.pictures++;  // 내용으로 읽히는 크기 — 아이콘·로고·글머리 그림은 세지 않는다
        }
      }
      // 첫 화면 바탕의 밝기와 온도 — 고르게 놓은 점마다 그 자리에 칠해진 바탕색을 재어 평균한다. 방향의 자리(밝다·어둡다, 따뜻하다·
      // 차갑다)가 화면까지 지켜졌는지 견줄 사실 (실험: 어둡고 차가운 브랜드 보드가 화면에서 미색 바탕으로 바뀌었다)
      let bgLight = null, bgWarm = null, bgChroma = null;
      { let L = 0, W = 0, S = 0, n = 0;
        for (let i = 0; i < 16; i++) for (let j = 0; j < 10; j++) {
          const x = (i + 0.5) * vw / 16, y = (j + 0.5) * innerHeight / 10;
          const hit = document.elementsFromPoint(x, y).find((e) => { const c = parse(getComputedStyle(e).backgroundColor); return c && c.a > 0.5; });
          const c = (hit && bgOf(hit)) || white, Y = lum(c);
          L += Y > 0.008856 ? 116 * Math.cbrt(Y) - 16 : 903.3 * Y; W += (c.r - c.b) / 255; S += (Math.max(c.r, c.g, c.b) - Math.min(c.r, c.g, c.b)) / 255; n++;
        }
        if (n) { bgLight = Math.round(L / n); bgWarm = Math.round(W / n * 100); bgChroma = Math.round(S / n * 100); } }
      if (pe) pe.remove();
      unseen.frames = [...document.querySelectorAll("iframe,frame,object,embed")].filter(vis).length;  // their pages are not measured
      return JSON.stringify({ issues: out, variety: { fonts: [...fonts], sizes: [...sizes].sort((a, b) => a - b), text_colors: colors.size,
                                                       radii: [...radii].slice(0, 20), lines: [...lines].slice(0, 20), shadows: shadows.size, buttons: buttonLooks.size,
                                                       mixed_slots: mixedSlots, boxed, image_area: Math.round(picShare * 100), page,
                                                       bg_light: bgLight, bg_warm: bgWarm, bg_chroma: bgChroma, hangul },
                              // the page has its own dialog component — a native confirm()/alert() beside it is the one window
                              // drawn by the browser, not by the product (request5: delete asked through confirm() next to <dialog>s)
                              own_dialog: !!document.querySelector("dialog, [role=dialog], [role=alertdialog]"),
                              // parts the browser draws inside a form control, left in its own look on a page that draws its own controls —
                              // request5: typing in the student search showed the browser's blue × beside the app's own buttons. Measured in
                              // this engine: the search × and the number arrows show only while the field is focused or hovered (no screenshot
                              // shows them); the date icon, the select arrow, the file button and the checkbox/radio/range/progress colour are
                              // always drawn. appearance on the field does not remove the × or the arrows, only a rule on the part does, and a
                              // part's own computed style reads as the field's — so the rules are read, and a rule in any state counts (the
                              // state is when the part shows). request6: a rule for one field must not quiet the others: each field is matched
                              native_widgets: (() => {
                                const PARTS = [
                                  ["search_cancel", "input[type=search]", ["-webkit-search-cancel-button"]],
                                  ["spin", "input[type=number]", ["-webkit-inner-spin-button", "-webkit-outer-spin-button"]],
                                  ["calendar", "input[type=date],input[type=time],input[type=datetime-local],input[type=month],input[type=week]",
                                   ["-webkit-calendar-picker-indicator"]],
                                  ["file", "input[type=file]", ["file-selector-button", "-webkit-file-upload-button"]],
                                  ["select", "select:not([multiple])", ["picker-icon"], "appearance"],
                                  ["accent", "input[type=checkbox],input[type=radio],input[type=range],progress,meter",
                                   ["-webkit-slider-thumb", "-webkit-slider-runnable-track", "-webkit-progress-value", "-webkit-meter-optimum-value"], "accent"]];
                                const NAMES = new Set(PARTS.flatMap((x) => x[2])), STATE = /:(hover|focus-visible|focus-within|focus|active)\b/g;
                                const LOOK = /^(border|background|box-shadow|appearance|-webkit-appearance)/;
                                const bases = {}, look = [];
                                const walk = (r) => {
                                  if (r.selectorText) for (const one of r.selectorText.split(",")) {
                                    const m = one.match(/::([-\w]+)/);
                                    if (m && NAMES.has(m[1])) (bases[m[1]] = bases[m[1]] || []).push(one.slice(0, m.index).replace(STATE, "").trim() || "*");
                                    else if (!one.includes("::") && r.style && [...r.style].some((x) => LOOK.test(x))) look.push(one.replace(STATE, "").trim() || "*");
                                  }
                                  if (r.cssRules) [...r.cssRules].forEach(walk); };
                                for (const rules of sheetRules) [...rules].forEach(walk);
                                // a sheet we may not read could style it: no advice on a guess (said in unseen.sheets_unread)
                                if (unseen.sheets_unread) return [];
                                const seen = (e) => e.getClientRects().length && getComputedStyle(e).visibility !== "hidden";
                                const hits = (e, sels, onError) => sels.some((b) => { try { return e.matches(b); } catch (x) { return onError; } });
                                // the page draws its own controls: a rule giving a border, background or shadow reaches one of its fields or
                                // buttons. A page left all in the browser's look is one look, not a mix
                                if (![...document.querySelectorAll("button,input,select,textarea")].filter(seen).some((e) => hits(e, look, false))) return [];  // every control — one styled past the first 80 counts too
                                const out = [];
                                for (const [kind, sel, parts, own] of PARTS) {
                                  const ruled = parts.flatMap((x) => bases[x] || []);
                                  const left = [...document.querySelectorAll(sel)].filter(seen).filter((e) => {
                                    const cs = getComputedStyle(e);
                                    if (own && cs.appearance === "none") return false;            // the page draws the whole control
                                    if (own === "accent" && cs.accentColor !== "auto") return false;  // the browser draws it in the page's colour
                                    return !hits(e, ruled, true); });
                                  if (left.length) out.push({ kind, el: left.slice(0, 3).map((e) => e.id ? "#" + e.id : e.tagName.toLowerCase()
                                    + (e.type && e.tagName === "INPUT" ? `[type=${e.type}]` : "")).join(", ") + (left.length > 3 ? ` 외 ${left.length - 3}곳` : "") });
                                }
                                return out; })(),
                              unseen: Object.fromEntries(Object.entries(unseen).filter(([, n]) => n > 0)),
                              ms: Math.round(performance.now() - t0) });
    })()"""


# 페이지의 시계를 정한 시각에서 흐르게 — new Date()·Date.now() 가 그 시각부터 실제 시간만큼 지난 값을 낸다 (타이머·간격은 그대로 돈다).
# 인자를 준 new Date(...)·Date.parse·instanceof 는 원래대로 동작한다
NOW_JS = """(() => {
  const T = Date.parse(__NOW__); if (isNaN(T)) return;
  const R = Date, t0 = R.now(), now = () => T + (R.now() - t0);
  function D(...a) { if (!new.target) return new R(now()).toString(); return a.length ? new R(...a) : new R(now()); }
  D.prototype = R.prototype; D.now = now; D.parse = R.parse; D.UTC = R.UTC;
  Object.defineProperty(D, "name", { value: "Date" });
  window.Date = D;
})();"""


# What a visitor does before reading a site that opens with something over it (a sign-up offer, a cookie notice): close it. A
# reference page shot to its end with the offer left open showed the offer in all eleven frames and none of the page (2026-12-23).
# Hidden: open dialogs, and fixed layers that span the viewport and lie on top of it (a fixed backdrop behind the content is the
# page's own look and stays) — never one holding most of the page's text (an app's own shell) —
# and fixed notices at an edge that speak of cookies or consent. A scroll lock the pop-up put on the page goes with it.
UNCOVER_JS = r"""(() => {
  const vw = innerWidth, vh = innerHeight, all = Math.max(1, (document.body.innerText || "").length), closed = [];
  const vis = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none" && parseFloat(s.opacity || "1") > 0.05; };
  const name = (e) => String(e.id || (e.className && e.className.baseVal !== undefined ? e.className.baseVal : e.className) || e.tagName).slice(0, 60);
  const hide = (e) => { e.style.setProperty("display", "none", "important"); closed.push(name(e)); };
  const fixed = [...document.querySelectorAll("body *")].filter((e) => getComputedStyle(e).position === "fixed" && vis(e));
  const at = [0.2, 0.5, 0.8], onTop = (e) => {  // topmost at most of a 3 x 3 grid of points: over the page, not behind it
    let n = 0;
    for (const x of at) for (const y of at) { const hit = document.elementFromPoint(vw * x, vh * y); if (hit && e.contains(hit)) n++; }
    return n > at.length * at.length / 2; };
  const covers = fixed.filter((e) => { const r = e.getBoundingClientRect(); return r.width >= vw * 0.9 && r.height >= vh * 0.9 && onTop(e); });
  const dialogs = [...document.querySelectorAll("dialog[open], [role=dialog], [role=alertdialog], [aria-modal=true]")].filter(vis);
  for (const e of new Set([...covers, ...dialogs])) {
    if ((e.innerText || "").length / all > 0.5) continue;
    if (e.tagName === "DIALOG") { try { e.close(); } catch (x) {} }
    hide(e);
  }
  for (const e of fixed) {
    if (!vis(e)) continue;
    const r = e.getBoundingClientRect();
    if (r.height < vh * 0.6 && (r.top <= 1 || r.bottom >= vh - 1) && /cookie|consent|쿠키|개인정보.{0,12}동의/i.test(e.innerText || "")) hide(e);
  }
  if (closed.length) for (const el of [document.documentElement, document.body]) {
    const s = getComputedStyle(el);
    if (s.overflowY === "hidden") el.style.setProperty("overflow-y", "auto", "important");
    if (el === document.body && s.position === "fixed") el.style.setProperty("position", "static", "important");
  }
  return JSON.stringify(closed);
})()"""


def partial(cur: dict, why: list[str]) -> None:
    """Mark a page result as not covering the whole page: partial=True and partial_why, one Korean line per part left out.
    A caller shows these lines — a clean result from part of a page must not read as the whole page being fine."""
    why = [w for w in why if w]
    if not why:
        return
    cur["partial"] = True
    have = cur.setdefault("partial_why", [])
    have.extend(w for w in why if w not in have)


def scroller_note(scrollers: list[dict], total: int | None = None) -> str:
    """One line for the boxes scrolled inside the page whose content the picture does not hold."""
    if not scrollers:
        return ""
    shown = ", ".join(f"{s['el']} 보이는 {s['shown']}px / 내용 {s['content']}px" for s in scrollers[:3])
    more = max(int(total or 0), len(scrollers)) - min(3, len(scrollers))
    return (f"스크롤 상자 안의 내용이 그림에 다 담기지 않음 — {shown}" + (f" 외 {more}개" if more > 0 else "")
            + " (그림은 상자가 지금 보여 주는 부분만 담는다)")


def finish_marks(cur: dict, full: int, real: int) -> None:
    """What a finished capture did not cover, from what it measured on the way."""
    if cur.get("cut_at") and not cur.get("parts"):
        partial(cur, [f"그림이 페이지 {real}px 중 {cur['cut_at']}px 까지만 담음 (조각 그림 없음)"])
    if cur.get("scrollers"):
        partial(cur, [scroller_note(cur["scrollers"], cur.get("scrollers_total"))])
    if cur.get("between_sheets_unread"):
        partial(cur, [f"스타일시트 {cur['between_sheets_unread']}개를 읽지 못해 (다른 곳의 파일 등) 그 안의 중간 폭은 재지 못함"])


def main() -> int:
    spec = json.loads(sys.argv[1] if len(sys.argv) > 1 else sys.stdin.buffer.read().decode("utf-8-sig"))
    pages = spec.get("pages") or [spec]
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --disable-lcd-text")  # 스크린샷에 글자 색 번짐(서브픽셀) 없이
    os.environ.setdefault("QSG_RHI_PREFER_SOFTWARE_RENDERER", "1")  # no device on the graphics card either (core/screens.capture says why)
    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication

    app = QApplication([])
    results: list[dict] = []
    state = {"i": -1, "cur": None, "timer": None, "between_seen": set()}
    # 검증 중이면 페이지 JS 의 실행 범위도 잰다 — 개발자 도구 연결(CDP)로 V8 커버리지를 받아 케이스마다 파일로 남긴다
    cov_dir = os.environ.get("BEOM_SHOT_COVERAGE")
    dbg = (os.environ.get("QTWEBENGINE_REMOTE_DEBUGGING") or "").rsplit(":", 1)[-1]
    cov = {"ws": None, "pending": {}, "seq": 0}

    class Page(QWebEnginePage):
        def javaScriptConsoleMessage(self, level, message, line, source):  # noqa: N802 — Qt 이름
            if state["cur"] is not None and level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
                state["cur"]["errors"].append(str(message)[:300])

        # 브라우저 기본 대화 상자(alert·confirm·prompt) — 기본 처리는 창을 띄워 답을 기다리는데, 보이지 않는 엔진에서는 아무도 닫지
        # 않아 시간 초과로 끝났다 (실험: 삭제 확인창이 있는 화면을 확인하지 못해 실행이 멈췄다). 툴킷이 답하고 그 글을 남긴다 —
        # 확인 창은 '확인'이 기본, 앞 동작에 {"dialog": "dismiss"} 를 두면 '취소'. 글은 화면에 보인 글과 함께 visible 로 확인할 수 있다.
        def _said(self, kind, msg):
            if state["cur"] is not None:
                state["cur"].setdefault("dialogs", []).append({"kind": kind, "text": str(msg)[:300]})

        def javaScriptAlert(self, origin, msg):  # noqa: N802
            self._said("alert", msg)

        def javaScriptConfirm(self, origin, msg):  # noqa: N802
            self._said("confirm", msg)
            answer = state.get("confirm", True)
            state["confirm"] = True  # 한 번만 — 다음 확인 창은 다시 '확인'
            return answer

        def javaScriptPrompt(self, origin, msg, default):  # noqa: N802
            self._said("prompt", msg)
            answer = state.get("prompt")
            state["prompt"] = None
            return (answer is not None, str(answer if answer is not None else default or ""))

    view = QWebEngineView()
    view.setPage(Page(view))
    view.show()
    kept: list = []  # 자기 신호를 처리하는 중인 객체 — 그 처리 중에 지우면 엔진이 죽는다

    def retire(old_page, old_prof):
        """다 쓴 페이지와 그 비공개 프로필을 지운다 — 페이지가 먼저, 페이지가 사라진 뒤 프로필 (거꾸로면 엔진이 경고하고 프로필이 남는다).
        비공개 프로필마다 렌더러 프로세스가 하나씩 뜬다 — 예전에는 끝날 때까지 붙잡아 두어, 화면 케이스가 40개면 렌더러 40개가 동시에
        떠 있었다 (실험: 검증 중 QtWebEngineProcess 가 2~3초마다 하나씩 늘었다)."""
        if old_prof is not None:
            old_page.destroyed.connect(old_prof.deleteLater)
        old_page.deleteLater()

    def fresh_page():
        """새 비공개 프로필의 페이지 — 저장소가 비어 있다 (같은 주소의 앞 케이스가 남긴 기록이 보이지 않게)."""
        prof = QWebEngineProfile(view)  # 이름 없는 프로필은 디스크에 남기지 않는 비공개 프로필
        page = Page(prof, view)
        page._wb_prof = prof
        old = view.page()
        view.setPage(page)
        # 지금은 옛 페이지의 신호(로드 완료·스크립트 결과)를 처리하는 중일 수 있다 — 화면에서 뗀 뒤, 남은 신호가 다 지나간 다음에 지운다
        QTimer.singleShot(2000, lambda: retire(old, getattr(old, "_wb_prof", None)))

    def cdp_send(method, params=None, cb=None):
        cov["seq"] += 1
        cov["pending"][cov["seq"]] = cb
        cov["ws"].sendTextMessage(json.dumps({"id": cov["seq"], "method": method, "params": params or {}}))

    def cdp_msg(text):
        try:
            m = json.loads(text)
        except ValueError:
            return
        if m.get("method") == "Debugger.scriptParsed":
            # 스크립트가 문서 어디서 시작하는지 — HTML 안에 직접 쓴 <script> 의 실행 범위를 HTML 파일의 줄에 맞출 때 쓴다
            p = m.get("params") or {}
            cov.setdefault("scripts", {})[p.get("scriptId")] = [p.get("startLine", 0), p.get("startColumn", 0)]
            return
        cb = cov["pending"].pop(m.get("id"), None) if "id" in m else None
        if cb:
            cb(m.get("result") if "result" in m else {"error": m.get("error")})

    def cov_start(idx, then):
        """빈 페이지(about:blank)에서 측정을 켠 뒤 대상 주소로 간다 — 처음 불릴 때 도는 코드까지 잰다. 예전에는 대상을 연 뒤 측정을
        켜고 다시 불러와서, 서버의 GET 이 두 번 일어나 결과가 측정하지 않은 쪽과 달라질 수 있었다. 안 되면 재지 않고 이어 간다."""
        from PySide6.QtWebSockets import QWebSocket
        cur = state["cur"]
        ws = QWebSocket()
        cov.update(ws=ws, pending={}, scripts={})
        ws.textMessageReceived.connect(cdp_msg)

        def go(on):
            if idx == state["i"] and cur.get("_cov") == "connecting":
                cur["_cov"] = "on" if on else "failed"
                QTimer.singleShot(0, then)
        QTimer.singleShot(8000, lambda: go(False))
        # 디버거는 스크립트 위치를 받으려고만 켠다 — 페이지의 debugger 문에서 멈추지 않게 모든 멈춤을 건너뛴다
        ws.connected.connect(lambda: cdp_send("Profiler.enable", {}, lambda r: cdp_send("Debugger.enable", {}, lambda rd: cdp_send(
            "Debugger.setSkipAllPauses", {"skip": True}, lambda rs: cdp_send(
                "Profiler.startPreciseCoverage", {"callCount": True, "detailed": True}, lambda r2: go(True))))))
        ws.open(QUrl(f"ws://127.0.0.1:{dbg}/devtools/page/{view.page().devToolsId()}"))

    def cov_take(idx, then):
        """케이스가 끝날 때 — 실행 범위와, 브라우저가 받은 스크립트의 내용 지문(파일과 같은지 툴킷이 확인한다)을 남긴다."""
        cur = state["cur"]
        if cur.get("_cov") != "on" or cov["ws"] is None:
            then()
            return
        page_url = view.page().url().toString()

        def done(r):
            import hashlib
            import urllib.request
            from urllib.parse import urlsplit
            here = urlsplit(page_url).netloc
            # 같은 서버(검증 서버)의 스크립트만 — 바깥(CDN) 스크립트는 프로젝트 파일이 아니고, 받으러 가면 느려진다
            scripts = [x for x in (r or {}).get("result") or []
                       if str(x.get("url", "")).startswith(("http://", "https://")) and urlsplit(x["url"]).netloc == here]
            for x in scripts:  # 문서 안 시작 위치 (외부 .js 파일은 0,0 — HTML 안 <script> 는 그 블록이 시작하는 줄·칸)
                x["start"] = (cov.get("scripts") or {}).get(x.get("scriptId"), [0, 0])
            from beom_workbench.core import sourcemap

            def fetch(u):
                with urllib.request.urlopen(u, timeout=5) as resp:  # noqa: S310 — 검증 서버(127.0.0.1)
                    return resp.read()
            sources, maps = {}, {}
            for x in scripts:
                try:
                    body = fetch(x["url"])
                except Exception:  # noqa: BLE001 — 못 받으면 그 스크립트는 파일과 맞춰 보지 못한다
                    continue
                sources[x["url"]] = hashlib.sha256(body).hexdigest()
                path = urlsplit(x["url"]).path
                if "/node_modules/" in path or path.startswith(("/@vite/", "/@id/", "/@react-refresh")):
                    continue  # 개발 서버의 라이브러리·자체 스크립트 — 프로젝트 파일이 아니다
                seen_maps = cov.setdefault("maps_seen", set())
                if x["url"] in seen_maps:
                    continue  # 같은 검증에서 앞 화면이 이미 남긴 맵 — 툴킷은 화면들의 맵을 합쳐 쓴다 (화면마다 같은 맵을 다시 쓰지 않는다)
                # 빌드 도구가 바꿔 보낸 코드(Vue·JSX·TS)는 소스맵으로 원래 파일의 줄에 맞춘다 — 받은 코드의 줄 시작 자리와 맵을 남긴다
                text = body.decode("utf-8", "replace")
                try:
                    m = sourcemap.find(text, x["url"], fetch)
                except Exception:  # noqa: BLE001 — 맵이 깨졌으면 그 스크립트는 원래 파일로 못 맞춘다 (전처럼 '못 잼')
                    m = None
                if m:
                    seen_maps.add(x["url"])
                    maps[x["url"]] = {"map": {k: m.get(k) for k in ("sources", "sourceRoot", "sourcesContent", "mappings")},
                                      "starts": sourcemap.u16_line_starts(text)}
            try:
                Path(cov_dir, f"page-{idx}.json").write_text(json.dumps({"url": page_url, "result": scripts, "sources": sources,
                                                                         "maps": maps}), encoding="utf-8")
            except OSError:
                pass
            ws = cov["ws"]
            cov["ws"] = None
            kept.append(ws)  # 자기 신호를 처리하는 중에 지우면 엔진이 죽는다 — 닫기·다음 케이스는 다음 차례에, 지우기는 그 뒤에
            QTimer.singleShot(0, lambda: (ws.close(), then()))
            QTimer.singleShot(2000, lambda: (kept.remove(ws) if ws in kept else None, ws.deleteLater()))
        cdp_send("Profiler.takePreciseCoverage", {}, done)
        QTimer.singleShot(8000, lambda: idx == state["i"] and cov["ws"] is not None and (cov.update(ws=None), then()))

    def next_page(expected=None):
        if expected is not None and state["i"] != expected:
            return
        if state["cur"] is not None:
            if state["timer"]:
                state["timer"].stop()
            completed = {k: v for k, v in state["cur"].items() if not k.startswith("_")}
            results.append(completed)
            if spec.get("stream_pages"):
                packet = {"shot_index": state["i"], "shot": completed}
                sys.stdout.buffer.write(json.dumps(packet, ensure_ascii=False).encode("utf-8", "replace") + b"\n")
                sys.stdout.flush()
        state["i"] += 1
        if state["i"] >= len(pages):
            app.quit()
            return
        p = pages[state["i"]]
        state["cur"] = {"ok": False, "found": [], "missing": [], "selectors_missing": [], "errors": [], "out": p.get("out")}
        state["confirm"], state["prompt"] = True, None
        view.resize(int(p.get("width") or 1280), int(p.get("height") or 800))
        guard = QTimer()
        guard.setSingleShot(True)
        guard.timeout.connect(lambda i=state["i"]: timed_out() if state["i"] == i else None)
        guard.start(int(p.get("timeout_ms") or 30000))
        state["timer"] = guard
        # the page's time is a progress window, not a whole-page clock: each finished stage (the page check, the audit, a width,
        # a slice) restarts it, so a page that keeps measuring is never cut; one stage that hangs for timeout_ms is. (The caller
        # has no whole-capture clock any more — screens.capture ends the engine only when it does nothing at all.)
        import time as _time
        state["deadline"] = _time.monotonic() + int(p.get("timeout_ms") or 30000) / 1000
        url = p["url"]
        target = QUrl(url) if "://" in url or url.startswith(("data:text/html;charset=utf-8;base64,", "data:text/html;base64,")) else QUrl.fromLocalFile(url)
        if state["i"] > 0:
            fresh_page()  # 케이스마다 빈 저장소에서 — 첫 페이지는 방금 만든 페이지 그대로
        if p.get("now"):  # 케이스가 정한 '지금' — 문서가 만들어질 때 Date 를 바꾼다 (새로고침해도 페이지의 스크립트로 남는다)
            from PySide6.QtWebEngineCore import QWebEngineScript
            sc = QWebEngineScript()
            sc.setName("wb-now")
            sc.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            sc.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
            sc.setRunsOnSubFrames(True)
            sc.setSourceCode(NOW_JS.replace("__NOW__", json.dumps(str(p["now"]))))
            view.page().scripts().insert(sc)
        if p.get("cookies") and target.scheme() in ("http", "https"):
            # 사용자가 앱 브라우저에서 로그인하고 허락한 사이트 — 그 로그인 상태로 연다 (쿠키는 툴킷 홈에서, 에이전트는 받지 않는다)
            from PySide6.QtNetwork import QNetworkCookie
            from PySide6.QtCore import QByteArray, QDateTime
            store = view.page().profile().cookieStore()
            origin = QUrl(f"{target.scheme()}://{target.host()}")
            for c in p["cookies"]:
                ck = QNetworkCookie(QByteArray(str(c.get("name", "")).encode()), QByteArray(str(c.get("value", "")).encode()))
                if c.get("domain"):
                    ck.setDomain(str(c["domain"]))
                ck.setPath(str(c.get("path") or "/"))
                ck.setSecure(bool(c.get("secure")))
                ck.setHttpOnly(bool(c.get("httpOnly")))
                if c.get("expires"):
                    ck.setExpirationDate(QDateTime.fromSecsSinceEpoch(int(c["expires"])))
                store.setCookie(ck, origin)
            QTimer.singleShot(250, lambda: view.load(target))  # 쿠키를 넣는 일은 비동기 — 들어간 뒤에 연다
        elif cov_dir and dbg and target.scheme() in ("http", "https"):
            state["cur"]["_cov"] = "starting"
            state["cur"]["_target"] = target
            view.load(QUrl("about:blank"))  # 측정을 켤 빈 페이지 — 켜고 나서 대상으로 간다 (loaded 에서)
        else:
            view.load(target)

    def progressed():
        """A stage of the current page finished — its time window starts again (see the page guard)."""
        import time as _time
        ms = int(pages[state["i"]].get("timeout_ms") or 30000)
        if state.get("timer") is not None:
            state["timer"].start(ms)
        state["deadline"] = _time.monotonic() + ms / 1000

    def timed_out():
        """The page's time ran out part-way. Whatever was done stays in the result, marked as partial with what was left
        undone — before, the picture's slices or the in-between widths stopped where the timer fired and read as complete."""
        cur, p = state["cur"], pages[state["i"]]
        cur["errors"].append("시간 초과")
        why = []
        if cur.get("_checked"):  # the page opened and its check ran; the stages after it did not all finish
            if p.get("audit") and not cur.get("audit"):
                why.append("화면 점검(audit)이 끝나기 전에 시간이 다 됨")
            if "between" in cur and not cur.get("_between_done"):
                why.append(f"중간 폭 점검이 {len(cur['between'])}/{len(cur.get('_between_ws') or [])}개 폭에서 멈춤")
            if p.get("out") and not cur.get("_shot"):
                why.append("그림을 찍기 전에 시간이 다 됨")
            elif cur.get("parts") is not None and not cur.get("_parts_done"):
                why.append(f"조각 그림이 {len(cur['parts'])}장에서 멈춤 — 페이지 끝까지 이어 찍지 못함")
        partial(cur, why)
        next_page()

    def checked(raw, idx):
        if idx != state["i"]:  # 늦게 온 결과 (시간 초과로 이미 다음 페이지) — 버린다
            return
        p, cur = pages[state["i"]], state["cur"]
        if cur.get("_checked"):
            return
        cur["_checked"] = True
        progressed()
        try:
            res = json.loads(raw) if isinstance(raw, str) else None
        except ValueError:
            res = None
        if res is None:  # 페이지가 이동하는 중이라 결과를 못 읽음 — 없는 것으로 본다 (조용히 통과시키지 않게)
            cur["errors"].append("화면 확인 결과를 읽지 못함 (페이지가 이동 중이었을 수 있음)")
            res = {"missing": list(p.get("visible") or []), "smissing": list(p.get("selectors") or [])}
        said = " ".join(d["text"] for d in cur.get("dialogs") or [])
        miss = [t for t in res.get("missing", []) if not (said and str(t) in said)]  # 대화 상자에 뜬 글도 사용자가 본 글이다
        if p.get("dump"):  # 문서 받기 — 스크립트로 그린 페이지의 글과 링크
            cur.update(text=res.get("text") or "", links=res.get("links") or [], pw=bool(res.get("pw")),
                       visible_password=bool(res.get("visiblePassword")), visual=bool(res.get("visual")))
        cur.update(ok=True, title=res.get("title"), found=res.get("found", []) + [t for t in res.get("missing", []) if t not in miss],
                   missing=miss, selectors_missing=res.get("smissing", []))
        if cur.get("_seen"):
            # every control seen and pressed — the untouched-controls gate reads these; a cut list hid controls past the cap
            cur["controls"] = {"seen": dict(cur["_seen"]), "used": sorted(cur.get("_used") or [])}
        w, h = int(p.get("width") or 1280), int(p.get("height") or 800)
        unc = any(isinstance(a, dict) and a.get("uncover") for a in p.get("actions") or [])  # a visitor's closing of pop-ups (UNCOVER_JS)

        def note_closed(raw):
            try:
                names = json.loads(raw) if isinstance(raw, str) else raw
            except ValueError:
                names = []
            if isinstance(names, list) and names:
                cur.setdefault("uncovered", []).extend(str(x) for x in names)
        real = max(h, int(res.get("height") or h)) if p.get("full_page", True) else h
        # 창 하나는 이 높이까지 (그래픽 버퍼 한계) — 더 긴 페이지는 조각 그림으로 이어 찍는다. scroll: 창을 화면 높이 그대로 두고 사람이
        # 스크롤하듯 한 화면씩 이어 찍는다 — 창을 페이지 높이로 늘리면 화면 높이에 맞춘 배치(100vh·고정 영역)가 늘어나고, 점검도 그 높이로 잰다
        full = h if p.get("scroll") else min(real, SLAB)
        view.resize(w, full)

        def snap():
            return view.grab().copy(0, 0, w, full)  # 스크롤바 자리(넓힌 만큼)는 잘라 낸다

        def settle(then, prev=None, left=SETTLE_LOOKS):
            """Go on once the picture stands still: two looks in a row are the same and no image in view is still loading. A fixed
            200 ms caught elements that fade in on scroll half-transparent, and reviewers read that as washed-out design. A page
            that never stands still (a looping animation, a clock) is shot as it is after SETTLE_LOOKS looks."""
            if idx != state["i"]:
                return

            def look(loading):
                if idx != state["i"]:
                    return
                now = snap().toImage()
                if left <= 0 or (prev is not None and not loading and now == prev):
                    return then()
                QTimer.singleShot(SETTLE_MS, lambda: settle(then, now, left - 1))
            view.page().runJavaScript(LOADING_JS, 0, look)

        def shoot():
            if idx != state["i"]:
                return
            if unc and not cur.get("_uncovered"):
                # once more right before the first picture: an offer that opened while the page settled (after the action) covered it
                cur["_uncovered"] = True
                return view.page().runJavaScript(UNCOVER_JS, 0, lambda r: (note_closed(r), QTimer.singleShot(150, shoot)))
            if full < real and "_sb" not in cur:
                # 창 높이 상한보다 긴 페이지만 스크롤바가 생겨 그 폭만큼 내용이 좁아졌다 (휴대폰 너비면 배치가 바뀐다) — 그 폭을 재어 창을
                # 그만큼 넓히고 찍은 뒤 잘라 낸다. 내용 폭은 정한 너비 그대로다 (엔진의 스크롤바 끄기 설정은 이 엔진에서 듣지 않았다)
                def widened(sb):
                    cur["_sb"] = int(sb or 0)
                    if cur["_sb"] > 0:
                        view.resize(w + cur["_sb"], full)
                    QTimer.singleShot(150, shoot)
                view.page().runJavaScript("window.innerWidth - document.documentElement.clientWidth", 0, widened)
                return
            # 웹 글꼴이 다 올 때까지 (최대 4초) — 한글 웹 글꼴은 글자 범위마다 나눠 받아서, 일찍 찍으면 몇 글자만 대체 글꼴로 보이고
            # 디자인 점검도 대체 글꼴 크기로 잰다. 화면 크기를 바꾸면 새로 보이는 글자의 글꼴 조각을 더 받는다.
            if not cur.get("_fonts_done"):
                cur.setdefault("_fonts_t", 0)

                def fonts(status):
                    if idx != state["i"]:
                        return
                    if status == "loading" and cur["_fonts_t"] < 4000:
                        cur["_fonts_t"] += 150
                        QTimer.singleShot(150, shoot)
                        return
                    cur["_fonts_done"] = True
                    shoot()
                view.page().runJavaScript(FONTS_JS, 0, fonts)
                return
            if not cur.get("_settled"):  # entrance fades and scroll-linked scenes finish before anything is measured or shot
                def rested():
                    cur["_settled"] = True
                    shoot()
                return settle(rested)
            if p.get("audit") and "audit" not in cur:  # 디자인 점검 — 찍기 전에 이 크기 그대로 잰다
                def audited(r):
                    try:
                        cur["audit"] = json.loads(r) if isinstance(r, str) else None
                    except ValueError:
                        cur["audit"] = None
                    if cur["audit"] is None:
                        partial(cur, ["화면 점검(audit) 결과를 읽지 못함 (페이지가 이동 중이었을 수 있음)"])
                    progressed()
                    shoot()
                view.page().runJavaScript(AUDIT_JS, 0, audited)
                return
            if p.get("audit") and p.get("audit_from") and "between" not in cur:
                return between(shoot)
            if p.get("out") and "_scrollers" not in cur:  # at the size the picture is taken
                def scrollers(raw):
                    if idx != state["i"]:
                        return
                    cur["_scrollers"] = True
                    try:
                        got = json.loads(raw) if isinstance(raw, str) else None
                    except ValueError:
                        got = None
                    if isinstance(got, dict) and got.get("list"):
                        cur["scrollers"] = got["list"]
                        if int(got.get("total") or 0) > len(got["list"]):
                            cur["scrollers_total"] = int(got["total"])
                    shoot()
                view.page().runJavaScript(SCROLLERS_JS, 0, scrollers)
                return
            if p.get("out"):
                img = snap()
                if not img.save(p["out"]):
                    cur["ok"] = False
                    cur["errors"].append("화면 그림 저장 실패")
                    partial(cur, ["화면 그림을 저장하지 못했습니다."])
                else:
                    cur["_shot"] = True
                if full < real:
                    cur["cut_at"] = full  # 한 장은 창 높이 상한까지 — 나머지는 조각 그림(parts)에 이어 찍는다
                # scroll: 한 장이 첫 화면뿐이라 그보다 조금만 길어도 조각으로 이어 찍는다 — 아니면 그 아래가 어디에도 남지 않는다
                if p.get("parts") and real > (h if p.get("scroll") else h * 1.5):
                    # 긴 페이지는 한 장으로 열면 줄여 보여 글자·간격을 읽을 수 없다 — 화면 높이씩 잘라 함께 남긴다 (실험: 디자이너가
                    # 셸로 페이지를 잘라 찍는 임시 파일을 만들었다). 창 높이 상한보다 긴 페이지는 스크롤하며 다음 구간을 이어 찍어
                    # 끝까지 남긴다 — 예전에는 상한에서 말없이 끊겨, 휴대폰 너비의 긴 보드 아래쪽을 보려고 디자이너가 iframe 을
                    # 위로 밀어 올린 임시 파일을 만들었다
                    stem = p["out"][:-4] if p["out"].lower().endswith(".png") else p["out"]
                    cur["parts"] = []

                    def slice_slab(slab, top):
                        for y in range(0, min(full, real - top), h):
                            part = f"{stem}-part{len(cur['parts']) + 1}.png"
                            if slab.copy(0, y, w, min(h, real - top - y, full - y)).save(part):
                                cur["parts"].append(part)
                            else:
                                cur["ok"] = False
                                partial(cur, ["페이지 조각 그림을 저장하지 못했습니다."])
                        progressed()

                    def next_slab(top):
                        if idx != state["i"]:
                            return
                        if top >= real:
                            cur["_parts_done"] = True
                            return finish()
                        # at once — a page with scroll-behavior: smooth would still be moving when the slab is read
                        # uncover: an offer that opened while the visitor read on is closed before the next frame too
                        def scrolled(raw):
                            if idx != state["i"]:
                                return
                            try:
                                got = json.loads(raw) if isinstance(raw, str) else {}
                            except ValueError:
                                got = {}
                            note_closed(got.get("closed"))
                            QTimer.singleShot(200, lambda: settle(lambda: grab_slab(top, int(got.get("at") or 0))))
                        view.page().runJavaScript("(() => { const c = %s; try { window.scrollTo({ left: 0, top: %d, behavior: 'instant' }); } "
                                                  "catch (e) { window.scrollTo(0, %d); } return JSON.stringify({ at: window.scrollY, closed: c }); })()"
                                                  % (UNCOVER_JS if unc else "'[]'", top, top), 0, scrolled)

                    def grab_slab(top, at):
                        if idx != state["i"]:
                            return
                        slab = snap()
                        # 문서 끝에서는 스크롤이 덜 간다 (at < top) — 이미 찍은 줄을 건너 새 줄부터 자른다
                        skip = max(0, top - at)
                        slice_slab(slab.copy(0, skip, w, full - skip), top)
                        next_slab(top + full)
                    slice_slab(img, 0)
                    if real > full:
                        return next_slab(full)
                    cur["_parts_done"] = True
            finish()

        def finish():
            cur["height"] = real if cur.get("parts") else full
            if cur.get("cut_at") and not cur.get("parts"):
                cur["height_total"] = real  # 한 장이 끝까지 담지 못했다 — 부른 쪽이 알린다
            finish_marks(cur, full, real)
            if state["timer"]:
                state["timer"].stop()
            cov_take(idx, lambda: next_page(idx))

        def between(done):
            # The layout checks again at each width where the page's layout changes between the narrow width also measured
            # (audit_from) and this one — same page, same state, only the window narrower; then back to this width to shoot.
            # A width with something broken leaves its own picture, so the agent sees what the numbers say.
            cur["between"] = []
            stem = p["out"][:-4] if str(p.get("out") or "").lower().endswith(".png") else p.get("out")

            def widths(raw):
                if idx != state["i"]:
                    return
                try:
                    got = json.loads(raw) if isinstance(raw, str) else {}
                    ws = [int(x) for x in got.get("widths") or []]
                    unread = int(got.get("unread") or 0)
                except (ValueError, TypeError, AttributeError):
                    ws, unread = [], 0
                    partial(cur, ["중간 폭을 고르는 스타일 읽기에 실패해 중간 폭을 재지 못함"])
                if unread:
                    cur["between_sheets_unread"] = unread
                cur["_between_ws"] = ws
                step(ws)

            def step(ws):
                if idx != state["i"]:
                    return
                if not ws:
                    cur["_between_done"] = True
                    view.resize(w + cur.get("_sb", 0), full)
                    QTimer.singleShot(200, done)
                    return
                n = ws[0]
                if cur["between"]:
                    progressed()  # the width before this one was measured
                import time as _time
                now = _time.monotonic()
                cur.setdefault("_between_t0", now)
                done_n = len(cur["between"])
                per = (now - cur["_between_t0"]) / done_n if done_n else 1.0  # measured cost of one width so far
                timeout_s = int(p.get("timeout_ms") or 30000) / 1000
                reserve = min(10.0, timeout_s * 0.25)  # time kept for the picture after the widths
                if now + per + reserve > state.get("deadline", float("inf")):
                    # out of the page's time: the widths left are not measured — reported as unread, never a killed capture
                    for left in ws:
                        cur["between"].append({"width": left, "issues": {}, "unread": True, "not_measured": True})
                    partial(cur, [f"페이지 시간 안에 중간 폭 {len(ws)}개({', '.join(f'{x}px' for x in ws[:6])}"
                                  f"{' …' if len(ws) > 6 else ''})를 재지 못함 — 읽지 않은 폭으로 남김"])
                    cur["_between_done"] = True
                    view.resize(w + cur.get("_sb", 0), full)
                    QTimer.singleShot(200, done)
                    return
                view.resize(n, full)

                def sized(sb):
                    if idx != state["i"]:
                        return
                    sb = int(sb or 0)
                    if sb > 0:  # the page grew past the window at this width: keep the content n wide, as at the main width
                        view.resize(n + sb, full)
                    QTimer.singleShot(250, lambda: view.page().runJavaScript(AUDIT_JS, 0, lambda r: measured(n, sb, r, ws[1:])))
                QTimer.singleShot(150, lambda: view.page().runJavaScript(
                    "window.innerWidth - document.documentElement.clientWidth", 0, sized))

            def measured(n, sb, raw, rest):
                if idx != state["i"]:
                    return
                try:
                    a = json.loads(raw) if isinstance(raw, str) else None
                except ValueError:
                    a = None
                iss = (a or {}).get("issues") or {}
                row = {"width": n, "issues": {k: iss[k] for k in BETWEEN_KEYS if iss.get(k)}}
                tot = {k: v for k, v in (iss.get("_totals") or {}).items() if k in row["issues"]}
                if tot:
                    row["totals"] = tot  # how many were found in a list cut to its first 15
                if a is None:
                    row["unread"] = True
                    partial(cur, [f"중간 폭 {n}px 의 점검 결과를 읽지 못함"])
                if row["issues"] and stem:
                    row["out"] = f"{stem}-w{n}.png"
                    if not view.grab().copy(0, 0, n, min(full, SLAB)).save(row["out"]):
                        row.pop("out", None)
                        cur["ok"] = False
                        partial(cur, [f"폭 {n} 그림을 저장하지 못했습니다."])
                cur["between"].append(row)
                step(rest)

            def screen(key):
                # Once per screen as it is drawn after the actions, not once per starting address: request5 opened /#/classes by
                # clicking the menu from /, and the classes table that broke at 961px was never measured there — the address it
                # started from had been measured already, and its other start (/#/classes) was first measured with a dialog over it
                if idx != state["i"]:
                    return
                cur["screen"] = str(key or "")  # which screen this state drew — the screen review picks one picture per screen by it
                k = f"{p.get('between_group') or ''}|{key}"
                if k in state["between_seen"]:
                    cur["between_same"] = True
                    cur["_between_done"] = True
                    done()
                    return
                state["between_seen"].add(k)
                view.page().runJavaScript(WIDTHS_JS % (int(p["audit_from"]), w), 0, widths)
            view.page().runJavaScript(SCREEN_JS, 0, screen)

        QTimer.singleShot(300, shoot)

    # 화면 동작 — 사람이 하듯 진짜 입력으로. 예전에는 자바스크립트로 만든 가짜 키보드·클릭 이벤트를 보내, Tab 으로 포커스가 옮겨
    # 가지 않고(:focus-visible 확인이 실패) 기본 동작(Enter·Space)을 흉내 내야 했다. 이제 키는 브라우저 엔진에 진짜 키 입력으로,
    # 클릭은 요소 한가운데를 진짜 마우스로 누른다 (다른 요소에 가려져 있으면 사람도 못 누른다 — 그렇다고 알린다).
    # 값 채우기(fill)는 입력칸에 값을 넣고 input·change 를 알린다 (한글 같은 글자는 키 입력으로 보낼 수 없어서).
    FILL_JS = """((a) => {
      const el = (() => { try { return document.querySelector(a.fill); } catch (e) { return null; } })();
      if (!el) return "입력할 요소 없음: " + a.fill;
      el.focus();
      const d = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value");
      if (d && d.set) d.set.call(el, String(a.value ?? "")); else el.value = String(a.value ?? "");
      el.dispatchEvent(new Event("input", { bubbles: true })); el.dispatchEvent(new Event("change", { bubbles: true }));
      return "";
    })(%s)"""
    # 화면에 보이는 누를 수 있는 것(단추·링크·펼치기·고르기) — 동작 하나마다·확인 직전에 모아, 어느 케이스도 누르지 않은 단추를 툴킷이
    # 알린다 (실험: 저장 뒤 알림에 뜨는 '열기'·'엑셀로 열기'를 누르는 케이스가 없어 동작하지 않는 단추가 검증을 통과했다).
    # 같은 글의 단추가 여러 줄에 있으면(줄마다 '모듈 바꾸기') 하나로 센다 — 이름은 태그·id·보이는 글
    # 같은 단추는 하나로 센다 — 개수·번호가 붙은 글('전체 3' = '전체 4')은 숫자를 지우고, 글이 데이터에서 온 단추(data-* 값이 글에 든 태그·
    # 항목 이름 단추)는 글 대신 모양(태그·id·data 속성 이름)으로. 클래스는 고른 상태에 따라 바뀌어 쓰지 않는다 (실험 197: '전체 3·4·5'와
    # 태그 이름마다 다른 단추로 세어 개수만 다른 화면 케이스를 여섯 개 더 만들었다)
    CTRL_KEY = """const ctrlKey = (el) => { const t = (el.innerText || el.value || el.getAttribute("aria-label") || el.title || "")
        .trim().replace(/\\s+/g, " ").slice(0, 40);
        const data = [...el.attributes].filter((a) => a.name.startsWith("data-"));
        const fromData = data.some((a) => a.value && t.includes(a.value));
        // 어느 묶음 안의 단추인지 (id 가 있는 가장 가까운 조상, 숫자는 #) — 서로 다른 목록의 같은 태그 단추를 하나로 세지 않게
        const box = el.parentElement && el.parentElement.closest("[id]"), at = box ? "@" + box.id.replace(/[0-9]+/g, "#") : "";
        const shape = el.tagName.toLowerCase() + (el.id ? "#" + el.id : "") + (data.length ? "[" + data.map((a) => a.name).sort().join(",") + "]" : "") + at;
        return [shape + "|" + (fromData ? "*" : t.replace(/[0-9]+/g, "#")), t || (el.id ? "#" + el.id : el.tagName.toLowerCase())]; };"""
    CONTROLS_JS = """(() => { %s const out = {};
      const q = "button, a[href], [role=button], input[type=button], input[type=submit], input[type=reset], summary, select";
      for (const el of document.querySelectorAll(q)) {
        const r = el.getBoundingClientRect(), st = getComputedStyle(el);
        if (!r.width || !r.height || st.visibility === "hidden" || el.disabled || el.closest("[hidden],[aria-hidden=true]")) continue;
        const [k, t] = ctrlKey(el); out[k] = t; }
      return JSON.stringify(out); })()""" % CTRL_KEY
    # 동작이 쓴 단추 — 누른 요소(안의 글자를 눌렀어도 그 단추), 폼 입력칸에서 Enter 면 그 폼의 제출 단추
    USED_JS = """((sel, enter) => { %s let el; try { el = sel ? document.querySelector(sel) : document.activeElement; } catch (e) { el = null; }
      if (!el) return "[]";
      const c = el.closest("button, a[href], [role=button], input[type=button], input[type=submit], input[type=reset], summary, select") || el;
      const got = [ctrlKey(c)[0]];
      if (enter && el.form) for (const b of el.form.querySelectorAll("button:not([type=button]), input[type=submit]")) got.push(ctrlKey(b)[0]);
      return JSON.stringify(got); })(%%s, %%s)""" % CTRL_KEY

    def note_controls(raw):
        try:
            seen = json.loads(raw) if isinstance(raw, str) else {}
        except ValueError:
            seen = {}
        if isinstance(seen, dict) and state["cur"] is not None:
            state["cur"].setdefault("_seen", {}).update(seen)

    def note_used(raw):
        try:
            used = json.loads(raw) if isinstance(raw, str) else []
        except ValueError:
            used = []
        if isinstance(used, list) and state["cur"] is not None:
            state["cur"].setdefault("_used", set()).update(str(x) for x in used)

    AIM_JS = """((sel, focus) => {
      let el; try { el = sel ? document.querySelector(sel) : document.activeElement; } catch (e) { el = null; }
      if (!el) return JSON.stringify({ missing: true });
      el.scrollIntoView({ block: "center", inline: "center" });
      if (focus) { if (el.focus) el.focus(); return JSON.stringify({ ok: true }); }
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) return JSON.stringify({ hidden: true });
      const x = r.left + r.width / 2, y = r.top + r.height / 2, top = document.elementFromPoint(x, y);
      return JSON.stringify({ x, y, covered: !(top && (top === el || el.contains(top))),
                              by: top && top !== el && !el.contains(top) ? (top.id ? "#" + top.id : top.tagName.toLowerCase()) : null });
    })(%s, %s)"""
    KEYS = {"enter": "Key_Return", "return": "Key_Return", "tab": "Key_Tab", "escape": "Key_Escape", "esc": "Key_Escape",
            "space": "Key_Space", "spacebar": "Key_Space", " ": "Key_Space", "backspace": "Key_Backspace", "delete": "Key_Delete",
            "arrowup": "Key_Up", "arrowdown": "Key_Down", "arrowleft": "Key_Left", "arrowright": "Key_Right", "up": "Key_Up",
            "down": "Key_Down", "left": "Key_Left", "right": "Key_Right", "home": "Key_Home", "end": "Key_End",
            "pageup": "Key_PageUp", "pagedown": "Key_PageDown"}
    MODS = {"shift": "ShiftModifier", "ctrl": "ControlModifier", "control": "ControlModifier", "alt": "AltModifier",
            "meta": "MetaModifier", "cmd": "MetaModifier"}
    if sys.platform == "darwin":  # macOS 의 Qt 는 ControlModifier 가 Cmd — 'ctrl+s' 케이스가 OS 마다 다른 키가 되지 않게 바꿔 둔다
        MODS.update({"ctrl": "MetaModifier", "control": "MetaModifier", "meta": "ControlModifier", "cmd": "ControlModifier"})

    def double_click(w, at) -> None:
        """진짜 더블클릭 — 누르기·떼기 두 번을 짧은 간격의 시각으로 보낸다. 브라우저 엔진은 이벤트 시각과 자리로 클릭 횟수를 세어
        dblclick 을 만든다. QTest.mouseDClick 은 Qt 의 '더블클릭' 이벤트 하나를 보내는데 엔진이 이를 클릭 횟수로 세지 않고, QTest 의
        클릭 두 번은 우연한 더블클릭을 막으려 시각을 더블클릭 간격만큼 벌려 두 번의 한 번 클릭이 된다."""
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QApplication
        import time
        local = QPointF(at)
        glob = QPointF(w.mapToGlobal(at))
        t0 = int(time.monotonic() * 1000)
        seq = [(QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton),
               (QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)]
        for i, (kind, buttons) in enumerate(seq):
            ev = QMouseEvent(kind, local, glob, Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier)
            ev.setTimestamp(t0 + 40 * i)
            QApplication.sendEvent(w, ev)


    def send_key(spec: str) -> str:
        """'Tab' · 'Shift+Tab' · 'Enter' · 'a' 같은 키 하나를 진짜 키 입력으로."""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        parts = [x for x in str(spec).split("+") if x] if str(spec).strip() != "+" else ["+"]
        if str(spec) in (" ", "Space"):
            parts = [" "]
        mods = Qt.KeyboardModifier.NoModifier
        for m in parts[:-1]:
            if m.strip().lower() not in MODS:
                return f"알 수 없는 키 조합: {spec}"
            mods |= getattr(Qt.KeyboardModifier, MODS[m.strip().lower()])
        key = parts[-1] if parts else ""
        w = view.focusProxy() or view
        view.activateWindow()
        w.setFocus()
        name = KEYS.get(key.lower()) if key != " " else KEYS[" "]
        if name:
            QTest.keyClick(w, getattr(Qt.Key, name), mods)
        elif len(key) == 1 and key.isascii():
            QTest.keyClick(w, key, mods)
        else:
            return f"보낼 수 없는 키: {spec} (글자 입력은 fill 로)"
        return ""

    # 디자인 점검 — 사람이 눈으로 놓치기 쉬운 것을 실제 계산된 스타일·위치로 잰다 (WCAG 대비·누르는 크기 등)
    # 글꼴을 다 받았는지 + 페이지가 쓰는 글꼴 이름이 이 컴퓨터에 깔려 있는지(local() 로 물어본다 — 화면 엔진에서는 글자 폭으로는
    # 대체 글꼴과 구별되지 않았다). 결과는 디자인 점검이 읽는다.
    FONTS_JS = r"""(() => {
      if (!window.__wbFontProbe) {
        const p = window.__wbFontProbe = { done: false, local: {} }, fams = new Set();
        for (const el of (document.body ? document.body.querySelectorAll("*") : [])) {
          for (const x of getComputedStyle(el).fontFamily.split(",")) { const f = x.replace(/["']/g, "").trim(); if (f) fams.add(f); } }
        Promise.all([...fams].slice(0, 40).map((f) => new FontFace("__wb_probe", `local("${f.replace(/["\\]/g, "")}")`).load()
          .then(() => { p.local[f] = true; }, () => { p.local[f] = false; }))).then(() => { p.done = true; });
      }
      if (!window.__wbFontProbe.done) return "loading";
      return document.fonts ? document.fonts.status : "loaded";
    })()"""

    def run_actions(idx, acts, done):
        if idx != state["i"]:
            return
        if not acts:
            done()
            return
        a = acts[0]
        if not set(a) <= {"wait_ms", "dialog"} and not state["cur"].get("_snap_" + str(len(acts))):
            # 이 동작 전의 화면에 있던 단추를 모은 뒤 동작한다 (앞 동작으로 뜬 알림·창의 단추도 센다)
            state["cur"]["_snap_" + str(len(acts))] = True
            sel = a.get("click") if a.get("click") is not None else a.get("dblclick") if a.get("dblclick") is not None else (
                a.get("on") if a.get("press") is not None else a.get("fill"))
            enter = a.get("press") is not None and str(a["press"]).lower() in ("enter", "return")

            def snapped(raw):
                note_controls(raw)
                if sel is None and not enter:
                    return run_actions(idx, acts, done)
                view.page().runJavaScript(USED_JS % (json.dumps(sel), "true" if enter else "false"), 0,
                                          lambda r: (note_used(r), run_actions(idx, acts, done)))
            view.page().runJavaScript(CONTROLS_JS, 0, snapped)
            return

        def after(r):
            if idx != state["i"]:
                return
            if r:
                state["cur"]["errors"].append(f"동작 실패: {r}"[:300])
            QTimer.singleShot(int(a.get("wait_ms") or 250), lambda: run_actions(idx, acts[1:], done))

        if set(a) <= {"wait_ms"}:
            after("")
        elif a.get("uncover"):  # close what opened over the page, as a visitor would — the result names what was closed
            def uncovered(raw):
                if idx == state["i"]:
                    try:
                        names = json.loads(raw) if isinstance(raw, str) else []
                    except ValueError:
                        names = []
                    if isinstance(names, list):
                        state["cur"].setdefault("uncovered", []).extend(str(x) for x in names)
                after("")
            view.page().runJavaScript(UNCOVER_JS, 0, uncovered)
        elif a.get("reload"):  # 새로고침 — 같은 브라우저 저장소(localStorage·쿠키)를 둔 채 다시 연다. 저장이 남는지를 실제로 본다
            def reloaded(ok):
                try:
                    view.loadFinished.disconnect(reloaded)
                except (RuntimeError, TypeError):
                    pass
                if idx == state["i"]:
                    after("" if ok else "다시 불러오기 실패")
            view.loadFinished.connect(reloaded)
            view.reload()
        elif a.get("dialog") is not None:  # 다음 대화 상자의 답 — "accept"(기본)·"dismiss"·그 밖의 글은 prompt 에 넣을 값
            d = str(a["dialog"])
            state["confirm"] = d.lower() != "dismiss"
            state["prompt"] = None if d.lower() in ("accept", "dismiss") else d
            after("")
        elif a.get("fill") is not None:
            view.page().runJavaScript(FILL_JS % json.dumps(a, ensure_ascii=False), 0, after)
        elif a.get("click") is not None or a.get("dblclick") is not None:
            target_sel = a.get("click") if a.get("click") is not None else a.get("dblclick")
            double = a.get("click") is None

            def clicked(raw):
                from PySide6.QtCore import QPoint, Qt
                from PySide6.QtTest import QTest
                try:
                    r = json.loads(raw) if isinstance(raw, str) else {}
                except ValueError:
                    r = {}
                if r.get("missing"):
                    return after("누를 요소 없음: " + str(target_sel))
                if r.get("hidden"):
                    return after("누를 요소가 화면에 보이지 않음 (크기 0): " + str(target_sel))
                if r.get("covered"):
                    return after(f"누를 요소가 다른 요소({r.get('by')})에 가려져 있음: {target_sel}")
                z = view.page().zoomFactor() or 1.0
                w = view.focusProxy() or view
                view.activateWindow()
                at = QPoint(int(r["x"] * z), int(r["y"] * z))
                if double:
                    double_click(w, at)
                else:
                    QTest.mouseClick(w, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)
                after("")
            # 스크롤이 끝난 뒤 자리를 다시 재서 누른다
            view.page().runJavaScript(AIM_JS % (json.dumps(target_sel), "false"), 0,
                                      lambda _r: QTimer.singleShot(60, lambda: idx == state["i"] and view.page().runJavaScript(
                                          AIM_JS % (json.dumps(target_sel), "false"), 0, clicked)))
        elif a.get("press") is not None:
            def focused(raw):
                try:
                    r = json.loads(raw) if isinstance(raw, str) else {}
                except ValueError:
                    r = {}
                if a.get("on") and r.get("missing"):
                    return after("키를 누를 요소 없음: " + str(a["on"]))
                after(send_key(a["press"]))
            if a.get("on"):
                view.page().runJavaScript(AIM_JS % (json.dumps(a["on"]), "true"), 0, focused)
            else:
                focused("{}")
        else:
            after("알 수 없는 동작: " + json.dumps(a, ensure_ascii=False)[:80])

    def loaded(ok):
        if state["cur"] is None or state["i"] >= len(pages) or state["cur"].get("_loaded"):
            return  # 페이지가 스스로 다시 이동해도 한 번만 확인한다
        cur = state["cur"]
        if cur.get("_cov") == "connecting":
            return
        if cur.get("_cov") == "starting":
            if view.page().url().toString() in ("about:blank", ""):
                i0 = state["i"]
                cur["_cov"] = "connecting"  # 빈 페이지 불러오기 알림이 두 번 와도 한 번만 연결한다
                cov_start(i0, lambda: idx_ok(i0) and view.load(cur["_target"]))  # 측정을 켜고 대상으로 (안 되면 재지 않고)
            return
        state["cur"]["_loaded"] = True
        if not ok:
            state["cur"]["errors"].append("페이지를 열지 못함")
            if state["timer"]:
                state["timer"].stop()
            QTimer.singleShot(0, lambda i=state["i"]: next_page(i))
            return
        p = pages[state["i"]]
        js = """(() => { const t = document.body ? document.body.innerText : ""; const want = %s, sel = %s, dump = %s;
          const visible = (e, size) => { const r = e.getBoundingClientRect(); return r.width >= size && r.height >= size && getComputedStyle(e).visibility === "visible"; };
          return JSON.stringify({ title: document.title, height: document.documentElement.scrollHeight,
                   found: want.filter((w) => t.includes(w)), missing: want.filter((w) => !t.includes(w)),
                   smissing: sel.filter((s) => { try { return !document.querySelector(s); } catch (e) { return true; } }),
                   text: dump ? t.slice(0, 200000) : undefined, pw: dump ? !!document.querySelector("input[type=password]") : undefined,
                   visiblePassword: dump ? [...document.querySelectorAll("input[type=password]")].some((e) => visible(e, 1)) : undefined,
                   visual: dump ? [...document.querySelectorAll("img, video, canvas, svg")].some((e) => visible(e, 48) && (e.tagName !== "IMG" || e.naturalWidth > 0)) : undefined,
                   links: dump ? [...document.querySelectorAll("a[href]")].slice(0, 400).map((a) => [(a.innerText || a.title || a.getAttribute("aria-label") || "").trim().replace(/\\s+/g, " ").slice(0, 80), a.href]) : undefined }); })()""" % (
            json.dumps(p.get("visible") or [], ensure_ascii=False), json.dumps(p.get("selectors") or [], ensure_ascii=False),
            "true" if p.get("dump") else "false")
        idx = state["i"]

        def check():  # 마지막 모습의 단추도 모은다 (마지막 동작으로 뜬 알림의 '열기' 같은 것)
            if idx == state["i"]:
                QTimer.singleShot(150 if p.get("actions") else 0, lambda: idx == state["i"] and view.page().runJavaScript(
                    CONTROLS_JS, 0, lambda c: (note_controls(c), idx == state["i"] and view.page().runJavaScript(js, 0, lambda r: checked(r, idx)))))

        QTimer.singleShot(int(p.get("wait_ms") or 800), lambda: run_actions(idx, list(p.get("actions") or []), check))

    def idx_ok(i0):
        return i0 == state["i"]

    def renderer_lost(status, code):
        if status == QWebEnginePage.RenderProcessTerminationStatus.NormalTerminationStatus:
            return
        idx = state["i"]
        if not 0 <= idx < len(pages):
            return
        cur = state["cur"]
        why = f"화면 프로세스가 종료되었습니다 ({code}). 해당 검사는 완료되지 않았습니다."
        cur["ok"] = False
        cur["errors"].append(why)
        partial(cur, [why])
        state["timer"].stop()
        QTimer.singleShot(0, lambda: next_page(idx))

    view.renderProcessTerminated.connect(renderer_lost)
    view.loadFinished.connect(loaded)
    QTimer.singleShot(0, next_page)
    app.exec()
    # 페이지가 준 글에 반쪽 글자가 섞여도 결과는 쓴다 (바꿀 수 없는 글자는 대체 문자로)
    if spec.get("stream_pages"):
        return 0
    sys.stdout.buffer.write(json.dumps({"pages": results}, ensure_ascii=False).encode("utf-8", "replace") + b"\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
