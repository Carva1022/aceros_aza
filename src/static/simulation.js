(() => {
  const panel = document.querySelector(".simulation-panel");
  if (!panel) return;

  const form = document.querySelector("#simulation-form");
  const startButton = document.querySelector("#simulation-start");
  const stopButton = document.querySelector("#simulation-stop");
  const errorBox = document.querySelector("#simulation-error");
  const stateLabel = document.querySelector("#simulation-state");
  const progressLabel = document.querySelector("#simulation-progress");
  const savedLabel = document.querySelector("#simulation-saved");
  const errorsLabel = document.querySelector("#simulation-errors");
  const progressBar = document.querySelector("#simulation-progress-bar");
  const recentRows = document.querySelector("#simulation-recent-rows");
  const detailFields = {
    runId: document.querySelector("#simulation-run-id"),
    startedAt: document.querySelector("#simulation-started-at"),
    finishedAt: document.querySelector("#simulation-finished-at"),
    duration: document.querySelector("#simulation-duration"),
    workers: document.querySelector("#simulation-workers"),
    rate: document.querySelector("#simulation-rate"),
    recipe: document.querySelector("#simulation-recipe"),
    lot: document.querySelector("#simulation-lot"),
    batch: document.querySelector("#simulation-batch"),
  };
  const labels = {
    idle: "Inactiva",
    running: "En curso",
    stopping: "Deteniendo",
    completed: "Completada",
    stopped: "Detenida",
    failed: "Error",
  };
  const resultLabels = {
    accepted: "Aceptada",
    rejected: "Rechazada",
    review: "En revisión",
  };

  function showError(message) {
    errorBox.textContent = message || "";
    errorBox.hidden = !message;
  }

  function renderRecent(items) {
    recentRows.replaceChildren();
    if (!items.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 8;
      cell.className = "empty";
      cell.textContent = "Todavía no hay resultados.";
      row.append(cell);
      recentRows.append(row);
      return;
    }

    items.forEach((item) => {
      const row = document.createElement("tr");
      [
        item.inspected_at || "—",
        item.external_id || "—",
        item.measured_angle ?? "—",
        item.recipe || "—",
        item.lot || "—",
        item.batch || "—",
        item.error || resultLabels[item.status] || "Error",
      ].forEach((value) => {
        const cell = document.createElement("td");
        cell.textContent = String(value);
        row.append(cell);
      });
      const detailCell = document.createElement("td");
      if (item.inspection_id) {
        if (panel.dataset.inspectionsUrl) {
          const link = document.createElement("a");
          link.href = `${panel.dataset.inspectionsUrl}/${encodeURIComponent(item.inspection_id)}`;
          link.textContent = `#${item.inspection_id}`;
          detailCell.append(link);
        } else {
          detailCell.textContent = `#${item.inspection_id}`;
        }
      } else {
        detailCell.textContent = "—";
      }
      row.append(detailCell);
      recentRows.append(row);
    });
  }

  function render(state) {
    const active = state.status === "running" || state.status === "stopping";
    const requested = state.requested || 0;
    stateLabel.textContent = labels[state.status] || state.status;
    progressLabel.textContent = `${state.completed || 0} / ${requested}`;
    savedLabel.textContent = String(state.saved || 0);
    errorsLabel.textContent = String(state.errors || 0);
    progressBar.max = Math.max(requested, 1);
    progressBar.value = state.completed || 0;
    startButton.disabled = active;
    stopButton.disabled = state.status !== "running";
    form.elements.requests.disabled = active;
    form.elements.workers.disabled = active;
    detailFields.runId.textContent = state.run_id || "—";
    detailFields.startedAt.textContent = state.started_at || "—";
    detailFields.finishedAt.textContent = state.finished_at || "—";
    detailFields.duration.textContent = `${state.elapsed_seconds || 0} s`;
    detailFields.workers.textContent = state.workers || "—";
    detailFields.rate.textContent = `${state.requests_per_second || 0} req/s`;
    detailFields.recipe.textContent = state.references?.recipe || "—";
    detailFields.lot.textContent = state.references?.lot || "—";
    detailFields.batch.textContent = state.references?.batch || "—";
    renderRecent(state.recent || []);
    if (state.status === "failed") showError(state.error || "La simulación falló.");
  }

  async function requestJson(url, options = {}) {
    const response = await fetch(url, { cache: "no-store", ...options, headers: {...options.headers,"X-Requested-With":"XMLHttpRequest"} });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `Error HTTP ${response.status}`);
    return result;
  }

  async function refresh() {
    try {
      render(await requestJson(panel.dataset.statusUrl));
    } catch (error) {
      showError(error.message);
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    showError("");
    startButton.disabled = true;
    try {
      const body = new URLSearchParams(new FormData(form));
      render(await requestJson(panel.dataset.startUrl, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body,
      }));
      await refresh();
    } catch (error) {
      showError(error.message);
      startButton.disabled = false;
    }
  });

  stopButton.addEventListener("click", async () => {
    showError("");
    stopButton.disabled = true;
    const body = new URLSearchParams({
      _csrf_token: form.elements._csrf_token.value,
    });
    try {
      render(await requestJson(panel.dataset.stopUrl, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body,
      }));
    } catch (error) {
      showError(error.message);
      await refresh();
    }
  });

  refresh();
  window.setInterval(refresh, 750);
})();
