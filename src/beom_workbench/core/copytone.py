"""The existing product's screen copy — speech level, language, where the copy lives — and new copy that does not match it.

The tone of new screens was only asked for in the prompt: nothing measured it, so new screens came out in 해요체 next to screens
that all say 합쇼체, in English inside a Korean product, or with text written straight into the code of a product that keeps every
string in its message catalogs. The yardstick is the product's own copy, never the toolkit's taste: a convention counts only when
most of the existing copy follows it (the same share rule the screen comparison uses), and only copy added in this run is judged.
"""
from __future__ import annotations

import re
from pathlib import Path

HANGUL = re.compile(r"[가-힣]")
LATIN_WORD = re.compile(r"[A-Za-z]{2,}")
LEVEL_LABEL = {"formal": "합쇼체(…습니다·…하십시오)", "polite": "해요체(…해요·…하세요)", "plain": "해라체(…한다·…했다)"}
MOST = 0.8  # a convention is what at least this share of the existing copy does (as conventions.differences: options set the same
            # way by 80% of screens)
MARKUP_EXTS = (".html", ".htm", ".vue", ".svelte", ".jsx", ".tsx", ".jsp", ".ejs", ".hbs", ".njk", ".twig", ".erb", ".cshtml",
               ".razor", ".php", ".ftl", ".vm", ".j2", ".jinja", ".jinja2", ".mustache", ".liquid")
# attributes a person reads
UI_ATTR = re.compile(r"""\b(?:placeholder|title|alt|aria-label|label|tooltip|helper-?text|empty-?text)\s*=\s*(["'])([^"'\n]{2,200})\1""",
                     re.I)
_COMMENTS = re.compile(r"<!--.*?-->|/\*.*?\*/|(?<![:\w])//[^\n]*|\{\{!--.*?--\}\}|<%--.*?--%>", re.S)
_LITERAL = re.compile(r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"|`((?:[^`\\]|\\.)*)`")
_TEXT_NODE = re.compile(r">([^<>]+)<")
# a literal handed to these is for a developer (a log, an exception), not copy on a screen
_DEV_CALL = re.compile(r"(?:console\.\w+|\blog(?:ger)?\.?\w*|\bprint|\bthrow\s+new\s+\w*|\bthrow|\braise\s+\w*|\bassert\w*|"
                       r"\bError|\bdebug|\bwarn)\s*\(?\s*$", re.I)
_EXAMPLE = re.compile(r"^\s*(?:예시?\s*[:)]|e\.g\.|ex[:)])", re.I)
# files of sample data and tooling — what they say is content (a seeded résumé, a test case), not copy on the product's screens
_DATA_WORDS = {"script", "scripts", "tool", "tools", "seed", "seeds", "fixture", "fixtures", "mock", "mocks", "sample", "samples",
               "example", "examples", "demo", "demos", "stories", "story", "storybook",
               # text written for a model (a prompt built line by line), not for a person on a screen
               "prompt", "prompts", "llm", "ai"}


def _data_file(rel: str) -> bool:
    """a folder or a word of the file name says sample data or tooling (scripts/seed-dev-data.ts, mockUsers.ts) — ResampleButton is not"""
    parts = rel.split("/")
    if any(d.lower().lstrip(".") in _DATA_WORDS for d in parts[:-1]):
        return True
    words = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", Path(parts[-1]).stem)
    return any(w.lower() in _DATA_WORDS - {"script", "scripts", "tool", "tools", "ai"} for w in words)
_PLACEHOLDER_END = re.compile(r"(?:\{\{[^{}]*\}\}|\$?\{[^{}]*\}|%\w|:\w+)$")


def _blank(m: re.Match) -> str:
    return re.sub(r"[^\n]", " ", m.group(0))  # keep line numbers


def _blank_inner(s: str) -> str:
    return re.sub(r"[^\n]", " ", s)


_CODE_BLOCK = re.compile(r"(<(?:script|style)\b[^>]*>)(.*?)(</(?:script|style)\s*>)", re.I | re.S)


# the syllable before a polite 요: an ending (해요·했어요·같아요·세요·이에요·예요·까요·나요·지요·네요·데요·래요·게요·고요·군요·걸요·줘요·봐요·
# 와요·워요·라요·셔요·이요) — a noun ending in 요 (필요·중요·개요·주요·수요) has none of these before it
_POLITE_BEFORE = set("해어아여돼세에예까나지네데래대게고군걸줘봐와워라셔이")


