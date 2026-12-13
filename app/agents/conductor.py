from __future__ import annotations

from dataclasses import dataclass

from app.agents.ai_reviewer import AIReviewerBase, SimulatedClinicalAIReviewer
from app.agents.data_checker import DataCheckerAgent
from app.agents.deterministic_validator import DeterministicValidatorAgent
from app.models import (
    FlagSeverity,
    LoopTraceStep,
    OperatingScope,
    PatientSafeUpdate,
    PathwayStage,
    SyntheticPatient,
    ValidationFlag,
)
from app.pathway_config import STAGE_SPECS, UNCERTAINTY_HITL_THRESHOLD

BLOCKING_SEVERITIES = {
    FlagSeverity.WARNING,
    FlagSeverity.HIGH_RISK,
    FlagSeverity.CRITICAL_RED_FLAG,
}


@dataclass
class ConductorEvaluation:
    patient_id: str
    operating_scope: OperatingScope
    current_stage: PathwayStage
    proposed_next_stage: PathwayStage | None
    passes_run: int
    self_corrected_fields: dict[str, object]
    flags: list[ValidationFlag]
    uncertainty_score: float
    requires_hitl_pause: bool
    prompt_message: str
    draft_patient_update: PatientSafeUpdate
    loop_trace: list[LoopTraceStep]


