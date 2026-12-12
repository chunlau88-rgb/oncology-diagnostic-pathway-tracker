from __future__ import annotations

import re
from typing import Any

from app.models import (
    FlagSeverity,
    HITLReviewItem,
    PathwayStage,
    SyntheticPatient,
    WorkflowStatus,
)

# Forbidden real-PII keys on Patient resources during synthetic prototyping
FORBIDDEN_PII_KEYS = {"name", "birthDate", "telecom", "address"}
NHS_NUMBER_RE = re.compile(r"^\d{10}$")


def _check_synthetic_patient_guard(patient_resource: dict[str, Any]) -> None:
    """Reject Patient resources containing real PII fields or 10-digit NHS numbers."""
    present_pii = FORBIDDEN_PII_KEYS.intersection(patient_resource.keys())
    if present_pii:
        raise ValueError(
            "Synthetic-only guard rejected FHIR Patient resource containing PII field(s): "
            f"{', '.join(sorted(present_pii))}. Remove identifiable details before testing."
        )

    for ident in patient_resource.get("identifier", []):
        val = str(ident.get("value", "")).replace(" ", "")
        if NHS_NUMBER_RE.match(val):
            raise ValueError(
                "Synthetic-only guard rejected 10-digit numeric identifier resembling an NHS number. "
                "Use a synthetic ID such as 'SYN-FHIR-001'."
            )


def _has_meta_tag(resource: dict[str, Any], code: str) -> bool:
    tags = resource.get("meta", {}).get("tag", [])
    return any(t.get("code") == code for t in tags if isinstance(t, dict))


