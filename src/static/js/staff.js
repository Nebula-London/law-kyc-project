import { $, $$, startLive } from "./common.js";
startLive();

/* Choosing documents */
const requirements = $("[data-requirements]");
if (requirements) {
  const sync = () => {
    for (const box of $$("[data-doc]", requirements)) {
      for (const part of $$("[data-when-checked]", box.closest(".pick"))) part.hidden = !box.checked;
    }
    const extras = $$('input[name^="keep-"]:checked', requirements).length + $$('input[name="extra-name"]', requirements).filter((i) => i.value.trim()).length;
    $("[data-count]", requirements).textContent = $$("[data-doc]:checked", requirements).length + extras;
  };
  // Opens each guidance box tall enough to read in full.
  for (const details of $$("details.extra", requirements)) {
    details.addEventListener("toggle", () => {
      const box = $("textarea", details);
      if (details.open) box.style.height = `${box.scrollHeight + 4}px`;
    });
  }
  requirements.addEventListener("change", sync);
  requirements.addEventListener("input", sync);
  sync();
  const template = $("template", requirements);
  $("[data-add-extra]", requirements)?.addEventListener("click", () => {
    const row = template.content.cloneNode(true);
    $$(".field", row).forEach((field, i) => {
      const id = `extra-${Date.now()}-${i}`;
      $("label", field).htmlFor = id;
      $("input, select", field).id = id;
    });
    $("[data-extras]", requirements).append(row);
    $$('input[name="extra-name"]', requirements).at(-1).focus();
  });
  const route = $("[data-route]", requirements);
  route?.addEventListener("change", () => {
    const box = $("[data-sections-box]", requirements);
    const wanted = (route.selectedOptions[0].dataset.sections || "").split(" ").filter(Boolean);
    box.hidden = !route.value;
    $$("input", box).forEach((i) => { i.checked = wanted.includes(i.value); });
  });
}

/* Copying the client's link */
document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy-link]");
  if (!button) return;
  const label = button.textContent;
  try {
    const link = await (await fetch(button.dataset.copyLink, { headers: { "X-Requested-With": "fetch" } })).text();
    if (navigator.clipboard) await navigator.clipboard.writeText(link);
    else prompt("Copy this link", link);
    button.textContent = "Link copied";
  } catch { button.textContent = "Could not copy"; }
  setTimeout(() => { button.textContent = label; }, 2500);
});

/* Querying an answer */
const dialog = $("[data-flag-dialog]");
if (dialog) {
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-flag]");
    if (button) {
      $('input[name="key"]', dialog).value = button.dataset.flag;
      $("[data-flag-label]", dialog).textContent = button.dataset.label;
      $("textarea", dialog).value = "";
      dialog.showModal();
    }
    if (event.target.closest("[data-close]")) dialog.close();
  });
}

/* Rejecting needs a reason */
const decision = $("[data-decision]");
if (decision) {
  const reason = $("textarea", decision);
  const error = $("[data-reason-error]", decision);
  $$("[data-reason]", decision).forEach((chip) => chip.addEventListener("click", () => {
    const text = reason.value.trim();
    reason.value = text ? `${text}${/[.!?]$/.test(text) ? "" : "."} ${chip.dataset.reason}` : chip.dataset.reason;
    error.hidden = true;
    reason.focus();
  }));
  decision.addEventListener("submit", (event) => {
    if (event.submitter?.value === "reject" && !reason.value.trim()) {
      event.preventDefault();
      event.stopPropagation();
      error.hidden = false;
      reason.focus();
    }
  });
}
