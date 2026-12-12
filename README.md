# Oncology Diagnostic Pathway Tracker (Level 4 Multi-Agent Prototype)

> **Strictly for synthetic test data and learning.** Do not enter real patient-identifiable information (PII) or use for live clinical decision-making.

## Overview

A local Level 4 multi-agent prototype modelling a synthetic **NHS 28-day Faster Diagnosis Standard (FDS)** oncology pathway across five stages:

1. Urgent Referral Received (Target Day 3)
2. Clinical Triage & Safety Screen (Target Day 5)
3. Diagnostic Imaging & Tissue Sampling (Target Day 14)
4. Multidisciplinary Team (MDT) Review (Target Day 21)
5. Diagnosis Communicated & Plan Agreed (Target Day 28)

## Level 4 Architecture

| Module | Role |
|---|---|
| `app/agents/data_checker.py` | Inspects stage completeness and reconciles verified unlinked results from simulated secondary hospital feeds (PACS/LIMS). Never invents missing values. |
| `app/agents/deterministic_validator.py` | **Hard safety floor** — deterministic rules checking mandatory fields, impossible date orders, ECOG range, clinical contradictions, 28-day FDS breaches, and acute oncology red flags (e.g. suspected MSCC, neutropenic sepsis, SVC obstruction). |
| `app/agents/ai_reviewer.py` | Pluggable AI reviewer (`AIReviewerBase`) with a local v1 implementation (`SimulatedClinicalAIReviewer`) that flags ambiguous/hedged notes and drafts calm plain-English patient summaries. **Cannot clear or downgrade deterministic flags.** |
| `app/agents/conductor.py` | Runs the bounded self-evaluating validation loop (max 3 passes by default): checks, self-corrects verified feed gaps, re-evaluates, and escalates unresolved/flagged/uncertain cases to HITL pause. |
| `app/agents/orchestrator.py` | Enforces the **HITL Pause & Sign-Off Gate**, blocks autonomous advancement, requires a written clinician safety comment on critical red flags, separates internal stage progression from patient-facing publication, and writes an immutable audit log. |
| `app/synthetic_data.py` | Seven strictly synthetic clinical validation scenarios (`SYN-001` to `SYN-007`). |

## How to Run Locally

```bash
# 1. Start the local web server
.venv/bin/uvicorn app.main:app --reload --port 8000
```

Then open **http://127.0.0.1:8000** in your browser.

## How to Run the Automated Clinical Validation Test Harness

```bash
.venv/bin/pytest -v
```

## NHS Governance & Interoperability Artefacts

- **MHRA Intended Purpose & Scope Boundary**: `docs/mhra_scope_boundary.md` (paired with the live `admin_only` vs `clinical_assist_research` scope switch in the API and UI).
- **DCB0129 / DCB0160 Starter Hazard Log**: `docs/clinical_safety_hazard_log.md` (maps prototype controls to clinical hazards and lists remaining Trust CSO / DTAC / DPIA prerequisites).
- **HL7 FHIR R4 (UK Core) / FDP Adapter**: `app/adapters/fhir_adapter.py` with endpoints `GET /api/adapters/fhir/sample-bundle` and `POST /api/adapters/fhir/ingest-and-evaluate` (includes a synthetic-only PII guard and emits outbound FHIR R4 `Task` worklist items).
- **Synthetic CSV Import with PII Guard**: `app/adapters/csv_adapter.py` and the **Import Data (CSV / FHIR)** tab in the web UI (includes downloadable synthetic CSV template at `GET /api/import/csv-template` and automatic rejection of PII headers/cells).
- **NHS Copilot Studio & App Dev Blueprint**: `docs/nhs_copilot_studio_blueprint.md` (1-to-1 handover guide mapping this prototype to Copilot Studio, Power Automate async Teams Approvals, and Trust Azure hosting).

## Plugging in a Live LLM Later

1. Copy `.env.example` to `.env` (already ignored by `.gitignore`) and add your API key.
2. Subclass `AIReviewerBase` in `app/agents/ai_reviewer.py` and pass it into `PathwayConductor(ai_reviewer=...)`.
3. The Conductor guarantees that even a live LLM can only *add* flags or uncertainty — it can never override `DeterministicValidatorAgent`.
