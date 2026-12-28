// Day range form: keeps "from" <= "to" by moving the other end along. Values are YYYY-MM-DD, so string comparison is
// chronological. Invalid values, e.g. a year that is still being typed, are left alone. The server also swaps as fallback.
(() => {
  const form = document.querySelector("[data-range-form]");
  if (!form) return;
  const { from, to } = form.elements;

  form.addEventListener("change", ({ target }) => {
    if (!target.value || !target.validity.valid || from.value <= to.value) return;
    (target === from ? to : from).value = target.value;
  });
})();
