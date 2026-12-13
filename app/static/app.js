const state = {
  config: null,
  reviewerStatus: null,
  patients: [],
  selectedPatientId: null,
  selectedDetail: null,
  audit: [],
};

async function withBusy(btn, busyLabel, fn) {
  if (!btn) return fn();
  const original = btn.textContent;
  btn.disabled = true;
  btn.textContent = busyLabel;
  try {
    return await fn();
  } finally {
    btn.disabled = false;
    btn.textContent = original;
  }
}

function renderReviewerBadge() {
  const el = document.getElementById("ai-reviewer-badge");
  if (!el || !state.config) return;
  const st = state.reviewerStatus;
  el.classList.remove("ok", "warn");

  if (state.config.ai_reviewer_mode === "ollama") {
    const model = state.config.ollama_model || "medgemma2:latest";
    if (st && st.reachable && st.model_available) {
      el.classList.add("ok");
      el.textContent = `Local Model: ${model} (Ollama ready)`;
    } else if (st && st.reachable && !st.model_available) {
      el.classList.add("warn");
      el.textContent = `Ollama: ${model} not installed`;
    } else {
      el.classList.add("warn");
      el.textContent = `Ollama unreachable (${model} — fail-safe HITL)`;
    }
  } else {
    el.textContent = `AI Reviewer: ${state.config.ai_reviewer_name || "Simulated"}`;
  }
}

async function api(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.detail || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

function showToast(message, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.classList.remove("hidden", "error");
  if (isError) el.classList.add("error");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 4500);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function formatStatusLabel(status) {
  const map = {
    active: "Active",
    paused_for_hitl: "Paused for HITL",
    ready_to_advance: "Ready for Sign-Off",
    completed: "Completed",
  };
  return map[status] || status;
}

// --- Tabs ---
document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
    if (btn.dataset.tab === "patient") {
      loadPatientSafeView();
    }
  });
});

// --- Data loading ---
async function init() {
  state.config = await api("/api/config");
  state.reviewerStatus = await api("/api/ai-reviewer/status").catch(() => null);
  renderReviewerBadge();
  document.querySelector('#operating-scope-select option[value="clinical_assist_research"]').disabled =
    !state.config.research_enabled;
  await refreshAll();
  renderHarnessInitial();
}

async function refreshAll() {
  state.patients = await api("/api/patients");
  state.audit = await api("/api/audit?limit=40");
  renderMetrics();
  renderPatientList();
  renderPatientSelector();
  renderAuditLog();

  if (!state.selectedPatientId && state.patients.length > 0) {
    state.selectedPatientId = state.patients[0].patient_id;
  }
  if (state.selectedPatientId) {
    await loadCaseDetail(state.selectedPatientId);
  }
}

function waitingTimeLabel(wait) {
  if (wait.status === "unknown") return "Waiting time unknown";
  if (wait.status === "communicated") return `Outcome recorded at day ${wait.days}`;
  return `Open snapshot at day ${wait.days}`;
}

function renderMetrics() {
  const total = state.patients.length;
  const paused = state.patients.filter((p) => p.workflow_status === "paused_for_hitl").length;
  const ready = state.patients.filter((p) => p.workflow_status === "ready_to_advance").length;
  const onWatch = state.patients.filter((p) => ["watch", "over_28_days"].includes(p.waiting_time.status)).length;

  document.getElementById("clinician-metrics").innerHTML = `
    <div class="metric-chip"><strong>${total}</strong> Synthetic Cases</div>
    <div class="metric-chip"><strong>${paused}</strong> Paused for HITL</div>
    <div class="metric-chip"><strong>${ready}</strong> Ready for Sign-Off</div>
    <div class="metric-chip"><strong>${onWatch}</strong> Open snapshots at day 21+</div>
  `;

  const banner = document.getElementById("hitl-global-banner");
  if (paused > 0) {
    banner.classList.remove("hidden", "ok");
    banner.textContent = `${paused} case(s) paused for review. Open each case to see the checks that raised a flag.`;
  } else if (ready > 0) {
    banner.classList.remove("hidden");
    banner.classList.add("ok");
    banner.textContent = `${ready} case(s) awaiting sign-off after checks in their selected mode.`;
  } else {
    banner.classList.add("hidden");
  }
}

