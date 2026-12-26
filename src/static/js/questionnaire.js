import { $, $$, el, post, SignedOut } from "./common.js";

const form = $("[data-form]");
const data = JSON.parse($("#form-data").textContent);
const state = $("[data-state]");
const values = { ...data.others };
const questions = new Map();
for (const group of data.groups) for (const q of group.questions) { questions.set(q.key, q); values[q.key] = q.value ?? (q.type === "rows" || q.type === "multi" ? [] : ""); }

/* --- Auto-save: one request at a time, newest value wins, retries when offline --- */
const pending = new Map();
let saving = false, timer = null, wait = 0, stopped = data.readOnly;

function changed(key, soon = false) {
  if (stopped) return;
  pending.set(key, values[key]);
  say("Saving…");
  clearTimeout(timer);
  timer = setTimeout(save, soon ? 0 : 700);
}

function say(text, bad = false) { state.textContent = text; state.classList.toggle("bad", bad); }

async function save() {
  if (saving || !pending.size || stopped) return;
  saving = true;
  const batch = new Map(pending);
  pending.clear();
  try {
    const reply = await post(data.saveUrl, { section: data.section, answers: Object.fromEntries(batch) }, { json: true });
    wait = 0;
    showErrors(reply, batch);
    showInsights(reply.insights);
    if (!pending.size) say(`Saved ${reply.savedAt}`);
  } catch (error) {
    for (const [key, value] of batch) if (!pending.has(key)) pending.set(key, value);
    if (error instanceof SignedOut) { stopped = true; state.replaceChildren(error.message, " ", el("a", { href: location.href, text: "Sign in" })); state.classList.add("bad"); }
    else if (error instanceof TypeError) { wait = Math.min(wait ? wait * 2 : 3, 60); say("You are offline. We will save when you reconnect.", true); timer = setTimeout(save, wait * 1000); }
    else { wait = Math.min(wait ? wait * 2 : 5, 60); say(`Not saved: ${error.message}`, true); timer = setTimeout(save, wait * 1000); }
  } finally {
    saving = false;
    if (pending.size && !wait) save();
  }
}
window.addEventListener("online", () => { wait = 0; save(); });
window.addEventListener("beforeunload", (event) => { if ((pending.size || saving) && !stopped) event.preventDefault(); });
// Switching app on a phone may end the page, so send what is left with keepalive.
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "hidden" || !pending.size || stopped) return;
  const batch = Object.fromEntries(pending);
  post(data.saveUrl, { section: data.section, answers: batch }, { json: true, keepalive: true })
    .then(() => { for (const key of Object.keys(batch)) if (pending.get(key) === batch[key]) pending.delete(key); }).catch(() => {});
});
$$("[data-leave]").forEach((link) => link.addEventListener("click", async (event) => {
  if (!pending.size && !saving) return;
  event.preventDefault();
  clearTimeout(timer);
  for (let i = 0; i < 40 && (pending.size || saving) && !wait && !stopped; i += 1) { save(); await new Promise((r) => { setTimeout(r, 100); }); }
  location.href = link.href;
}));

/* --- Follow-up questions --- */
function shown(q, depth = 0) {
  if (!q.showIf.length || depth > 8) return true;
  const [parent, ...allowed] = q.showIf;
  const above = questions.get(parent);
  if (above && !shown(above, depth + 1)) return false;
  return allowed.includes(values[parent]);
}
function showVisible() { for (const [key, q] of questions) $(`#q-${key}`).hidden = !shown(q); }

/* --- Controls --- */
const listId = "countries";
form.append(el("datalist", { id: listId }, ...data.countries.map((c) => el("option", { value: c }))));

