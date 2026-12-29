let dragged;
const cards = column => [...column.querySelectorAll("[data-task]")];
/** Send a card to a column, in front of another card or at the end. */
function place(card, column, before) {
  const form = card.querySelector("form");
  if (!form) return;
  form.elements.status.value = column.dataset.status;
  const input = document.createElement("input"); input.type = "hidden"; input.name = "before"; input.value = before?.dataset.task ?? ""; form.append(input);
  form.submit();
}
document.querySelectorAll("[data-task][draggable]").forEach(card => card.addEventListener("dragstart", e => { dragged = card; e.dataTransfer.setData("text/plain", card.dataset.task); }));
const columns = [...document.querySelectorAll("[data-status]")];
columns.forEach(column => {
  column.addEventListener("dragover", e => { if (dragged) e.preventDefault(); });
  column.addEventListener("drop", e => {
    e.preventDefault(); if (!dragged) return;
    const target = e.target.closest("[data-task]");
    // Dropped on itself: nothing to do.
    if (target !== dragged) place(dragged, column, target);
  });
});
// Alt and an arrow key moves the card whose title has focus. The page reloads, so focus is put back after.
const FOCUS = "board-focus";
document.querySelectorAll("[data-task][draggable] h3 a").forEach(link => link.addEventListener("keydown", e => {
  if (!e.altKey || e.ctrlKey || e.metaKey || !e.key.startsWith("Arrow")) return;
  e.preventDefault();
  const card = link.closest("[data-task]"), column = card.closest("[data-status]"), list = cards(column), at = list.indexOf(card), next = columns[columns.indexOf(column) + (e.key === "ArrowRight" ? 1 : -1)];
  const go = (where, before) => { try { sessionStorage.setItem(FOCUS, card.dataset.task); } catch { /* Only a convenience. */ } place(card, where, before); };
  if (e.key === "ArrowUp" && at > 0) go(column, list[at - 1]);
  else if (e.key === "ArrowDown" && at < list.length - 1) go(column, list[at + 2]);
  else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && next) go(next, cards(next)[at]);
}));
try {
  const id = sessionStorage.getItem(FOCUS); sessionStorage.removeItem(FOCUS);
  if (id) document.querySelector(`[data-task="${CSS.escape(id)}"] h3 a`)?.focus();
} catch { /* Only a convenience. */ }
document.documentElement.classList.add("js");
document.querySelectorAll(".card-foot select, .filters select").forEach(select => select.addEventListener("change", () => select.form.submit()));
