(() => {
  const box = document.getElementById("palette");
  if (!box?.showModal) return;
  const input = box.querySelector("input"), list = box.querySelector("[role=listbox]"), empty = box.querySelector(".palette-empty");
  const mac = /Mac|iPhone|iPad/.test(navigator.platform);
  document.querySelectorAll("[data-palette-key]").forEach(key => { key.textContent = mac ? "⌘K" : "Ctrl K"; key.hidden = false; });
  let chosen = 0, asked = 0, timer;
  const options = () => [...list.children];
  function choose(index) {
    const all = options();
    if (!all.length) { input.removeAttribute("aria-activedescendant"); return; }
    chosen = (index + all.length) % all.length;
    all.forEach((option, i) => option.setAttribute("aria-selected", i === chosen));
    input.setAttribute("aria-activedescendant", all[chosen].id);
    all[chosen].scrollIntoView({ block: "nearest" });
  }
  async function load() {
    const turn = ++asked, query = input.value.trim();
    let items = null;
    try {
      const response = await fetch(`${box.dataset.url}?format=json&q=${encodeURIComponent(query)}`, { headers: { Accept: "application/json" } });
      if (response.ok && !response.redirected) items = (await response.json()).items;
    } catch { /* Said below. */ }
    // A slower, older answer must not replace a newer one.
    if (turn !== asked) return;
    list.replaceChildren(...(items ?? []).map((item, i) => {
      const option = document.createElement("a"), text = document.createElement("span"), title = document.createElement("strong"), kind = document.createElement("span");
      option.href = item.url; option.id = `palette-${i}`; option.className = "row"; option.tabIndex = -1; option.setAttribute("role", "option");
      text.className = "grow"; title.textContent = item.title; text.append(title);
      if (item.detail) { const detail = document.createElement("small"); detail.textContent = item.detail; text.append(detail); }
      kind.className = "side"; kind.textContent = item.kind;
      option.append(text, kind); option.addEventListener("mousemove", () => { if (chosen !== i) choose(i); });
      return option;
    }));
    empty.textContent = items === null ? "Search isn't answering. Reload the page and try again." : items.length ? "" : query ? "Nothing found." : "No projects yet.";
    choose(0);
  }
  function open() { if (box.open) return; input.value = ""; list.replaceChildren(); empty.textContent = ""; box.showModal(); input.focus(); load(); }
  document.addEventListener("keydown", event => {
    if ((mac ? event.metaKey : event.ctrlKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "k") { event.preventDefault(); box.open ? box.close() : open(); }
  });
  document.querySelectorAll("[data-palette-open]").forEach(link => link.addEventListener("click", event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button) return;
    event.preventDefault(); open();
  }));
  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(load, 150); });
  input.addEventListener("keydown", event => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); choose(chosen + (event.key === "ArrowDown" ? 1 : -1)); }
    else if (event.key === "Enter" && !event.isComposing) { event.preventDefault(); options()[chosen]?.click(); }
  });
  box.addEventListener("click", event => { if (event.target === box) box.close(); });
})();