function control(q, value, id, onChange, disabled) {
  const base = { id, disabled };
  const typed = (node) => {
    node.addEventListener("input", () => onChange(node.value, false));
    node.addEventListener("change", () => onChange(node.value, true));
    return node;
  };
  const text = (attributes) => { const node = el("input", { type: "text", autocomplete: "off", ...base, ...attributes }); node.value = value ?? ""; return typed(node); };
  switch (q.type) {
    case "yesno":
      return el("div", { class: "yesno", role: "radiogroup", "aria-labelledby": `${id}-label` }, ...[["yes", "Yes"], ["no", "No"]].map(([v, name]) => {
        const radio = el("input", { type: "radio", name: id, value: v, disabled, onchange: () => onChange(v, true) });
        radio.checked = value === v;
        return el("label", {}, radio, name);
      }));
    case "multi":
      return el("div", { class: "options", role: "group", "aria-labelledby": `${id}-label` }, ...q.options.map((option) => {
        const box = el("input", { type: "checkbox", value: option, disabled });
        box.checked = (value || []).includes(option);
        box.addEventListener("change", (e) => onChange($$("input:checked", e.target.closest(".options")).map((i) => i.value), true));
        return el("label", {}, box, option);
      }));
    case "select": {
      const node = el("select", base, el("option", { value: "", text: "Choose" }), ...q.options.map((o) => el("option", { value: o, text: o })));
      node.value = value || "";
      node.addEventListener("change", () => onChange(node.value, true));
      return node;
    }
    case "country": {
      const node = text({ list: listId, placeholder: "Start typing" });
      node.addEventListener("change", () => {
        const match = data.countries.find((c) => c.toLowerCase() === node.value.trim().toLowerCase());
        if (match) { node.value = match; onChange(match, true); }
        else if (node.value) mark(node.closest("[data-control]"), "Choose a country from the list.");
      });
      return node;
    }
    case "textarea": { const node = el("textarea", { rows: 4, ...base }); node.value = value || ""; return typed(node); }
    case "date": {
      const node = el("input", { type: "date", ...base, max: q.when === "past" ? new Date().toLocaleDateString("en-CA") : "2100-12-31", min: "1900-01-01" });
      node.value = value || "";
      node.addEventListener("change", () => onChange(node.value, true));
      node.addEventListener("blur", () => onChange(node.value, true));
      return node;
    }
    case "money": return el("div", { class: "money" }, text({ inputmode: "decimal" }));
    case "number": return text({ inputmode: "numeric", maxlength: 3 });
    case "soc": return text({ inputmode: "numeric", maxlength: 4 });
    case "email": return text({ type: "email", autocomplete: "email", inputmode: "email" });
    case "phone": return text({ type: "tel", autocomplete: "tel" });
    default: return text({});
  }
}

function mark(box, message) {
  if (!box) return;
  $(":scope > .error", box)?.remove();
  box.classList.toggle("has-error", Boolean(message));
  if (message) box.append(el("p", { class: "error", text: message }));
}

function field(q, value, id, onChange, disabled, className) {
  const grouped = q.type === "yesno" || q.type === "multi";
  return el("div", { class: className, "data-control": q.key },
    el(grouped ? "div" : "label", { id: `${id}-label`, class: "label", for: grouped ? null : id }, q.label, !q.required && el("span", { class: "optional", text: " (optional)" })),
    q.help && el("span", { class: "help", text: q.help }),
    control(q, value, id, onChange, disabled));
}

/* --- Repeating entries --- */
function rows(q, box) {
  const list = el("div");
  const locked = !q.editable;
  const draw = (focusLast = false) => {
    list.replaceChildren(...values[q.key].map((row, index) => {
      const grid = el("div", { class: "grid" }, ...q.columns.map((c) => field(c, row[c.key], `${q.key}-${index}-${c.key}`, (value, soon) => {
        if (JSON.stringify(row[c.key] ?? "") === JSON.stringify(value)) return;
        row[c.key] = value;
        changed(q.key, soon);
      }, locked, `field${c.wide ? " full" : ""}`)));
      return el("div", { class: "item", "data-row": index },
        el("header", {}, el("strong", { text: `${q.rowName[0].toUpperCase()}${q.rowName.slice(1)} ${index + 1}` }), el("span", { class: "muted", "data-days": true }),
          !locked && el("button", { type: "button", class: "link red", text: "Remove", "aria-label": `Remove ${q.rowName} ${index + 1}`, onclick: () => { values[q.key].splice(index, 1); draw(); changed(q.key, true); } })), grid);
    }));
    if (focusLast) $("input, select", list.lastElementChild)?.focus();
  };
  draw();
  box.append(list, el("div", { "data-insight": q.key }));
  if (!locked) box.append(el("button", { type: "button", class: "btn quiet", text: `Add ${/^[aeiou]/.test(q.rowName) ? "an" : "a"} ${q.rowName}`, onclick: () => { values[q.key].push({}); draw(true); } }));
}

