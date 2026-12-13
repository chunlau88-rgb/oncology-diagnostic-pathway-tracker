from __future__ import annotations

from typing import Any

from app.adapters.import_guard import contains_identifier_pattern, require_synthetic_id
from app.models import (
    HITLReviewItem,
    PathwayStage,
    SyntheticPatient,
    WorkflowStatus,
)

FORBIDDEN_PII_KEYS = {"name", "birthDate", "telecom", "address", "contact", "photo"}
SUPPORTED_RESOURCES = {"Patient", "ServiceRequest", "Observation", "DiagnosticReport", "CarePlan"}
SYNTHETIC_ID_SYSTEM = "https://example.nhs.uk/synthetic-id"


class FhirInputError(ValueError):
    """A safe, fixed-format error describing the expected demonstration input."""


def _screen_fhir_values(value: Any) -> None:
    if isinstance(value, dict):
        if FORBIDDEN_PII_KEYS.intersection(value):
            raise FhirInputError("Synthetic-only guard rejected a personal details field.")
        if "contained" in value:
            raise FhirInputError("Contained FHIR resources are outside the demonstration format.")
        for child in value.values():
            _screen_fhir_values(child)
    elif isinstance(value, list):
        for child in value:
            _screen_fhir_values(child)
    elif isinstance(value, (str, int)) and contains_identifier_pattern(str(value)):
        raise FhirInputError("Synthetic-only guard rejected a value resembling a personal identifier.")


