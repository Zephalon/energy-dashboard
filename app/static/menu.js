// Closes open [data-menu] dropdowns (details elements) on Escape and on a click outside of them.
(() => {
  const close = (except) =>
    document.querySelectorAll("details[data-menu][open]").forEach((menu) => menu !== except && menu.removeAttribute("open"));
  document.addEventListener("click", (event) => close(event.target.closest("details[data-menu]")));
  document.addEventListener("keydown", (event) => event.key === "Escape" && close());
})();

// Forms with [data-busy] show that text on their button while the request runs and cannot be sent twice.
document.addEventListener("submit", ({ target }) => {
  if (!target.dataset.busy) return;
  const button = target.querySelector("button");
  button.textContent = target.dataset.busy;
  button.disabled = true;
});

// [data-copy]: the button copies the text of the field next to it. Without clipboard access (plain http) it stays selected.
document.addEventListener("click", async ({ target }) => {
  const button = target.closest("[data-copy] button");
  if (!button) return;
  const input = button.closest("[data-copy]").querySelector("input");
  input.select();
  try {
    await navigator.clipboard.writeText(input.value);
    button.textContent = "Kopiert";
  } catch {
    button.textContent = "Markiert, bitte kopieren";
  }
});