/* --- Feedback from the server --- */
function showErrors(reply, batch) {
  for (const [key, message] of Object.entries(reply.errors)) {
    const q = questions.get(key), box = $(`#q-${key}`);
    if (!q || !box) continue;
    if (q.type !== "rows") { if (JSON.stringify(batch.get(key)) === JSON.stringify(values[key])) mark(box, message); continue; }
    showRowErrors(q, reply.rowErrors[key] || {});
  }
}
function showRowErrors(q, errors) {
  for (const item of $$(`#q-${q.key} [data-row]`)) {
    const found = errors[item.dataset.row] || {};
    for (const cell of $$("[data-control]", item)) {
      const name = cell.dataset.control, filled = values[q.key][item.dataset.row]?.[name];
      // Do not nag about boxes the client has not reached yet.
      mark(cell, filled ? found[name] || "" : "");
    }
  }
}
function showInsights(insights = {}) {
  const gapBox = $('[data-insight="addresses"]');
  if (gapBox && insights.gaps) {
    gapBox.replaceChildren(insights.gaps.length
      ? el("div", { class: "note warning" }, el("div", {}, el("p", { class: "strong", text: "We still need to know where you lived:" }), el("ul", {}, ...insights.gaps.map((g) => el("li", { text: `${g.from} to ${g.to} (${g.days} day${g.days === 1 ? "" : "s"})` })))))
      : el("div", { class: "note success" }, el("div", { text: "No gaps. Your address history is complete." })), el("br"));
  }
  (insights.tripDays || []).forEach((days, i) => {
    const target = $(`#q-trips [data-row="${i}"] [data-days]`);
    if (target) target.textContent = days === null ? "" : `${days} full day${days === 1 ? "" : "s"} away`;
  });
}

/* --- Build the page --- */
for (const group of data.groups) {
  const section = el("section", {}, data.groups.length > 1 && el("h2", { text: group.title }), data.groups.length > 1 && el("br"));
  for (const q of group.questions) {
    let box;
    if (q.type === "rows") {
      box = el("div", { class: "q rows" }, el("div", { class: "label strong", text: q.label }), q.help && el("p", { class: "muted", text: q.help }));
      rows(q, box);
    } else {
      box = field(q, values[q.key], `f-${q.key}`, (value, soon) => {
        if (JSON.stringify(values[q.key]) === JSON.stringify(value)) return;
        values[q.key] = value;
        mark(box, "");
        showVisible();
        changed(q.key, soon);
      }, !q.editable, "q field");
    }
    box.id = `q-${q.key}`;
    if (q.flag) { box.classList.add("flagged"); box.prepend(el("div", { class: "note warning" }, el("div", {}, el("strong", { text: "Your solicitor asks: " }), q.flag)), el("br")); }
    if (q.error && q.type !== "rows") mark(box, q.error);
    section.append(box);
    if (q.type === "rows") setTimeout(() => showRowErrors(q, q.rowErrors), 0);
  }
  form.append(section);
}
showVisible();
showInsights(data.insights);
if (location.hash.startsWith("#q-")) { const target = $(CSS.escape ? `#${CSS.escape(location.hash.slice(1))}` : location.hash); target?.scrollIntoView({ block: "center" }); $("input, select, textarea", target || form)?.focus({ preventScroll: true }); }
