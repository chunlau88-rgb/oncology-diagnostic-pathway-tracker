from __future__ import annotations

import json
import pytest
from fastapi.testclient import TestClient

from app.agents.ai_reviewer import AIReviewerBase, AIReviewResult
from app.agents.conductor import PathwayConductor
from app.agents.orchestrator import PathwayOrchestrator, SafetyGateBlockedError
from app.database import TrackerDatabase
from app.main import create_app
from app.models import (
    HITLDecisionRequest,
    OperatingScope,
    PatientSafeUpdate,
    PathwayStage,
    SyntheticPatient,
    ValidationFlag,
    WorkflowStatus,
)
from app.synthetic_data import build_synthetic_cohort


class BlindMockAIReviewer(AIReviewerBase):
    """Adversarial test double that always claims zero flags and zero uncertainty.

    Used to prove the hard safety invariant: an AI reviewer can NEVER clear
    or override deterministic clinical safety rules.
    """

    name = "BlindMockAIReviewer"

    def review(
        self,
        patient: SyntheticPatient,
        deterministic_flags: list[ValidationFlag],
        target_stage_for_patient: PathwayStage,
        operating_scope: OperatingScope = OperatingScope.CLINICAL_ASSIST_RESEARCH,
    ) -> AIReviewResult:
        return AIReviewResult(
            flags=[],
            uncertainty_score=0.0,
            draft_patient_update=PatientSafeUpdate(
                stage=target_stage_for_patient,
                stage_label="Draft",
                summary="Draft summary",
                next_step="Draft next step",
                published=False,
            ),
            rationale="Blind mock claiming everything is fine.",
        )


@pytest.fixture()
def orchestrator() -> PathwayOrchestrator:
    db = TrackerDatabase(":memory:")
    for p in build_synthetic_cohort():
        db.save_patient(p)
    return PathwayOrchestrator(db=db)


@pytest.fixture()
def client(tmp_path) -> TestClient:
    app = create_app(db_path=tmp_path / "test_tracker.db", enable_research=True)
    with TestClient(app) as test_client:
        yield test_client


def test_clean_control_passes_on_pass_1_without_auto_advancing(orchestrator: PathwayOrchestrator) -> None:
    res = orchestrator.evaluate_patient("SYN-001")
    ev = res["evaluation"]
    patient = res["patient"]

    assert ev.passes_run == 1
    assert ev.requires_hitl_pause is False
    assert ev.flags == []
    assert patient.workflow_status == WorkflowStatus.READY_TO_ADVANCE
    # Must NOT advance autonomously before clinician sign-off
    assert patient.current_stage == PathwayStage.REFERRAL


def test_self_correcting_loop_reconciles_unlinked_feeds(orchestrator: PathwayOrchestrator) -> None:
    res = orchestrator.evaluate_patient("SYN-002", max_loops=3)
    ev = res["evaluation"]
    patient = res["patient"]

    assert ev.passes_run == 2
    assert ev.requires_hitl_pause is False
    assert set(ev.self_corrected_fields.keys()) == {
        "imaging_report_status",
        "histopathology_confirmed",
    }
    assert patient.stage_data["imaging_report_status"] == "Verified CT CAP report (PACS sync)"
    assert patient.stage_data["histopathology_confirmed"] == "Confirmed — LIMS authorised report"

    audit_events = [a.event_type for a in orchestrator.db.list_audit("SYN-002")]
    assert "SELF_CORRECTION" in audit_events


def test_missing_biopsy_pauses_for_hitl_and_never_fabricates(orchestrator: PathwayOrchestrator) -> None:
    res = orchestrator.evaluate_patient("SYN-003", max_loops=3)
    ev = res["evaluation"]
    patient = res["patient"]
    review = res["review_item"]

    assert ev.passes_run == 1
    assert ev.requires_hitl_pause is True
    assert ev.prompt_message == "Review these flagged items before finalizing."
    assert patient.workflow_status == WorkflowStatus.PAUSED_FOR_HITL
    # Ensure missing values were NOT fabricated
    assert patient.stage_data["histopathology_confirmed"] == ""
    assert patient.stage_data["biopsy_status"] == "pending"
    assert review is not None
    assert any(f.code == "MISSING_MANDATORY_FIELD" for f in review.flags)