def _jong(c: str) -> int:
    return (ord(c) - 0xAC00) % 28 if "가" <= c <= "힣" else -1


KIND_LABEL = {"statement": "안내 문장", "question": "묻는 문장", "request": "부탁·지시 문장"}


def classify(sentence: str) -> tuple[str, str] | None:
    """(speech level, sentence kind) of a Korean sentence — level: formal (합쇼체) · polite (해요체) · plain (해라체); kind: statement ·
    question · request. None for a label or a noun phrase. Products often say statements in one level and ask in another (저장했습니다 ·
    삭제할까요?), so a convention is measured per kind."""
    s = sentence.strip()
    asked = False
    while True:  # bound: every pass removes at least one trailing character
        tail = re.search(r"[\s\"'`)\]}>.!?…~:;,·。]+$", s)
        asked = asked or bool(tail and "?" in tail.group(0))
        t = (s[:tail.start()] if tail else s)
        t = _PLACEHOLDER_END.sub("", t).rstrip()
        if t == s:
            break
        s = t
    if len(s) < 2 or not HANGUL.match(s[-1]):
        return None
    lv = None
    if s.endswith(("니다", "니까")) and len(s) >= 3 and (s[-3] == "습" or _jong(s[-3]) == 17):  # ㅂ니다: 합니다·됩니다·입니다
        lv = "formal"
    elif s.endswith(("십시오", "시오")):
        lv = "formal"
    elif s.endswith("죠") or (s.endswith("요") and s[-2] in _POLITE_BEFORE):
        lv = "polite"  # 해요·세요·까요 — not a noun that ends in 요 (필요·중요·개요·주요)
    elif " " in s and (s.endswith("다") or s.endswith(("해라", "하라"))):  # a sentence, not a one-word label that ends in 다
        lv = "plain"
    if not lv:
        return None
    if asked or s.endswith(("니까", "까요", "나요", "가요", "는지요")):
        kind = "question"
    elif s.endswith(("시오", "세요", "셔요", "해라", "하라")):
        kind = "request"
    else:
        kind = "statement"
    return lv, kind


def level(sentence: str) -> str | None:
    """the speech level a Korean sentence ends in, or None (see classify)."""
    c = classify(sentence)
    return c[0] if c else None


def sentences(text: str) -> list[str]:
    """sentences and the clauses a dash sets apart (저장할 수 없습니다 — 먼저 고르세요)."""
    return [x for x in re.split(r"(?<=[.!?。])\s+|\n|<br\s*/?>|\\n|\s+[—–]\s+", text) if x.strip()]


def copies(rel: str, text: str, catalog_rows=None) -> list[dict]:
    """the copy in one file: [{line, text, where: 'node'|'attr'|'literal'|'catalog'}] — comments and developer messages left out."""
    out: list[dict] = []
    if catalog_rows is not None:
        return [{"line": ln, "text": v, "where": "catalog"} for _, v, ln in catalog_rows if v and v.strip()]
    clean = _COMMENTS.sub(_blank, text)
    low = rel.lower()
    if low.endswith(MARKUP_EXTS):
        # text between tags, not inside <script>/<style> (code there read as screen text); their literals are taken below
        markup = _CODE_BLOCK.sub(lambda m: m.group(1) + _blank_inner(m.group(2)) + m.group(3), clean)
        for m in _TEXT_NODE.finditer(markup):
            body = re.sub(r"\{\{.*?\}\}|\{[^{}]*\}", " ", m.group(1)).strip()
            if len(body) >= 2 and (HANGUL.search(body) or LATIN_WORD.search(body)) and not re.search(r"[;=]|=>|\bfunction\b", body):
                out.append({"line": clean.count("\n", 0, m.start(1)) + 1, "text": " ".join(body.split()), "where": "node"})
        for m in UI_ATTR.finditer(clean):
            out.append({"line": clean.count("\n", 0, m.start(2)) + 1, "text": m.group(2).strip(), "where": "attr"})
    for m in _LITERAL.finditer(clean):
        lit = next(g for g in m.groups() if g is not None)
        if m.group(3) is not None and "\n" in lit:
            continue  # a block of text over lines (a prompt, a document, a template) — not a line of screen copy
        if not HANGUL.search(lit):  # an English literal in code is as likely a key or an identifier as copy — only Hangul is sure
            continue
        line_start = clean.rfind("\n", 0, m.start()) + 1
        if _DEV_CALL.search(clean[line_start:m.start()]):
            continue
        out.append({"line": clean.count("\n", 0, m.start()) + 1, "text": re.sub(r"\$\{[^{}]*\}", "{}", lit).strip(), "where": "literal"})
    # one copy once: an attribute value is also a quoted literal. An example of what to type (예: …) is the user's words, not copy
    seen, uniq = set(), []
    for c in out:
        if _EXAMPLE.match(c["text"]):
            continue
        if (c["line"], c["text"]) not in seen:
            seen.add((c["line"], c["text"]))
            uniq.append(c)
    return uniq


