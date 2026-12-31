const workspace = document.body;

function updateField(select) {
  const input = select.nextElementSibling;
  const isText = select.value === "text";
  input.hidden = input.disabled = !isText;
  input.required = isText;
}

function visibleContractChecks(form) {
  return Array.from(form.querySelectorAll('tr:not([hidden]) input[name="filename"]:enabled'));
}

function updateResultSelection(form) {
  const card = form.closest(".results-card");
  const button = card.querySelector("[data-download-selected]");
  if (!button) return;

  const count = form.querySelectorAll('input[name="filename"]:checked:enabled').length;
  card.querySelector("[data-selection-count]").textContent = `${count} selected`;
  button.disabled = count === 0;

  const master = form.querySelector("[data-select-all]");
  const visible = visibleContractChecks(form);
  const selected = visible.filter((checkbox) => checkbox.checked).length;
  master.disabled = visible.length === 0;
  master.checked = selected > 0 && selected === visible.length;
  master.indeterminate = selected > 0 && selected < visible.length;
}

function searchResults(search) {
  const form = search.closest(".results-card").querySelector("[data-results-form]");
  const filters = Array.from(search.querySelectorAll("[data-result-search]"), (input) => [
    input.name, input.value.trim().toLowerCase()
  ]);
  let hasMatches = false;
  for (const row of form.querySelectorAll("[data-result-row]")) {
    const matches = filters.every(([name, query]) =>
      row.querySelector(`[data-search-field="${name}"]`).textContent.toLowerCase().includes(query)
    );
    row.hidden = !matches;
    hasMatches ||= matches;
  }
  form.querySelector("[data-no-results]").hidden = hasMatches;
  updateResultSelection(form);
}

function activateView(view, { focus = false, updateUrl = false } = {}) {
  workspace.dataset.activeView = view;
  if (updateUrl && view === 'details') {
    const form = document.querySelector('.mapping-form');
    if (form) history.replaceState(null, '', form.action.replace('/generate/', '/details/'));
  }
  for (const panel of workspace.querySelectorAll("[data-view]")) {
    panel.hidden = panel.dataset.view !== view;
    if (!panel.hidden && focus) {
      const target = panel.querySelector("[data-feedback] [role=alert]") || panel.querySelector("h1");
      target.tabIndex = -1;
      target.focus({ preventScroll: true });
      window.scrollTo(0, 0);
    }
  }

  for (const tab of workspace.querySelectorAll(".tab")) {
    if (tab.dataset.viewLink === view) {
      tab.setAttribute("aria-current", "page");
      if (updateUrl) history.replaceState(null, "", tab.href);
    } else {
      tab.removeAttribute("aria-current");
    }
  }

  const results = workspace.querySelector("[data-results-form]");
  if (view === "results" && results) updateResultSelection(results);
}

