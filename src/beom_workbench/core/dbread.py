"""Read-only database lookups for agents — real code values, menus and data instead of guesses.

Connections come from the project's own configuration (application datasource settings, DATABASE_URL-style variables); the agent sees
where each one is defined and never its password. The toolkit refuses connections that look like production (profile, host or
database name), runs every query inside a read-only transaction with a timeout and a row cap, accepts only reading statements,
and hides values that look like personal data (person-name, contact, address, birth and account columns; e-mail and phone-number
shaped values in any column). The person approves each connection once per run in the app.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build", "target", ".next", ".idea", ".vscode", "__pycache__",
             ".gradle", "out", "bin", "obj", ".beom", "test", "tests"}
CONFIG_RX = re.compile(r"^(application|bootstrap)([-_.][\w.-]+)?\.(ya?ml|properties)$|^\.env(\.[\w.-]+)?$", re.I)
FILES_MAX = 400
DEPTH_MAX = 7
ROWS_MAX = 200
CELL_MAX = 200
TIMEOUT_SEC = 20
CONNECT_SEC = 8

# 운영으로 보이는 접속 — 이름(프로필·호스트·DB 이름)에 이 말이 있으면 열지 않는다 (사실로만 본다)
PROD_RX = re.compile(r"(^|[^a-z])(prod|prd|production|real|live|operation|oper|운영)([^a-z]|$)", re.I)
READ_FIRST = ("select", "with", "show", "explain", "values", "table", "describe", "desc")
# 읽기 전용 트랜잭션이 진짜 막이다 — 이 낱말 검사는 그 앞의 빠른 거절이라 칸 이름(comment·replace 함수)을 막지 않을 만큼만
WRITE_WORDS = re.compile(r"\b(insert|update|delete|merge|create|alter|drop|truncate|grant|revoke|copy|call|vacuum|reindex|cluster|"
                         r"refresh|lock|into|execute|prepare|listen|notify)\b", re.I)
# 읽기 전용 트랜잭션에서도 돌아가는 위험한 함수 — 다른 접속 끊기·서버 파일 읽기·오래 붙잡기·다른 DB 로 나가기
DANGER_FN = re.compile(r"\b(pg_terminate_backend|pg_cancel_backend|pg_reload_conf|pg_rotate_logfile|pg_sleep\w*|pg_read_\w+|pg_ls_\w+|"
                       r"lo_import|lo_export|dblink\w*|pg_advisory\w*|set_config|sleep|benchmark|load_file|get_lock)\s*\(", re.I)

# 개인정보로 보이는 칸 — 사람 이름·연락처·주소·생일·계좌·인증 값. 상품명(goods_nm)·분류명(cate_nm) 같은 _nm 은 사람 이름이 아니다
PERSONAL_COL = re.compile(
    r"(^|_)(e_?mail|mail_?addr|phone|tel(_?no)?|hp(_?no)?|mobile|cell(_?no)?|fax|addr(ess)?\d*|dtl_?addr|road_?addr|zip(_?code)?|"
    r"post(al)?_?(no|code)|birth(day)?(_?dt|_?ymd)?|brdt|bthday|ssn|jumin|rrn|resident|card_?no|acct(_?no)?|account_?no|bank_?acct|"
    r"passport|ip(_?addr)?|passwd|password|pwd|secret|token|ci|di|"
    r"(mbr|cust|customer|user|usr|member|ordr|orderer|ord_?man|rcvr|recv|rcv|receiver|buyer|recipient|emp|staff|admin|mgr|manager|"
    r"person|contact|dlvp|dlv|sender|sndr|reg_?usr|upd_?usr|login)_?(nm|name|id|tel|phone|email|hp))($|_)", re.I)
EMAIL_VAL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_VAL = re.compile(r"(?<!\d)(0\d{1,2}[- .]?\d{3,4}[- .]?\d{4}|\+\d{1,3}[- .]?\d{1,4}[- .]?\d{3,4}[- .]?\d{4})(?!\d)")


def _cid(*parts) -> str:
    return "db-" + hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:8]


def _env(value: str, envfile: dict[str, str]) -> tuple[str, bool]:
    """${NAME:default} 자리 — 환경 변수, 같은 폴더 .env, 기본값 순으로. 끝내 모르면 (빈 값, False)."""
    m = re.fullmatch(r"\$\{([\w.\-]+)(?::([^}]*))?\}", str(value).strip())
    if not m:
        return str(value), True
    got = os.environ.get(m.group(1)) or os.environ.get(m.group(1).upper().replace(".", "_").replace("-", "_")) or envfile.get(m.group(1))
    if got is not None:
        return got, True
    if m.group(2) is not None:
        return m.group(2), True
    return "", False


def _parse_url(url: str) -> dict | None:
    """jdbc:postgresql://h:5432/db?currentSchema=s · postgres://u:p@h/db · mysql://… · jdbc:sqlite:path → 접속 칸."""
    u = re.sub(r"^jdbc:(log4jdbc:|p6spy:|tracing:)?", "", url.strip(), flags=re.I)
    if u.lower().startswith("sqlite:"):
        return {"kind": "sqlite", "database": u[7:].lstrip("/") if re.match(r"sqlite:/+[a-zA-Z]:", u) else u[7:]}
    try:
        p = urlparse(u)
    except ValueError:
        return None
    scheme = (p.scheme or "").lower()
    kind = {"postgresql": "postgresql", "postgres": "postgresql", "mysql": "mysql", "mariadb": "mysql",
            "oracle": "oracle", "sqlserver": "sqlserver"}.get(scheme.split("+")[0])
    if not kind or not p.hostname:
        return {"kind": kind or scheme or "?", "unsupported": True} if scheme else None
    q = {k.lower(): v[0] for k, v in parse_qs(p.query).items()}
    out = {"kind": kind, "host": p.hostname, "port": p.port or {"postgresql": 5432, "mysql": 3306}.get(kind),
           "database": unquote(p.path.lstrip("/").split("/")[0]) or None}
    if q.get("currentschema"):
        out["schema"] = q["currentschema"].split(",")[0]
    if p.username:
        out["user"] = unquote(p.username)
    if p.password:
        out["password"] = unquote(p.password)
    if q.get("user"):
        out["user"] = q["user"]
    if q.get("password"):
        out["password"] = q["password"]
    return out


