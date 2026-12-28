import { $, $$, csrf, el } from "./common.js";
import { prepare } from "./compress.js";

const root = $("[data-uploader]");
if (root) start();

function start() {
  const limit = Number(root.dataset.maxBytes);
  const most = Number(root.dataset.maxFiles);
  const tray = $("[data-tray]", root);
  const sender = $("[data-send]", root);
  let busy = 0;
  let queue = Promise.resolve();

  // The capture button only helps where there is a camera to open.
  if (!matchMedia("(pointer: coarse)").matches) {
    $("[data-camera]", root).hidden = true;
    $("[data-pickers]", root).classList.add("one");
  }

  const ready = () => $$("li[data-id]", tray).length;
  const refresh = () => {
    const button = $("button.big", sender);
    button.disabled = busy > 0;
    button.textContent = busy > 0 ? "Uploading…" : "Save";
  };
  refresh();

  $$("input[type=file]", root).forEach((input) => input.addEventListener("change", () => {
    add([...input.files]);
    input.value = ""; // lets the same file be chosen again
  }));
  const drop = $("[data-files]", root);
  ["dragover", "dragenter"].forEach((name) => drop.addEventListener(name, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((name) => drop.addEventListener(name, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => add([...e.dataTransfer.files]));

  function add(files) {
    for (const file of files) {
      if (ready() + busy >= most) { row(file.name, `You can send up to ${most} files at a time.`); continue; }
      busy += 1;
      const item = row(file.name);
      // One at a time: phones run out of memory decoding several large photos at once.
      queue = queue.then(() => send(file, item)).finally(() => { busy -= 1; refresh(); });
    }
    refresh();
  }

  function row(name, failure = "") {
    const item = el("li", {}, el("span", { class: "thumb", text: "…" }), el("span", { class: "name", text: name }), el("span"));
    tray.append(item);
    if (failure) fail(item, name, failure);
    return item;
  }

  function fail(item, name, message, retry) {
    $(".fail", item)?.remove();
    $("progress", item)?.remove();
    $(".thumb", item).textContent = "!";
    $(".name", item).textContent = name;
    item.lastElementChild.replaceWith(el("button", { type: "button", class: "link red", text: "Clear", onclick: () => item.remove() }));
    const note = el("span", { class: "fail", role: "alert" }, message, " ");
    if (retry) note.append(el("button", { type: "button", class: "link", text: "Try again", onclick: retry }));
    item.append(note);
  }

  async function send(file, item) {
    const label = $(".name", item);
    let prepared;
    try {
      label.replaceChildren(file.name, el("br"), el("span", { class: "muted small", text: file.size >= limit ? "Making it smaller…" : "Checking…" }));
      prepared = await prepare(file, limit, root.dataset.assets);
    } catch (error) {
      fail(item, file.name, error.message);
      return;
    }
    await transfer(prepared[0], item, label);
    for (const part of prepared.slice(1)) {
      const next = row(part.name);
      await transfer(part, next, $(".name", next));
    }
  }

  async function transfer(prepared, item, label) {
    $(".fail", item)?.remove();
    const bar = el("progress", { max: 100, value: 0, "aria-label": "Upload progress" });
    label.replaceChildren(prepared.name, el("br"), bar);
    try {
      const { file } = await upload(prepared, (percent) => { bar.value = percent; });
      item.dataset.id = file.id;
      item.dataset.remove = file.remove;
      $(".thumb", item).replaceWith(file.type.startsWith("image/") ? el("img", { class: "thumb", src: file.url, alt: "" }) : el("span", { class: "thumb", text: "PDF" }));
      const size = file.size >= 1e6 ? `${(file.size / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(file.size / 1e3))} KB`;
      label.replaceChildren(prepared.name, el("br"), el("span", { class: "muted small", text: `${size}${file.pages > 1 ? `, ${file.pages} pages` : ""}${prepared.shrunk ? ", made smaller" : ""}` }));
      item.lastElementChild.replaceWith(el("button", { type: "button", class: "link red", "data-delete": true, text: "Remove" }));
      if (prepared.warning) item.append(el("span", { class: "warn", text: prepared.warning }));
    } catch (error) {
      const again = error.retry && (() => { busy += 1; refresh(); transfer(prepared, item, label).finally(() => { busy -= 1; refresh(); }); });
      fail(item, prepared.name, error.message, again);
    }
    refresh();
  }

  function upload({ blob, name }, progress) {
    return new Promise((resolve, reject) => {
      const request = new XMLHttpRequest(); // fetch cannot report upload progress
      const problem = (message, retry = false) => reject(Object.assign(new Error(message), { retry }));
      request.open("POST", root.dataset.upload);
      request.setRequestHeader("X-CSRFToken", csrf());
      request.setRequestHeader("X-Requested-With", "fetch");
      request.timeout = 180_000;
      request.upload.onprogress = (e) => { if (e.lengthComputable) progress(Math.round(e.loaded / e.total * 100)); };
      request.onerror = () => problem("The connection dropped.", true);
      request.ontimeout = () => problem("This is taking too long.", true);
      request.onload = () => {
        if (request.status === 401) { problem("You have been signed out. Sign in again to carry on. Files you have already added are safe."); return; }
        let data = {};
        try { data = JSON.parse(request.responseText); } catch { /* not JSON */ }
        if (request.status === 201) resolve(data);
        else if (request.status === 413) problem(data.error || "That file is over 5 MB. Please split it into parts.");
        else problem(data.error || "Something went wrong.", request.status >= 500);
      };
      const body = new FormData();
      body.append("file", blob, name);
      request.send(body);
    });
  }

  tray.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-delete]");
    if (!button) return;
    const item = button.closest("li");
    button.disabled = true;
    try {
      const reply = await fetch(item.dataset.remove, { method: "POST", headers: { "X-CSRFToken": csrf(), "X-Requested-With": "fetch" } });
      if (!reply.ok && reply.status !== 404) throw new Error();
      item.remove();
    } catch { button.disabled = false; }
    refresh();
  });
  window.addEventListener("beforeunload", (event) => { if (busy) event.preventDefault(); });
}
