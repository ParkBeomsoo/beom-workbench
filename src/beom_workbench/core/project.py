"""프로젝트 = (분석 대상 저장소, 고정 커밋). 커밋마다 별도 프로젝트라 버전 비교가 쉽다.

작업 공간: <home>/projects/<project_id>/
  repo/       분석 전용 clone (사용자의 작업 트리와 분리 → 분석 중 코드가 바뀌지 않음)
  ledger.db   원장
  reports/    내보낸 리포트
"""
from __future__ import annotations

import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from beom_workbench.adapters import git
from beom_workbench.common.response import ToolError
from beom_workbench.config import Settings
from beom_workbench.core import ledger

_conns: dict[str, sqlite3.Connection] = {}
_lock = threading.Lock()


def _slug(text: str) -> str:
    text = text.rstrip("/").removesuffix(".git")
    base = re.split(r"[/\\:]", text)[-1] or "repo"
    return re.sub(r"[^a-zA-Z0-9_.-]+", "-", base).strip("-").lower() or "repo"


def workspace(settings: Settings, project_id: str) -> Path:
    return settings.projects_dir / project_id


def connection(settings: Settings, project_id: str) -> sqlite3.Connection:
    with _lock:
        if project_id not in _conns:
            db = workspace(settings, project_id) / "ledger.db"
            if not db.exists():
                raise ToolError("not_found", f"프로젝트 없음: {project_id}", recovery="wb_repo_open 으로 먼저 열기")
            _conns[project_id] = ledger.connect(db)
        return _conns[project_id]


def load(settings: Settings, project_id: str) -> tuple[sqlite3.Connection, dict]:
    conn = connection(settings, project_id)
    row = ledger.row_to_dict(conn.execute("SELECT * FROM project LIMIT 1").fetchone())
    if row is None:
        raise ToolError("not_found", f"프로젝트 메타데이터 없음: {project_id}")
    return conn, row


_SNAP_SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", "dist", "build", ".next", "target", ".beom"}


def _repo_root(path: Path) -> bool:
    """이 폴더가 커밋이 있는 git 저장소의 맨 위인가 (상위 저장소 안의 하위 폴더·커밋 없는 저장소는 아니다)."""
    try:
        top = git.run(["rev-parse", "--show-toplevel"], cwd=path).decode().strip()
        git.resolve_commit(path, "HEAD")
    except ToolError:
        return False
    return Path(top).resolve() == path.resolve()


def _snapshot(settings: Settings, src: Path, slug: str) -> tuple[Path, str]:
    """git 저장소가 아닌 원본 폴더 — 지금 내용을 그대로 떠서 커밋 하나짜리 저장소로 만든다 (원본은 건드리지 않는다).
    날짜를 고정해 같은 내용이면 같은 커밋이 된다 — 다시 열면 앞의 분석을 그대로 쓴다."""
    import os
    import secrets
    import shutil

    settings.projects_dir.mkdir(parents=True, exist_ok=True)
    tmp = settings.projects_dir / f".snap-{slug}-{secrets.token_hex(3)}"
    shutil.copytree(src, tmp, ignore=lambda d, names: [n for n in names if n in _SNAP_SKIP])
    env = dict(os.environ, GIT_AUTHOR_NAME="beom-workbench", GIT_AUTHOR_EMAIL="snapshot@localhost", GIT_COMMITTER_NAME="beom-workbench",
               GIT_COMMITTER_EMAIL="snapshot@localhost", GIT_AUTHOR_DATE="2000-01-01T00:00:00Z", GIT_COMMITTER_DATE="2000-01-01T00:00:00Z")
    import subprocess
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", f"snapshot of {src.name}"]):
        try:  # 큰 저장소의 'add -A' 는 오래 걸릴 수 있다 — 일하는 동안은 기다리고, 아무것도 안 하는 git(잠긴 색인 등)만 끊는다
            from beom_workbench.core import procjob
            proc = procjob.run_live(["git", *cmd], cwd=tmp, env=env, settings=settings)
        except subprocess.TimeoutExpired as e:
            from beom_workbench.core import procjob
            proc = subprocess.CompletedProcess(cmd, 124, b"", f"git {cmd[0]} 이(가) {procjob.stalled_text(e, procjob.idle_seconds(settings))}".encode())
        if proc.returncode:
            git.remove_tree(tmp)
            raise ToolError("engine_error", f"원본 폴더를 뜨지 못함: {proc.stderr.decode('utf-8', 'replace').strip()[-400:]}")
    return tmp, git.resolve_commit(tmp, "HEAD")


