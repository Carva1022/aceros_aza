const selectAll = document.querySelector("#retention-select-all");
const inspectionCheckboxes = [
  ...document.querySelectorAll(".retention-inspection-checkbox"),
];
const selectionCount = document.querySelector("#retention-selection-count");

if (selectAll && selectionCount) {
  function updateSelectionState() {
    const selectedCount = inspectionCheckboxes.filter(
      (checkbox) => checkbox.checked,
    ).length;

    selectionCount.textContent = `${selectedCount} seleccionada${selectedCount === 1 ? "" : "s"}`;
    selectAll.checked = selectedCount > 0
      && selectedCount === inspectionCheckboxes.length;
    selectAll.indeterminate = selectedCount > 0
      && selectedCount < inspectionCheckboxes.length;
  }

  selectAll.addEventListener("change", () => {
    for (const checkbox of inspectionCheckboxes) {
      checkbox.checked = selectAll.checked;
    }
    updateSelectionState();
  });

  for (const checkbox of inspectionCheckboxes) {
    checkbox.addEventListener("change", updateSelectionState);
  }
}
