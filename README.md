# Oncology Diagnostic Pathway Tracker

**Local learning prototype for synthetic cases only.** Anyone with access to the running service can reach staff functions. Use invented cases and reviewer details throughout, including imports, comments and patient updates. A submission made through the demo is not a verified clinician decision. [Prototype API](app/main.py)

## What the tracker demonstrates

A pathway coordinator can follow a fictional referral through triage, investigations, multidisciplinary team (MDT) review and discussion of the outcome. The tracker checks required fields, reconciles simulated reports, and asks a reviewer to approve, hold or reject progression. Publishing the reviewed stage to the simulated patient view requires a separate choice.

The intermediate milestones at days 3, 5, 14 and 21 are examples chosen for this demo. For an ordinary urgent suspected-cancer referral in England, receipt by the first seeing provider is day zero. The Faster Diagnosis Standard measures whether the patient was told of a cancer diagnosis or that cancer was ruled out within 28 days. Day 28 is within the standard. The demo shows the wait at the supplied scenario snapshot. A recorded communication date stops that example clock. If the case is marked complete without a usable communication date, its timing is unknown. National exceptions and adjustments are outside the calculation. The Trust's cancer waiting times system is the authoritative record. [NHS England cancer waiting times guidance, sections 1.1 and 2](https://www.england.nhs.uk/long-read/national-cancer-waiting-times-monitoring-dataset-guidance/)

## Run locally

From the project directory with its Python environment installed, start the service and open [the local tracker](http://127.0.0.1:8000).

```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The default is `admin_only`. To make clinical research checks available for custom synthetic cases, start the local server with `TRACKER_ENABLE_RESEARCH=1` in its environment, then select `clinical_assist_research` for that evaluation. The built-in seven-case harness uses its own temporary research database and can run with the default server setting.

### Run locally with MedGemma 2 via Ollama

To use your local `medgemma2:latest` model served by Ollama for `clinical_assist_research` reviews and the seven-case validation harness:

```bash
TRACKER_ENABLE_RESEARCH=1 AI_REVIEWER_MODE=ollama OLLAMA_MODEL=medgemma2:latest \
  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Optional environment variables: `OLLAMA_BASE_URL` (default `http://127.0.0.1:11434`), `OLLAMA_TIMEOUT_SECONDS` (default `60`), and `OLLAMA_THINK` (default `false` for faster structured JSON responses; set `true` to enable MedGemma 2 thinking tokens). In `admin_only` mode, Ollama is never called. If Ollama is unreachable, the reviewer fails safely (`AI_REVIEWER_UNAVAILABLE`) and pauses the case for clinician review. Deterministic safety flags can never be cleared by the model.

Run the automated synthetic checks with the following command.

```bash
.venv/bin/pytest -v
```

## Components and test inputs

| Component | What it does |
|---|---|
| [Data checker](app/agents/data_checker.py) and [validator](app/agents/deterministic_validator.py) | Check configured fields, dates and simulated secondary-source updates. |
| [Local reviewer](app/agents/ai_reviewer.py) and [conductor](app/agents/conductor.py) | Prepare template updates and run a bounded series of checks. The additional note-screening rules belong to the synthetic clinical research mode. The supplied reviewer runs locally. |
| [Orchestrator](app/agents/orchestrator.py) and [database](app/database.py) | Record reviews and decisions, control stage progression and publication, and store a local, resettable event history. |
| [Synthetic scenarios](app/synthetic_data.py) | Provide seven invented cases for the research test harness. Their results describe software behaviour on these examples. |
| [CSV importer](app/adapters/csv_adapter.py) and [FHIR adapter](app/adapters/fhir_adapter.py) | Accept synthetic examples. Download a CSV from `GET /api/import/csv-template` or a sample Bundle from `GET /api/adapters/fhir/sample-bundle`. Import checks can miss identifying information. NHS interface and UK Core profile conformance are unverified. |

## NHS England governance review

The important gaps are staff identity and permissions, an accountable clinical safety case, and assurance for the intended workflow. The following reviews describe the evidence needed for any proposal involving NHS systems or patients.

- [Intended purpose and MHRA assessment](docs/mhra_scope_boundary.md) covers the administrative default and the clinical research features.
- [Clinical safety hazard log and outstanding decisions](docs/clinical_safety_hazard_log.md) assigns actions for the developer, Trust clinical safety officer, cancer services, information governance and procurement.
- [Copilot Studio design proposal](docs/nhs_copilot_studio_blueprint.md) identifies further risks from Teams approvals, connector access and patient messages. The working demo has no NHS or Copilot integration.