def _walk_cfg(node, path: tuple = ()):
    """설정 트리에서 접속 주소가 있는 자리 — url·jdbc-url 칸이 jdbc:·DB 주소로 시작하면 그 형제 칸(username·password)과 함께."""
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(v, (str, int)) and str(k).lower() in ("url", "jdbc-url", "jdbcurl", "jdbc_url") \
                    and re.match(r"(jdbc:|postgres(ql)?://|mysql://|mariadb://)", str(v).strip(), re.I):
                sib = {str(a).lower(): b for a, b in node.items() if not isinstance(b, (dict, list))}
                yield path + (str(k),), str(v), sib
            elif isinstance(v, (dict, list)):
                yield from _walk_cfg(v, path + (str(k),))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk_cfg(v, path + (str(i),))


def _props_tree(text: str) -> dict:
    tree: dict = {}
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith(("#", "!")) or "=" not in ln and ":" not in ln:
            continue
        k, _, v = ln.partition("=") if "=" in ln else ln.partition(":")
        cur = tree
        parts = k.strip().split(".")
        for part in parts[:-1]:
            cur = cur.setdefault(part, {}) if isinstance(cur.get(part, {}), dict) else {}
        cur[parts[-1]] = v.strip()
    return tree


def _line_of(text: str, needle: str) -> int:
    i = text.find(needle)
    return text.count("\n", 0, i) + 1 if i >= 0 else 0


def _profile(doc: dict, fname: str) -> str:
    try:
        on = (((doc.get("spring") or {}).get("config") or {}).get("activate") or {}).get("on-profile")
    except AttributeError:
        on = None
    on = on or (doc.get("spring") or {}).get("profiles") if isinstance(doc.get("spring"), dict) else on
    if isinstance(on, (list, tuple)):
        on = ",".join(map(str, on))
    if isinstance(on, dict):
        on = None
    if on:
        return str(on)
    m = re.match(r"(application|bootstrap)[-_](.+)\.(ya?ml|properties)$", fname, re.I)
    return m.group(2) if m else "default"


def _config_files(roots: list[Path]) -> list[Path]:
    out: list[Path] = []
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        base_depth = len(root.parts)
        for dirpath, dirs, names in os.walk(root):
            if len(Path(dirpath).parts) - base_depth >= DEPTH_MAX:
                dirs[:] = []
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
            for n in sorted(names):
                if CONFIG_RX.match(n):
                    out.append(Path(dirpath) / n)
                    if len(out) >= FILES_MAX:
                        return out
    return out


def _envfile(folder: Path) -> dict[str, str]:
    f = folder / ".env"
    got: dict[str, str] = {}
    try:
        for ln in f.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"\s*(?:export\s+)?([\w.\-]+)\s*=\s*(.*)$", ln)
            if m:
                got[m.group(1)] = m.group(2).strip().strip("'\"")
    except OSError:
        pass
    return got


