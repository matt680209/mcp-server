const loginView = document.querySelector("#login-view");
const settingsView = document.querySelector("#settings-view");
const settingsForm = document.querySelector("#settings-form");
const messageBox = document.querySelector("#settings-message");
let currentSettings = null;
let nextAdapterKey = 0;
let selectedAdapterKey = "";
const adapterSelect = document.querySelector("#adapter-select");
const adapterError = document.querySelector("#adapter-error");
const newAdapterOption = "__new_adapter__";

function adapterRows() {
  return [...document.querySelectorAll("#adapters-list .adapter-row")];
}

function adapterLabel(row) {
  const id = row.querySelector('[data-key="id"]').value.trim();
  const name = row.querySelector('[data-key="name"]').value.trim();
  return `${name || "New adapter"} (${id || "no ID"})`;
}

function selectAdapter(key) {
  selectedAdapterKey = key;
  adapterSelect.value = key;
  adapterRows().forEach((row) => { row.hidden = row.dataset.adapterKey !== key; });
}

function refreshAdapterSelector(selected = selectedAdapterKey) {
  adapterSelect.replaceChildren();
  adapterRows().forEach((row) => adapterSelect.add(new Option(adapterLabel(row), row.dataset.adapterKey)));
  adapterSelect.add(new Option("＋ Add new adapter", newAdapterOption));
  if (!adapterRows().some((row) => row.dataset.adapterKey === selected)) {
    selected = adapterRows()[0]?.dataset.adapterKey || "";
  }
  selectAdapter(selected);
}

function showMessage(message, isError = false) {
  messageBox.textContent = message;
  messageBox.hidden = !message;
  messageBox.classList.toggle("is-error", isError);
}

function lineList(value) {
  return value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
}

function makeEditorLabel(caption, control) {
  const label = document.createElement("label");
  const title = document.createElement("span");
  title.className = "field-label";
  title.textContent = caption;
  label.append(title, control);
  return label;
}

function textInput(value, placeholder = "") {
  const input = document.createElement("input");
  input.type = "text";
  input.value = value || "";
  input.placeholder = placeholder;
  return input;
}

function numberInput(value, minimum, maximum) {
  const input = document.createElement("input");
  input.type = "number";
  input.min = String(minimum);
  input.max = String(maximum);
  input.value = String(value);
  return input;
}

function checkInput(checked, caption = "Enabled") {
  const input = document.createElement("input");
  input.type = "checkbox";
  input.checked = Boolean(checked);
  const label = document.createElement("label");
  label.className = "check-label";
  label.append(input, document.createTextNode(caption));
  return { input, label };
}

function removeButton(row, label) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "remove-button";
  button.textContent = "Remove";
  button.setAttribute("aria-label", `Remove ${label}`);
  button.addEventListener("click", () => row.remove());
  return button;
}

function addApplication(application = {}) {
  const row = document.createElement("div");
  row.className = "editor-row app-row";
  const id = textInput(application.id || "", "Application ID");
  id.dataset.key = "id";
  const name = textInput(application.name || "", "Display name");
  name.dataset.key = "name";
  const terms = textInput((application.match_terms || []).join(", "), "Match terms, separated by commas");
  terms.dataset.key = "match_terms";
  const adapter = document.createElement("select");
  adapter.dataset.key = "adapter";
  adapter.add(new Option("Select an adapter", ""));
  for (const item of adapterRows()) {
    const adapterId = item.querySelector('[data-key="id"]').value.trim();
    const adapterName = item.querySelector('[data-key="name"]').value.trim();
    if (adapterId) {
      const option = new Option(adapterName || adapterId, adapterId);
      option.dataset.adapterKey = item.dataset.adapterKey;
      adapter.add(option);
    }
  }
  adapter.value = application.adapter || "";
  const concurrency = numberInput(application.max_concurrency || 15, 1, 64);
  concurrency.dataset.key = "max_concurrency";
  const timeout = numberInput(application.timeout_seconds || 900, 1, 86400);
  timeout.dataset.key = "timeout_seconds";
  const enabled = checkInput(application.enabled !== false);
  enabled.input.dataset.key = "enabled";
  row.append(
    makeEditorLabel("Application ID", id),
    makeEditorLabel("Name", name),
    makeEditorLabel("Match terms", terms),
    makeEditorLabel("Adapter", adapter),
    makeEditorLabel("Concurrency", concurrency),
    makeEditorLabel("Timeout (seconds)", timeout),
    enabled.label,
    removeButton(row, "Application"),
  );
  document.querySelector("#applications-list").append(row);
  refreshTestApplications();
}

