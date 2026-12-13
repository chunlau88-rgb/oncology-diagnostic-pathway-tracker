# Proposed NHS Copilot Studio workflow

**Design for discussion with a Trust in England.** The local demo uses synthetic inputs, an in-process reviewer and SQLite. Copilot Studio, Power Automate, Teams, NHS patient channels and Trust feeds are proposed integrations. A major design decision is who can see clinical information once it is copied into an approval card, a notification or a workflow history.

## Proposed data flow

```mermaid
flowchart LR
    A["Trust pathway system and verified reports"] --> B["Read-only connector and case matching"]
    B --> C["Completeness and deadline checks"]
    C --> D["Restricted staff worklist"]
    D --> E["Authenticated reviewer decision"]
    E --> F["Record internal decision in the Trust system"]
    E --> G["Separate authorisation for the patient message"]
    G --> H["Approved patient communication channel"]
```

The cancer waiting times lead should nominate the authoritative pathway record and clock. An alert would link the authorised reviewer to the worklist. The notification should carry only the minimum information necessary. A staff member would check the current case, resolve or explain findings and record a decision. Patient communication would require a separate review of the recipient, text, timing and chosen channel.

## Prototype to proposed implementation

| Local component | Decision for the Trust's app development team |
|---|---|
| `app/pathway_config.py`, validator and conductor | Agree the local administrative milestones with cancer services. Either run the versioned Python checks behind a secured service or reimplement them in Power Platform and verify equivalent behaviour against the same scenarios. |
| `app/adapters/fhir_adapter.py` and CSV import | The sample Bundle and Task illustrate data exchange. Agree the sender, fields, identifiers, profile versions and terminology with the interface owner. Test matching, amendments, failures and interoperability against the selected Trust systems. |
| `app/agents/orchestrator.py` and the review queue | If using asynchronous Teams approvals, authenticate the responder, check access to the individual case and bind the decision to the version that was reviewed. Define expiry, duplicate handling, escalation and the response to a changed report or an unattended queue. |
| `/api/patients/{id}/patient-view` | Use a Trust-approved patient channel with verified identity. Demonstrate that a draft, stale approval or internal stage change cannot send a message. Verify accessible alternatives and reconciliation after failed delivery. |
| SQLite review and event records | Agree the clinical system of record, retention and recovery before storing any copy in Dataverse, Teams, connector histories or platform telemetry. Specify which records the Trust can use to reconstruct a decision. |

## Decisions specific to Copilot Studio

- **Product owner and clinical lead.** Record the purpose of the proposed application, the functions exposed through its connectors and whether any output will change clinical decisions. A Trust's Microsoft 365 licence gives no product-specific qualification decision for a custom tracker. [MHRA scope review](mhra_scope_boundary.md)
- **Information governance lead.** Map data processed by each connector, tenant, environment, prompt, log and recipient. Document supplier terms, access, transfers, retention and incident ownership. NHS England's template covers enterprise Microsoft 365 Copilot and asks organisations to assess risk by use case. A custom Studio agent and its flows require their own assessment. [NHS England Copilot DPIA guidance](https://digital.nhs.uk/data-and-information/information-governance/templates/microsoft-365-copilot-template-dpia)
- **Platform security and clinical safety leads.** Test restricted connector permissions, environment policies, authentication, case-level access and monitoring with invented cases. Rehearse wrong-recipient delivery, stale approvals, outages and recovery. Record the evidence and remaining risks for the Trust's deployment decision. [Safety and governance review](clinical_safety_hazard_log.md)
