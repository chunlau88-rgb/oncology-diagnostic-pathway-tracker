from __future__ import annotations

import csv
import io
import re
from typing import Any

from app.adapters.import_guard import contains_identifier_pattern, require_synthetic_id
from app.models import PathwayStage, SyntheticPatient, WorkflowStatus

# Column headers strongly indicative of real patient-identifiable information (PII)
FORBIDDEN_PII_HEADERS: set[str] = {
    "nhs_number",
    "nhsnumber",
    "nhs_no",
    "nhsno",
    "hospital_number",
    "hospital_no",
    "mrn",
    "pas_id",
    "chi_number",
    "patient_name",
    "full_name",
    "fullname",
    "first_name",
    "firstname",
    "last_name",
    "lastname",
    "surname",
    "forename",
    "dob",
    "date_of_birth",
    "birthdate",
    "birth_date",
    "postcode",
    "post_code",
    "address",
    "home_address",
    "phone",
    "telephone",
    "mobile",
    "email",
    "email_address",
    "gp_name",
}

BOOLEAN_FIELDS: set[str] = {
    "triage_clinician_confirmed",
    "initial_bloods_done",
    "red_flag_screen_completed",
    "quorate_mdt_confirmed",
    "clinical_nurse_specialist_assigned",
}

ALL_STAGE_FIELDS: tuple[str, ...] = (
    # Referral
    "referral_date",
    "suspected_tumour_stream",
    "referring_clinician_role",
    "presenting_symptoms",
    "ecog_performance_status",
    # Triage
    "triage_date",
    "triage_clinician_confirmed",
    "initial_bloods_done",
    "imaging_requested",
    "red_flag_screen_completed",
    # Investigations
    "imaging_report_status",
    "biopsy_status",
    "histopathology_confirmed",
    "staging_complete",
    # MDT
    "mdt_date",
    "mdt_outcome_recorded",
    "quorate_mdt_confirmed",
    "treatment_intent_or_next_step",
    # Diagnosis & Plan
    "diagnosis_communicated_date",
    "communication_method",
    "clinical_nurse_specialist_assigned",
    "management_plan_documented",
)

TEMPLATE_COLUMNS: tuple[str, ...] = (
    "patient_id",
    "case_label",
    "suspected_tumour_stream",
    "referral_date",
    "days_on_pathway",
    "current_stage",
    "clinician_notes",
    "referring_clinician_role",
    "presenting_symptoms",
    "ecog_performance_status",
    "triage_date",
    "triage_clinician_confirmed",
    "initial_bloods_done",
    "imaging_requested",
    "red_flag_screen_completed",
    "imaging_report_status",
    "biopsy_status",
    "histopathology_confirmed",
    "staging_complete",
    "mdt_date",
    "mdt_outcome_recorded",
    "quorate_mdt_confirmed",
    "treatment_intent_or_next_step",
    "diagnosis_communicated_date",
    "communication_method",
    "clinical_nurse_specialist_assigned",
    "management_plan_documented",
    "feed_imaging_report_status",
    "feed_histopathology_confirmed",
)


