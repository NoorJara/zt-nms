// A header checkbox ([data-pick-all="<row selector>"]) selects / clears the row checkboxes of THIS
// page (the lists are paginated on the server, so the page only holds its own rows), with the
// partial state when only some are ticked. It keeps no selection of its own: the bulk actions read
// the same row checkboxes. Optional: data-pick-count="#id" shows «N seleccionado(s)» and
// data-pick-button="#id" is disabled while nothing is ticked. Used by Inventario → Nodos and Sitios
// and by «Ver brechas». Handlers are delegated and re-synced after an HTMX swap, so a header that
// arrives in a refreshed fragment works too.
(() => {
  const headers = () => Array.from(document.querySelectorAll("[data-pick-all]"));
  const rows = (all) => Array.from(document.querySelectorAll(all.dataset.pickAll));
  const sync = (all) => {
    const boxes = rows(all);
    const n = boxes.filter((c) => c.checked).length;
    all.checked = n > 0 && n === boxes.length;
    all.indeterminate = n > 0 && n < boxes.length; // some, not all: the partial state
    const count = all.dataset.pickCount ? document.querySelector(all.dataset.pickCount) : null;
    const button = all.dataset.pickButton ? document.querySelector(all.dataset.pickButton) : null;
    if (count) count.textContent = `${n} ${n === 1 ? ztT("seleccionado") : ztT("seleccionados")}`;
    if (button) button.disabled = n === 0;
  };
  const syncAll = () => headers().forEach(sync);
  document.addEventListener("change", (e) => {
    const target = e.target;
    if (!(target instanceof Element)) return;
    if (target.matches("[data-pick-all]")) {
      rows(target).forEach((c) => {
        c.checked = target.checked;
      });
    }
    syncAll();
  });
  window.addEventListener("pageshow", syncAll); // the browser may restore ticked boxes
  document.addEventListener("htmx:afterSwap", syncAll);
  syncAll();
})();
