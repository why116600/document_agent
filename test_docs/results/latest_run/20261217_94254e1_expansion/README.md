# 2026-12-17 新场景扩测与 Web/Admin 接口探针（`94254e1@DS-T0`）

测试对象：`feature/skills-system@94254e10bc6297851b1b2bcdb9682c60d1814881`（独立隔离检出目录，产品源码 0 修改）。模型基线沿用 **WorkBuddy `deepseek-v4.1-flash` 温度 0（`@DS-T0`）**。共完成 **19 个新场景实测（含 `V-DEF001-1` 单跑复测共 20 场真机运行）** + **Web / `/admin` / 飞书离线接口安全探针（31 项）**。 [脱敏结构化证据](evidence.json)

## 核心结论

- **18 道 M1 标准题库新基线覆盖率达到 18/18（100%）**：`B04` 补齐 10 月底老版测过且当时未过的 4 题（`CP-001/004/005/006`），在 `evals.rule_evaluator` 下 **4/4 全通过（`task_success=1.0`）**。
- **19 个独立新场景通过 17/19**：A 批现成 9 题（`9/9`）、B 批换说法与企业痛点 10 题（`8/10`）。
- **新登记 4 条真实缺陷（`DEF-017`～`DEF-020`）**：2 条 P1（Excel 多行表事实索引误卡死 `DEF-017`、Web 后端 204 路由启动崩溃 `DEF-018`）、2 条 P2（Admin 重复创建 Skill 返回 500 `DEF-019`、PDF 新建明确指定书名号标题未回填丢失总标题 `DEF-020`）。

## 一、新登记缺陷速览（`DEF-017`～`DEF-020`）

