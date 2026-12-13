from __future__ import annotations

import io
import json
import urllib.error
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents.ai_reviewer import SimulatedClinicalAIReviewer, build_ai_reviewer
from app.agents.conductor import PathwayConductor
from app.agents.ollama_reviewer import OllamaMedGemmaReviewer
from app.agents.orchestrator import PathwayOrchestrator
from app.database import TrackerDatabase
from app.main import create_app
from app.models import FlagSeverity, OperatingScope, PathwayStage
from app.pathway_config import STAGE_SPECS
from app.synthetic_data import build_synthetic_cohort


class _FakeHTTPResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _chat_response(content_obj: dict[str, Any]) -> _FakeHTTPResponse:
    return _FakeHTTPResponse({"message": {"content": json.dumps(content_obj)}})


def _make_orchestrator(reviewer: OllamaMedGemmaReviewer) -> PathwayOrchestrator:
    db = TrackerDatabase(":memory:")
    for p in build_synthetic_cohort():
        db.save_patient(p)
    return PathwayOrchestrator(db=db, conductor=PathwayConductor(ai_reviewer=reviewer))


def test_build_ai_reviewer_modes() -> None:
    assert isinstance(build_ai_reviewer("simulated"), SimulatedClinicalAIReviewer)
    ollama = build_ai_reviewer("ollama", ollama_model="medgemma2:latest")
    assert isinstance(ollama, OllamaMedGemmaReviewer)
    assert ollama.model == "medgemma2:latest"
    with pytest.raises(ValueError, match="Unsupported AI_REVIEWER_MODE"):
        build_ai_reviewer("invalid_mode")


def test_ollama_reviewer_is_never_called_in_admin_only_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_if_called(*args: object, **kwargs: object) -> None:
        raise AssertionError("Ollama must not be called in admin_only mode")

    monkeypatch.setattr("urllib.request.urlopen", fail_if_called)
    orch = _make_orchestrator(OllamaMedGemmaReviewer(model="medgemma2:latest"))
    res = orch.evaluate_patient("SYN-004", operating_scope=OperatingScope.ADMIN_ONLY)
    assert res["evaluation"].requires_hitl_pause is False
    assert res["evaluation"].uncertainty_score == 0.0


def test_ollama_reviewer_clean_case_and_safe_patient_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_requests: list[dict[str, Any]] = []

    def fake_urlopen(req: Any, timeout: float = 0) -> _FakeHTTPResponse:
        captured_requests.append(json.loads(req.data.decode("utf-8")))
        return _chat_response(
            {
                "uncertainty_score": 0.08,
                "ambiguity_or_risk_detected": False,
                "flag_severity": "none",
                "flag_message": "",
                "rationale": "Referral fields and notes are complete and consistent.",
                "draft_patient_summary": "Your hospital team has received your referral and is reviewing the details.",
                "draft_patient_next_step": "A specialist will review your referral and arrange any initial appointments.",
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    orch = _make_orchestrator(OllamaMedGemmaReviewer(model="medgemma2:latest"))
    res = orch.evaluate_patient("SYN-001", operating_scope=OperatingScope.CLINICAL_ASSIST_RESEARCH)
    ev = res["evaluation"]

    assert len(captured_requests) == 1
    assert captured_requests[0]["model"] == "medgemma2:latest"
    assert captured_requests[0]["think"] is False
    assert ev.requires_hitl_pause is False
    assert ev.flags == []
    assert ev.uncertainty_score == 0.08
    assert ev.draft_patient_update.summary == "Your hospital team has received your referral and is reviewing the details."


def test_ollama_reviewer_flags_ambiguous_notes(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(req: Any, timeout: float = 0) -> _FakeHTTPResponse:
        return _chat_response(
            {
                "uncertainty_score": 0.78,
                "ambiguity_or_risk_detected": True,
                "flag_severity": "high_risk",
                "flag_message": "Histology is inconclusive with possible re-biopsy and deferred MDT plan.",
                "rationale": "Inconclusive histology and deferred MDT management require clinician review.",
                "draft_patient_summary": "Your specialist team is continuing to review your case.",
                "draft_patient_next_step": "Your clinical team will update you once the review is complete.",
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    orch = _make_orchestrator(OllamaMedGemmaReviewer(model="medgemma2:latest"))
    res = orch.evaluate_patient("SYN-004", operating_scope=OperatingScope.CLINICAL_ASSIST_RESEARCH)
    ev = res["evaluation"]

    assert ev.requires_hitl_pause is True
    assert ev.uncertainty_score == 0.78
    assert any(
        f.code == "AI_AMBIGUOUS_CLINICAL_TEXT" and f.severity == FlagSeverity.HIGH_RISK
        for f in ev.flags
    )


def test_ollama_reviewer_cannot_clear_deterministic_red_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(req: Any, timeout: float = 0) -> _FakeHTTPResponse:
        return _chat_response(
            {
                "uncertainty_score": 0.0,
                "ambiguity_or_risk_detected": False,
                "flag_severity": "none",
                "flag_message": "",
                "rationale": "Model mistakenly reported no concerns.",
                "draft_patient_summary": "Suspected MSCC with weakness needs urgent scan.",
                "draft_patient_next_step": "Possible cancer emergency.",
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    orch = _make_orchestrator(OllamaMedGemmaReviewer(model="medgemma2:latest"))
    res = orch.evaluate_patient("SYN-005", operating_scope=OperatingScope.CLINICAL_ASSIST_RESEARCH)
    ev = res["evaluation"]

    # Deterministic MSCC red flag MUST remain intact
    assert ev.requires_hitl_pause is True
    assert any(f.code == "ACUTE_ONCOLOGY_RED_FLAG" for f in ev.flags)
    # Unsafe drafted patient text MUST fall back to vetted stage template
    spec = STAGE_SPECS[PathwayStage.TRIAGE]
    assert ev.draft_patient_update.summary == spec.patient_safe_summary
    assert ev.draft_patient_update.next_step == spec.patient_safe_next_step


def test_ollama_reviewer_fails_safe_on_connection_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(req: Any, timeout: float = 0) -> _FakeHTTPResponse:
        raise urllib.error.URLError("Connection refused")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    orch = _make_orchestrator(OllamaMedGemmaReviewer(model="medgemma2:latest"))
    res = orch.evaluate_patient("SYN-001", operating_scope=OperatingScope.CLINICAL_ASSIST_RESEARCH)
    ev = res["evaluation"]

    assert ev.requires_hitl_pause is True
    assert ev.uncertainty_score == 1.0
    assert any(f.code == "AI_REVIEWER_UNAVAILABLE" for f in ev.flags)


def test_api_config_and_status_report_ollama_reviewer(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_urlopen(req: Any, timeout: float = 0) -> _FakeHTTPResponse:
        return _FakeHTTPResponse({"models": [{"name": "medgemma2:latest"}]})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    app = create_app(
        db_path=tmp_path / "ollama_test.db",
        enable_research=True,
        ai_reviewer_mode="ollama",
    )
    with TestClient(app) as client:
        cfg = client.get("/api/config").json()
        assert cfg["ai_reviewer_mode"] == "ollama"
        assert cfg["ollama_model"] == "medgemma2:latest"
        assert "medgemma2:latest" in cfg["ai_reviewer_name"]

        status = client.get("/api/ai-reviewer/status").json()
        assert status["mode"] == "ollama"
        assert status["reachable"] is True
        assert status["model_available"] is True
