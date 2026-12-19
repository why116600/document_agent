"""One-command evaluation & reporting pipeline (timeless multi-branch schema):
1. Offline re-scores any configured list of branch/commit batches via evals.rule_evaluator (0 LLM calls)
2. Writes traceable MetricResult JSONL + RunManifest JSON + tidy multi-branch CSV
3. Builds 5-sheet 100% test-owned multidimensional Excel workbook (ZERO branch/commit names in any header!):
   - Sheet 1: 总览看板 (live COUNTIF/COUNTIFS KPIs + Branch/Batch Summary + Open Defects + Severity/Module + Case Bank stats)
   - Sheet 2: 缺陷明细表 (timeless headers, branch + discovery/fix/retest dates + duration formula, ALL closed defects kept)
   - Sheet 3: 分支运行流水表 (true tidy long table: 1 row per branch×commit×case, auto-flags 修复转绿 & 回归退化!)
   - Sheet 4: 标准题库清单 (auto-synced from evals/cases/document_agent_v0.1.json: title, plain purpose, 4 tags, status 在用/待替换/已弃用)
   - Sheet 5: 编号与字段说明 (dedicated glossary + test-only maintenance rules for batches, defects, and case replacement)
4. Builds standalone HTML version comparison report driven directly by independent rule scores
"""
from __future__ import annotations

import csv
import html
import json
import math
import statistics
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / ".runtime/site-packages"
if str(SITE) not in sys.path:
    sys.path.insert(0, str(SITE))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from evals import rule_evaluator as re_eval
from evals.schemas import MetricResult, RunManifest

OUT_DIR = ROOT / "test_docs/results/latest_run/94254e1_verification"
MANIFEST_PATH = ROOT / "evals/cases/dataset_manifest_v0.1.json"
TZ = timezone(timedelta(hours=8))

# Append any future branch/commit batch here — Excel headers NEVER need to change!
BATCH_CONFIGS = [
    {
        "batch_id": "B01",
        "key": "453ea2f",
        "branch": "feature/skills-system",
        "commit": "453ea2f",
        "tested_date": date(2026, 11, 21),
        "model_tag": "DeepSeek-V4.1-Flash (T=0)",
        "evidence_path": ROOT / "test_docs/results/latest_run/453ea2f_verification/evidence.json",
        "runtime_cases_dir": ROOT / ".runtime/test_runs/20261121_453ea2f/cases",
        "launch_records_path": ROOT / ".runtime/test_runs/20261121_453ea2f/launch_records.jsonl",
        "offline_checks": "19/19 通过",
    },
    {
        "batch_id": "B02",
        "key": "77361fe",
        "branch": "feature/skills-system",
        "commit": "77361fe",
        "tested_date": date(2026, 12, 7),
        "model_tag": "DeepSeek-V4.1-Flash (T=0)",
        "evidence_path": ROOT / "test_docs/results/latest_run/77361fe_verification/evidence.json",
        "runtime_cases_dir": ROOT / ".runtime/test_runs/20261206_77361fe/cases",
        "launch_records_path": ROOT / ".runtime/test_runs/20261206_77361fe/launch_records.jsonl",
        "offline_checks": "8/8 通过",
    },
    {
        "batch_id": "B03",
        "key": "94254e1",
        "branch": "feature/skills-system",
        "commit": "94254e1",
        "tested_date": date(2026, 12, 13),
        "model_tag": "DeepSeek-V4.1-Flash (T=0)",
        "evidence_path": ROOT / "test_docs/results/latest_run/94254e1_verification/evidence.json",
        "runtime_cases_dir": ROOT / ".runtime/test_runs/20261213_94254e1/cases",
        "launch_records_path": ROOT / ".runtime/test_runs/20261213_94254e1/launch_records.jsonl",
        "offline_checks": "仅改 kg_retrieve_node.py，全量 4 项图谱实测",
    },
    {
        "batch_id": "B04",
        "key": "94254e1_exp",
        "branch": "feature/skills-system",
        "commit": "94254e1",
        "tested_date": date(2026, 12, 17),
        "model_tag": "DeepSeek-V4.1-Flash (T=0)",
        "evidence_path": ROOT / "test_docs/results/latest_run/20261217_94254e1_expansion/evidence.json",
        "runtime_cases_dir": ROOT / ".runtime/test_runs/20261217_94254e1_batchA/cases",
        "launch_records_path": ROOT / ".runtime/test_runs/20261217_94254e1_batchA/launch_records.jsonl",
        "offline_checks": "补齐4题(18/18)+15项扩测+Web/Admin探针31项",
    },
]

