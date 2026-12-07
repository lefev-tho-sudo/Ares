"use strict";

const API_TOKEN = document.querySelector('meta[name="ares-api-token"]')?.content;
if (window.location.search) {
  window.history.replaceState(null, "", window.location.pathname);
}
const state = {
  tab: "dashboard",
  network: "offline",
  dashboard: null,
  memory: null,
  settings: null,
  selectedExperienceId: null,
  selectedMemoryItem: null,
  memoryFilters: {
    search: "",
    type: "",
    validation: "all",
    date_from: "",
    date_to: "",
  },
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

async function loadDashboard() {
  state.dashboard = await api("/api/dashboard");
  render();
}

async function loadMemory() {
  const params = new URLSearchParams();
  const search = state.memoryFilters.search.trim();
  const type = state.memoryFilters.type;
  const validation = state.memoryFilters.validation;
  const dateFrom = state.memoryFilters.date_from;
  const dateTo = state.memoryFilters.date_to;
  if (search) params.set("search", search);
  if (type) params.set("type", type);
  if (validation) params.set("validation", validation);
  if (dateFrom) params.set("date_from", dateFrom);
  if (dateTo) params.set("date_to", dateTo);
  const suffix = params.size ? `?${params}` : "";
  state.memory = await api(`/api/memory${suffix}`);
  if (!state.memory.experiences.some((item) => item.id === state.selectedExperienceId)) {
    state.selectedExperienceId = state.memory.experiences[0]?.id ?? null;
    state.selectedMemoryItem = null;
  }
  render();
}

async function loadSettings() {
  state.settings = await api("/api/settings");
  render();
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
    if (tab === "dashboard") await loadDashboard();
    else if (tab === "programs") await loadPrograms();
    else if (tab === "workflows") await loadWorkflows();
    else if (tab === "intel") await loadIntel();
    else if (tab === "reports") await loadReports();
    else if (tab === "memory") await loadMemory();
    else if (tab === "settings") await loadSettings();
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
  if (state.tab === "dashboard") renderDashboard(main, inspector);
  else if (state.tab === "programs") renderPrograms(main, inspector);
  else if (state.tab === "workflows") renderWorkflows(main, inspector);
  else if (state.tab === "intel") renderIntel(main, inspector);
  else if (state.tab === "reports") renderReports(main, inspector);
  else if (state.tab === "memory") renderMemory(main, inspector);
  else if (state.tab === "settings") renderSettings(main, inspector);
}

function renderError(message) {
  document.getElementById("main-pane").innerHTML =
    html`<div class="error-state">Impossible de charger les données ARES.<br>${message}</div>`;
  document.getElementById("inspector-pane").replaceChildren();
}

function renderDashboard(main, inspector) {
  const dashboard = state.dashboard;
  if (!dashboard) {
    main.innerHTML = html`<div class="empty-state">Chargement des données réelles ARES…</div>`;
    inspector.replaceChildren();
    return;
  }
  const count = dashboard.counts;
  const metrics = [
    ["Programmes", count.programs, "Catalogue SQLite"],
    ["Missions", count.missions, "Workflows enregistrés"],
    ["Analyses", count.analyses, "Snapshots vérifiables"],
    ["Correspondances", count.potential_matches, "Hypothèses, non confirmées"],
    ["Revue humaine", count.human_validated_matches, "Décisions VALIDATED"],
    ["Alertes CVE", count.cve_alerts, "Expériences du moniteur"],
    ["Rapports", count.reports, "Rapports locaux"],
  ];
  const metricsHtml = metrics.map(([label, value, note]) => html`
    <div class="stat-card">
      <div class="stat-value">${value}</div>
      <div class="stat-label">${label}</div>
      <div class="stat-note">${note}</div>
    </div>`).join("");
  const chart = (title, values, days) => {
    const maximum = Math.max(0, ...values);
    if (!maximum) return html`
      <div class="content-card">
        <div class="section-title">${title}</div>
        <div class="empty-state">Aucune activité enregistrée sur les 14 derniers jours.</div>
      </div>`;
    const columns = values.map((value, index) => {
      const height = value ? Math.max(8, Math.round((value / maximum) * 90)) : 2;
      const day = days[index].slice(5);
      return html`
        <div class="chart-column" title="${days[index]} : ${value}">
          <span class="chart-count">${value || ""}</span>
          <span class="chart-bar" style="height:${height}px"></span>
          <span class="chart-day">${day}</span>
        </div>`;
    }).join("");
    return html`
      <div class="content-card">
        <div class="section-title">${title}</div>
        <div class="chart" role="img" aria-label="${title}, activité des 14 derniers jours">
          ${raw(columns)}
        </div>
      </div>`;
  };
  const activity = dashboard.recent_activity.map((item) => html`
    <div class="data-row">
      <div>
        <div class="data-title">${item.title}</div>
        <div class="data-meta">${item.program_name || ""}${item.program_name ? " · " : ""}${item.timestamp || "Date indisponible"}</div>
      </div>
      <span class="badge ${item.type === "sync" && item.status === "failed" ? "badge-danger" : "badge-cyan"}">${item.type}</span>
    </div>`).join("");
  main.innerHTML = html`
    <div class="section-header">
      <div>
        <div class="section-title">Dashboard ARES</div>
        <div class="section-desc">Vue agrégée depuis SQLite et les services locaux · actualisé ${dashboard.generated_at}</div>
      </div>
      <button class="btn-secondary" data-action="refresh-dashboard">↻ Actualiser</button>
    </div>
    <div class="stats-grid">${raw(metricsHtml)}</div>
    <div class="dashboard-columns">
      ${raw(chart("Analyses locales", dashboard.charts.analyses, dashboard.charts.days))}
      ${raw(chart("Missions", dashboard.charts.missions, dashboard.charts.days))}
    </div>
    <div class="dashboard-columns">
      ${raw(chart("Synchronisations", dashboard.charts.synchronizations, dashboard.charts.days))}
      <div class="content-card">
        <div class="section-title">Activité récente</div>
        <div class="stack">${raw(activity || html`<div class="empty-state">Aucune activité enregistrée.</div>`)}</div>
      </div>
    </div>`;

  const alerts = dashboard.alerts.map((alert) => html`
    <div class="panel-box">
      <div class="data-title ${alert.severity === "danger" ? "danger-text" : ""}">${alert.title}</div>
      <div class="data-meta">${alert.detail}</div>
      ${alert.timestamp ? html`<div class="data-meta">${alert.timestamp}</div>` : ""}
    </div>`).join("");
  const connectors = dashboard.system.connectors.map((connector) => html`
    <div class="data-row">
      <div>
        <div class="data-title">${connector.kind}</div>
        <div class="data-meta">${connector.enabled ? "Activé" : "Désactivé"} · ${connector.last_status || "pas encore synchronisé"}</div>
        ${connector.last_error ? html`<div class="data-meta danger-text">${connector.last_error}</div>` : ""}
      </div>
      <span class="dot ${connector.enabled && connector.last_status === "success" ? "" : "locked"}"></span>
    </div>`).join("");
  inspector.innerHTML = html`
    <div>
      <span class="panel-label">État du système</span>
      <div class="section-title">Services locaux</div>
    </div>
    <div class="panel-box stack">
      <div class="status-line"><span class="dot"></span> Moteur ARES : prêt · v${dashboard.system.engine.version}</div>
      <div class="status-line"><span class="dot"></span> API : ${dashboard.system.api.bind_address}</div>
      <div class="status-line"><span class="dot ${dashboard.system.ollama.reachable ? "" : "locked"}"></span> Ollama : ${dashboard.system.ollama.reachable ? dashboard.system.ollama.model : "indisponible"}</div>
      <div class="status-line"><span class="dot ${dashboard.system.database.status === "healthy" ? "" : "locked"}"></span> SQLite : ${dashboard.system.database.status}</div>
      <div class="data-meta">${formatBytes(dashboard.system.database.size_bytes)} · schéma v${dashboard.system.database.schema_version}</div>
    </div>
    <div>
      <span class="panel-label">À examiner</span>
      <div class="section-title">Alertes & validations</div>
    </div>
    <div class="stack">${raw(alerts || html`<div class="empty-state">Aucune alerte enregistrée.</div>`)}</div>
    <div>
      <span class="panel-label">Connecteurs configurés</span>
      <div class="stack">${raw(connectors || html`<div class="empty-state">Aucun connecteur synchronisé.</div>`)}</div>
    </div>
    <button class="btn-secondary" data-tab="settings">Ouvrir les paramètres →</button>`;
}

function renderMemory(main, inspector) {
  const memory = state.memory;
  if (!memory) {
    main.innerHTML = html`<div class="empty-state">Chargement des expériences et connaissances locales…</div>`;
    inspector.replaceChildren();
    return;
  }
  const overview = memory.overview;
  const metrics = [
    ["Expériences", overview.experiences],
    ["Validées", overview.validated_experiences],
    ["Retours humains", overview.feedback],
    ["Retours validés", overview.validated_feedback],
    ["Docs indexés", overview.indexed_documents],
  ].map(([label, value]) => html`
    <div class="stat-card">
      <div class="stat-value">${value}</div><div class="stat-label">${label}</div>
    </div>`).join("");
  const selected = state.selectedMemoryItem?.id === state.selectedExperienceId
    ? state.selectedMemoryItem
    : memory.experiences.find((item) => item.id === state.selectedExperienceId);
  const experiences = memory.experiences.map((item) => html`
    <div class="item-card ${item.id === state.selectedExperienceId ? "selected" : ""}"
         data-action="memory-select" data-id="${item.id}" tabindex="0">
      <div>
        <div class="item-title">${item.experience_type}</div>
        <div class="item-summary">${item.description}</div>
        <div class="item-meta"><span>${item.created_at}</span><span>•</span><span>${item.validated ? "Validation humaine" : "Non validée"}</span></div>
      </div>
      <span class="badge ${item.validated ? "badge-ok" : "badge-warn"}">${item.validated ? "VALIDÉE" : "HYPOTHÈSE"}</span>
    </div>`).join("");
  const feedback = memory.feedback.map((item) => html`
    <div class="data-row">
      <div>
        <div class="data-title">${item.feedback_type} · ${item.origin}</div>
        <div class="data-meta">${item.created_at} · ${item.validation_level === "human_validated" ? "retour humain validé" : "non validé"}</div>
      </div>
      <span class="badge ${item.validation_level === "human_validated" ? "badge-ok" : "badge-warn"}">${item.validation_level === "human_validated" ? "HUMAIN" : "NON VALIDÉ"}</span>
    </div>`).join("");
  const knowledge = memory.knowledge.map((item) => html`
    <div class="data-row">
      <div>
        <div class="data-title">${item.title || item.document_type || `Document ${item.id}`}</div>
        <div class="data-meta">${item.source_name || "Source inconnue"} · ${item.verification_status} · ${item.retrieved_at}</div>
        <div class="mono">${item.origin_uri}</div>
      </div>
      <span class="badge ${item.indexed ? "badge-cyan" : "badge-warn"}">${item.indexed ? "INDEXÉ" : "NON INDEXÉ"}</span>
    </div>`).join("");
  const typeOptions = memory.experience_types.map((type) =>
    html`<option value="${type}" ${type === state.memoryFilters.type ? "selected" : ""}>${type}</option>`).join("");
  main.innerHTML = html`
    <div class="section-header">
      <div>
        <div class="section-title">Mémoire & Expériences</div>
        <div class="section-desc">Entrées conservées par ARES · dernière mise à jour : ${overview.last_updated || "aucune"}</div>
      </div>
      <button class="btn-secondary" data-action="refresh-memory">↻ Actualiser</button>
    </div>
    <div class="stats-grid">${raw(metrics)}</div>
    <div class="content-card">
      <div class="section-title">Expériences enregistrées</div>
      <form id="memory-filter" class="inline-fields">
        <input type="text" id="memory-search" maxlength="200" placeholder="Rechercher dans les descriptions" value="${state.memoryFilters.search}">
        <select class="field-select" id="memory-type"><option value="">Tous les types</option>${raw(typeOptions)}</select>
        <select class="field-select" id="memory-validation">
          <option value="all" ${state.memoryFilters.validation === "all" ? "selected" : ""}>Tous les statuts</option><option value="validated" ${state.memoryFilters.validation === "validated" ? "selected" : ""}>Validées</option><option value="unvalidated" ${state.memoryFilters.validation === "unvalidated" ? "selected" : ""}>Non validées</option>
        </select>
        <input type="date" id="memory-from" aria-label="Date de début" value="${state.memoryFilters.date_from}">
        <input type="date" id="memory-to" aria-label="Date de fin" value="${state.memoryFilters.date_to}">
        <button class="btn-secondary" type="submit">Filtrer</button>
      </form>
      <div class="card-list">${raw(experiences || html`<div class="empty-state">Aucune expérience ne correspond aux filtres.</div>`)}</div>
    </div>
    <div class="content-card">
      <div class="section-title">Retours humains conservés</div>
      <div class="stack">${raw(feedback || html`<div class="empty-state">Aucun retour humain enregistré.</div>`)}</div>
    </div>
    <div class="content-card">
      <div class="section-title">Connaissances documentaires</div>
      <div class="stack">${raw(knowledge || html`<div class="empty-state">Aucun document de connaissance enregistré.</div>`)}</div>
    </div>`;

  if (!selected) {
    inspector.innerHTML = html`
      <span class="panel-label">Transparence</span>
      <div class="section-title">Aucune expérience sélectionnée</div>
      <div class="panel-box subtle">Les expériences non validées restent des hypothèses et ne deviennent jamais automatiquement des règles générales.</div>
      <div class="section-title">Retours sur recommandations</div>
      <div class="panel-box subtle">Source : retours humains validés uniquement.<br>Évaluations : ${memory.recommendation_performance.total_reviewed}</div>`;
    return;
  }
  const evidence = selected.evidence || {};
  const origin = evidence.source || evidence.origin || evidence.url || evidence.document_id || "Origine non spécifiée dans l’entrée";
  inspector.innerHTML = html`
    <div>
      <span class="panel-label">Détail de l'expérience #${selected.id}</span>
      <div class="section-title">${selected.experience_type}</div>
      <div class="section-desc">${selected.created_at}</div>
    </div>
    <div class="panel-box">
      <span class="panel-label">Statut épistémique</span>
      <span class="badge ${selected.validated ? "badge-ok" : "badge-warn"}">${selected.validated ? "VALIDÉE PAR UN HUMAIN" : "HYPOTHÈSE · NON VALIDÉE"}</span>
      <p class="subtle" style="margin-top:10px;">${selected.validated ? memory.transparency.validated : memory.transparency.unvalidated}</p>
    </div>
    <div class="panel-box">
      <span class="panel-label">Contexte</span>
      <div class="subtle">${selected.description}</div>
    </div>
    <div class="panel-box">
      <span class="panel-label">Origine déclarée</span>
      <div class="mono">${origin}</div>
      <span class="panel-label" style="margin-top:12px;">Preuves / métadonnées associées</span>
      <textarea readonly>${JSON.stringify(evidence, null, 2)}</textarea>
    </div>
    <div class="panel-box subtle">Les entrées de mémoire sont consultables en lecture seule depuis cette interface. Aucune suppression ni réécriture n’est exposée.</div>
    <div class="panel-box">
      <span class="panel-label">Performance des recommandations</span>
      <div class="section-title">${memory.recommendation_performance.total_reviewed} retour(s) validé(s)</div>
      <div class="subtle">Évaluations humaines uniquement · taux utile : ${memory.recommendation_performance.positive_rate == null ? "indisponible" : `${Math.round(memory.recommendation_performance.positive_rate * 100)}%`}</div>
    </div>`;
}

function renderSettings(main, inspector) {
  const settings = state.settings;
  if (!settings) {
    main.innerHTML = html`<div class="empty-state">Chargement des paramètres enregistrés…</div>`;
    inspector.replaceChildren();
    return;
  }
  const system = settings.system;
  const ai = settings.ai;
  const modelOptions = ai.models.map((item) =>
    html`<option value="${item.name}" ${item.name === ai.model ? "selected" : ""}>${item.name}</option>`
  ).join("");
  const connectors = system.connectors.map((item) => html`
    <div class="data-row">
      <div>
        <div class="data-title">${item.kind}</div>
        <div class="data-meta">${item.enabled ? "Activé" : "Non activé"} · ${item.last_status || "jamais synchronisé"}</div>
        ${item.last_attempt_at ? html`<div class="data-meta">Tentative : ${item.last_attempt_at}</div>` : ""}
        ${item.last_error ? html`<div class="data-meta danger-text">${item.last_error}</div>` : ""}
      </div>
      <span class="badge ${item.supported ? item.enabled ? "badge-ok" : "badge-cyan" : "badge-warn"}">${item.supported ? item.enabled ? "ACTIF" : "DISPONIBLE" : "INDISPONIBLE"}</span>
    </div>`).join("");
  const backups = system.database.backups.map((item) => html`
    <div class="data-row">
      <div><div class="data-title">${item.name}</div><div class="data-meta">${formatBytes(item.size_bytes)} · ${item.modified_at}</div></div>
    </div>`).join("");
  const audit = system.audit_events.map((item) => html`
    <div class="data-row">
      <div><div class="data-title">${item.tool || "Événement"} · ${item.result || ""}</div><div class="data-meta">${item.timestamp} · validation ${item.authorization_verified ? "confirmée" : "non applicable"}</div>${item.error ? html`<div class="data-meta danger-text">${item.error}</div>` : ""}</div>
    </div>`).join("");
  main.innerHTML = html`
    <div class="section-header">
      <div>
        <div class="section-title">Paramètres ARES</div>
        <div class="section-desc">Valeurs effectives du backend · les secrets restent dans le trousseau système</div>
      </div>
      <button class="btn-secondary" data-action="refresh-settings">↻ Actualiser</button>
    </div>
    <div class="settings-grid">
      <div class="panel-box">
        <span class="panel-label">Intelligence artificielle · Ollama local</span>
        <div class="status-line"><span class="dot ${system.ollama.reachable ? "" : "locked"}"></span>${system.ollama.reachable ? "Connexion disponible" : "Connexion indisponible"}</div>
        <div class="setting-field">
          <label for="setting-ollama-url">URL locale</label>
          <input type="text" id="setting-ollama-url" value="${ai.url}" ${ai.url_locked ? "readonly" : ""}>
        </div>
        <div class="setting-field">
          <label for="setting-ollama-model">Modèle installé</label>
          ${ai.model_locked
            ? html`<input type="text" id="setting-ollama-model" value="${ai.model}" readonly>`
            : html`<select class="field-select" id="setting-ollama-model"><option value="${ai.model}" ${ai.models.some((item) => item.name === ai.model) ? "selected" : ""}>${ai.models.some((item) => item.name === ai.model) ? ai.model : `${ai.model} (non installé)`}</option>${raw(modelOptions)}</select>`}
        </div>
        <div class="subtle">${ai.url_locked || ai.model_locked ? "Une variable d’environnement ARES_* verrouille certains champs." : "Seuls les modèles déjà installés sont sélectionnables. Aucun téléchargement n’est lancé."}</div>
        ${ai.model_error ? html`<div class="data-meta danger-text">${ai.model_error}</div>` : ""}
        <div class="inline-fields" style="margin-top:12px;">
          <button class="btn-secondary" data-action="test-ollama">Tester la connexion</button>
          <button class="btn-primary" data-action="save-ai-settings" ${ai.url_locked && ai.model_locked ? "disabled" : ""}>Enregistrer</button>
        </div>
        <div class="panel-box subtle" style="margin-top:12px;">Température : ${ai.parameters.temperature}<br>Taille de contexte : ${ai.parameters.context_size}</div>
      </div>
      <div class="panel-box">
        <span class="panel-label">Sécurité & réseau</span>
        <div class="setting-field"><label>Mode réseau (modifiable dans la barre supérieure)</label><div class="section-title">${settings.network_mode.toUpperCase()}</div></div>
        <div class="status-line"><span class="dot"></span>Écoute strictement sur ${system.api.bind_address}</div>
        <div class="status-line"><span class="dot"></span>Session locale authentifiée · CORS désactivé</div>
        <div class="status-line"><span class="dot"></span>Vérification humaine et scope maintenus par le backend</div>
        <div class="subtle" style="margin-top:10px;">Les protections ne sont pas désactivables depuis l’interface.</div>
      </div>
      <div class="panel-box">
        <span class="panel-label">Connecteurs</span>
        <div class="stack">${raw(connectors || html`<div class="empty-state">Aucune source enregistrée. Les identifiants se configurent via la CLI.</div>`)}</div>
        <div class="subtle" style="margin-top:10px;">La configuration des credentials se fait par la CLI et le trousseau système. Aucun secret n’est affiché ici.</div>
      </div>
      <div class="panel-box">
        <span class="panel-label">Stockage & sauvegardes</span>
        <div class="data-title">Base SQLite · ${system.database.status}</div>
        <div class="data-meta">${formatBytes(system.database.size_bytes)} · schéma v${system.database.schema_version}</div>
        <div class="mono">${system.database.path}</div>
        <div class="data-meta" style="margin-top:8px;">Dossier sauvegardes : ${system.database.backup_dir}</div>
        <button class="btn-secondary" style="margin-top:10px;" data-action="create-backup">Créer une sauvegarde SQLite</button>
        <span class="panel-label" style="margin-top:14px;">Sauvegardes récentes</span>
        <div class="stack">${raw(backups || html`<div class="subtle">Aucune sauvegarde disponible.</div>`)}</div>
      </div>
      <div class="panel-box">
        <span class="panel-label">Application & journalisation</span>
        <div class="data-row"><span>ARES</span><span>${system.application.version}</span></div>
        <div class="data-row"><span>Frontend</span><span>${system.application.frontend}</span></div>
        <div class="data-row"><span>Backend</span><span>${system.application.backend}</span></div>
        <div class="data-row"><span>Système</span><span>${system.application.platform}</span></div>
        <div class="data-row"><span>Mises à jour</span><span>${system.application.updates.last_check_status}${system.application.updates.update_available ? " · disponible" : ""}</span></div>
        <div class="mono">${system.application.log_path}</div>
        <div class="data-meta">${formatBytes(system.application.log_size_bytes)}</div>
      </div>
    </div>`;
  inspector.innerHTML = html`
    <div>
      <span class="panel-label">Événements de sécurité récents</span>
      <div class="section-title">Journal d'audit</div>
      <div class="section-desc">Événements disponibles dans le journal SQLite</div>
    </div>
    <div class="stack">${raw(audit || html`<div class="empty-state">Aucun événement sensible enregistré.</div>`)}</div>
    <div class="panel-box subtle">Les paramètres de température, contexte global, densité, animations et notifications ne sont pas proposés : le backend ne les expose pas comme paramètres persistants.</div>`;
}

function formatBytes(value) {
  if (!Number.isFinite(Number(value)) || Number(value) < 0) return "indisponible";
  const bytes = Number(value);
  if (bytes < 1024) return `${bytes} o`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} Ko`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} Mo`;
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
    if (action === "refresh-dashboard") {
      state.dashboard = null;
      render();
      await loadDashboard();
      showToast("Dashboard actualisé depuis SQLite.");
    } else if (action === "refresh-memory") {
      await loadMemory();
      showToast("Mémoire actualisée.");
    } else if (action === "memory-select") {
      state.selectedExperienceId = Number(id);
      state.selectedMemoryItem = await api(`/api/memory/experiences/${encodeURIComponent(id)}`);
      render();
    } else if (action === "refresh-settings") {
      state.settings = null;
      render();
      await loadSettings();
      showToast("Paramètres actualisés.");
    } else if (action === "test-ollama") {
      await testOllama(button);
    } else if (action === "save-ai-settings") {
      await saveAiSettings(button);
    } else if (action === "create-backup") {
      await createBackup(button);
    } else if (action === "select-program") {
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

async function testOllama(button) {
  setBusy(button, true, "Test local…");
  const result = await api("/api/settings/test-ollama", {
    method: "POST",
    body: {
      ollama_url: document.getElementById("setting-ollama-url").value.trim(),
      ollama_model: document.getElementById("setting-ollama-model").value,
    },
  });
  showToast(
    result.model_available
      ? `${result.message} Modèle : ${result.model}.`
      : `${result.message} Modèles installés : ${result.installed_models.join(", ") || "aucun"}.`,
    !result.model_available,
  );
}

async function saveAiSettings(button) {
  const url = document.getElementById("setting-ollama-url").value.trim();
  const model = document.getElementById("setting-ollama-model").value;
  if (!window.confirm("Enregistrer cette configuration Ollama locale ? Aucun modèle ne sera téléchargé.")) return;
  setBusy(button, true, "Vérification et sauvegarde…");
  const body = {};
  if (!state.settings.ai.url_locked) body.ollama_url = url;
  if (!state.settings.ai.model_locked) body.ollama_model = model;
  const saved = await api("/api/settings", {
    method: "POST",
    body,
  });
  state.settings = saved;
  await loadState();
  render();
  showToast("Configuration Ollama enregistrée dans SQLite.");
}

async function createBackup(button) {
  if (!window.confirm("Créer une sauvegarde SQLite dans le dossier ARES ? Cette action copie la base actuelle sans supprimer de données.")) return;
  setBusy(button, true, "Sauvegarde…");
  const result = await api("/api/settings/backup", {
    method: "POST",
    body: { confirmed: true },
  });
  await loadSettings();
  showToast(`Sauvegarde créée : ${result.name} · ${formatBytes(result.size_bytes)}`);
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

document.addEventListener("submit", (event) => {
  if (event.target.id !== "memory-filter") return;
  event.preventDefault();
  state.memoryFilters = {
    search: document.getElementById("memory-search").value,
    type: document.getElementById("memory-type").value,
    validation: document.getElementById("memory-validation").value,
    date_from: document.getElementById("memory-from").value,
    date_to: document.getElementById("memory-to").value,
  };
  void refreshTab("memory");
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
      loadDashboard(),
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
