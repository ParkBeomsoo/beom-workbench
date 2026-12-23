"""Conservative text-only preview, shared by the desktop UI and both agent hosts."""
from __future__ import annotations

import base64
from collections import Counter
import http.client
import json
import os
import re
import unicodedata

# U+200D can join a family emoji. Non-joiners can change the spelling of a word.
# Report format controls. Optional spacing cleanup touches only the explicitly listed characters.
_SPACES = {chr(cp): " " for cp in (0x00A0, 0x1680, *range(0x2000, 0x200B), 0x202F, 0x205F, 0x3000)}
# Standalone generated lines at the end only. Never remove human credit or arbitrary links.
_SIGNATURE = re.compile(
    r"(?:Co-Authored-By:[ \t]*(?:Claude(?: [^\r\n<>]+)? <noreply@anthropic\.com>|"
    r"(?:OpenAI )?Codex <(?:codex@openai\.com|noreply@openai\.com)>)|"
    r"(?:🤖\ufe0f?[ \t]*)?(?:Generated|Created) (?:with|by) (?:Claude Code|(?:OpenAI )?Codex|"
    r"\[Claude Code\]\(https://claude\.(?:ai|com)/code/?(?:\?utm_[^\s()]+)?\)|"
    r"\[(?:OpenAI )?Codex\]\(https://(?:chatgpt\.com/codex|openai\.com/codex)/?(?:\?utm_[^\s()]+)?\))\.?)",
    re.IGNORECASE,
)


def _without_footer(text: str) -> str:
    lines = text.splitlines(keepends=True)
    trim = len(lines)
    for pos in range(len(lines) - 1, -1, -1):
        line = lines[pos].strip()
        if not line:
            continue
        if not _SIGNATURE.fullmatch(line):
            break
        trim = pos
    return "".join(lines[:trim])

_REVIEW = {"\u200b", "\u2060", "\ufeff", "\u00ad"}


def preview(text: str, *, normalize_spacing: bool = False, remove_footer: bool = False) -> dict:
    """Preserve joiners and normalization. Optional footer removal is for plain text only."""
    counts = Counter(f"U+{ord(c):04X}" for c in text if c in _SPACES or unicodedata.category(c) == "Cf")
    output = []
    changed = 0
    for i, c in enumerate(text):
        v = c
        if i == 0 and c == "\ufeff":
            v = ""
        elif normalize_spacing and c in _REVIEW:
            v = ""
        elif normalize_spacing and c in _SPACES:
            v = " "
        changed += int(v != c)
        output.append(v)
    result = "".join(output)
    if remove_footer:
        cleaned = _without_footer(result)
        changed += len(result) - len(cleaned)
        result = cleaned
    return {"ok": True, "text": result, "found": dict(counts), "changed": changed,
            "engine": "local", "statistical_mark_verified": False}


def service_preview(text: str) -> dict:
    """Optional watermarks-remover /clean adapter. Fixed loopback, no redirects or proxy, no file inputs."""
    if os.environ.get("BEOM_WORKBENCH_TEXT_SERVICE") != "1":
        return {"ok": False, "error": "정리 서비스가 꺼져 있습니다. 내장 미리보기는 서비스 없이 쓸 수 있습니다."}
    headers = {"Content-Type": "application/json"}
    key = os.environ.get("WATERMARKS_SERVER_API_KEY")
    if key:
        headers["Authorization"] = "Bearer " + key
    data = json.dumps({"file": base64.b64encode(text.encode("utf8")).decode("ascii"), "name": "preview.txt"})
    conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=60)  # limit: optional single text preview, no retries
    try:
        conn.request("POST", "/clean", data, headers)
        res = conn.getresponse()
        if res.status != 200:
            return {"ok": False, "error": f"정리 서비스 응답 HTTP {res.status}. 원문을 유지했습니다."}
        size = max(1024 * 1024, len(data) * 8)
        buf = res.read(size + 1)
        if len(buf) > size:
            raise ValueError("response too large")
        result = json.loads(buf)
        if not isinstance(result, dict) or result.get("ok") is not True or not isinstance(result.get("cleaned"), str):
            raise ValueError("invalid response")
        value = base64.b64decode(result["cleaned"], validate=True).decode("utf8")
        if text.strip() and not value.strip():
            raise ValueError("empty preview")
        return {"ok": True, "text": value, "changed": value != text, "engine": "watermarks-remover",
                "statistical_mark_verified": False}
    except (ValueError, OSError, http.client.HTTPException):
        return {"ok": False, "error": "정리 서비스에 연결할 수 없거나 응답을 확인하지 못했습니다. 원문을 유지했습니다."}
    finally:
        conn.close()