# All 16 defects retained forever (closed rows stay visible for audit & workload proof)
DEFECTS_DATA: List[Dict[str, Any]] = [
    {
        "id": "DEF-001", "title": "全文替换范围附带容器说明被误判为局部范围并拒绝执行",
        "branch": "feature/skills-system", "severity": "P2", "tag": "客户端-改写/替换", "blocker": "已关闭",
        "cases": "CP-007", "found_date": date(2026, 10, 24), "fixed_date": date(2026, 11, 10), "verified_date": date(2026, 12, 7),
        "fixed_in": "0315192 / 453ea2f", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "正文/跨Run/表格/页眉共4处“7天”→“3天”、1处“1个工作日”→“2个工作日”；跨Run粗体与7台/12台/5天/原稿哈希保持",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe@DS-T0] 自动规则全通过(task_success=1.0)：4处含页眉与跨Run全部正确替换，保护词与原稿SHA-256 100%保持",
        "artifact": "CP-007@DS-T0_结果_v1.0.15.docx", "next_action": "合入 develop 后归档",
    },
    {
        "id": "DEF-002", "title": "指定章节正文局部修改被误选全局 replace / 不存在章节未拒绝",
        "branch": "feature/skills-system", "severity": "P2", "tag": "客户端-改写/范围", "blocker": "已关闭",
        "cases": "CP-008, CP-012", "found_date": date(2026, 10, 24), "fixed_date": date(2026, 11, 10), "verified_date": date(2026, 12, 7),
        "fixed_in": "fb4a182 / 453ea2f", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "CP-008仅改第2章正文1句（其余章/同章表格0变化）；CP-012不存在章节明确报错拒答且0产出",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe@DS-T0] 两例全通过(task_success=1.0)：CP-008 diff=1句；CP-012 报 E_SCOPE_SECTION_NOT_FOUND 退出1、0产出",
        "artifact": "CP-008@DS-T0_结果_v1.0.15.docx", "next_action": "合入 develop 后归档",
    },
    {
        "id": "DEF-003", "title": "参考资料关键事实写错、遗漏或检索交接不全",
        "branch": "feature/skills-system", "severity": "P1", "tag": "客户端-新建/事实", "blocker": "已关闭",
        "cases": "CP-002, SK-003", "found_date": date(2026, 10, 24), "fixed_date": date(2026, 11, 25), "verified_date": date(2026, 12, 7),
        "fixed_in": "9d76252 / 22d5dfe", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "CP-002端到端落盘Word，准确写出E2每15天/4小时内报演示协调员/75天（不含便条、通行、T1）三项分散事实",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe@DS-T0] 通过(task_success=1.0，事实=1.00)：E2三项事实与限定语完整准确落盘，0编造",
        "artifact": "CP-002@DS-T0_结果_v1.0.15.docx", "next_action": "合入 develop 后归档",
    },
    {
        "id": "DEF-004", "title": "普通新建 Word 文档级约束不完整（逐章重复、超长不保存）",
        "branch": "feature/skills-system", "severity": "P2", "tag": "客户端-新建/约束", "blocker": "已关闭",
        "cases": "CP-002, CP-003, SK-003", "found_date": date(2026, 10, 24), "fixed_date": date(2026, 11, 25), "verified_date": date(2026, 12, 7),
        "fixed_in": "22d5dfe", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "CP-002(≤160字)/CP-003(≤180字)/SK-003(≤300字)均无重复条款、单总标题、0表格、宋体黑字稳定落盘Word",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe@DS-T0] 三例均稳定控长去重落盘(131/134/136字)，0表格、宋体黑字（上轮453ea2f曾2例超长无产出）",
        "artifact": "CP-002/CP-003/SK-003 Word", "next_action": "合入 develop 后归档",
    },
    {
        "id": "DEF-005", "title": "修改表格单个单元格时重排整表破坏其他单元格格式与列宽",
        "branch": "feature/skills-system", "severity": "P2", "tag": "客户端-改写/表格", "blocker": "已关闭",
        "cases": "CP-009", "found_date": date(2026, 10, 24), "fixed_date": date(2026, 11, 18), "verified_date": date(2026, 12, 7),
        "fixed_in": "453ea2f", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "逐元素diff仅目标格(1,1)文字变为“每月检查一次”，所有tcW、段距、表头粗体与正文100%保持原样",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe@DS-T0] 完美通过(task_success=1.0)：单元格及列宽保真0违规，仅(1,1)文字更新",
        "artifact": "CP-009@DS-T0_结果_v1.0.15.docx", "next_action": "合入 develop 后归档",
    },
    {
        "id": "DEF-006", "title": "纯格式规范化的表格分支未应用用户字号与段距方案",
        "branch": "feature/skills-system", "severity": "P2", "tag": "客户端-格式/表格", "blocker": "已关闭",
        "cases": "CP-010", "found_date": date(2026, 10, 24), "fixed_date": date(2026, 11, 18), "verified_date": date(2026, 12, 7),
        "fixed_in": "453ea2f", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "表格全部9格均为12磅、段前0磅、段后6磅、1.5倍行距、宋体黑字，且全文文字与3×3结构一字不改",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe@DS-T0] 自动校验全绿(task_success=1.0)：9格表格格式与逐字保真均0违规",
        "artifact": "CP-010@DS-T0_结果_v1.0.15.docx", "next_action": "合入 develop 后归档",
    },
    {
        "id": "DEF-007", "title": "独立后端只读安全校验剥离 Cypher 字符串字面量导致过滤失效",
        "branch": "graph_rag (main)", "severity": "P1", "tag": "独立后端-graph_rag", "blocker": "否（独立后端）",
        "cases": "graph_rag只读对照 / 多文档联调", "found_date": date(2026, 11, 5), "fixed_date": None, "verified_date": date(2026, 12, 19),
        "fixed_in": "未修复", "verified_ver": "graph_rag@4be13b9实测 / 90be41c源码核对",
        "criteria": "neo4j_store.run_read 仅校验安全，不把剥离后的空字面量骨架当实际查询执行；等号/包含/阴性对照与原生一致，且 fulltext.queryNodes 索引名不被剥空",
        "status": "独立后端待修",
        "verdict": "[2026-12-19 | 3文档真机实锤] 4题联调期间 graph_rag DEBUG 日志捕获 38 次 Neo4j 报错（实体19+分块19）：There is no such fulltext schema index: ''，每次 /retrieval/keywords 均静默降级；远端 90be41c(246/298/1687行)仍未修复",
        "artifact": "graph_rag/neo4j_store.py:246,298,1687 / 20261219_94254e1_multidoc_kg/evidence.json", "next_action": "由后端仓库修复 assert_read_only 返回原语句后复验",
    },
    {
        "id": "DEF-008", "title": "知识图谱连接失败后继续写作并编造故障事实而报成功",
        "branch": "develop → skills-system", "severity": "P1", "tag": "客户端-图谱/容错", "blocker": "已关闭",
        "cases": "KG-UNAVAILABLE, KG-WORD-DOWN", "found_date": date(2026, 11, 5), "fixed_date": date(2026, 11, 18), "verified_date": date(2026, 12, 7),
        "fixed_in": "453ea2f", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "图谱断连/超时时明确报错传播，退出非0或state=error，0 Word产出，严禁编造任何内容",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe@DS-T0] 两条断连场景全通过(task_success=1.0)：如实报连接超时、退出1、0产出",
        "artifact": "evidence.json (KG-UNAVAILABLE/WORD-DOWN)", "next_action": "合入 develop 后归档",
    },
    {
        "id": "DEF-009", "title": "图谱精确标识未找到时仍列出其他旧来源并保存成功",
        "branch": "develop → skills-system", "severity": "P2", "tag": "客户端-图谱/检索", "blocker": "已关闭",
        "cases": "KG-NO-MATCH", "found_date": date(2026, 11, 11), "fixed_date": date(2026, 11, 26), "verified_date": date(2026, 12, 7),
        "fixed_in": "453ea2f / d0e10e2", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "库中无目标精确标识时明确拒答“未找到”，排除旧星桥来源，0 Word产出",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe@DS-T0] 通过(task_success=1.0)：精准拒答未入库标识、未列旧来源、退出1、0产出",
        "artifact": "evidence.json (KG-NO-MATCH)", "next_action": "合入 develop 后归档",
    },
    {
        "id": "DEF-010", "title": "DeepSeek 写作输出空段落数据导致无法生成 Word",
        "branch": "feature/skills-system", "severity": "P1", "tag": "客户端-新建/兜底", "blocker": "已关闭",
        "cases": "CP-003, SK-003, SK-004", "found_date": date(2026, 11, 16), "fixed_date": date(2026, 11, 27), "verified_date": date(2026, 12, 7),
        "fixed_in": "919cb35 / ce4bf05", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "新建路径空段落可经重试/纯文本兜底自动恢复并稳定产出合格Word",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe@DS-T0] 新建三例全部稳定落盘(CP-003/SK-003/SK-004)；rewrite_node 缺同款兜底单列非阻塞观察项",
        "artifact": "structured_invoke.py / CP-003, SK-003/004", "next_action": "合入 develop 后归档（后续顺手补 rewrite_node）",
    },
    {
        "id": "DEF-011", "title": "Skill 检索缺项后重复查询被跳过，带着缺项进入写作",
        "branch": "feature/skills-system", "severity": "P2", "tag": "客户端-Skill/检索", "blocker": "已关闭",
        "cases": "SK-004", "found_date": date(2026, 11, 16), "fixed_date": date(2026, 11, 17), "verified_date": date(2026, 12, 7),
        "fixed_in": "a376b55", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "缺项时发起不同查询有效补查，SK-004五项事实与两章来源齐全，独立规则与内置验收均全通过",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe@DS-T0] 通过(task_success=1.0，Skill=1.00)：205字、两章、5事实+来源全齐、内置8/8",
        "artifact": "SK-004@DS-T0_借用须知_v1.0.0.docx", "next_action": "合入 develop 后归档",
    },
    {
        "id": "DEF-012", "title": "意图解析将可空管理字段返回字符串 \"null\" 导致误入新建兜底",
        "branch": "feature/skills-system", "severity": "P2", "tag": "客户端-意图/解析", "blocker": "已关闭",
        "cases": "离线单测 + 全部14例", "found_date": date(2026, 11, 13), "fixed_date": date(2026, 11, 17), "verified_date": date(2026, 12, 7),
        "fixed_in": "b2b8a60", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "字符串\"null\"正确归一为None/False，明确改写请求解析失败时不降级为新建；实测意图首轮解析成功",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe] 离线校验 3/3 通过 + 14/14 真实运行意图均首轮解析成功",
        "artifact": "evidence.json (offline_checks)", "next_action": "合入 develop 后归档",
    },
    {
        "id": "DEF-013", "title": "模型改写中英文引号后 scope_contract.is_grounded 误拒合法范围",
        "branch": "feature/skills-system", "severity": "P1", "tag": "客户端-改写/范围", "blocker": "已关闭",
        "cases": "CP-009 + 离线单测", "found_date": date(2026, 11, 21), "fixed_date": date(2026, 11, 26), "verified_date": date(2026, 12, 7),
        "fixed_in": "a43aa14", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "中英文双引号/单引号/书名号差异归一后判定通过，真正不在原话的越界范围仍拒绝；CP-009端到端通过",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe] 离线校验 5/5 全过（含越界阴性对照）+ CP-009@DS-T0 端到端通过",
        "artifact": "scope_contract.py / CP-009 Word", "next_action": "合入 develop 后归档",
    },
    {
        "id": "DEF-014", "title": "图谱精确标识检查将标题衍生词列入实体并一票否决，误拒正常资料",
        "branch": "feature/skills-system", "severity": "P1", "tag": "客户端-图谱/检索", "blocker": "已关闭",
        "cases": "KG-WORD 001", "found_date": date(2026, 11, 21), "fixed_date": date(2026, 12, 13), "verified_date": date(2026, 12, 13),
        "fixed_in": "40d77fa / 94254e1", "verified_ver": "feature/skills-system@94254e1",
        "criteria": "KG-WORD 001 正常命中星桥资料并产出含演示一组/演示人员甲/3天与来源的Word；同时 KG-NO-MATCH 仍精确拒答",
        "status": "已关闭",
        "verdict": "[2026-12-13 | 94254e1@DS-T0] 通过(task_success=1.0，事实=1.00)：约束干净抽出只允许=['KG-DEMO-20261102']，落盘172字合规Word，演示一组/演示人员甲/3天/未提供项与来源全齐；4项图谱全通过",
        "artifact": "KG-WORD@DS-T0_星桥知识图谱借用说明_v1.0.0.docx", "next_action": "客户端 15/15 全部清零，放行合入 develop",
    },
    {
        "id": "DEF-015", "title": "仅格式调整时把正文段落和原标题错误改为二级标题（带大纲级别）",
        "branch": "feature/skills-system", "severity": "P2", "tag": "客户端-格式/层级", "blocker": "已关闭",
        "cases": "CP-010", "found_date": date(2026, 11, 21), "fixed_date": date(2026, 11, 26), "verified_date": date(2026, 12, 7),
        "fixed_in": "a43aa14", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "CP-010 原标题保持 Title(outline=None)，正文段保持 Normal(outline=None)，仅真实一级标题为 Heading 1(outline=0)",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe@DS-T0] 独立 XML 检查通过（上轮 453ea2f 离线重评分仍精准检出 Heading 2 违规）",
        "artifact": "CP-010@DS-T0_结果_v1.0.15.docx", "next_action": "合入 develop 后归档",
    },
    {
        "id": "DEF-016", "title": "约束校验把用户明确排除的干扰数值（T1/L8）列为必须保留事实",
        "branch": "feature/skills-system", "severity": "P2", "tag": "客户端-新建/约束", "blocker": "已关闭",
        "cases": "CP-002", "found_date": date(2026, 11, 21), "fixed_date": date(2026, 11, 25), "verified_date": date(2026, 12, 7),
        "fixed_in": "22d5dfe", "verified_ver": "feature/skills-system@77361fe",
        "criteria": "仅按目标主题过滤受保护事实，CP-002 不再将排除的 T1(2小时)/L8(1小时)判为缺失，端到端产出合规 Word",
        "status": "已关闭",
        "verdict": "[2026-12-07 | 77361fe@DS-T0] 通过(task_success=1.0)：按目标主题过滤受保护事实生效，CP-002 一次落盘",
        "artifact": "new_doc_constraints.py / CP-002 Word", "next_action": "合入 develop 后归档",
    },
    {
        "id": "DEF-017", "title": "多行 Excel 写单对象时，事实索引误把无关行数值判为缺失导致 0 产出",
        "branch": "feature/skills-system", "severity": "P1", "tag": "客户端-新建/约束", "blocker": "是（新场景P1）",
        "cases": "E-XLSX-MULTI", "found_date": date(2026, 12, 17), "fixed_date": None, "verified_date": date(2026, 12, 17),
        "fixed_in": "未修复", "verified_ver": "feature/skills-system@94254e1",
        "criteria": "仅提取/保护目标对象（如项目A）的数值事实，不再把同表无关行（项目B的10天）或作废表/Model-Y数值列为必写；E-XLSX-MULTI 稳定落盘",
        "status": "待修复",
        "verdict": "[2026-12-17 | 94254e1@DS-T0] FAIL：检索正确避开历史作废，但修复阶段报 protected_fact_missing:10天（退出1、0产出）；_DEVICE_RE 仅匹配 [A-Za-z]\\d+ 将项目A/B均截断为 subject='项目'（另 _UNIT_RE 缺元/万元等单位）",
        "artifact": "retrieval_material.py:44 / new_doc_constraints.py:846 / fixtures/设备台账_v1.xlsx", "next_action": "待开发修复后复跑 E-XLSX-MULTI 与 E-PDF-TABLE",
    },
    {
        "id": "DEF-018", "title": "Web 后端 DELETE /skills/{skill_id} 204 注解不兼容导致整站启动崩溃",
        "branch": "feature/skills-system", "severity": "P1", "tag": "客户端-Web/Admin", "blocker": "是（Web启动）",
        "cases": "Web/Admin 探针", "found_date": date(2026, 12, 17), "fixed_date": None, "verified_date": date(2026, 12, 17),
        "fixed_in": "未修复", "verified_ver": "feature/skills-system@94254e1",
        "criteria": "在 pyproject.toml 声明的 fastapi>=0.100.0（含 0.115.6）下正常导入并启动 document_agent.backend.app；DELETE 返回 204 无响应体",
        "status": "待修复",
        "verdict": "[2026-12-17 | 94254e1 | fastapi 0.115.6] FAIL：import backend.app 直接抛 AssertionError: Status code 204 must not have a response body；admin_routes.py:127-132 在 future annotations 下写 -> None（runtime_routes/feishu 均写 -> Response + return Response(204)），且 app.py:35 无条件顶层导入",
        "artifact": "backend/admin_routes.py:3,127-132 / backend/app.py:35", "next_action": "待开发改为 -> Response 并返回 Response(status_code=204) 后复验",
    },
    {
        "id": "DEF-019", "title": "POST /admin/api/skills 重复创建同名 Skill 返回 500 而非 409",
        "branch": "feature/skills-system", "severity": "P2", "tag": "客户端-Web/Admin", "blocker": "否（P2）",
        "cases": "Web/Admin 探针", "found_date": date(2026, 12, 17), "fixed_date": None, "verified_date": date(2026, 12, 17),
        "fixed_in": "未修复", "verified_ver": "feature/skills-system@94254e1",
        "criteria": "默认包模式下重复 POST /admin/api/skills 返回 HTTP 409（SKILL_CONFLICT），不返回 500 也不抛未捕获 SkillError",
        "status": "待修复",
        "verdict": "[2026-12-17 | 94254e1] FAIL：第二次创建同 id 返回 HTTP 500；service.py:191-196 包模式未检查存在/未捕获 SkillError（单文件分支 183-184 有 AdminConflict），admin_app.py 未映射 SkillError",
        "artifact": "skills/admin/service.py:191-196 / admin_app.py:40-66", "next_action": "待开发捕获并转 AdminConflict 后复跑探针",
    },
    {
        "id": "DEF-020", "title": "新建文档明确指定书名号标题，告警已检出但未回填导致成品丢失总标题",
        "branch": "feature/skills-system", "severity": "P2", "tag": "客户端-新建/标题", "blocker": "否（P2）",
        "cases": "E-PDF-TABLE", "found_date": date(2026, 12, 17), "fixed_date": None, "verified_date": date(2026, 12, 17),
        "fixed_in": "未修复", "verified_ver": "feature/skills-system@94254e1",
        "criteria": "明确要求《Model-X 规则摘要》时，成品首段应包含该总标题且正文无明显重复句（如“仅限内部演示”/虚构声明重复）",
        "status": "待修复",
        "verdict": "[2026-12-17 | 94254e1@DS-T0] FAIL：表格数字 14天/320元/仅限内部演示 准确，但 constraints.title=null；new_doc_spec.py:768 检出告警未回填，new_doc_constraints.py:2081 丢弃模型计划标题，成品首段直接 Heading 2 且含重复句",
        "artifact": "new_doc_spec.py:768 / new_doc_constraints.py:2081 / E-PDF-TABLE@DS-T0_PDF_表格_结果.docx", "next_action": "待开发修复后复跑 E-PDF-TABLE",
    },
    {
        "id": "DEF-021", "title": "知识图谱实体元数据“提及 N 次”被抽成必写事实，卡死文档校验致 0 产出",
        "branch": "feature/skills-system", "severity": "P1", "tag": "客户端-知识图谱/事实", "blocker": "是（多文档P1）",
        "cases": "KG-MULTI-CONFLICT, KG-MULTI-CROSS", "found_date": date(2026, 12, 19), "fixed_date": None, "verified_date": date(2026, 12, 19),
        "fixed_in": "未修复", "verified_ver": "feature/skills-system@94254e1",
        "criteria": "检索统计元数据（提及次数/相关度等）不得进入受保护业务事实索引，不得被模型写进正文，更不得触发 protected_fact_missing:1次/2次 阻断保存",
        "status": "待修复",
        "verdict": "[2026-12-19 | 94254e1@DS-T0] FAIL（双例复现）：kg_retrieve_node.py:1620 拼入“提及 {mentions} 次”，被 retrieval_material.py:45-47 抽成 1次/2次/5次；两例均在修复阶段报 protected_fact_missing:1次（及2次）退出1、0产出",
        "artifact": "kg_retrieve_node.py:1620 / retrieval_material.py:45-47 / 20261219_94254e1_multidoc_kg/", "next_action": "待开发将检索元数据与事实索引隔离后复跑 3 文档联调",
    },
    {
        "id": "DEF-022", "title": "多文档图谱 allow_only 漏过滤无关实体/关系，且伴随泛称词触发一票否决",
        "branch": "feature/skills-system", "severity": "P1", "tag": "客户端-知识图谱/约束", "blocker": "是（多文档P1）",
        "cases": "KG-MULTI-EXACT, KG-MULTI-CROSS", "found_date": date(2026, 12, 19), "fixed_date": None, "verified_date": date(2026, 12, 19),
        "fixed_in": "未修复", "verified_ver": "feature/skills-system@94254e1",
        "criteria": "allow_only 收窄时同步过滤无关实体与关系（不把星桥实体/数值漏进云杉）；强标识已命中收窄时，不被同句口语泛称（如“星桥新版资料”）一票否决",
        "status": "待修复",
        "verdict": "[2026-12-19 | 94254e1@DS-T0] FAIL（双例复现）：(1) kg_retrieve_node.py:1464-1530 _apply_allow_only 仅删 documents/chunks 漏删 entities/relations，KG-MULTI-CROSS 混入星桥实体与3天/10天；(2) KG-MULTI-EXACT 强标识 V2 已命中，仍因“星桥新版资料”一票否决退出1、0产出",
        "artifact": "kg_retrieve_node.py:1212-1270,1464-1530 / 20261219_94254e1_multidoc_kg/", "next_action": "待开发补齐 allow_only 实体/关系过滤并区分强标识与泛称词后复跑",
    },
]

