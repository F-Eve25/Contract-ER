const batchForm = document.querySelector("#generate-batch");
const selectAll = batchForm.querySelector("#select-all");
const selectionCount = batchForm.querySelector("#selection-count");
const generateButton = batchForm.querySelector("button[type=submit]");
const recordBoxes = batchForm.querySelectorAll("[data-record-id]");
const total = Number(batchForm.dataset.total);
const scope = JSON.stringify([batchForm.action, batchForm.elements.q.value]);
const storageKey = "contract-filler.generate-selection";

// In all mode, the IDs are the records the user has unchecked.
let allSelected = false;
let ids = new Set();

function updateSelection() {
    const count = allSelected ? total - ids.size : ids.size;
    selectAll.checked = count === total;
    selectAll.indeterminate = count > 0 && count < total;
    selectionCount.textContent = `${count} selected`;
    generateButton.disabled = count <= 0;
    for (const box of recordBoxes) {
        box.checked = allSelected !== ids.has(Number(box.dataset.recordId));
    }
}

function saveSelection() {
    try {
        sessionStorage.setItem(storageKey, JSON.stringify({scope, allSelected, ids: [...ids]}));
    } catch {
        // The current page still works if browser storage is unavailable.
    }
    updateSelection();
}

function restoreSelection() {
    try {
        const saved = JSON.parse(sessionStorage.getItem(storageKey));
        allSelected = saved?.scope === scope && saved.allSelected;
        ids = new Set(saved?.scope === scope ? saved.ids : []);
    } catch {
        // Keep the in-memory selection if browser storage is unavailable.
    }
    updateSelection();
}

selectAll.addEventListener("change", () => {
    allSelected = selectAll.checked;
    ids.clear();
    saveSelection();
});

for (const box of recordBoxes) {
    box.addEventListener("change", () => {
        const id = Number(box.dataset.recordId);
        if (box.checked !== allSelected) {
            ids.add(id);
        } else {
            ids.delete(id);
        }
        saveSelection();
    });
}

batchForm.addEventListener("submit", () => {
    batchForm.elements.selection_mode.value = allSelected ? "all" : "manual";
    batchForm.elements.selection_ids.value = JSON.stringify([...ids]);
});

restoreSelection();
window.addEventListener("pageshow", restoreSelection);
