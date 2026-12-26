// Closes open [data-menu] dropdowns (details elements) on Escape and on a click outside of them.
(() => {
  const close = (except) =>
    document.querySelectorAll("details[data-menu][open]").forEach((menu) => menu !== except && menu.removeAttribute("open"));
  document.addEventListener("click", (event) => close(event.target.closest("details[data-menu]")));
  document.addEventListener("keydown", (event) => event.key === "Escape" && close());
})();