def _normalise_header(header: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", header.strip().lower()).strip("_")


def _coerce_field_value(field: str, raw: str) -> Any:
    val = raw.strip()
    if val == "":
        return ""
    if field in BOOLEAN_FIELDS:
        lower = val.lower()
        if lower in {"true", "yes", "y", "1"}:
            return True
        if lower in {"false", "no", "n", "0"}:
            return False
        return val
    if field == "ecog_performance_status":
        try:
            return int(val)
        except ValueError:
            return val  # Deterministic validator will catch invalid ECOG
    return val


def _scan_headers_for_pii(raw_headers: list[str]) -> None:
    headers = [_normalise_header(h) for h in raw_headers]
    if FORBIDDEN_PII_HEADERS.intersection(headers):
        raise ValueError(
            "Synthetic-only PII guard rejected CSV containing a forbidden identifiable column. "
            "Only upload records invented for this demonstration."
        )
    allowed = set(TEMPLATE_COLUMNS) | {f"feed_{field}" for field in ALL_STAGE_FIELDS}
    if len(set(headers)) != len(headers) or not set(headers) <= allowed:
        raise ValueError("CSV contains duplicate or unsupported columns. Use the synthetic template.")


def _scan_row_for_pii(row_num: int, row: dict[str, str]) -> None:
    for col, value in row.items():
        if contains_identifier_pattern(value):
            raise ValueError(
                f"Synthetic-only PII guard rejected row {row_num} (column '{col}'): "
                "value resembles a personal identifier."
            )


def parse_synthetic_csv(csv_text: str) -> list[SyntheticPatient]:
    """Parse a synthetic CSV spreadsheet into SyntheticPatient records with strict PII checks."""
    cleaned_text = csv_text.lstrip("\ufeff").strip()
    if not cleaned_text:
        raise ValueError("Uploaded CSV file is empty.")

    reader = csv.DictReader(io.StringIO(cleaned_text))
    if not reader.fieldnames:
        raise ValueError("CSV file is missing a header row.")

    _scan_headers_for_pii(list(reader.fieldnames))

    # Build normalised header mapping
    norm_to_orig = {_normalise_header(h): h for h in reader.fieldnames if h}
    required_core = {"patient_id", "suspected_tumour_stream", "referral_date", "current_stage"}
    missing_core = sorted(required_core - set(norm_to_orig.keys()))
    if missing_core:
        raise ValueError(
            f"CSV is missing required column(s): {', '.join(missing_core)}. "
            "Download the synthetic CSV template to see the expected format."
        )

    patients: list[SyntheticPatient] = []
    seen_ids: set[str] = set()

    for idx, raw_row in enumerate(reader, start=2):
        if None in raw_row:
            raise ValueError(f"Row {idx} has more cells than the CSV header.")
        # Skip completely blank lines
        if not any((v or "").strip() for v in raw_row.values()):
            continue

        row = {_normalise_header(k): (v or "").strip() for k, v in raw_row.items() if k}
        _scan_row_for_pii(idx, row)

        patient_id = require_synthetic_id(row.get("patient_id"))
        if patient_id in seen_ids:
            raise ValueError(f"Row {idx} repeats a case ID in this CSV.")
        seen_ids.add(patient_id)

        raw_stage = row.get("current_stage", "").lower()
        try:
            stage = PathwayStage(raw_stage)
        except ValueError as exc:
            valid = ", ".join(s.value for s in PathwayStage)
            raise ValueError(
                f"Row {idx}: invalid current_stage. "
                f"Expected one of: {valid}."
            ) from exc

        raw_days = row.get("days_on_pathway")
        try:
            days = int(raw_days) if raw_days else None
            if days is not None and days < 0:
                raise ValueError("negative")
        except ValueError as exc:
            raise ValueError(
                f"Row {idx} ({patient_id}): 'days_on_pathway' must be a non-negative integer."
            ) from exc

        stage_data: dict[str, Any] = {}
        for field in ALL_STAGE_FIELDS:
            if field in row and row[field] != "":
                stage_data[field] = _coerce_field_value(field, row[field])

        # Ensure referral_date and suspected_tumour_stream populate stage_data if relevant
        if row.get("referral_date") and "referral_date" not in stage_data:
            stage_data["referral_date"] = row["referral_date"]
        if row.get("suspected_tumour_stream") and "suspected_tumour_stream" not in stage_data:
            stage_data["suspected_tumour_stream"] = row["suspected_tumour_stream"]

        secondary_feeds: dict[str, Any] = {}
        for col_name, col_val in row.items():
            if col_name.startswith("feed_") and col_val != "":
                target_field = col_name.removeprefix("feed_")
                secondary_feeds[target_field] = _coerce_field_value(target_field, col_val)

        case_label = row.get("case_label") or f"CSV Imported Case ({patient_id})"
        patients.append(
            SyntheticPatient(
                patient_id=patient_id,
                case_label=case_label,
                scenario_tag="csv_imported",
                suspected_tumour_stream=row["suspected_tumour_stream"],
                referral_date=row["referral_date"],
                days_on_pathway=days,
                current_stage=stage,
                workflow_status=WorkflowStatus.ACTIVE,
                stage_data=stage_data,
                clinician_notes=row.get("clinician_notes", ""),
                secondary_feed_records=secondary_feeds,
            )
        )

    if not patients:
        raise ValueError("CSV contained headers but no synthetic case rows.")

    return patients


def build_sample_csv_template() -> str:
    """Return a ready-to-edit synthetic CSV template with 2 example scenarios (zero PII)."""
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=list(TEMPLATE_COLUMNS))
    writer.writeheader()

    writer.writerow(
        {
            "patient_id": "SYN-CSV-001",
            "case_label": "CSV Example 1 — Missing Biopsy (HITL Pause)",
            "suspected_tumour_stream": "Upper GI (Suspected)",
            "referral_date": "2026-12-01",
            "days_on_pathway": 12,
            "current_stage": "investigations",
            "clinician_notes": "Endoscopy biopsy awaited before MDT discussion.",
            "imaging_report_status": "CT CAP reported",
            "biopsy_status": "pending",
            "histopathology_confirmed": "",
            "staging_complete": "incomplete",
        }
    )
    writer.writerow(
        {
            "patient_id": "SYN-CSV-002",
            "case_label": "CSV Example 2 — Unlinked PACS CT Report (Self-Corrects)",
            "suspected_tumour_stream": "Lung (Suspected)",
            "referral_date": "2026-12-02",
            "days_on_pathway": 10,
            "current_stage": "investigations",
            "clinician_notes": "EBUS and staging imaging completed and verified on feeds.",
            "imaging_report_status": "",
            "biopsy_status": "EBUS completed",
            "histopathology_confirmed": "Confirmed — LIMS authorised",
            "staging_complete": "PET-CT complete",
            "feed_imaging_report_status": "CT Thorax verified (PACS secondary feed)",
        }
    )
    return output.getvalue()