def _sentence_like(t: str) -> bool:
    """reads as words to a person: two or more words with letters, not a path, address, selector or expression."""
    return len(t.split()) >= 2 and bool(HANGUL.search(t) or LATIN_WORD.search(t)) and not re.search(r"[/\\=_#@{}()<>]|://", t)


def _language(t: str) -> str | None:
    """'ko' · 'en' for screen words that are a sentence in that language, None otherwise. An English name in Title Case (AI Review,
    Review Queue) is a name Korean products keep in English, not English copy — English counts only as a sentence: three or more
    words, one of them in lower case."""
    if not _sentence_like(t):
        return None
    if HANGUL.search(t):
        return "ko"
    words = t.split()
    # a lower-case word on its own (not the end of a name such as Next.js): a list of names is not an English sentence
    return "en" if len(words) >= 3 and any(re.fullmatch(r"[a-z]{2,}[.,!?:]?", w) for w in words) else None


def _example(rel: str, c: dict) -> str:
    return f"{rel}:{c['line']} {c['text'][:60]}"  # cut: an example quote; the line it points at holds the whole text


def _norm(t: str) -> str:
    """copy compared with catalog keys: placeholders as {} (a key's {0} and the code's ${name}), spaces squashed."""
    return " ".join(re.sub(r"\$?\{[^{}]*\}|%\w|\{\{[^{}]*\}\}", "{}", t).split())


_KEY_LIT = re.compile(r"""['"`]([\w.:/-]{2,120})['"`]|#\{([\w.-]{2,120})\}""")


