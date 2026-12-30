(() => {
  const menus = [...document.querySelectorAll(".bar .drop")];
  const close = except => menus.forEach(menu => { if (menu !== except) menu.open = false; });
  document.addEventListener("click", event => close(event.target.closest(".drop")));
  document.addEventListener("focusin", event => close(event.target.closest(".drop")));
  document.addEventListener("keydown", event => {
    const menu = event.key === "Escape" && menus.find(item => item.open);
    if (menu) { menu.open = false; menu.querySelector("summary").focus(); }
  });
  document.addEventListener("submit", event => { if (event.target.dataset.confirm && !confirm(event.target.dataset.confirm)) event.preventDefault(); });
  // Coming back to a page must not find a menu still open.
  window.addEventListener("pageshow", () => close());
})();
