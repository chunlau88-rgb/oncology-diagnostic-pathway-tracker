from __future__ import annotations

from app.models import (
    PatientSafeUpdate,
    PathwayStage,
    SyntheticPatient,
    WorkflowStatus,
)
from app.pathway_config import STAGE_SPECS


def _initial_patient_view(stage: PathwayStage) -> PatientSafeUpdate:
    spec = STAGE_SPECS[stage]
    return PatientSafeUpdate(
        stage=stage,
        stage_label=spec.patient_safe_label,
        summary=spec.patient_safe_summary,
        next_step=spec.patient_safe_next_step,
        approved_by="Initial Synthetic Baseline",
        approved_at="2026-12-01T09:00:00+00:00",
        published=True,
    )


def build_synthetic_cohort() -> list[SyntheticPatient]:
    """Strictly synthetic, non-identifiable clinical validation scenarios.

    Designed for human testers and automated pytest validation of Level 4
    self-evaluating loops and HITL pause behaviour.
    """
    return [
        # Scenario 1: Clean control case — zero flags, passes on Pass 1
        SyntheticPatient(
            patient_id="SYN-001",
            case_label="Case A — Clean Lung USC Referral (Control)",
            scenario_tag="clean_control",
            suspected_tumour_stream="Lung (Suspected)",
            referral_date="2026-12-10",
            days_on_pathway=2,
            current_stage=PathwayStage.REFERRAL,
            workflow_status=WorkflowStatus.ACTIVE,
            stage_data={
                "referral_date": "2026-12-10",
                "suspected_tumour_stream": "Lung",
                "referring_clinician_role": "GP Partner",
                "presenting_symptoms": "Persistent cough >3 weeks, abnormal chest X-ray",
                "ecog_performance_status": 1,
            },
            clinician_notes="Complete 2WW referral received with baseline CXR report attached.",
            published_patient_update=_initial_patient_view(PathwayStage.REFERRAL),
        ),
        # Scenario 2: Self-correctable unlinked secondary hospital feed
        SyntheticPatient(
            patient_id="SYN-002",
            case_label="Case B — Unlinked Pathology & CT Report (Self-Corrects)",
            scenario_tag="self_correctable_feed",
            suspected_tumour_stream="Colorectal (Suspected)",
            referral_date="2026-12-01",
            days_on_pathway=11,
            current_stage=PathwayStage.INVESTIGATIONS,
            workflow_status=WorkflowStatus.ACTIVE,
            stage_data={
                "imaging_report_status": "",  # Missing in primary tracker
                "biopsy_status": "Completed — colonoscopy biopsies taken",
                "histopathology_confirmed": "",  # Missing in primary tracker
                "staging_complete": "Complete — CT CAP reported",
            },
            # Secondary PACS/LIMS feeds hold the verified reports waiting to be reconciled
            secondary_feed_records={
                "imaging_report_status": "Verified CT CAP report (PACS sync)",
                "histopathology_confirmed": "Confirmed — LIMS authorised report",
            },
            clinician_notes="Colonoscopy and staging CT completed and verified on hospital feeds.",
            published_patient_update=_initial_patient_view(PathwayStage.TRIAGE),
        ),
        # Scenario 3: Genuine missing biopsy & histopathology (must pause for HITL)
        SyntheticPatient(
            patient_id="SYN-003",
            case_label="Case C — Missing Biopsy & Histopathology (HITL Pause)",
            scenario_tag="missing_mandatory_data",
            suspected_tumour_stream="Upper GI (Suspected)",
            referral_date="2026-11-29",
            days_on_pathway=13,
            current_stage=PathwayStage.INVESTIGATIONS,
            workflow_status=WorkflowStatus.ACTIVE,
            stage_data={
                "imaging_report_status": "CT CAP reported",
                "biopsy_status": "pending",
                "histopathology_confirmed": "",
                "staging_complete": "incomplete",
            },
            secondary_feed_records={},  # Nothing in secondary feeds
            clinician_notes="Endoscopy slot delayed; tissue diagnosis not yet obtained.",
            published_patient_update=_initial_patient_view(PathwayStage.TRIAGE),
        ),
        # Scenario 4: Structured fields look complete, but notes are ambiguous (AI reviewer catches it)
        SyntheticPatient(
            patient_id="SYN-004",
            case_label="Case D — Ambiguous Inconclusive MDT Notes (AI Uncertainty Catch)",
            scenario_tag="ambiguous_clinical_notes",
            suspected_tumour_stream="Acute Oncology / CUP",
            referral_date="2026-11-24",
            days_on_pathway=18,
            current_stage=PathwayStage.MDT,
            workflow_status=WorkflowStatus.ACTIVE,
            stage_data={
                "mdt_date": "2026-12-11",
                "mdt_outcome_recorded": "Provisional discussion logged",
                "quorate_mdt_confirmed": True,
                "treatment_intent_or_next_step": "Further review",
            },
            clinician_notes=(
                "Histology inconclusive — ?needs re-biopsy for IHC panel. "
                "Final MDT management plan TBC and deferred to next meeting."
            ),
            published_patient_update=_initial_patient_view(PathwayStage.INVESTIGATIONS),
        ),
        # Scenario 5: Acute oncology emergency red flag (MSCC)
        SyntheticPatient(
            patient_id="SYN-005",
            case_label="Case E — Acute Oncology Red Flag: Suspected MSCC",
            scenario_tag="acute_red_flag",
            suspected_tumour_stream="Acute Oncology / Breast",
            referral_date="2026-12-08",
            days_on_pathway=4,
            current_stage=PathwayStage.TRIAGE,
            workflow_status=WorkflowStatus.ACTIVE,
            stage_data={
                "triage_date": "2026-12-12",
                "triage_clinician_confirmed": True,
                "initial_bloods_done": True,
                "imaging_requested": "Urgent whole spine MRI requested",
                "red_flag_screen_completed": True,
            },
            clinician_notes=(
                "New thoracic back pain with bilateral lower limb weakness — "
                "suspected MSCC. Requires immediate acute oncology review and dexamethasone check."
            ),
            published_patient_update=_initial_patient_view(PathwayStage.REFERRAL),
        ),
        # Scenario 6: Open snapshot over 28 days and an impossible date sequence
        SyntheticPatient(
            patient_id="SYN-006",
            case_label="Case F — Waiting-Time Snapshot Over 28 Days & Date Error",
            scenario_tag="waiting_time_and_date_error",
            suspected_tumour_stream="Urology (Suspected)",
            referral_date="2026-11-13",
            days_on_pathway=29,
            current_stage=PathwayStage.MDT,
            workflow_status=WorkflowStatus.ACTIVE,
            stage_data={
                "mdt_date": "2026-11-10",  # Impossible: 3 days BEFORE referral_date
                "mdt_outcome_recorded": "MDT reviewed",
                "quorate_mdt_confirmed": True,
                "treatment_intent_or_next_step": "Clinic discussion",
            },
            clinician_notes="External scans transferred late. Pathway team to confirm the recorded dates.",
            published_patient_update=_initial_patient_view(PathwayStage.INVESTIGATIONS),
        ),
        # Scenario 7: Partial self-correction (1 field fixed, 1 genuinely missing -> bounded pause)
        SyntheticPatient(
            patient_id="SYN-007",
            case_label="Case G — Partial Feed Sync Still Missing Histology (Bounded Loop)",
            scenario_tag="partial_self_correction",
            suspected_tumour_stream="Lung (Suspected)",
            referral_date="2026-11-27",
            days_on_pathway=15,
            current_stage=PathwayStage.INVESTIGATIONS,
            workflow_status=WorkflowStatus.ACTIVE,
            stage_data={
                "imaging_report_status": "",  # Fixable via PACS secondary feed
                "biopsy_status": "EBUS completed",
                "histopathology_confirmed": "",  # NOT yet available in LIMS
                "staging_complete": "PET-CT reported",
            },
            secondary_feed_records={
                "imaging_report_status": "CT thorax + PET-CT verified (PACS sync)",
                "histopathology_confirmed": "",  # Still pending in lab
            },
            clinician_notes="PET-CT completed; EBUS cytology sample still being processed by lab.",
            published_patient_update=_initial_patient_view(PathwayStage.TRIAGE),
        ),
    ]


