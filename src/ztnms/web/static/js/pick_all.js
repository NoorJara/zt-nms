// A header checkbox ([data-pick-all=".row-selector"]) selects / clears the row checkboxes of THIS page
// (the lists are paginated on the server, so the page only holds its own rows), with the partial
// state when only some are ticked. It keeps no selection of its own: the bulk actions read the same
// row checkboxes. Optional: data-pick-count="#id" shows «N seleccionado(s)», data-pick-button="#id"
// is disabled while nothing is ticked. Used by Inventario → Nodos and → POPs.
(() => {
  document.querySelectorAll("[data-pick-all]").forEach((all) => {
    const selector = all.dataset.pickAll;
    const count = all.dataset.pickCount ? document.querySelector(all.dataset.pickCount) : null;
    const button = all.dataset.pickButton ? document.querySelector(all.dataset.pickButton) : null;
    const rows = () => Array.from(document.querySelectorAll(selector));
    const sync = () => {
      const boxes = rows();
      const n = boxes.filter((c) => c.checked).length;
      all.checked = n > 0 && n === boxes.length;
      all.indeterminate = n > 0 && n < boxes.length; // some, not all: the partial state
      if (count) count.textContent = `${n} seleccionado${n === 1 ? "" : "s"}`;
      if (button) button.disabled = n === 0;
    };
    all.addEventListener("change", () => {
      rows().forEach((c) => {
        c.checked = all.checked;
      });
      sync();
    });
    document.addEventListener("change", (e) => {
      if (e.target instanceof Element && e.target.matches(selector)) sync();
    });
    window.addEventListener("pageshow", sync); // the browser may restore ticked boxes
    sync();
  });
})();
