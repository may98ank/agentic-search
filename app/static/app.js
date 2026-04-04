const state = {
  selectedCell: null,
  results: [],
  lastResponse: null,
};

const dom = {
  form: document.getElementById("search-form"),
  queryInput: document.getElementById("query-input"),
  maxResultsInput: document.getElementById("max-results-input"),
  submitButton: document.getElementById("submit-button"),
  statusBanner: document.getElementById("status-banner"),
  timingsPanel: document.getElementById("timings-panel"),
  resultsBody: document.getElementById("results-body"),
  resultsSummaryMeta: document.getElementById("results-summary-meta"),
  downloadJsonButton: document.getElementById("download-json-button"),
  inspectorPanel: document.getElementById("inspector-panel"),
  systemMeta: document.getElementById("system-meta"),
  presetButtons: Array.from(document.querySelectorAll(".preset-pill")),
  sourceModal: document.getElementById("source-modal"),
  closeModalButton: document.getElementById("close-modal-button"),
};

function setStatus(message, kind = "idle") {
  dom.statusBanner.textContent = message;
  dom.statusBanner.className = `status-banner status-banner--${kind}`;
}

function setLoading(isLoading) {
  dom.submitButton.disabled = isLoading;
  dom.submitButton.textContent = isLoading ? "Searching…" : "Search";
}

function syncActionButtons() {
  dom.downloadJsonButton.disabled = !state.lastResponse;
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatApiErrorDetail(detail) {
  if (detail == null) {
    return "Request failed.";
  }
  if (typeof detail === "string") {
    return detail;
  }
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === "string") {
          return item;
        }
        if (item && typeof item.msg === "string") {
          return item.msg;
        }
        return JSON.stringify(item);
      })
      .filter(Boolean)
      .join(" ");
  }
  if (typeof detail === "object" && detail.msg) {
    return String(detail.msg);
  }
  return "Search failed.";
}

function hostnameFromUrl(sourceUrl) {
  if (!sourceUrl) {
    return "—";
  }
  try {
    return new URL(sourceUrl).hostname.replace(/^www\./, "");
  } catch {
    return sourceUrl.length > 48 ? `${sourceUrl.slice(0, 45)}…` : sourceUrl;
  }
}

function renderSystemMeta(health) {
  dom.systemMeta.innerHTML = "";
  const pills = [
    `Search: ${health.search_provider}`,
    `LLM: ${health.llm_provider}`,
    health.llm_configured ? "LLM configured" : "Heuristic fallback (no LLM key)",
  ];
  for (const label of pills) {
    const chip = document.createElement("span");
    chip.className = "provider-pill";
    chip.textContent = label;
    dom.systemMeta.appendChild(chip);
  }
}

function renderTimings(timings = {}) {
  dom.timingsPanel.innerHTML = "";
  for (const [label, value] of Object.entries(timings)) {
    const pill = document.createElement("span");
    pill.className = "timing-pill";
    pill.textContent = `${label}: ${value} ms`;
    dom.timingsPanel.appendChild(pill);
  }
}

function renderResultsSummary(response) {
  state.lastResponse = response;
  syncActionButtons();

  if (!response || !response.results?.length) {
    dom.resultsSummaryMeta.innerHTML =
      '<span class="results-summary__empty">Search something to see a summary here.</span>';
    return;
  }

  const chips = [
    `Query: ${response.query}`,
    `Type: ${response.entity_type}`,
    `Rows: ${response.results.length}`,
    `Mode: ${response.partial ? "Partial" : "Complete"}`,
  ];

  dom.resultsSummaryMeta.innerHTML = chips
    .map((chip) => `<span class="summary-chip">${escapeHtml(chip)}</span>`)
    .join("");
}

function attributedButton(entity, fieldKey, attributedValue) {
  if (!attributedValue || !attributedValue.value) {
    return '<span class="cell-meta">—</span>';
  }

  const value = escapeHtml(attributedValue.value);

  return `
    <button
      type="button"
      data-entity-id="${escapeHtml(entity.entity_id)}"
      data-field-key="${escapeHtml(fieldKey)}"
    >
      <span class="cell-title">${value}</span>
    </button>
  `;
}

