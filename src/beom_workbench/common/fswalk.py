"""One listing of a folder tree, kept until an entry in it is added, removed or renamed.

A round walked the target folder many times over (measured on a test run: four rounds made 32 walks for the browser-file check,
8 for the program-tool scan, 8 for the leftover-file check, 7 for the project layout) — each a full scan of every directory. A
directory's modified time changes when an entry in it is added, removed or renamed (NTFS and POSIX alike), so a kept listing is
checked with one stat per directory instead of reading every directory again. File contents are not part of a listing: callers
that read files read them as before.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

_CACHE: dict[tuple, tuple[list[tuple[str, int]], list[tuple[str, list[str], list[str]]]]] = {}
_LOCK = threading.Lock()
# A directory's time is only as fine as the file system's clock: Windows stamps it from a clock that moves every ~15.6 ms, FAT and
# some network shares every 2 s. An entry added within that step after the listing leaves the time unchanged, so a listing of a
# directory changed this recently is not kept (it is walked again next time) — only settled directories are trusted.
SETTLE_NS = 3_000_000_000
KEEP_MAX = 20_000  # a listing with more files than this is not kept (memory) — such a tree is walked as before, stopping where the caller stops


_REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT — NTFS junctions and symlinks


def is_link(e: os.DirEntry) -> bool:
    """A directory entry that points elsewhere (symlink, or an NTFS junction — which Python 3.11 does not count as a symlink, so
    os.walk and rglob walk into it). A junction to a parent folder, or pnpm's linked node_modules, made walks run until the path
    got too long."""
    try:
        if e.is_symlink():
            return True
        return bool(getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0) & _REPARSE)
    except OSError:
        return False


def os_walk(top: str | Path, topdown: bool = True):
    """os.walk that never walks into a symlink or junction (they stay listed in dirs so callers still see them by name)."""
    for d, dirs, files in os.walk(top, topdown=True):
        if dirs:
            try:
                with os.scandir(d) as it:
                    links = {e.name for e in it if e.name in dirs and is_link(e)}
            except OSError:
                links = set()
            if links:
                keep = [x for x in dirs if x not in links]
                yield d, dirs, files
                dirs[:] = [x for x in dirs if x in keep]  # the caller may have pruned dirs too — keep its choice, minus links
                continue
        yield d, dirs, files


def _mtime(p: str) -> int:
    try:
        return os.stat(p).st_mtime_ns
    except OSError:
        return -1


def walk(top: str | Path, skip: frozenset[str] = frozenset(), hidden: bool = True, limit: int = 0):
    """Like os.walk (top-down) over `top`, not going into directories named in `skip` or (hidden=False) starting with a dot.
    Yields (dirpath, dirs, files) where dirs are every subdirectory found there (skipped ones included, so a caller can see
    them) — only the ones walked into are listed after it. limit: stop after this many files (0: no limit).
    Walks lazily: a caller that stops early stops the walk (a listing is kept only when the walk ran to its end). Each directory's
    time is read before it is listed, so an entry added while it is being listed changes the time the kept listing is checked against."""
    top = str(Path(top))
    key = (top, skip, hidden, limit)
    with _LOCK:
        hit = _CACHE.get(key)
    if hit and all(_mtime(d) == m for d, m in hit[0]):
        yield from ((d, list(ds), list(fs)) for d, ds, fs in hit[1])
        return
    stamps, rows, seen, keep = [], [], 0, True
    taken = time.time_ns()
    todo = [top]
    while todo:  # bound: every directory is entered once — links are not followed, so the tree is finite
        d = todo.pop()
        m = _mtime(d)
        dirs, files, links = [], [], set()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            dirs.append(e.name)
                            if is_link(e):
                                links.add(e.name)  # listed, never walked into (junctions looped back to parents)
                        else:
                            files.append(e.name)
                    except OSError:
                        continue
        except OSError:
            continue
        if keep:
            stamps.append((d, m))
            rows.append((d, dirs, files))
            keep = seen + len(files) <= KEEP_MAX
        yield d, list(dirs), list(files)
        seen += len(files)
        if limit and seen > limit:
            break
        todo.extend(os.path.join(d, x) for x in reversed(dirs) if x not in skip and x not in links and (hidden or not x.startswith(".")))
    if not keep or any(m >= taken - SETTLE_NS for _d, m in stamps):
        return
    with _LOCK:
        if len(_CACHE) > 64:
            _CACHE.clear()
        _CACHE[key] = (stamps, rows)


def rglob(top: str | Path, pattern: str = "*", skip: frozenset[str] = frozenset()):
    """Path.rglob without walking into symlinks / junctions, and without entering directories named in `skip`
    (node_modules, .git ...) — rglob walked every one of them before callers filtered the results out."""
    import fnmatch
    for d, dirs, files in os_walk(top):
        if skip:
            dirs[:] = [x for x in dirs if x not in skip]
        for name in [*dirs, *files]:
            if fnmatch.fnmatch(name, pattern):
                yield Path(d) / name
