from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.models import PathwayStage


@dataclass(frozen=True)
class StageSpecification:
    stage: PathwayStage
    display_name: str
    target_day: int  # Target day within the NHS 28-day Faster Diagnosis Standard
    mandatory_fields: tuple[str, ...]
    field_labels: dict[str, str]
    next_stage: Optional[PathwayStage]
    patient_safe_label: str
    patient_safe_summary: str
    patient_safe_next_step: str


PATHWAY_ORDER: tuple[PathwayStage, ...] = (
    PathwayStage.REFERRAL,
    PathwayStage.TRIAGE,
    PathwayStage.INVESTIGATIONS,
    PathwayStage.MDT,
    PathwayStage.DIAGNOSIS_AND_PLAN,
)

# Synthetic NHS 28-day Faster Diagnosis Standard (FDS) milestone model
FDS_TARGET_DAYS = 28
FDS_WARNING_DAYS = 21  # Amber breach warning threshold

STAGE_SPECS: dict[PathwayStage, StageSpecification] = {
    PathwayStage.REFERRAL: StageSpecification(
        stage=PathwayStage.REFERRAL,
        display_name="1. Urgent Referral Received",
        target_day=3,
        mandatory_fields=(
            "referral_date",
            "suspected_tumour_stream",
            "referring_clinician_role",
            "presenting_symptoms",
            "ecog_performance_status",
        ),
        field_labels={
            "referral_date": "Referral date",
            "suspected_tumour_stream": "Suspected tumour stream",
            "referring_clinician_role": "Referring clinician role",
            "presenting_symptoms": "Presenting symptoms summary",
            "ecog_performance_status": "ECOG performance status (0-4)",
        },
        next_stage=PathwayStage.TRIAGE,
        patient_safe_label="Referral Received",
        patient_safe_summary=(
            "Your hospital team has received your referral and is reviewing "
            "the information sent by your clinician."
        ),
        patient_safe_next_step=(
            "A specialist clinician will review your referral to plan the "
            "most appropriate initial tests."
        ),
    ),
    PathwayStage.TRIAGE: StageSpecification(
        stage=PathwayStage.TRIAGE,
        display_name="2. Clinical Triage & Safety Screen",
        target_day=5,
        mandatory_fields=(
            "triage_date",
            "triage_clinician_confirmed",
            "initial_bloods_done",
            "imaging_requested",
            "red_flag_screen_completed",
        ),
        field_labels={
            "triage_date": "Triage date",
            "triage_clinician_confirmed": "Triage clinician confirmation",
            "initial_bloods_done": "Baseline bloods status",
            "imaging_requested": "Diagnostic imaging request",
            "red_flag_screen_completed": "Acute oncology red-flag screen",
        },
        next_stage=PathwayStage.INVESTIGATIONS,
        patient_safe_label="Initial Clinical Review Complete",
        patient_safe_summary=(
            "A specialist clinician has reviewed your referral and arranged "
            "the tests needed to investigate your symptoms."
        ),
        patient_safe_next_step=(
            "You will be contacted with appointment details for your scans "
            "or tests."
        ),
    ),
    PathwayStage.INVESTIGATIONS: StageSpecification(
        stage=PathwayStage.INVESTIGATIONS,
        display_name="3. Diagnostic Imaging & Tissue Sampling",
        target_day=14,
        mandatory_fields=(
            "imaging_report_status",
            "biopsy_status",
            "histopathology_confirmed",
            "staging_complete",
        ),
        field_labels={
            "imaging_report_status": "Imaging report status",
            "biopsy_status": "Tissue biopsy status",
            "histopathology_confirmed": "Histopathology confirmation",
            "staging_complete": "Diagnostic staging status",
        },
        next_stage=PathwayStage.MDT,
        patient_safe_label="Tests & Scans Underway / Being Reviewed",
        patient_safe_summary=(
            "Your diagnostic scans and tests are being completed and checked "
            "by the specialist reporting teams."
        ),
        patient_safe_next_step=(
            "Once all results are ready, your case will be reviewed by a "
            "multidisciplinary team of specialists."
        ),
    ),
    PathwayStage.MDT: StageSpecification(
        stage=PathwayStage.MDT,
        display_name="4. Multidisciplinary Team (MDT) Review",
        target_day=21,
        mandatory_fields=(
            "mdt_date",
            "mdt_outcome_recorded",
            "quorate_mdt_confirmed",
            "treatment_intent_or_next_step",
        ),
        field_labels={
            "mdt_date": "MDT meeting date",
            "mdt_outcome_recorded": "MDT outcome recorded",
            "quorate_mdt_confirmed": "Quorate MDT confirmation",
            "treatment_intent_or_next_step": "Agreed next clinical step",
        },
        next_stage=PathwayStage.DIAGNOSIS_AND_PLAN,
        patient_safe_label="Specialist Team Review Complete",
        patient_safe_summary=(
            "Your test results have been reviewed together by the specialist "
            "multidisciplinary team."
        ),
        patient_safe_next_step=(
            "Your clinician will arrange an appointment to discuss the "
            "findings and next steps with you clearly."
        ),
    ),
    PathwayStage.DIAGNOSIS_AND_PLAN: StageSpecification(
        stage=PathwayStage.DIAGNOSIS_AND_PLAN,
        display_name="5. Diagnosis Communicated & Plan Agreed",
        target_day=28,
        mandatory_fields=(
            "diagnosis_communicated_date",
            "communication_method",
            "clinical_nurse_specialist_assigned",
            "management_plan_documented",
        ),
        field_labels={
            "diagnosis_communicated_date": "Date diagnosis communicated",
            "communication_method": "How outcome was communicated",
            "clinical_nurse_specialist_assigned": "Key worker / CNS assigned",
            "management_plan_documented": "Management plan documented",
        },
        next_stage=None,
        patient_safe_label="Results Discussed & Care Plan Agreed",
        patient_safe_summary=(
            "Your specialist team has discussed your results with you and "
            "documented your agreed next steps."
        ),
        patient_safe_next_step=(
            "Please contact your Clinical Nurse Specialist or clinic team if "
            "you have any questions about your plan."
        ),
    ),
}