function addField(field = {}, container, locked = false, allowZip = false) {
  const row = document.createElement("div");
  row.className = "editor-row field-row";
  const name = textInput(field.name || "", "field_name");
  name.dataset.key = "name";
  const label = textInput(field.label || "", "Display label");
  label.dataset.key = "label";
  const type = document.createElement("select");
  type.dataset.key = "type";
  [["text", "Single-line text"], ["textarea", "Multiline text"], ["datetime", "Date and time"]].forEach(([value, title]) => type.add(new Option(title, value)));
  if (allowZip) type.add(new Option("ZIP file", "zip"));
  type.value = field.type || "text";
  const maxLength = numberInput(field.max_length || 1000, 1, 100000);
  maxLength.dataset.key = "max_length";
  const required = checkInput(field.required, "Required");
  required.input.dataset.key = "required";
  const placeholder = textInput(field.placeholder || "", "Placeholder text");
  placeholder.dataset.key = "placeholder";
  const maxLengthLabel = makeEditorLabel("Character limit", maxLength);
  const placeholderLabel = makeEditorLabel("Placeholder", placeholder);
  const updateType = () => {
    maxLengthLabel.hidden = type.value === "zip";
    placeholderLabel.hidden = type.value === "zip";
  };
  type.addEventListener("change", updateType);
  updateType();
  name.readOnly = locked;
  type.disabled = locked;
  required.input.disabled = locked;
  row.append(
    makeEditorLabel("Field name", name),
    makeEditorLabel("Label", label),
    makeEditorLabel("Type", type),
    maxLengthLabel,
    required.label,
    placeholderLabel,
  );
  if (!locked) row.append(removeButton(row, "input field"));
  container.append(row);
}

function addAdapter(adapter = {}) {
  const row = document.createElement("div");
  row.className = "editor-row adapter-row";
  row.dataset.adapterKey = `adapter-${++nextAdapterKey}`;
  const id = textInput(adapter.id || "", "Adapter ID");
  id.dataset.key = "id";
  id.readOnly = Boolean(adapter.id);
  const name = textInput(adapter.name || "", "Adapter name");
  name.dataset.key = "name";
  const kind = document.createElement("input");
  kind.type = "hidden";
  kind.dataset.key = "kind";
  kind.value = adapter.kind || "unconfigured";
  const status = document.createElement("p");
  status.className = "muted-note";
  status.textContent = kind.value === "intelavatar" ? "IntelAvatar backend: ready"
    : kind.value === "sleep_study" ? "Sleep Study backend: ready"
    : "Backend not connected: applications using this adapter cannot be enabled.";
  const fields = document.createElement("div");
  fields.className = "editor-list adapter-fields";
  for (const field of adapter.fields || []) {
    addField(field, fields, kind.value === "intelavatar" && ["time", "question"].includes(field.name), kind.value !== "intelavatar");
  }
  const add = document.createElement("button");
  add.type = "button";
  add.className = "text-button";
  add.textContent = "＋ Add input field";
  add.addEventListener("click", () => addField({}, fields, false, kind.value !== "intelavatar"));
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "remove-button";
  remove.textContent = "Remove adapter";
  remove.addEventListener("click", () => {
    const used = [...document.querySelectorAll("#applications-list .app-row")]
      .filter((app) => app.querySelector('[data-key="adapter"]').selectedOptions[0]?.dataset.adapterKey === row.dataset.adapterKey)
      .map((app) => app.querySelector('[data-key="name"]').value || app.querySelector('[data-key="id"]').value);
    if (used.length) return showMessage(`Adapter is used by: ${used.join(", ")}. Reassign them before removal.`, true);
    row.remove();
    refreshAdapterSelector();
    refreshAdapterOptions();
  });
  row.append(makeEditorLabel("Adapter ID", id), makeEditorLabel("Adapter display name", name),
    kind, status, fields, add, remove);
  document.querySelector("#adapters-list").append(row);
  return row;
}