function renderResults(results) {
  state.results = results;
  state.selectedCell = null;
  syncActionButtons();
  if (!results.length) {
    dom.resultsBody.innerHTML = `
      <tr class="empty-state-row">
        <td colspan="7">No rows returned.</td>
      </tr>
    `;
    return;
  }

  dom.resultsBody.innerHTML = results
    .map((entity, index) => {
      const websiteMarkup = entity.website?.value
        ? `
          <div class="cell-website">
            <a
              class="cell-link cell-website__url"
              href="${escapeHtml(entity.website.value)}"
              target="_blank"
              rel="noreferrer"
            >${escapeHtml(entity.website.value)}</a>
            <button
              type="button"
              class="cell-inspect-btn"
              data-entity-id="${escapeHtml(entity.entity_id)}"
              data-field-key="website"
              aria-label="Website source details"
              title="Source details"
            >i</button>
          </div>
        `
        : '<span class="cell-meta">—</span>';

      const tagsMarkup =
        Array.isArray(entity.tags) && entity.tags.length
          ? `<div class="tag-row">${entity.tags
              .slice(0, 3)
              .map((tag) => `<span class="tag-chip">${escapeHtml(tag)}</span>`)
              .join("")}</div>`
          : "";

      return `
        <tr>
          <td class="rank-cell">${index + 1}</td>
          <td>${attributedButton(entity, "name", entity.name)}${tagsMarkup}</td>
          <td>${attributedButton(entity, "category", entity.category)}</td>
          <td>${websiteMarkup}</td>
          <td>${attributedButton(entity, "location", entity.location)}</td>
          <td>${attributedButton(entity, "description", entity.description)}</td>
          <td>
            <button type="button" data-entity-id="${escapeHtml(entity.entity_id)}" data-field-key="confidence">
              <span class="cell-title">${Math.round((entity.confidence || 0) * 100)}%</span>
              <span class="cell-meta">${entity.evidence?.length || 0} evidence</span>
            </button>
          </td>
        </tr>
      `;
    })
    .join("");

  syncSelectedCell();
}

function renderInspector(entityId, fieldKey) {
  state.selectedCell = { entityId, fieldKey };
  syncActionButtons();
  syncSelectedCell();

  const entity = state.results.find((item) => item.entity_id === entityId);
  if (!entity) {
    dom.inspectorPanel.innerHTML = '<p class="inspector-card__empty">Entity not found.</p>';
    return;
  }

  if (fieldKey === "confidence") {
    dom.inspectorPanel.innerHTML = `
      <h3>${escapeHtml(entity.name?.value || entity.entity_id)}</h3>
      <dl>
        <div>
          <dt>Field</dt>
          <dd>Confidence</dd>
        </div>
        <div>
          <dt>Score</dt>
          <dd>${Math.round((entity.confidence || 0) * 100)}%</dd>
        </div>
        <div>
          <dt>Evidence Count</dt>
          <dd>${entity.evidence?.length || 0}</dd>
        </div>
      </dl>
    `;
    return;
  }

  const field = entity[fieldKey];
  const sourceUrl = field?.source_url || "";
  const sourceHost = hostnameFromUrl(sourceUrl);
  const evidence = entity.evidence?.find((item) => item.evidence_id === field?.evidence_id);
  const evidenceMarkup = (entity.evidence || [])
    .slice(0, 4)
    .map(
      (item) => `
        <li class="evidence-item">
          <div class="evidence-item__title">${escapeHtml(item.title || item.url)}</div>
          <div class="evidence-item__meta">${escapeHtml(item.kind)} · ${escapeHtml(item.evidence_id)}</div>
        </li>
      `
    )
    .join("");

  dom.inspectorPanel.innerHTML = `
    <h3>${escapeHtml(entity.name?.value || entity.entity_id)}</h3>
    <dl>
      <div>
        <dt>Field</dt>
        <dd>${escapeHtml(fieldKey)}</dd>
      </div>
      <div>
        <dt>Value</dt>
        <dd>${escapeHtml(field?.value || "—")}</dd>
      </div>
      <div>
        <dt>Source</dt>
        <dd>
          ${
            sourceUrl
              ? `<a href="${escapeHtml(sourceUrl)}" target="_blank" rel="noreferrer">${escapeHtml(sourceHost)}</a>`
              : "—"
          }
        </dd>
      </div>
      <div>
        <dt>Confidence</dt>
        <dd>${field?.confidence != null ? `${Math.round(field.confidence * 100)}%` : "—"}</dd>
      </div>
      <div>
        <dt>Evidence ID</dt>
        <dd>${escapeHtml(field?.evidence_id || "—")}</dd>
      </div>
    </dl>
    <blockquote>${escapeHtml(field?.source_text || evidence?.text || "(no snippet)")}</blockquote>
    <div class="evidence-list">
      <h4>Entity evidence</h4>
      <ul>${evidenceMarkup || '<li class="evidence-item">No evidence items recorded.</li>'}</ul>
    </div>
  `;
  openModal();
}