# Acute oncology emergency / red-flag terms that MUST trigger immediate HITL pause
ACUTE_ONCOLOGY_RED_FLAGS: dict[str, str] = {
    "mscc": "Suspected Metastatic Spinal Cord Compression (MSCC) — urgent acute oncology review required.",
    "cord compression": "Suspected spinal cord compression — urgent acute oncology review required.",
    "neutropenic sepsis": "Suspected neutropenic sepsis — immediate acute oncology escalation required.",
    "febrile neutropenia": "Suspected febrile neutropenia — immediate acute oncology escalation required.",
    "svc obstruction": "Suspected Superior Vena Cava (SVC) obstruction — urgent clinical assessment required.",
    "superior vena cava": "Suspected Superior Vena Cava (SVC) obstruction — urgent clinical assessment required.",
    "stridor": "Airway compromise / stridor noted — urgent senior clinical review required.",
    "severe hypercalcaemia": "Suspected severe hypercalcaemia — urgent acute oncology management required.",
    "cauda equina": "Suspected cauda equina symptoms — urgent neurosurgical/oncology assessment required.",
}

# Values treated as incomplete / unresolved if found inside a mandatory field
INCOMPLETE_FIELD_VALUES: set[str] = {
    "",
    "none",
    "null",
    "n/a",
    "na",
    "pending",
    "tbc",
    "unknown",
    "missing",
    "awaiting",
    "not done",
    "incomplete",
    "false",
}

# Uncertainty threshold above which the AI reviewer forces HITL pause
UNCERTAINTY_HITL_THRESHOLD = 0.35
