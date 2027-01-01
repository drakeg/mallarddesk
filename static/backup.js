// A workspace travels in pieces, because a hosted site can't send or take all of it in one go.
(() => {
  const say = (box, text, bad) => { box.textContent = text; box.classList.toggle("late", !!bad); };
  const size = bytes => bytes < 1e6 ? `${Math.max(1, Math.round(bytes / 1e3))} KB` : `${(bytes / 1e6).toFixed(1)} MB`;
  // A short break in the connection shouldn't end a long job. Every piece can be asked for or sent twice.
  const retry = async (url, options) => {
    for (let n = 0; ; n++) {
      try {
        const answer = await fetch(url, options);
        if (answer.status < 500 || n === 3) return answer;
      } catch (problem) { if (n === 3) throw new Error("The connection was lost. Try again."); }
      await new Promise(done => setTimeout(done, 1000 * 2 ** n));
    }
  };
  const leaving = event => event.preventDefault();
  const busy = on => window[on ? "addEventListener" : "removeEventListener"]("beforeunload", leaving);

  const make = document.querySelector("[data-backup]");
  if (make) make.addEventListener("click", async () => {
    const status = document.getElementById("backup-status");
    if (!window.CompressionStream) return say(status, "This browser is too old for backups. Update it, or use another one.", true);
    make.disabled = true; busy(true);
    try {
      const packer = new CompressionStream("gzip"), writer = packer.writable.getWriter();
      const file = new Response(packer.readable).blob();
      file.catch(() => {});
      let from = "", total = 0;
      say(status, "Collecting…");
      do {
        const answer = await retry(`${make.dataset.backup}?from=${from}`, { redirect: "error" });
        if (!answer.ok) throw new Error("The backup couldn't be made. Reload the page and try again.");
        const bytes = new Uint8Array(await answer.arrayBuffer());
        await writer.write(bytes);
        total += bytes.length;
        from = answer.headers.get("X-Next");
        if (from === null) throw new Error("The backup couldn't be made. Reload the page and try again.");
        say(status, `Collecting… ${size(total)} so far`);
      } while (from);
      await writer.close();
      const blob = await file, link = document.createElement("a");
      link.href = URL.createObjectURL(blob); link.download = make.dataset.name; link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 60000);
      say(status, `Done. The file is ${size(blob.size)}. Keep it somewhere safe.`);
    } catch (problem) { say(status, problem.message, true); }
    make.disabled = false; busy(false);
  });

  const form = document.querySelector("[data-restore]");
  if (form) form.addEventListener("submit", async event => {
    event.preventDefault();
    const status = document.getElementById("restore-status"), button = form.querySelector("button"), chosen = form.elements.file.files[0];
    if (!window.DecompressionStream) return say(status, "This browser is too old to restore a backup. Update it, or use another one.", true);
    const send = async fields => {
      const body = new FormData();
      body.append("csrfmiddlewaretoken", form.elements.csrfmiddlewaretoken.value);
      for (const [name, value] of Object.entries(fields)) body.append(name, value);
      const answer = await retry(form.action, { method: "POST", body, redirect: "error" }), json = await answer.json().catch(() => ({ error: "The site didn't accept a part of the backup. Try again." }));
      if (!answer.ok) throw new Error(json.error || "Something went wrong. Try again.");
      return json;
    };
    button.disabled = true; busy(true);
    let job = 0, number = 0, read = 0;
    try {
      const counted = new TransformStream({ transform(chunk, out) { read += chunk.length; out.enqueue(chunk); } });
      const text = chosen.stream().pipeThrough(counted).pipeThrough(new DecompressionStream("gzip")).pipeThrough(new TextDecoderStream()).getReader();
      let rest = "", lines = [], length = 0;
      const flush = async () => {
        if (!lines.length) return;
        const answer = await send({ part: new Blob(lines), number, ...(job ? { job } : {}) });
        job = answer.job; number = answer.pieces; lines = []; length = 0;
        say(status, `Restoring… ${Math.min(99, Math.round(read / chosen.size * 100))}%`);
      };
      say(status, "Restoring…");
      for (;;) {
        let step;
        try { step = await text.read(); } catch { throw new Error("That file isn't a complete MallardDesk backup."); }
        if (step.done) break;
        const parts = (rest + step.value).split("\n");
        rest = parts.pop();
        for (const line of parts) {
          // The header goes alone. Sent twice after a lost answer, it must not take the rest along.
          if (!job && !lines.length) { lines = [line + "\n"]; await flush(); continue; }
          if (length + line.length > 2500000) await flush();
          lines.push(line + "\n"); length += line.length;
        }
      }
      await flush();
      if (!job) throw new Error("That file isn't a MallardDesk backup.");
      say(status, "Putting links right…");
      let end;
      do end = await send({ job, finish: 1 }); while (!end.done);
      busy(false);
      say(status, `“${end.name}” is restored. `);
      const link = document.createElement("a");
      link.href = end.url; link.textContent = "Open it"; status.append(link);
      if (end.missing.length) status.append(`. These people weren't added, because no account here has the same user name and email: ${end.missing.join(", ")}.`);
      form.reset();
    } catch (problem) {
      if (job) send({ job, stop: 1 }).catch(() => {});
      say(status, problem.message, true);
    }
    button.disabled = false; busy(false);
  });
})();