def discover(roots: list[Path]) -> list[dict]:
    """프로젝트 설정의 DB 접속 — [{id, kind, profile, host, port, database, schema, user, at, has_password, prod?, unsupported?,
    _secret}]. 같은 접속(종류·호스트·포트·DB·사용자)은 하나로 — 처음 나온 자리를 at 에. _secret 는 툴킷만 쓴다 (에이전트에 주지 않는다)."""
    import yaml

    seen: dict[str, dict] = {}
    files = _config_files(roots)
    tops = [Path(r) for r in roots]
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        envf = _envfile(f.parent)
        docs: list = []
        if f.suffix.lower() in (".yml", ".yaml"):
            try:
                docs = [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]
            except yaml.YAMLError:
                continue
        elif f.name.lower().startswith(".env"):
            env = _envfile(f.parent) if f.name == ".env" else {}
            if f.name != ".env":
                for ln in text.splitlines():
                    m = re.match(r"\s*(?:export\s+)?([\w.\-]+)\s*=\s*(.*)$", ln)
                    if m:
                        env[m.group(1)] = m.group(2).strip().strip("'\"")
            docs = [{"url": v} for k, v in env.items() if re.search(r"(DATABASE|DB)_?URL$", k, re.I)]
        else:
            docs = [_props_tree(text)]
        for doc in docs:
            prof = "default" if f.name.lower().startswith(".env") else _profile(doc, f.name)
            if f.name.lower().startswith(".env") and f.name != ".env":
                prof = f.name[5:] or "default"
            for _path, url, sib in _walk_cfg(doc):
                url, ok_url = _env(url, envf)
                if not ok_url or not url:
                    continue
                c = _parse_url(url)
                if not c:
                    continue
                user, _ = _env(str(sib.get("username") or sib.get("user") or c.get("user") or ""), envf)
                pw, known = _env(str(sib.get("password") or c.get("password") or ""), envf)
                rel = next((f.relative_to(t).as_posix() for t in tops if f.is_relative_to(t)), f.as_posix())
                rel_top = next((t for t in tops if f.is_relative_to(t)), None)
                where = f"{rel}:{_line_of(text, url.split('?')[0][-40:]) or 1}"
                cid = _cid(c.get("kind"), c.get("host"), c.get("port"), c.get("database"), user, prof)
                if cid in seen:
                    continue
                item = {"id": cid, "kind": c.get("kind"), "profile": prof,
                        **{k: c[k] for k in ("host", "port", "database", "schema") if c.get(k)},
                        **({"user": user} if user else {}), "at": where, "has_password": bool(pw) and known,
                        "_secret": {"password": pw, "folder": str(f.parent), "top": str(rel_top or "")}}
                names = " ".join(str(x) for x in (prof, c.get("host"), c.get("database"), f.name))
                if PROD_RX.search(names):
                    item["prod"] = True
                if c.get("unsupported") or c.get("kind") not in ("postgresql", "mysql", "sqlite"):
                    item["unsupported"] = True
                seen[cid] = item
    return list(seen.values())


def public(c: dict) -> dict:
    """에이전트에 보일 모양 — 비밀번호는 없다."""
    return {k: v for k, v in c.items() if not k.startswith("_")}


def label(c: dict) -> str:
    loc = c.get("database") if c.get("kind") == "sqlite" else f"{c.get('host')}:{c.get('port')}/{c.get('database') or ''}"
    return f"{c.get('kind')} {loc}" + (f" (스키마 {c['schema']})" if c.get("schema") else "") + f" · 프로필 {c.get('profile')} · {c.get('at')}"


def _strip_sql(sql: str) -> str:
    s = re.sub(r"--[^\n]*", " ", sql)
    s = re.sub(r"/\*.*?\*/", " ", s, flags=re.S)
    return s


def check_sql(sql: str) -> str | None:
    """읽기 문장 하나인지 — 아니면 까닭. 문자열 안의 낱말은 보지 않는다 (WHERE name = 'update' 는 된다)."""
    s = _strip_sql(sql).strip().rstrip(";").strip()
    if not s:
        return "조회문이 비었다"
    bare = re.sub(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"", "''", s)
    if ";" in bare:
        return "한 번에 조회문 하나만 — ; 로 여러 문장을 잇지 않는다"
    first = bare.split(None, 1)[0].lower()
    if first not in READ_FIRST:
        return f"읽기 문장만 받는다 (SELECT·WITH·SHOW·EXPLAIN) — '{first}' 는 받지 않는다"
    if first == "explain" and re.search(r"\banalyze\b", bare, re.I):
        return "EXPLAIN ANALYZE 는 조회를 실제로 돌린다 — EXPLAIN 만 쓴다"
    m = WRITE_WORDS.search(bare)
    if m and first != "explain":
        return f"읽기 문장 안에 바꾸는 말('{m.group(0)}')이 있다 — 조회만 한다"
    m = DANGER_FN.search(bare)
    if m:
        return f"조회에 쓰지 않는 서버 함수('{m.group(1)}')다 — 표의 값을 읽는 조회만 한다"
    return None