function renderPatientList() {
  const container = document.getElementById("patient-list");
  document.getElementById("cohort-count").textContent = `${state.patients.length} cases`;

  container.innerHTML = state.patients
    .map((p) => {
      const stageName = state.config.stages[p.current_stage]?.display_name || p.current_stage;
      const isSelected = p.patient_id === state.selectedPatientId;
      const flagsCount = (p.last_flags || []).length;
      const dayBadge = ["watch", "over_28_days", "unknown"].includes(p.waiting_time.status) ? "badge-warning" : "badge-info";
      return `
        <div class="patient-card-item ${isSelected ? "selected" : ""}" data-id="${escapeHtml(p.patient_id)}">
          <div class="card-top">
            <strong>${escapeHtml(p.patient_id)}</strong>
            <span class="badge badge-${escapeHtml(p.workflow_status)}">${escapeHtml(formatStatusLabel(p.workflow_status))}</span>
          </div>
          <div style="font-size:0.86rem; font-weight:600; margin-bottom:4px;">${escapeHtml(p.case_label)}</div>
          <div class="muted">${escapeHtml(stageName)}</div>
          <div style="margin-top:6px; display:flex; gap:6px; flex-wrap:wrap;">
            <span class="badge ${dayBadge}">${waitingTimeLabel(p.waiting_time)}</span>
            ${flagsCount > 0 ? `<span class="badge badge-high_risk">${flagsCount} flag(s)</span>` : ""}
          </div>
        </div>
      `;
    })
    .join("");

  container.querySelectorAll(".patient-card-item").forEach((card) => {
    card.addEventListener("click", () => {
      state.selectedPatientId = card.dataset.id;
      renderPatientList();
      loadCaseDetail(state.selectedPatientId);
    });
  });
}

async function loadCaseDetail(patientId) {
  state.selectedDetail = await api(`/api/patients/${encodeURIComponent(patientId)}`);
  renderCaseInspector();
}