class Measure:
    """how the existing product writes its screen copy — speech level per sentence kind, screen language, and how copy reaches a
    screen (catalog keys, source text kept as catalog keys, or written in place). Each convention holds only when most of the copy
    (MOST) follows it."""

    def __init__(self, before: dict[str, str], is_catalog, catalog_entries, ui_exts: tuple[str, ...]):
        self.is_catalog, self.catalog_entries, self.ui_exts = is_catalog, catalog_entries, ui_exts
        self.old = {rel: self.copies(rel, t) for rel, t in before.items()}
        # 1. speech level per sentence kind — Korean sentences, wherever copy lives (screens, attributes, literals, catalogs)
        self.levels: dict[str, dict[str, list[tuple[str, dict]]]] = {}
        for rel, cs in self.old.items():
            for c in cs:
                for s in sentences(c["text"]):
                    got = classify(s)
                    if got:
                        self.levels.setdefault(got[1], {}).setdefault(got[0], []).append((rel, {**c, "text": s.strip()}))
        self.dom: dict[str, tuple[str, int]] = {}
        for kind, by in self.levels.items():
            total = sum(len(v) for v in by.values())
            top = max(by, key=lambda k: len(by[k]))
            # two places that agree make a pattern, one is a single choice; files are not counted — products that keep their
            # screens in one file are common (a two-file rule never judged them)
            if len(by[top]) >= MOST * total and len(by[top]) >= 2:
                self.dom[kind] = (top, total)
        # 2. language of the words on screens (text and reading attributes; catalogs are per language, so not here)
        self.seen_lang = [(rel, c, lang) for rel, cs in self.old.items() if not is_catalog(rel) for c in cs
                          if c["where"] in ("node", "attr") for lang in [_language(c["text"])] if lang]
        self.lang = None
        for want in ("ko", "en"):
            major = [x for x in self.seen_lang if x[2] == want]
            if len(major) >= 2 and len(major) >= MOST * len(self.seen_lang):
                self.lang = (want, major)
        # 3. how copy reaches a screen
        self.catalogs = sorted(rel for rel in before if is_catalog(rel) and self.old.get(rel))
        keys = {k for rel in self.catalogs for k, _, _ in catalog_entries(rel, before[rel])}
        self.text_keys = {_norm(k) for k in keys if HANGUL.search(k) or " " in k}   # keys that are source text
        id_keys = {k for k in keys if k not in self.text_keys and not HANGUL.search(k)}
        lookups = sum(1 for rel, t in before.items() if self._screen_code(rel)
                      for m in _KEY_LIT.finditer(t) if (m.group(1) or m.group(2)) in id_keys)
        self.direct = [(rel, c) for rel, cs in self.old.items() if self._screen_code(rel) for c in cs if self._is_copy(c)]
        as_key = [(rel, c) for rel, c in self.direct if _norm(c["text"]) in self.text_keys]
        written = len(self.direct) - len(as_key)
        self.mode = None
        if self.catalogs and lookups and lookups >= MOST * (lookups + written):
            self.mode = ("keys", lookups, lookups + written)
        elif self.catalogs and as_key and len(as_key) >= MOST * len(self.direct):
            self.mode = ("source", len(as_key), len(self.direct))

    def copies(self, rel: str, text: str) -> list[dict]:
        if _data_file(rel):
            return []  # sample data, seeds and tooling hold content, not the product's screen copy
        if self.is_catalog(rel):
            return copies(rel, text, self.catalog_entries(rel, text))
        if rel.lower().endswith(self.ui_exts):
            return copies(rel, text)
        return []

    def _screen_code(self, rel: str) -> bool:
        return not self.is_catalog(rel) and not _data_file(rel) and rel.lower().endswith(self.ui_exts)

    @staticmethod
    def _is_copy(c: dict) -> bool:
        """words a person reads: any Korean copy, or an English sentence in screen text or a reading attribute."""
        return bool(HANGUL.search(c["text"])) or (c["where"] in ("node", "attr") and _language(c["text"]) == "en")

    def profile(self) -> dict:
        """the conventions as lines for the agent before it writes: {speech: {kind: …}, language, copy_in}."""
        out: dict = {}
        speech = {}
        for kind, by in self.levels.items():
            total = sum(len(v) for v in by.values())
            parts = sorted(by.items(), key=lambda kv: -len(kv[1]))
            line = ", ".join(f"{LEVEL_LABEL[lv]} {len(v)}/{total}" for lv, v in parts)
            speech[KIND_LABEL[kind]] = (line + (f" — {LEVEL_LABEL[self.dom[kind][0]]}로 쓴다 (예: {parts[0][1][0][1]['text'][:40]})"  # cut: one example quote
                                        if kind in self.dom else " — 섞여 있다: 같은 화면의 이웃 문구를 따른다"))
        if speech:
            out["speech"] = speech
        if self.lang:
            out["language"] = f"{'한국어' if self.lang[0] == 'ko' else '영어'} ({len(self.lang[1])}/{len(self.seen_lang)}곳)"
        if self.mode and self.mode[0] == "keys":
            out["copy_in"] = (f"화면 글은 메시지 목록({', '.join(self.catalogs[:4])})의 키로 부른다 ({self.mode[1]}/{self.mode[2]}곳) — "  # cut: examples of the catalogs
                              "새 글도 목록에 키를 더해 그 키로 쓰고, 모든 언어 목록에 같은 키를 더한다")
        elif self.mode:
            out["copy_in"] = (f"화면 글은 원문 그대로 쓰고 번역 목록({', '.join(self.catalogs[:4])})이 그 원문을 키로 둔다 "  # cut: examples of the catalogs
                              f"({self.mode[1]}/{self.mode[2]}곳) — 새 화면 글은 번역 목록마다 같은 원문 키로 더한다")
        return out


def profile(texts: dict[str, str], is_catalog, catalog_entries, ui_exts: tuple[str, ...]) -> dict:
    return Measure(texts, is_catalog, catalog_entries, ui_exts).profile()