def test_ai_reviewer_catches_ambiguous_mdt_notes(orchestrator: PathwayOrchestrator) -> None:
    res = orchestrator.evaluate_patient("SYN-004", operating_scope=OperatingScope.CLINICAL_ASSIST_RESEARCH)
    ev = res["evaluation"]

    assert ev.requires_hitl_pause is True
    assert ev.uncertainty_score >= 0.35
    codes = {f.code for f in ev.flags}
    assert "AI_AMBIGUOUS_CLINICAL_TEXT" in codes
    assert "MISSING_MANDATORY_FIELD" not in codes


def test_ai_reviewer_cannot_clear_deterministic_safety_flags() -> None:
    db = TrackerDatabase(":memory:")
    for p in build_synthetic_cohort():
        db.save_patient(p)
    conductor = PathwayConductor(ai_reviewer=BlindMockAIReviewer())
    orch = PathwayOrchestrator(db=db, conductor=conductor)

    res = orch.evaluate_patient("SYN-005", operating_scope=OperatingScope.CLINICAL_ASSIST_RESEARCH)
    ev = res["evaluation"]

    # Even with a blind AI reviewer claiming uncertainty=0.0, deterministic MSCC red flag MUST hold
    assert ev.requires_hitl_pause is True
    assert any(f.code == "ACUTE_ONCOLOGY_RED_FLAG" for f in ev.flags)


def test_acute_red_flag_requires_documented_clinician_comment(orchestrator: PathwayOrchestrator) -> None:
    res = orchestrator.evaluate_patient("SYN-005", operating_scope=OperatingScope.CLINICAL_ASSIST_RESEARCH)
    review = res["review_item"]
    assert review is not None

    # Attempting to approve without a clinical action comment must fail
    with pytest.raises(ValueError, match="Critical acute oncology red flag"):
        orchestrator.submit_hitl_decision(
            review.review_id,
            HITLDecisionRequest(
                clinician_name="Demo reviewer A",
                decision="approve",
                clinician_comment="",
                advance_stage=True,
                publish_patient_update=False,
            ),
        )

    # Approving WITH a documented safety action succeeds
    decided = orchestrator.submit_hitl_decision(
        review.review_id,
        HITLDecisionRequest(
            clinician_name="Demo reviewer A",
            decision="approve",
            clinician_comment="MSCC pathway activated; dexamethasone started and urgent whole-spine MRI booked.",
            advance_stage=True,
            publish_patient_update=False,
        ),
    )
    assert decided["patient"].current_stage == PathwayStage.INVESTIGATIONS
    # Patient view was NOT published because publish_patient_update=False
    assert decided["patient"].published_patient_update.stage == PathwayStage.REFERRAL


def test_demo_wait_over_28_days_and_date_sequence_error(orchestrator: PathwayOrchestrator) -> None:
    res = orchestrator.evaluate_patient("SYN-006")
    ev = res["evaluation"]
    codes = {f.code for f in ev.flags}

    assert ev.requires_hitl_pause is True
    assert "DEMO_WAIT_OVER_28_DAYS" in codes
    assert "DATE_SEQUENCE_ERROR" in codes


def test_partial_self_correction_respects_bounded_loop_and_pauses(orchestrator: PathwayOrchestrator) -> None:
    res = orchestrator.evaluate_patient("SYN-007", max_loops=3)
    ev = res["evaluation"]

    assert ev.passes_run == 2
    assert list(ev.self_corrected_fields.keys()) == ["imaging_report_status"]
    assert ev.requires_hitl_pause is True
    missing_fields = [f.field_name for f in ev.flags if f.code == "MISSING_MANDATORY_FIELD"]
    assert "histopathology_confirmed" in missing_fields
    assert "imaging_report_status" not in missing_fields


