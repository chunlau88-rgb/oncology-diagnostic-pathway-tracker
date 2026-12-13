from __future__ import annotations

import uuid
from typing import Any

from app.agents.conductor import ConductorEvaluation, PathwayConductor
from app.database import TrackerDatabase
from app.models import (
    AuditEntry,
    FlagSeverity,
    HITLDecisionRequest,
    HITLReviewItem,
    HITLStatus,
    OperatingScope,
    PatientSafeUpdate,
    PathwayStage,
    SyntheticPatient,
    WorkflowStatus,
    utc_now_iso,
)
from app.pathway_config import STAGE_SPECS


class SafetyGateBlockedError(PermissionError):
    """Raised if any code path tries to bypass the clinician HITL sign-off gate."""


class PathwayOrchestrator:
    """Top-level Orchestrator managing diagnostic pathway progression and the HITL safety gate.

    Core invariants:
      1. No flagged or paused case can advance or publish patient updates without clinician sign-off.
      2. Even clean cases never auto-publish patient-facing updates without explicit human approval.
      3. Every evaluation, self-correction, pause, and clinician sign-off is logged in the audit trail.
    """

    def __init__(
        self,
        db: TrackerDatabase,
        conductor: PathwayConductor | None = None,
    ) -> None:
        self.db = db
        self.conductor = conductor or PathwayConductor()

    def _log_audit(
        self,
        patient_id: str,
        actor: str,
        event_type: str,
        summary: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.db.add_audit(
            AuditEntry(
                entry_id=f"AUD-{uuid.uuid4().hex[:8].upper()}",
                patient_id=patient_id,
                actor=actor,
                event_type=event_type,
                summary=summary,
                metadata=metadata or {},
            )
        )

    def evaluate_patient(
        self,
        patient_id: str,
        max_loops: int = 3,
        operating_scope: OperatingScope = OperatingScope.ADMIN_ONLY,
    ) -> dict[str, Any]:
        with self.db.transaction():
            return self._evaluate_patient(patient_id, max_loops, operating_scope)

    def _evaluate_patient(
        self, patient_id: str, max_loops: int, operating_scope: OperatingScope
    ) -> dict[str, Any]:
        patient = self.db.get_patient(patient_id)
        if patient is None:
            raise KeyError(f"Synthetic patient '{patient_id}' not found.")

        if patient.workflow_status == WorkflowStatus.COMPLETED:
            return {
                "patient": patient,
                "evaluation": None,
                "review_item": None,
                "message": "Pathway already completed and signed off.",
            }

        existing_pending = self.db.get_pending_review_for_patient(patient_id)
        if (existing_pending and existing_pending.operating_scope == OperatingScope.CLINICAL_ASSIST_RESEARCH
                and operating_scope == OperatingScope.ADMIN_ONLY):
            raise ValueError("A research review is pending. Record its disposition before switching to administrative checks.")

        evaluation: ConductorEvaluation = self.conductor.run_validation_loop(
            patient=patient, max_loops=max_loops, operating_scope=operating_scope
        )

        # Persist updated patient state (including any self-corrected fields)
        patient.last_flags = evaluation.flags
        patient.last_uncertainty_score = evaluation.uncertainty_score
        patient.last_loop_trace = evaluation.loop_trace
        patient.workflow_status = (
            WorkflowStatus.PAUSED_FOR_HITL
            if evaluation.requires_hitl_pause
            else WorkflowStatus.READY_TO_ADVANCE
        )
        patient.updated_at = utc_now_iso()
        self.db.save_patient(patient)

        if existing_pending:
            existing_pending.status = HITLStatus.SUPERSEDED
            self.db.save_review(existing_pending)
        review_item = HITLReviewItem(
            review_id=f"REV-{uuid.uuid4().hex.upper()}",
            patient_id=patient.patient_id,
            operating_scope=evaluation.operating_scope,
            current_stage=evaluation.current_stage,
            proposed_next_stage=evaluation.proposed_next_stage,
            prompt_message=evaluation.prompt_message,
            status=HITLStatus.PENDING,
            flags=evaluation.flags,
            uncertainty_score=evaluation.uncertainty_score,
            loop_passes_run=evaluation.passes_run,
            loop_trace=evaluation.loop_trace,
            draft_patient_update=evaluation.draft_patient_update,
            draft_version=2,
        )
        self.db.save_review(review_item)

        if evaluation.self_corrected_fields:
            self._log_audit(
                patient_id=patient.patient_id,
                actor="PathwayConductor",
                event_type="SELF_CORRECTION",
                summary=(
                    f"Self-corrected {len(evaluation.self_corrected_fields)} field(s) "
                    f"from secondary hospital feeds: {', '.join(evaluation.self_corrected_fields.keys())}."
                ),
                metadata={"reconciled_fields": sorted(evaluation.self_corrected_fields)},
            )

        self._log_audit(
            patient_id=patient.patient_id,
            actor="PathwayOrchestrator",
            event_type="HITL_PAUSED" if evaluation.requires_hitl_pause else "READY_FOR_SIGNOFF",
            summary=evaluation.prompt_message,
            metadata={
                "review_id": review_item.review_id,
                "operating_scope": evaluation.operating_scope.value,
                "passes_run": evaluation.passes_run,
                "flags_count": len(evaluation.flags),
                "uncertainty_score": evaluation.uncertainty_score,
            },
        )

        return {
            "patient": patient,
            "evaluation": evaluation,
            "review_item": review_item,
        }

    def evaluate_batch(
        self,
        patient_ids: list[str] | None = None,
        max_loops: int = 3,
        operating_scope: OperatingScope = OperatingScope.ADMIN_ONLY,
    ) -> dict[str, Any]:
        with self.db.transaction():
            return self._evaluate_batch(patient_ids, max_loops, operating_scope)

    def _evaluate_batch(
        self, patient_ids: list[str] | None, max_loops: int, operating_scope: OperatingScope
    ) -> dict[str, Any]:
        if patient_ids is None:
            targets = [
                p.patient_id
                for p in self.db.list_patients()
                if p.workflow_status != WorkflowStatus.COMPLETED
            ]
        else:
            targets = patient_ids

        paused_ids: list[str] = []
        ready_ids: list[str] = []
        self_corrected_ids: list[str] = []
        results: list[dict[str, Any]] = []

        for pid in targets:
            res = self.evaluate_patient(
                pid, max_loops=max_loops, operating_scope=operating_scope
            )
            ev: ConductorEvaluation | None = res["evaluation"]
            if ev is not None:
                if ev.self_corrected_fields:
                    self_corrected_ids.append(pid)
                if ev.requires_hitl_pause:
                    paused_ids.append(pid)
                else:
                    ready_ids.append(pid)
            results.append(
                {
                    "patient_id": pid,
                    "workflow_status": res["patient"].workflow_status.value,
                    "passes_run": ev.passes_run if ev else 0,
                    "flags_count": len(ev.flags) if ev else 0,
                    "self_corrected_fields": list(ev.self_corrected_fields.keys()) if ev else [],
                    "review_id": res["review_item"].review_id if res["review_item"] else None,
                    "prompt_message": ev.prompt_message if ev else res.get("message", ""),
                }
            )

        batch_prompt = (
            f"Batch paused: {len(paused_ids)} case(s) flagged. Review these flagged items before finalizing."
            if paused_ids
            else f"Batch check clean: {len(ready_ids)} case(s) ready for clinician sign-off."
        )

        return {
            "operating_scope": operating_scope.value,
            "total_evaluated": len(targets),
            "paused_for_hitl_count": len(paused_ids),
            "paused_patient_ids": paused_ids,
            "ready_for_signoff_count": len(ready_ids),
            "ready_patient_ids": ready_ids,
            "self_corrected_patient_ids": self_corrected_ids,
            "batch_prompt": batch_prompt,
            "results": results,
        }

    def attempt_direct_advance(self, patient_id: str) -> None:
        """Explicitly enforces the HITL safety gate against any autonomous bypass attempt."""
        patient = self.db.get_patient(patient_id)
        if patient is None:
            raise KeyError(f"Synthetic patient '{patient_id}' not found.")

        self._log_audit(
            patient_id=patient.patient_id,
            actor="SafetyGate",
            event_type="AUTONOMOUS_ADVANCE_BLOCKED",
            summary="Blocked attempt to advance pathway or update patient view without clinician HITL sign-off.",
            metadata={"workflow_status": patient.workflow_status.value},
        )
        raise SafetyGateBlockedError(
            f"Blocked: Case '{patient_id}' cannot advance stage or publish a patient update "
            "without explicit clinician HITL sign-off."
        )

    def submit_hitl_decision(
        self, review_id: str, request: HITLDecisionRequest
    ) -> dict[str, Any]:
        with self.db.transaction():
            return self._submit_hitl_decision(review_id, request)

    def _submit_hitl_decision(
        self, review_id: str, request: HITLDecisionRequest
    ) -> dict[str, Any]:
        review = self.db.get_review(review_id)
        if review is None:
            raise KeyError(f"HITL review '{review_id}' not found.")
        if review.status != HITLStatus.PENDING:
            raise ValueError(f"Review '{review_id}' has already been decided ({review.status.value}).")

        patient = self.db.get_patient(review.patient_id)
        if patient is None:
            raise KeyError(f"Synthetic patient '{review.patient_id}' not found.")

        if not request.clinician_name.strip():
            raise ValueError("Enter a synthetic reviewer alias.")
        if patient.current_stage != review.current_stage:
            raise ValueError("The stage has changed. Run a fresh evaluation before signing off.")
        if request.decision == "approve" and request.publish_patient_update:
            if review.draft_version < 2 or review.draft_patient_update.stage != patient.current_stage:
                raise ValueError("Refresh the review to generate a draft for the current stage before publishing.")

        if request.resolved_field_updates:
            if request.decision != "hold":
                raise ValueError("Choose Hold to save corrections, then run a fresh check before approval.")
            missing = {f.field_name for f in review.flags if f.code == "MISSING_MANDATORY_FIELD"}
            if not request.resolved_field_updates.keys() <= missing:
                raise ValueError("Corrections must refer to fields marked missing in this review.")
            patient.stage_data.update(request.resolved_field_updates)

        # Safety check: approving a case with a CRITICAL_RED_FLAG requires a documented clinical action comment
        has_critical = any(
            f.severity == FlagSeverity.CRITICAL_RED_FLAG for f in review.flags
        )
        if (
            request.decision == "approve"
            and has_critical
            and not request.clinician_comment.strip()
        ):
            raise ValueError(
                "Critical acute oncology red flag present: clinician must enter a "
                "documented safety action comment before signing off."
            )
        if (request.decision == "approve" and not request.clinician_comment.strip()
                and any(f.severity == FlagSeverity.HIGH_RISK for f in review.flags)):
            raise ValueError("Record a reason before approving a review with a high-risk flag.")

        now = utc_now_iso()
        review.reviewed_by = request.clinician_name.strip()
        review.reviewed_at = now
        review.clinician_comment = request.clinician_comment.strip()

        if request.decision == "approve":
            review.status = HITLStatus.APPROVED

            # Advance clinical stage only if clinician chose to advance
            if request.advance_stage:
                spec = STAGE_SPECS[patient.current_stage]
                if spec.next_stage is not None:
                    patient.current_stage = spec.next_stage
                    patient.workflow_status = WorkflowStatus.ACTIVE
                else:
                    patient.workflow_status = WorkflowStatus.COMPLETED
                # Clear previous stage's flags once signed off & advanced
                patient.last_flags = []
            else:
                patient.workflow_status = WorkflowStatus.ACTIVE

            # Publish patient-facing update ONLY when clinician explicitly ticks publish
            if request.publish_patient_update:
                draft = review.draft_patient_update
                published_update = PatientSafeUpdate(
                    stage=draft.stage,
                    stage_label=draft.stage_label,
                    summary=(request.edited_patient_summary or draft.summary).strip(),
                    next_step=(request.edited_patient_next_step or draft.next_step).strip(),
                    approved_by=review.reviewed_by,
                    approved_at=now,
                    published=True,
                )
                patient.published_patient_update = published_update
                review.draft_patient_update = published_update
                review.patient_update_published = True

            self._log_audit(
                patient_id=patient.patient_id,
                actor=review.reviewed_by,
                event_type="HITL_APPROVED",
                summary=(
                    f"Clinician signed off review {review.review_id}. "
                    f"Stage now '{patient.current_stage.value}' "
                    f"(status: {patient.workflow_status.value}). "
                    f"Patient view published: {request.publish_patient_update}."
                ),
                metadata={
                    "review_id": review.review_id,
                    "advance_stage": request.advance_stage,
                    "publish_patient_update": request.publish_patient_update,
                    "reason_recorded": bool(review.clinician_comment),
                },
            )

        elif request.decision == "hold":
            review.status = HITLStatus.HELD
            patient.workflow_status = WorkflowStatus.PAUSED_FOR_HITL
            self._log_audit(
                patient_id=patient.patient_id,
                actor=review.reviewed_by,
                event_type="HITL_HELD",
                summary="Reviewer placed the case on hold pending further information.",
                metadata={"review_id": review.review_id},
            )

        else:  # reject
            review.status = HITLStatus.REJECTED
            patient.workflow_status = WorkflowStatus.PAUSED_FOR_HITL
            self._log_audit(
                patient_id=patient.patient_id,
                actor=review.reviewed_by,
                event_type="HITL_REJECTED",
                summary="Reviewer rejected progression.",
                metadata={"review_id": review.review_id},
            )

        patient.updated_at = now
        self.db.save_review(review)
        self.db.save_patient(patient)

        return {
            "review": review,
            "patient": patient,
        }