def check(now: dict[str, str], before: dict[str, str], touched: set[str], is_catalog, catalog_entries,
          added_lines, ui_exts: tuple[str, ...]) -> list[dict]:
    """findings [{at, summary, evidence, kind: 'tone'}] for copy added in this run. now/before: {rel: text} of the product's files
    (before = as it was at the start, for files that existed); touched: files this run added or changed."""
    out: list[dict] = []
    new_copy: dict[str, list[dict]] = {}
    m = None
    for rel in sorted(touched):
        if rel not in now:
            continue
        m = m or Measure(before, is_catalog, catalog_entries, ui_exts)
        lines = added_lines(before.get(rel), now[rel])
        had = {c["text"] for c in m.old.get(rel, [])}
        new_copy[rel] = [c for c in m.copies(rel, now[rel]) if c["line"] in lines and c["text"] not in had]
    if m is None:
        return out
    out += _missing_keys(now, before, touched, is_catalog, catalog_entries)  # a key added to one language only
    if not any(new_copy.values()):
        return out

    for rel, cs in new_copy.items():
        # 1. speech level — one finding per file, sentence kind and level
        odd: dict[tuple[str, str], list[tuple[int, str]]] = {}
        for c in cs:
            for sen in sentences(c["text"]):
                got = classify(sen)
                if got and got[1] in m.dom and got[0] != m.dom[got[1]][0]:
                    odd.setdefault(got, []).append((c["line"], sen.strip()))
        for (lv, kind), hits in odd.items():
            want, total = m.dom[kind]
            ex = m.levels[kind][want]
            out.append({"at": f"{rel}:{hits[0][0]}", "kind": "tone",
                        "summary": f"새 문구 '{hits[0][1][:50]}'{_more(hits)} 의 말투가 {LEVEL_LABEL[lv]} — 이 제품의 {KIND_LABEL[kind]}은 "  # cut: a quote; 'at' points at the line with the whole sentence
                                   f"{LEVEL_LABEL[want]}다 ({len(ex)}/{total}곳). 같은 말투로 고친다{_rows(hits)}",
                        "evidence": [_example(r, x) for r, x in ex[:3]]})  # cut: examples only, the summary states the count
        if m.is_catalog(rel):
            continue
        # 2. screen language
        if m.lang:
            want, major = m.lang
            hits = [(c["line"], c["text"]) for c in cs if c["where"] in ("node", "attr") and _language(c["text"]) not in (None, want)]
            if hits:
                out.append({"at": f"{rel}:{hits[0][0]}", "kind": "tone",
                            "summary": f"새 화면 글 '{hits[0][1][:50]}'{_more(hits)} 의 언어가 기존 화면과 다르다 — 이 제품의 화면 글은 "  # cut: a quote; 'at' points at the line with the whole text
                                       f"{'한국어' if want == 'ko' else '영어'}다 ({len(major)}/{len(m.seen_lang)}곳). 같은 언어로 쓴다{_rows(hits)}",
                            "evidence": [_example(r, x) for r, x, _ in major[:3]]})  # cut: examples only, the summary states the count
        # 3. how copy reaches a screen
        if m.mode and m._screen_code(rel):
            words = [c for c in cs if m._is_copy(c)]
            if m.mode[0] == "keys":
                hits = [(c["line"], c["text"]) for c in words]
                say = (f"을 코드에 직접 썼다 — 이 제품은 화면 글을 메시지 목록에 두고 키로 부른다 ({m.mode[1]}/{m.mode[2]}곳). "
                       "목록에 키를 더해 그 키로 쓴다 (언어마다)")
            else:
                hits = [(c["line"], c["text"]) for c in words if _norm(c["text"]) not in m.text_keys]
                say = (f"이 번역 목록에 없다 — 이 제품은 화면 글을 원문 그대로 쓰고 번역 목록이 그 원문을 키로 둔다 ({m.mode[1]}/{m.mode[2]}곳). "
                       f"{', '.join(m.catalogs)} 에 같은 원문 키로 더한다 (없으면 다른 언어 화면에 이 글만 원문으로 남는다)")
            if hits:
                out.append({"at": f"{rel}:{hits[0][0]}", "kind": "tone",
                            "summary": f"화면 글 '{hits[0][1][:50]}'{_more(hits)} {say}{_rows(hits)}",  # cut: a quote; 'at' points at the line
                            "evidence": m.catalogs[:3]})  # cut: examples of the product's catalogs, any one shows where copy lives
    return out


