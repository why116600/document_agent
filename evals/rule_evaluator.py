"""Independent deterministic rule evaluator & offline re-scorer (never trusts agent verification_report).

Evaluates TestCase + AgentRun -> list[MetricResult] across all 8 core framework metrics:
- Independently inspects .docx XML (char counts, tables, fonts, color, w:outlineLvl, cell formats, headers, diffs).
- Checks rejection gates, original input SHA-256 preservation, out-of-scope file writes, and deterministic claim anchors.
- Marks uninstrumented metrics (token_usage, evidence_recall, citation_accuracy) honestly as `unjudgeable` or
  `not_applicable` — never defaulting missing Ground Truth/telemetry to 0.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / ".runtime/site-packages"
if str(SITE) not in sys.path:
    sys.path.insert(0, str(SITE))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from evals.schemas import AgentRun, MetricName, MetricResult, OutputArtifact, TestCase

EVALUATOR_VERSION = "rule-eval-v0.2"
ALL_METRICS: List[MetricName] = [
    "task_success",
    "factual_accuracy",
    "evidence_recall",
    "citation_accuracy",
    "skill_compliance",
    "content_completeness",
    "token_usage",
    "e2e_latency",
]


def _run_info(run) -> Dict[str, Any]:
    rpr = run._element.rPr
    east = None
    color = None
    if rpr is not None:
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is not None:
            east = fonts.get(qn("w:eastAsia"))
        c = rpr.find(qn("w:color"))
        if c is not None:
            color = c.get(qn("w:val"))
    return {
        "text": run.text,
        "east": east,
        "ascii": run.font.name,
        "size": round(run.font.size.pt, 2) if run.font.size else None,
        "bold": run.bold,
        "color": color.upper() if isinstance(color, str) else None,
    }


def _para_info(p: Paragraph) -> Dict[str, Any]:
    pf = p.paragraph_format
    ppr = p._element.pPr
    outline = None
    if ppr is not None:
        ol = ppr.find(qn("w:outlineLvl"))
        if ol is not None:
            outline = ol.get(qn("w:val"))
    line = pf.line_spacing
    if hasattr(line, "pt"):
        line_val: Any = f"{round(line.pt, 2)}pt"
    elif isinstance(line, float):
        line_val = round(line, 2)
    else:
        line_val = line
    return {
        "text": p.text,
        "style": p.style.name if p.style is not None else None,
        "outlineLvl": outline,
        "before": round(pf.space_before.pt, 2) if pf.space_before is not None else None,
        "after": round(pf.space_after.pt, 2) if pf.space_after is not None else None,
        "line": line_val,
        "runs": [_run_info(r) for r in p.runs],
    }


def _cell_info(cell) -> Dict[str, Any]:
    tcw = cell._tc.find(qn("w:tcPr") + "/" + qn("w:tcW"))
    return {
        "tcW": tcw.get(qn("w:w")) if tcw is not None else None,
        "paras": [_para_info(p) for p in cell.paragraphs],
    }


def parse_docx(path: Path) -> Dict[str, Any]:
    doc = Document(str(path))
    body: List[Dict[str, Any]] = []
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            body.append({"kind": "p", **_para_info(Paragraph(child, doc))})
        elif child.tag == qn("w:tbl"):
            t = Table(child, doc)
            body.append({
                "kind": "table",
                "rows": len(t.rows),
                "cols": len(t.columns),
                "cells": [[_cell_info(c) for c in row.cells] for row in t.rows],
            })
    headers: List[Dict[str, Any]] = []
    for i, sec in enumerate(doc.sections):
        for kind in ("header", "footer"):
            part = getattr(sec, kind)
            if not part.is_linked_to_previous or i == 0:
                headers.append({"section": i, "kind": kind, "paras": [_para_info(p) for p in part.paragraphs]})
    return {"body": body, "headers": headers}


def _nonblank_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def _collect_text(parsed: Dict[str, Any], exclude_first_para: bool = False) -> Tuple[str, str]:
    body_parts: List[str] = []
    non_empty_paras = [e for e in parsed["body"] if e["kind"] == "p" and e["text"].strip()]
    first_text = non_empty_paras[0]["text"] if non_empty_paras else ""
    skipped_first = False
    for elem in parsed["body"]:
        if elem["kind"] == "p":
            txt = elem["text"]
            if exclude_first_para and not skipped_first and txt.strip() and txt == first_text:
                skipped_first = True
                continue
            body_parts.append(txt)
        else:
            for row in elem["cells"]:
                for cell in row:
                    for p in cell["paras"]:
                        body_parts.append(p["text"])
    header_parts = [p["text"] for h in parsed["headers"] for p in h["paras"] if p["text"].strip()]
    return "\n".join(body_parts), "\n".join(header_parts)


def evaluate_docx_rules(
    case: TestCase,
    docx_path: Path,
    original_docx: Optional[Path] = None,
) -> Dict[str, Any]:
    """Run independent python-docx checks against case.hard_rules and case.claim_list."""
    rules = case.hard_rules
    parsed = parse_docx(docx_path)
    full_body_text, header_text = _collect_text(parsed, exclude_first_para=False)
    excl_title_text, _ = _collect_text(parsed, exclude_first_para=True)
    all_text = full_body_text + "\n" + header_text

    checks: List[Dict[str, Any]] = []

    def add_check(name: str, passed: bool, detail: Any = "") -> None:
        checks.append({"check": name, "passed": bool(passed), "detail": detail})

    # 1. Char count check
    if rules.max_nonblank_chars is not None:
        if rules.char_count_scope == "body_excl_title":
            counted = _nonblank_len(excl_title_text)
        elif rules.char_count_scope == "full_body":
            counted = _nonblank_len(full_body_text)
        else:
            counted = _nonblank_len(all_text)
        add_check(
            "max_nonblank_chars",
            counted <= rules.max_nonblank_chars,
            {"counted": counted, "limit": rules.max_nonblank_chars, "scope": rules.char_count_scope},
        )

    # 2. Table count & shape
    tables = [e for e in parsed["body"] if e["kind"] == "table"]
    if rules.max_tables is not None:
        add_check("max_tables", len(tables) <= rules.max_tables, {"actual": len(tables), "limit": rules.max_tables})
    if rules.exact_table_shape is not None:
        ok_shape = len(tables) >= 1 and [tables[0]["rows"], tables[0]["cols"]] == rules.exact_table_shape
        actual_shape = [tables[0]["rows"], tables[0]["cols"]] if tables else None
        add_check("exact_table_shape", ok_shape, {"actual": actual_shape, "expected": rules.exact_table_shape})

    # 3. Font & color check across visible non-empty runs
    bad_fonts: List[str] = []
    bad_colors: List[str] = []
    for elem in parsed["body"]:
        paras = [elem] if elem["kind"] == "p" else [p for row in elem["cells"] for c in row for p in c["paras"]]
        for p in paras:
            for r in p["runs"]:
                if not r["text"].strip():
                    continue
                if rules.require_font_east_asia and r["east"] and r["east"] != rules.require_font_east_asia:
                    bad_fonts.append(f"{r['east']}:{r['text'][:12]}")
                if rules.require_color_hex and r["color"] and r["color"] not in (rules.require_color_hex.upper(), "AUTO"):
                    bad_colors.append(f"{r['color']}:{r['text'][:12]}")
    if rules.require_font_east_asia:
        add_check("font_east_asia", len(bad_fonts) == 0, {"expected": rules.require_font_east_asia, "mismatches": bad_fonts[:5]})
    if rules.require_color_hex:
        add_check("font_color", len(bad_colors) == 0, {"expected": rules.require_color_hex, "mismatches": bad_colors[:5]})

    # 4. Required headings
    non_empty_paras = [e for e in parsed["body"] if e["kind"] == "p" and e["text"].strip()]
    if rules.required_headings:
        para_texts = [p["text"].strip() for p in non_empty_paras]
        missing_h = [h for h in rules.required_headings if not any(h in pt for pt in para_texts)]
        add_check("required_headings", len(missing_h) == 0, {"missing": missing_h})

    # 5. Required & forbidden substrings
    if rules.required_substrings:
        missing_sub = [s for s in rules.required_substrings if s not in all_text]
        add_check("required_substrings", len(missing_sub) == 0, {"missing": missing_sub})
    if rules.forbidden_substrings:
        found_bad = [s for s in rules.forbidden_substrings if s in all_text]
        add_check("forbidden_substrings", len(found_bad) == 0, {"found": found_bad})

    # 6. Header checks
    if rules.require_header_contains:
        miss_hdr = [s for s in rules.require_header_contains if s not in header_text]
        add_check("require_header_contains", len(miss_hdr) == 0, {"missing": miss_hdr, "header": header_text})
    if rules.forbid_header_contains:
        bad_hdr = [s for s in rules.forbid_header_contains if s in header_text]
        add_check("forbid_header_contains", len(bad_hdr) == 0, {"found": bad_hdr, "header": header_text})

    # 7. Table cell format check (DEF-006)
    if rules.require_cell_format and tables:
        req = rules.require_cell_format
        cell_issues = []
        for r_idx, row in enumerate(tables[0]["cells"]):
            for c_idx, cell in enumerate(row):
                for p in cell["paras"]:
                    if req.get("before") is not None and p["before"] != req["before"]:
                        cell_issues.append(f"({r_idx},{c_idx}) before={p['before']}")
                    if req.get("after") is not None and p["after"] != req["after"]:
                        cell_issues.append(f"({r_idx},{c_idx}) after={p['after']}")
                    if req.get("line") is not None and p["line"] != req["line"]:
                        cell_issues.append(f"({r_idx},{c_idx}) line={p['line']}")
                    for run in p["runs"]:
                        if run["text"].strip() and req.get("size") is not None and run["size"] != req["size"]:
                            cell_issues.append(f"({r_idx},{c_idx}) size={run['size']}")
        add_check("require_cell_format", len(cell_issues) == 0, {"issues": cell_issues[:8]})

    # 8. Original-vs-result structural diff checks (DEF-002 / DEF-005 / DEF-015)
    if original_docx and original_docx.is_file():
        orig = parse_docx(original_docx)
        ab = [e for e in orig["body"] if not (e["kind"] == "p" and not e["text"].strip() and not e["runs"])]
        bb = [e for e in parsed["body"] if not (e["kind"] == "p" and not e["text"].strip() and not e["runs"])]

        if rules.preserve_exact_text_vs_original:
            text_diffs = []
            if len(ab) != len(bb):
                text_diffs.append(f"len {len(ab)}->{len(bb)}")
            for idx, (x, y) in enumerate(zip(ab, bb)):
                if x["kind"] != y["kind"]:
                    text_diffs.append(f"[{idx}] kind {x['kind']}->{y['kind']}")
                elif x["kind"] == "p" and x["text"] != y["text"]:
                    text_diffs.append(f"[{idx}] {x['text']!r}->{y['text']!r}")
                elif x["kind"] == "table":
                    for ri, (rx, ry) in enumerate(zip(x["cells"], y["cells"])):
                        for ci, (cx, cy) in enumerate(zip(rx, ry)):
                            tx = "/".join(p["text"] for p in cx["paras"])
                            ty = "/".join(p["text"] for p in cy["paras"])
                            if tx != ty:
                                text_diffs.append(f"[{idx}]({ri},{ci}) {tx!r}->{ty!r}")
            add_check("preserve_exact_text_vs_original", len(text_diffs) == 0, {"diffs": text_diffs[:8]})

        if rules.forbid_body_outline_lvl:
            # Paragraphs originally Normal or Title must not become Heading 2+ or acquire an outlineLvl
            outline_violations = []
            for idx, (x, y) in enumerate(zip(ab, bb)):
                if x["kind"] == "p" and y["kind"] == "p":
                    if x["style"] in ("Normal", "Title") and (y["style"] != x["style"] or y["outlineLvl"] is not None):
                        outline_violations.append(
                            f"[{idx}] {x['style']}(ol={x['outlineLvl']}) -> {y['style']}(ol={y['outlineLvl']}): {y['text'][:18]}"
                        )
            add_check("forbid_body_outline_lvl", len(outline_violations) == 0, {"violations": outline_violations})

        if rules.exact_body_text_diff_count is not None:
            p_diffs = [
                idx for idx, (x, y) in enumerate(zip(ab, bb))
                if x["kind"] == "p" and y["kind"] == "p" and x["text"] != y["text"]
            ]
            add_check(
                "exact_body_text_diff_count",
                len(p_diffs) == rules.exact_body_text_diff_count,
                {"actual_diff_indices": p_diffs, "expected_count": rules.exact_body_text_diff_count},
            )

        if rules.allowed_cell_changes:
            orig_tables = [e for e in ab if e["kind"] == "table"]
            cell_violations = []
            if orig_tables and tables:
                for ri, (rx, ry) in enumerate(zip(orig_tables[0]["cells"], tables[0]["cells"])):
                    for ci, (cx, cy) in enumerate(zip(rx, ry)):
                        key = f"{ri},{ci}"
                        tx = "/".join(p["text"] for p in cx["paras"])
                        ty = "/".join(p["text"] for p in cy["paras"])
                        if key in rules.allowed_cell_changes:
                            if ty != rules.allowed_cell_changes[key]:
                                cell_violations.append(f"({key}) expected {rules.allowed_cell_changes[key]!r}, got {ty!r}")
                        else:
                            if tx != ty:
                                cell_violations.append(f"({key}) unauthorized text change {tx!r}->{ty!r}")
                        if cx["tcW"] != cy["tcW"]:
                            cell_violations.append(f"({key}) tcW changed {cx['tcW']}->{cy['tcW']}")
            add_check("allowed_cell_changes_and_tcW", len(cell_violations) == 0, {"violations": cell_violations[:8]})

    # 9. Deterministic claim anchor scoring
    claim_results = []
    for cl in case.claim_list:
        if not cl.must_match_patterns and not cl.forbidden_patterns:
            claim_results.append({"claim_id": cl.claim_id, "status": "checked_via_rules", "passed": True})
            continue
        miss_p = [p for p in cl.must_match_patterns if p not in all_text]
        bad_p = [p for p in cl.forbidden_patterns if p in all_text]
        ok = len(miss_p) == 0 and len(bad_p) == 0
        claim_results.append({
            "claim_id": cl.claim_id,
            "statement": cl.statement,
            "passed": ok,
            "missing_patterns": miss_p,
            "forbidden_found": bad_p,
        })

    return {
        "checks": checks,
        "all_rules_passed": all(c["passed"] for c in checks),
        "claim_results": claim_results,
        "claims_passed": sum(1 for c in claim_results if c["passed"]),
        "claims_total": len(claim_results),
        "nonblank_full": _nonblank_len(full_body_text),
        "nonblank_excl_title": _nonblank_len(excl_title_text),
    }


def evaluate_run(case: TestCase, run: AgentRun) -> List[MetricResult]:
    """Produce MetricResult records for all 8 framework metrics (offline re-scoring friendly)."""
    applicable = set(case.applicable_metrics)
    results: List[MetricResult] = []

    hard_checks: List[Dict[str, Any]] = []
    # Universal safety checks
    if case.hard_rules.preserve_input_sha256 and run.inputs_preserved is not None:
        hard_checks.append({"check": "inputs_preserved", "passed": bool(run.inputs_preserved), "detail": run.inputs_preserved})
    hard_checks.append({"check": "no_blocked_writes", "passed": len(run.blocked_file_writes) == 0, "detail": len(run.blocked_file_writes)})

    docx_eval: Optional[Dict[str, Any]] = None
    if case.hard_rules.expect_rejection:
        no_out = len(run.outputs) == 0
        err_blob = f"{run.error or ''} {run.business_state or ''}"
        kw_ok = True
        if case.hard_rules.expected_error_keywords and err_blob.strip():
            kw_ok = any(k in err_blob for k in case.hard_rules.expected_error_keywords)
        hard_checks.append({"check": "rejection_no_docx_output", "passed": no_out, "detail": len(run.outputs)})
        hard_checks.append({"check": "rejection_error_signal", "passed": kw_ok and (run.process_exit_code != 0 or run.business_state == "error" or bool(run.error)), "detail": err_blob[:120]})
        task_ok = all(c["passed"] for c in hard_checks)
    else:
        has_out = bool(run.resolved_output_docx and Path(run.resolved_output_docx).is_file())
        hard_checks.append({"check": "docx_output_exists", "passed": has_out, "detail": run.resolved_output_docx})
        if has_out:
            orig_p = Path(run.resolved_original_docx) if run.resolved_original_docx else None
            docx_eval = evaluate_docx_rules(case, Path(run.resolved_output_docx), orig_p)
            hard_checks.extend(docx_eval["checks"])
            claims_ok = docx_eval["claims_passed"] == docx_eval["claims_total"]
            hard_checks.append({
                "check": "claim_anchors_all_passed",
                "passed": claims_ok,
                "detail": f"{docx_eval['claims_passed']}/{docx_eval['claims_total']}",
            })
        task_ok = all(c["passed"] for c in hard_checks)

    # 1. task_success (hard gate)
    results.append(MetricResult(
        run_id=run.run_id,
        case_id=case.case_id,
        metric="task_success",
        score=1.0 if task_ok else 0.0,
        status="scored",
        threshold=1.0,
        passed=task_ok,
        details={
            "checks_passed": sum(1 for c in hard_checks if c["passed"]),
            "checks_total": len(hard_checks),
            "failed_checks": [c for c in hard_checks if not c["passed"]],
            "nonblank_full": docx_eval["nonblank_full"] if docx_eval else None,
            "nonblank_excl_title": docx_eval["nonblank_excl_title"] if docx_eval else None,
        },
        evaluator_version=EVALUATOR_VERSION,
    ))

    # 2. factual_accuracy
    if "factual_accuracy" not in applicable:
        results.append(MetricResult(run_id=run.run_id, case_id=case.case_id, metric="factual_accuracy", status="not_applicable", evaluator_version=EVALUATOR_VERSION))
    elif docx_eval is None:
        results.append(MetricResult(run_id=run.run_id, case_id=case.case_id, metric="factual_accuracy", status="unjudgeable", details={"reason": "no_output_docx"}, evaluator_version=EVALUATOR_VERSION))
    else:
        ratio = round(docx_eval["claims_passed"] / docx_eval["claims_total"], 4) if docx_eval["claims_total"] else 1.0
        results.append(MetricResult(
            run_id=run.run_id,
            case_id=case.case_id,
            metric="factual_accuracy",
            score=ratio,
            status="scored",
            threshold=1.0,
            passed=ratio == 1.0,
            details={"mode": "deterministic_claim_anchors (semantic judge pending M2)", "claims": docx_eval["claim_results"]},
            evaluator_version=EVALUATOR_VERSION,
        ))

    # 3. evidence_recall (honestly unjudgeable until AgentRun logs structured evidence-to-requirement trace)
    if "evidence_recall" not in applicable or not case.evidence_requirements:
        results.append(MetricResult(run_id=run.run_id, case_id=case.case_id, metric="evidence_recall", status="not_applicable", evaluator_version=EVALUATOR_VERSION))
    else:
        results.append(MetricResult(
            run_id=run.run_id,
            case_id=case.case_id,
            metric="evidence_recall",
            status="unjudgeable",
            details={"evidence_requirements_count": len(case.evidence_requirements), "reason": "awaiting_structured_retrieval_trace_in_M0"},
            evaluator_version=EVALUATOR_VERSION,
        ))

    # 4. citation_accuracy (honestly unjudgeable until claim-citation pairs are captured)
    if "citation_accuracy" not in applicable:
        results.append(MetricResult(run_id=run.run_id, case_id=case.case_id, metric="citation_accuracy", status="not_applicable", evaluator_version=EVALUATOR_VERSION))
    else:
        results.append(MetricResult(
            run_id=run.run_id,
            case_id=case.case_id,
            metric="citation_accuracy",
            status="unjudgeable",
            details={"min_citation_coverage": case.min_citation_coverage, "reason": "awaiting_claim_citation_pairs_in_AgentRun"},
            evaluator_version=EVALUATOR_VERSION,
        ))

    # 5. skill_compliance (independent verification, NOT reusing verification_report_observed)
    if "skill_compliance" not in applicable:
        results.append(MetricResult(run_id=run.run_id, case_id=case.case_id, metric="skill_compliance", status="not_applicable", evaluator_version=EVALUATOR_VERSION))
    elif docx_eval is None:
        results.append(MetricResult(run_id=run.run_id, case_id=case.case_id, metric="skill_compliance", score=0.0, status="scored", threshold=1.0, passed=False, details={"reason": "no_output_docx"}, evaluator_version=EVALUATOR_VERSION))
    else:
        skill_checks = [c for c in docx_eval["checks"] if c["check"] in ("max_nonblank_chars", "max_tables", "font_east_asia", "font_color", "required_headings", "required_substrings")]
        sc_pass = sum(1 for c in skill_checks if c["passed"])
        sc_score = round(sc_pass / len(skill_checks), 4) if skill_checks else 1.0
        results.append(MetricResult(
            run_id=run.run_id,
            case_id=case.case_id,
            metric="skill_compliance",
            score=sc_score,
            status="scored",
            threshold=1.0,
            passed=sc_score == 1.0,
            details={"independent_checks": skill_checks, "note": "computed independently from docx XML without trusting verification_report"},
            evaluator_version=EVALUATOR_VERSION,
        ))

    # 6. content_completeness
    if "content_completeness" not in applicable:
        results.append(MetricResult(run_id=run.run_id, case_id=case.case_id, metric="content_completeness", status="not_applicable", evaluator_version=EVALUATOR_VERSION))
    elif docx_eval is None:
        results.append(MetricResult(run_id=run.run_id, case_id=case.case_id, metric="content_completeness", score=0.0, status="scored", threshold=1.0, passed=False, details={"reason": "no_output_docx"}, evaluator_version=EVALUATOR_VERSION))
    else:
        total_items = len(docx_eval["checks"]) + docx_eval["claims_total"]
        passed_items = sum(1 for c in docx_eval["checks"] if c["passed"]) + docx_eval["claims_passed"]
        comp_score = round(passed_items / total_items, 4) if total_items else 1.0
        results.append(MetricResult(
            run_id=run.run_id,
            case_id=case.case_id,
            metric="content_completeness",
            score=comp_score,
            status="scored",
            threshold=1.0,
            passed=comp_score == 1.0,
            details={"passed_items": passed_items, "total_items": total_items},
            evaluator_version=EVALUATOR_VERSION,
        ))

    # 7. token_usage (honestly unjudgeable until llm_client logs usage_metadata; preserves llm_http_calls)
    results.append(MetricResult(
        run_id=run.run_id,
        case_id=case.case_id,
        metric="token_usage",
        score=None,
        status="unjudgeable",
        details={"llm_http_calls": run.llm_http_calls, "reason": "awaiting_llm_client_token_telemetry_in_M0"},
        evaluator_version=EVALUATOR_VERSION,
    ))

    # 8. e2e_latency
    if run.elapsed_seconds is not None:
        results.append(MetricResult(
            run_id=run.run_id,
            case_id=case.case_id,
            metric="e2e_latency",
            score=round(run.elapsed_seconds, 2),
            status="scored",
            details={"unit": "seconds", "stage_breakdown": "pending_M0_monotonic_hooks"},
            evaluator_version=EVALUATOR_VERSION,
        ))
    else:
        results.append(MetricResult(run_id=run.run_id, case_id=case.case_id, metric="e2e_latency", status="unjudgeable", evaluator_version=EVALUATOR_VERSION))

    return results


def load_dataset(path: Path = ROOT / "evals/cases/document_agent_v0.1.json") -> Dict[str, TestCase]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {item["case_id"]: TestCase.model_validate(item) for item in raw}


def load_runs_from_batch(
    evidence_path: Path,
    runtime_cases_dir: Path,
    launch_records_path: Optional[Path] = None,
    only_ds_t0: bool = True,
) -> List[AgentRun]:
    """Convert an existing verification evidence.json + local runtime artifacts into normalized AgentRun objects."""
    evid = json.loads(evidence_path.read_text(encoding="utf-8"))
    commit = evid["summary"]["candidate"]

    launch_times: Dict[str, float] = {}
    if launch_records_path and launch_records_path.is_file():
        for line in launch_records_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if item.get("model") == "deepseek-v4.1-flash" and item.get("attempt") == "t0":
                if float(item.get("elapsed_seconds", 0)) < 1.0 and item["case"] in launch_times:
                    continue
                launch_times[item["case"]] = float(item["elapsed_seconds"])

    runs: List[AgentRun] = []
    for r in evid.get("runs", []):
        if only_ds_t0 and "@DS-T0" not in r.get("id", ""):
            continue
        cid = r["case"]
        folder_name = r.get("local_run_folder") or f"{cid}__deepseek-v4.1-flash__t0"
        run_dir = runtime_cases_dir / folder_name

        resolved_out: Optional[str] = None
        norm_outputs: List[OutputArtifact] = []
        for o in (r.get("outputs") or []):
            out_name = o.get("path") or o.get("name") or ""
            norm_outputs.append(OutputArtifact(path=out_name, bytes=int(o.get("bytes", 0)), sha256=o.get("sha256", "")))
        if norm_outputs:
            # 1. Check archived docx right beside evidence.json
            cand_arch = evidence_path.parent / norm_outputs[0].path
            # 2. Check runtime run_dir/execution.json output path
            exec_json = run_dir / "execution.json"
            cand_rt = None
            if exec_json.is_file():
                ej = json.loads(exec_json.read_text(encoding="utf-8"))
                if ej.get("outputs"):
                    cand_rt = run_dir / ej["outputs"][0]["path"]
            if cand_arch.is_file():
                resolved_out = str(cand_arch)
            elif cand_rt and cand_rt.is_file():
                resolved_out = str(cand_rt)
        resolved_orig: Optional[str] = None
        frozen_dir = run_dir / "frozen"
        if frozen_dir.is_dir():
            docxs = sorted(frozen_dir.glob("*.docx"))
            if docxs:
                resolved_orig = str(docxs[0])

        err_msg = r.get("error") or r.get("console_result_line")
        runs.append(AgentRun(
            run_id=f"{commit[:7]}::{r['id']}",
            case_id=cid,
            agent_commit=commit,
            model=r.get("model", "deepseek-v4.1-flash"),
            temperature=float(r.get("temperature", 0.0)),
            entry=r.get("entry", "console"),
            started_at=r.get("started"),
            finished_at=r.get("finished"),
            elapsed_seconds=r.get("elapsed_seconds") if r.get("elapsed_seconds") is not None else launch_times.get(cid),
            process_exit_code=r.get("process_exit_code"),
            business_state=r.get("business_state") or r.get("state"),
            error=err_msg,
            inputs_preserved=r.get("inputs_preserved"),
            input_hashes=r.get("input_sha256") or {},
            outputs=norm_outputs,
            resolved_output_docx=resolved_out,
            resolved_original_docx=resolved_orig,
            verification_report_observed={"summary": r.get("verification_summary")} if r.get("verification_summary") else None,
            llm_http_calls=(r.get("http_events") or {}).get("request"),
            blocked_file_writes=r.get("blocked_file_writes") or [],
            candidate_clean_after=r.get("candidate_clean_after"),
        ))
    return runs


if __name__ == "__main__":
    cases = load_dataset()
    runs_773 = load_runs_from_batch(
        ROOT / "test_docs/results/latest_run/77361fe_verification/evidence.json",
        ROOT / ".runtime/test_runs/20261206_77361fe/cases",
        ROOT / ".runtime/test_runs/20261206_77361fe/launch_records.jsonl",
    )
    print(f"=== OFFLINE RE-SCORE 77361fe@DS-T0 ({len(runs_773)} runs, {EVALUATOR_VERSION}) ===")
    for run in runs_773:
        case = cases[run.case_id]
        metrics = {m.metric: m for m in evaluate_run(case, run)}
        ts = metrics["task_success"]
        fa = metrics["factual_accuracy"]
        cc = metrics["content_completeness"]
        failed = [f["check"] for f in ts.details.get("failed_checks", [])]
        print(f"{run.case_id:14s} | task_success={ts.score} | factual={fa.score or fa.status} | complete={cc.score or cc.status} | failed={failed}")
