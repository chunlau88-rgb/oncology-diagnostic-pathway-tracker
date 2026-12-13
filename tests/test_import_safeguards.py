from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app.adapters.fhir_adapter import build_sample_fhir_bundle
from app.database import DuplicateImportError, TrackerDatabase
from app.main import create_app
from app.synthetic_data import build_synthetic_cohort


CSV_HEADER = "patient_id,suspected_tumour_stream,referral_date,current_stage,clinician_notes\n"
FHIR_IMPORT = "/api/adapters/fhir/ingest-and-evaluate"


def csv_rows(*case_ids):
    return CSV_HEADER + "".join(f"{case_id},Demo,2026-12-01,referral,Fixture\n" for case_id in case_ids)


@pytest.fixture()
def client():
    with TestClient(create_app(":memory:")) as session:
        yield session


@pytest.mark.parametrize("change", ["second_patient", "wrong_subject", "missing_subject", "duplicate_report",
                                   "personal_identifier", "raw_id", "unsupported_resource", "malformed_note"])
def test_fhir_rejections_leave_no_case_or_review(client, change):
    bundle = build_sample_fhir_bundle()
    entries = bundle["entry"]
    report = next(e["resource"] for e in entries if e["resource"]["resourceType"] == "DiagnosticReport")
    if change == "second_patient":
        entries.append({"resource": {"resourceType": "Patient", "id": "SYN-OTHER"}})
    elif change == "wrong_subject":
        report["subject"] = {"reference": "Patient/SYN-OTHER"}
    elif change == "missing_subject":
        report.pop("subject")
    elif change == "duplicate_report":
        duplicate = deepcopy(report)
        duplicate["id"] = "SYN-OTHER-REPORT"
        entries.append({"resource": duplicate})
    elif change == "personal_identifier":
        report["conclusion"] = "synthetic.canary@example.invalid"
    elif change == "raw_id":
        entries[0]["resource"]["id"] = "DEMO"
    elif change == "unsupported_resource":
        entries.append({"resource": {"resourceType": "Practitioner"}})
    else:
        entries[-1]["resource"]["note"] = [42]

    response = client.post(FHIR_IMPORT, json=bundle)
    assert response.status_code == 400
    assert "synthetic.canary" not in response.text
    assert client.get("/api/patients/SYN-FHIR-001").status_code == 404
    assert not client.get("/api/hitl/reviews").json()


def test_csv_collision_rolls_back_whole_batch_and_preserves_review(client):
    assert client.post(FHIR_IMPORT, json=build_sample_fhir_bundle()).status_code == 200
    before = client.get("/api/patients/SYN-FHIR-001").json()
    audit = client.get("/api/audit").json()
    response = client.post("/api/import/csv", json={"csv_text": csv_rows("SYN-NEW", "SYN-FHIR-001")})
    assert response.status_code == 409
    assert client.get("/api/patients/SYN-NEW").status_code == 404
    assert client.post(FHIR_IMPORT, json=build_sample_fhir_bundle()).status_code == 409
    assert client.get("/api/patients/SYN-FHIR-001").json() == before
    assert client.get("/api/audit").json() == audit


@pytest.mark.parametrize("raw", [csv_rows("DEMO"), csv_rows("SYN-OK", "SYN-OK"),
                                 csv_rows("SYN-OK").replace("Fixture", "Fixture,extra")])
def test_csv_rejects_ambiguous_rows(client, raw):
    response = client.post("/api/import/csv", json={"csv_text": raw})
    assert response.status_code == 400
    assert client.get("/api/patients/SYN-OK").status_code == 404


def test_failed_evaluation_rolls_back_import(monkeypatch):
    app = create_app(":memory:")
    with TestClient(app, raise_server_exceptions=False) as client:
        def interrupted(*args, **kwargs):
            raise RuntimeError("Simulated evaluation failure")

        monkeypatch.setattr(app.state.orchestrator, "evaluate_patient", interrupted)
        response = client.post(FHIR_IMPORT, json=build_sample_fhir_bundle())
        assert response.status_code == 500
        assert client.get("/api/patients/SYN-FHIR-001").status_code == 404


def test_concurrent_imports_create_one_case(tmp_path):
    path = tmp_path / "synthetic.db"
    start = Barrier(2)
    case = build_synthetic_cohort()[0]

    def import_once(index):
        db = TrackerDatabase(path)
        try:
            start.wait(timeout=5)
            db.import_patients([case])
            return "imported"
        except DuplicateImportError:
            return "conflict"
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(import_once, range(2))) == ["conflict", "imported"]