def _more(hits: list) -> str:
    return f" 외 {len(hits) - 1}곳" if len(hits) > 1 else ""


def _rows(hits: list[tuple[int, str]]) -> str:
    rows = sorted({n for n, _ in hits[1:] if n != hits[0][0]})
    return f" (다른 줄: {', '.join(str(n) for n in rows[:5])}{' …' if len(rows) > 5 else ''})" if rows else ""  # cut: line numbers, the count is stated


_LOCALE = re.compile(r"^(?:[a-z]{2}(?:[-_][A-Za-z]{2,4})?)$")


def _group(rel: str) -> str | None:
    """the catalog family a file belongs to: the path with its language part as '*' (locales/ko/common.json → locales/*/common.json,
    messages_ko.properties → messages_*.properties) — None when the path names no language."""
    parts = rel.split("/")
    for i, seg in enumerate(parts[:-1]):
        if _LOCALE.match(seg):
            return "/".join([*parts[:i], "*", *parts[i + 1:]])
    p = Path(parts[-1])
    m = re.match(r"^(.*?)([._-])([a-z]{2}(?:[-_][A-Za-z]{2,4})?)$", p.stem)
    if m and _LOCALE.match(m.group(3)):
        return "/".join([*parts[:-1], f"{m.group(1)}{m.group(2)}*{p.suffix}"])
    if _LOCALE.match(p.stem):
        return "/".join([*parts[:-1], f"*{p.suffix}"])
    return None


def _missing_keys(now, before, touched, is_catalog, catalog_entries) -> list[dict]:
    """keys this run added to one language's catalog and not to the others of the same family, and a new catalog file in one
    language where the product keeps every catalog in several. One finding per catalog file."""
    fam: dict[str, list[str]] = {}
    for rel in now:
        if is_catalog(rel):
            g = _group(rel)
            if g:
                fam.setdefault(g, []).append(rel)
    old_fams = {g: [r for r in rels if r in before] for g, rels in fam.items()}
    old_fams = {g: rels for g, rels in old_fams.items() if rels}
    out = []
    for rel in sorted(touched):
        if rel not in now or not is_catalog(rel):
            continue
        g = _group(rel)
        if not g:
            continue
        sibs = [x for x in fam.get(g, []) if x != rel]
        if rel not in before:
            # a new file: the product's other families hold several languages — this one should too
            many = [f for f, rels in old_fams.items() if f != g and len(rels) >= 2]
            if not sibs and many and len(many) >= MOST * len(old_fams):
                out.append({"at": f"{rel}:1", "kind": "tone",
                            "summary": f"새 번역 파일 {rel} 을 한 언어로만 만들었다 — 이 제품은 번역 목록을 언어마다 둔다 "
                                       f"({len(many)}/{len(old_fams)}묶음). 다른 언어 파일도 같은 키로 만든다",
                            "evidence": [", ".join(sorted(old_fams[f])) for f in many[:3]]})  # cut: examples of families, the count is stated
            continue
        old_keys = {k for k, _, _ in catalog_entries(rel, before[rel])}
        rows = {k: ln for k, _, ln in catalog_entries(rel, now[rel])}
        added = [k for k in rows if k not in old_keys]
        if not added or not old_keys:
            continue
        lacking, gone_all = [], []
        for sib in sibs:
            sk = {k for k, _, _ in catalog_entries(sib, now[sib])}
            # the same family only if the sibling carried this file's keys before (not a different screen's catalog)
            if len(old_keys & sk) < MOST * len(old_keys):
                continue
            gone = [k for k in added if k not in sk]
            if gone:
                lacking.append(sib)
                gone_all += [k for k in gone if k not in gone_all]
        if lacking:
            out.append({"at": f"{rel}:{rows[gone_all[0]]}", "kind": "tone",
                        "summary": f"번역 키 {', '.join(gone_all[:5])}{f' 외 {len(gone_all) - 5}개' if len(gone_all) > 5 else ''} 를 "  # cut: the summary says how many more
                                   f"{rel} 에만 더했다 — {', '.join(lacking)} 에도 같은 키를 더한다 (없으면 그 언어 화면에 키 이름이 그대로 보인다)",
                        "evidence": lacking[:3]})  # cut: the summary names every file
    return out
