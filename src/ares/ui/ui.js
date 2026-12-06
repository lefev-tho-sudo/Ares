"use strict";

const API_TOKEN = document.querySelector('meta[name="ares-api-token"]')?.content;
if (window.location.search) {
  window.history.replaceState(null, "", window.location.pathname);
}
const state = {
  tab: "programs",
  network: "offline",
  programs: [],
  workflows: [],
  matches: [],
  reports: [],
  selectedProgramId: null,
  selectedRunId: null,
  selectedMatchId: null,
  selectedReportId: null,
  reportContent: null,
  reportFormat: "markdown",
};

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[character]);
}

function raw(value) {
  return { rawHtml: value };
}

function html(strings, ...values) {
  return strings.reduce((result, part, index) => {
    if (index >= values.length) return result + part;
    const value = values[index];
    return result + part + (
      value && typeof value === "object" && "rawHtml" in value
        ? value.rawHtml
        : escapeHtml(value)
    );
  }, "");
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set("X-ARES-Token", API_TOKEN || "");
  if (options.body !== undefined) headers.set("Content-Type", "application/json");
  const response = await fetch(path, {
    ...options,
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    credentials: "same-origin",
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || `ARES API error (${response.status})`);
  }
  return payload;
}

function showToast(message, isError = false) {
  const toast = document.getElementById("toast");
  toast.textContent = message;
  toast.style.borderColor = isError ? "var(--danger)" : "var(--cyan)";
  toast.classList.add("show");
  window.clearTimeout(showToast.timeout);
  showToast.timeout = window.setTimeout(() => toast.classList.remove("show"), 4200);
}

function selectedProgram() {
  return state.programs.find((program) => program.id === state.selectedProgramId);
}

function selectedWorkflow() {
  return state.workflows.find((run) => run.id === state.selectedRunId);
}

function selectedMatch() {
  return state.matches.find((match) => match.id === state.selectedMatchId);
}

function selectedReport() {
  return state.reports.find((report) => report.id === state.selectedReportId);
}

function setBusy(button, busy, label) {
  if (!button) return;
  if (busy) {
    button.dataset.originalLabel = button.textContent;
    button.disabled = true;
    button.textContent = label;
  } else {
    button.disabled = false;
    if (button.dataset.originalLabel) {
      button.textContent = button.dataset.originalLabel;
      delete button.dataset.originalLabel;
    }
  }
}

async function loadState() {
  const result = await api("/api/state");
  state.network = result.network_mode;
  document.getElementById("net-mode").value = result.network_mode;
  document.getElementById("schema-version").textContent =
    `LOCAL-FIRST • SCHEMA v${result.schema_version}`;
  const ollama = document.getElementById("ollama-status");
  const dot = document.getElementById("ollama-dot");
  ollama.textContent = result.ollama.reachable
    ? `${result.ollama.model} disponible`
    : "Indisponible";
  dot.classList.toggle("locked", !result.ollama.reachable);
  dot.style.background = result.ollama.reachable ? "var(--success)" : "var(--warning)";
  dot.style.boxShadow = result.ollama.reachable
    ? "0 0 8px var(--success)"
    : "0 0 8px var(--warning)";
}

async function loadPrograms() {
  state.programs = await api("/api/programs");
  if (!state.programs.some((program) => program.id === state.selectedProgramId)) {
    state.selectedProgramId = state.programs[0]?.id ?? null;
  }
  render();
}

async function loadWorkflows() {
  state.workflows = await api("/api/workflows");
  if (!state.workflows.some((run) => run.id === state.selectedRunId)) {
    state.selectedRunId = state.workflows[0]?.id ?? null;
  }
  render();
  if (state.selectedRunId !== null) await loadWorkflowDetail(state.selectedRunId);
}

async function loadWorkflowDetail(id) {
  try {
    state.workflowDetail = await api(`/api/workflows/${encodeURIComponent(id)}`);
    render();
  } catch (error) {
    showToast(error.message, true);
  }
}

async function loadIntel() {
  state.matches = await api("/api/intel");
  if (!state.matches.some((match) => match.id === state.selectedMatchId)) {
    state.selectedMatchId = state.matches[0]?.id ?? null;
  }
  render();
}

async function loadReports() {
  state.reports = await api("/api/reports");
  if (!state.reports.some((report) => report.id === state.selectedReportId)) {
    state.selectedReportId = state.reports[0]?.id ?? null;
  }
  render();
  if (state.selectedReportId !== null) await loadReportContent(state.selectedReportId);
}

