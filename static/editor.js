(() => {
  const form = document.querySelector("[data-editor]"), text = form.elements.body, preview = form.querySelector(".preview"), tools = form.querySelector(".tools"), views = [...form.querySelectorAll("[data-view]")];
  tools.hidden = false; views[0].parentElement.hidden = false;
  /** Replace the selection as if it were typed, so undo still works. */
  function insert(value, from, to) {
    text.focus(); text.setSelectionRange(text.selectionStart, text.selectionEnd);
    const start = text.selectionStart;
    if (!document.execCommand("insertText", false, value)) { text.setRangeText(value, start, text.selectionEnd, "end"); text.dispatchEvent(new Event("input")); }
    text.setSelectionRange(start + from, start + to);
  }
  function wrap(before, after, sample) {
    const inner = text.value.slice(text.selectionStart, text.selectionEnd) || sample;
    insert(before + inner + after, before.length, before.length + inner.length);
  }
  /** Put a mark in front of every chosen line. */
  function lines(mark) {
    const all = text.value, start = all.lastIndexOf("\n", text.selectionStart - 1) + 1, found = all.indexOf("\n", text.selectionEnd), end = found < 0 ? all.length : found;
    text.setSelectionRange(start, end);
    const value = all.slice(start, end).split("\n").map(line => mark + line).join("\n");
    insert(value, value.length, value.length);
  }
  function block(value, from, to) {
    const before = text.value.slice(0, text.selectionStart), gap = !before || before.endsWith("\n\n") ? "" : before.endsWith("\n") ? "\n" : "\n\n";
    insert(gap + value, gap.length + from, gap.length + to);
  }
  const status = form.querySelector("[data-status]");
  /** Upload files and put each one in the text where the cursor is. */
  async function attach(files) {
    for (const file of files) {
      status.textContent = `Adding ${file.name}…`;
      if (file.size > 4 * 1024 * 1024) { status.textContent = `${file.name} is larger than 4 MB, so it was not added.`; return; }
      const data = new FormData();
      data.append("csrfmiddlewaretoken", form.elements.csrfmiddlewaretoken.value); data.append("page", form.dataset.page || ""); data.append("file", file);
      try {
        const response = await fetch(form.dataset.files + "?format=json", { method: "POST", body: data }), result = await response.json();
        if (!response.ok) { status.textContent = result.error; return; }
        const value = `${result.image ? "!" : ""}[${result.name.replace(/[[\]\\]/g, "\\$&")}](${result.url}) `;
        insert(value, value.length, value.length);
        status.textContent = `${result.name} is added.`;
      } catch { status.textContent = `${file.name} could not be added. Your text is unchanged.`; return; }
    }
  }
  const picker = Object.assign(document.createElement("input"), { type: "file", multiple: true });
  picker.addEventListener("change", () => { attach([...picker.files]); picker.value = ""; });
  text.addEventListener("paste", event => { const files = [...event.clipboardData.files]; if (files.length && !event.clipboardData.getData("text/plain")) { event.preventDefault(); attach(files); } });
  text.addEventListener("dragover", event => { if (event.dataTransfer.types.includes("Files")) event.preventDefault(); });
  text.addEventListener("drop", event => { if (event.dataTransfer.files.length) { event.preventDefault(); attach([...event.dataTransfer.files]); } });
  const actions = {
    attach: () => picker.click(), diagram: () => block("```mermaid\nflowchart LR\n  A[Start] --> B[Finish]\n```\n", 11, 47),
    heading: () => lines("## "), list: () => lines("- "), check: () => lines("- [ ] "),
    bold: () => wrap("**", "**", "bold text"), italic: () => wrap("*", "*", "italic text"),
    link: () => wrap("[", "](https://)", "link text"), page: () => wrap("[[", "]]", "Page title"),
    code: () => { const chosen = text.value.slice(text.selectionStart, text.selectionEnd); chosen && !chosen.includes("\n") ? wrap("`", "`", "") : block("```\n" + (chosen || "code") + "\n```\n", 4, 4 + (chosen || "code").length); },
    table: () => block("| Name | Notes |\n| --- | --- |\n|  |  |\n", 2, 6),
  };
  tools.addEventListener("click", event => actions[event.target.closest("[data-tool]")?.dataset.tool]?.());
  text.addEventListener("keydown", event => {
    if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return;
    const name = { b: "bold", i: "italic" }[event.key.toLowerCase()];
    if (name) { event.preventDefault(); actions[name](); }
  });
  async function show(view) {
    const reading = view === "preview";
    views.forEach(button => button.setAttribute("aria-pressed", button.dataset.view === view));
    text.hidden = reading; preview.hidden = !reading;
    tools.querySelectorAll("button").forEach(button => { button.disabled = reading; });
    if (!reading) return;
    preview.textContent = "Loading…";
    const failed = "The preview isn't answering. Your text is safe under Write.";
    try {
      const response = await fetch(form.dataset.preview, { method: "POST", body: new FormData(form) });
      // The server escapes everything a person typed.
      if (response.ok && !response.redirected) { preview.innerHTML = await response.text() || "Nothing to show yet."; document.dispatchEvent(new Event("diagrams")); } else preview.textContent = failed;
    } catch { preview.textContent = failed; }
  }
  views.forEach(button => button.addEventListener("click", () => show(button.dataset.view)));
  let unsaved = "unsaved" in form.dataset;
  form.addEventListener("input", () => { unsaved = true; });
  form.addEventListener("submit", () => { unsaved = false; });
  window.addEventListener("beforeunload", event => { if (unsaved) event.preventDefault(); });
})();
