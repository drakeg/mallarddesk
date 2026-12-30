(() => {
  let dragged;
  const lists = [...document.querySelectorAll("[data-sprint]")];
  const clear = () => document.querySelectorAll(".drop-here").forEach(item => item.classList.remove("drop-here"));
  /** The same form as the Move menu, plus the item to go in front of. */
  function place(item, list, before) {
    const form = item.querySelector("form"), input = Object.assign(document.createElement("input"), { type: "hidden", name: "before", value: before?.dataset.item ?? "" });
    form.elements.sprint.value = list.dataset.sprint; form.append(input); form.submit();
  }
  document.querySelectorAll("[data-item][draggable]").forEach(item => {
    item.addEventListener("dragstart", event => { dragged = item; event.dataTransfer.setData("text/plain", item.dataset.item); });
    item.addEventListener("dragend", () => { dragged = null; clear(); });
  });
  lists.forEach(list => {
    list.addEventListener("dragover", event => {
      if (!dragged) return;
      event.preventDefault(); clear();
      (event.target.closest("[data-item]") ?? list).classList.add("drop-here");
    });
    list.addEventListener("drop", event => {
      if (!dragged) return;
      event.preventDefault();
      const target = event.target.closest("[data-item]");
      if (target !== dragged) place(dragged, list, target);
    });
  });
})();
