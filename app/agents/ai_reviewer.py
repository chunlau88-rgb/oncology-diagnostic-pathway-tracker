from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.models import (
    FlagSeverity,
    FlagSource,
    OperatingScope,
    PatientSafeUpdate,
    PathwayStage,
    SyntheticPatient,
    ValidationFlag,
)
from app.pathway_config import STAGE_SPECS, UNCERTAINTY_HITL_THRESHOLD


@dataclass
class AIReviewResult:
    flags: list[ValidationFlag]
    uncertainty_score: float
    draft_patient_update: PatientSafeUpdate
    rationale: str


class AIReviewerBase(ABC):
    """Pluggable interface for the clinical AI reviewer agent.

    Swap in a live LLM implementation later without modifying the Conductor
    or Orchestrator. By design, an AI reviewer may ONLY add flags or raise
    uncertainty — it can NEVER clear a deterministic safety flag.
    """

    name: str = "AIReviewer"

    @abstractmethod
    def review(
        self,
        patient: SyntheticPatient,
        deterministic_flags: list[ValidationFlag],
        target_stage_for_patient: PathwayStage,
        operating_scope: OperatingScope = OperatingScope.ADMIN_ONLY,
    ) -> AIReviewResult:
        raise NotImplementedError


class SimulatedClinicalAIReviewer(AIReviewerBase):
    """Local, deterministic clinical-language reviewer for v1 testing.

    Scans clinician notes and field values for hedging, ambiguity, or
    discordance cues, calculates an uncertainty score, and drafts calm
    plain-English patient-safe updates.
    """

    name = "SimulatedClinicalAIReviewer"

    AMBIGUITY_MARKERS: dict[str, float] = {
        "inconclusive": 0.40,
        "re-biopsy": 0.40,
        "rebiopsy": 0.40,
        "discordant": 0.45,
        "uncertain": 0.35,
        "unclear": 0.35,
        "tbc": 0.30,
        "awaiting": 0.25,
        "pending": 0.25,
        "query": 0.20,
        "?": 0.20,
        "unsure": 0.35,
        "needs review": 0.30,
        "deferred": 0.35,
        "equivocal": 0.35,
    }

    @staticmethod
    def template_review(target_stage_for_patient: PathwayStage) -> AIReviewResult:
        spec = STAGE_SPECS[target_stage_for_patient]
        draft_update = PatientSafeUpdate(
            stage=target_stage_for_patient,
            stage_label=spec.patient_safe_label,
            summary=spec.patient_safe_summary,
            next_step=spec.patient_safe_next_step,
            approved_by=None,
            approved_at=None,
            published=False,
        )

        return AIReviewResult(
            flags=[], uncertainty_score=0.0, draft_patient_update=draft_update,
            rationale="Prepared the stage template for review. Clinical text screening is off.",
        )

    def review(
        self,
        patient: SyntheticPatient,
        deterministic_flags: list[ValidationFlag],
        target_stage_for_patient: PathwayStage,
        operating_scope: OperatingScope = OperatingScope.ADMIN_ONLY,
    ) -> AIReviewResult:
        template = self.template_review(target_stage_for_patient)
        if operating_scope == OperatingScope.ADMIN_ONLY:
            return template

        notes_lower = (patient.clinician_notes or "").lower()
        stage_text = " ".join(str(v).lower() for v in patient.stage_data.values() if v is not None)
        combined = f"{notes_lower} {stage_text}"

        matched_markers: list[str] = []
        uncertainty = 0.05  # baseline low uncertainty for structured records

        for marker, weight in self.AMBIGUITY_MARKERS.items():
            if marker in combined:
                matched_markers.append(marker)
                uncertainty += weight

        # Deterministic flags also increase overall case uncertainty
        if deterministic_flags:
            uncertainty += min(0.35, 0.12 * len(deterministic_flags))

        uncertainty = round(min(1.0, uncertainty), 2)

        ai_flags: list[ValidationFlag] = []
        if matched_markers:
            severity = (
                FlagSeverity.HIGH_RISK
                if uncertainty >= 0.55
                else FlagSeverity.WARNING
            )
            ai_flags.append(
                ValidationFlag(
                    code="AI_AMBIGUOUS_CLINICAL_TEXT",
                    severity=severity,
                    source=FlagSource.AI_REVIEWER,
                    field_name="clinician_notes",
                    can_auto_resolve=False,
                    message=(
                        "Ambiguous or unresolved wording detected in clinical record "
                        f"({', '.join(sorted(set(matched_markers)))}). Clinician review needed."
                    ),
                )
            )

        if uncertainty >= UNCERTAINTY_HITL_THRESHOLD and not ai_flags:
            ai_flags.append(
                ValidationFlag(
                    code="AI_UNCERTAINTY_THRESHOLD_EXCEEDED",
                    severity=FlagSeverity.WARNING,
                    source=FlagSource.AI_REVIEWER,
                    field_name=None,
                    can_auto_resolve=False,
                    message=(
                        f"Uncertainty score ({uncertainty:.2f}) exceeded threshold "
                        f"({UNCERTAINTY_HITL_THRESHOLD:.2f})."
                    ),
                )
            )

        rationale = (
            f"Matched ambiguity cues: {', '.join(matched_markers)}."
            if matched_markers
            else "No hedging or ambiguity cues detected in clinical notes."
        )

        return AIReviewResult(
            flags=ai_flags,
            uncertainty_score=uncertainty,
            draft_patient_update=template.draft_patient_update,
            rationale=rationale,
        )


def build_ai_reviewer(
    mode: str | None = None,
    *,
    ollama_model: str | None = None,
    ollama_base_url: str | None = None,
    ollama_timeout_seconds: float | None = None,
    ollama_think: bool | None = None,
) -> AIReviewerBase:
    """Create the configured AI reviewer backend ('simulated' or 'ollama')."""
    selected_mode = (mode or os.environ.get("AI_REVIEWER_MODE") or "simulated").strip().lower()
    if selected_mode == "simulated":
        return SimulatedClinicalAIReviewer()
    if selected_mode == "ollama":
        from app.agents.ollama_reviewer import OllamaMedGemmaReviewer

        return OllamaMedGemmaReviewer(
            model=ollama_model,
            base_url=ollama_base_url,
            timeout_seconds=ollama_timeout_seconds,
            think=ollama_think,
        )
    raise ValueError(
        f"Unsupported AI_REVIEWER_MODE '{selected_mode}'. Expected 'simulated' or 'ollama'."
    )