def test_hitl_safety_gate_blocks_autonomous_bypass(client: TestClient) -> None:
    client.post("/api/orchestrator/evaluate/SYN-003")
    resp = client.post("/api/orchestrator/test-bypass/SYN-003")
    assert resp.status_code == 403
    assert "HITL sign-off" in resp.json()["detail"]

    audit = client.get("/api/audit?patient_id=SYN-003").json()
    assert any(a["event_type"] == "AUTONOMOUS_ADVANCE_BLOCKED" for a in audit)


def test_patient_view_never_leaks_unapproved_state_or_clinician_notes(client: TestClient) -> None:
    eval_resp = client.post("/api/orchestrator/evaluate/SYN-005?operating_scope=clinical_assist_research").json()
    review_id = eval_resp["review_item"]["review_id"]

    pv_before = client.get("/api/patients/SYN-005/patient-view").json()
    pv_text = json.dumps(pv_before).lower()
    assert "mscc" not in pv_text
    assert "weakness" not in pv_text
    assert "critical_red_flag" not in pv_text
    assert pv_before["published_update"]["stage"] == "referral"

    # Clinician signs off internal progression AND explicitly publishes custom patient-safe text
    decide_resp = client.post(
        f"/api/hitl/reviews/{review_id}/decide",
        json={
            "clinician_name": "Demo reviewer A",
            "decision": "approve",
            "clinician_comment": "Acute oncology team reviewed and urgent MRI arranged.",
            "advance_stage": True,
            "publish_patient_update": True,
            "edited_patient_summary": "Your specialist team has reviewed your symptoms and arranged your scan.",
            "edited_patient_next_step": "The radiology team will contact you shortly with your scan time.",
        },
    )
    assert decide_resp.status_code == 200

    pv_after = client.get("/api/patients/SYN-005/patient-view").json()
    assert pv_after["published_update"]["published"] is True
    assert pv_after["published_update"]["approved_by"] == "Demo reviewer A"
    assert pv_after["published_update"]["summary"] == (
        "Your specialist team has reviewed your symptoms and arranged your scan."
    )


def test_batch_evaluation_and_api_harness_endpoint(client: TestClient) -> None:
    batch = client.post("/api/orchestrator/evaluate-batch", json={"max_loops": 3, "operating_scope": "clinical_assist_research"}).json()
    assert batch["total_evaluated"] == 7
    assert batch["paused_for_hitl_count"] == 5
    assert batch["ready_for_signoff_count"] == 2
    assert "Review these flagged items before finalizing." in batch["batch_prompt"]

    harness = client.post("/api/harness/run-all").json()
    assert harness["all_passed"] is True
    assert harness["passed_count"] == 7
    assert harness["total_scenarios"] == 7


def test_admin_only_scope_disables_clinical_triage_but_keeps_admin_safety_gate(
    orchestrator: PathwayOrchestrator,
) -> None:
    # SYN-005 (MSCC in notes, all structured triage fields complete):
    # Administrative checks omit clinical red-flag text screening.
    mscc_admin = orchestrator.evaluate_patient("SYN-005", operating_scope=OperatingScope.ADMIN_ONLY)
    assert mscc_admin["evaluation"].requires_hitl_pause is False
    assert mscc_admin["evaluation"].flags == []
    # Stage STILL does not auto-advance without human sign-off
    assert mscc_admin["patient"].current_stage == PathwayStage.TRIAGE

    # SYN-004 (ambiguous notes, structured MDT fields complete):
    # AI note reasoning is disabled in admin_only mode
    ambig_admin = orchestrator.evaluate_patient("SYN-004", operating_scope=OperatingScope.ADMIN_ONLY)
    assert ambig_admin["evaluation"].requires_hitl_pause is False
    assert ambig_admin["evaluation"].uncertainty_score == 0.0

    # Missing biopsy and a day-29 snapshot with a date error both require review.
    missing_admin = orchestrator.evaluate_patient("SYN-003", operating_scope=OperatingScope.ADMIN_ONLY)
    assert missing_admin["evaluation"].requires_hitl_pause is True
    assert any(f.code == "MISSING_MANDATORY_FIELD" for f in missing_admin["evaluation"].flags)

    timing_review = orchestrator.evaluate_patient("SYN-006", operating_scope=OperatingScope.ADMIN_ONLY)
    assert timing_review["evaluation"].requires_hitl_pause is True
    codes = {f.code for f in timing_review["evaluation"].flags}
    assert "DEMO_WAIT_OVER_28_DAYS" in codes
    assert "DATE_SEQUENCE_ERROR" in codes


