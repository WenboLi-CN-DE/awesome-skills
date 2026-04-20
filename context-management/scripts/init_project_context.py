"""
init_project_context.py — 一次性初始化脚本

将项目默认配置写入 context_entries 表。
密码等敏感字段用 --secret 标记，快照中自动遮蔽。

用法：
    python init_project_context.py \
        --host 10.235.228.82 --user postgres --password P@ssw1rd --dbname agent
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 确保可以 import context_manager（同目录）
sys.path.insert(0, str(Path(__file__).parent))
import context_manager  # noqa: E402

import psycopg2  # noqa: E402

# ---------------------------------------------------------------------------
# 项目默认配置（按需修改）
# ---------------------------------------------------------------------------

DEFAULT_ENTRIES = [
    # (category, key, value, is_secret)
    ("database", "sql_host",     "10.235.228.82", False),
    ("database", "sql_port",     "5432",          False),
    ("database", "sql_user",     "postgres",      False),
    ("database", "sql_password", "P@ssw1rd",      True),   # ← 快照中显示 ***
    ("database", "sql_db_name",  "agent",         False),
]


def main() -> None:
    parser = argparse.ArgumentParser(description="初始化项目上下文配置到数据库")
    parser.add_argument("--host",     default="localhost")
    parser.add_argument("--port",     type=int, default=5432)
    parser.add_argument("--user",     default="postgres")
    parser.add_argument("--password", default="")
    parser.add_argument("--dbname",   default="postgres")
    parser.add_argument(
        "--snapshot-output",
        default="docs/superpowers/context/project-context.md",
        help="初始化完成后立即生成快照的输出路径（留空则跳过）",
    )
    args = parser.parse_args()

    conn = psycopg2.connect(
        host=args.host,
        port=args.port,
        user=args.user,
        password=args.password,
        dbname=args.dbname,
    )
    try:
        print("⏳ 初始化数据库表（context_entries + qa_history）...")
        context_manager.ensure_initialized(conn)
        print("✅ 表已就绪。")

        print("⏳ 写入默认配置项...")
        for category, key, value, is_secret in DEFAULT_ENTRIES:
            context_manager.upsert_context(conn, key, value, category=category, is_secret=is_secret)
            masked = "***" if is_secret else value
            print(f"   [{category}] {key} = {masked}")

        print("✅ 所有配置项已写入。")

        if args.snapshot_output:
            print(f"⏳ 生成快照 → {args.snapshot_output}")
            context_manager.generate_snapshot(conn, output_path=args.snapshot_output)
            print(f"✅ 快照已写入 {args.snapshot_output}")

    finally:
        conn.close()


if __name__ == "__main__":
    main()