workspace.addEventListener("click", (event) => {
  const link = event.target.closest("[data-view-link]");
  if (!link || event.defaultPrevented || event.button !== 0 ||
      event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;

  if (link.dataset.viewLink === 'results' && !document.querySelector('.exports') && document.querySelector('.mapping-form')) {
    event.preventDefault();
    location.assign('/?view=results');
    return;
  }
  event.preventDefault();
  activateView(link.dataset.viewLink, { focus: true, updateUrl: true });
});

workspace.addEventListener("change", (event) => {
  const control = event.target;
  if (control.matches(".field select")) updateField(control);
  if (control.matches("[data-select-all]")) {
    for (const checkbox of visibleContractChecks(control.form)) checkbox.checked = control.checked;
    updateResultSelection(control.form);
  }
  if (control.matches('[data-results-form] input[name="filename"]')) updateResultSelection(control.form);

  if (control.matches(".file-picker input")) {
    const filename = control.files[0]?.name || "No file selected";
    const name = control.parentElement.querySelector("[data-filename]");
    name.textContent = filename;
    name.title = filename;
    control.closest(".file-card").classList.toggle("file-card--selected", control.files.length > 0);
  }
});

// Keep only digests for completed batches in this browser, never raw form values.
const historyKey = 'internship.completed.v1';
let inPageHistory = null;
function readHistory() {
  if (inPageHistory) return inPageHistory;
  try {
    const ids = JSON.parse(localStorage.getItem(historyKey) || '[]');
    if (Array.isArray(ids)) return ids.filter(id => typeof id === 'string');
  } catch { /* Storage blocked. In-page history remains available. */ }
  return [];
}
function remember(id) {
  const prefix = id.split(':')[0] + ':';
  const ids = [id, ...readHistory().filter(item => !item.startsWith(prefix))].slice(0, 500);
  try { localStorage.setItem(historyKey, JSON.stringify(ids)); inPageHistory = null; }
  catch { inPageHistory = ids; }
}
async function settingsId(form, fields) {
  // Ignore automatic tag changes caused solely by a new template or profile.
  const overrides = [];
  for (const select of form.querySelectorAll('select[data-default]')) {
    const source = fields.get(select.name);
    const tag = select.name.slice('source__'.length);
    if (source !== select.dataset.default || source === 'text') {
      overrides.push([tag,source,source === 'text' ? fields.get('text__'+tag).trim() : '']);
    }
  }
  overrides.sort(([a],[b]) => a < b ? -1 : a > b ? 1 : 0);
  const bytes = new TextEncoder().encode(JSON.stringify(overrides));
  const hash = await crypto.subtle.digest('SHA-256',bytes);
  const mapping = Array.from(new Uint8Array(hash),x=>x.toString(16).padStart(2,'0')).join('');
  return [form.dataset.digest,form.dataset.templateDigest,form.dataset.profileDigest,mapping].join(':');
}
function confirmationType(form, fields, id) {
  const regenerate = fields.has('regenerate');
  if (!regenerate && Number(form.dataset.total) <= Number(form.dataset.previous)) return null;
  const current = id.split(':');
  const previous = readHistory().find(item=>item.startsWith(current[0]+':'));
  if (!previous) return regenerate ? {changes:[], spreadsheet:true} : null;
  const prior = previous.split(':');
  // Earlier V4 builds tracked only the template. Never infer missing settings.
  const changes = ['Template','Company Profile','Field Mapping'].filter(
    (_,i)=>prior[i+1] && prior[i+1] !== current[i+1]);
  return {changes, legacy:prior.length < 4};
}
function confirmRepeat({changes, legacy, spreadsheet}) {
  const dialog = document.querySelector('#repeat-check');
  const updated = changes.length > 0;
  dialog.querySelector('#repeat-title').textContent = updated
    ? 'Generate with updated settings?' : 'Generate documents again?';
  dialog.querySelector('[value="proceed"]').textContent = updated
    ? 'Generate documents' : 'Generate again';
  let message = 'Documents have already been generated using the same data and settings.';
  if (spreadsheet) message = 'This spreadsheet marks some documents as already generated.';
  if (legacy) message = 'Documents have previously been generated using the same candidate and job lists.';
  if (updated) message = 'Documents have previously been generated for this batch. The following settings have changed:';
  dialog.querySelector('#repeat-message').textContent = message;
  const list = dialog.querySelector('#changed-settings');
  list.replaceChildren(...changes.map(name=>{
    const row = document.createElement('li');
    row.textContent = name;
    return row;
  }));
  list.hidden = !updated;
  return new Promise(resolve => {
    dialog.returnValue = 'cancel';
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'proceed'), {once:true});
    dialog.showModal();
  });
}

let submitting = false;

workspace.addEventListener("submit", async (event) => {
  const form = event.target;
  if (form.matches("[data-results-search]")) {
    event.preventDefault();
    searchResults(form);
    return;
  }
  if (!form.matches("[data-workspace-form]")) return;

  event.preventDefault();
  if (submitting) return;

  const panel = form.closest("[data-view]");
  const feedback = panel.querySelector("[data-feedback]");
  const button = form.querySelector("button[type=submit]");
  const buttonLabel = button.innerHTML;
  const files = panel.dataset.view === "upload";
  const fields = new FormData(form);
  const body = files ? fields : new URLSearchParams(fields);

  submitting = true;
  feedback.replaceChildren();
  button.disabled = true;
  button.textContent = files ? "Checking files…" : "Checking history…";
  form.setAttribute("aria-busy", "true");

  try {
    let id;
    if (!files) {
      id = await settingsId(form, fields);
      const type = confirmationType(form, fields, id);
      if (type && !(await confirmRepeat(type))) return;
      button.textContent = "Generating documents…";
    }
    const response = await fetch(form.action, { method: "POST", body });
    if (response.status === 413) {
      throw new Error("The upload is over 20 MB. Choose smaller files and try again.");
    }
    if (!response.ok) throw new Error("The request could not be completed. Please try again.");

    const next = new DOMParser().parseFromString(await response.text(), "text/html").body;
    const view = next.dataset.activeView;
    if (id && view === 'results' && Number(next.querySelector('[data-created]')?.dataset.created) > 0) {
      remember(id);
    }
    if (!view) throw new Error("The server returned an unexpected response. Please try again.");

    const nextFeedback = next.querySelector(`[data-view=${view}] [data-feedback]`);
    if (view === panel.dataset.view && nextFeedback.querySelector("[role=alert]")) {
      // Keep the selected files and edited values when validation fails.
      feedback.replaceWith(nextFeedback);
    } else {
      // Keep the upload form in the document so the browser retains its file selections.
      const incomingUpload = next.querySelector('[data-view="upload"]');
      workspace.querySelector('[data-view="upload"] [data-feedback]')
        .replaceWith(incomingUpload.querySelector("[data-feedback]"));

      workspace.querySelector(".site-header").replaceWith(next.querySelector(".site-header"));
      for (const section of ["details", "results"]) {
        workspace.querySelector(`[data-view=${section}]`).replaceWith(next.querySelector(`[data-view=${section}]`));
      }
      workspace.querySelectorAll(".field select").forEach(updateField);
    }

    activateView(view, { focus: true, updateUrl: true });
  } catch (error) {
    const alert = document.createElement("div");
    alert.className = "notice notice--error";
    alert.setAttribute("role", "alert");
    alert.textContent = error instanceof TypeError
      ? "Could not connect to the server. Check the connection and try again."
      : error.message;
    panel.querySelector("[data-feedback]").replaceChildren(alert);
    if (!panel.hidden) activateView(panel.dataset.view, { focus: true });
  } finally {
    submitting = false;
    button.disabled = false;
    button.innerHTML = buttonLabel;
    form.removeAttribute("aria-busy");
  }
});

