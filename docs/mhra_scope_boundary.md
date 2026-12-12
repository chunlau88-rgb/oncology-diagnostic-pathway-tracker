# MHRA Intended Purpose & Regulatory Scope Boundary (Draft Prototype)

> **Status:** Draft educational / concept prototype using **synthetic data only**. Not UKCA/CE marked and not approved for live clinical use.

## 1. Why This Boundary Matters

Under the **UK Medical Devices Regulations 2002** and MHRA standalone software guidance, whether a pathway tracker counts as **Software as a Medical Device (SaMD)** depends on its **Intended Purpose** and whether it performs automated reasoning on individual patient data for diagnosis, monitoring, triage, or treatment decisions.

- **Typically outside SaMD (Administrative / Workflow Software):** Tracking whether required administrative steps or reports exist, monitoring operational targets (e.g. NHS 28-day Faster Diagnosis Standard deadlines), and displaying plain-English status updates explicitly authored or approved by a clinician.
- **Borderline / Likely Inside SaMD (Clinical Triage / Decision Support):** Automatically reading free-text clinical notes to detect clinical emergencies (e.g. suspected MSCC or neutropenic sepsis), detecting clinical contradictions, or computing patient-specific clinical risk/uncertainty scores — **even when a Human-in-the-Loop clinician reviews the flag**.

## 2. Two Explicit Operating Scopes Built Into This Prototype

To make this boundary transparent during discussions with a Trust Clinical Safety Officer (CSO) or digital governance team, the orchestrator supports two explicit modes (`OperatingScope` in `app/models.py`):

| Capability | `admin_only` (Administrative Non-SaMD Scope) | `clinical_assist_research` (Potential SaMD Scope) |
|---|---|---|
| Mandatory stage field completeness check | Enabled | Enabled |
| Secondary feed reconciliation (unlinked report sync) | Enabled | Enabled |
| Date sequence & NHS 28-day FDS target tracking | Enabled | Enabled |
| HITL Pause & Sign-Off Gate + immutable audit trail | Enabled | Enabled |
| Clinician-approved plain-English Patient View | Enabled | Enabled |
| Acute oncology red-flag text screening (e.g. MSCC, sepsis) | **Disabled** | Enabled |
| Clinical contradiction logic (biopsy vs histopathology) | **Disabled** | Enabled |
| AI clinical note ambiguity / uncertainty scoring | **Disabled** | Enabled |

## 3. Recommended Positioning for an Initial NHS Trust Pilot

1. **Phase 1 (Shadow / Administrative Pilot):** Position and configure the tool strictly in `admin_only` mode — an operational completeness and deadline orchestration layer that flags missing paperwork/reports and routes clinician-approved pathway updates. Still complete full **DCB0129 / DCB0160**, **DTAC**, and **DPIA** governance with the local Trust.
2. **Phase 2 (If Clinical Red-Flag Screening or AI Note Triage Is Desired):** Treat the tool as potential **SaMD** and seek formal MHRA qualification advice before any live deployment, budgeting for **ISO 13485** (QMS), **IEC 62304** (software lifecycle), **ISO 14971** (risk management), and formal clinical evaluation.

## 4. Explicit Out-of-Scope Statements (Never Permitted in Either Mode)

- Never diagnoses cancer or rules out malignancy.
- Never autonomously discharges a patient from a cancer pathway.
- Never modifies clinical treatment plans or prescribes medication.
- Never publishes clinical findings to a patient without explicit clinician sign-off.