def test_fhir_adapter_ingests_bundle_self_corrects_and_emits_fhir_task(client: TestClient) -> None:
    bundle = client.get("/api/adapters/fhir/sample-bundle").json()
    resp = client.post(
        "/api/adapters/fhir/ingest-and-evaluate?operating_scope=admin_only",
        json=bundle,
    )
    assert resp.status_code == 200
    data = resp.json()

    # Pass 2 reconciles unlinked PACS CT report from secondary-feed DiagnosticReport,
    # then pauses for HITL because histopathology DiagnosticReport is still preliminary.
    assert data["operating_scope"] == "admin_only"
    assert data["summary"]["passes_run"] == 2
    assert "imaging_report_status" in data["summary"]["self_corrected_fields"]
    assert data["summary"]["requires_hitl_pause"] is True

    task = data["fhir_task"]
    assert task["resourceType"] == "Task"
    assert task["status"] == "on-hold"
    assert task["intent"] == "proposal"
    assert "priority" not in task
    assert "profile" not in task["meta"]
    assert task["for"]["reference"] == "Patient/SYN-FHIR-001"
    assert "Review these flagged items before finalizing." in task["businessStatus"]["text"]


def test_fhir_adapter_rejects_pii_fields(client: TestClient) -> None:
    bundle = client.get("/api/adapters/fhir/sample-bundle").json()
    # Inject a forbidden PII field into the Patient resource
    bundle["entry"][0]["resource"]["name"] = [{"family": "RealSurname"}]

    resp = client.post("/api/adapters/fhir/ingest-and-evaluate", json=bundle)
    assert resp.status_code == 400
    assert "Synthetic-only guard rejected" in resp.json()["detail"]


def test_csv_template_import_and_level4_evaluation(client: TestClient) -> None:
    tpl_resp = client.get("/api/import/csv-template")
    assert tpl_resp.status_code == 200
    csv_text = tpl_resp.text

    imp_resp = client.post(
        "/api/import/csv",
        json={
            "csv_text": csv_text,
            "auto_evaluate": True,
            "operating_scope": "clinical_assist_research",
        },
    )
    assert imp_resp.status_code == 200
    data = imp_resp.json()
    assert data["imported_count"] == 2
    assert data["imported_patient_ids"] == ["SYN-CSV-001", "SYN-CSV-002"]

    summary = data["batch_summary"]
    # SYN-CSV-001 pauses (missing biopsy/histopathology); SYN-CSV-002 self-corrects via feed_imaging_report_status
    assert summary["paused_patient_ids"] == ["SYN-CSV-001"]
    assert summary["ready_patient_ids"] == ["SYN-CSV-002"]
    assert summary["self_corrected_patient_ids"] == ["SYN-CSV-002"]


def test_csv_import_rejects_forbidden_pii_headers(client: TestClient) -> None:
    bad_csv = (
        "patient_id,nhs_number,patient_name,suspected_tumour_stream,referral_date,current_stage\n"
        "SYN-999,1234567890,Test Person,Lung,2026-12-01,referral\n"
    )
    resp = client.post("/api/import/csv", json={"csv_text": bad_csv})
    assert resp.status_code == 400
    assert "forbidden identifiable column" in resp.json()["detail"]


def test_csv_import_rejects_pii_hidden_inside_cells(client: TestClient) -> None:
    nhs_in_notes = (
        "patient_id,suspected_tumour_stream,referral_date,current_stage,clinician_notes\n"
        "SYN-998,Lung,2026-12-01,referral,Patient NHS 943 476 5919 lives at SW1A 1AA\n"
    )
    resp = client.post("/api/import/csv", json={"csv_text": nhs_in_notes})
    assert resp.status_code == 400
    assert "Synthetic-only PII guard rejected row 2" in resp.json()["detail"]
    # Ensure the sensitive number itself is NOT echoed back in the error message
    assert "943 476 5919" not in resp.json()["detail"]