function refreshAdapterOptions() {
  const adapters = adapterRows().map((row) => ({
    id: row.querySelector('[data-key="id"]').value.trim(),
    name: row.querySelector('[data-key="name"]').value.trim(),
    key: row.dataset.adapterKey,
  }));
  document.querySelectorAll("#applications-list .app-row select[data-key='adapter']").forEach((select) => {
    const selectedKey = select.selectedOptions[0]?.dataset.adapterKey;
    const selectedValue = select.value;
    select.replaceChildren(new Option("Select an adapter", ""));
    adapters.filter((item) => item.id || item.key === selectedKey).forEach((item) => {
      const option = new Option(item.name || item.id || "New adapter", item.id);
      option.dataset.adapterKey = item.key;
      select.add(option);
    });
    const option = [...select.options].find((item) => selectedKey ? item.dataset.adapterKey === selectedKey : item.value === selectedValue);
    if (option) option.selected = true;
  });
}

function refreshTestApplications() {
  const selector = document.querySelector("#test-application");
  const selected = selector.value;
  selector.replaceChildren();
  for (const app of currentSettings?.applications || []) {
    if (app.enabled) selector.add(new Option(app.name || app.id, app.id));
  }
  if ([...selector.options].some((option) => option.value === selected)) selector.value = selected;
}

function renderSettings(settings) {
  adapterError.hidden = true;
  const selectedId = adapterRows().find((row) => row.dataset.adapterKey === adapterSelect.value)?.querySelector('[data-key="id"]').value;
  currentSettings = settings;
  document.querySelector("#dns-name").value = settings.network.dns_name || "";
  document.querySelector("#network-host").value = settings.network.host;
  document.querySelector("#network-port").value = settings.network.port;
  document.querySelector("#max-users").value = settings.limits.max_users;
  document.querySelector("#per-session").value = settings.limits.per_session;
  document.querySelector("#max-concurrency").value = settings.limits.max_concurrency;
  document.querySelector("#max-queue").value = settings.limits.max_queue;
  document.querySelector("#allowed-hosts").value = settings.source_access.allowed_hosts.join("\n");
  document.querySelector("#shared-roots").value = settings.source_access.shared_roots.join("\n");
  document.querySelector("#applications-list").replaceChildren();
  document.querySelector("#adapters-list").replaceChildren();
  settings.adapters.forEach(addAdapter);
  const selectedRow = adapterRows().find((row) => row.querySelector('[data-key="id"]').value === selectedId);
  refreshAdapterSelector(selectedRow?.dataset.adapterKey);
  settings.applications.forEach(addApplication);
  refreshTestApplications();
  renderSelectedTestFields();
  if (settings.migration_notices?.length) showMessage(settings.migration_notices.join(" "));
}

function validateAdapterEditors() {
  const rows = adapterRows();
  if (!rows.length || rows.length > 20) {
    showMessage("Configure between 1 and 20 adapters.", true);
    return false;
  }
  const ids = new Set();
  for (const row of rows) {
    const id = row.querySelector('[data-key="id"]');
    const name = row.querySelector('[data-key="name"]');
    const fail = (control, detail) => {
      selectAdapter(row.dataset.adapterKey);
      const message = `Adapter ${id.value.trim() || "(new)"}: ${detail}`;
      adapterError.textContent = message;
      adapterError.hidden = false;
      showMessage(message, true);
      control.focus();
      return false;
    };
    const value = id.value.trim();
    if (!/^[a-zA-Z0-9_-]{1,40}$/.test(value) || ids.has(value)) return fail(id, "ID must be unique and contain 1–40 letters, numbers, underscores, or hyphens.");
    ids.add(value);
    if (!name.value.trim() || name.value.trim().length > 100) return fail(name, "Name must contain 1–100 characters.");
    const fields = [...row.querySelectorAll(".field-row")];
    if (fields.length > 50) return fail(row.querySelector(".adapter-fields button") || name, "At most 50 input fields are supported.");
    const names = new Set();
    let zipCount = 0;
    for (const field of fields) {
      const fieldName = field.querySelector('[data-key="name"]');
      const label = field.querySelector('[data-key="label"]');
      const limit = field.querySelector('[data-key="max_length"]');
      const type = field.querySelector('[data-key="type"]');
      const fieldValue = fieldName.value.trim();
      if (!/^[a-zA-Z][a-zA-Z0-9_]{0,39}$/.test(fieldValue) || names.has(fieldValue) || ["file", "source"].includes(fieldValue)) {
        return fail(fieldName, `Invalid or duplicate input field name: ${fieldValue || "(empty)"}.`);
      }
      names.add(fieldValue);
      if (!label.value.trim() || label.value.trim().length > 100) return fail(label, `Input field ${fieldValue}: label must contain 1–100 characters.`);
      if (type.value === "zip" && ++zipCount > 2) return fail(type, "At most two additional ZIP fields are supported.");
      if (!Number.isInteger(Number(limit.value)) || !limit.value || Number(limit.value) < 1 || Number(limit.value) > 100000) {
        return fail(limit, `Input field ${fieldValue}: character limit must be between 1 and 100000.`);
      }
    }
  }
  return true;
}

