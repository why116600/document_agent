"""Pytest verification suite for the M0/M1/M2/M3 evaluation package.

Covers:
1. Schema v0.1 validation & frozen dataset SHA-256 integrity (18 cases: 15 core + 10 smoke).
2. Tracked sample input file SHA-256 verification.
3. Positive & known-error negative evaluator tests (M2 requirement: modifying data/sections/format changes metrics).
4. Independence guarantee: forged verification_report_observed={'passed': True} cannot fool evaluator.
5. Generated multidimensional Excel workbook structure & live formula verification.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / ".runtime/site-packages"
for p in (str(SITE), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import openpyxl
from evals import rule_evaluator as re_eval
from evals.schemas import AgentRun, OutputArtifact, TestCase

DATASET_PATH = ROOT / "evals/cases/document_agent_v0.1.json"
MANIFEST_PATH = ROOT / "evals/cases/dataset_manifest_v0.1.json"
OUT_DIR = ROOT / "test_docs/results/latest_run/77361fe_verification"


def test_dataset_schema_and_frozen_sha256():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    raw_bytes = DATASET_PATH.read_bytes()
    assert hashlib.sha256(raw_bytes).hexdigest() == manifest["dataset_sha256"]

    items = json.loads(raw_bytes.decode("utf-8"))
    cases = [TestCase.model_validate(x) for x in items]
    assert len(cases) == 18
    assert sum(1 for c in cases if c.tier in ("core", "smoke_and_core")) == 15
    assert sum(1 for c in cases if c.is_smoke) == 10
    # Every case must have all 4 pre-run tags populated
    for c in cases:
        assert c.tags.task_mode and c.tags.mechanism and c.tags.difficulty and c.tags.evidence_condition


def test_tracked_input_hashes_unchanged():
    cases = re_eval.load_dataset(DATASET_PATH)
    checked = 0
    for c in cases.values():
        for art in c.inputs:
            if art.path.startswith("test_docs/"):
                fp = ROOT / art.path
                assert fp.is_file(), f"Missing frozen input: {art.path}"
                actual = hashlib.sha256(fp.read_bytes()).hexdigest()
                assert actual == art.sha256, f"Input hash drift on {c.case_id}:{art.path}"
                checked += 1
    assert checked >= 15


def test_known_error_def015_caught_on_453_and_fixed_on_773():
    """M2 sensitivity test: 453ea2f CP-010 (known DEF-015) MUST FAIL; 77361fe CP-010 MUST PASS."""
    cases = re_eval.load_dataset(DATASET_PATH)
    cp10 = cases["CP-010"]
    orig = ROOT / "test_docs/samples/inputs/CP-010/记录排版样例_v1.0.15.docx"
    bad_docx = ROOT / "test_docs/results/latest_run/453ea2f_verification/CP-010@Hy3_结果_v1.0.15.docx"
    good_docx = OUT_DIR / "CP-010@DS-T0_结果_v1.0.15.docx"

    bad_eval = re_eval.evaluate_docx_rules(cp10, bad_docx, orig)
    assert not bad_eval["all_rules_passed"]
    failed_names = {c["check"] for c in bad_eval["checks"] if not c["passed"]}
    assert "forbid_body_outline_lvl" in failed_names

    good_eval = re_eval.evaluate_docx_rules(cp10, good_docx, orig)
    assert good_eval["all_rules_passed"], good_eval["checks"]


def test_known_error_missing_section_and_anti_self_attestation():
    """M2 independence test: even if agent self-report says passed=True, missing section docx MUST FAIL."""
    cases = re_eval.load_dataset(DATASET_PATH)
    sk04 = cases["SK-004"]
    missing_sec_docx = ROOT / "test_docs/samples/skill_checks_20261110/02_missing_section.docx"
    fake_run = AgentRun(
        run_id="neg-test::SK-004-missing-sec",
        case_id="SK-004",
        agent_commit="negative-fixture",
        model="offline",
        temperature=0.0,
        entry="skill_cli",
        inputs_preserved=True,
        outputs=[OutputArtifact(path=missing_sec_docx.name, bytes=missing_sec_docx.stat().st_size, sha256="0" * 64)],
        resolved_output_docx=str(missing_sec_docx),
        # Deliberately forge agent self-verification as passed=True
        verification_report_observed={"passed": True, "summary": "FORGED 8/8"},
    )
    metrics = {m.metric: m for m in re_eval.evaluate_run(sk04, fake_run)}
    assert metrics["task_success"].score == 0.0
    assert metrics["skill_compliance"].score < 1.0
    # Uninstrumented telemetry MUST stay unjudgeable (never 0.0)
    assert metrics["token_usage"].status == "unjudgeable"
    assert metrics["token_usage"].score is None


def test_offline_rescore_paired_improvement():
    cases = re_eval.load_dataset(DATASET_PATH)
    runs_453 = re_eval.load_runs_from_batch(
        ROOT / "test_docs/results/latest_run/453ea2f_verification/evidence.json",
        ROOT / ".runtime/test_runs/20261121_453ea2f/cases",
        ROOT / ".runtime/test_runs/20261121_453ea2f/launch_records.jsonl",
    )
    runs_773 = re_eval.load_runs_from_batch(
        OUT_DIR / "evidence.json",
        ROOT / ".runtime/test_runs/20261206_77361fe/cases",
        ROOT / ".runtime/test_runs/20261206_77361fe/launch_records.jsonl",
    )
    p4 = sum(
        1 for r in runs_453
        if {m.metric: m for m in re_eval.evaluate_run(cases[r.case_id], r)}["task_success"].score == 1.0
    )
    paired_ids = {r.case_id for r in runs_453}
    p7 = sum(
        1 for r in runs_773 if r.case_id in paired_ids
        and {m.metric: m for m in re_eval.evaluate_run(cases[r.case_id], r)}["task_success"].score == 1.0
    )
    runs_942 = re_eval.load_runs_from_batch(
        ROOT / "test_docs/results/latest_run/94254e1_verification/evidence.json",
        ROOT / ".runtime/test_runs/20261213_94254e1/cases",
        ROOT / ".runtime/test_runs/20261213_94254e1/launch_records.jsonl",
    )
    p942 = sum(
        1 for r in runs_942
        if {m.metric: m for m in re_eval.evaluate_run(cases[r.case_id], r)}["task_success"].score == 1.0
    )
    assert p4 == 9
    assert p7 == 11
    assert p942 == 4  # All 4 KG cases pass on 94254e1 -> cumulative 12/13 paired pass!


def test_multidimensional_excel_workbook_structure():
    matches = sorted((ROOT / "test_docs").glob("document_agent_缺陷总览与明细_" + "[0-9]" * 8 + ".xlsx"))
    assert len(matches) == 1, f"Expected 1 dated Excel in test_docs/, found: {matches}"
    assert not (ROOT / "test_docs/document_agent_缺陷总览与明细.xlsx").exists()
    xlsx_path = matches[0]
    wb = openpyxl.load_workbook(str(xlsx_path), data_only=False)
    assert wb.sheetnames == ["总览看板", "缺陷明细表", "分支运行流水表", "标准题库清单", "编号与字段说明"]

    ws_bank = wb["标准题库清单"]
    bank_headers = [ws_bank.cell(1, c).value for c in range(1, 13)]
    for col in ("题号", "题目标题", "一句话作用（测什么）", "题库状态", "替换/迭代备注"):
        assert col in bank_headers
    assert ws_bank.max_row == 19  # 1 header + 18 frozen M1 cases

    ws_dash = wb["总览看板"]
    assert str(ws_dash["A5"].value).startswith("=COUNTA(")
    assert str(ws_dash["C5"].value).startswith("=COUNTIFS(")
    # Multi-branch batch summary live formulas over 分支运行流水表
    assert str(ws_dash["E10"].value).startswith("=COUNTIF(分支运行流水表!")
    assert str(ws_dash["I11"].value).startswith("=COUNTIFS(分支运行流水表!")
    dash_texts = [str(ws_dash.cell(r, 1).value or "") for r in range(1, ws_dash.max_row + 1)]
    assert any("按五层质量标准推进" in t for t in dash_texts)
    assert any("5. 跟进新功能与扩展" in t for t in dash_texts)

    ws_def = wb["缺陷明细表"]
    headers = [ws_def.cell(1, c).value for c in range(1, 19)]
    # Timeless headers: NO commit hash or branch name hardcoded in column headers!
    assert all("77361fe" not in str(h) and "453ea2f" not in str(h) and "skills-system" not in str(h) for h in headers)
    for required_col in (
        "缺陷编号", "所属分支", "缺陷等级", "缺陷标记",
        "首次发现日期", "开发修复日期", "最新复验日期", "修复耗时(天)",
        "最新复验版本", "合格标准", "当前状态", "最新评判情况",
    ):
        assert required_col in headers
    assert ws_def.max_row == 21  # 1 header + 20 defects (all closed defects retained)
    assert ws_def.auto_filter.ref == "A1:R21"
    assert str(ws_def["K2"].value).startswith("=IF(ISNUMBER(")

    ws_flow = wb["分支运行流水表"]
    flow_headers = [ws_flow.cell(1, c).value for c in range(1, 21)]
    assert all("94254e1" not in str(h) and "77361fe" not in str(h) and "453ea2f" not in str(h) and "skills-system" not in str(h) for h in flow_headers)
    assert "测试分支" in flow_headers and "提交号" in flow_headers and "较上轮变化" in flow_headers
    assert ws_flow.max_row == 36  # 1 header + 13 (B01) + 14 (B02) + 4 (B03) + 4 (B04)

    ws_gloss = wb["编号与字段说明"]
    assert ws_gloss.max_row >= 20
