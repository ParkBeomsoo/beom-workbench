"""사람만 할 수 있는 단계 — 계정 만들기·로그인·약관 동의·API 키 발급·인증 파일 받기.

에이전트는 그 단계를 대신하지 못한다. 예전 규칙은 그런 기능을 '빼기'나 '가짜로 만들기'로만 고르게 해(실험: 자동화를 요청했는데 구글
계정이 필요한 업로드가 매번 빠졌다), 사용자가 지금 해서 완성하는 길이 없었다. 에이전트가 할 일을 단계로 적어 카드로 묻고, 사용자는
'했어요'(키·파일을 함께 줄 수 있다) 또는 '나중에 할게'를 고른다. 키 값은 에이전트와 기록에 남기지 않는다 — 툴킷이 대상 폴더의 .env
에 바로 쓰고(.gitignore 에 넣는다) 에이전트에게는 '넣었다'만 알린다. 파일은 정한 자리로 복사하고 .gitignore 에 넣는다.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

DONE, LATER = "했어요", "나중에 할게"
_NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")


def valid_name(name: str) -> bool:
    return bool(_NAME.match(str(name or "")))


def _ignore(root: Path, entry: str) -> None:
    gi = root / ".gitignore"
    try:
        lines = gi.read_text(encoding="utf-8").splitlines() if gi.is_file() else []
    except OSError:
        lines = []
    if entry not in [x.strip() for x in lines]:
        gi.write_text("\n".join([*lines, entry]).strip() + "\n", encoding="utf-8")


def put_secret(root: str | Path, name: str, value: str) -> None:
    """대상 폴더 .env 에 NAME=값 — 있던 줄은 바꾸고, .env 는 git 에서 뺀다. 값은 어디에도 기록하지 않는다."""
    root = Path(root)
    env = root / ".env"
    lines = env.read_text(encoding="utf-8").splitlines() if env.is_file() else []
    value = str(value).replace("\n", "").strip()
    out = [ln for ln in lines if not ln.split("=", 1)[0].strip() == name] + [f"{name}={value}"]
    env.write_text("\n".join(out) + "\n", encoding="utf-8")
    _ignore(root, ".env")
    example = root / ".env.example"  # 다른 사람이 알 수 있게 이름만
    ex = example.read_text(encoding="utf-8").splitlines() if example.is_file() else []
    if not any(ln.split("=", 1)[0].strip() == name for ln in ex):
        example.write_text("\n".join([*ex, f"{name}="]).strip() + "\n", encoding="utf-8")


def put_file(root: str | Path, rel: str, source: str | Path) -> str:
    """사용자가 고른 파일을 대상 폴더의 정한 자리로 — git 에서 뺀다. 돌려주는 것: 대상 폴더 기준 경로."""
    root = Path(root).resolve()
    dest = (root / rel).resolve()
    if not dest.is_relative_to(root):
        raise ValueError("대상 폴더 밖")
    src = Path(source)
    if not src.is_file():
        raise FileNotFoundError(str(src))
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    rel_posix = dest.relative_to(root).as_posix()
    _ignore(root, rel_posix)
    return rel_posix


def take(req: dict, data: dict, target_root: str) -> dict:
    """카드의 답을 받는다 — 키·파일이면 여기서 넣고, 답에는 넣었다는 사실만 남긴다 (값은 기록·에이전트에 가지 않는다)."""
    step = req.get("step") or {}
    if not step:
        return data
    if data.get("choice") == LATER or data.get("later"):
        return {"choice": LATER}
    out = {"choice": DONE}
    if step.get("provides") == "secret":
        value = str(data.get("secret") or "")
        if value.strip():
            try:
                put_secret(target_root, step["name"], value)
                out["secret_set"] = step["name"]
            except OSError as e:  # .env 를 쓸 수 없다(읽기 전용·잠김) — 답은 남겨 기다리던 도구가 시간 초과로 멈추지 않게 (값은 남기지 않는다)
                out["secret_error"] = f"{step['name']} 를 .env 에 쓰지 못함: {type(e).__name__}"
    elif step.get("provides") == "file":
        src = str(data.get("file") or "").strip()
        if src:
            try:
                out["file_set"] = put_file(target_root, step["name"], src)
            except (OSError, ValueError) as e:
                out["file_error"] = str(e)[:200]
    if data.get("text"):
        out["text"] = str(data["text"])[:500]
    return out