async function loadReportContent(id) {
  state.reportContent = null;
  try {
    state.reportContent = await api(`/api/reports/${encodeURIComponent(id)}`);
  } catch (error) {
    showToast(error.message, true);
  }
  render();
}

async function refreshTab(tab) {
  try {
    if (tab === "programs") await loadPrograms();
    else if (tab === "workflows") await loadWorkflows();
    else if (tab === "intel") await loadIntel();
    else if (tab === "reports") await loadReports();
  } catch (error) {
    showToast(error.message, true);
    renderError(error.message);
  }
}

function render() {
  document.querySelectorAll(".nav-pill").forEach((button) => {
    button.classList.toggle("active", button.dataset.tab === state.tab);
  });
  const main = document.getElementById("main-pane");
  const inspector = document.getElementById("inspector-pane");
  if (state.tab === "programs") renderPrograms(main, inspector);
  else if (state.tab === "workflows") renderWorkflows(main, inspector);
  else if (state.tab === "intel") renderIntel(main, inspector);
  else if (state.tab === "reports") renderReports(main, inspector);
}

function renderError(message) {
  document.getElementById("main-pane").innerHTML =
    html`<div class="error-state">Impossible de charger les données ARES.<br>${message}</div>`;
  document.getElementById("inspector-pane").replaceChildren();
}

function renderPrograms(main, inspector) {
  const cards = state.programs.map((program) => {
    const badge = program.auth_status === "authorized"
      ? html`<span class="badge badge-ok">Autorisé (Scope OK)</span>`
      : program.auth_status === "scope_changed"
        ? html`<span class="badge badge-danger">Scope modifié — Re-revue requise</span>`
        : html`<span class="badge badge-warn">En attente de revue</span>`;
    return html`
      <div class="item-card ${program.id === state.selectedProgramId ? "selected" : ""}"
           data-action="select-program" data-id="${program.id}" tabindex="0">
        <div>
          <div class="item-title">${program.name}</div>
          <div class="item-meta">
            <span>ID: #${program.id}</span><span>•</span>
            <span>Plateforme: ${String(program.platform).toUpperCase()}</span><span>•</span>
            <span>Visibilité: ${program.visibility}</span><span>•</span>
            <span>${program.in_scope.length} cible(s) in-scope</span>
          </div>
        </div>${raw(badge)}
      </div>`;
  }).join("");
  main.innerHTML = html`
    <div class="section-header">
      <div>
        <div class="section-title">Catalogue des Programmes & Périmètres</div>
        <div class="section-desc">Programmes stockés dans ARES et contrôles d’autorisation fail-closed</div>
      </div>
      <button class="btn-primary" data-action="choose-feed">+ Importer Feed JSON</button>
    </div>
    <div class="card-list">${raw(cards || html`<div class="empty-state">Aucun programme enregistré.<br>Importez un feed JSON local ou utilisez les commandes ARES.</div>`)}</div>`;

  const program = selectedProgram();
  if (!program) {
    inspector.innerHTML = html`<div class="empty-state">Sélectionnez un programme pour consulter son périmètre et son statut d’autorisation.</div>`;
    return;
  }
  const needsInvite = program.visibility !== "public";
  inspector.innerHTML = html`
    <div>
      <span class="panel-label">Contrôle d'Autorisation (Phase 3)</span>
      <div class="section-title">${program.name}</div>
      <div class="section-desc">Empreinte :
        <code style="color:var(--cyan)">${program.fingerprint || "Non autorisé"}</code>
      </div>
    </div>
    <div class="panel-box">
      <span class="panel-label">Cibles Incluses (In-Scope)</span>
      <div>${raw(program.in_scope.map((item) => html`<span class="scope-tag scope-in">${item}</span>`).join("")) || "Aucune règle incluse"}</div>
      <span class="panel-label" style="margin-top:12px;">Exclusions Prioritaires (Out-of-Scope)</span>
      <div>${raw(program.out_of_scope.map((item) => html`<span class="scope-tag scope-out">${item}</span>`).join("")) || "Aucune exclusion"}</div>
    </div>
    <div class="panel-box">
      <span class="panel-label">Attestations Humaines Explicites</span>
      <label class="check-row">
        <input type="checkbox" id="chk-policy" ${program.policy_reviewed ? "checked" : ""}>
        <span><strong>--confirm-policy-review</strong> : J'ai lu la politique officielle actuelle.</span>
      </label>
      <label class="check-row">
        <input type="checkbox" id="chk-invite" ${program.invitation_verified ? "checked" : ""}>
        <span><strong>--invitation-verified</strong> : Accès vérifié ${needsInvite ? `(requis : ${program.visibility})` : "(optionnel : public)"}.</span>
      </label>
      <label class="check-row">
        <input type="checkbox" id="chk-active" ${program.allow_active ? "checked" : ""}>
        <span><strong>--allow-active</strong> : Autoriser les vérifications actives limitées prévues par ARES.</span>
      </label>
      <input type="text" id="inp-note" maxlength="2000" placeholder="Note de revue de la politique"
             value="${program.review_note || ""}">
      <div style="margin-top:12px; display:flex; gap:8px;">
        <button class="btn-primary" style="flex:1" data-action="save-program-auth" data-id="${program.id}">Enregistrer l'autorisation</button>
      </div>
    </div>
    <div>
      <span class="panel-label">Source de vérité</span>
      <div class="cli-preview">ares scope rules ${program.id}</div>
    </div>`;
}

