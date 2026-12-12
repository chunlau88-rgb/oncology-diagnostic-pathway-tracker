from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.models import SyntheticPatient
from app.pathway_config import INCOMPLETE_FIELD_VALUES, STAGE_SPECS


def is_value_missing_or_incomplete(value: Any) -> bool:
    """Return True if a stage field value is absent or indicates incomplete work."""
    if value is None:
        return True
    if isinstance(value, bool):
        return value is False
    text = str(value).strip().lower()
    return text in INCOMPLETE_FIELD_VALUES


@dataclass
class ReconciliationResult:
    reconciled_fields: dict[str, Any]
    remaining_missing_fields: list[str]


class DataCheckerAgent:
    """Agent 1: Inspects stage completeness and reconciles unlinked secondary hospital feeds.

    Safety rule: Never fabricates or guesses missing clinical values. Only pulls
    complete, non-empty values present in `secondary_feed_records`.
    """

    name = "DataCheckerAgent"

    def inspect_stage(self, patient: SyntheticPatient) -> tuple[list[str], list[str]]:
        spec = STAGE_SPECS[patient.current_stage]
        present: list[str] = []
        missing: list[str] = []
        for field in spec.mandatory_fields:
            val = patient.stage_data.get(field)
            if is_value_missing_or_incomplete(val):
                missing.append(field)
            else:
                present.append(field)
        return present, missing

    def reconcile_from_secondary_feeds(
        self, patient: SyntheticPatient, missing_fields: list[str]
    ) -> ReconciliationResult:
        """Attempt safe self-correction by pulling unlinked results from secondary feeds."""
        reconciled: dict[str, Any] = {}
        remaining: list[str] = []

        for field in missing_fields:
            feed_value = patient.secondary_feed_records.get(field)
            if not is_value_missing_or_incomplete(feed_value):
                patient.stage_data[field] = feed_value
                reconciled[field] = feed_value
            else:
                remaining.append(field)

        return ReconciliationResult(
            reconciled_fields=reconciled,
            remaining_missing_fields=remaining,
        )
