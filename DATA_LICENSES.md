# 代码、文档与数据许可范围

本仓库不是对所有文件统一使用同一个许可证。发布和再分发时，以下边界同时生效。

## 软件代码

`travel-assistant-agent/` 下的后端、Android 客户端、脚本及其测试采用根目录
[`LICENSE`](LICENSE) 中的 **MIT License**。

## 产品文档与说明

`00-rules/`、`01-产品文档/`、`02-交付材料/` 及仓库内原创 Markdown 说明采用
**CC BY 4.0**。引用到的第三方名称、事实和材料仍归原权利人。

## 全国旅游知识库

`travel-assistant-agent/knowledge/national/documents.approved.jsonl`、`manifest.json`、
`source-registry.json` 与 `quality-report.md` 是为旅行规划整理的受控快照：

- 文化和旅游部、国家文物局及国家公园公告属于**官方公开信息**；本项目只保留规划所需的
  事实字段、短摘要和官方回链，不主张对官方原文取得新的独占权利，也不把官方公开信息
  表述为开放许可。
- UNESCO World Heritage `whc001` 数据采用 **CC-BY-SA-3.0-IGO**。涉及 UNESCO 名称、
  类别、标准、面积和列入年份的记录保留署名与 ShareAlike 要求。
- `chinaciv` 仅作为省域映射与公开字段整理中间来源；其代码许可不自动覆盖上游数据条款。
  原始缓存 `knowledge/national/raw/` 不进入开源仓库，构建脚本可按来源重新拉取。
- 博物馆开放时间、预约方式、免费状态等只作 `static_reference`，不属于实时事实；正式使用
  前须回链场馆官方公告。

建议引用格式：

> 旅行规划agent 全国重点旅游知识库（快照 2026-12-25），来源包括文化和旅游部、国家文物局、
> UNESCO World Heritage Centre 与国家林业和草原局公开资料。

## 不包含的内容

本仓库不包含真实 LLM、高德、RAGFlow、数据库、备份或 TLS 密钥，不包含用户旅行记录、
长期记忆正文、生产数据库或服务器备份。APK 中的第三方依赖遵循各自许可证，详见构建元数据。