function syncSelectedCell() {
  const buttons = dom.resultsBody.querySelectorAll("button[data-entity-id][data-field-key]");
  for (const button of buttons) {
    const isSelected =
      state.selectedCell &&
      button.dataset.entityId === state.selectedCell.entityId &&
      button.dataset.fieldKey === state.selectedCell.fieldKey;
    button.classList.toggle("is-selected", Boolean(isSelected));
  }
}

async function loadHealth() {
  try {
    const response = await fetch("/health");
    if (!response.ok) {
      throw new Error("Health check failed.");
    }
    const payload = await response.json();
    renderSystemMeta(payload);
  } catch (error) {
    dom.systemMeta.innerHTML = '<span class="pill">Health unavailable</span>';
  }
}

async function runSearch(event) {
  event.preventDefault();
  setLoading(true);
  setStatus("Searching…", "loading");
  renderTimings({});

  try {
    const response = await fetch("/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        query: dom.queryInput.value.trim(),
        max_results: Number(dom.maxResultsInput.value),
      }),
    });

    let payload = null;
    try {
      payload = await response.json();
    } catch {
      throw new Error(`Search failed (HTTP ${response.status}).`);
    }
    if (!response.ok) {
      throw new Error(formatApiErrorDetail(payload?.detail));
    }

    renderResults(payload.results || []);
    renderResultsSummary(payload);
    renderTimings(payload.timings_ms || {});

    if (payload.results?.length) {
      setStatus(
        payload.partial
          ? "Partial results (some pages may have timed out)."
          : `Done: ${payload.results.length} row(s).`,
        "success"
      );
      closeModal();
      dom.inspectorPanel.innerHTML = '<p class="inspector-card__empty">Nothing selected.</p>';
    } else {
      setStatus("Empty result set.", "idle");
      renderResultsSummary(payload);
      closeModal();
      dom.inspectorPanel.innerHTML = '<p class="inspector-card__empty">Nothing selected.</p>';
    }
  } catch (error) {
    setStatus(error.message || "Search failed.", "error");
    renderResults([]);
    renderResultsSummary(null);
    closeModal();
    dom.inspectorPanel.innerHTML = `
      <p class="inspector-card__empty">${escapeHtml(error.message || "Search failed.")}</p>
    `;
  } finally {
    setLoading(false);
  }
}

function handleResultsClick(event) {
  const button = event.target.closest("button[data-entity-id][data-field-key]");
  if (!button) {
    return;
  }
  renderInspector(button.dataset.entityId, button.dataset.fieldKey);
}

function bindPresetButtons() {
  for (const button of dom.presetButtons) {
    button.addEventListener("click", () => {
      dom.queryInput.value = button.dataset.query || "";
      dom.queryInput.focus();
    });
  }
}

function downloadJson() {
  if (!state.lastResponse) {
    return;
  }
  const blob = new Blob([JSON.stringify(state.lastResponse, null, 2)], {
    type: "application/json",
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "ciir-search-results.json";
  link.click();
  URL.revokeObjectURL(url);
}

function clearSelection() {
  state.selectedCell = null;
  syncActionButtons();
  syncSelectedCell();
  dom.inspectorPanel.innerHTML = '<p class="inspector-card__empty">Nothing selected.</p>';
  closeModal();
}

function openModal() {
  dom.sourceModal.hidden = false;
  document.body.classList.add("modal-open");
}

function closeModal() {
  dom.sourceModal.hidden = true;
  document.body.classList.remove("modal-open");
}

function handleModalClick(event) {
  const target = event.target.closest("[data-close-modal]");
  if (!target) {
    return;
  }
  clearSelection();
}

function handleDocumentKeydown(event) {
  if (event.key === "Escape" && !dom.sourceModal.hidden) {
    clearSelection();
  }
}

dom.form.addEventListener("submit", runSearch);
dom.resultsBody.addEventListener("click", handleResultsClick);
dom.downloadJsonButton.addEventListener("click", downloadJson);
dom.closeModalButton.addEventListener("click", clearSelection);
dom.sourceModal.addEventListener("click", handleModalClick);
document.addEventListener("keydown", handleDocumentKeydown);
bindPresetButtons();
loadHealth();
syncActionButtons();