function renderSelectedTestFields() {
  const app = currentSettings.applications.find((item) => item.id === document.querySelector("#test-application").value);
  const adapter = app && currentSettings.adapters.find((item) => item.id === app.adapter);
  renderTestFields(adapter?.fields || []);
}

function renderTestFields(fields) {
  const container = document.querySelector("#test-fields");
  container.replaceChildren();
  for (const field of fields) {
    const wrapper = document.createElement("label");
    wrapper.className = "field-wrap";
    const title = document.createElement("span");
    title.className = "field-label";
    title.textContent = field.label;
    const control = field.type === "textarea" ? document.createElement("textarea") : document.createElement("input");
    control.name = field.name;
    control.maxLength = field.max_length;
    control.placeholder = field.placeholder || "";
    control.required = field.required;
    if (field.type === "textarea") control.rows = 3;
    else if (field.type === "zip") { control.type = "file"; control.accept = ".zip,application/zip"; }
    else control.type = "text";
    wrapper.append(title, control);
    container.append(wrapper);
  }
}

function collectSettings() {
  const applications = [...document.querySelectorAll("#applications-list .app-row")].map((row) => ({
    id: row.querySelector('[data-key="id"]').value.trim(),
    name: row.querySelector('[data-key="name"]').value.trim(),
    adapter: row.querySelector('[data-key="adapter"]').value,
    match_terms: lineList(row.querySelector('[data-key="match_terms"]').value.replaceAll(",", "\n")),
    enabled: row.querySelector('[data-key="enabled"]').checked,
    max_concurrency: Number(row.querySelector('[data-key="max_concurrency"]').value),
    timeout_seconds: Number(row.querySelector('[data-key="timeout_seconds"]').value),
  }));
  const adapters = [...document.querySelectorAll("#adapters-list .adapter-row")].map((adapter) => ({
    id: adapter.querySelector('[data-key="id"]').value.trim(),
    name: adapter.querySelector('[data-key="name"]').value.trim(),
    kind: adapter.querySelector('[data-key="kind"]').value,
    fields: [...adapter.querySelectorAll(".field-row")].map((row) => ({
    name: row.querySelector('[data-key="name"]').value.trim(),
    label: row.querySelector('[data-key="label"]').value.trim(),
    type: row.querySelector('[data-key="type"]').value,
    required: row.querySelector('[data-key="required"]').checked,
    max_length: Number(row.querySelector('[data-key="max_length"]').value),
    placeholder: row.querySelector('[data-key="placeholder"]').value,
    })),
  }));
  return {
    network: {
      dns_name: document.querySelector("#dns-name").value.trim(),
      host: document.querySelector("#network-host").value.trim(),
      port: Number(document.querySelector("#network-port").value),
    },
    limits: {
      max_users: Number(document.querySelector("#max-users").value),
      per_session: Number(document.querySelector("#per-session").value),
      max_concurrency: Number(document.querySelector("#max-concurrency").value),
      max_queue: Number(document.querySelector("#max-queue").value),
    },
    applications,
    adapters,
    migration_notices: currentSettings.migration_notices || [],
    source_access: {
      allowed_hosts: lineList(document.querySelector("#allowed-hosts").value),
      shared_roots: lineList(document.querySelector("#shared-roots").value),
    },
  };
}

async function getJson(url, options = {}) {
  const response = await fetch(url, { credentials: "same-origin", ...options });
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || "Request failed.");
  return data;
}

async function loadSettings() {
  const data = await getJson("/api/admin/settings");
  loginView.hidden = true;
  settingsView.hidden = false;
  renderSettings(data.settings);
}

async function initialize() {
  try {
    const status = await getJson("/api/admin/status");
    document.querySelector("#password-notice").hidden = status.password_configured;
    if (!status.authenticated) {
      loginView.hidden = false;
      settingsView.hidden = true;
      return;
    }
    await loadSettings();
  } catch {
    document.querySelector("#password-notice").hidden = true;
    loginView.hidden = false;
    settingsView.hidden = true;
  }
}

