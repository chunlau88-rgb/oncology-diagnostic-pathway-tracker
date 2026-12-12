from __future__ import annotations

from datetime import date

from app.agents.data_checker import is_value_missing_or_incomplete
from app.models import (
    FlagSeverity,
    FlagSource,
    OperatingScope,
    PathwayStage,
    SyntheticPatient,
    ValidationFlag,
)
from app.pathway_config import (
    ACUTE_ONCOLOGY_RED_FLAGS,
    FDS_TARGET_DAYS,
    FDS_WARNING_DAYS,
    STAGE_SPECS,
)


def _parse_iso_date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


class DeterministicValidatorAgent:
    """Agent 2a: Hard clinical safety rules engine.

    100% deterministic — no language model involved. Flags produced here
    cannot be cleared or downgraded by any AI reviewer agent.
    """

    name = "DeterministicValidatorAgent"

    def evaluate(
        self,
        patient: SyntheticPatient,
        operating_scope: OperatingScope = OperatingScope.CLINICAL_ASSIST_RESEARCH,
    ) -> list[ValidationFlag]:
        flags: list[ValidationFlag] = []
        spec = STAGE_SPECS[patient.current_stage]

        # 1. Mandatory fields for current stage (administrative completeness — always active)
        for field in spec.mandatory_fields:
            value = patient.stage_data.get(field)
            if is_value_missing_or_incomplete(value):
                label = spec.field_labels.get(field, field)
                feed_available = not is_value_missing_or_incomplete(
                    patient.secondary_feed_records.get(field)
                )
                flags.append(
                    ValidationFlag(
                        code="MISSING_MANDATORY_FIELD",
                        severity=FlagSeverity.HIGH_RISK,
                        source=FlagSource.DETERMINISTIC_RULE,
                        field_name=field,
                        can_auto_resolve=feed_available,
                        message=(
                            f"Mandatory field '{label}' is missing or incomplete for "
                            f"stage '{spec.display_name}'."
                        ),
                    )
                )

        # 2. Acute oncology emergency red-flag screen (clinical triage — disabled in admin_only mode)
        if operating_scope == OperatingScope.CLINICAL_ASSIST_RESEARCH:
            combined_text = " ".join(
                [
                    patient.clinician_notes or "",
                    str(patient.stage_data.get("presenting_symptoms", "")),
                ]
            ).lower()
            for trigger, warning_msg in ACUTE_ONCOLOGY_RED_FLAGS.items():
                if trigger in combined_text:
                    flags.append(
                        ValidationFlag(
                            code="ACUTE_ONCOLOGY_RED_FLAG",
                            severity=FlagSeverity.CRITICAL_RED_FLAG,
                            source=FlagSource.DETERMINISTIC_RULE,
                            field_name="clinician_notes",
                            can_auto_resolve=False,
                            message=warning_msg,
                        )
                    )

        # 3. NHS 28-day Faster Diagnosis Standard (FDS) breach / warning checks
        if patient.days_on_pathway > FDS_TARGET_DAYS:
            flags.append(
                ValidationFlag(
                    code="FDS_28_DAY_BREACH",
                    severity=FlagSeverity.HIGH_RISK,
                    source=FlagSource.DETERMINISTIC_RULE,
                    field_name="days_on_pathway",
                    can_auto_resolve=False,
                    message=(
                        f"Pathway day {patient.days_on_pathway} exceeds the 28-day "
                        "Faster Diagnosis Standard target. Urgent clinical escalation needed."
                    ),
                )
            )
        elif patient.days_on_pathway >= FDS_WARNING_DAYS:
            flags.append(
                ValidationFlag(
                    code="FDS_BREACH_RISK",
                    severity=FlagSeverity.WARNING,
                    source=FlagSource.DETERMINISTIC_RULE,
                    field_name="days_on_pathway",
                    can_auto_resolve=False,
                    message=(
                        f"Pathway day {patient.days_on_pathway} is approaching the "
                        "28-day Faster Diagnosis Standard limit."
                    ),
                )
            )

        if patient.days_on_pathway > spec.target_day + 3 and patient.current_stage != PathwayStage.DIAGNOSIS_AND_PLAN:
            flags.append(
                ValidationFlag(
                    code="STAGE_MILESTONE_DELAY",
                    severity=FlagSeverity.WARNING,
                    source=FlagSource.DETERMINISTIC_RULE,
                    field_name="days_on_pathway",
                    can_auto_resolve=False,
                    message=(
                        f"Case is on day {patient.days_on_pathway}, beyond target day "
                        f"{spec.target_day} for '{spec.display_name}'."
                    ),
                )
            )

        # 4. Date sequence integrity check
        ref_date = _parse_iso_date(patient.referral_date)
        date_fields = ("triage_date", "mdt_date", "diagnosis_communicated_date")
        for df in date_fields:
            raw_val = patient.stage_data.get(df)
            if raw_val and not is_value_missing_or_incomplete(raw_val):
                parsed = _parse_iso_date(raw_val)
                if parsed is None:
                    flags.append(
                        ValidationFlag(
                            code="INVALID_DATE_FORMAT",
                            severity=FlagSeverity.HIGH_RISK,
                            source=FlagSource.DETERMINISTIC_RULE,
                            field_name=df,
                            can_auto_resolve=False,
                            message=f"Field '{df}' has an invalid date format ('{raw_val}'); expected YYYY-MM-DD.",
                        )
                    )
                elif ref_date is not None and parsed < ref_date:
                    flags.append(
                        ValidationFlag(
                            code="DATE_SEQUENCE_ERROR",
                            severity=FlagSeverity.HIGH_RISK,
                            source=FlagSource.DETERMINISTIC_RULE,
                            field_name=df,
                            can_auto_resolve=False,
                            message=(
                                f"Field '{df}' ({parsed.isoformat()}) occurs before "
                                f"referral date ({ref_date.isoformat()})."
                            ),
                        )
                    )

        # 5. ECOG performance status range validation (0 to 4)
        if "ecog_performance_status" in patient.stage_data:
            raw_ecog = patient.stage_data.get("ecog_performance_status")
            if not is_value_missing_or_incomplete(raw_ecog):
                try:
                    ecog_val = int(raw_ecog)
                    if ecog_val < 0 or ecog_val > 4:
                        raise ValueError("out of range")
                except (TypeError, ValueError):
                    flags.append(
                        ValidationFlag(
                            code="INVALID_ECOG_SCORE",
                            severity=FlagSeverity.HIGH_RISK,
                            source=FlagSource.DETERMINISTIC_RULE,
                            field_name="ecog_performance_status",
                            can_auto_resolve=False,
                            message=(
                                f"ECOG performance status '{raw_ecog}' is invalid; "
                                "must be an integer from 0 to 4."
                            ),
                        )
                    )

        # 6. Clinical contradiction check during Investigations (disabled in admin_only mode)
        if (
            operating_scope == OperatingScope.CLINICAL_ASSIST_RESEARCH
            and patient.current_stage == PathwayStage.INVESTIGATIONS
        ):
            biopsy_text = str(patient.stage_data.get("biopsy_status", "")).strip().lower()
            histo_val = patient.stage_data.get("histopathology_confirmed")
            if (
                not is_value_missing_or_incomplete(histo_val)
                and any(tok in biopsy_text for tok in ("declined", "not performed", "cancelled", "failed"))
            ):
                flags.append(
                    ValidationFlag(
                        code="CLINICAL_CONTRADICTION",
                        severity=FlagSeverity.HIGH_RISK,
                        source=FlagSource.DETERMINISTIC_RULE,
                        field_name="histopathology_confirmed",
                        can_auto_resolve=False,
                        message=(
                            "Histopathology is marked confirmed while biopsy status "
                            f"states '{biopsy_text}'. Verify tissue record."
                        ),
                    )
                )

        return flags
