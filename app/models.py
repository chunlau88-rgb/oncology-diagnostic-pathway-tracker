from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field, computed_field

from app.waiting_time import WaitingTimeSnapshot, assess_demo_wait


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class PathwayStage(str, Enum):
    REFERRAL = "referral"
    TRIAGE = "triage"
    INVESTIGATIONS = "investigations"
    MDT = "mdt"
    DIAGNOSIS_AND_PLAN = "diagnosis_and_plan"


class WorkflowStatus(str, Enum):
    ACTIVE = "active"
    PAUSED_FOR_HITL = "paused_for_hitl"
    READY_TO_ADVANCE = "ready_to_advance"
    COMPLETED = "completed"


class OperatingScope(str, Enum):
    """Prototype operating modes.

    - admin_only: Administrative completeness, date integrity and synthetic waiting-time checks.
    - clinical_assist_research: Adds acute oncology red-flag text screening and AI
      ambiguity scoring (potential SaMD boundary — for research/validation testing only).
    """

    ADMIN_ONLY = "admin_only"
    CLINICAL_ASSIST_RESEARCH = "clinical_assist_research"


class FlagSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    HIGH_RISK = "high_risk"
    CRITICAL_RED_FLAG = "critical_red_flag"


class FlagSource(str, Enum):
    DETERMINISTIC_RULE = "deterministic_rule"
    AI_REVIEWER = "ai_reviewer"


class HITLStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    HELD = "held"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class ValidationFlag(BaseModel):
    code: str
    severity: FlagSeverity
    source: FlagSource
    message: str
    field_name: Optional[str] = None
    can_auto_resolve: bool = False


class LoopTraceStep(BaseModel):
    pass_number: int
    agent: str
    action: str
    outcome: str
    flags_count: int = 0
    details: str = ""
    timestamp: str = Field(default_factory=utc_now_iso)


class PatientSafeUpdate(BaseModel):
    stage: PathwayStage
    stage_label: str
    summary: str
    next_step: str
    approved_by: Optional[str] = None
    approved_at: Optional[str] = None
    published: bool = False


class HITLReviewItem(BaseModel):
    review_id: str
    patient_id: str
    # Records written before scope was stored used the original research behaviour.
    operating_scope: OperatingScope = OperatingScope.CLINICAL_ASSIST_RESEARCH
    draft_version: int = 1  # Legacy drafts may describe the proposed next stage.
    current_stage: PathwayStage
    proposed_next_stage: Optional[PathwayStage] = None
    prompt_message: str = "Review these flagged items before finalizing."
    status: HITLStatus = HITLStatus.PENDING
    flags: list[ValidationFlag] = Field(default_factory=list)
    uncertainty_score: float = 0.0
    loop_passes_run: int = 0
    loop_trace: list[LoopTraceStep] = Field(default_factory=list)
    draft_patient_update: PatientSafeUpdate
    created_at: str = Field(default_factory=utc_now_iso)
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[str] = None
    clinician_comment: Optional[str] = None
    patient_update_published: bool = False


class SyntheticPatient(BaseModel):
    """Strictly synthetic, non-identifiable patient record for testing and learning."""

    patient_id: str
    case_label: str
    scenario_tag: str = "custom"
    suspected_tumour_stream: str
    referral_date: str  # YYYY-MM-DD
    days_on_pathway: int | None = None
    current_stage: PathwayStage = PathwayStage.REFERRAL
    workflow_status: WorkflowStatus = WorkflowStatus.ACTIVE
    stage_data: dict[str, Any] = Field(default_factory=dict)
    clinician_notes: str = ""
    # Simulated secondary hospital feed records (e.g., delayed PACS/LIMS result)
    # that the self-correcting loop can attempt to reconcile before escalating.
    secondary_feed_records: dict[str, Any] = Field(default_factory=dict)
    published_patient_update: Optional[PatientSafeUpdate] = None
    last_uncertainty_score: float = 0.0
    last_flags: list[ValidationFlag] = Field(default_factory=list)
    last_loop_trace: list[LoopTraceStep] = Field(default_factory=list)
    updated_at: str = Field(default_factory=utc_now_iso)

    @computed_field
    @property
    def waiting_time(self) -> WaitingTimeSnapshot:
        return assess_demo_wait(
            self.referral_date,
            self.days_on_pathway,
            self.stage_data.get("diagnosis_communicated_date"),
            self.workflow_status == WorkflowStatus.COMPLETED,
        )


class AuditEntry(BaseModel):
    entry_id: str
    patient_id: str
    actor: str
    event_type: str
    summary: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(default_factory=utc_now_iso)


class HITLDecisionRequest(BaseModel):
    clinician_name: str = Field(..., min_length=2, max_length=100)
    decision: str = Field(..., pattern="^(approve|hold|reject)$")
    clinician_comment: str = ""
    advance_stage: bool = True
    publish_patient_update: bool = False
    edited_patient_summary: Optional[str] = None
    edited_patient_next_step: Optional[str] = None
    resolved_field_updates: dict[str, Any] = Field(default_factory=dict)


class BatchEvaluateRequest(BaseModel):
    patient_ids: Optional[list[str]] = None
    max_loops: int = Field(default=3, ge=1, le=5)
    operating_scope: OperatingScope = OperatingScope.ADMIN_ONLY


class CSVImportRequest(BaseModel):
    csv_text: str = Field(..., min_length=1)
    auto_evaluate: bool = True
    operating_scope: OperatingScope = OperatingScope.ADMIN_ONLY
    max_loops: int = Field(default=3, ge=1, le=5)

