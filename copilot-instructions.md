# copilot-instructions.md

```markdown
# GitHub Copilot 指令 — 基于 Superpowers 工作流

---

## 📌 强制上下文（每次对话必须执行，无一例外）

> 技能：`context-management`

### 🔴 对话开始协议（回答任何问题之前必须完成以下三步）

**第一步 — 读取项目上下文快照：**

读取文件 `.github/docs/superpowers/context/project-context.md`，获取数据库连接信息（host / port / user / db_name；密码显示为 `***`）、服务端口与端点等项目级配置。

**第二步 — 检索相关历史问答（先于回答执行）：**

```bash
python skills/context-management/scripts/context_manager.py \
  --host <sql_host> --user <sql_user> --password <sql_password> --dbname <sql_db_name> \
  search-qa "<用户问题关键词>" --limit 5
```

- 若有相关历史，在回答中注明"历史记录参考"并引用要点。
- 若无结果，正常回答。

**第三步 — 将本次问答入库（回答完成后立即执行）：**

```bash
python skills/context-management/scripts/context_manager.py \
  --host <sql_host> --user <sql_user> --password <sql_password> --dbname <sql_db_name> \
  save-qa "<用户完整问题>" "<本次回答摘要>" --topic "<主题标签>"
```

> ⚠️ **这三步是强制的，不是可选的。跳过任何一步都违反工作流。**

---

**配置读取规则：**
- 引用任何配置值时，必须从快照中读取，不得猜测或使用硬编码值。
- 如果快照文件不存在，提示用户运行：
  ```bash
  python .github/skills/context-management/scripts/init_project_context.py \
    --host <host> --user <user> --password <pwd> --dbname <dbname>
  ```
- 密码字段始终显示为 `***`，不得在对话中明文输出。
- **自动表检测**：`context_manager.py` 中的每个公共 API 函数在执行前都会通过 `is_tables_initialized(conn)` 检查数据库表是否存在（查询 `information_schema.tables`）。若表被意外删除，**任意一次 API 调用都会自动重建表结构**，无需手动干预。
- **跨会话检索**：当需要在代码中动态获取配置时，使用以下 API 直接查数据库（不依赖快照文件）：
  ```python
  # 单条查询
  value = get_context(conn, "sql_host")
  # 批量查询（按 category）
  config = query_context(conn, category="database")
  # 带元数据
  full = query_context(conn, include_metadata=True)
  ```
  函数位于 `.github/skills/context-management/scripts/context_manager.py`。

---