def open_repo(settings: Settings, source: str, ref: str | None = None, name: str | None = None) -> dict:
    warnings = []
    src_path = Path(source)
    snap = None
    if src_path.exists():
        source = str(src_path.resolve())
        if not src_path.is_dir():
            raise ToolError("invalid_request", f"원본은 폴더여야 함: {source}", recovery="저장소 폴더나 git 주소를 고르세요")
        if not _repo_root(src_path):
            if ref:
                raise ToolError("invalid_request", f"git 저장소가 아니라 '{ref}' 를 고를 수 없음: {source}",
                                recovery="ref 없이 열면 지금 폴더 내용 그대로 분석합니다")
            snap, commit = _snapshot(settings, src_path, _slug(name or source))
            warnings.append({"code": "not_git", "message": "원본 폴더가 git 저장소가 아니라 지금 내용을 그대로 떠서 분석함 (원본은 바꾸지 않음)"})
        else:
            try:
                dirty = git.run(["status", "--porcelain"], cwd=src_path).decode().strip()
            except ToolError:
                dirty = ""
            if dirty:
                warnings.append({"code": "dirty_worktree", "message": "원본 작업 트리의 커밋되지 않은 변경은 분석에 포함되지 않음 (고정 커밋 기준)"})
            commit = git.resolve_commit(src_path, ref or "HEAD")
    else:
        commit = None

    slug = _slug(name or source)
    if snap is not None:
        project_id = f"{slug}-{commit[:8]}"
        ws = workspace(settings, project_id)
        if (ws / "ledger.db").exists():
            git.remove_tree(snap)
            conn, project = load(settings, project_id)
            return {"project": project, "reused": True, "_warnings": warnings}
        ws.mkdir(parents=True, exist_ok=True)
        if (ws / "repo").exists():
            git.remove_tree(ws / "repo")
        snap.rename(ws / "repo")
        repo = ws / "repo"
    elif commit:
        project_id = f"{slug}-{commit[:8]}"
        ws = workspace(settings, project_id)
        if (ws / "ledger.db").exists():
            conn, project = load(settings, project_id)
            return {"project": project, "reused": True, "_warnings": warnings}
        repo = ws / "repo"
        if not repo.exists():
            git.clone(source, repo)
    else:
        # 원격 URL — 임시 이름으로 clone 후 커밋을 확정하고 폴더 이름을 맞춘다
        tmp = settings.projects_dir / f".cloning-{slug}"
        if tmp.exists():
            raise ToolError("invalid_request", f"이전 clone 잔여물이 있음: {tmp}", recovery="폴더를 확인 후 직접 정리")
        git.clone(source, tmp)
        commit = git.resolve_commit(tmp, ref or "HEAD")
        project_id = f"{slug}-{commit[:8]}"
        ws = workspace(settings, project_id)
        if (ws / "ledger.db").exists():
            conn, project = load(settings, project_id)
            return {"project": project, "reused": True, "note": f"임시 clone {tmp} 는 정리 필요", "_warnings": warnings}
        ws.mkdir(parents=True, exist_ok=True)
        tmp.rename(ws / "repo")
        repo = ws / "repo"

    git.checkout_detached(repo, commit)
    conn = connection_create(settings, project_id)
    conn.execute(
        "INSERT INTO project (id, source, commit_sha, repo_dir, created_at) VALUES (?, ?, ?, ?, ?)",
        (project_id, source, commit, str(repo), datetime.now(timezone.utc).isoformat(timespec="seconds")),
    )
    conn.commit()
    _, project = load(settings, project_id)
    return {"project": project, "reused": False, "_warnings": warnings}


def connection_create(settings: Settings, project_id: str) -> sqlite3.Connection:
    db = workspace(settings, project_id) / "ledger.db"
    with _lock:
        _conns[project_id] = ledger.connect(db)
        return _conns[project_id]


def list_projects(settings: Settings) -> list[dict]:
    out = []
    if not settings.projects_dir.exists():
        return out
    for ws in sorted(settings.projects_dir.iterdir()):
        if (ws / "ledger.db").exists():
            try:
                _, project = load(settings, ws.name)
                out.append({"id": project["id"], "source": project["source"], "commit_sha": project["commit_sha"],
                            "inventory_at": project["inventory_at"]})
            except ToolError:
                continue
    return out


def close(project_id: str) -> None:
    with _lock:
        conn = _conns.pop(project_id, None)
    if conn is not None:
        conn.close()
