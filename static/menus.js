(() => {
  const menus = [...document.querySelectorAll(".bar .drop")];
  const close = except => menus.forEach(menu => { if (menu !== except) menu.open = false; });
  document.addEventListener("click", event => close(event.target.closest(".drop")));
  document.addEventListener("focusin", event => close(event.target.closest(".drop")));
  document.addEventListener("keydown", event => {
    const menu = event.key === "Escape" && menus.find(item => item.open);
    if (menu) { menu.open = false; menu.querySelector("summary").focus(); }
  });
  document.addEventListener("submit", event => { const question = event.submitter?.dataset.confirm || event.target.dataset.confirm; if (question && !confirm(question)) event.preventDefault(); });
  // A changed field saves itself. Dates and numbers wait until you leave them.
  document.querySelectorAll("[data-submit]").forEach(field => {
    field.form.classList.add("auto");
    const first = field.value;
    if (field.tagName === "SELECT") field.addEventListener("change", () => field.form.submit());
    else field.addEventListener("blur", () => { if (field.value !== first && field.form.reportValidity()) field.form.submit(); });
  });
  document.querySelectorAll(".copy input[readonly]").forEach(input => {
    if (input.nextElementSibling || !navigator.clipboard) return;
    const button = Object.assign(document.createElement("button"), { type: "button", className: "secondary", textContent: "Copy" });
    button.addEventListener("click", async () => { await navigator.clipboard.writeText(input.value); button.textContent = "Copied"; });
    input.after(button);
  });
  // Coming back to a page must not find a menu still open.
  window.addEventListener("pageshow", () => close());
})();
