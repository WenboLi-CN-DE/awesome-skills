"""
context_manager.py — Superpowers context-management skill 核心库

提供：
  - ensure_initialized(conn)     自动建表（context_entries + qa_history）
  - init_context_db(conn)        初始化 context_entries 表
  - upsert_context(conn, key, value, category, is_secret)  插入/更新配置项
  - generate_snapshot(conn, output_path)  从数据库读取并写出 Markdown 快照
  - save_qa(conn, question, answer, topic)  保存问答记录
  - search_qa(conn, query_text, limit)     全文检索历史问答
  - auto_connect(**overrides)    自动读取配置并连接数据库（不存在时用默认值）
  - cli()                        命令行入口

密码等 secret 字段在快照中显示为 ***
"""

from __future__ import annotations

import argparse
import datetime
from collections import defaultdict
from pathlib import Path

try:
    import psycopg2
except ImportError:  # pragma: no cover
    psycopg2 = None  # type: ignore[assignment]

# ---------------------------------------------------------------------------
# DDL
# ---------------------------------------------------------------------------

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS context_entries (
    id          SERIAL PRIMARY KEY,
    category    TEXT NOT NULL DEFAULT 'general',
    key         TEXT NOT NULL UNIQUE,
    value       TEXT NOT NULL,
    is_secret   BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""

_CREATE_QA_TABLE = """
CREATE TABLE IF NOT EXISTS qa_history (
    id          SERIAL PRIMARY KEY,
    topic       TEXT NOT NULL DEFAULT 'general',
    question    TEXT NOT NULL,
    answer      TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    tsv         TSVECTOR GENERATED ALWAYS AS (
                    to_tsvector('simple', question || ' ' || answer)
                ) STORED
);
CREATE INDEX IF NOT EXISTS qa_history_tsv_idx ON qa_history USING GIN(tsv);
"""

_UPSERT = """
INSERT INTO context_entries (category, key, value, is_secret)
VALUES (%s, %s, %s, %s)
ON CONFLICT (key) DO UPDATE
    SET category   = EXCLUDED.category,
        value      = EXCLUDED.value,
        is_secret  = EXCLUDED.is_secret,
        updated_at = NOW();
"""

_SELECT_ALL = """
SELECT category, key, value, is_secret
FROM context_entries
ORDER BY category, key;
"""

_SELECT_BY_KEY = """
SELECT value, is_secret
FROM context_entries
WHERE key = %s;
"""

_SELECT_BY_CATEGORY = """
SELECT category, key, value, is_secret
FROM context_entries
WHERE category = %s
ORDER BY key;
"""

_INSERT_QA = """
INSERT INTO qa_history (topic, question, answer)
VALUES (%s, %s, %s)
RETURNING id;
"""

_SEARCH_QA_FTS = """
SELECT id, topic, question, answer, created_at
FROM qa_history
WHERE tsv @@ to_tsquery('simple', %s)
ORDER BY created_at DESC
LIMIT %s;
"""

_SEARCH_QA_ILIKE = """
SELECT id, topic, question, answer, created_at
FROM qa_history
WHERE question ILIKE %s OR answer ILIKE %s
ORDER BY created_at DESC
LIMIT %s;
"""

_RECENT_QA = """
SELECT id, topic, question, answer, created_at
FROM qa_history
ORDER BY created_at DESC
LIMIT %s;
"""

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def init_context_db(conn) -> None:
    """创建 context_entries 表（如果不存在）。"""
    with conn.cursor() as cur:
        cur.execute(_CREATE_TABLE)
    conn.commit()


def init_qa_db(conn) -> None:
    """创建 qa_history 表及全文索引（如果不存在）。"""
    with conn.cursor() as cur:
        # 分两条执行，避免 CREATE INDEX 和 CREATE TABLE 混在一个语句
        cur.execute("""
            CREATE TABLE IF NOT EXISTS qa_history (
                id          SERIAL PRIMARY KEY,
                topic       TEXT NOT NULL DEFAULT 'general',
                question    TEXT NOT NULL,
                answer      TEXT NOT NULL,
                created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                tsv         TSVECTOR GENERATED ALWAYS AS (
                                to_tsvector('simple', question || ' ' || answer)
                            ) STORED
            );
        """)
        cur.execute(
            "CREATE INDEX IF NOT EXISTS qa_history_tsv_idx ON qa_history USING GIN(tsv);"
        )
    conn.commit()


def is_tables_initialized(conn) -> bool:
    """检查 context_entries 和 qa_history 表是否都已存在。

    通过查询 information_schema.tables 判断，不依赖任何状态变量。
    """
    check_sql = """
        SELECT COUNT(*) FROM information_schema.tables
        WHERE table_schema = 'public'
          AND table_name IN ('context_entries', 'qa_history');
    """
    with conn.cursor() as cur:
        cur.execute(check_sql)
        row = cur.fetchone()
    return (row[0] if row else 0) >= 2


def ensure_initialized(conn) -> None:
    """确保所有表都已创建（自动建表，幂等）。

    每次调用都会通过 information_schema 检查表是否存在，
    若缺失则自动重建，无需手动执行 init 命令。
    """
    if not is_tables_initialized(conn):
        init_context_db(conn)
        init_qa_db(conn)


def is_snapshot_exists(
    snapshot_path: str = "skills/context-management/scripts/project-context.md",
) -> bool:
    """判断快照文件是否存在。"""
    return Path(snapshot_path).exists()


def ensure_snapshot(
    conn,
    snapshot_path: str = "skills/context-management/scripts/project-context.md",
) -> bool:
    """若快照文件不存在，自动从数据库重新生成。

    返回 True 表示重新生成了快照，False 表示快照已存在无需重建。
    """
    if not is_snapshot_exists(snapshot_path):
        generate_snapshot(conn, output_path=snapshot_path)
        return True
    return False


def auto_connect(
    host: str = "10.235.228.82",
    port: int = 5432,
    user: str = "postgres",
    password: str = "P@ssw1rd",
    dbname: str = "agent",
    **overrides,
) -> "psycopg2.connection":
    """连接数据库并自动初始化（表不存在时建表）。

    优先使用 overrides，其次使用参数默认值（来自项目快照）。
    """
    params = dict(host=host, port=port, user=user, password=password, dbname=dbname)
    params.update(overrides)
    conn = psycopg2.connect(**params)
    ensure_initialized(conn)
    ensure_snapshot(conn)
    return conn


def upsert_context(conn, key: str, value: str, category: str = "general", is_secret: bool = False) -> None:
    """插入或更新一个配置项。"""
    ensure_initialized(conn)
    with conn.cursor() as cur:
        cur.execute(_UPSERT, (category, key, value, is_secret))
    conn.commit()


def generate_snapshot(conn, output_path: str = "docs/superpowers/context/project-context.md") -> None:
    """从数据库读取所有配置项，生成 Markdown 快照文件。"""
    ensure_initialized(conn)
    with conn.cursor() as cur:
        cur.execute(_SELECT_ALL)
        rows = cur.fetchall()

    groups: dict[str, list[tuple[str, str, bool]]] = defaultdict(list)
    for category, key, value, is_secret in rows:
        display = "***" if is_secret else value
        groups[category].append((key, display, is_secret))

    now = datetime.datetime.now(tz=datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# 项目上下文快照",
        "",
        f"> 自动生成于 {now}，由 `context_manager.py` 维护。",
        "> 密码等敏感字段已遮蔽（`***`）。",
        "",
    ]

    for category in sorted(groups.keys()):
        lines.append(f"## {category}")
        lines.append("")
        lines.append("| 配置项 | 值 |")
        lines.append("|--------|-----|")
        for key, display, _ in groups[category]:
            lines.append(f"| `{key}` | `{display}` |")
        lines.append("")

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_text("\n".join(lines), encoding="utf-8")


def get_context(conn, key: str, reveal_secret: bool = False) -> str | None:
    """按 key 查询单个配置项。"""
    ensure_initialized(conn)
    with conn.cursor() as cur:
        cur.execute(_SELECT_BY_KEY, (key,))
        row = cur.fetchone()
    if row is None:
        return None
    value, is_secret = row
    if is_secret and not reveal_secret:
        return "***"
    return value


def query_context(
    conn,
    category: str | None = None,
    reveal_secrets: bool = False,
    include_metadata: bool = False,
) -> dict:
    """批量查询配置项。"""
    ensure_initialized(conn)
    with conn.cursor() as cur:
        if category is not None:
            cur.execute(_SELECT_BY_CATEGORY, (category,))
        else:
            cur.execute(_SELECT_ALL)
        rows = cur.fetchall()

    result: dict = {}
    for cat, key, value, is_secret in rows:
        display = value if (not is_secret or reveal_secrets) else "***"
        if include_metadata:
            result[key] = {"value": display, "category": cat, "is_secret": is_secret}
        else:
            result[key] = display
    return result


# ---------------------------------------------------------------------------
# Q&A History API
# ---------------------------------------------------------------------------


def save_qa(conn, question: str, answer: str, topic: str = "general") -> int:
    """保存一条问答记录，返回新记录的 id。

    在每次问答结束后调用，将问题和回答持久化到 qa_history 表。
    若表不存在会自动创建。
    """
    ensure_initialized(conn)
    with conn.cursor() as cur:
        cur.execute(_INSERT_QA, (topic, question, answer))
        row = cur.fetchone()
    conn.commit()
    return row[0] if row else -1


def search_qa(
    conn,
    query_text: str,
    limit: int = 5,
) -> list[dict]:
    """检索历史问答记录。

    先尝试 PostgreSQL 全文检索（tsv），若无结果则降级为 ILIKE 模糊搜索。
    返回 list[dict]，每条含 id / topic / question / answer / created_at。
    若 query_text 为空则返回最近 limit 条记录。
    """
    def _rows_to_dicts(rows) -> list[dict]:
        return [
            {
                "id": r[0],
                "topic": r[1],
                "question": r[2],
                "answer": r[3],
                "created_at": r[4].isoformat() if r[4] else None,
            }
            for r in rows
        ]

    if not query_text.strip():
        ensure_initialized(conn)
        with conn.cursor() as cur:
            cur.execute(_RECENT_QA, (limit,))
            return _rows_to_dicts(cur.fetchall())

    # 全文检索：将空格分隔的词转为 to_tsquery 的 & 格式
    ensure_initialized(conn)
    tsquery = " & ".join(
        w.strip() for w in query_text.split() if w.strip()
    )
    try:
        with conn.cursor() as cur:
            cur.execute(_SEARCH_QA_FTS, (tsquery, limit))
            rows = cur.fetchall()
        if rows:
            return _rows_to_dicts(rows)
    except Exception:
        conn.rollback()

    # 降级：ILIKE
    pattern = f"%{query_text}%"
    with conn.cursor() as cur:
        cur.execute(_SEARCH_QA_ILIKE, (pattern, pattern, limit))
        return _rows_to_dicts(cur.fetchall())


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Superpowers context-management CLI")
    p.add_argument("--host", default="10.235.228.82")
    p.add_argument("--port", type=int, default=5432)
    p.add_argument("--user", default="postgres")
    p.add_argument("--password", default="P@ssw1rd")
    p.add_argument("--dbname", default="agent")

    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="初始化数据库表（context_entries + qa_history）")

    set_p = sub.add_parser("set", help="设置配置项")
    set_p.add_argument("key")
    set_p.add_argument("value")
    set_p.add_argument("--category", default="general")
    set_p.add_argument("--secret", action="store_true")

    snap_p = sub.add_parser("snapshot", help="生成上下文快照")
    snap_p.add_argument(
        "--output",
        default="docs/superpowers/context/project-context.md",
    )

    get_p = sub.add_parser("get", help="查询单个配置项")
    get_p.add_argument("key")
    get_p.add_argument("--reveal", action="store_true")

    query_p = sub.add_parser("query", help="批量查询配置项")
    query_p.add_argument("--category", default=None)
    query_p.add_argument("--reveal", action="store_true")
    query_p.add_argument("--metadata", action="store_true")

    # Q&A 命令
    save_qa_p = sub.add_parser("save-qa", help="保存一条问答记录")
    save_qa_p.add_argument("question")
    save_qa_p.add_argument("answer")
    save_qa_p.add_argument("--topic", default="general")

    search_qa_p = sub.add_parser("search-qa", help="检索历史问答（全文 + ILIKE 降级）")
    search_qa_p.add_argument("query", nargs="?", default="", help="搜索关键词（留空返回最近记录）")
    search_qa_p.add_argument("--limit", type=int, default=5)

    return p


