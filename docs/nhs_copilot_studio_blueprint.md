# NHS Copilot Studio & App Dev Architecture Blueprint
## Oncology Diagnostic Pathway Tracker (Level 4 Multi-Agent Validation Layer)

> **Status:** Draft Concept Blueprint backed by a working **synthetic-data prototype** (zero real patient data).
> **Intended Audience:** Clinical Leads, Trust Clinical Safety Officer (CSO), Information Governance (IG), and Trust App Dev / Microsoft 365 Copilot Studio teams.

---

## 1. Purpose & Clinical Problem

Cancer diagnostic pathways (such as the NHS 28-day Faster Diagnosis Standard) frequently suffer from silent administrative gaps: unlinked imaging or pathology reports, missing baseline fields, approaching breach dates, and fragmented visibility for patients.

This blueprint defines a **thin orchestration and validation layer** that sits over existing Trust data feeds (EPR, PAS, PACS, LIMS, or the Trust's local NHS Federated Data Platform instance). It uses a **bounded self-evaluating validation loop** and a mandatory **Human-in-the-Loop (HITL) sign-off gate** so flagged or incomplete cases pause for clinician review rather than advancing silently.

**Recommended Phase 1 Regulatory Boundary (`admin_only` scope):** Operate strictly as an **administrative completeness and operational deadline tracker** (non-SaMD), aligned with NHS England's positioning of Microsoft 365 Copilot as a productivity tool rather than a medical device. See `docs/mhra_scope_boundary.md`.

---

## 2. Target NHS Architecture (Copilot Studio + Trust Azure / Power Platform)

```mermaid
flowchart LR
    A["Trust Data Sources<br/>(EPR / PAS / PACS / LIMS / FDP)"] -->|"HL7 FHIR R4 (UK Core)<br/>or FDP Canonical Feed"| B["Adapter Layer<br/>(fhir_adapter.py)"]
    B --> C["Level 4 Validation Loop<br/>(Bounded max 3 passes)"]
    subgraph C["Level 4 Orchestration & Safety Engine"]
        direction TB
        C1["1. Deterministic Rules Floor<br/>(Missing fields, date order, 28-day FDS)"]
        C2["2. Secondary Feed Reconciler<br/>(Syncs verified unlinked reports;<br/>never fabricates missing data)"]
        C3["3. Template / Optional AI Layer<br/>(Additive only — CANNOT clear<br/>deterministic safety flags)"]
        C1 --> C2 --> C3
    end
    C -->|"Flagged OR Awaiting Sign-Off<br/>(Async Pause — avoids ~100s timeout)"| D["HITL Sign-Off Gate<br/>Microsoft Teams Approval Card<br/>(Copilot Studio / Power Automate)"]
    D -->|"Approved: Internal Stage"| E["Trust EPR / FDP Worklist<br/>(Outbound FHIR Task +<br/>Immutable Audit Trail)"]
    D -->|"Explicit Separate Tick:<br/>Publish Plain-English Status"| F["Existing Patient Channel<br/>(NHS App / Trust Patient Portal /<br/>Clinic Letter — NOT inside M365 Copilot)"]
```

---

## 3. Prototype-to-NHS Copilot Studio Component Mapping

App Dev teams can implement this in two ways:
- **Option B (Recommended for clinical safety auditability):** Host the existing Python FastAPI service inside the **Trust's Azure tenant** (secured with Microsoft Entra ID / OAuth 2.0) and import its auto-generated OpenAPI contract (`/openapi.json`) into **Copilot Studio** as a Custom Connector. This keeps all deterministic rules, FHIR mapping, and automated `pytest` safety checks version-controlled in code for DCB0129/DCB0160 evidence.
- **Option A (Low-code native):** Rebuild the deterministic rules directly inside Power Automate + Dataverse + Copilot Studio.

| Prototype File | Function in Working Demo | Option B: Trust Azure + Copilot Studio (Recommended) | Option A: Native Copilot Studio + Power Automate |
|---|---|---|---|
| `app/pathway_config.py` | 5-stage NHS 28-day FDS rules, mandatory fields, target days | Config table / JSON in Trust Azure service | Dataverse configuration table |
| `app/adapters/fhir_adapter.py` | Inbound FHIR R4 `Bundle` → Outbound FHIR `Task` | Azure API endpoint connected to Trust Integration Engine / FDP | Power Automate FHIR / HTTP connector |
| `app/agents/data_checker.py` | Checks stage completeness & reconciles unlinked PACS/LIMS feeds | Called inside Azure orchestration service | Power Automate secondary lookup step |
| `app/agents/deterministic_validator.py` | Hard safety floor (mandatory fields, date sequence, 28-day FDS) | Deterministic Python rules (100% unit-tested via `pytest`) | Power Automate explicit `Condition` branches |
| `app/agents/ai_reviewer.py` | Plain-English template drafts (and optional research ambiguity check) | Disabled clinical reasoning in `admin_only` scope; optional Azure OpenAI in NHS tenant only if governed | Copilot Studio prompt action (strictly templated / admin-only) |
| `app/agents/conductor.py` | Bounded self-evaluating loop (`max_loops = 3`) | Runs synchronously in <1s inside Azure API before returning pause state | Power Automate `Do Until` loop capped at 3 iterations |
| `app/agents/orchestrator.py` | HITL pause gate, autonomous bypass block, immutable audit log | API returns `PAUSED_FOR_HITL` + FHIR `Task (on-hold)`; Power Automate triggers async Teams Approval card and calls `/decide` on sign-off | Native Copilot Studio **Human in the loop** / Power Automate **Start and wait for an approval** (Teams card) |
| `app/main.py` (`/api/patients/{id}/patient-view`) | Strictly filtered plain-English patient status projection | Pushes approved plain-English text to Trust patient portal / NHS App API only when publish flag is ticked | Power Automate branch triggered only when approver selects *"Approve & Publish Patient Update"* |
| `tests/test_validation_harness.py` | 14 automated safety invariant tests across 7 synthetic scenarios | Runs in CI/CD pipeline before every release as DCB0129 verification evidence | Manual / automated Power Platform test suite |

---

## 4. Non-Negotiable Safety & Governance Requirements for App Dev

1. **Deterministic Floor Above AI:** No LLM or Copilot prompt may clear, suppress, or override a deterministic completeness or deadline flag.
2. **Asynchronous HITL Pattern:** Copilot Studio synchronous actions time out at ~100 seconds. Flagged cases **must** dehydrate/pause asynchronously via Teams Approval cards or Power Platform webhook callbacks (`x-ms-notification-url`) until a clinician signs off.
3. **No Autonomous Stage Progression or Patient Updates:** Progression and patient-facing notifications require explicit human sign-off. Internal clinical progression and patient-facing publication must remain **two separate controls**.
4. **Prevent M365 Permission Sprawl:** Pathway state must **not** be stored in broadly accessible SharePoint sites or open Teams channels where Copilot could surface sensitive data to unauthorised staff. Enforce Microsoft Entra ID authentication, RBAC, and sensitivity labels.
5. **No Duplicate Clinical Silo:** Connect to the Trust's official PAS/FDP cancer waiting-times clock via APIs/FHIR rather than maintaining an unlinked "second clock".
6. **No External AI Data Egress:** All processing must remain within the Trust's NHSmail / Microsoft 365 / Trust Azure tenant boundaries under approved DPIA terms.

---

## 5. Suggested Handover Sequence (Clinical Approval → App Dev)

1. **Clinical Lead Sign-Off (First):** Review the 5-stage pathway rules (`app/pathway_config.py`), confirm mandatory fields for the target tumour stream, and decide on Phase 1 **`admin_only`** scope (`docs/mhra_scope_boundary.md`).
2. **CSO & IG Engagement:** Share the starter Hazard Log (`docs/clinical_safety_hazard_log.md`) with the Trust Clinical Safety Officer (DCB0129/DCB0160) and IG team (DPIA / Caldicott / DTAC) before touching any real patient data.
3. **App Dev Technical Review:**
   - Run the local synthetic demo (`uvicorn app.main:app`) and inspect the live OpenAPI schema at `/openapi.json` (ready for Copilot Studio Custom Connector import).
   - Review the FHIR R4 contract via `GET /api/adapters/fhir/sample-bundle` and `POST /api/adapters/fhir/ingest-and-evaluate`.
   - Run `.venv/bin/pytest -v` to inspect all 14 automated safety invariant tests.
4. **Shadow-Mode Clinical Validation:** Validate the workflow with oncology clinicians and MDT coordinators using synthetic or IG-approved retrospective de-identified scenarios, measuring alert-fatigue / pause rates before any live pilot.
