// Server-rendered toggles without a page reload: a click on a link in [data-live-nav] fetches the target page
// and morphs [data-live] into its new state. Numbers that changed count up or down. Without JS, or when the
// request fails, the links load the page as usual.
(() => {
  const region = document.querySelector("[data-live]");
  if (!region) return;

  const NUMBER = /^[−-]?\d{1,3}(\.\d{3})*(,\d+)?$/; // German format as written by metrics.fmt
  const DURATION = 600; // ms, same as the CSS transitions of markers and bars
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const parse = (text) => Number(text.replace(/\./g, "").replace(",", ".").replace("−", "-"));
  let run = 0; // id of the latest switch; older requests and animations stop

  // Counts a text node from its current number to the one in text, keeping the surrounding whitespace
  const count = (node, from, text) => {
    const target = text.trim();
    const to = parse(target);
    const digits = (target.split(",")[1] || "").length;
    const format = new Intl.NumberFormat("de-DE", { minimumFractionDigits: digits, maximumFractionDigits: digits });
    const [lead, trail] = text.split(target);
    const id = run;
    const start = performance.now();
    const step = (now) => {
      if (id !== run) return;
      const t = Math.min((now - start) / DURATION, 1);
      if (t === 1) return void (node.data = text);
      const eased = 1 - (1 - t) ** 3;
      node.data = lead + format.format(from + (to - from) * eased) + trail;
      requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  };

  // Turns old into next in place; subtrees whose structure differs are replaced
  const morph = (old, next) => {
    if (old.nodeType !== next.nodeType || old.nodeName !== next.nodeName) return old.replaceWith(next);
    if (old.nodeType === Node.TEXT_NODE) {
      if (old.data === next.data) return;
      const [a, b] = [old.data.trim(), next.data.trim()];
      if (NUMBER.test(a) && NUMBER.test(b) && !reduced.matches) count(old, parse(a), next.data);
      else old.data = next.data;
      return;
    }
    if (old.nodeType !== Node.ELEMENT_NODE) return;
    if (old.childNodes.length !== next.childNodes.length) return old.replaceWith(next);
    [...old.attributes].forEach((a) => next.hasAttribute(a.name) || old.removeAttribute(a.name));
    [...next.attributes].forEach((a) => old.getAttribute(a.name) === a.value || old.setAttribute(a.name, a.value));
    const children = [...next.childNodes]; // snapshot: replaceWith moves nodes out of next
    [...old.childNodes].forEach((child, i) => morph(child, children[i]));
  };

  region.addEventListener("click", async (event) => {
    const link = event.target.closest("[data-live-nav] a");
    if (!link || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const id = ++run;
    try {
      const response = await fetch(link.href, { headers: { Accept: "text/html" } });
      const next = new DOMParser().parseFromString(await response.text(), "text/html").querySelector("[data-live]");
      if (!response.ok || response.redirected || !next) throw new Error("no live region");
      if (id !== run) return;
      history.replaceState(null, "", link.href);
      morph(region, next);
    } catch {
      location.href = link.href; // e.g. session expired: let the browser load the page
    }
  });
})();