def fhir_bundle_to_synthetic_patient(bundle: dict[str, Any]) -> SyntheticPatient:
    """Translate an HL7 FHIR R4 (UK Core-aligned) Bundle into a SyntheticPatient record.

    Demonstrates how this Level 4 tracker acts as a thin orchestration/validation layer
    over existing Trust EPR / NHS FDP feeds rather than owning a siloed patient database.
    """
    if bundle.get("resourceType") != "Bundle":
        raise ValueError("Expected FHIR resourceType 'Bundle'.")

    entries = bundle.get("entry", [])
    resources = [e.get("resource", {}) for e in entries if isinstance(e, dict)]

    patient_res = next((r for r in resources if r.get("resourceType") == "Patient"), None)
    if not patient_res:
        raise ValueError("FHIR Bundle must contain a synthetic 'Patient' resource.")
    _check_synthetic_patient_guard(patient_res)

    patient_id = str(patient_res.get("id") or "").strip()
    if not patient_id:
        raise ValueError("FHIR Patient resource must include a synthetic 'id'.")

    case_label = f"FHIR Ingested Case ({patient_id})"
    for ext in patient_res.get("extension", []):
        if ext.get("url") == "https://example.nhs.uk/fhir/StructureDefinition/synthetic-case-label":
            case_label = str(ext.get("valueString", case_label))

    stage_data: dict[str, Any] = {}
    secondary_feeds: dict[str, Any] = {}
    notes: list[str] = []
    referral_date = "2026-12-01"
    tumour_stream = "Suspected Cancer (FHIR)"
    days_on_pathway = 0
    current_stage = PathwayStage.REFERRAL

    # 1. ServiceRequest -> USC referral metadata
    for sr in (r for r in resources if r.get("resourceType") == "ServiceRequest"):
        if sr.get("authoredOn"):
            referral_date = str(sr["authoredOn"])[:10]
            stage_data["referral_date"] = referral_date
        tumour_stream = str(
            sr.get("code", {}).get("text") or tumour_stream
        )
        stage_data["suspected_tumour_stream"] = tumour_stream
        if sr.get("requester", {}).get("display"):
            stage_data["referring_clinician_role"] = sr["requester"]["display"]
        reason_texts = [rc.get("text", "") for rc in sr.get("reasonCode", []) if rc.get("text")]
        if reason_texts:
            stage_data["presenting_symptoms"] = "; ".join(reason_texts)
        for ext in sr.get("extension", []):
            if ext.get("url") == "https://example.nhs.uk/fhir/StructureDefinition/fds-days-on-pathway":
                days_on_pathway = int(ext.get("valueInteger", 0))
        for n in sr.get("note", []):
            if n.get("text"):
                notes.append(str(n["text"]))

    # 2. Observation -> ECOG performance status
    for obs in (r for r in resources if r.get("resourceType") == "Observation"):
        code_text = str(obs.get("code", {}).get("text", "")).lower()
        if "ecog" in code_text and "valueInteger" in obs:
            stage_data["ecog_performance_status"] = obs["valueInteger"]

    # 3. DiagnosticReport -> Imaging, biopsy, histopathology, staging
    for dr in (r for r in resources if r.get("resourceType") == "DiagnosticReport"):
        category_codes = {
            c.get("code", "").upper()
            for cat in dr.get("category", [])
            for c in cat.get("coding", [])
        }
        status = str(dr.get("status", "")).lower()
        conclusion = str(dr.get("conclusion") or "").strip()
        target_dict = secondary_feeds if _has_meta_tag(dr, "secondary-feed") else stage_data

        # Only map final/amended reports as complete; preliminary/registered remain pending
        mapped_value = (
            f"{conclusion or 'Verified report'} (FHIR {status})"
            if status in {"final", "amended", "corrected"}
            else "pending"
        )

        if "RAD" in category_codes:
            target_dict["imaging_report_status"] = mapped_value
        if "PAT" in category_codes:
            target_dict["histopathology_confirmed"] = (
                mapped_value if status in {"final", "amended", "corrected"} else ""
            )
        if "BIOPSY" in category_codes:
            target_dict["biopsy_status"] = mapped_value
        if "STAGING" in category_codes:
            target_dict["staging_complete"] = mapped_value

    # 4. CarePlan -> current diagnostic pathway stage & MDT/plan notes
    for cp in (r for r in resources if r.get("resourceType") == "CarePlan"):
        for ext in cp.get("extension", []):
            if ext.get("url") == "https://example.nhs.uk/fhir/StructureDefinition/pathway-stage":
                raw_stage = str(ext.get("valueCode", "referral"))
                current_stage = PathwayStage(raw_stage)
        for n in cp.get("note", []):
            if n.get("text"):
                notes.append(str(n["text"]))

    return SyntheticPatient(
        patient_id=patient_id,
        case_label=case_label,
        scenario_tag="fhir_ingested",
        suspected_tumour_stream=tumour_stream,
        referral_date=referral_date,
        days_on_pathway=days_on_pathway,
        current_stage=current_stage,
        workflow_status=WorkflowStatus.ACTIVE,
        stage_data=stage_data,
        clinician_notes=" ".join(notes).strip(),
        secondary_feed_records=secondary_feeds,
    )


def synthetic_patient_to_fhir_task(
    patient: SyntheticPatient, review: HITLReviewItem | None
) -> dict[str, Any]:
    """Emit a standard HL7 FHIR R4 Task resource for Trust EPR / NHS FDP worklists."""
    if patient.workflow_status == WorkflowStatus.PAUSED_FOR_HITL:
        task_status = "on-hold"
    elif patient.workflow_status == WorkflowStatus.READY_TO_ADVANCE:
        task_status = "ready"
    elif patient.workflow_status == WorkflowStatus.COMPLETED:
        task_status = "completed"
    else:
        task_status = "in-progress"

    flags = review.flags if review else patient.last_flags
    if any(f.severity == FlagSeverity.CRITICAL_RED_FLAG for f in flags):
        priority = "stat"
    elif any(f.severity == FlagSeverity.HIGH_RISK for f in flags):
        priority = "urgent"
    else:
        priority = "routine"

    return {
        "resourceType": "Task",
        "id": review.review_id if review else f"TASK-{patient.patient_id}",
        "meta": {
            "profile": ["https://fhir.hl7.org.uk/StructureDefinition/UKCore-Task"],
            "tag": [
                {
                    "system": "https://example.nhs.uk/fhir/CodeSystem/orchestrator-scope",
                    "code": review.operating_scope.value if review else "clinical_assist_research",
                }
            ],
        },
        "status": task_status,
        "intent": "order",
        "priority": priority,
        "code": {
            "text": "Oncology Diagnostic Pathway Validation & Clinician HITL Sign-Off"
        },
        "businessStatus": {
            "text": (
                review.prompt_message
                if review
                else "Pathway evaluation recorded."
            )
        },
        "for": {"reference": f"Patient/{patient.patient_id}"},
        "authoredOn": review.created_at if review else patient.updated_at,
        "note": [
            {
                "text": (
                    f"[{f.source.value} | {f.severity.value}] {f.code}: {f.message}"
                )
            }
            for f in flags
        ],
    }