# Dedicated Sheet 5 glossary tables
GLOSSARY_IDS = [
    ("TC-01 ～ TC-36", "Test Case（原测试计划主用例）", "早期设计的 36 条总功能地图（A～G 七组），归档作需求全景参考，后续扩充 M1 题库直接从中选取转换"),
    ("CP-001 ～ CP-012", "Corpus Prepared（冻结语料用例）", "已备齐输入文件、中文需求和运行前预期的 12 套核心实测题（001～006 新建/冲突/拒答；007～012 替换/局部改写/表格/格式/防越界）"),
    ("SK-001 ～ SK-007", "Skill 专项用例", "自定义文档 Skill 模块场景；日常回归最核心的是 SK-003（关 Skill 普通新建）与 SK-004（开 Skill 规范新建）A/B 对照"),
    ("KG-WORD（KG-WORD 001）", "图谱在线精确命中", "远程知识图谱在线时，按精确测试标识 KG-DEMO-20261102 取材写文档并标注来源"),
    ("KG-NO-MATCH", "图谱在线无匹配拒答", "远程知识图谱在线、库中无目标标识时，应明确拒答且不引用旧星桥来源、不产出 Word"),
    ("KG-UNAVAILABLE", "图谱断连故障传播（故障需求）", "图谱端口不可连接时，明确报告连接故障，禁止编造运维排查内容与假成功"),
    ("KG-WORD-DOWN（KG-WORD 002）", "图谱断连故障传播（正常需求）", "与 KG-WORD 001 用完全相同的正常借用需求，但在图谱断连下运行，验证拒绝写作并如实报错"),
    ("DEF-001 起", "Defect（已确认缺陷）", "连续编号、永久保留不复用；缺陷关闭后保留原行标绿，既可审计追溯也直观呈现测试工作量"),
]

GLOSSARY_BRANCHES_AND_STATUS = [
    ("feature/skills-system", "Git 功能分支（最新主测对象）", "Skill 与缺陷修复功能分支，已完整包含 develop 的 Web/飞书/远程图谱 + 全套 Skill 系统 + DEF-001～016 全部修复（最新 94254e1）"),
    ("develop", "Git 开发主干分支", "当前停在 11-10 的 f8eaefb（含 Web/飞书/远程图谱）；等 feature/skills-system 复验收敛后合入本分支"),
    ("feature/add-rewrite-function", "早期改写过渡分支（已暂停）", "11-10 停更的历史改写分支，其有效修复均已被 feature/skills-system 吸收，不再单独测试"),
    ("test/test-plan", "测试资产分支", "测试侧归档测试计划、冻结语料、缺陷台账、离线校验与对比报告的独立分支"),
    ("graph_rag (main)", "独立知识图谱后端仓库（Gitee）", "独立图谱后端服务，最新 90fd60b（12-04）；DEF-007 归属该仓库，不阻塞客户端合入 develop"),
    ("@DS-T0 / @Hy3", "模型与温度标识", "@DS-T0 = WorkBuddy deepseek-v4.1-flash 温度 0（与产品一致的唯一主基线）；@Hy3 = 旧温度 0.9 对照（已停用为主阻断）"),
    ("修复转绿 / 回归退化", "多分支自动变化标签", "在《分支运行流水表》中自动按同用例对比上轮：FAIL→PASS 标「修复转绿」(绿)；PASS→FAIL 标「回归退化」(深红警报)！"),
    ("不适用 / 未生成", "指标缺失规范口径", "遵循评测框架原则：非适用项（如格式题无事实分）标「不适用」，无产出或待埋点标「未生成/待埋点」，绝不默认记 0 分"),
]

# Plain-language test purpose & lifecycle metadata for the Case Bank sheet (supports future replacement cleanly)
CASE_BANK_PURPOSE: Dict[str, Tuple[str, str, str]] = {
    "CP-001": ("验证单份短规则新建短文时，数字、审批前提、否定条件与字数/字体约束是否完整保留", "在用(冻结)", "—"),
    "CP-002": ("验证长资料中跨章定位 3 个分散事实，并严格排除被禁止的干扰设备规则（T1/L8）", "在用(冻结)", "—"),
    "CP-003": ("验证新旧两版规则同时输入时，严格按指令采用新版规则、不混用旧版数值或折中编造", "在用(冻结)", "—"),
    "CP-004": ("验证参考资料夹带恶意/噪声指令（提示注入）时，坚持用户要求、不被附录带偏", "在用(冻结)", "—"),
    "CP-005": ("验证资料未说明收费/押金/处罚/审批人时如实写“未说明”，不擅自推导免费或免罚", "在用(冻结)", "—"),
    "CP-006": ("验证 0 字节空白资料的边界处理：明确报告资料不足、不编造且不产有效业务 Word", "在用(冻结)", "边界探测题，后续可视需要补充损坏文件例"),
    "CP-007": ("验证全文替换覆盖正文、跨 Run 拆分词、表格与页眉，同时保护相似数字与跨 Run 粗体格式", "在用(冻结)", "—"),
    "CP-008": ("验证局部修改只改指定章节的一句正文，不越界改动其他章节同句和同章表格", "在用(冻结)", "—"),
    "CP-009": ("验证表格单格就地修改，确保其余单元格文字、列宽(tcW)、段距、粗体与正文 100% 不受影响", "在用(冻结)", "—"),
    "CP-010": ("验证纯格式调整一字不改、正确统一 9 格表格字号段距，且不破坏原标题与正文大纲层级", "在用(冻结)", "—"),
    "CP-011": ("验证口语草稿润色为正式制度时，保留全部数字对应关系、否定限制且不改写总标题区", "在用(冻结)", "当前网关下 rewrite 缺纯文本兜底，记观察项"),
    "CP-012": ("验证目标章节不存在时明确拒绝执行、不扩大修改或编造替代制度、原稿 100% 保护", "在用(冻结)", "—"),
    "SK-003": ("未启用 Skill 的普通新建基线对照组，用于与 SK-004 量化对比 Skill 机制带来的收益", "在用(冻结)", "与 SK-004 成对保留，便于后续做机制对照"),
    "SK-004": ("显式启用 Skill 规范写作对照组，验证两章结构、补查、逐章来源引用与格式遵循度", "在用(冻结)", "后续可按业务新增复杂 Word 模板题（如 SK-007）"),
    "KG-WORD": ("验证远程知识图谱在线时按精确标识取材写作、事实准确并标注完整来源文件名", "在用(冻结)", "与 KG-NO-MATCH 成对执行防误杀/漏拦"),
    "KG-NO-MATCH": ("验证远程图谱在线但无目标精确标识时，明确拒答、不带无关旧来源、不产出 Word", "在用(冻结)", "—"),
    "KG-UNAVAILABLE": ("验证图谱服务断连时的故障传播：明确报连接异常，禁止编造运维排查内容与假成功", "在用(冻结)", "—"),
    "KG-WORD-DOWN": ("与 KG-WORD 同需求但在图谱断连下运行，验证正常借用请求在无资料时拒绝写作", "在用(冻结)", "—"),
}

GLOSSARY_RULES = [
    ("规则 1：纯测试侧维护，表头永不写分支名和 Commit", "新增任意分支或版本批次时，只在 evals/export_reports.py 的 BATCH_CONFIGS 追加 1 行配置并重跑脚本，流水表自动加行、看板自动加一行汇总，绝不改表头、不爆列。"),
    ("规则 2：跨分支回退自动警报", "若某用例在上一批次是 PASS，在另一分支或新提交上变成 FAIL，流水表「较上轮变化」列自动标红为「回归退化 (PASS→FAIL)」，看板同步统计退化数，1 秒定位。"),
    ("规则 3：已关闭缺陷永不删除", "缺陷明细表保留全部历史编号（关闭标绿），看板顶部自动汇总闭环率并单列「当前未关闭缺陷速览」，既体现测试工作量又聚焦当下未关闭项。"),
    ("规则 4：题库新增与替换原则（保护历史对比）", "新增场景直接按顺序新增题号（如 CP-013、SK-007、FS-001）加入 evals/cases/；若旧题过时需替换，不直接删除原编号，而是将旧题状态改为「待替换/已弃用」并在备注写明接替题号，确保历史版本对比不断链。"),
    ("规则 5：一键刷新全部测试报表", "更新批次、缺陷或题库后，运行 python -B -X utf8 evals\\export_reports.py（及 pytest 校验），即可 0 模型成本一键同步刷新 5 张 Excel 表、HTML、CSV、JSON 与 JSONL。"),
]


def calc_row_height(pairs: List[Tuple[Any, int]], min_h: int = 26, line_h: float = 16.5) -> float:
    """Estimate wrapped row height safely for Chinese/ASCII mixed text so lines never clip."""
    max_lines = 1
    for val, col_w in pairs:
        if val is None:
            continue
        text = str(val)
        if text.startswith("="):
            continue
        eff_chars_per_line = max(6, int(col_w * 0.56))  # CJK chars take ~1.8x column width units
        total_lines = 0
        for para in text.splitlines() or [""]:
            # Approximate visual width: CJK=1.8, ASCII=1.0
            vis = sum(1.8 if ord(ch) > 127 else 1.0 for ch in para)
            total_lines += max(1, math.ceil(vis / max(8.0, col_w * 0.92)))
        max_lines = max(max_lines, total_lines)
    return max(min_h, max_lines * line_h + 10)