function renderWorkflows(main, inspector) {
  const cards = state.workflows.map((run) => html`
    <div class="item-card ${run.id === state.selectedRunId ? "selected" : ""}"
         data-action="select-run" data-id="${run.id}" tabindex="0">
      <div>
        <div class="item-title">${run.display_id} — ${run.program_name}</div>
        <div class="item-meta"><span>${run.created_at}</span><span>•</span><span>Run #${run.id}</span></div>
      </div>
      <span class="badge ${run.status === "completed" ? "badge-ok" : run.status === "failed" ? "badge-danger" : "badge-warn"}">${String(run.status).toUpperCase()}</span>
    </div>`).join("");
  main.innerHTML = html`
    <div class="section-header">
      <div>
        <div class="section-title">Workflows Locaux & Missions Contrôlées</div>
        <div class="section-desc">Preflight autorisé → analyse locale → rapport local ; aucune sonde active</div>
      </div>
      <button class="btn-primary" data-action="launch-workflow" ${selectedProgram() ? "" : "disabled"}>
        ▶ Lancer Workflow${selectedProgram() ? ` (Prog #${selectedProgram().id})` : ""}
      </button>
    </div>
    <div class="card-list">${raw(cards || html`<div class="empty-state">Aucun workflow enregistré dans ARES.</div>`)}</div>`;

  const run = selectedWorkflow();
  const details = state.workflowDetail?.id === run?.id ? state.workflowDetail : null;
  if (!run) {
    inspector.innerHTML = html`<div class="empty-state">Les exécutions réelles des workflows apparaîtront ici.</div>`;
    return;
  }
  const steps = details?.steps || [];
  inspector.innerHTML = html`
    <div>
      <span class="panel-label">Audit d'Exécution</span>
      <div class="section-title">${run.display_id}</div>
      <div class="section-desc">${run.program_name}</div>
    </div>
    <div class="panel-box">
      <span class="panel-label">Étapes du Pipeline</span>
      ${raw(steps.length
        ? steps.map((step) => html`<div style="font-size:13px; margin-bottom:8px; color:var(--text-main);">${step.step_key}: ${step.status}${step.error ? ` — ${step.error}` : ""}</div>`).join("")
        : html`<div class="section-desc">Chargement des étapes…</div>`)}
    </div>
    <div class="panel-box">
      <span class="panel-label">Empreinte SHA-256 du Rapport</span>
      <div style="font-family:'Fira Code',monospace; font-size:11.5px; color:var(--cyan); word-break:break-all;">${run.report_hash || details?.report_hash || "Aucun rapport"}</div>
    </div>
    <div class="cli-preview">ares workflow show ${run.id}</div>`;
}

function renderIntel(main, inspector) {
  const cards = state.matches.map((match) => {
    const label = match.cve_id || match.cwe_id || "Analyse";
    const product = match.asset || match.match_type || "Corrélation locale";
    const status = match.status || "UNVERIFIED";
    return html`
      <div class="item-card ${match.id === state.selectedMatchId ? "selected" : ""}"
           data-action="select-match" data-id="${match.id}" tabindex="0">
        <div>
          <div class="item-title">${label} — ${product}</div>
          <div class="item-meta">
            <span>MATCH-${match.id}</span><span>•</span>
            <span>Programme: ${match.program_name}</span><span>•</span>
            <span>Priorité ARES: ${match.risk?.score ?? "n/a"}</span>
          </div>
        </div>
        <span class="badge ${status === "FALSE_POSITIVE" ? "badge-ok" : "badge-warn"}">${status}</span>
      </div>`;
  }).join("");
  main.innerHTML = html`
    <div class="section-header">
      <div>
        <div class="section-title">Corrélations CVE & Revue Humaine</div>
        <div class="section-desc">Hypothèses locales issues des données ARES — une décision humaine n’est pas une confirmation technique</div>
      </div>
    </div>
    <div class="card-list">${raw(cards || html`<div class="empty-state">Aucune corrélation enregistrée.<br>Les données CVE et les observations proviennent des analyses ARES existantes.</div>`)}</div>`;

  const match = selectedMatch();
  if (!match) {
    inspector.innerHTML = html`<div class="empty-state">Sélectionnez une corrélation pour consulter son historique et enregistrer une revue humaine.</div>`;
    return;
  }
  const label = match.cve_id || match.cwe_id || `Match ${match.id}`;
  const statusOptions = ["UNVERIFIED", "NEEDS_REVIEW", "POTENTIAL", "VALIDATED", "FALSE_POSITIVE"];
  inspector.innerHTML = html`
    <div>
      <span class="panel-label">Décision d'Analyste</span>
      <div class="section-title">${label}</div>
      <div class="section-desc">${match.asset || match.match_type || match.program_name}</div>
    </div>
    <div class="panel-box">
      <span class="panel-label">Statut de Revue</span>
      <select class="field-select" id="match-status">
        ${raw(statusOptions.map((status) => html`<option value="${status}" ${match.status === status ? "selected" : ""}>${status}</option>`).join(""))}
      </select>
      <span class="panel-label" style="margin-top:12px;">Justification / Retour Analytique</span>
      <textarea id="match-note" maxlength="2000">${match.reviewer_note || ""}</textarea>
      <label class="check-row" style="margin-top:10px;">
        <input type="checkbox" id="chk-human">
        <span>Je confirme avoir effectué cette revue humaine et souhaite l’enregistrer.</span>
      </label>
      <button class="btn-primary" style="width:100%; margin-top:6px;"
              data-action="save-match-review" data-id="${match.id}">Enregistrer la décision</button>
    </div>
    <div class="cli-preview">ares intel review ${match.id} --status ${match.status || "UNVERIFIED"}</div>`;
}

function renderReports(main, inspector) {
  const cards = state.reports.map((report) => html`
    <div class="item-card ${report.id === state.selectedReportId ? "selected" : ""}"
         data-action="select-report" data-id="${report.id}" tabindex="0">
      <div>
        <div class="item-title">${report.filename}</div>
        <div class="item-meta">
          <span>REP-${report.id}</span><span>•</span>
          <span>Format: ${String(report.format).toUpperCase()}</span><span>•</span>
          <span>${report.created_at}</span>
        </div>
      </div>
      <span class="badge badge-cyan">LOCAL SHA-256</span>
    </div>`).join("");
  main.innerHTML = html`
    <div class="section-header">
      <div>
        <div class="section-title">Rapports Locaux & Exportation</div>
        <div class="section-desc">Rapports générés depuis les données ARES ; aucune soumission externe</div>
      </div>
      <div style="display:flex; gap:8px; align-items:center;">
        <select class="field-select" id="report-format" style="width:auto;">
          <option value="markdown">Markdown</option><option value="json">JSON</option><option value="html">HTML</option>
        </select>
        <button class="btn-primary" data-action="create-report" ${selectedProgram() ? "" : "disabled"}>+ Générer un rapport</button>
      </div>
    </div>
    <div class="card-list">${raw(cards || html`<div class="empty-state">Aucun rapport enregistré dans ARES.<br>Générez un rapport depuis un programme existant.</div>`)}</div>`;

  const report = selectedReport();
  const contents = state.reportContent?.id === report?.id ? state.reportContent : null;
  if (!report) {
    inspector.innerHTML = html`<div class="empty-state">Les rapports enregistrés localement apparaîtront ici.</div>`;
    return;
  }
  inspector.innerHTML = html`
    <div>
      <span class="panel-label">Aperçu de Rapport Local</span>
      <div class="section-title">REP-${report.id} (${String(report.format).toUpperCase()})</div>
      <div class="section-desc" style="font-family:'Fira Code',monospace; font-size:11px;">${report.filename}</div>
    </div>
    <div class="panel-box">
      <span class="panel-label">Contenu en lecture seule</span>
      <textarea id="rep-content" style="min-height:300px;" readonly>${contents?.content || "Chargement du rapport…"}</textarea>
      <div style="display:flex; gap:8px; margin-top:12px;">
        <button class="btn-primary" style="flex:1" data-action="export-report" data-id="${report.id}" ${contents ? "" : "disabled"}>Exporter fichier local</button>
      </div>
    </div>
    <div class="panel-box">
      <span class="panel-label">Empreinte d'intégrité SHA-256</span>
      <div style="font-family:'Fira Code',monospace; font-size:11px; color:var(--cyan); word-break:break-all;">${contents?.sha256 || "Calculée par ARES à l’export"}</div>
    </div>`;
}

async function handleAction(action, id, button) {
  try {
    if (action === "select-program") {
      state.selectedProgramId = Number(id);
      render();
    } else if (action === "select-run") {
      state.selectedRunId = Number(id);
      state.workflowDetail = null;
      render();
      await loadWorkflowDetail(state.selectedRunId);
    } else if (action === "select-match") {
      state.selectedMatchId = Number(id);
      render();
    } else if (action === "select-report") {
      state.selectedReportId = Number(id);
      await loadReportContent(state.selectedReportId);
    } else if (action === "choose-feed") {
      document.getElementById("feed-file").click();
    } else if (action === "save-program-auth") {
      await saveProgramAuthorization(Number(id), button);
    } else if (action === "sync") {
      await syncPrograms(button);
    } else if (action === "launch-workflow") {
      await launchWorkflow(button);
    } else if (action === "save-match-review") {
      await saveMatchReview(Number(id), button);
    } else if (action === "create-report") {
      await createReport(button);
    } else if (action === "export-report") {
      await exportReport(Number(id), button);
    }
  } catch (error) {
    showToast(error.message, true);
  } finally {
    setBusy(button, false);
  }
}

async function saveProgramAuthorization(id, button) {
  const program = state.programs.find((item) => item.id === id);
  if (!program) throw new Error("Programme introuvable");
  const policyReviewed = document.getElementById("chk-policy").checked;
  const invitationVerified = document.getElementById("chk-invite").checked;
  const activeAllowed = document.getElementById("chk-active").checked;
  const note = document.getElementById("inp-note").value.trim();
  if (!policyReviewed || !note) {
    throw new Error("La revue explicite de la politique et une note sont obligatoires.");
  }
  if (program.visibility !== "public" && !invitationVerified) {
    throw new Error(`L’invitation doit être vérifiée pour un programme ${program.visibility}.`);
  }
  if (!window.confirm("Confirmez-vous avoir vérifié la politique officielle actuelle et ces attestations ?")) return;
  setBusy(button, true, "Enregistrement…");
  await api(`/api/programs/${id}/authorize`, {
    method: "POST",
    body: { policy_reviewed: policyReviewed, invitation_verified: invitationVerified, active_allowed: activeAllowed, note },
  });
  await loadPrograms();
  showToast("Attestation enregistrée dans ARES.");
}

async function syncPrograms(button) {
  const syncState = await api("/api/sync");
  const remoteEnabled = syncState.sources.some(
    (source) => source.enabled && [
      "bugcrowd-api",
      "hackerone-api",
      "intigriti-api",
    ].includes(source.source_type),
  );
  if (remoteEnabled && state.network !== "direct") {
    throw new Error("L’API Bugcrowd requiert le mode réseau direct.");
  }
  if (!window.confirm(
    remoteEnabled
      ? "ARES va synchroniser les feeds locaux et peut contacter une API chercheur activée. Continuer ?"
      : "ARES va synchroniser les sources locales activées. Continuer ?",
  )) return;
  setBusy(button, true, "Synchronisation…");
  const results = await api("/api/sync", {
    method: "POST",
    body: { confirm_external: remoteEnabled },
  });
  await loadPrograms();
  const summary = results.map((result) => (
    `${result.source_name}: ${result.status}${result.error ? ` — ${result.error.slice(0, 160)}` : ""}`
  )).join(" · ");
  showToast(summary || "Aucune source activée.");
}

async function importFeed(file) {
  const content = await file.text();
  await api("/api/feeds", {
    method: "POST",
    body: { name: file.name, content },
  });
  await refreshTab("programs");
  showToast("Feed JSON validé et enregistré. Lancez ares sync pour importer ses programmes.");
}

async function launchWorkflow(button) {
  const program = selectedProgram();
  if (!program) throw new Error("Sélectionnez d’abord un programme.");
  if (!window.confirm(`Lancer le workflow local ARES pour « ${program.name} » ?`)) return;
  setBusy(button, true, "Analyse locale…");
  const result = await api("/api/workflows", {
    method: "POST",
    body: { program_id: program.id, format: "markdown" },
  });
  state.selectedRunId = result.id;
  state.workflowDetail = result;
  await loadWorkflows();
  state.tab = "workflows";
  render();
  showToast("Workflow terminé. Consultez son statut et son rapport.");
}

async function saveMatchReview(id, button) {
  if (!document.getElementById("chk-human").checked) {
    throw new Error("Confirmez explicitement la revue humaine avant l’enregistrement.");
  }
  const note = document.getElementById("match-note").value.trim();
  if (!note) throw new Error("Une justification est obligatoire.");
  setBusy(button, true, "Enregistrement…");
  await api(`/api/intel/${id}/review`, {
    method: "POST",
    body: {
      status: document.getElementById("match-status").value,
      note,
      human_confirmed: true,
    },
  });
  await loadIntel();
  showToast("Décision de revue enregistrée dans ARES.");
}

async function createReport(button) {
  const program = selectedProgram();
  if (!program) throw new Error("Sélectionnez d’abord un programme.");
  const format = document.getElementById("report-format").value;
  if (!window.confirm(`Générer un rapport ${format.toUpperCase()} local pour « ${program.name} » ?`)) return;
  setBusy(button, true, "Génération…");
  const created = await api("/api/reports", {
    method: "POST",
    body: { program_id: program.id, format },
  });
  state.selectedReportId = created.id;
  await loadReports();
  showToast(`Rapport local généré · SHA-256 ${created.sha256.slice(0, 16)}…`);
}

async function exportReport(id, button) {
  setBusy(button, true, "Préparation…");
  const report = await api(`/api/reports/${id}`);
  const extension = report.format === "markdown" ? "md" : report.format;
  const blob = new Blob([report.content], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = report.filename || `ares-report-${id}.${extension}`;
  anchor.click();
  URL.revokeObjectURL(url);
  showToast(`Rapport exporté localement · SHA-256 ${report.sha256.slice(0, 16)}…`);
}

document.addEventListener("click", (event) => {
  const tabButton = event.target.closest("[data-tab]");
  if (tabButton) {
    state.tab = tabButton.dataset.tab;
    render();
    void refreshTab(state.tab);
    return;
  }
  const actionButton = event.target.closest("[data-action]");
  if (actionButton) {
    void handleAction(actionButton.dataset.action, actionButton.dataset.id, actionButton);
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" && event.key !== " ") return;
  const item = event.target.closest('.item-card[data-action]');
  if (!item) return;
  event.preventDefault();
  void handleAction(item.dataset.action, item.dataset.id, item);
});

document.getElementById("net-mode").addEventListener("change", async (event) => {
  const select = event.currentTarget;
  const previous = state.network;
  select.disabled = true;
  try {
    const result = await api("/api/network-mode", {
      method: "POST",
      body: { mode: select.value },
    });
    state.network = result.network_mode;
    showToast(`Mode réseau défini sur ${state.network.toUpperCase()}.`);
  } catch (error) {
    select.value = previous;
    showToast(error.message, true);
  } finally {
    select.disabled = false;
  }
});

document.getElementById("feed-file").addEventListener("change", async (event) => {
  const [file] = event.currentTarget.files;
  event.currentTarget.value = "";
  if (!file) return;
  try {
    await importFeed(file);
  } catch (error) {
    showToast(error.message, true);
  }
});

async function initialize() {
  document.getElementById("main-pane").innerHTML =
    html`<div class="empty-state">Connexion aux services ARES…</div>`;
  try {
    await loadState();
    await Promise.all([
      loadPrograms(),
      loadWorkflows(),
      loadIntel(),
      loadReports(),
    ]);
  } catch (error) {
    showToast(error.message, true);
    renderError(error.message);
  }
}

void initialize();