def build_sample_fhir_bundle() -> dict[str, Any]:
    """Return a ready-to-test synthetic HL7 FHIR R4 Bundle (zero PII).

    Models an investigations-stage Lung USC case where:
    - CT CAP report exists on a secondary PACS feed (`meta.tag = "secondary-feed"`) -> Pass 2 self-corrects.
    - Histopathology report is still `preliminary` -> deterministic validator pauses for HITL.
    """
    return {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [
            {
                "resource": {
                    "resourceType": "Patient",
                    "id": "SYN-FHIR-001",
                    "identifier": [
                        {
                            "system": "https://example.nhs.uk/synthetic-id",
                            "value": "SYN-FHIR-001",
                        }
                    ],
                    "extension": [
                        {
                            "url": "https://example.nhs.uk/fhir/StructureDefinition/synthetic-case-label",
                            "valueString": "FHIR Synthetic Case — Lung USC (PACS Feed + Pending Histology)",
                        }
                    ],
                }
            },
            {
                "resource": {
                    "resourceType": "ServiceRequest",
                    "id": "SR-SYN-001",
                    "status": "active",
                    "intent": "order",
                    "authoredOn": "2026-11-28",
                    "code": {"text": "Lung (Suspected Cancer - FHIR)"},
                    "requester": {"display": "GP Partner"},
                    "reasonCode": [{"text": "Abnormal chest X-ray and persistent cough"}],
                    "extension": [
                        {
                            "url": "https://example.nhs.uk/fhir/StructureDefinition/fds-days-on-pathway",
                            "valueInteger": 14,
                        }
                    ],
                }
            },
            {
                "resource": {
                    "resourceType": "Observation",
                    "id": "OBS-ECOG-001",
                    "status": "final",
                    "code": {"text": "ECOG Performance Status"},
                    "valueInteger": 1,
                }
            },
            {
                "resource": {
                    "resourceType": "DiagnosticReport",
                    "id": "DR-RAD-PACS-001",
                    "meta": {"tag": [{"code": "secondary-feed"}]},
                    "status": "final",
                    "category": [{"coding": [{"code": "RAD"}]}],
                    "conclusion": "CT Thorax/Abdomen verified on PACS",
                }
            },
            {
                "resource": {
                    "resourceType": "DiagnosticReport",
                    "id": "DR-BIOPSY-001",
                    "status": "final",
                    "category": [{"coding": [{"code": "BIOPSY"}]}],
                    "conclusion": "EBUS biopsy completed",
                }
            },
            {
                "resource": {
                    "resourceType": "DiagnosticReport",
                    "id": "DR-STAGING-001",
                    "status": "final",
                    "category": [{"coding": [{"code": "STAGING"}]}],
                    "conclusion": "PET-CT staging complete",
                }
            },
            {
                "resource": {
                    "resourceType": "DiagnosticReport",
                    "id": "DR-PAT-001",
                    "status": "preliminary",
                    "category": [{"coding": [{"code": "PAT"}]}],
                    "conclusion": "Awaiting final consultant histopathology sign-off",
                }
            },
            {
                "resource": {
                    "resourceType": "CarePlan",
                    "id": "CP-SYN-001",
                    "status": "active",
                    "intent": "plan",
                    "extension": [
                        {
                            "url": "https://example.nhs.uk/fhir/StructureDefinition/pathway-stage",
                            "valueCode": "investigations",
                        }
                    ],
                    "note": [
                        {
                            "text": "Investigations underway via Trust FDP/FHIR feed; final pathology not yet authorised."
                        }
                    ],
                }
            },
        ],
    }
