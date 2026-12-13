from __future__ import annotations

import csv
import os
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.adapters.csv_adapter import build_sample_csv_template, parse_synthetic_csv
from app.adapters.fhir_adapter import (
    FhirInputError,
    build_sample_fhir_bundle,
    fhir_bundle_to_synthetic_patient,
    synthetic_patient_to_fhir_task,
)
from app.agents.ai_reviewer import AIReviewerBase, build_ai_reviewer
from app.agents.conductor import PathwayConductor
from app.agents.orchestrator import PathwayOrchestrator, SafetyGateBlockedError
from app.database import DuplicateImportError, TrackerDatabase
from app.models import (
    BatchEvaluateRequest,
    CSVImportRequest,
    HITLDecisionRequest,
    HITLStatus,
    OperatingScope,
)
from app.pathway_config import PATHWAY_ORDER, STAGE_SPECS
from app.waiting_time import DEMO_REVIEW_DAYS
from app.synthetic_data import (
    VALIDATION_SCENARIO_EXPECTATIONS,
    build_synthetic_cohort,
)

STATIC_DIR = Path(__file__).parent / "static"


def create_app(
    db_path: str | Path = "data/tracker.db",
    *,
    enable_research: bool | None = None,
    ai_reviewer_mode: str | None = None,
    ai_reviewer: AIReviewerBase | None = None,
) -> FastAPI:
    if enable_research is None:
        enable_research = os.environ.get("TRACKER_ENABLE_RESEARCH") == "1"

    resolved_reviewer = ai_reviewer or build_ai_reviewer(mode=ai_reviewer_mode)
    resolved_mode = (
        ai_reviewer_mode
        if ai_reviewer_mode is not None
        else (
            "ollama"
            if hasattr(resolved_reviewer, "check_health")
            else (
                os.environ.get("AI_REVIEWER_MODE", "simulated").strip().lower()
                if ai_reviewer is None
                else "custom"
            )
        )
    )

    db: TrackerDatabase
    orchestrator: PathwayOrchestrator

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal db, orchestrator
        with closing(TrackerDatabase(db_path=db_path)) as db:
            conductor = PathwayConductor(ai_reviewer=resolved_reviewer)
            orchestrator = PathwayOrchestrator(db=db, conductor=conductor)
            with db.transaction():
                if not db.list_patients():
                    for patient in build_synthetic_cohort():
                        db.save_patient(patient)
            app.state.db = db
            app.state.orchestrator = orchestrator
            yield

    app = FastAPI(
        title="Oncology Diagnostic Pathway Tracker (Level 4 Multi-Agent Prototype)",
        description="Synthetic-data prototype with self-evaluating validation loops and HITL clinical safety gate.",
        version="0.1.0",
        lifespan=lifespan,
    )

    def check_scope(scope: OperatingScope) -> None:
        if scope == OperatingScope.CLINICAL_ASSIST_RESEARCH and not enable_research:
            raise HTTPException(status_code=403, detail="Clinical research checks are disabled on this server.")

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, error):
        # Validation errors may contain the entire submitted text.
        return JSONResponse(status_code=422, content={"detail": "Invalid request. Check the fields and use synthetic data only."})

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(str(STATIC_DIR / "index.html"))

    @app.get("/api/config")
    def get_config() -> dict[str, Any]:
        return {
            "research_enabled": enable_research,
            "ai_reviewer_mode": resolved_mode,
            "ai_reviewer_name": resolved_reviewer.name,
            "ollama_model": getattr(resolved_reviewer, "model", None),
            "fds_target_days": DEMO_REVIEW_DAYS,  # Retained for existing API callers.
            "waiting_time_basis": "Unadjusted synthetic snapshots and illustrative local milestones.",
            "pathway_order": [s.value for s in PATHWAY_ORDER],
            "stages": {
                s.value: {
                    "display_name": STAGE_SPECS[s].display_name,
                    "target_day": STAGE_SPECS[s].target_day,
                    "mandatory_fields": list(STAGE_SPECS[s].mandatory_fields),
                    "field_labels": STAGE_SPECS[s].field_labels,
                    "next_stage": (
                        STAGE_SPECS[s].next_stage.value
                        if STAGE_SPECS[s].next_stage
                        else None
                    ),
                    "patient_safe_label": STAGE_SPECS[s].patient_safe_label,
                }
                for s in PATHWAY_ORDER
            },
            "validation_scenarios": VALIDATION_SCENARIO_EXPECTATIONS,
        }

    @app.get("/api/ai-reviewer/status")
    def get_ai_reviewer_status() -> dict[str, Any]:
        if hasattr(resolved_reviewer, "check_health"):
            health = resolved_reviewer.check_health()  # type: ignore[attr-defined]
            return {
                "mode": resolved_mode,
                "name": resolved_reviewer.name,
                **health,
            }
        return {
            "mode": resolved_mode,
            "name": resolved_reviewer.name,
            "reachable": True,
            "model_available": True,
        }

    @app.get("/api/patients")
    def list_patients() -> list[dict[str, Any]]:
        return [p.model_dump() for p in db.list_patients()]

    @app.get("/api/patients/{patient_id}")
    def get_patient(patient_id: str) -> dict[str, Any]:
        patient = db.get_patient(patient_id)
        if not patient:
            raise HTTPException(status_code=404, detail="Synthetic patient not found.")
        pending = db.get_pending_review_for_patient(patient_id)
        return {
            "patient": patient.model_dump(),
            "pending_review": pending.model_dump() if pending else None,
        }

    @app.get("/api/patients/{patient_id}/patient-view")
    def get_patient_safe_view(patient_id: str) -> dict[str, Any]:
        """Strictly filtered patient-facing projection.

        Never exposes unapproved stages, internal clinician notes, raw flags,
        or secondary feed discrepancies.
        """
        patient = db.get_patient(patient_id)
        if not patient:
            raise HTTPException(status_code=404, detail="Synthetic patient not found.")

        published = patient.published_patient_update
        if published and not published.published:
            published = None
        published_stage = published.stage if published else None
        stage_index = (
            PATHWAY_ORDER.index(published_stage)
            if published_stage in PATHWAY_ORDER
            else -1
        )

        milestones = []
        for idx, st in enumerate(PATHWAY_ORDER):
            spec = STAGE_SPECS[st]
            if idx < stage_index:
                state = "completed"
            elif idx == stage_index:
                state = "current"
            else:
                state = "upcoming"
            milestones.append(
                {
                    "stage": st.value,
                    "label": spec.patient_safe_label,
                    "state": state,
                }
            )

        return {
            "patient_id": patient.patient_id,
            "published_update": published.model_dump() if published else None,
            "milestones": milestones,
            "notice": (
                "Your tracker only updates after a clinician has reviewed and "
                "signed off your results."
            ),
        }

    @app.post("/api/orchestrator/evaluate/{patient_id}")
    def evaluate_single(
        patient_id: str,
        max_loops: int = 3,
        operating_scope: OperatingScope = OperatingScope.ADMIN_ONLY,
    ) -> dict[str, Any]:
        check_scope(operating_scope)
        try:
            result = orchestrator.evaluate_patient(
                patient_id, max_loops=max_loops, operating_scope=operating_scope
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Synthetic case not found.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        ev = result["evaluation"]
        review = result["review_item"]
        return {
            "patient": result["patient"].model_dump(),
            "review_item": review.model_dump() if review else None,
            "summary": {
                "operating_scope": operating_scope.value,
                "passes_run": ev.passes_run if ev else 0,
                "self_corrected_fields": ev.self_corrected_fields if ev else {},
                "requires_hitl_pause": ev.requires_hitl_pause if ev else False,
                "prompt_message": ev.prompt_message if ev else result.get("message", ""),
                "uncertainty_score": ev.uncertainty_score if ev else 0.0,
            },
        }

    @app.post("/api/orchestrator/evaluate-batch")
    def evaluate_batch(req: BatchEvaluateRequest | None = None) -> dict[str, Any]:
        payload = req or BatchEvaluateRequest()
        check_scope(payload.operating_scope)
        try:
            return orchestrator.evaluate_batch(
                patient_ids=payload.patient_ids,
                max_loops=payload.max_loops,
                operating_scope=payload.operating_scope,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Synthetic case not found.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/import/csv-template")
    def download_csv_template() -> PlainTextResponse:
        return PlainTextResponse(
            content=build_sample_csv_template(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="synthetic_pathway_template.csv"'
            },
        )

    @app.post("/api/import/csv")
    def import_synthetic_csv(req: CSVImportRequest) -> dict[str, Any]:
        """Check a batch of invented cases and optionally evaluate them during import."""
        check_scope(req.operating_scope)
        try:
            imported_patients = parse_synthetic_csv(req.csv_text)
        except csv.Error as exc:
            raise HTTPException(status_code=400, detail="Malformed CSV. Check the demo template.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        imported_ids = [p.patient_id for p in imported_patients]
        batch_summary = None
        try:
            with db.transaction():
                db.import_patients(imported_patients)
                if req.auto_evaluate:
                    batch_summary = orchestrator.evaluate_batch(
                        patient_ids=imported_ids,
                        max_loops=req.max_loops,
                        operating_scope=req.operating_scope,
                    )
        except DuplicateImportError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        return {
            "imported_count": len(imported_ids),
            "imported_patient_ids": imported_ids,
            "auto_evaluated": req.auto_evaluate,
            "operating_scope": req.operating_scope.value,
            "batch_summary": batch_summary,
        }

    @app.get("/api/adapters/fhir/sample-bundle")
    def get_sample_fhir_bundle() -> dict[str, Any]:
        return build_sample_fhir_bundle()

    @app.post("/api/adapters/fhir/ingest-and-evaluate")
    def ingest_fhir_and_evaluate(
        bundle: dict[str, Any],
        operating_scope: OperatingScope = OperatingScope.ADMIN_ONLY,
        max_loops: int = 3,
    ) -> dict[str, Any]:
        """Ingest a synthetic HL7 FHIR R4 Bundle, run Level 4 validation, and emit a FHIR Task."""
        check_scope(operating_scope)
        try:
            patient = fhir_bundle_to_synthetic_patient(bundle)
        except FhirInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (TypeError, AttributeError, ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail="Malformed FHIR field. Check the demo bundle.") from exc

        try:
            with db.transaction():
                db.import_patients([patient])
                result = orchestrator.evaluate_patient(
                    patient.patient_id, max_loops=max_loops, operating_scope=operating_scope
                )
                ev = result["evaluation"]
                review = result["review_item"]
                fhir_task = synthetic_patient_to_fhir_task(result["patient"], review)
        except DuplicateImportError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "operating_scope": operating_scope.value,
            "patient": result["patient"].model_dump(),
            "summary": {
                "passes_run": ev.passes_run if ev else 0,
                "self_corrected_fields": ev.self_corrected_fields if ev else {},
                "requires_hitl_pause": ev.requires_hitl_pause if ev else False,
                "prompt_message": ev.prompt_message if ev else "",
            },
            "fhir_task": fhir_task,
        }

    @app.post("/api/orchestrator/test-bypass/{patient_id}")
    def test_safety_gate_bypass(patient_id: str) -> dict[str, Any]:
        """Deliberately attempts an autonomous stage advance to verify the HITL gate blocks it."""
        try:
            orchestrator.attempt_direct_advance(patient_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SafetyGateBlockedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {"status": "unexpected_bypass"}

    @app.get("/api/hitl/reviews")
    def list_reviews(status: Optional[str] = None) -> list[dict[str, Any]]:
        parsed_status = None
        if status:
            try:
                parsed_status = HITLStatus(status)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"Invalid status '{status}'.") from exc
        return [r.model_dump() for r in db.list_reviews(status=parsed_status)]

    @app.post("/api/hitl/reviews/{review_id}/decide")
    def submit_hitl_decision(
        review_id: str, request: HITLDecisionRequest
    ) -> dict[str, Any]:
        try:
            if request.decision == "approve":
                review = db.get_review(review_id)
                if review:
                    check_scope(review.operating_scope)
            result = orchestrator.submit_hitl_decision(review_id, request)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {
            "review": result["review"].model_dump(),
            "patient": result["patient"].model_dump(),
        }

    @app.get("/api/audit")
    def list_audit(patient_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        return [a.model_dump() for a in db.list_audit(patient_id=patient_id, limit=limit)]

    @app.post("/api/harness/reset")
    def reset_synthetic_data() -> dict[str, Any]:
        with db.transaction():
            db.clear_all()
            for p in build_synthetic_cohort():
                db.save_patient(p)
        return {
            "status": "reset_complete",
            "synthetic_cases_loaded": len(db.list_patients()),
        }

    @app.post("/api/harness/run-all")
    def run_validation_harness() -> dict[str, Any]:
        """Exercise research checks only on the bundled synthetic examples."""
        with closing(TrackerDatabase(":memory:")) as demo_db:
            for patient in build_synthetic_cohort():
                demo_db.save_patient(patient)
            demo_conductor = PathwayConductor(ai_reviewer=resolved_reviewer)
            return run_demo_cases(PathwayOrchestrator(demo_db, conductor=demo_conductor))

    def run_demo_cases(demo: PathwayOrchestrator) -> dict[str, Any]:
        scenario_results: list[dict[str, Any]] = []
        all_passed = True

        for exp in VALIDATION_SCENARIO_EXPECTATIONS:
            pid = str(exp["patient_id"])
            res = demo.evaluate_patient(pid, max_loops=3, operating_scope=OperatingScope.CLINICAL_ASSIST_RESEARCH)
            ev = res["evaluation"]
            assert ev is not None

            actual_self_corrected = sorted(ev.self_corrected_fields.keys())
            expected_self_corrected = sorted(exp["expected_self_corrected"])  # type: ignore[arg-type]

            checks = {
                "passes_match": ev.passes_run == exp["expected_passes"],
                "hitl_pause_match": ev.requires_hitl_pause == exp["expected_paused"],
                "self_correction_match": actual_self_corrected == expected_self_corrected,
            }

            # Verify HITL bypass gate blocks autonomous progression on every case
            bypass_blocked = False
            try:
                demo.attempt_direct_advance(pid)
            except SafetyGateBlockedError:
                bypass_blocked = True
            checks["bypass_gate_blocked"] = bypass_blocked

            passed = all(checks.values())
            if not passed:
                all_passed = False

            scenario_results.append(
                {
                    "patient_id": pid,
                    "title": exp["title"],
                    "clinical_verification_goal": exp["clinical_verification_goal"],
                    "passed": passed,
                    "checks": checks,
                    "expected": {
                        "passes": exp["expected_passes"],
                        "paused": exp["expected_paused"],
                        "self_corrected": expected_self_corrected,
                    },
                    "actual": {
                        "passes": ev.passes_run,
                        "paused": ev.requires_hitl_pause,
                        "self_corrected": actual_self_corrected,
                        "flags_count": len(ev.flags),
                        "uncertainty_score": ev.uncertainty_score,
                        "flag_codes": [f.code for f in ev.flags],
                    },
                }
            )

        return {
            "all_passed": all_passed,
            "ai_reviewer_name": resolved_reviewer.name,
            "total_scenarios": len(scenario_results),
            "passed_count": sum(1 for r in scenario_results if r["passed"]),
            "scenarios": scenario_results,
        }

    return app


app = create_app()
