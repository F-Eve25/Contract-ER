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
  button.textContent = files ? "Checking files…" : "Generating documents…";
  form.setAttribute("aria-busy", "true");

  try {
    const response = await fetch(form.action, { method: "POST", body });
    if (response.status === 413) {
      throw new Error("The upload is over 20 MB. Choose smaller files and try again.");
    }
    if (!response.ok) throw new Error("The request could not be completed. Please try again.");

    const next = new DOMParser().parseFromString(await response.text(), "text/html").body;
    const view = next.dataset.activeView;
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

document.querySelector("#example").onclick = () => {
  for (const input of document.querySelectorAll("[data-example]")) input.value = input.dataset.example;
};
const picker = document.querySelector('select[name="key"]');
function syncTemplate() {
  const file = picker.nextElementSibling;
  file.hidden = file.disabled = !!picker.value;
  file.required = !picker.value;
}
picker.onchange = syncTemplate;
syncTemplate();