document.querySelector("#login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const error = document.querySelector("#login-error");
  error.hidden = true;
  try {
    await getJson("/api/admin/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: document.querySelector("#admin-password").value }),
    });
    document.querySelector("#admin-password").value = "";
    await loadSettings();
  } catch (reason) {
    error.textContent = reason.message;
    error.hidden = false;
  }
});

document.querySelector("#logout-button").addEventListener("click", async () => {
  await getJson("/api/admin/logout", { method: "POST" });
  settingsView.hidden = true;
  loginView.hidden = false;
});

document.querySelector("#add-application").addEventListener("click", () => addApplication());
adapterSelect.addEventListener("change", () => {
  if (adapterSelect.value !== newAdapterOption) {
    selectAdapter(adapterSelect.value);
    return;
  }
  if (adapterRows().length >= 20) {
    refreshAdapterSelector();
    showMessage("At most 20 adapters are supported.", true);
    return;
  }
  const row = addAdapter();
  refreshAdapterSelector(row.dataset.adapterKey);
  row.querySelector('[data-key="id"]').focus();
});
document.querySelector("#adapters-list").addEventListener("input", () => {
  refreshAdapterSelector();
  refreshAdapterOptions();
});
document.querySelector("#test-application").addEventListener("change", renderSelectedTestFields);
document.querySelector("#applications-list").addEventListener("input", refreshTestApplications);
document.querySelector("#applications-list").addEventListener("change", refreshTestApplications);

settingsForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  showMessage("");
  adapterError.hidden = true;
  if (!validateAdapterEditors() || !settingsForm.reportValidity()) return;
  try {
    const response = await getJson("/api/admin/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectSettings()),
    });
    renderSettings(response.settings);
    showMessage(response.restart_required ? "Settings saved. Restart the server to apply the DNS name, bind address, or port." : "Settings saved.");
  } catch (error) {
    showMessage(error.message, true);
  }
});

document.querySelector("#test-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const output = document.querySelector("#test-result");
  const file = document.querySelector("#test-file").files[0];
  if (!file) return;
  const controls = [...document.querySelectorAll("#test-fields [name]")];
  const fields = Object.fromEntries(controls.filter((control) => control.type !== "file").map((control) => [control.name, control.value]));
  const data = new FormData();
  data.set("application_id", document.querySelector("#test-application").value);
  data.set("source_kind", "upload");
  data.set("fields_json", JSON.stringify(fields));
  controls.filter((control) => control.type === "file" && control.files.length).forEach((control) => {
    data.set(`file_field:${control.name}`, control.files[0], control.files[0].name);
  });
  data.set("upload", file, file.name);
  output.textContent = "Submitting test task...";
  try {
    const task = await getJson("/api/admin/test", { method: "POST", body: data });
    output.textContent = `Task ${task.task_id.slice(0, 8)} submitted. Waiting for results...`;
    await pollTask(task.task_id, output);
  } catch (error) {
    output.textContent = error.message;
  }
});

async function pollTask(taskId, output) {
  for (let attempt = 0; attempt < 900; attempt += 1) {
    const task = await getJson(`/api/tasks/${encodeURIComponent(taskId)}`);
    output.textContent = `${task.status} · ${task.message || ""}`;
    if (task.status === "SUCCEEDED") {
      const result = await getJson(`/api/tasks/${encodeURIComponent(taskId)}/result`);
      output.replaceChildren();
      const text = document.createElement("pre");
      text.className = "result-copy";
      text.textContent = result.text || JSON.stringify(result);
      output.append(text);
      for (const file of result.files || []) {
        const link = document.createElement("a");
        link.className = "result-download";
        link.href = `/api/tasks/${encodeURIComponent(taskId)}/files/${encodeURIComponent(file.file_id)}`;
        link.textContent = `Download ${file.name}`;
        output.append(link);
      }
      return;
    }
    if (["FAILED", "CANCELLED", "TIMED_OUT"].includes(task.status)) {
      output.textContent = task.error || task.message || task.status;
      return;
    }
    await new Promise((resolve) => window.setTimeout(resolve, 1000));
  }
  output.textContent = "The test is still running. Check the workspace shortly.";
}

initialize();
