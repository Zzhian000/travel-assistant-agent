# 全国旅游知识库·国家重点版（B）

本目录保存面向“小长假、有限预算、大学生结伴出行”场景的全国重点旅游资源知识库。
v1.0.0 正式方案使用 `RAG_PROVIDER=local`：项目代码解析获批 JSONL、按规则切块，并写入
PostgreSQL/开发 SQLite 后由应用层 BM25-style 检索；不调用或部署 RAGFlow。

## 当前快照

- 文档数：1,304
- 省级行政区建档：34 / 34；其中 32 个地区有本次重点资源条目
- 构建状态：`approved`；当前公开快照仅包含审批后的 1,304 份文档
- 数据快照：2026-12-25
- 复核提醒有效期：2027-06-30；该日期只控制静态资料复核，不表示开放时间或票价在该日前实时有效

| 文档类型 | 数量 | 主要来源 |
| --- | ---: | --- |
| 国家5A级旅游景区 | 358 | 文化和旅游部公开名录 |
| 国家级旅游度假区 | 85 | 文化和旅游部公开名录 |
| 国家级旅游休闲街区 | 204 | 文化和旅游部公开名录 |
| 国家级滑雪旅游度假地 | 26 | 文化和旅游部公开名录 |
| 国家工业旅游示范基地 | 142 | 文化和旅游部公开名录 |
| 国家一级博物馆 | 327 | 国家文物局年度报告信息系统 |
| 世界遗产 | 61 | UNESCO WHC 开放数据 |
| 国家公园 | 5 | 国家林草局公开公告与省域映射 |
| 省级资源概览 | 34 | 上述资源和官方旅游机构入口聚合 |
| 重点旅游城市概览 | 62 | 至少拥有 2 家国家一级博物馆的地市 |

香港和台湾只完成了概览建档和缺口说明；本次重点资源条目未收录两地，不据此推断当地没有旅游资源。
澳门包含“澳门历史城区”世界遗产条目。

## 数据与许可边界

- 文化和旅游部、国家文物局和国家公园公告属于官方公开资料，不等同于开放许可；本项目仅保存规划所需事实、短摘要和官方回链，不复制完整受版权保护作品。
- UNESCO `whc001` 数据使用 `CC-BY-SA-3.0-IGO`，保留署名和许可标识。
- `chinaciv` 仅用于省域映射中间数据；代码许可为 MIT，最终事实仍回链 UNESCO 或官方公告。
- 原始缓存采用字段白名单，联系人、法人、电话和邮箱不进入知识条目；原文中的预约联系方式在落盘前脱敏。
- 开放时间、预约规则和免费开放状态仅作 `static_reference`，不当作实时事实；天气、票价、库存和临时闭园由实时工具另行核验。

## 生成与复核

公开仓库已包含获批快照。若本地还留有被忽略的原始缓存与草稿，可先审计再重建；
完整重建依赖这些原始缓存，不能在只有公开仓库内容时执行 build：

```powershell
python scripts/build_national_kb.py build
python scripts/build_national_kb.py validate
```

人工检查 `review-index.csv`、`source-registry.json` 和 `quality-report.md` 后：

```powershell
python scripts/build_national_kb.py approve `
  --confirm `
  --reviewer "<项目负责人>"
```

正式导入命令从 `travel-assistant-agent/backend` 执行：

```powershell
python scripts/import_local_kb.py
```

`documents.draft.jsonl` 不会被正式导入接受；只有审批后生成的
`documents.approved.jsonl` 会进入本地数据库。RAGFlow 仅保留为未来可选适配器，
不属于 v1.0.0 发布依赖。

## 文件说明

- `documents.approved.jsonl`：经审批并随公开仓库发布的 1,304 份文档。
- `source-registry.json`：来源、发布方、许可与回链登记。
- `review-index.csv`：便于逐条复核的索引。
- `quality-report.json` / `quality-report.md`：数量、覆盖与质量门禁结果。
- `manifest.json`：当前快照、文件摘要和审批状态。

公开仓库不包含 `raw/` 原始缓存和 `documents.draft.jsonl` 草稿；两者由
`travel-assistant-agent/.gitignore` 排除，避免把未审批材料或上游原始载荷误当成正式知识。
