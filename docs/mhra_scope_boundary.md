# Intended purpose and medical device assessment

**Assessment context, 13 December 2026.** This local demonstrator is for developers and clinical staff learning how pathway review works on invented oncology cases. A user imports or selects a synthetic referral, checks simulated milestones and approves a sample update. This version is unsuitable for clinical care, emergency detection or national waiting-time reporting. [Tracker overview](../README.md)

## Functions to assess

| Configuration | Function | Significance for the assessment |
|---|---|---|
| `admin_only` (default) | Checks whether fields are present, reconciles simulated reports and flags elapsed time. A reviewer can approve an internal stage and separately publish a template update. | Describe exactly what the proposed output means and what staff would do with it. An incorrect message or stage can still delay follow-up or disclose information prematurely. |
| `clinical_assist_research` | Adds patient-specific keyword screening for possible acute oncology emergencies, contradiction checks and an uncertainty score. | Use on real cases to influence triage or escalation could bring the software within medical device regulation. The score has no validated clinical interpretation. |

[Certain] MHRA assesses software against its intended medical purpose. Its guidance asks manufacturers to specify the function, target population, intended users and use environment. Clinician review, a mode name or the choice of hosting platform cannot settle the qualification of the product. [MHRA software guidance](https://www.gov.uk/government/publications/medical-devices-software-applications-apps) and [MHRA intended purpose guidance](https://www.gov.uk/government/publications/crafting-an-intended-purpose-in-the-context-of-software-as-a-medical-device-samd)

## Decision before a proposed NHS use

The prospective manufacturer and Trust clinical lead should record the exact version, enabled functions, users, patient population and decisions each output would inform. Include clinical alerts, missing-result prompts, reconciliation, suggested next steps and patient wording in the assessment. Record who can enable the research functions and how the intended configuration will be verified.

For deployment in England, the manufacturer should document its qualification decision under the UK Medical Devices Regulations 2002 as amended. Where the product qualifies, determine its classification, applicable conformity assessment, registration and ongoing monitoring obligations before supply or use as applicable. Escalate borderline questions for specialist regulatory advice. Reassess when enabling a clinical function, introducing a live model or changing who acts on an output. [UK Medical Devices Regulations 2002](https://www.legislation.gov.uk/uksi/2002/618/contents) and [MHRA guidance on regulating medical devices in the UK](https://www.gov.uk/guidance/regulating-medical-devices-in-the-uk)

The clinical safety and local assurance work also covers administrative failures that could harm a patient. Owners and outstanding actions are in the [clinical safety hazard log](clinical_safety_hazard_log.md).