class PathwayConductor:
    """Level 4 Conductor: runs the bounded self-evaluating validation loop.

    Loop structure (strictly capped at `max_loops`):
      1. DataChecker inspects current stage completeness.
      2. DeterministicValidator checks hard clinical safety rules.
      3. AIReviewer checks clinical ambiguity, calculates uncertainty, and drafts
         a plain-English patient-safe update.
         (Safety invariant: AIReviewer can NEVER remove a deterministic flag.)
      4. Self-Evaluation gate:
         - If clean (zero blocking flags and uncertainty below threshold): stop cleanly.
         - If fixable gaps exist in secondary hospital feeds and loops remain:
           reconcile unlinked records and re-evaluate in the next pass.
         - Otherwise (unresolvable gaps, red flags, ambiguity, or loop cap reached):
           pause and escalate to the clinician HITL review queue.
    """

    def __init__(
        self,
        data_checker: DataCheckerAgent | None = None,
        deterministic_validator: DeterministicValidatorAgent | None = None,
        ai_reviewer: AIReviewerBase | None = None,
    ) -> None:
        self.data_checker = data_checker or DataCheckerAgent()
        self.deterministic_validator = (
            deterministic_validator or DeterministicValidatorAgent()
        )
        self.ai_reviewer = ai_reviewer or SimulatedClinicalAIReviewer()

    def run_validation_loop(
        self,
        patient: SyntheticPatient,
        max_loops: int = 3,
        operating_scope: OperatingScope = OperatingScope.ADMIN_ONLY,
    ) -> ConductorEvaluation:
        max_loops = max(1, min(max_loops, 5))
        spec = STAGE_SPECS[patient.current_stage]
        proposed_next = spec.next_stage

        trace: list[LoopTraceStep] = []
        self_corrected_all: dict[str, object] = {}
        final_flags: list[ValidationFlag] = []
        final_uncertainty: float = 0.0
        final_draft: PatientSafeUpdate | None = None
        passes_run = 0

        for pass_num in range(1, max_loops + 1):
            passes_run = pass_num

            # Step A: Inspect current stage record
            present, missing = self.data_checker.inspect_stage(patient)
            trace.append(
                LoopTraceStep(
                    pass_number=pass_num,
                    agent=self.data_checker.name,
                    action="inspect_stage_completeness",
                    outcome="ok" if not missing else "gaps_detected",
                    flags_count=len(missing),
                    details=(
                        f"Present: {len(present)}/{len(spec.mandatory_fields)} mandatory fields. "
                        + (f"Missing: {', '.join(missing)}." if missing else "All mandatory fields present.")
                    ),
                )
            )

            # Step B: Deterministic hard safety floor
            det_flags = self.deterministic_validator.evaluate(
                patient, operating_scope=operating_scope
            )
            trace.append(
                LoopTraceStep(
                    pass_number=pass_num,
                    agent=self.deterministic_validator.name,
                    action=f"evaluate_hard_safety_rules ({operating_scope.value})",
                    outcome="clean" if not det_flags else "flagged",
                    flags_count=len(det_flags),
                    details=(
                        f"All rules passed in '{operating_scope.value}' scope."
                        if not det_flags
                        else "; ".join(f"[{f.severity.value}] {f.code}" for f in det_flags)
                    ),
                )
            )

            # Step C: Pluggable AI reviewer (additive only — cannot clear det_flags)
            if operating_scope == OperatingScope.ADMIN_ONLY:
                ai_result = SimulatedClinicalAIReviewer.template_review(patient.current_stage)
                review_agent = "StageTemplate"
            else:
                ai_result = self.ai_reviewer.review(
                    patient=patient.model_copy(deep=True),
                    deterministic_flags=[flag.model_copy(deep=True) for flag in det_flags],
                    target_stage_for_patient=patient.current_stage,
                    operating_scope=operating_scope,
                )
                review_agent = self.ai_reviewer.name
            # Combine deterministically so AI can NEVER remove deterministic flags
            combined_flags = list(det_flags) + list(ai_result.flags)
            final_flags = combined_flags
            final_uncertainty = ai_result.uncertainty_score
            final_draft = ai_result.draft_patient_update

            trace.append(
                LoopTraceStep(
                    pass_number=pass_num,
                    agent=review_agent,
                    action="draft_patient_update",
                    outcome=(
                        "clean"
                        if not ai_result.flags
                        and ai_result.uncertainty_score < UNCERTAINTY_HITL_THRESHOLD
                        else "uncertain_or_flagged"
                    ),
                    flags_count=len(ai_result.flags),
                    details=f"Uncertainty={ai_result.uncertainty_score:.2f}. {ai_result.rationale}",
                )
            )

            # Step D: Self-evaluation decision
            blocking_flags = [f for f in combined_flags if f.severity in BLOCKING_SEVERITIES]
            is_clean = (
                len(blocking_flags) == 0
                and final_uncertainty < UNCERTAINTY_HITL_THRESHOLD
            )

            if is_clean:
                trace.append(
                    LoopTraceStep(
                        pass_number=pass_num,
                        agent="PathwayConductor",
                        action="self_evaluate_loop_exit",
                        outcome="pass_clean_awaiting_signoff",
                        flags_count=0,
                        details=(
                            "Validation loop passed with zero blocking flags and low uncertainty. "
                            "Ready for clinician sign-off before advancing or updating patient view."
                        ),
                    )
                )
                return ConductorEvaluation(
                    patient_id=patient.patient_id,
                    operating_scope=operating_scope,
                    current_stage=patient.current_stage,
                    proposed_next_stage=proposed_next,
                    passes_run=passes_run,
                    self_corrected_fields=self_corrected_all,
                    flags=final_flags,
                    uncertainty_score=final_uncertainty,
                    requires_hitl_pause=False,
                    prompt_message=f"Checks in {operating_scope.value} mode are complete. Review before advancing or publishing.",
                    draft_patient_update=final_draft,
                    loop_trace=trace,
                )

            # Check if any missing fields can be self-corrected from secondary hospital feeds
            auto_resolvable_fields = [
                f.field_name
                for f in det_flags
                if f.code == "MISSING_MANDATORY_FIELD"
                and f.can_auto_resolve
                and f.field_name
            ]

            if auto_resolvable_fields and pass_num < max_loops:
                rec = self.data_checker.reconcile_from_secondary_feeds(
                    patient, auto_resolvable_fields
                )
                if rec.reconciled_fields:
                    self_corrected_all.update(rec.reconciled_fields)
                    trace.append(
                        LoopTraceStep(
                            pass_number=pass_num,
                            agent="PathwayConductor",
                            action="self_correct_from_secondary_feeds",
                            outcome="reconciled_and_rechecking",
                            flags_count=len(rec.remaining_missing_fields),
                            details=(
                                f"Reconciled fields from secondary hospital feeds: "
                                f"{', '.join(rec.reconciled_fields.keys())}. Re-running validation loop."
                            ),
                        )
                    )
                    continue

            # Otherwise cannot self-correct further (or reached max_loops): pause for HITL
            reason = (
                "Loop limit reached with unresolved flags."
                if pass_num == max_loops and auto_resolvable_fields
                else "Outstanding findings require a review."
            )
            trace.append(
                LoopTraceStep(
                    pass_number=pass_num,
                    agent="PathwayConductor",
                    action="pause_for_hitl",
                    outcome="paused_for_hitl",
                    flags_count=len(blocking_flags),
                    details=f"{reason} Escalating to clinician HITL review queue.",
                )
            )
            break

        assert final_draft is not None
        return ConductorEvaluation(
            patient_id=patient.patient_id,
            operating_scope=operating_scope,
            current_stage=patient.current_stage,
            proposed_next_stage=proposed_next,
            passes_run=passes_run,
            self_corrected_fields=self_corrected_all,
            flags=final_flags,
            uncertainty_score=final_uncertainty,
            requires_hitl_pause=True,
            prompt_message="Review these flagged items before finalizing.",
            draft_patient_update=final_draft,
            loop_trace=trace,
        )
