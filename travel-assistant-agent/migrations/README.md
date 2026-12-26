# 数据库迁移

可执行迁移入口：

```bash
cd backend
python -m app.migrate
python -m app.migrate --check
```

`app.migrate` 幂等且跨进程安全：

1. SQLite 使用同目录 `.migrate.lock` 文件锁；PostgreSQL 使用 session advisory lock。
2. SQLite 在文件锁内切换 WAL；随后执行 `Base.metadata.create_all(checkfirst=True)` 并有限重试并行建表竞争。
3. `Database._apply_expand_columns()` 仅补齐旧 v1 数据库缺失列/索引，不删除用户数据。
4. 当前模型不包含知识库或检索表；`schema_migrations(version='001_initial')` 在初始化时幂等提交。

`--check` 是只读检查：SQLite 以 `mode=ro` 打开，不创建缺失数据库、不改 WAL、不写 ledger；未初始化时以非零退出码返回状态 JSON。

`001_initial.sql` 是同一 ORM 模型的 PostgreSQL 基线 DDL：建表、索引均使用
`IF NOT EXISTS`，旧库扩展列使用 `ADD COLUMN IF NOT EXISTS`，ledger 使用
`ON CONFLICT DO NOTHING`，可在空库或已初始化库重复执行。线上变更继续采用
expand → migrate → contract；已提交的 `plan_versions` 与用户记忆不得通过回滚删除。

`003_remove_legacy_retrieval.sql` 只用于清理 v1.0 历史库中的旧检索表与缓存；新库不会创建这些表。

Compose 的 API 容器在启动时执行迁移；独立 Worker 依赖 API 健康后启动，不重复执行
迁移。本入口本身也可安全重复执行。