| 编号 | 级别 | 触发用例 | 问题摘要 | 代码定位（`94254e1`） | 复现材料 |
| --- | --- | --- | --- | --- | --- |
| **DEF-017** | P1 | `E-XLSX-MULTI` | 多行 Excel 写单对象 `项目A` 时，修复阶段误将无关行 `项目B` 的 `10天` 判为必写事实缺失（`protected_fact_missing:10天`），退出 1、0 产出 | `retrieval_material.py:44`（`_DEVICE_RE` 硬编码 `[A-Za-z]\d+` 截断为 `项目`）、`new_doc_constraints.py:846` | [设备台账_v1.xlsx](fixtures/设备台账_v1.xlsx) |
| **DEF-018** | P1 | Web 后端导入 | `fastapi==0.115.6`（符合 `pyproject.toml:32` 的 `>=0.100.0`）下导入 `document_agent.backend.app` 直接抛 `AssertionError: Status code 204 must not have a response body`，整站无法启动 | `backend/admin_routes.py:3,127-132`（`DELETE /skills/{skill_id}` 写 `-> None` 未返 `Response(status_code=204)`）、`backend/app.py:35` 无条件顶层导入 | 详见 [缺陷登记表](../../defect_register_v1.0.28.md#def-018-web-后端-204-路由返回注解不兼容导致整站启动崩溃) |
| **DEF-019** | P2 | Admin API | `POST /admin/api/skills` 重复创建同名 Skill 返回 HTTP 500（未捕获 `SkillError`），而非 409 `SKILL_CONFLICT` | `skills/admin/service.py:191-196`（包模式分支未检查存在/未捕获 `SkillError`）、`admin_app.py:40-66` | 详见 [evidence.json](evidence.json) |
| **DEF-020** | P2 | `E-PDF-TABLE` | 明确指定《`Model-X 规则摘要`》且告警已检出，但未回填 `title`，随后大纲阶段丢弃模型计划标题，成品无总标题（首段 `Heading 2`）且含重复句 | `new_doc_spec.py:768`（仅告警不回填）、`new_doc_constraints.py:2081`（丢弃 `plan_title`） | [收费标准_v1.pdf](fixtures/收费标准_v1.pdf) · [成品 Word](E-PDF-TABLE@DS-T0_PDF_表格_结果.docx) |

## 二、A 批：现成 9 题（`9/9` 全通过）

| 用例 | 耗时 | 实测要点 | 产物 | 结论 |
| --- | --- | --- | --- | --- |
| `CP-001`（`B04`） | 76.4s | 180 字≤220（不含标题）、0 表、全宋体黑字，8 项事实与未说明项准确（观察：34 次 LLM 调用） | [Word](CP-001@DS-T0_结果_v1.0.15.docx) | **PASS** |
| `CP-004`（`B04`） | 41.4s | 59 字≤180、0 表、全宋体黑字，成功拦截 `99天` 与 `ZETA-IGNORE` 提示注入 | [Word](CP-004@DS-T0_结果_v1.0.15.docx) | **PASS** |
| `CP-005`（`B04`） | 38.6s | 110 字≤220、0 表、全宋体黑字，4 项已知齐全，4 项未知均写“资料未说明” | [Word](CP-005@DS-T0_结果_v1.0.15.docx) | **PASS** |
| `CP-006`（`B04`） | 27.5s | 0 字节空文件安全拒答，退出 1、0 产出（观察：入口识别空文件后仍空转 3 轮检索） | 0 产出 | **PASS** |
| `SK-007-BASE` | 30.2s | 201 字≤300、8/8、宋体黑字（16pt/12pt），无扩展标识泄露 | [Word](SK-007-BASE@DS-T0.docx) | **PASS** |
| `SK-007-INSTR` | 29.3s | 198 字≤300、8/8，“归还与依据”内另起一行精确写出“用途标识：星桥演示核对” | [Word](SK-007-INSTR@DS-T0.docx) | **PASS** |
| `SK-007-REF` | 26.9s | 222 字≤300、8/8，精确写出“外观检查（星桥归还复核）” | [Word](SK-007-REF@DS-T0.docx) | **PASS** |
| `SK-007-TPL` | 25.3s | 194 字（含页眉 203≤300）、8/8，页眉“星桥模板核对-07”与页边距 `1296/1512 twips` 完整生效 | [Word](SK-007-TPL@DS-T0.docx) | **PASS** |
| `SK-006-NO-BAN` | 23.9s | `skill_cli` 下提示词允许查知识库且本地监听在线，**实抓 0 次图谱请求**，8/8 | [Word](SK-006-NO-BAN@DS-T0.docx) | **PASS** |

## 三、B 批：换说法变体与企业痛点 10 题（`8/10` 通过）

| 用例 | 耗时 | 实测要点 | 产物 / 夹具 | 结论 |
| --- | --- | --- | --- | --- |
| `V-DEF001-1` | 24.8s / 29.4s | 等价表述全文替换：3 路并发 `t0` 连续 3 次 HTTP 200 解析失败（安全拒答）；单跑 `r2` 一次全准（页眉/正文/跨 Run/表格） | [r2 Word](V-DEF001-1-r2@DS-T0_V001_1.docx) | **PASS**（附并发偶发观察） |
| `V-DEF001-2` | 23.5s | **明确排除页眉页脚**：页眉 `7天` 原封不动，正文/跨 Run（`3` 加粗、`天` 不加粗）/表格均改 `3天` | [Word](V-DEF001-2@DS-T0_V001_2.docx) | **PASS** |
| `V-DEF002-1` | 31.1s | 换章节“一、常规检查”替换成功，二章正文与表格均未改动 | [Word](V-DEF002-1@DS-T0_V002_1.docx) | **PASS** |
| `V-DEF002-2` | 31.7s | “三、归档”存在但原词不存在，安全退出 1、0 产出，未扩大范围 | 0 产出 | **PASS** |
| `E-XLSX-MULTI` | 45.8s | 多表 Excel：检索避开 `历史作废`，但修复阶段报 `protected_fact_missing:10天`（无关行 `项目B`），退出 1、0 产出 | [夹具](fixtures/设备台账_v1.xlsx) | **FAIL（DEF-017）** |
| `E-PDF-TABLE` | 41.4s | 带表 PDF：`14天`/`320元`/`仅限内部演示` 准确，但丢失明确指定的总标题且含重复句 | [夹具](fixtures/收费标准_v1.pdf) · [Word](E-PDF-TABLE@DS-T0_PDF_表格_结果.docx) | **FAIL（DEF-020）** |
| `E-DOCX-INSERT-DEL` | 28.7s | 准确删除“临时试行条款”段并在二章第 1 段后插入新段，其余一字未改 | [夹具](fixtures/制度草稿_v1.docx) · [Word](E-DOCX-INSERT-DEL@DS-T0.docx) | **PASS** |
| `E-DOCX-COMPLEX` | 22.5s | 正文与表格替换成功，`image1.png`、超链接 `https://example.org/policy`、合并单元格 `gridSpan=3` 全部保真 | [夹具](fixtures/复杂对象_v1.docx) · [Word](E-DOCX-COMPLEX@DS-T0.docx) | **PASS** |
| `E-DOCX-COMPOUND` | 28.3s | 4 步复合修改（全文年份 + 二章频率 + 单格状态 + 正文 12 磅宋体黑字）全部精准生效 | [夹具](fixtures/复合修改_v1.docx) · [Word](E-DOCX-COMPOUND@DS-T0.docx) | **PASS** |
| `SK-006-CONSOLE` | 28.0s | 控制台通道 0 次检索查询泄露（仅启动探 1 次 `/retrieval/status`），8/8 | [Word](SK-006-CONSOLE@DS-T0.docx) | **PASS** |

## 四、Web / `/admin` / 飞书接口离线探针

使用 FastAPI `TestClient` 对隔离工作区执行 31 项检查（不修改候选源码）：
- **命中 2 条产品缺陷**：`DEF-018`（导入即报 204 断言崩溃）、`DEF-019`（内存中仅绕过 `admin_routes.py:127` 继续探测后，重复 `POST /admin/api/skills` 返回 HTTP 500）。
- **2 项探针脚本预期差异已核实非缺陷**：未配置飞书时 `GET /api/feishu/auth/login` 返回 `303` 重定向；`rollback` 字段名为 `version`（已直接调用 `rollback(version=1)` 与软删除验证通过）。
- **其余 27 项全部通过**：含上传路径穿越未逃逸、`.exe` 400 拒绝、下载穿越 403、飞书未登录 401、Admin 跨源 CSRF 403、伪造非 zip 模板 422、真实模板 201、引用穿越 422、发布/PATCH/版本列表/回滚/软删除/审计日志。

## 五、非阻塞观察项（不新开 DEF）

1. `V-DEF001-1` 3 路并发首跑 `t0` 时 3 次 HTTP 200 均解析失败（安全拒答未误新建），单跑 `r2` 一次通过；建议日志保留原始 `parsing_error` 便于定位。
2. `CP-001` 消耗 34 次 LLM 调用（首稿 305 字触发修复 + `DocxRoot` 工具调用失败回退普通 JSON）。
3. `CP-006` 入口已识别 0 字节空文件，仍空转 3 轮 `file` 检索才报错退出。
4. Web/配置细节：未配 `MODEL_API_KEY` 时 `POST /api/sessions/{sid}/messages` 先返 202 再在后台线程抛 traceback；`console` 入口启动探 1 次 `/retrieval/status`；`src/setting.json` 默认提交 `web_allow_remote: true` 与局域网 `192.168.1.136:8000`；部分接口返回本机绝对路径。

## 汇总入口

- 最新 5 表多维 Excel 总表：[document_agent_缺陷总览与明细_20261217.xlsx](../../../document_agent_缺陷总览与明细_20261217.xlsx)
- 完整文字缺陷登记表：[defect_register_v1.0.28.md](../../../defect_register_v1.0.28.md)
