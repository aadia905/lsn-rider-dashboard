// Small progressive enhancements. Every page works without this file.
(() => {
  "use strict";

  // After a failed submit, move focus to the error summary (or the first bad field) so it is on screen and read out.
  // Run after load: the browser's own jump to the #fragment would otherwise take the focus back.
  addEventListener("load", () => setTimeout(() => (document.querySelector("[data-error-summary]") || document.querySelector('[aria-invalid="true"]'))?.focus(), 0));

  // The add-a-rule form shows only the fields of the chosen kind of rule.
  const form = document.querySelector("[data-kind-form]");
  if (form) {
    const groups = form.querySelectorAll("[data-kinds]");
    const show = () => {
      const kind = form.querySelector('input[name="kind"]:checked')?.value;
      groups.forEach((g) => { g.hidden = !kind || !g.dataset.kinds.split(" ").includes(kind); });
      const pick = form.querySelector("[data-pick-kind]");
      if (pick) pick.hidden = !!kind;
    };
    form.addEventListener("change", (e) => { if (e.target.name === "kind") show(); });
    show();
  }
})();