def _read_single_case(bundle: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if bundle.get("resourceType") != "Bundle" or bundle.get("type") != "collection":
        raise FhirInputError("Use a synthetic FHIR collection Bundle.")
    _screen_fhir_values(bundle)
    entries = bundle.get("entry")
    if not isinstance(entries, list):
        raise FhirInputError("Expected a list of FHIR Bundle entries.")
    resources = []
    for entry in entries:
        resource = entry.get("resource") if isinstance(entry, dict) else None
        if not isinstance(resource, dict) or resource.get("resourceType") not in SUPPORTED_RESOURCES:
            raise FhirInputError("The bundle contains a malformed or unsupported resource.")
        resources.append(resource)

    patients = [r for r in resources if r["resourceType"] == "Patient"]
    if len(patients) != 1:
        raise FhirInputError("The demo bundle must contain exactly one synthetic Patient.")
    patient = patients[0]
    try:
        patient_id = require_synthetic_id(patient.get("id"))
    except ValueError as exc:
        raise FhirInputError(str(exc)) from exc
    for identifier in patient.get("identifier", []):
        if not isinstance(identifier, dict) or (
            identifier.get("system") != SYNTHETIC_ID_SYSTEM or identifier.get("value") != patient_id
        ):
            raise FhirInputError("Use only the demo identifier system and matching synthetic Patient ID.")

    seen_singletons = set()
    for resource in resources:
        kind = resource["resourceType"]
        if kind == "Patient":
            continue
        if resource.get("subject") != {"reference": f"Patient/{patient_id}"}:
            raise FhirInputError("Every clinical resource needs a subject reference to the bundle's Patient.")
        if "identifier" in resource:
            raise FhirInputError("Clinical resource identifiers are outside the demonstration format.")
        if kind != "DiagnosticReport":
            if kind in seen_singletons:
                raise FhirInputError("The demo accepts one ServiceRequest, Observation and CarePlan per case.")
            seen_singletons.add(kind)
    return resources, patient


def _has_meta_tag(resource: dict[str, Any], code: str) -> bool:
    tags = resource.get("meta", {}).get("tag", [])
    return any(t.get("code") == code for t in tags if isinstance(t, dict))


def fhir_bundle_to_synthetic_patient(bundle: dict[str, Any]) -> SyntheticPatient:
    """Read the demonstration's single-case subset of FHIR R4."""
    resources, patient_res = _read_single_case(bundle)
    patient_id = patient_res["id"]

    case_label = f"FHIR Ingested Case ({patient_id})"
    for ext in patient_res.get("extension", []):
        if ext.get("url") == "https://example.nhs.uk/fhir/StructureDefinition/synthetic-case-label":
            case_label = str(ext.get("valueString", case_label))

    stage_data: dict[str, Any] = {}
    secondary_feeds: dict[str, Any] = {}
    notes: list[str] = []
    referral_date = ""
    tumour_stream = "Suspected Cancer (FHIR)"
    days_on_pathway = None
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
                days_on_pathway = ext.get("valueInteger")
                if type(days_on_pathway) is not int or days_on_pathway < 0:
                    raise FhirInputError("The synthetic pathway day count must be a non-negative integer.")
        for n in sr.get("note", []):
            if n.get("text"):
                notes.append(str(n["text"]))

    # 2. Observation -> ECOG performance status
    for obs in (r for r in resources if r.get("resourceType") == "Observation"):
        code_text = str(obs.get("code", {}).get("text", "")).lower()
        if "ecog" in code_text and "valueInteger" in obs:
            stage_data["ecog_performance_status"] = obs["valueInteger"]

    # 3. DiagnosticReport -> Imaging, biopsy, histopathology, staging
    seen_reports = set()
    for dr in (r for r in resources if r.get("resourceType") == "DiagnosticReport"):
        category_codes = {
            c.get("code", "").upper()
            for cat in dr.get("category", [])
            for c in cat.get("coding", [])
        }
        status = str(dr.get("status", "")).lower()
        conclusion = str(dr.get("conclusion") or "").strip()
        secondary = _has_meta_tag(dr, "secondary-feed")
        mapped_categories = category_codes & {"RAD", "PAT", "BIOPSY", "STAGING"}
        if len(mapped_categories) != 1:
            raise FhirInputError("Each demo report must map to exactly one supported report category.")
        report_slot = (secondary, mapped_categories.pop())
        if report_slot in seen_reports:
            raise FhirInputError("Multiple reports target the same demo field and feed.")
        seen_reports.add(report_slot)
        target_dict = secondary_feeds if secondary else stage_data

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
    """Describe a simulated review as a FHIR R4 Task proposal."""
    if patient.workflow_status == WorkflowStatus.PAUSED_FOR_HITL:
        task_status = "on-hold"
    elif patient.workflow_status == WorkflowStatus.READY_TO_ADVANCE:
        task_status = "ready"
    elif patient.workflow_status == WorkflowStatus.COMPLETED:
        task_status = "completed"
    else:
        task_status = "in-progress"

    flags = review.flags if review else patient.last_flags
    task = {
        "resourceType": "Task",
        "id": review.review_id if review else f"TASK-{patient.patient_id}",
        "status": task_status,
        "intent": "proposal",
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
    if review:
        task["meta"] = {"tag": [{
            "system": "https://example.nhs.uk/fhir/CodeSystem/orchestrator-scope",
            "code": review.operating_scope.value,
        }]}
    return task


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
                    "subject": {"reference": "Patient/SYN-FHIR-001"},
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
                    "subject": {"reference": "Patient/SYN-FHIR-001"},
                    "id": "OBS-ECOG-001",
                    "status": "final",
                    "code": {"text": "ECOG Performance Status"},
                    "valueInteger": 1,
                }
            },
            {
                "resource": {
                    "resourceType": "DiagnosticReport",
                    "subject": {"reference": "Patient/SYN-FHIR-001"},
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
                    "subject": {"reference": "Patient/SYN-FHIR-001"},
                    "id": "DR-BIOPSY-001",
                    "status": "final",
                    "category": [{"coding": [{"code": "BIOPSY"}]}],
                    "conclusion": "EBUS biopsy completed",
                }
            },
            {
                "resource": {
                    "resourceType": "DiagnosticReport",
                    "subject": {"reference": "Patient/SYN-FHIR-001"},
                    "id": "DR-STAGING-001",
                    "status": "final",
                    "category": [{"coding": [{"code": "STAGING"}]}],
                    "conclusion": "PET-CT staging complete",
                }
            },
            {
                "resource": {
                    "resourceType": "DiagnosticReport",
                    "subject": {"reference": "Patient/SYN-FHIR-001"},
                    "id": "DR-PAT-001",
                    "status": "preliminary",
                    "category": [{"coding": [{"code": "PAT"}]}],
                    "conclusion": "Awaiting final consultant histopathology sign-off",
                }
            },
            {
                "resource": {
                    "resourceType": "CarePlan",
                    "subject": {"reference": "Patient/SYN-FHIR-001"},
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
