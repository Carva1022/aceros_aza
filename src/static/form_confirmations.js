document.addEventListener("submit", (event) => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement) || form.method.toLowerCase() !== "post") {
    return;
  }
  if (form.dataset.confirm === "skip") {
    return;
  }

  const submitter = event.submitter;
  const button = submitter instanceof HTMLElement
    ? submitter
    : form.querySelector('button[type="submit"], input[type="submit"]');
  const action = button?.textContent?.trim() || button?.value || "esta acción";
  const message = button?.dataset.confirmMessage || form.dataset.confirmMessage
    || `¿Está seguro de que desea realizar la acción «${action}»?`;
  if (!window.confirm(message)) {
    event.preventDefault();
    event.stopImmediatePropagation();
  }
}, true);
