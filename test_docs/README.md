# 文档测试入口 v1.0.28

更新日期 2026-12-17。用虚构样例运行指定提交、核对成果、登记问题，再交给开发者修复。顶层保留主要入口与多维看板。

| 入口 | 用途 |
| --- | --- |
| 本页README | 看入口、格式和提交边界 |
| [缺陷总览与多分支看板 (Excel)](document_agent_缺陷总览与明细_20261217.xlsx) | 面向项目组与主管的 5 表纯测试多维看板（总览、缺陷明细、多分支运行流水、标准题库清单、编号与维护说明） |
| [自动评测框架 (evals)](../evals/README.md) | 18 例 M1 结构化题库、独立规则评分器与一键导出脚本 |
| [测试计划](test_plan_v1.0.28.md) | **第一期 → 第二期递进收敛测试计划**、原 36 条总需求设计地图与待确认口径 |
| [缺陷登记表](defect_register_v1.0.28.md) | DEF-001～DEF-016 的文字完整留档，不设条数上限 |
| [本轮报告与真实Word](results/latest_run/README.md) | 历史失败和当前候选对照 |
| [samples](samples/README.md) | 12项虚构输入、中文任务、步骤与运行前预期 |
| [results](results/README.md) | 实际测试及两项历史探索 |
| start本机菜单 | 日常本机启动，团队资料不含该菜单 |

**最近一轮提测（2026-12-13 94254e1 收官复验 — 放行合入 `develop`）。** 针对开发修复 DEF-014 后提测的 `feature/skills-system@94254e1`（相对 `77361fe` 仅改动 `kg_retrieve_node.py`），统一按与产品默认一致的 **`@DS-T0`（DeepSeek-V4.1-Flash 温度 0）** 主基线完成全部 4 项图谱联调定向复验（4/4 通过，中间先实测拦截 `40d77fa` 两处边界问题并推动在 `94254e1` 补齐）。最后一个客户端遗留项 **DEF-014 正式关闭**，第一期 **15 条客户端缺陷实现 15/15（100%）清零**，三版本配对 13 例自动规则硬性通过率升至 **92.3%（12/13）**、门禁/落盘合规率 **100%（13/13）**、0 回归退化；**DEF-007** 属独立后端 `graph_rag` 单列跟踪，不阻塞客户端合入。 [94254e1 收官复验](results/latest_run/94254e1_verification/README.md) · [三版本自动对比报告 (HTML)](results/latest_run/94254e1_verification/eval_comparison_453ea2f_to_94254e1.html)

历史批次：[77361fe 收敛复验](results/latest_run/77361fe_verification/README.md)（关闭 14/15 客户端缺陷） · [453ea2f 核验](results/latest_run/453ea2f_verification/README.md) · [aa8d192 写作对照](results/latest_run/README.md#2026-11-16-skill-候选合入前测试)。

日常回归以 `develop` 为主。11 月 11 日图谱回归在 `f8eaefb` 执行五次，复现 DEF-008，新登记 DEF-009。`feature/add-rewrite-function` 暂停单独测。 [图谱回归](results/latest_run/README.md#2026-11-11-develop-图谱回归与-skill-样例) · [执行安排](test_plan_v1.0.28.md#当前基线与后续执行)

| 格式 | 怎么用 |
| --- | --- |
| .md | 给人阅读，也便于程序处理；README是用途，case是步骤，expected是预期 |
| .txt | inputs是参考资料，requests是等程序提示后输入的中文任务，不是PowerShell命令 |
| .docx | inputs是原稿，成果目录是实际Word，用Word/WPS对照 |
| .json | 来源、哈希与检查回执，不当任务输入 |
| .cmd、.ps1、.py | 本机菜单及内部调用脚本 |

**编号说明。** 原编号保持不变，补充信息以后缀追加。

| 编号 | 含义 |
| --- | --- |
| TC-01～TC-36 | 测试计划中的正式主用例 |
| CP-001～CP-012 | 已备好的具体样例，每项含虚构输入、中文需求和运行前预期 |
| SK-001～SK-007 | Skill 模块追加场景 |
| KG-WORD、KG-UNKNOWN、KG-UNAVAILABLE、KG-NO-MATCH | 知识图谱联调场景；KG-WORD 001 为图谱在线，KG-WORD 002 为同一需求、图谱不可连接 |
| EX-001、EX-002 | 历史探索 |
| DEF-001 起 | 已确认缺陷，连续编号，不复用 |
| `-R2` | 同一用例的第二次运行，如 CP-009-R2 |
| `@Hy3`、`@DS`、`@DS-T0` | 运行所用模型与温度：Hy3 温度 0.9；DeepSeek-V4.1-Flash 温度 0.9；DeepSeek-V4.1-Flash 温度 0 |

进子目录先看README。CP-xxx为12项准备样例，EX-xxx为两项历史探索；原资料及Word的v1.0.15/v1.0.0是它自身版本，不随报告变更。

11 月 6 日在 `f5bde52` 完成两组写作对照，两份 Word 均缺总标题，分别记录事实遗漏和 Skill 字段名缺失。11 月 10 日在同一提交完成四份 Word 的验收报告对照和十个规范选择用例。原 CP-007、CP-008 及已有缺陷按实际被测提交跟踪。 [历史测试结果](results/latest_run/README.md)

## 本机怎么跑

下面的本机菜单用于日常练习。正式回归从独立检出目录运行固定的 `develop` 提交，并按该提交的公开入口准备配置和测试数据。

1. 双击start里的start_tests_v1.0.17.cmd，选1，再输入用例号。
2. 按提示准备工作副本，等出现“请输入你的需求”，粘贴对应requests中文任务并回车。
3. 按打印路径找成果，对照expected核对事实、范围、格式和原稿保护。
4. 保存准确需求与失败成果，再登记问题。退出0、有文件或能打开均不单独代表通过。

真实任务需要网络及有效现有接入，只用授权虚构材料。共享Python只读，安装、升级或卸载包需用户确认。测试不为了跑通而修改产品代码。

11 月 6 日和 11 月 11 日使用的隔离服务均已停止。第 6 项四组样例已在 `aa8d192` 验证发布、加载及首次文件检索分派，Word 模板套用待实测。 [第 6 项样例](samples/skill_template_checks_20261111/README.md)

## 提交与记录

测试资料按批次提交给 `test/test-plan`，以 Git 保存每次报告、样例与证据。36 条正式主用例整体验收待完成。 [测试分支提交历史](https://github.com/why116600/document_agent/commits/test/test-plan/)

可审阅范围为测试文档、样例包、实际 Word 和脱敏证据。已有源码/根配置改动、个人脚本、.runtime、环境、模型、数据库、密钥、原始模型往来及外部备份不纳入本次提交。逐文件审查，用户审核后逐条暂存、提交和推送测试分支，合入develop另行处理。

报告保留正确和错误之处，分清历史/本次执行、结构/页面核对。未验证或边界待确认的事项保持未完成。
