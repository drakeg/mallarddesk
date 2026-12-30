(() => {
  const source = document.currentScript.dataset.mermaid;
  let loading, count = 0;
  /** The drawing library is large, so only pages with a diagram fetch it. */
  const load = () => loading ||= new Promise((resolve, reject) => {
    const script = Object.assign(document.createElement("script"), { src: source, onerror: reject, onload: () => {
      // Strict mode shows any HTML in a diagram as text and ignores its click handlers.
      mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: "neutral", suppressErrorRendering: true });
      resolve(mermaid);
    } });
    document.head.append(script);
  });
  async function draw() {
    for (const block of document.querySelectorAll(".diagram:not([data-seen])")) {
      block.dataset.seen = "";
      const text = block.textContent;
      try {
        const { svg } = await (await load()).render("diagram-" + ++count, text);
        const picture = document.createElement("div"), words = document.createElement("details"), label = document.createElement("summary");
        picture.innerHTML = svg; label.textContent = "Diagram as text"; words.append(label, ...block.childNodes);
        block.replaceChildren(picture, words); block.classList.add("drawn");
      } catch {
        const note = document.createElement("p");
        note.className = "failed"; note.textContent = "This diagram can't be drawn. Check its text.";
        block.prepend(note);
      }
    }
  }
  document.addEventListener("diagrams", draw);
  draw();
})();
