export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

export const csrf = () => $('meta[name="csrf-token"]').content;

export class SignedOut extends Error {}

export async function post(url, body, { json = false, keepalive = false } = {}) {
  const headers = { "X-CSRFToken": csrf(), "X-Requested-With": "fetch" };
  if (json) headers["Content-Type"] = "application/json";
  const reply = await fetch(url, { method: "POST", headers, body: json ? JSON.stringify(body) : body, keepalive, credentials: "same-origin" });
  if (reply.status === 401) throw new SignedOut("You have been signed out. Sign in again to carry on.");
  let data = {};
  try { data = await reply.json(); } catch { /* an error page, not JSON */ }
  if (!reply.ok) throw new Error(data.error || "Something went wrong. Please try again.");
  return data;
}

export function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value === false || value === null || value === undefined) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (name === "text") node.textContent = value;
    else if (value === true) node.setAttribute(name, "");
    else node.setAttribute(name, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

/* Refreshes the part of the page marked data-live, unless someone is using it. */
export function startLive() {
  const region = $("#live[data-live]");
  if (!region) return;
  const seconds = Number(region.dataset.live);
  const refresh = async () => {
    if (document.hidden || region.contains(document.activeElement) && /INPUT|SELECT|TEXTAREA|BUTTON/.test(document.activeElement.tagName)) return;
    try {
      const reply = await fetch(location.href, { headers: { "X-Live": "1", "X-Requested-With": "fetch" }, credentials: "same-origin" });
      if (reply.status === 401 || reply.redirected) { clearInterval(timer); return; }
      if (!reply.ok) return;
      const fresh = new DOMParser().parseFromString(await reply.text(), "text/html").getElementById("live");
      if (!fresh) return;
      // Forms carry a new masked token each time, so compare the text people see.
      if (fresh.textContent !== region.textContent) region.replaceChildren(...fresh.childNodes);
    } catch { /* offline: try again next time */ }
  };
  const timer = setInterval(refresh, seconds * 1000);
}

document.addEventListener("submit", (event) => {
  const form = event.target;
  if (form.dataset.confirm && !confirm(form.dataset.confirm)) { event.preventDefault(); return; }
  if (event.defaultPrevented || form.method !== "post") return;
  // Stops a double click sending the form twice. The button value is already captured.
  setTimeout(() => $$("button", form).forEach((b) => { b.disabled = true; }), 0);
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) $$("form button:disabled").forEach((b) => { b.disabled = false; });
});
