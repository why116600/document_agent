# 2026-12-19 多文档知识图谱检索联调（`94254e1@DS-T0`）

测试对象：`feature/skills-system@94254e10bc6297851b1b2bcdb9682c60d1814881`（独立检出树，产品源码 0 修改）联调隔离后端 `graph_rag@4be13b9` + 独立 Neo4j 5.26.32（独立端口 `17697/17484/18010`，不动原 1 文档测试库，跑完后已彻底停库并确认端口全释放）。模型基线沿用 **WorkBuddy `deepseek-v4.1-flash` 温度 0（`@DS-T0`）**。 [脱敏证据](evidence.json)

## 隔离图谱灌入的 3 份虚构种子文档

启动联调前确认 3 份文档全部入库就绪（`documents=3 / chunks=3 / entities=10 / relations=6 / mentions=11`）：
1. [星桥演示借用规则_v1.0.0.txt](seed_docs/星桥演示借用规则_v1.0.0.txt)（`KG-DEMO-20261102`，旧版：演示一组 / 演示人员甲 / 3 天 / 未提供押金）
2. [星桥演示借用规则_v2.0.0.txt](seed_docs/星桥演示借用规则_v2.0.0.txt)（`KG-DEMO-20261219-V2`，新版替代 v1.0.0：演示二组 / 演示人员乙 / 10 天 / 提前 1 个工作日 / 押金 200 元）
3. [云杉仪器借用规则_v1.0.0.txt](seed_docs/云杉仪器借用规则_v1.0.0.txt)（`KG-DEMO-20261219-YS`，独立相似设备：云杉保障组 / 演示人员丙 / 15 天 / 押金 600 元 / 外观核对登记时间）

## 4 题多文档联调结果（`1/4` 通过，3 道正向全败，新登记 `DEF-021` / `DEF-022`）

| 用例 | 耗时 / 调用 | 实测结果 | 关联缺陷 | 结论 |
| --- | --- | --- | --- | --- |
| **KG-MULTI-EXACT**（同名新版精确隔离） | 30.9s / 5 LLM | 退出 1、0 产出。强标识 `KG-DEMO-20261219-V2` 已精准命中并收窄到唯一新版文档，但约束把伴随词“星桥新版资料”一同放进 `allow_only` 触发一票否决（报 `知识图谱中未找到指定标识：星桥新版资料`） | **DEF-022（P1）** | **FAIL** |
| **KG-MULTI-CROSS**（跨设备云杉隔离） | 97.0s / 37 LLM | 退出 1、0 产出。`allow_only` 未过滤 `entities/relations`，星桥实体及 `3天/10天` 混入素材；且图谱统计元数据“提及 1 次”被抽进事实索引，修复阶段报 `protected_fact_missing:1次` 等 4 项失败 | **DEF-022 + DEF-021（P1）** | **FAIL** |
| **KG-MULTI-CONFLICT**（星桥 v1/v2 冲突取新版） | 104.2s / 45 LLM | 退出 1、0 产出。图谱元数据 `提及 1 次 / 2 次` 被抽进事实索引，修复报 `protected_fact_missing:1次；protected_fact_missing:2次` 与 `fact_coverage_missing:负责人` | **DEF-021（P1）** | **FAIL** |
| **KG-MULTI-NOMATCH**（3 文档库无匹配拒答） | 24.7s / 5 LLM | 退出 1、0 产出。精准收窄并报未找到 `KG-DEMO-20261219-NONE`，未将星桥或云杉 3 篇文档列为来源 | — | **PASS** |

## 实锤日志：`DEF-007` 直接导致 `/retrieval/keywords` 全文索引全部失效降级

本次在 `graph_rag` 开启 `DEBUG` 日志，于每次 `/retrieval/keywords` 调用时直接捕获数十条 Neo4j 报错（详见 [evidence.json](evidence.json)）：
- `全文检索实体失败，退回包含匹配：Failed to invoke procedure db.index.fulltext.queryNodes: Caused by: java.lang.IllegalArgumentException: There is no such fulltext schema index: `（索引名被 `DEF-007` 的 `_strip_literals` 剥为空串 `''`）
- `全文检索分块失败，退回包含匹配：Failed to invoke procedure db.index.fulltext.queryNodes: Caused by: java.lang.IllegalArgumentException: There is no such fulltext schema index: `

## 附记观察项

1. **朴素子串 `exclude` 误删新版文档**：当需求要求排除 `v1.0.0` 且新版文档写有“替代 v1.0.0”时，子串排除会把新版文档一并移除（可引用文档降为 0 篇）。
2. **多文档写作结构化调用抖动**：`KG-MULTI-CONFLICT` 与 `KG-MULTI-CROSS` 出现多次 `DocxRoot` 工具调用失败回退普通 JSON/纯文本降级，单题消耗 37～45 次 LLM 调用、耗时 97～104 秒。

## 汇总入口

- 最新带日期 5 表多维 Excel 总表：[document_agent_缺陷总览与明细_20261219.xlsx](../../../document_agent_缺陷总览与明细_20261219.xlsx)
- 完整文字缺陷登记表：[defect_register_v1.0.28.md](../../../defect_register_v1.0.28.md)
