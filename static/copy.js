const button = document.querySelector("[data-copy-button]"), field = document.querySelector("[data-copy]");
if (field) field.addEventListener("focus", () => field.select());
if (button && navigator.clipboard) {
  button.hidden = false;
  button.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(field.value); button.textContent = "Copied"; } catch { field.focus(); }
  });
}