workspace.querySelectorAll(".field select").forEach(updateField);
workspace.dataset.enhanced = "true";
activateView(workspace.dataset.activeView);

const profileForm = document.querySelector('#company form');
function profileEdited() {
  document.querySelector("#profile-state").removeAttribute("data-state");
  document.querySelector('#profile-state').textContent = 'Unsaved changes. Click Save profile to apply them.';
  document.querySelector('.saved')?.remove();
}
profileForm.addEventListener('input', profileEdited);
function fillProfile(sample) {
  for (const input of profileForm.querySelectorAll('[data-example]')) input.value = sample ? input.dataset.example : '';
  profileEdited();
}
document.querySelector('#example').onclick = () => fillProfile(true);
document.querySelector('#clear-profile').onclick = () => fillProfile(false);
const picker = document.querySelector('select[name="key"]');
function syncTemplate() {
  const file = picker.nextElementSibling;
  file.hidden = file.disabled = !!picker.value;
  file.required = !picker.value;
}
picker.onchange = syncTemplate;
syncTemplate();

// Update only the settings that were submitted. Keep both panels and batch inputs intact.
const libraryForm = document.querySelector('#library form[action="/library"]');
libraryForm.addEventListener('change', () => {
  document.querySelector('#library-state').textContent = '';
});
for (const form of [profileForm, libraryForm]) {
  const profile = form === profileForm;
  const status = document.querySelector(profile ? '#profile-state' : '#library-state');
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (form.hasAttribute('aria-busy')) return;
    const data = new FormData(form);
    const controls = Array.from(form.elements).filter(control => !control.disabled);
    form.setAttribute('aria-busy', 'true');
    controls.forEach(control => control.disabled = true);
    document.querySelector('.saved')?.remove();
    status.dataset.state = 'pending';
    status.textContent = 'Saving…';
    try {
      const response = await fetch(form.action, {method:'POST', body:data});
      if (response.status === 413) throw new Error('File too large. Choose a file under 20 MB.');
      if (!response.ok) throw new Error('Could not save. Please try again.');
      const next = new DOMParser().parseFromString(await response.text(), 'text/html');
      const saved = new URL(response.url).searchParams.get('saved');
      if (!(profile ? ['profile','cleared'].includes(saved) : saved === 'template')) {
        const warning = next.querySelector('[data-view="upload"] [data-feedback] [role="alert"]');
        throw new Error(warning?.textContent.trim() || 'Could not confirm the save. Please try again.');
      }
      const summary = profile ? '#company summary small' : '#library summary small';
      document.querySelector(summary).textContent = next.querySelector(summary).textContent;
      if (profile) {
        status.textContent = saved === 'cleared' ? 'Company profile cleared.' : 'Company profile saved.';
      } else {
        document.querySelector('#template-entries').replaceWith(next.querySelector('#template-entries'));
        picker.replaceChildren(...next.querySelector('select[name="key"]').children);
        picker.value = new URL(response.url).searchParams.get('pick');
        syncTemplate();
        form.reset();
        status.textContent = 'Template saved and selected.';
      }
      status.dataset.state = 'success';
    } catch (err) {
      status.dataset.state = 'error';
      status.textContent = err instanceof TypeError ? 'Could not confirm the save. Check your connection.' : err.message;
    } finally {
      controls.forEach(control => control.disabled = false);
      form.removeAttribute('aria-busy');
    }
  });
}