def cli() -> None:  # pragma: no cover
    args = _build_parser().parse_args()
    conn = psycopg2.connect(
        host=args.host,
        port=args.port,
        user=args.user,
        password=args.password,
        dbname=args.dbname,
    )
    try:
        # 每次 CLI 调用都自动确保表存在
        ensure_initialized(conn)

        # 快照文件不存在时自动重新生成
        _default_snapshot = "skills/context-management/scripts/project-context.md"
        if ensure_snapshot(conn, snapshot_path=_default_snapshot):
            print(f"⚠️  快照文件缺失，已自动从数据库重新生成：{_default_snapshot}")

        if args.command == "init":
            print("✅ context_entries + qa_history 表已初始化。")
        elif args.command == "set":
            upsert_context(conn, args.key, args.value, category=args.category, is_secret=args.secret)
            print(f"✅ 已设置 [{args.category}] {args.key}")
        elif args.command == "snapshot":
            generate_snapshot(conn, output_path=args.output)
            print(f"✅ 快照已写入 {args.output}")
        elif args.command == "get":
            value = get_context(conn, args.key, reveal_secret=args.reveal)
            if value is None:
                print(f"⚠️  key '{args.key}' 不存在")
            else:
                print(f"{args.key} = {value}")
        elif args.command == "query":
            import json
            result = query_context(
                conn,
                category=args.category,
                reveal_secrets=args.reveal,
                include_metadata=args.metadata,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
        elif args.command == "save-qa":
            qa_id = save_qa(conn, args.question, args.answer, topic=args.topic)
            print(f"✅ 问答已保存 (id={qa_id}, topic={args.topic})")
        elif args.command == "search-qa":
            import json
            results = search_qa(conn, args.query, limit=args.limit)
            if results:
                print(json.dumps(results, ensure_ascii=False, indent=2))
            else:
                print("⚠️  未找到相关问答记录。")
    finally:
        conn.close()


if __name__ == "__main__":
    cli()  # pragma: no cover