function renderCaseInspector() {
  const container = document.getElementById("case-inspector");
  if (!state.selectedDetail) {
    container.innerHTML = `<div class="empty-state">Select a synthetic case to inspect.</div>`;
    return;
  }

  const p = state.selectedDetail.patient;
  const review = state.selectedDetail.pending_review;
  const order = state.config.pathway_order;
  const currentIdx = order.indexOf(p.current_stage);
  const stageSpec = state.config.stages[p.current_stage];

  const stageBarHtml = order
    .map((st, idx) => {
      const cls =
        p.workflow_status === "completed" || idx < currentIdx
          ? "done"
          : idx === currentIdx
          ? "current"
          : "";
      return `<div class="stage-pill ${cls}">${escapeHtml(state.config.stages[st].display_name)}</div>`;
    })
    .join("");

  const fieldsHtml = stageSpec.mandatory_fields
    .map((fieldKey) => {
      const val = p.stage_data[fieldKey];
      const label = stageSpec.field_labels[fieldKey] || fieldKey;
      const isMissing = val === undefined || val === null || val === "" || val === false || ["pending", "incomplete", "missing", "tbc"].includes(String(val).toLowerCase());
      return `
        <div class="kv-item ${isMissing ? "missing" : ""}">
          <span class="kv-label">${escapeHtml(label)}</span>
          <strong>${isMissing ? "MISSING / INCOMPLETE" : escapeHtml(String(val))}</strong>
        </div>
      `;
    })
    .join("");

  const flags = p.last_flags || [];
  const trace = p.last_loop_trace || [];
  const flagsHtml =
    flags.length > 0
      ? flags
          .map(
            (f) => `
            <div class="flag-item sev-${escapeHtml(f.severity)}">
              <div style="display:flex; justify-content:space-between; gap:8px; margin-bottom:4px;">
                <span class="badge badge-${escapeHtml(f.severity)}">${escapeHtml(f.severity.replaceAll("_", " "))}</span>
                <span class="badge badge-source">${f.source === "deterministic_rule" ? "Deterministic Safety Rule" : "AI Reviewer"}</span>
              </div>
              <strong>${escapeHtml(f.code)}:</strong> ${escapeHtml(f.message)}
            </div>
          `
          )
          .join("")
      : trace.length > 0
      ? `<div style="color:#146c2e; font-weight:600; font-size:0.86rem;">Evaluation passed — 0 flags raised.</div>`
      : `<div class="muted">Not evaluated yet. Click "Run Validation Loop" to evaluate this stage.</div>`;

  const traceHtml =
    trace.length > 0
      ? `<div class="trace-list">
          ${trace
            .map(
              (t) => `
              <div class="trace-step">
                <strong>Pass ${t.pass_number} &middot; ${escapeHtml(t.agent)}</strong>
                <span class="badge badge-source">${escapeHtml(t.outcome)}</span>
                <div style="margin-top:3px;">${escapeHtml(t.details)}</div>
              </div>
            `
            )
            .join("")}
        </div>`
      : `<div class="muted">Validation loop has not been run on this case yet.</div>`;

  // HITL Sign-Off Box
  let hitlHtml = "";
  if (review) {
    const isPaused = p.workflow_status === "paused_for_hitl";
    const needsReason = (review.flags || []).some((f) => ["high_risk", "critical_red_flag"].includes(f.severity));
    const missingFields = (review.flags || [])
      .filter((f) => f.code === "MISSING_MANDATORY_FIELD" && f.field_name)
      .map((f) => f.field_name);

    const resolveInputsHtml = missingFields
      .map(
        (fieldKey) => `
        <div class="form-row">
          <label>Choose Hold to save a correction for <code>${escapeHtml(fieldKey)}</code></label>
          <input type="text" class="resolve-field-input" data-field="${escapeHtml(fieldKey)}" placeholder="e.g. Confirmed / Completed" />
        </div>
      `
      )
      .join("");

    hitlHtml = `
      <div class="hitl-box ${isPaused ? "paused" : ""}">
        <div class="panel-header" style="margin-bottom:8px;">
          <h3 style="margin:0;">Human-in-the-Loop (HITL) Sign-Off Gate</h3>
          <span class="badge badge-${isPaused ? "high_risk" : "ready_to_advance"}">${escapeHtml(review.review_id)}</span>
        </div>
        <p style="margin:0 0 10px; font-weight:600;">${escapeHtml(review.prompt_message)}</p>
        <p class="muted" style="margin:0 0 12px;">
          Passes run: <strong>${review.loop_passes_run}</strong> &middot;
          Review mode: <strong>${review.operating_scope === "admin_only" ? "Administrative checks (clinical screening off)" : "Synthetic research checks"}</strong> &middot;
          Proposed next stage: <strong>${review.proposed_next_stage ? escapeHtml(state.config.stages[review.proposed_next_stage].display_name) : "Complete Pathway"}</strong>
        </p>

        <div class="form-row">
          <label for="hitl-clinician-name">Synthetic reviewer alias</label>
          <input type="text" id="hitl-clinician-name" placeholder="e.g. Demo reviewer A" />
        </div>

        ${resolveInputsHtml}

        <div class="form-row">
          <label for="hitl-comment">
            Clinician Review Comment ${needsReason ? '<strong style="color:#a61b1b;">(Required for approval)</strong>' : "(Optional)"}
          </label>
          <textarea id="hitl-comment" rows="2" placeholder="${needsReason ? "Record the reason for approval and any action taken in this synthetic case." : "Record clinical rationale or follow-up plan..."}"></textarea>
        </div>

        <label class="checkbox-row">
          <input type="checkbox" id="hitl-advance-stage" ${isPaused ? "" : "checked"} />
          <span>Advance internal clinical pathway to next stage upon approval</span>
        </label>

        <label class="checkbox-row">
          <input type="checkbox" id="hitl-publish-patient" />
          <span><strong>Publish plain-English update to Patient View</strong> (separate release gate)</span>
        </label>

        <div class="patient-preview-box">
          <div style="font-size:0.8rem; font-weight:700; color:#003087; margin-bottom:6px;">
            Draft update for the reviewed stage
          </div>
          <div class="form-row">
            <label for="hitl-patient-summary">Plain-English Summary</label>
            <textarea id="hitl-patient-summary" rows="2">${escapeHtml(review.draft_patient_update.summary)}</textarea>
          </div>
          <div class="form-row" style="margin-bottom:0;">
            <label for="hitl-patient-next">Expected Next Step</label>
            <textarea id="hitl-patient-next" rows="2">${escapeHtml(review.draft_patient_update.next_step)}</textarea>
          </div>
        </div>

        <div class="decision-buttons">
          <button class="btn btn-success" id="btn-hitl-approve">Approve &amp; Sign Off</button>
          <button class="btn btn-warning" id="btn-hitl-hold">Hold Pending Info</button>
          <button class="btn btn-danger" id="btn-hitl-reject">Reject Progression</button>
          <button class="btn btn-secondary" id="btn-test-bypass">Test Safety Gate (Try Bypass)</button>
        </div>
      </div>
    `;
  }

  container.innerHTML = `
    <div class="panel-header">
      <div>
        <h2>${escapeHtml(p.patient_id)} &mdash; ${escapeHtml(p.case_label)}</h2>
        <div class="muted">
          Tumour stream: <strong>${escapeHtml(p.suspected_tumour_stream)}</strong> &middot;
          Referral: <strong>${escapeHtml(p.referral_date)}</strong> &middot;
          <strong>${waitingTimeLabel(p.waiting_time)}</strong>
        </div>
      </div>
      <div style="display:flex; gap:8px;">
        <button class="btn btn-primary" id="btn-eval-single">Run Validation Loop</button>
      </div>
    </div>

    <div class="stage-bar">${stageBarHtml}</div>

    <h3>Mandatory Stage Data (${escapeHtml(stageSpec.display_name)})</h3>
    <div class="kv-grid">${fieldsHtml}</div>

    <h3>Internal notes</h3>
    <div class="notes-box">${escapeHtml(p.clinician_notes || "No notes recorded.")}</div>

    <h3>Validation Flags (Deterministic Safety Floor + AI Reviewer)</h3>
    <div class="flag-list">${flagsHtml}</div>

    <h3>Level 4 Self-Evaluating Validation Loop Trace</h3>
    ${traceHtml}

    ${hitlHtml}
  `;

  // Wire buttons
  const evalSingleBtn = document.getElementById("btn-eval-single");
  evalSingleBtn.addEventListener("click", async () => {
    const scope = document.getElementById("operating-scope-select").value;
    const busyText =
      scope === "clinical_assist_research" && state.config?.ai_reviewer_mode === "ollama"
        ? `Reviewing with ${state.config.ollama_model || "MedGemma 2"}…`
        : "Running…";
    await withBusy(evalSingleBtn, busyText, async () => {
      try {
        const res = await api(
          `/api/orchestrator/evaluate/${encodeURIComponent(p.patient_id)}?operating_scope=${encodeURIComponent(scope)}`,
          { method: "POST" }
        );
        showToast(`[${scope}] ${res.summary.prompt_message}`, res.summary.requires_hitl_pause);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });

  if (review) {
    const submitDecision = async (decision) => {
      const clinician_name = document.getElementById("hitl-clinician-name").value.trim();
      const clinician_comment = document.getElementById("hitl-comment").value.trim();
      const advance_stage = document.getElementById("hitl-advance-stage").checked;
      const publish_patient_update = document.getElementById("hitl-publish-patient").checked;
      const edited_patient_summary = document.getElementById("hitl-patient-summary").value.trim();
      const edited_patient_next_step = document.getElementById("hitl-patient-next").value.trim();

      const resolved_field_updates = {};
      document.querySelectorAll(".resolve-field-input").forEach((inp) => {
        if (inp.value.trim()) {
          resolved_field_updates[inp.dataset.field] = inp.value.trim();
        }
      });

      try {
        await api(`/api/hitl/reviews/${encodeURIComponent(review.review_id)}/decide`, {
          method: "POST",
          body: JSON.stringify({
            clinician_name,
            decision,
            clinician_comment,
            advance_stage,
            publish_patient_update,
            edited_patient_summary,
            edited_patient_next_step,
            resolved_field_updates,
          }),
        });
        showToast(`Decision '${decision.toUpperCase()}' recorded for ${p.patient_id}.`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    };

    document.getElementById("btn-hitl-approve").addEventListener("click", () => submitDecision("approve"));
    document.getElementById("btn-hitl-hold").addEventListener("click", () => submitDecision("hold"));
    document.getElementById("btn-hitl-reject").addEventListener("click", () => submitDecision("reject"));
    document.getElementById("btn-test-bypass").addEventListener("click", async () => {
      try {
        await api(`/api/orchestrator/test-bypass/${encodeURIComponent(p.patient_id)}`, {
          method: "POST",
        });
        showToast("Unexpectedly allowed bypass!", true);
      } catch (err) {
        showToast(`Safety Gate Confirmed (HTTP ${err.status}): ${err.message}`);
        await refreshAll();
      }
    });
  }
}

function renderAuditLog() {
  const el = document.getElementById("audit-log-list");
  if (!state.audit.length) {
    el.innerHTML = `<div class="muted">No audit events yet. Run a validation check to populate the trail.</div>`;
    return;
  }
  el.innerHTML = state.audit
    .map(
      (a) => `
      <div class="audit-row">
        <div>
          <strong>${escapeHtml(a.patient_id)}</strong> &middot;
          <span class="badge badge-source">${escapeHtml(a.event_type)}</span>
          ${escapeHtml(a.summary)}
          <span class="muted">(${escapeHtml(a.actor)})</span>
        </div>
        <div class="muted" style="white-space:nowrap;">${escapeHtml(a.timestamp)}</div>
      </div>
    `
    )
    .join("");
}

// --- Patient Safe View ---
function renderPatientSelector() {
  const sel = document.getElementById("patient-view-select");
  const current = sel.value || (state.patients[0] && state.patients[0].patient_id) || "";
  sel.innerHTML = state.patients
    .map(
      (p) =>
        `<option value="${escapeHtml(p.patient_id)}">${escapeHtml(p.patient_id)}</option>`
    )
    .join("");
  if (current) sel.value = current;
}

async function loadPatientSafeView() {
  const sel = document.getElementById("patient-view-select");
  const pid = sel.value;
  if (!pid) return;
  const card = document.getElementById("patient-view-card");
  card.textContent = "Loading approved update…";
  const data = await api(`/api/patients/${encodeURIComponent(pid)}/patient-view`);
  if (sel.value !== pid) return;
  const pub = data.published_update;

  const milestonesHtml = data.milestones
    .map((m, idx) => {
      const icon = m.state === "completed" ? "✓" : m.state === "current" ? "●" : String(idx + 1);
      return `
        <li class="patient-stage-item ${escapeHtml(m.state)}">
          <span class="stage-dot">${icon}</span>
          <div>
            <div>${escapeHtml(m.label)}</div>
            <div class="muted" style="font-size:0.78rem;">${m.state === "completed" ? "Completed" : m.state === "current" ? "Current stage" : "Upcoming"}</div>
          </div>
        </li>
      `;
    })
    .join("");

  card.innerHTML = `
    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
      <div>
        <h2 style="margin:0;">Your Diagnostic Pathway Tracker</h2>
        <div class="muted">Synthetic Case Reference: <strong>${escapeHtml(data.patient_id)}</strong></div>
      </div>
      <span class="badge badge-source">Staff preview</span>
    </div>

    ${
      pub
        ? `
        <div class="patient-message-box">
          <div style="font-size:0.82rem; font-weight:700; color:#003087; text-transform:uppercase;">Current Status: ${escapeHtml(pub.stage_label)}</div>
          <p style="margin:8px 0;">${escapeHtml(pub.summary)}</p>
          <p style="margin:8px 0 0;"><strong>What happens next:</strong> ${escapeHtml(pub.next_step)}</p>
          <div class="muted" style="margin-top:10px; font-size:0.78rem;">
            Reviewed and published by: <strong>${escapeHtml(pub.approved_by || "Clinical Team")}</strong> &middot; ${escapeHtml(pub.approved_at || "")}
          </div>
        </div>
      `
        : `<div class="patient-message-box">Your clinician has not published an update yet.</div>`
    }

    <h3>Diagnostic Pathway Stages</h3>
    <ul class="patient-stage-list">${milestonesHtml}</ul>

    <p class="muted" style="margin-top:14px;">${escapeHtml(data.notice)}</p>
  `;
}

document.getElementById("patient-view-select").addEventListener("change", loadPatientSafeView);

// --- Validation Harness ---
function renderHarnessInitial() {
  const container = document.getElementById("harness-results");
  container.innerHTML = state.config.validation_scenarios
    .map(
      (s) => `
      <div class="scenario-card">
        <div class="card-top">
          <strong>${escapeHtml(s.patient_id)} &mdash; ${escapeHtml(s.title)}</strong>
          <span class="badge badge-info">Pending Run</span>
        </div>
        <p class="muted" style="margin:6px 0;">${escapeHtml(s.clinical_verification_goal)}</p>
        <div style="font-size:0.8rem;">
          Expected passes: <strong>${s.expected_passes}</strong> &middot;
          Expected HITL pause: <strong>${s.expected_paused ? "YES" : "NO"}</strong>
        </div>
      </div>
    `
    )
    .join("");
}

async function runHarness() {
  const btn = document.getElementById("btn-run-harness");
  const busyText =
    state.config?.ai_reviewer_mode === "ollama"
      ? `Running 7 scenarios with ${state.config.ollama_model || "MedGemma 2"}…`
      : "Running 7 scenarios…";
  await withBusy(btn, busyText, async () => {
    try {
      const res = await api("/api/harness/run-all", { method: "POST" });
      const summaryEl = document.getElementById("harness-summary");
      const reviewerLabel = res.ai_reviewer_name ? ` [${escapeHtml(res.ai_reviewer_name)}]` : "";
      summaryEl.innerHTML = `
        <div class="alert-banner ${res.all_passed ? "ok" : ""}">
          Clinical Validation Harness Result${reviewerLabel}: ${res.passed_count} / ${res.total_scenarios} scenarios PASSED
          ${res.all_passed ? "(All self-correction, uncertainty, red-flag, and HITL bypass-blocking invariants verified.)" : "(Some invariants failed — inspect below.)"}
        </div>
      `;

      document.getElementById("harness-results").innerHTML = res.scenarios
        .map(
          (s) => `
          <div class="scenario-card ${s.passed ? "pass" : "fail"}">
            <div class="card-top">
              <strong>${escapeHtml(s.patient_id)} &mdash; ${escapeHtml(s.title)}</strong>
              <span class="badge ${s.passed ? "badge-ready_to_advance" : "badge-high_risk"}">${s.passed ? "PASS" : "FAIL"}</span>
            </div>
            <p class="muted" style="margin:6px 0;">${escapeHtml(s.clinical_verification_goal)}</p>
            <div style="font-size:0.82rem; display:grid; gap:4px;">
              <div>Loop passes: <strong>${s.actual.passes}</strong> (expected ${s.expected.passes})</div>
              <div>HITL pause triggered: <strong>${s.actual.paused ? "YES" : "NO"}</strong> (expected ${s.expected.paused ? "YES" : "NO"})</div>
              <div>Self-corrected fields: <strong>${s.actual.self_corrected.length ? escapeHtml(s.actual.self_corrected.join(", ")) : "none"}</strong></div>
              <div>Safety gate bypass blocked: <strong>${s.checks.bypass_gate_blocked ? "YES (403)" : "NO"}</strong></div>
              <div>Uncertainty score: <strong>${Number(s.actual.uncertainty_score ?? 0).toFixed(2)}</strong></div>
              <div>Flags raised: <strong>${s.actual.flag_codes.length ? escapeHtml(s.actual.flag_codes.join(", ")) : "none"}</strong></div>
            </div>
          </div>
        `
        )
        .join("");

      showToast(`Validation harness complete: ${res.passed_count}/${res.total_scenarios} passed.`, !res.all_passed);
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

// --- Global Buttons ---
const batchBtn = document.getElementById("btn-run-batch");
batchBtn.addEventListener("click", async () => {
  const scope = document.getElementById("operating-scope-select").value;
  const busyText =
    scope === "clinical_assist_research" && state.config?.ai_reviewer_mode === "ollama"
      ? `Running batch with ${state.config.ollama_model || "MedGemma 2"}…`
      : "Running batch…";
  await withBusy(batchBtn, busyText, async () => {
    try {
      const res = await api("/api/orchestrator/evaluate-batch", {
        method: "POST",
        body: JSON.stringify({ max_loops: 3, operating_scope: scope }),
      });
      showToast(`[${scope}] ${res.batch_prompt}`, res.paused_for_hitl_count > 0);
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });
});

document.getElementById("btn-reset-data").addEventListener("click", async () => {
  try {
    await api("/api/harness/reset", { method: "POST" });
    showToast("Synthetic cohort reset to initial baseline.");
    await refreshAll();
  } catch (err) {
    showToast(err.message, true);
  }
});

document.getElementById("btn-refresh-audit").addEventListener("click", refreshAll);
document.getElementById("btn-run-harness").addEventListener("click", runHarness);

// --- Import Data (CSV / FHIR) ---
document.getElementById("csv-file-input").addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  document.getElementById("csv-text-input").value = await file.text();
  showToast(`Loaded '${file.name}' into preview. Click 'Import CSV Cases' to run PII check and import.`);
});

document.getElementById("btn-load-sample-csv").addEventListener("click", async () => {
  try {
    const res = await fetch("/api/import/csv-template");
    document.getElementById("csv-text-input").value = await res.text();
    showToast("Loaded synthetic CSV example into preview.");
  } catch (err) {
    showToast(err.message, true);
  }
});

document.getElementById("btn-import-csv").addEventListener("click", async () => {
  const csv_text = document.getElementById("csv-text-input").value.trim();
  const auto_evaluate = document.getElementById("csv-auto-eval").checked;
  const operating_scope = document.getElementById("operating-scope-select").value;
  const box = document.getElementById("csv-import-result");

  if (!csv_text) {
    showToast("Select a .csv file or click 'Load Example CSV' first.", true);
    return;
  }

  try {
    const res = await api("/api/import/csv", {
      method: "POST",
      body: JSON.stringify({ csv_text, auto_evaluate, operating_scope, max_loops: 3 }),
    });
    box.classList.remove("hidden", "error");
    const batchMsg = res.batch_summary ? ` ${res.batch_summary.batch_prompt}` : "";
    box.innerHTML = `
      <strong>Imported ${res.imported_count} synthetic case(s):</strong>
      ${escapeHtml(res.imported_patient_ids.join(", "))}.${escapeHtml(batchMsg)}
      <div style="margin-top:6px;">Switch to <strong>Clinician View</strong> to review them in the cohort list.</div>
    `;
    showToast(`Imported ${res.imported_count} synthetic CSV case(s).`);
    if (res.imported_patient_ids.length > 0) {
      state.selectedPatientId = res.imported_patient_ids[0];
    }
    await refreshAll();
  } catch (err) {
    box.classList.remove("hidden");
    box.classList.add("error");
    box.innerHTML = `<strong>Import Blocked:</strong> ${escapeHtml(err.message)}`;
    showToast(err.message, true);
  }
});

document.getElementById("fhir-file-input").addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  document.getElementById("fhir-json-input").value = await file.text();
  showToast(`Loaded '${file.name}' into FHIR JSON preview.`);
});

document.getElementById("btn-load-sample-fhir").addEventListener("click", async () => {
  try {
    const bundle = await api("/api/adapters/fhir/sample-bundle");
    document.getElementById("fhir-json-input").value = JSON.stringify(bundle, null, 2);
    showToast("Loaded synthetic FHIR R4 Bundle into preview.");
  } catch (err) {
    showToast(err.message, true);
  }
});

document.getElementById("btn-import-fhir").addEventListener("click", async () => {
  const raw = document.getElementById("fhir-json-input").value.trim();
  const operating_scope = document.getElementById("operating-scope-select").value;
  const box = document.getElementById("fhir-import-result");

  if (!raw) {
    showToast("Load the sample FHIR bundle or select a .json file first.", true);
    return;
  }

  let bundle;
  try {
    bundle = JSON.parse(raw);
  } catch {
    box.classList.remove("hidden");
    box.classList.add("error");
    box.innerHTML = `<strong>Invalid JSON:</strong> Check the FHIR Bundle syntax.`;
    return;
  }

  try {
    const res = await api(
      `/api/adapters/fhir/ingest-and-evaluate?operating_scope=${encodeURIComponent(operating_scope)}`,
      { method: "POST", body: JSON.stringify(bundle) }
    );
    box.classList.remove("hidden", "error");
    box.innerHTML = `
      <strong>Ingested ${escapeHtml(res.patient.patient_id)}</strong> (scope: ${escapeHtml(res.operating_scope)}, passes: ${res.summary.passes_run}).
      <div>${escapeHtml(res.summary.prompt_message)}</div>
      <div style="margin-top:6px;"><strong>Sample FHIR task for this synthetic case</strong></div>
      <pre>${escapeHtml(JSON.stringify(res.fhir_task, null, 2))}</pre>
    `;
    showToast(`FHIR bundle ${res.patient.patient_id} ingested and evaluated.`);
    state.selectedPatientId = res.patient.patient_id;
    await refreshAll();
  } catch (err) {
    box.classList.remove("hidden");
    box.classList.add("error");
    box.innerHTML = `<strong>FHIR Ingest Blocked:</strong> ${escapeHtml(err.message)}`;
    showToast(err.message, true);
  }
});

init();
