(() => {
  const status = document.querySelector("#reports-live-status");
  const resultIds = ["shift-recipe-results", "operator-results"];
  if (!status || resultIds.some((id) => !document.getElementById(id))) return;

  let refreshing = false;

  async function refreshIndicators() {
    if (refreshing) return;
    refreshing = true;
    try {
      const response = await fetch(window.location.href, {
        cache: "no-store",
        headers: {
          Accept: "text/html",
          "X-Requested-With": "XMLHttpRequest",
        },
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);

      const documentText = await response.text();
      const updatedPage = new DOMParser().parseFromString(documentText, "text/html");
      const replacements = resultIds.map((id) => {
        const current = document.getElementById(id);
        const updated = updatedPage.getElementById(id);
        if (!current || !updated) throw new Error("La respuesta no contiene los indicadores.");
        return {
          current,
          children: Array.from(updated.childNodes, (node) => node.cloneNode(true)),
        };
      });
      replacements.forEach(({ current, children }) => current.replaceChildren(...children));
      status.textContent =
        `Actualizado a las ${new Date().toLocaleTimeString()}. ` +
        "Se actualizará nuevamente en 5 segundos.";
    } catch (error) {
      status.textContent = `No se pudieron actualizar los indicadores: ${error.message}`;
    } finally {
      refreshing = false;
    }
  }

  refreshIndicators();
  window.setInterval(refreshIndicators, 5000);
})();