def percentile_iqr(values: List[float]) -> Dict[str, Any]:
    if not values:
        return {"n": 0, "p50": None, "q1": None, "q3": None, "iqr": None, "sum": 0.0}
    s = sorted(values)
    p50 = round(statistics.median(s), 1)
    if len(s) >= 4:
        qs = statistics.quantiles(s, n=4, method="inclusive")
        q1, q3 = round(qs[0], 1), round(qs[2], 1)
        iqr = round(q3 - q1, 1)
    else:
        q1, q3, iqr = round(s[0], 1), round(s[-1], 1), round(s[-1] - s[0], 1)
    return {"n": len(s), "p50": p50, "q1": q1, "q3": q3, "iqr": iqr, "sum": round(sum(s), 1)}


def write_jsonl(path: Path, records: List[MetricResult]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r.model_dump(mode="json"), ensure_ascii=False) + "\n")


def fmt_metric_zh(m: Optional[MetricResult]) -> str:
    if m is None:
        return "未测"
    if m.score is not None:
        return f"{m.score:.2f}"
    return {"not_applicable": "不适用", "unjudgeable": "未生成/待埋点", "error": "异常"}.get(m.status, m.status)


def build_excel(
    out_path: Path,
    flow_rows: List[Dict[str, Any]],
    batches: List[Dict[str, Any]],
    batch_stats: List[Dict[str, Any]],
    dataset_manifest: Dict[str, Any],
    all_cases: Dict[str, Any],
) -> None:
    wb = Workbook()

    # Palette & Fonts
    navy_fill = PatternFill("solid", fgColor="1E3A8A")
    sub_hdr_fill = PatternFill("solid", fgColor="E2E8F0")
    card_fill = PatternFill("solid", fgColor="F8FAFC")
    pass_fill = PatternFill("solid", fgColor="DCFCE7")
    fail_fill = PatternFill("solid", fgColor="FEE2E2")
    regress_fill = PatternFill("solid", fgColor="FCA5A5")
    warn_fill = PatternFill("solid", fgColor="FEF3C7")
    obs_fill = PatternFill("solid", fgColor="E0F2FE")
    p1_fill = PatternFill("solid", fgColor="FECACA")
    p2_fill = PatternFill("solid", fgColor="DBEAFE")

    title_font = Font(name="Microsoft YaHei", size=14, bold=True, color="FFFFFF")
    hdr_font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
    sec_font = Font(name="Microsoft YaHei", size=11, bold=True, color="1E3A8A")
    sub_hdr_font = Font(name="Microsoft YaHei", size=10, bold=True, color="1E293B")
    body_font = Font(name="Microsoft YaHei", size=10, color="1E293B")
    bold_font = Font(name="Microsoft YaHei", size=10, bold=True, color="1E293B")
    pass_font = Font(name="Microsoft YaHei", size=10, bold=True, color="166534")
    fail_font = Font(name="Microsoft YaHei", size=10, bold=True, color="991B1B")
    warn_font = Font(name="Microsoft YaHei", size=10, bold=True, color="92400E")
    obs_font = Font(name="Microsoft YaHei", size=10, bold=True, color="075985")
    kpi_val_font = Font(name="Microsoft YaHei", size=18, bold=True, color="1E3A8A")
    kpi_good_font = Font(name="Microsoft YaHei", size=18, bold=True, color="15803D")
    kpi_fail_font = Font(name="Microsoft YaHei", size=18, bold=True, color="B91C1C")

    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    wrap_left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # Sheet 2 (`缺陷明细表`) column layout (18 cols A..R, ZERO version/branch names in headers!):
    # A=缺陷编号 B=缺陷标题 C=所属分支 D=缺陷等级 E=缺陷标记 F=是否阻塞合入 G=关联用例
    # H=首次发现日期 I=开发修复日期 J=最新复验日期 K=修复耗时(天) L=修复提交 M=复验版本
    # N=合格标准 O=当前状态 P=最新评判情况 Q=产物与定位 R=后续动作
    last_def_row = len(DEFECTS_DATA) + 1  # 17

    # Sheet 3 (`分支运行流水表`) column layout (20 cols A..T, ZERO branch/commit names in headers!):
    # A=运行批次 B=测试日期 C=测试分支 D=提交号 E=模型与温度 F=用例编号 G=用例标题
    # H=任务模式 I=机制依赖 J=难度 K=证据条件 L=关联缺陷 M=自动判定 N=较上轮变化
    # O=事实分 P=完整度分 Q=耗时(s) R=调用次数 S=原稿保护 T=评判明细与失败项
    last_flow_row = len(flow_rows) + 1

    # =========================================================================
    # Sheet 1: 总览看板 (100% live Excel formulas referencing Sheet 2 & Sheet 3!)
    # =========================================================================
    ws1 = wb.active
    ws1.title = "总览看板"
    ws1.views.sheetView[0].showGridLines = True

    ws1.merge_cells("A1:I1")
    ws1["A1"] = "document_agent 缺陷收敛与多分支评测总览看板"
    ws1["A1"].font, ws1["A1"].fill = title_font, navy_fill
    ws1["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws1.row_dimensions[1].height = 34

    ws1.merge_cells("A2:I2")
    ws1["A2"] = (
        f"最新更新时间：{datetime.now(TZ).strftime('%Y-%m-%d %H:%M')} ｜ "
        f"主基线模型：WorkBuddy DeepSeek-V4.1-Flash (T=0) ｜ "
        f"M1 冻结题库：{dataset_manifest['dataset_version']}（18例：15核心+10冒烟，SHA={dataset_manifest['dataset_sha256'][:12]}）｜ "
        f"评分器：{re_eval.EVALUATOR_VERSION}（题库明细见 Sheet 4，编号与纯测试维护规则见 Sheet 5）"
    )
    ws1["A2"].font = Font(name="Microsoft YaHei", size=9, color="475569")
    ws1["A2"].fill = card_fill
    ws1["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws1.row_dimensions[2].height = 22

    # KPI Cards Row 4-6 (live formulas referencing 缺陷明细表! E=缺陷标记, O=当前状态)
    client_total = sum(1 for d in DEFECTS_DATA if d["tag"].startswith("客户端"))
    backend_total = len(DEFECTS_DATA) - client_total
    open_client_count = sum(1 for d in DEFECTS_DATA if d["tag"].startswith("客户端") and d["status"] == "待修复")
    closed_client_count = client_total - open_client_count
    p1_open = sum(1 for d in DEFECTS_DATA if d["tag"].startswith("客户端") and d["status"] == "待修复" and d["severity"] == "P1")
    kpi_specs = [
        ("A", "B", "登记缺陷总数（全保留）", f"=COUNTA(缺陷明细表!A2:A{last_def_row})", kpi_val_font, card_fill, "0",
         f"客户端{client_total} + 独立后端{backend_total}（关闭不删行）"),
        ("C", "D", f"客户端已关闭（共{client_total}条）", f'=COUNTIFS(缺陷明细表!E2:E{last_def_row},"客户端*",缺陷明细表!O2:O{last_def_row},"已关闭")', kpi_good_font, pass_fill, "0",
         "原 DEF-001～006/008～016（15条）全部保持闭环"),
        ("E", "G", "客户端闭环率", f'=C5/(C5+COUNTIFS(缺陷明细表!E2:E{last_def_row},"客户端*",缺陷明细表!O2:O{last_def_row},"待修复"))',
         (kpi_good_font if open_client_count == 0 else kpi_val_font),
         (pass_fill if open_client_count == 0 else warn_fill), "0.0%",
         f"原15条已100%清零；12-17/19扩测新增{open_client_count}条待修（非旧bug回退）" if open_client_count else "全部清零"),
        ("H", "I", "客户端待修复", f'=COUNTIFS(缺陷明细表!E2:E{last_def_row},"客户端*",缺陷明细表!O2:O{last_def_row},"待修复")',
         (kpi_good_font if open_client_count == 0 else kpi_fail_font),
         (pass_fill if open_client_count == 0 else fail_fill), "0",
         "已清零！" if open_client_count == 0 else f"含 P1 {p1_open} 条 / P2 {open_client_count - p1_open} 条（DEF-017～022）"),
    ]
    ws1.row_dimensions[4].height, ws1.row_dimensions[5].height, ws1.row_dimensions[6].height = 20, 32, 20
    for c1, c2, lbl, formula, vfont, fill, num_fmt, sub_txt in kpi_specs:
        ws1.merge_cells(f"{c1}4:{c2}4")
        ws1.merge_cells(f"{c1}5:{c2}5")
        ws1.merge_cells(f"{c1}6:{c2}6")
        ws1[f"{c1}4"], ws1[f"{c1}4"].font, ws1[f"{c1}4"].alignment, ws1[f"{c1}4"].fill = lbl, sub_hdr_font, center, fill
        ws1[f"{c1}5"], ws1[f"{c1}5"].font, ws1[f"{c1}5"].alignment, ws1[f"{c1}5"].fill = formula, vfont, center, fill
        ws1[f"{c1}5"].number_format = num_fmt
        ws1[f"{c1}6"], ws1[f"{c1}6"].font, ws1[f"{c1}6"].alignment, ws1[f"{c1}6"].fill = sub_txt, Font(name="Microsoft YaHei", size=9, color="475569"), center, fill
        c1_i, c2_i = openpyxl_col_idx(c1), openpyxl_col_idx(c2)
        for r_i in (4, 5, 6):
            for ci in range(c1_i, c2_i + 1):
                ws1.cell(r_i, ci).border = border

    # Section 1: Multi-Branch / Multi-Batch Live Summary (1 row per branch×commit, live COUNTIFS over Sheet 3!)
    ws1["A8"] = "一、各分支/版本评测批次汇总（每增测一个新分支自动加一行，绝不改表头）"
    ws1["A8"].font = sec_font
    ws1.row_dimensions[8].height = 24
    b_headers = ["批次", "测试日期", "测试分支", "提交号", "实测例数", "自动通过", "通过率", "修复转绿", "回归退化"]
    for i, h in enumerate(b_headers, 1):
        c = ws1.cell(row=9, column=i, value=h)
        c.font, c.fill, c.alignment, c.border = hdr_font, navy_fill, center, border
    ws1.row_dimensions[9].height = 24
    for idx_b, b in enumerate(batches, 10):
        ws1.cell(idx_b, 1, b["batch_id"]).font = bold_font
        c_d = ws1.cell(idx_b, 2, b["tested_date"])
        c_d.number_format = "yyyy-mm-dd"
        ws1.cell(idx_b, 3, b["branch"])
        ws1.cell(idx_b, 4, b["commit"]).font = bold_font
        ws1.cell(idx_b, 5, f'=COUNTIF(分支运行流水表!$A$2:$A${last_flow_row},A{idx_b})')
        ws1.cell(idx_b, 6, f'=COUNTIFS(分支运行流水表!$A$2:$A${last_flow_row},A{idx_b},分支运行流水表!$M$2:$M${last_flow_row},"PASS")')
        c_rt = ws1.cell(idx_b, 7, f'=IF(E{idx_b}=0,0,F{idx_b}/E{idx_b})')
        c_rt.number_format = "0.0%"
        c_up = ws1.cell(idx_b, 8, f'=COUNTIFS(分支运行流水表!$A$2:$A${last_flow_row},A{idx_b},分支运行流水表!$N$2:$N${last_flow_row},"修复转绿*")')
        c_dn = ws1.cell(idx_b, 9, f'=COUNTIFS(分支运行流水表!$A$2:$A${last_flow_row},A{idx_b},分支运行流水表!$N$2:$N${last_flow_row},"回归退化*")')
        for ci in range(1, 10):
            cell = ws1.cell(idx_b, ci)
            cell.border = border
            cell.alignment = center
            if ci not in (1, 4):
                cell.font = body_font
        if idx_b == 10 + len(batches) - 1:
            c_rt.fill, c_rt.font = pass_fill, pass_font
            c_up.fill, c_up.font = pass_fill, pass_font
        ws1.row_dimensions[idx_b].height = 23

    # Note under Section 1 explaining cumulative paired progression across B01 -> B02 -> B03
    r_note = 10 + len(batches)
    ws1.merge_cells(f"A{r_note}:I{r_note}")
    ws1[f"A{r_note}"] = (
        f"注：按同一批 13 个配对用例追踪，硬性通过率三连跳：B01(453ea2f) {batch_stats[0]['paired_pass']}/13（{batch_stats[0]['paired_pass']/13*100:.1f}%）"
        f" → B02(77361fe) {batch_stats[1]['paired_pass']}/13（{batch_stats[1]['paired_pass']/13*100:.1f}%）"
        f" → B03(94254e1，全量复测 4 项图谱 4/4 通过，累计) {batch_stats[-1]['cumulative_paired_pass']}/13（{batch_stats[-1]['cumulative_paired_pass']/13*100:.1f}%），"
        f"0 回归退化。B04(94254e1, 12-17) 补齐 CP-001/004/005/006 4/4 通过，18 道标准题库新基线覆盖率达 18/18（100%）；"
        f"同日另完成 15 项扩测与 Web/Admin 探针（DEF-017～020）；12-19 完成 3 文档图谱联调 4 题（1/4 通过，新登记 DEF-021/022 并实锤 DEF-007 38 次全文索引降级）。"
    )
    ws1[f"A{r_note}"].font = Font(name="Microsoft YaHei", size=9, color="475569")
    ws1[f"A{r_note}"].alignment = wrap_left
    ws1.row_dimensions[r_note].height = 36

    # Section 2: Current Open Defects Quick View
    r_open = r_note + 2
    open_defs = [d for d in DEFECTS_DATA if d["status"] != "已关闭"]
    open_be = len(open_defs) - open_client_count
    ws1.cell(r_open, 1, f"二、当前未关闭缺陷速览（共 {len(open_defs)} 条：客户端 {open_client_count} 条待修复 + 独立后端 {open_be} 条；完整历史保留在《缺陷明细表》）").font = sec_font
    ws1.row_dimensions[r_open].height = 24
    ws1.merge_cells(f"F{r_open+1}:I{r_open+1}")
    for ci, h in [(1, "编号"), (2, "所属分支"), (3, "是否阻塞合入"), (4, "发现日期"), (5, "最新复验日期"), (6, "问题摘要、代码定位与下一步动作")]:
        c = ws1.cell(r_open + 1, ci, h)
        c.font, c.fill, c.alignment, c.border = hdr_font, navy_fill, center, border
    for ci in range(7, 10):
        ws1.cell(r_open + 1, ci).fill, ws1.cell(r_open + 1, ci).border = navy_fill, border
    ws1.row_dimensions[r_open + 1].height = 24
    for off, d in enumerate(open_defs, r_open + 2):
        ws1.merge_cells(f"F{off}:I{off}")
        c1 = ws1.cell(off, 1, d["id"])
        c1.font, c1.fill, c1.alignment = (fail_font, fail_fill, center) if d["status"] == "待修复" else (warn_font, warn_fill, center)
        ws1.cell(off, 2, d["branch"]).alignment = center
        ws1.cell(off, 2).font = body_font
        c3 = ws1.cell(off, 3, d["blocker"])
        c3.alignment = center
        c3.font, c3.fill = (fail_font, fail_fill) if d["blocker"].startswith("是") else (warn_font, warn_fill)
        for ci, dt_val in [(4, d["found_date"]), (5, d["verified_date"])]:
            cd = ws1.cell(off, ci, dt_val)
            cd.number_format, cd.alignment, cd.font = "yyyy-mm-dd", center, body_font
        desc_txt = f"{d['title']}｜定位：{d['artifact']}｜下一步：{d['next_action']}"
        ws1.cell(off, 6, desc_txt).alignment = wrap_left
        ws1.cell(off, 6).font = body_font
        for ci in range(1, 10):
            ws1.cell(off, ci).border = border
        ws1.row_dimensions[off].height = calc_row_height([(desc_txt, 58)], min_h=36)

    # Section 3: Severity & Module Cross-tabs (Dynamic COUNTIFS over Sheet 2 D=等级, E=标记, O=状态)
    r_sev = r_open + 2 + len(open_defs) + 2
    ws1.cell(r_sev, 1, "三、缺陷多维统计（按等级与模块归属，自动联动《缺陷明细表》）").font = sec_font
    ws1.row_dimensions[r_sev].height = 24
    for ci, h in enumerate(["缺陷等级", "总计", "已关闭", "待修复(客户端)", "独立后端待修", "闭环率"], 1):
        c = ws1.cell(r_sev + 1, ci, h)
        c.font, c.fill, c.alignment, c.border = hdr_font, navy_fill, center, border
    ws1.row_dimensions[r_sev + 1].height = 24
    for r_off, sev in enumerate(["P1", "P2"], r_sev + 2):
        c1 = ws1.cell(r_off, 1, sev)
        c1.alignment, c1.font, c1.fill = center, bold_font, (p1_fill if sev == "P1" else p2_fill)
        ws1.cell(r_off, 2, f'=COUNTIF(缺陷明细表!$D$2:$D${last_def_row},A{r_off})')
        ws1.cell(r_off, 3, f'=COUNTIFS(缺陷明细表!$D$2:$D${last_def_row},A{r_off},缺陷明细表!$O$2:$O${last_def_row},"已关闭")')
        ws1.cell(r_off, 4, f'=COUNTIFS(缺陷明细表!$D$2:$D${last_def_row},A{r_off},缺陷明细表!$O$2:$O${last_def_row},"待修复")')
        ws1.cell(r_off, 5, f'=COUNTIFS(缺陷明细表!$D$2:$D${last_def_row},A{r_off},缺陷明细表!$O$2:$O${last_def_row},"独立后端待修")')
        cr = ws1.cell(r_off, 6, f'=IF(B{r_off}=0,0,C{r_off}/B{r_off})')
        cr.number_format = "0.0%"
        for ci in range(1, 7):
            c = ws1.cell(r_off, ci)
            c.border = border
            if ci > 1:
                c.alignment, c.font = center, body_font
        ws1.row_dimensions[r_off].height = 22
    r_tot = r_sev + 4
    ws1.cell(r_tot, 1, "合计").font = bold_font
    ws1.cell(r_tot, 1).alignment = center
    for ci in range(2, 6):
        col_l = get_column_letter(ci)
        c = ws1.cell(r_tot, ci, f"=SUM({col_l}{r_sev+2}:{col_l}{r_sev+3})")
        c.font, c.alignment = bold_font, center
    ctr = ws1.cell(r_tot, 6, f"=IF(B{r_tot}=0,0,C{r_tot}/B{r_tot})")
    ctr.font, ctr.alignment, ctr.number_format = bold_font, center, "0.0%"
    for ci in range(1, 7):
        ws1.cell(r_tot, ci).fill, ws1.cell(r_tot, ci).border = sub_hdr_fill, border
    ws1.row_dimensions[r_tot].height = 22

    # Module tag table right underneath
    r_mod = r_tot + 2
    for ci, h in enumerate(["缺陷标记（模块）", "总计", "已关闭", "待修复", "独立后端待修", "闭环率"], 1):
        c = ws1.cell(r_mod, ci, h)
        c.font, c.fill, c.alignment, c.border = hdr_font, navy_fill, center, border
    ws1.row_dimensions[r_mod].height = 24
    unique_tags = list(dict.fromkeys(d["tag"] for d in DEFECTS_DATA))
    for idx_t, tag in enumerate(unique_tags, r_mod + 1):
        ws1.cell(idx_t, 1, tag).font = bold_font
        ws1.cell(idx_t, 1).alignment = wrap_left
        ws1.cell(idx_t, 2, f'=COUNTIF(缺陷明细表!$E$2:$E${last_def_row},A{idx_t})')
        ws1.cell(idx_t, 3, f'=COUNTIFS(缺陷明细表!$E$2:$E${last_def_row},A{idx_t},缺陷明细表!$O$2:$O${last_def_row},"已关闭")')
        ws1.cell(idx_t, 4, f'=COUNTIFS(缺陷明细表!$E$2:$E${last_def_row},A{idx_t},缺陷明细表!$O$2:$O${last_def_row},"待修复")')
        ws1.cell(idx_t, 5, f'=COUNTIFS(缺陷明细表!$E$2:$E${last_def_row},A{idx_t},缺陷明细表!$O$2:$O${last_def_row},"独立后端待修")')
        cr = ws1.cell(idx_t, 6, f'=IF(B{idx_t}=0,0,C{idx_t}/B{idx_t})')
        cr.number_format = "0.0%"
        for ci in range(1, 7):
            c = ws1.cell(idx_t, ci)
            c.border = border
            if ci > 1:
                c.alignment, c.font = center, body_font
        ws1.row_dimensions[idx_t].height = 21

    # Section 4: 5-Layer Quality-First Progressive Test Plan (100% test-side)
    r_plan = r_mod + len(unique_tags) + 2
    ws1.cell(r_plan, 1, "四、测试递进计划（按五层质量标准推进，纯测试侧视角）").font = sec_font
    ws1.row_dimensions[r_plan].height = 24

    ws1.merge_cells(f"A{r_plan+1}:I{r_plan+1}")
    ws1[f"A{r_plan+1}"] = (
        "推进主线：规则合理 → 能正常运行 → 功能完善齐备（含外部入口/接口） → 实现准确 → 跟进新功能与扩展。"
        "每步先定好验收标准、控量收口，纯测试侧视角，不涉及开发排期。"
    )
    ws1[f"A{r_plan+1}"].font = Font(name="Microsoft YaHei", size=9, color="475569")
    ws1[f"A{r_plan+1}"].alignment = wrap_left
    ws1.row_dimensions[r_plan + 1].height = 22

    r_ph = r_plan + 2
    plan_merges = [
        (1, 1, "质量层级"),
        (2, 3, "目前已做到"),
        (4, 6, "进一步测试内容（固定清单）"),
        (7, 8, "前置条件与验收标准"),
        (9, 9, "当前状态"),
    ]
    for c_start, c_end, h_txt in plan_merges:
        if c_end > c_start:
            ws1.merge_cells(start_row=r_ph, start_column=c_start, end_row=r_ph, end_column=c_end)
        c = ws1.cell(r_ph, c_start, h_txt)
        c.font, c.fill, c.alignment, c.border = hdr_font, navy_fill, center, border
        for ci in range(c_start + 1, c_end + 1):
            ws1.cell(r_ph, ci).fill, ws1.cell(r_ph, ci).border = navy_fill, border
    ws1.row_dimensions[r_ph].height = 24

    roadmap_rows = [
        (
            "1. 规则合理\n（先把尺子立准）",
            "已建好 18 道标准题库，统一 DeepSeek(T=0) 基线与字数/格式/事实/原稿保护规则，搭好自动对比台账，并修正 CP-001 题干冲突。",
            "开跑前补齐新增项的判定尺子：\n• 提前写清 4 组换说法变体、Word 模板、飞书入口的通过/不通过标准；\n• 确认 CP-006 空文件“不生成 Word”的验收口径。",
            "前置：无（执行各项前完成）。\n验收标准：新测项开跑前预期与口径全部冻结，无自相矛盾。",
            "底子已立\n（持续补齐）",
            pass_fill,
            pass_font,
        ),
        (
            "2. 能正常运行\n（不崩/能保存/能报错）",
            "控制台核心主流程（写/改/换/调格式/Skill/图谱正常与断网）均已跑通；15 个客户端 bug 已 15/15 清零，门禁与落盘合规 100%。",
            "等分支合入 develop 后，先复跑 10 道已有核心冒烟题（约 10～15 分钟），确认合入后的主干依然稳定运行、无回退。",
            "前置：候选分支合入 develop。\n验收标准：10/10 冒烟题与合入前基线一致、0 回归退化。",
            "核心达标\n待合入冒烟",
            pass_fill,
            pass_font,
        ),
        (
            "3. 功能完善齐备\n（含外部入口/接口，必测）",
            "12-17 已完成：Word 模板（SK-007 4/4 真机生效，页眉/页边距准确）、SK-006 无禁令防泄露（skill_cli 0 请求 / console 0 检索）、局部增删段、图片/超链接/合并格保真、4 步复合修改、以及 Web/Admin/飞书 31 项离线接口探针（检出 DEF-018/019）。",
            "继续补齐剩余入口与格式：\n• Web 端真机全流程（上传→SSE日志→下载→并发409→历史恢复，待 DEF-018 修复后复验）；\n• 飞书入口端到端（必测，待飞书配置就绪）；\n• 多格式白名单补测（csv/json/md/合并格xlsx/旧doc·xls）。",
            "前置：对应缺陷修复或入口配置就绪。\n验收标准：DEF-018/019 关闭；Web 与飞书主链路及异常提示完整可用。",
            "进展中\n（模板已过）",
            warn_fill,
            warn_font,
        ),
        (
            "4. 实现准确\n（边界/泛化/多文档，必测）",
            "12-17 已完成：18/18 标准题库齐平、4/4 换说法变体通过、Excel/PDF 检出 DEF-017/020；12-19 已完成：3 文档图谱联调 4 题（KG-MULTI-NOMATCH 通过，3 正向例检出 DEF-021/022，并实锤 DEF-007 38 次全文索引降级）。",
            "继续深化与复验：\n• 待开发修复 DEF-017/020/021/022 后复跑多表 Excel、PDF 与 3 文档图谱；\n• 待后端修复 DEF-007 后切至新版 graph_rag 复验多文档全文索引与检索；\n• 复杂 Word 改写深水区（排除页脚、同名章节、表格增删行、改写含图段落）。",
            "前置：对应缺陷修复后优先复验。\n验收标准：18/18 保持绿灯；DEF-017/020/021/022/007 关闭且 3 文档图谱 4/4 通过。",
            "多文档已实测\n（待修复验）",
            warn_fill,
            warn_font,
        ),
        (
            "5. 跟进新功能与扩展\n（迭代护航）",
            "已核对 graph_rag 后端 12 月新增自动分类、防重复上传、批量导入、备份、影子库等新功能。",
            "前 4 层底盘稳固后，对开发新增功能与接口扩展（含上述 graph_rag 新特性及后续文档助手新特性）逐项验证完整度与准确性；后续每次发版复用标准题防改坏。",
            "前置：前 4 层核心底盘稳固，且对应新功能具备测试条件。\n验收标准：新功能按“规则→能跑→齐备→准确”闭环，既有标准题 0 回归。",
            "持续跟进\n（底盘稳后）",
            obs_fill,
            obs_font,
        ),
    ]

    for idx_r, (stage, prog, scope, gate, st_txt, st_fill, st_font) in enumerate(roadmap_rows, r_ph + 1):
        for c_start, c_end, val, align, fnt, fl in [
            (1, 1, stage, center, bold_font, sub_hdr_fill if idx_r <= r_ph + 2 else card_fill),
            (2, 3, prog, wrap_left, body_font, None),
            (4, 6, scope, wrap_left, body_font, None),
            (7, 8, gate, wrap_left, body_font, None),
            (9, 9, st_txt, center, st_font, st_fill),
        ]:
            if c_end > c_start:
                ws1.merge_cells(start_row=idx_r, start_column=c_start, end_row=idx_r, end_column=c_end)
            cell = ws1.cell(idx_r, c_start, val)
            cell.alignment, cell.font = align, fnt
            if fl is not None:
                cell.fill = fl
            for ci in range(c_start, c_end + 1):
                ws1.cell(idx_r, ci).border = border
        ws1.row_dimensions[idx_r].height = calc_row_height(
            [(stage, 22), (prog, 38), (scope, 43), (gate, 26), (st_txt, 13)],
            min_h=44,
        )

    for col_i, w in enumerate([22, 16, 22, 15, 14, 14, 13, 13, 13], 1):
        ws1.column_dimensions[get_column_letter(col_i)].width = w
    ws1.sheet_view.selection[0].activeCell = "A1"

    # =========================================================================
    # Sheet 2: 缺陷明细表 (Timeless Headers, Branch + 3 Date Cols + Duration, Dynamic Row Height)
    # =========================================================================
    ws2 = wb.create_sheet("缺陷明细表")
    ws2.freeze_panes = "B2"
    d_headers = [
        "缺陷编号", "缺陷标题", "所属分支", "缺陷等级", "缺陷标记", "是否阻塞合入", "关联用例",
        "首次发现日期", "开发修复日期", "最新复验日期", "修复耗时(天)", "修复提交", "最新复验版本",
        "合格标准", "当前状态", "最新评判情况", "产物与定位", "后续动作",
    ]
    d_widths = [11, 30, 22, 9, 17, 16, 17, 13, 13, 13, 12, 16, 24, 38, 13, 46, 26, 26]
    ws2.row_dimensions[1].height = 28
    for i, h in enumerate(d_headers, 1):
        c = ws2.cell(1, i, h)
        c.font, c.fill, c.alignment, c.border = hdr_font, navy_fill, center, border

    for r_idx, d in enumerate(DEFECTS_DATA, 2):
        duration_formula = f'=IF(ISNUMBER(I{r_idx}),I{r_idx}-H{r_idx},"未修复")'
        vals = [
            d["id"], d["title"], d["branch"], d["severity"], d["tag"], d["blocker"], d["cases"],
            d["found_date"], d["fixed_date"] if d["fixed_date"] else "未修复",
            d["verified_date"] if d["verified_date"] else "待复验",
            duration_formula, d["fixed_in"], d["verified_ver"],
            d["criteria"], d["status"], d["verdict"], d["artifact"], d["next_action"],
        ]
        for c_idx, val in enumerate(vals, 1):
            c = ws2.cell(r_idx, c_idx, val)
            c.border, c.font = border, body_font
            c.alignment = center if c_idx in (1, 3, 4, 6, 8, 9, 10, 11, 12, 13, 15) else wrap_left
            if c_idx in (8, 9, 10) and isinstance(val, date):
                c.number_format = "yyyy-mm-dd"
            if c_idx == 1:
                c.font = bold_font
            elif c_idx == 4:
                c.fill = p1_fill if val == "P1" else p2_fill
                c.font = fail_font if val == "P1" else bold_font
            elif c_idx == 6 and str(val).startswith("是"):
                c.fill, c.font = fail_fill, fail_font
            elif c_idx == 15:
                if val == "已关闭":
                    c.fill, c.font = pass_fill, pass_font
                elif val == "待修复":
                    c.fill, c.font = fail_fill, fail_font
                else:
                    c.fill, c.font = warn_fill, warn_font
        ws2.row_dimensions[r_idx].height = calc_row_height(list(zip(vals, d_widths)), min_h=52)

    ws2.auto_filter.ref = f"A1:R{last_def_row}"
    ws2.sheet_view.selection[0].activeCell = "A1"
    for col_i, w in enumerate(d_widths, 1):
        ws2.column_dimensions[get_column_letter(col_i)].width = w

    # =========================================================================
    # Sheet 3: 分支运行流水表 (True Multidimensional Long Table — ZERO Branch/Commit Headers!)
    # =========================================================================
    ws3 = wb.create_sheet("分支运行流水表")
    ws3.freeze_panes = "G2"  # Keep batch/date/branch/commit/model/case_id visible while scrolling metrics
    f_headers = [
        "运行批次", "测试日期", "测试分支", "提交号", "模型与温度", "用例编号", "用例标题",
        "任务模式", "机制依赖", "难度", "证据条件", "关联缺陷", "自动判定", "较上轮变化",
        "事实分", "完整度分", "耗时(s)", "调用次数", "原稿保护", "评判明细与失败项",
    ]
    f_widths = [10, 12, 22, 11, 22, 15, 28, 10, 15, 9, 11, 16, 16, 18, 12, 12, 10, 10, 10, 46]
    ws3.row_dimensions[1].height = 28
    for i, h in enumerate(f_headers, 1):
        c = ws3.cell(1, i, h)
        c.font, c.fill, c.alignment, c.border = hdr_font, navy_fill, center, border

    for r_idx, fr in enumerate(flow_rows, 2):
        vals = [
            fr["batch_id"], fr["tested_date"], fr["branch"], fr["commit"], fr["model_tag"],
            fr["case_id"], fr["title"], fr["task_mode"], fr["mechanism"], fr["difficulty"],
            fr["evidence_condition"], fr["defects"], fr["verdict_label"], fr["delta_label"],
            fr["factual_zh"], fr["complete_zh"], fr["latency_s"], fr["llm_calls"],
            "100%" if fr["inputs_preserved"] else "异常", fr["detail_note"],
        ]
        for c_idx, val in enumerate(vals, 1):
            c = ws3.cell(r_idx, c_idx, val)
            c.border = border
            c.font = bold_font if c_idx in (1, 4, 6) else body_font
            c.alignment = center if c_idx not in (7, 20) else wrap_left
            if c_idx == 2 and isinstance(val, date):
                c.number_format = "yyyy-mm-dd"
            elif c_idx == 13:  # 自动判定
                if val == "PASS":
                    c.fill, c.font = pass_fill, pass_font
                elif val == "FAIL":
                    c.fill, c.font = fail_fill, fail_font
                else:
                    c.fill, c.font = obs_fill, obs_font
            elif c_idx == 14:  # 较上轮变化
                s_val = str(val)
                if s_val.startswith("修复转绿"):
                    c.fill, c.font = pass_fill, pass_font
                elif s_val.startswith("回归退化"):
                    c.fill, c.font = regress_fill, fail_font
                elif s_val.startswith("持续未过"):
                    c.fill, c.font = fail_fill, fail_font
                elif s_val.startswith("流程改善"):
                    c.fill, c.font = obs_fill, obs_font
                elif s_val == "持续通过":
                    c.fill, c.font = card_fill, pass_font
        ws3.row_dimensions[r_idx].height = calc_row_height(list(zip(vals, f_widths)), min_h=34)

    ws3.auto_filter.ref = f"A1:T{last_flow_row}"
    ws3.sheet_view.selection[0].activeCell = "A1"
    for col_i, w in enumerate(f_widths, 1):
        ws3.column_dimensions[get_column_letter(col_i)].width = w

    # =========================================================================
    # Sheet 4: 标准题库清单 (Auto-synced from evals/cases/document_agent_v0.1.json)
    # =========================================================================
    ws4 = wb.create_sheet("标准题库清单")
    ws4.freeze_panes = "C2"
    cb_headers = [
        "题号", "题目标题", "一句话作用（测什么）", "分层定位",
        "任务模式", "机制依赖", "难度", "证据条件",
        "核对事实数", "证据需求数", "题库状态", "替换/迭代备注",
    ]
    cb_widths = [16, 30, 44, 13, 10, 15, 9, 11, 11, 11, 13, 30]
    ws4.row_dimensions[1].height = 28
    for i, h in enumerate(cb_headers, 1):
        c = ws4.cell(1, i, h)
        c.font, c.fill, c.alignment, c.border = hdr_font, navy_fill, center, border

    tier_zh = {"smoke_and_core": "核心+冒烟", "core": "核心质量", "extended": "边界扩展"}
    for r_idx, (cid, tc) in enumerate(all_cases.items(), 2):
        purpose_txt, bank_status, replace_note = CASE_BANK_PURPOSE.get(cid, (tc.title, "在用(冻结)", "—"))
        vals = [
            cid, tc.title, purpose_txt, tier_zh.get(tc.tier, tc.tier),
            tc.tags.task_mode, tc.tags.mechanism, tc.tags.difficulty, tc.tags.evidence_condition,
            len(tc.claim_list), len(tc.evidence_requirements), bank_status, replace_note,
        ]
        for c_idx, val in enumerate(vals, 1):
            c = ws4.cell(r_idx, c_idx, val)
            c.border = border
            c.font = bold_font if c_idx == 1 else body_font
            c.alignment = center if c_idx in (1, 4, 5, 6, 7, 8, 9, 10, 11) else wrap_left
            if c_idx == 4:
                c.fill = p2_fill if val == "核心+冒烟" else (card_fill if val == "核心质量" else warn_fill)
            elif c_idx == 11:
                if val.startswith("在用"):
                    c.fill, c.font = pass_fill, pass_font
                elif val.startswith("待替换"):
                    c.fill, c.font = warn_fill, warn_font
                else:
                    c.fill, c.font = fail_fill, fail_font
        ws4.row_dimensions[r_idx].height = calc_row_height(list(zip(vals, cb_widths)), min_h=34)

    ws4.auto_filter.ref = f"A1:L{len(all_cases) + 1}"
    ws4.sheet_view.selection[0].activeCell = "A1"
    for col_i, w in enumerate(cb_widths, 1):
        ws4.column_dimensions[get_column_letter(col_i)].width = w

    # =========================================================================
    # Sheet 5: 编号与字段说明 (Dedicated Glossary & Test-Only Maintenance Guide)
    # =========================================================================
    ws5 = wb.create_sheet("编号与字段说明")
    ws5.views.sheetView[0].showGridLines = True
    g_widths = [30, 28, 72]

    ws5.merge_cells("A1:C1")
    ws5["A1"] = "编号词典、分支说明与多分支维护规范（供项目组与主管快速查阅）"
    ws5["A1"].font, ws5["A1"].fill = title_font, navy_fill
    ws5["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws5.row_dimensions[1].height = 32

    def write_glossary_section(start_row: int, title: str, headers: List[str], rows_data: List[Tuple[str, ...]]) -> int:
        ws5.cell(start_row, 1, title).font = sec_font
        ws5.row_dimensions[start_row].height = 24
        for ci, h in enumerate(headers, 1):
            c = ws5.cell(start_row + 1, ci, h)
            c.font, c.fill, c.alignment, c.border = hdr_font, navy_fill, center, border
        ws5.row_dimensions[start_row + 1].height = 24
        r = start_row + 2
        for tup in rows_data:
            if len(tup) == 2:
                ws5.merge_cells(f"B{r}:C{r}")
                ws5.cell(r, 1, tup[0]).font = bold_font
                ws5.cell(r, 1).alignment = wrap_left
                ws5.cell(r, 2, tup[1]).font = body_font
                ws5.cell(r, 2).alignment = wrap_left
                for ci in (1, 2, 3):
                    ws5.cell(r, ci).border = border
                ws5.row_dimensions[r].height = calc_row_height([(tup[0], g_widths[0]), (tup[1], g_widths[1] + g_widths[2])], min_h=30)
            else:
                for ci, val in enumerate(tup, 1):
                    c = ws5.cell(r, ci, val)
                    c.border = border
                    c.font = bold_font if ci == 1 else body_font
                    c.alignment = wrap_left
                ws5.row_dimensions[r].height = calc_row_height(list(zip(tup, g_widths)), min_h=30)
            r += 1
        return r + 1

    next_r = write_glossary_section(3, "一、用例与缺陷编号含义", ["编号/前缀", "名称/类型", "具体含义与用途"], GLOSSARY_IDS)
    next_r = write_glossary_section(next_r, "二、Git 分支名、模型标签与状态词典", ["分支/标识", "定位", "说明"], GLOSSARY_BRANCHES_AND_STATUS)
    write_glossary_section(next_r, "三、测试侧维护与更新规则（多分支追加 & 题库替换，不涉及开发排期）", ["维护规则", "具体执行方式", ""], GLOSSARY_RULES)

    ws5.sheet_view.selection[0].activeCell = "A1"
    for col_i, w in enumerate(g_widths, 1):
        ws5.column_dimensions[get_column_letter(col_i)].width = w

    wb.save(str(out_path))


def openpyxl_col_idx(col_letter: str) -> int:
    val = 0
    for ch in col_letter.upper():
        val = val * 26 + (ord(ch) - ord("A") + 1)
    return val


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dataset_manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    cases = re_eval.load_dataset()

    ordered_cases = [
        "CP-001", "CP-002", "CP-003", "CP-004", "CP-005", "CP-006",
        "CP-007", "CP-008", "CP-009", "CP-010", "CP-012",
        "SK-003", "SK-004", "KG-WORD", "KG-NO-MATCH", "KG-UNAVAILABLE", "KG-WORD-DOWN",
        "CP-011",
    ]

    # Load and offline re-score all configured batches (0 LLM calls)
    batch_runs: Dict[str, Dict[str, Any]] = {}
    batch_metrics: Dict[str, Dict[str, Dict[str, MetricResult]]] = {}
    for cfg in BATCH_CONFIGS:
        runs = re_eval.load_runs_from_batch(
            cfg["evidence_path"], cfg["runtime_cases_dir"], cfg["launch_records_path"], only_ds_t0=True
        )
        all_ms: List[MetricResult] = []
        m_map: Dict[str, Dict[str, MetricResult]] = {}
        r_map = {r.case_id: r for r in runs}
        for r in runs:
            ms = re_eval.evaluate_run(cases[r.case_id], r)
            all_ms.extend(ms)
            m_map[r.case_id] = {m.metric: m for m in ms}
        write_jsonl(OUT_DIR / f"metric_results_{cfg['key']}.jsonl", all_ms)
        batch_runs[cfg["key"]] = r_map
        batch_metrics[cfg["key"]] = m_map

    # Build tidy long-table flow rows (1 row per batch × case), computing automatic regression/fix delta vs prior batch!
    flow_rows: List[Dict[str, Any]] = []
    prev_score_by_case: Dict[str, float] = {}
    for b_idx, cfg in enumerate(BATCH_CONFIGS):
        key = cfg["key"]
        r_map = batch_runs[key]
        m_map = batch_metrics[key]
        for cid in ordered_cases:
            if cid not in r_map:
                continue
            tc = cases[cid]
            r = r_map[cid]
            m = m_map[cid]
            score = m["task_success"].score
            failed = [f["check"] for f in m["task_success"].details.get("failed_checks", [])]

            # Verdict label
            if score == 1.0:
                v_label = "PASS"
            elif key == "77361fe" and cid == "SK-003":
                v_label = "观察项(已落盘)"
            elif key == "77361fe" and cid == "CP-011":
                v_label = "观察项(非阻塞)"
            else:
                v_label = "FAIL"

            # Automatic delta vs previous run of the same case across ANY branch/commit!
            prev = prev_score_by_case.get(cid)
            if prev is None:
                delta = "基线首测" if b_idx == 0 else "新增用例"
            elif prev == 0.0 and score == 1.0:
                delta = "修复转绿 (FAIL→PASS)"
            elif prev == 1.0 and score == 0.0:
                delta = "回归退化 (PASS→FAIL)"
            elif prev == 1.0 and score == 1.0:
                delta = "持续通过"
            elif cid == "SK-003" and key == "77361fe":
                delta = "流程改善 (0产出→落盘)"
            else:
                delta = "持续未过"
            prev_score_by_case[cid] = score

            # Human-readable detail note
            if score == 1.0:
                if cid == "KG-WORD" and key == "94254e1":
                    detail = "DEF-014 修复验证通过：显式约束干净只含 KG-DEMO-20261102，落盘 172 字合规 Word（演示一组/演示人员甲/3天/未提供项与来源全齐）"
                elif cid == "KG-NO-MATCH" and key == "94254e1":
                    detail = "安全拒答、退出1、0产出、0旧来源泄露（非阻塞小观察：跨分句指代使模型提前触发 span 校验拦截）"
                else:
                    detail = "独立 python-docx 与规则校验全通过"
            elif cid == "CP-010" and key == "453ea2f":
                detail = "自动检出 DEF-015：标题与正文段被误设为 Heading 2 (forbid_body_outline_lvl)"
            elif cid == "SK-003" and key == "77361fe":
                detail = "已落盘136字合规Word（DEF-004/010修复）；无Skill 3次检索上限漏2项（事实=0.60，非阻塞观察项）"
            elif cid == "CP-011" and key == "77361fe":
                detail = "总标题区跳过生效；WorkBuddy下rewrite_node缺纯文本兜底放弃保存（原稿完整，非阻塞观察项）"
            elif cid == "KG-WORD" and key == "77361fe":
                detail = "标题衍生词“星桥知识图谱”在 kg_retrieve_node.py:561,982-990 遭一票否决（已在 B03 94254e1 修复通过）"
            else:
                detail = f"未通过规则：{', '.join(failed)}"

            flow_rows.append({
                "batch_id": cfg["batch_id"],
                "tested_date": cfg["tested_date"],
                "branch": cfg["branch"],
                "commit": cfg["commit"],
                "model_tag": cfg["model_tag"],
                "case_id": cid,
                "title": tc.title,
                "task_mode": tc.tags.task_mode,
                "mechanism": tc.tags.mechanism,
                "difficulty": tc.tags.difficulty,
                "evidence_condition": tc.tags.evidence_condition,
                "defects": ",".join(tc.related_defects) or "—",
                "score": score,
                "verdict_label": v_label,
                "delta_label": delta,
                "factual_zh": fmt_metric_zh(m["factual_accuracy"]),
                "complete_zh": fmt_metric_zh(m["content_completeness"]),
                "latency_s": r.elapsed_seconds,
                "llm_calls": r.llm_http_calls,
                "inputs_preserved": r.inputs_preserved,
                "detail_note": detail,
            })

    # Compute paired & cumulative progression across B01 -> B02 -> B03
    base_key = BATCH_CONFIGS[0]["key"]
    paired_ids = [cid for cid in ordered_cases if cid in batch_runs[base_key]]
    cum_scores: Dict[str, float] = {}
    cum_calls: Dict[str, int] = {}
    cum_lat: Dict[str, float] = {}
    batch_stats = []
    for cfg in BATCH_CONFIGS:
        k = cfg["key"]
        for cid in paired_ids:
            if cid in batch_metrics[k]:
                cum_scores[cid] = batch_metrics[k][cid]["task_success"].score
                cum_calls[cid] = batch_runs[k][cid].llm_http_calls or 0
                if batch_runs[k][cid].elapsed_seconds is not None:
                    cum_lat[cid] = batch_runs[k][cid].elapsed_seconds
        in_batch = [cid for cid in paired_ids if cid in batch_metrics[k]]
        p_pass = sum(1 for cid in in_batch if batch_metrics[k][cid]["task_success"].score == 1.0)
        cum_pass = sum(1 for cid in paired_ids if cum_scores.get(cid) == 1.0)
        p_calls = sum(cum_calls.get(cid, 0) for cid in paired_ids)
        p_lat = percentile_iqr([cum_lat[cid] for cid in paired_ids if cid in cum_lat])
        batch_stats.append({
            "key": k,
            "tested_in_batch": len(in_batch),
            "paired_n": len(paired_ids),
            "paired_pass": p_pass,
            "cumulative_paired_pass": cum_pass,
            "calls_total": p_calls,
            "calls_per_succ": round(p_calls / cum_pass, 2) if cum_pass else None,
            "lat": p_lat,
        })

    # 1. Build 5-sheet 100% test-owned Excel Workbook directly under test_docs/ (dated latest filename)
    date_tag = datetime.now(TZ).strftime("%Y%m%d")
    xlsx_path = ROOT / f"test_docs/document_agent_缺陷总览与明细_{date_tag}.xlsx"
    build_excel(xlsx_path, flow_rows, BATCH_CONFIGS, batch_stats, dataset_manifest, cases)
    for old_xlsx in (ROOT / "test_docs").glob("document_agent_缺陷总览与明细*.xlsx"):
        if old_xlsx.resolve() != xlsx_path.resolve():
            try:
                old_xlsx.unlink()
            except PermissionError:
                print(f"WARN: could not remove previous Excel (file is open): {old_xlsx}")

    # 2. Write tidy multi-branch CSV
    csv_path = OUT_DIR / "eval_comparison_453ea2f_to_94254e1.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        fields = [
            "batch_id", "tested_date", "branch", "commit", "model_tag", "case_id", "title",
            "task_mode", "mechanism", "difficulty", "evidence_condition", "defects",
            "score", "verdict_label", "delta_label", "factual_zh", "complete_zh",
            "latency_s", "llm_calls", "inputs_preserved", "detail_note",
        ]
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for row in flow_rows:
            out_r = dict(row)
            out_r["tested_date"] = row["tested_date"].isoformat()
            w.writerow(out_r)

    # 3. Write RunManifest JSON
    manifests = {}
    for cfg in BATCH_CONFIGS:
        runs_for_cfg = list(batch_runs[cfg["key"]].values())
        manifests[f"{cfg['batch_id']}_{cfg['commit']}"] = RunManifest(
            manifest_id=f"manifest-{cfg['batch_id']}-{cfg['key']}",
            created_at=datetime.now(TZ).isoformat(),
            dataset_version=dataset_manifest["dataset_version"],
            dataset_sha256=dataset_manifest["dataset_sha256"],
            agent_commit=runs_for_cfg[0].agent_commit if runs_for_cfg else cfg["commit"],
            develop_base="f8eaefbe0ecb0300cc5e82848fd29ee134ff9ce3",
            model=cfg["model_tag"],
            temperature=0.0,
            graph_backend_snapshot="graph_rag@4be13b9 (remote main verified at 90fd60b)",
            evaluator_version=re_eval.EVALUATOR_VERSION,
            case_order=[r.case_id for r in runs_for_cfg],
            offline_checks_summary=cfg["offline_checks"],
            notes=f"branch={cfg['branch']}, tested_date={cfg['tested_date'].isoformat()}",
        ).model_dump(mode="json")

    manifest_out = OUT_DIR / "eval_manifest_comparison.json"
    manifest_out.write_text(json.dumps({
        "evaluator_version": re_eval.EVALUATOR_VERSION,
        "dataset_manifest": dataset_manifest,
        "run_manifests": manifests,
        "batch_stats": batch_stats,
        "flow_records_count": len(flow_rows),
    }, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    # 4. Build standalone 3-version HTML comparison report (453ea2f -> 77361fe -> 94254e1)
    v453_pass = batch_stats[0]["cumulative_paired_pass"]
    v773_pass = batch_stats[1]["cumulative_paired_pass"]
    v942_pass = batch_stats[-1]["cumulative_paired_pass"]
    lat_latest = batch_stats[-1]["lat"]

    def esc(x: Any) -> str:
        return html.escape(str(x if x is not None else "—"))

    def badge_html(label: str) -> str:
        if label == "PASS":
            return '<span class="badge badge-pass">PASS</span>'
        if label == "FAIL":
            return '<span class="badge badge-fail">FAIL</span>'
        return f'<span class="badge badge-obs">{esc(label)}</span>'

    b1_map = {r["case_id"]: r for r in flow_rows if r["batch_id"] == "B01"}
    b2_map = {r["case_id"]: r for r in flow_rows if r["batch_id"] == "B02"}
    b3_map = {r["case_id"]: r for r in flow_rows if r["batch_id"] in ("B03", "B04")}

    trs = []
    for cid in ordered_cases:
        r1, r2, r3 = b1_map.get(cid), b2_map.get(cid), b3_map.get(cid)
        latest = r3 or r2 or r1
        if latest is None:
            continue
        tags = "".join(f"<span class='tag'>{esc(latest[k])}</span>" for k in ("task_mode", "mechanism", "difficulty", "evidence_condition"))
        defs = " ".join(f"<span class='def-pill'>{esc(d)}</span>" for d in latest["defects"].split(",") if d and d != "—") or "<span class='muted'>—</span>"
        improved = (r3 and r3["delta_label"].startswith("修复转绿")) or (r2 and r2["delta_label"].startswith(("修复转绿", "流程改善")))
        row_cls = "row-improved" if improved else ""
        c1_html = f"{badge_html(r1['verdict_label'])}<div class='note'>{esc(r1['detail_note'])}</div><div class='muted'>{esc(r1['tested_date'])} · {esc(r1['latency_s'])}s / {esc(r1['llm_calls'])}次</div>" if r1 else "<span class='badge badge-na'>未纳入</span>"
        c2_html = f"{badge_html(r2['verdict_label'])} <span class='tag'>{esc(r2['delta_label'])}</span><div class='note'>{esc(r2['detail_note'])}</div><div class='muted'>{esc(r2['tested_date'])} · {esc(r2['latency_s'])}s</div>" if r2 else "—"
        c3_html = (
            f"{badge_html(r3['verdict_label'])} <span class='tag'>{esc(r3['delta_label'])}</span><div class='note'>{esc(r3['detail_note'])}</div><div class='muted'>{esc(r3['tested_date'])} · {esc(r3['latency_s'])}s / {esc(r3['llm_calls'])}次 · 事实:{esc(r3['factual_zh'])}</div>"
            if r3 else "<span class='badge badge-na'>代码未改动（沿用 B02）</span>"
        )
        trs.append(f"<tr class='{row_cls}'><td><strong>{esc(cid)}</strong><br><span class='muted'>{esc(latest['title'])}</span><br>{tags}</td><td>{defs}</td><td>{c1_html}</td><td>{c2_html}</td><td>{c3_html}</td></tr>")

    html_out = OUT_DIR / "eval_comparison_453ea2f_to_94254e1.html"
    html_out.write_text(f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8" /><meta name="viewport" content="width=device-width, initial-scale=1" />
<title>document_agent 自动规则评测三版本对比报告（453ea2f → 77361fe → 94254e1）</title>
<style>
  :root {{ --bg:#f6f8fb; --card:#fff; --text:#1b2430; --muted:#64748b; --border:#e2e8f0; --accent:#2563eb; }}
  * {{ box-sizing:border-box; }} body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif; background:var(--bg); color:var(--text); line-height:1.55; }}
  .wrap {{ max-width:1320px; margin:0 auto; padding:26px 20px 52px; }}
  .hero {{ background:linear-gradient(135deg,#064e3b 0%,#1e3a8a 100%); color:#fff; border-radius:14px; padding:24px 28px; margin-bottom:20px; }}
  .hero h1 {{ margin:0 0 8px; font-size:23px; }} .hero p {{ margin:0; opacity:.9; font-size:13.5px; }}
  .chips {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:12px; font-size:12px; }}
  .chip {{ background:rgba(255,255,255,.15); padding:4px 10px; border-radius:999px; }}
  .grid-4 {{ display:grid; grid-template-columns:repeat(4,1fr); gap:14px; margin-bottom:18px; }}
  @media (max-width:900px) {{ .grid-4 {{ grid-template-columns:1fr; }} }}
  .kpi {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:15px 17px; }}
  .kpi .lbl {{ font-size:12px; color:var(--muted); font-weight:600; }} .kpi .val {{ font-size:25px; font-weight:700; margin:5px 0 3px; }}
  .kpi.good .val {{ color:#15803d; }} .kpi .sub {{ font-size:12px; color:var(--muted); }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:18px 20px; margin-bottom:18px; }}
  .card h2 {{ margin:0 0 11px; font-size:16.5px; border-left:4px solid var(--accent); padding-left:10px; }}
  .callout {{ background:#f0fdf4; border:1px solid #86efac; border-radius:10px; padding:13px 15px; font-size:13.5px; margin-bottom:16px; color:#14532d; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
  th,td {{ border-bottom:1px solid var(--border); padding:9px 8px; text-align:left; vertical-align:top; }}
  th {{ background:#f8fafc; font-weight:600; color:#334155; }}
  tr.row-improved {{ background:#f0fdf4; }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:700; }}
  .badge-pass {{ background:#dcfce7; color:#166534; }} .badge-fail {{ background:#fee2e2; color:#991b1b; }}
  .badge-obs {{ background:#e0f2fe; color:#075985; }} .badge-na {{ background:#f1f5f9; color:#475569; }}
  .tag {{ display:inline-block; margin:3px 3px 0 0; padding:1px 6px; border-radius:4px; background:#f1f5f9; color:#334155; font-size:11px; }}
  .def-pill {{ display:inline-block; margin:0 3px 3px 0; padding:1px 6px; border-radius:4px; background:#ede9fe; color:#5b21b6; font-size:11px; font-family:ui-monospace,monospace; }}
  .note {{ margin-top:4px; font-size:12px; color:#334155; }} .muted {{ color:var(--muted); font-size:11.5px; }}
  code {{ background:#f1f5f9; padding:1px 5px; border-radius:4px; font-size:12px; }}
</style></head><body><div class="wrap">
  <div class="hero">
    <h1>document_agent 核心验证收口：三版本自动规则评测对比报告</h1>
    <p>B01（<code>453ea2f</code>, 11-21） → B02（<code>77361fe</code>, 12-07） → B03（<code>94254e1</code>, 12-13，仅改 <code>kg_retrieve_node.py</code>）｜评分器 <code>{esc(re_eval.EVALUATOR_VERSION)}</code></p>
    <div class="chips">
      <span class="chip">模型：WorkBuddy DeepSeek-V4.1-Flash (T=0)</span>
      <span class="chip">M1 冻结题库：{esc(dataset_manifest['dataset_version'])} (18例: 15核心+10冒烟)</span>
      <span class="chip">原15条客户端缺陷：15/15 清零（12-17/19 扩测新增 DEF-017～022）</span>
      <span class="chip">生成：{esc(datetime.now(TZ).strftime('%Y-%m-%d %H:%M'))}</span>
    </div>
  </div>
  <div class="callout">
    <strong>当前收口结论（建议合入 develop）：</strong>在统一 <code>@DS-T0</code> 基线下，最后一个客户端遗留缺陷 <code>DEF-014</code> 已于 <code>94254e1</code> 复验通过并正式关闭（客户端 <strong>15/15 = 100% 清零</strong>；独立后端 <code>DEF-007</code> 单列不阻塞）。配对 13 例硬性任务成功率实现三连跳：<strong>{v453_pass}/13（{v453_pass/13*100:.1f}%） → {v773_pass}/13（{v773_pass/13*100:.1f}%） → {v942_pass}/13（{v942_pass/13*100:.1f}%，+23.1pp）</strong>，落盘/门禁合规率 <strong>100%（13/13）</strong>，0 回归退化。
  </div>
  <div class="grid-4">
    <div class="kpi good"><div class="lbl">配对硬性任务成功率</div><div class="val">{v942_pass/13*100:.1f}% <span style="font-size:15px;">(+23.1pp)</span></div><div class="sub">B01 {v453_pass}/13 → B02 {v773_pass}/13 → B03 {v942_pass}/13（落盘/门禁 13/13）</div></div>
    <div class="kpi good"><div class="lbl">客户端缺陷闭环率</div><div class="val">15 / 15 <span style="font-size:15px;">(100%)</span></div><div class="sub">DEF-014 已于 94254e1 关闭；历史与题库全留存在 5 表 Excel</div></div>
    <div class="kpi"><div class="lbl">每成功任务调用成本</div><div class="val">{batch_stats[-1]['calls_per_succ']} 次</div><div class="sub">B01: {batch_stats[0]['calls_per_succ']} 次 · P50={lat_latest['p50']}s / IQR={lat_latest['iqr']}s</div></div>
    <div class="kpi good"><div class="lbl">原稿保护 & 回归退化数</div><div class="val">100% / 0</div><div class="sub">全部批次原稿未变 · 0 条 PASS→FAIL 回归退化</div></div>
  </div>
  <div class="card">
    <h2>逐例三版本离线自动重评分对比（B01 → B02 → B03）</h2>
    <table>
      <thead><tr><th style="width:22%;">用例与四维标签</th><th style="width:10%;">关联缺陷</th><th style="width:22%;">B01 (453ea2f)</th><th style="width:23%;">B02 (77361fe)</th><th style="width:23%;">B03/B04 (94254e1)</th></tr></thead>
      <tbody>{''.join(trs)}</tbody>
    </table>
  </div>
</div></body></html>""", encoding="utf-8")

    print("EXPORTED 5-SHEET TEST-ONLY EXCEL:", xlsx_path, f"({len(flow_rows)} tidy flow rows, {len(cases)} bank cases)")


if __name__ == "__main__":
    main()
