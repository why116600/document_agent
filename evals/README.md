# `evals/` — 企业智能体通用评测框架首版落地（M0/M1/M2规则/M3离线重评分）

本目录独立于产品 `src/`，直接对齐《企业智能体通用评测框架 具体实施方案》，基于现有冻结资产与 `@DS-T0` 真实运行记录构建，支持**标准化题库冻结 → 离线自动规则评分 → 一键生成多维 Excel 缺陷看板 + HTML/CSV/JSON 版本对比报告**。

## 目录结构

- `schemas.py`：Pydantic v2 四大核心数据契约（`TestCase` / `AgentRun` / `MetricResult` / `RunManifest`）
- `dataset_builder.py`：从冻结语料生成并校验 M1 题库（18 条结构化用例：15 条核心 + 10 条冒烟、48 条原子事实、28 条证据需求、4 维标签与输入哈希）
- `cases/document_agent_v0.1.json` & `cases/dataset_manifest_v0.1.json`：冻结的 M1 结构化题库与 SHA-256 清单
- `rule_evaluator.py`：独立 `python-docx` 规则评价器与离线重评分器（不读取被测 Agent 自评 `verification_report`，无遥测指标按规范标 `unjudgeable` / `not_applicable`）
- `export_reports.py`：一键离线重评分并导出 **5 表纯测试侧、无硬编码版本表头** 的多维 `.xlsx`（`总览看板` / `缺陷明细表` / `分支运行流水表` / `标准题库清单` / `编号与字段说明`）+ HTML/CSV/JSON/JSONL 版本对比报告
- `tests/test_evals_suite.py`：`pytest` 验证套件（Schema 校验、原稿哈希完整性、已知错误负样本灵敏度测试、防自评绕过测试、Excel 公式结构校验）

## 常用一键命令

```powershell
# 1. 重新冻结并校验 M1 标准化题库（18 条用例）
python -B -X utf8 evals\dataset_builder.py

# 2. 对历史批次（453ea2f / 77361fe / 94254e1）执行离线自动重评分，一键生成 5 表多维 Excel 看板 + 三版本 HTML/CSV/JSON 对比报告
python -B -X utf8 evals\export_reports.py

# 3. 运行 pytest 回归（含 Schema、输入哈希与已知错误负样本验证）
python -B -X utf8 -m pytest evals\tests\test_evals_suite.py -v
```
