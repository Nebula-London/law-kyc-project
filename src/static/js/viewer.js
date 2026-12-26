import { $, $$, el } from "./common.js";
import { openPdf, drawPage } from "./pdf.js";

const root = $("[data-viewer]");
const stage = $(".stage", root);
const buttons = $$("[data-file]", root);
let current = null; // { kind, bitmap | pdf }
let zoom = 0; // 0 fits the width
let rotation = 0;
let drawing = 0;

const say = (text) => stage.replaceChildren(el("p", { text }));

async function load(button) {
  buttons.forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
  $("[data-download]", root).href = `${button.dataset.file}?download=1`;
  say("Loading…");
  zoom = 0; rotation = 0; current = null;
  const ticket = ++drawing;
  try {
    const reply = await fetch(button.dataset.file, { credentials: "same-origin" });
    if (!reply.ok) throw new Error(reply.status === 503 ? await reply.text() : "This file could not be opened.");
    const changed = reply.headers.get("X-File-Unchanged") === "0";
    const buffer = await reply.arrayBuffer();
    const next = button.dataset.type === "application/pdf"
      ? { kind: "pdf", pdf: await openPdf(new Uint8Array(buffer), root.dataset.assets) }
      : { kind: "image", bitmap: await createImageBitmap(new Blob([buffer], { type: button.dataset.type }), { imageOrientation: "from-image" }) };
    if (ticket !== drawing) return;
    current = { ...next, changed };
    await draw();
  } catch (error) {
    if (ticket === drawing) say(error.message || "This file could not be opened.");
  }
}

async function draw() {
  if (!current) return;
  const ticket = ++drawing;
  const room = stage.clientWidth - 32;
  const density = Math.min(window.devicePixelRatio || 1, 2);
  const sheets = [];
  if (current.changed) sheets.push(el("p", { text: "Warning: this file was changed in Dropbox after the client sent it." }));
  const place = (canvas, width) => { canvas.style.width = `${width}px`; canvas.style.height = "auto"; return canvas; };
  if (current.kind === "image") {
    const { bitmap } = current;
    const sideways = rotation % 180 !== 0;
    const [w, h] = sideways ? [bitmap.height, bitmap.width] : [bitmap.width, bitmap.height];
    const canvas = el("canvas", { width: w, height: h });
    const pen = canvas.getContext("2d");
    pen.translate(w / 2, h / 2);
    pen.rotate(rotation * Math.PI / 180);
    pen.drawImage(bitmap, -bitmap.width / 2, -bitmap.height / 2);
    sheets.push(place(canvas, Math.min(room, w) * 1.3 ** zoom));
    stage.replaceChildren(...sheets);
    return;
  }
  stage.replaceChildren(...sheets);
  for (let number = 1; number <= current.pdf.numPages; number += 1) {
    const page = await current.pdf.getPage(number);
    const base = page.getViewport({ scale: 1, rotation: (page.rotate + rotation) % 360 });
    const width = Math.min(room, 1000) * 1.3 ** zoom;
    const canvas = await drawPage(page, Math.min(width * density, 4000) / base.width, rotation);
    if (ticket !== drawing) return; // a newer draw has started
    stage.append(place(canvas, width));
  }
}

buttons.forEach((b) => b.addEventListener("click", () => load(b)));
$$("[data-zoom]", root).forEach((b) => b.addEventListener("click", () => {
  const step = Number(b.dataset.zoom);
  zoom = step ? Math.max(-3, Math.min(6, zoom + step)) : 0;
  draw();
}));
$("[data-rotate]", root).addEventListener("click", () => { rotation = (rotation + 90) % 360; draw(); });
if (buttons.length) load(buttons[0]); else say("This version has no files.");
