(() => {
  // A saved reply goes in where the cursor is.
  document.querySelectorAll("[data-insert]").forEach(select => {
    const box = select.form.elements.body;
    select.hidden = false;
    select.addEventListener("change", () => {
      const start = box.selectionStart, before = box.value.slice(0, start);
      box.setRangeText((before && !/\s$/.test(before) ? "\n\n" : "") + select.value, start, box.selectionEnd, "end");
      select.value = ""; box.focus();
    });
  });
  // Say so before sending, because a hosted site refuses a message that is too large without an explanation.
  document.querySelectorAll("input[type=file][data-limit]").forEach(input => input.addEventListener("change", () => {
    const files = [...input.files], size = files.reduce((sum, file) => sum + file.size, 0);
    input.setCustomValidity(files.length > 5 ? "Add up to 5 files at a time." : size > Number(input.dataset.limit) ? "These files are larger than 4 MB together." : "");
    input.reportValidity();
  }));
  // Sends and fetches mail after the page is there, so nobody waits for a mail server.
  const mail = document.body.dataset.mail;
  if (mail) fetch(mail, { method: "POST", keepalive: true }).catch(() => {});
})();