def _mask(col: str, value):
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(value))} bytes>"
    text = str(value)
    if PERSONAL_COL.search(str(col)):
        return "***" if text else text
    text = EMAIL_VAL.sub("***@***", text)
    text = PHONE_VAL.sub("***-****-****", text)
    return text if len(text) <= CELL_MAX else text[:CELL_MAX] + "…"


def _connect(c: dict):
    sec = c.get("_secret") or {}
    kind = c.get("kind")
    if kind == "sqlite":
        import sqlite3
        p = Path(c.get("database") or "")
        if not p.is_absolute():
            for base in (sec.get("folder"), sec.get("top")):
                if base and (Path(base) / p).is_file():
                    p = Path(base) / p
                    break
        if not p.is_file():
            raise RuntimeError(f"SQLite 파일이 없다: {c.get('database')}")
        return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=CONNECT_SEC), "sqlite"
    if kind in ("postgresql", "mysql"):
        # 닿는지 먼저 짧게 — 소켓 대기는 DB 의 조회 시간 제한보다 길게 둬야 오래 걸린 조회가 DB 쪽에서 멈추고 까닭이 돌아온다
        import socket
        socket.create_connection((c["host"], int(c.get("port") or (5432 if kind == "postgresql" else 3306))), CONNECT_SEC).close()
    if kind == "postgresql":
        import pg8000.dbapi
        conn = pg8000.dbapi.connect(user=c.get("user") or "postgres", password=sec.get("password") or None, host=c["host"],
                                    port=int(c.get("port") or 5432), database=c.get("database") or None, timeout=TIMEOUT_SEC + 10,
                                    application_name="beom-workbench-readonly")
        cur = conn.cursor()
        cur.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
        cur.execute(f"SET statement_timeout = {TIMEOUT_SEC * 1000}")
        if c.get("schema") and re.fullmatch(r"[\w$]+", c["schema"]):
            cur.execute(f'SET search_path TO "{c["schema"]}", public')
        conn.commit()
        return conn, "postgresql"
    if kind == "mysql":
        import pymysql
        conn = pymysql.connect(host=c["host"], port=int(c.get("port") or 3306), user=c.get("user") or "", password=sec.get("password") or "",
                               database=c.get("database") or None, connect_timeout=CONNECT_SEC, read_timeout=TIMEOUT_SEC + 10,
                               charset="utf8mb4")
        cur = conn.cursor()
        try:
            cur.execute(f"SET SESSION MAX_EXECUTION_TIME = {TIMEOUT_SEC * 1000}")
        except Exception:  # noqa: BLE001 — MariaDB 는 다른 이름(max_statement_time)이다
            try:
                cur.execute(f"SET SESSION max_statement_time = {TIMEOUT_SEC}")
            except Exception:  # noqa: BLE001
                pass
        cur.execute("SET SESSION TRANSACTION READ ONLY")
        return conn, "mysql"
    raise RuntimeError(f"이 종류의 DB 는 아직 읽지 못한다: {kind}")


def query(c: dict, sql: str, limit: int = ROWS_MAX) -> dict:
    """읽기 전용으로 한 번 조회 — {columns, rows, row_count, truncated, ms, masked}. 쓰기 문장·운영 접속은 여기 오기 전에 걸러진다."""
    bad = check_sql(sql)
    if bad:
        raise ValueError(bad)
    if c.get("prod"):
        raise PermissionError("운영으로 보이는 접속이라 열지 않는다")
    limit = max(1, min(int(limit or ROWS_MAX), ROWS_MAX))
    t0 = time.time()
    conn, kind = _connect(c)
    try:
        cur = conn.cursor()
        if kind == "mysql":
            cur.execute("START TRANSACTION READ ONLY")
        cur.execute(_strip_sql(sql).strip().rstrip(";"))
        cols = [d[0] for d in (cur.description or [])]
        got = cur.fetchmany(limit + 1) if cols else []
        rows = [[_mask(cols[i], v) for i, v in enumerate(r)] for r in got[:limit]]
        masked = sorted({cols[i] for r in got[:limit] for i, v in enumerate(r) if v is not None and _mask(cols[i], v) != str(v)})
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        return {"columns": cols, "rows": rows, "row_count": len(rows), "truncated": len(got) > limit,
                "ms": int((time.time() - t0) * 1000), **({"masked": masked[:20]} if masked else {})}
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
