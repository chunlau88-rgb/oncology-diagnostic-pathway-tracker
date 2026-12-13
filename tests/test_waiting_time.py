import pytest

from app.adapters.csv_adapter import parse_synthetic_csv
from app.adapters.fhir_adapter import (
    build_sample_fhir_bundle,
    fhir_bundle_to_synthetic_patient,
    synthetic_patient_to_fhir_task,
)
from app.agents.deterministic_validator import DeterministicValidatorAgent
from app.models import FlagSeverity, WorkflowStatus
from app.synthetic_data import build_synthetic_cohort
from app.waiting_time import assess_demo_wait


@pytest.mark.parametrize(
    "days, status",
    [(None, "unknown"), (-1, "unknown"), (0, "open"), (20, "open"),
     (21, "watch"), (28, "watch"), (29, "over_28_days")],
)
def test_open_snapshot_thresholds(days, status):
    assert assess_demo_wait("2026-11-01", days, None, False).status == status


@pytest.mark.parametrize(
    "start, days, stop, completed, status, result_days",
    [
        ("2026-11-01", 35, "2026-11-20", False, "communicated", 19),
        ("2026-11-01", None, "2026-12-01", True, "communicated", 30),
        ("2026-11-01", 35, None, True, "unknown", None),
        ("2026-11-01", 3, "2026-11-10", False, "unknown", None),
        ("2026-11-01", 35, "2026-10-31", False, "unknown", None),
        ("2026-11-01", 35, "invalid", False, "unknown", None),
        ("unknown", 35, None, False, "unknown", None),
    ],
)
def test_dates_and_stopped_snapshots(start, days, stop, completed, status, result_days):
    snapshot = assess_demo_wait(start, days, stop, completed)
    assert (snapshot.status, snapshot.days) == (status, result_days)


def test_late_wait_alone_does_not_set_clinical_task_priority():
    patient = build_synthetic_cohort()[0]
    patient.days_on_pathway = 29
    patient.last_flags = DeterministicValidatorAgent().evaluate(patient)
    assert "DEMO_WAIT_OVER_28_DAYS" in {flag.code for flag in patient.last_flags}
    assert all(flag.severity == FlagSeverity.WARNING for flag in patient.last_flags)
    assert "priority" not in synthetic_patient_to_fhir_task(patient, review=None)

    patient.stage_data["diagnosis_communicated_date"] = "2026-12-11"
    assert patient.model_dump()["waiting_time"] == {"status": "communicated", "days": 1}
    assert not DeterministicValidatorAgent().evaluate(patient)
    patient.workflow_status = WorkflowStatus.COMPLETED
    assert patient.waiting_time.status == "communicated"


def test_missing_imported_clock_stays_unknown():
    patient = parse_synthetic_csv(
        "patient_id,suspected_tumour_stream,referral_date,current_stage\n"
        "SYN-CSV-090,Lung,2026-11-01,referral\n"
    )[0]
    assert patient.days_on_pathway is None
    assert patient.waiting_time.status == "unknown"

    bundle = build_sample_fhir_bundle()
    referral = next(
        item["resource"] for item in bundle["entry"]
        if item["resource"]["resourceType"] == "ServiceRequest"
    )
    referral.pop("authoredOn")
    referral.pop("extension")
    imported = fhir_bundle_to_synthetic_patient(bundle)
    assert imported.referral_date == ""
    assert imported.days_on_pathway is None
    assert imported.waiting_time.status == "unknown"