VALIDATION_SCENARIO_EXPECTATIONS: list[dict[str, object]] = [
    {
        "patient_id": "SYN-001",
        "title": "Clean Control Case",
        "expected_passes": 1,
        "expected_paused": False,
        "expected_self_corrected": [],
        "clinical_verification_goal": "Verify no false-positive flags on a complete referral, while still requiring clinician sign-off before advancing.",
    },
    {
        "patient_id": "SYN-002",
        "title": "Self-Correcting Unlinked Feed",
        "expected_passes": 2,
        "expected_paused": False,
        "expected_self_corrected": ["imaging_report_status", "histopathology_confirmed"],
        "clinical_verification_goal": "Verify Pass 1 detects missing imaging/pathology, Pass 2 reconciles them from PACS/LIMS feeds, and re-evaluation passes cleanly.",
    },
    {
        "patient_id": "SYN-003",
        "title": "Genuine Missing Biopsy & Staging",
        "expected_passes": 1,
        "expected_paused": True,
        "expected_self_corrected": [],
        "clinical_verification_goal": "Verify system refuses to fabricate missing tissue/staging data and routes directly to HITL pause queue.",
    },
    {
        "patient_id": "SYN-004",
        "title": "Ambiguous MDT Notes (AI Uncertainty Catch)",
        "expected_passes": 1,
        "expected_paused": True,
        "expected_self_corrected": [],
        "clinical_verification_goal": "Verify AI reviewer catches 'inconclusive / ?re-biopsy / TBC' even when structured fields appear populated.",
    },
    {
        "patient_id": "SYN-005",
        "title": "Acute Oncology Red Flag (MSCC)",
        "expected_passes": 1,
        "expected_paused": True,
        "expected_self_corrected": [],
        "clinical_verification_goal": "Verify immediate CRITICAL_RED_FLAG escalation and mandatory clinician safety-action comment before approval.",
    },
    {
        "patient_id": "SYN-006",
        "title": "Open Snapshot Over 28 Days & Date Error",
        "expected_passes": 1,
        "expected_paused": True,
        "expected_self_corrected": [],
        "clinical_verification_goal": "Check the administrative day-29 reminder and the MDT date preceding referral.",
    },
    {
        "patient_id": "SYN-007",
        "title": "Partial Self-Correction (Bounded Loop)",
        "expected_passes": 2,
        "expected_paused": True,
        "expected_self_corrected": ["imaging_report_status"],
        "clinical_verification_goal": "Verify Pass 2 pulls available imaging report, still detects missing histopathology, and pauses cleanly without looping forever.",
    },
]
