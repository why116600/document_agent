"""Core Pydantic v2 data contracts aligned with the Enterprise Agent General Evaluation Framework.

Four core objects:
1. TestCase   — frozen task spec, 4-dimension tags, claim_list, evidence_requirements, hard_rules, applicable metrics
2. AgentRun   — raw execution trace, outputs, latencies, tool/HTTP call stats (never mutates original record)
3. MetricResult — single metric score, explicit status (scored / not_applicable / unjudgeable / error), evidence details
4. RunManifest — immutable experiment protocol, dataset hash, agent commit, model/temperature, evaluator version
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

TaskMode = Literal["新建", "改写", "局部修改", "格式", "问答"]
MechanismDep = Literal["Skill", "检索", "验收", "生成策略", "检索+生成约束", "检索+验收", "Skill+检索+验收"]
Difficulty = Literal["单点", "多点", "冲突", "长文"]
EvidenceCondition = Literal["充足", "不足", "冲突", "无外部证据"]
MetricStatus = Literal["scored", "not_applicable", "unjudgeable", "error"]
MetricName = Literal[
    "task_success",
    "factual_accuracy",
    "evidence_recall",
    "citation_accuracy",
    "skill_compliance",
    "content_completeness",
    "token_usage",
    "e2e_latency",
]


class InputArtifact(BaseModel):
    path: str = Field(..., description="Repository-relative or fixture-relative file path")
    sha256: str = Field(..., min_length=64, max_length=64, description="Frozen SHA-256 digest before run")
    role: Literal["reference", "target_docx", "distractor", "skill_bundle", "kg_fixture"] = "reference"


class CaseTags(BaseModel):
    """Four mandatory pre-run stratification tags (never backfilled after seeing results)."""
    task_mode: TaskMode
    mechanism: MechanismDep
    difficulty: Difficulty
    evidence_condition: EvidenceCondition


class ClaimItem(BaseModel):
    claim_id: str
    statement: str
    required: bool = True
    must_match_patterns: List[str] = Field(default_factory=list, description="Deterministic regex/substring anchors")
    forbidden_patterns: List[str] = Field(default_factory=list, description="Patterns that falsify or violate this claim")


class EvidenceRequirement(BaseModel):
    evidence_id: str
    claim_id: str
    source_name: str
    required_locator: str = Field(..., description="Section, field, or key fact required from source")
    acceptable_equivalent: str = ""


class HardRules(BaseModel):
    """Independent deterministic acceptance checks computed directly on output artifacts (never trusts verification_report)."""
    expect_docx_output: bool = True
    expect_rejection: bool = False
    expected_error_keywords: List[str] = Field(default_factory=list)
    max_nonblank_chars: Optional[int] = None
    char_count_scope: Literal["body_excl_title", "full_body", "all"] = "body_excl_title"
    max_tables: Optional[int] = None
    exact_table_shape: Optional[List[int]] = None  # [rows, cols]
    require_font_east_asia: Optional[str] = "宋体"
    require_color_hex: Optional[str] = "000000"
    preserve_input_sha256: bool = True
    required_substrings: List[str] = Field(default_factory=list)
    forbidden_substrings: List[str] = Field(default_factory=list)
    required_headings: List[str] = Field(default_factory=list)
    forbid_body_outline_lvl: bool = False
    preserve_exact_text_vs_original: bool = False
    allowed_cell_changes: Dict[str, str] = Field(
        default_factory=dict,
        description="Map of 'row,col' -> expected text when only specific table cells may change",
    )
    exact_body_text_diff_count: Optional[int] = None
    require_cell_format: Optional[Dict[str, Any]] = None  # e.g. {"size": 12.0, "before": 0.0, "after": 6.0, "line": 1.5}
    require_header_contains: List[str] = Field(default_factory=list)
    forbid_header_contains: List[str] = Field(default_factory=list)


class TestCase(BaseModel):
    __test__ = False
    case_id: str
    title: str
    dataset_version: str = "v0.1"
    tier: Literal["core", "smoke_and_core", "extended"] = "core"
    is_smoke: bool = False
    related_plan_ids: List[str] = Field(default_factory=list)
    related_defects: List[str] = Field(default_factory=list)
    entry: Literal["console", "skill_cli"] = "console"
    skill_id: Optional[str] = None
    tags: CaseTags
    request_text: str
    inputs: List[InputArtifact] = Field(default_factory=list)
    claim_list: List[ClaimItem] = Field(default_factory=list)
    evidence_requirements: List[EvidenceRequirement] = Field(default_factory=list)
    hard_rules: HardRules = Field(default_factory=HardRules)
    applicable_metrics: List[MetricName] = Field(default_factory=list)
    min_citation_coverage: Optional[float] = None
    notes: str = ""


class OutputArtifact(BaseModel):
    path: str
    bytes: int
    sha256: str


class AgentRun(BaseModel):
    """Normalized execution trajectory record (supports offline re-scoring without re-running the Agent)."""
    run_id: str
    parent_run_id: Optional[str] = None
    case_id: str
    agent_commit: str
    model: str
    temperature: float
    entry: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    elapsed_seconds: Optional[float] = None
    process_exit_code: Optional[int] = None
    business_state: Optional[str] = None
    error: Optional[str] = None
    inputs_preserved: Optional[bool] = None
    input_hashes: Dict[str, str] = Field(default_factory=dict)
    outputs: List[OutputArtifact] = Field(default_factory=list)
    resolved_output_docx: Optional[str] = None
    resolved_original_docx: Optional[str] = None
    skill_trace: Optional[Dict[str, Any]] = None
    retrieval_trace: Optional[Dict[str, Any]] = None
    citations: List[Dict[str, Any]] = Field(default_factory=list)
    claim_citations: List[Dict[str, Any]] = Field(default_factory=list)
    verification_report_observed: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Observed agent self-check trace only — NEVER used as evaluator ground truth.",
    )
    llm_http_calls: Optional[int] = None
    token_usage: Optional[Dict[str, int]] = None
    stage_latencies_s: Dict[str, float] = Field(default_factory=dict)
    blocked_file_writes: List[Dict[str, Any]] = Field(default_factory=list)
    candidate_clean_after: Optional[bool] = None


class MetricResult(BaseModel):
    run_id: str
    case_id: str
    metric: MetricName
    score: Optional[float] = None
    status: MetricStatus
    threshold: Optional[float] = None
    passed: Optional[bool] = None
    details: Dict[str, Any] = Field(default_factory=dict)
    evaluator_version: str


class RunManifest(BaseModel):
    manifest_id: str
    created_at: str
    dataset_version: str
    dataset_sha256: str
    agent_commit: str
    develop_base: Optional[str] = None
    model: str
    temperature: float
    endpoint: str = "https://www.workbuddy.cn/v2"
    graph_backend_snapshot: Optional[str] = None
    evaluator_version: str
    judge_version: Optional[str] = None
    case_order: List[str] = Field(default_factory=list)
    concurrency: int = 1
    offline_checks_summary: Optional[str] = None
    notes: str = ""
