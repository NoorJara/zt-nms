// Inventario → Nodos: the header checkbox selects / clears the node checkboxes of THIS page (the
// list is paginated on the server, so the page only holds its own rows). It drives the same
// ".node-pick" checkboxes the bulk actions already read; no selection state of its own.
(() => {
  const all = document.getElementById("node-pick-all");
  if (!all) return;
  const picks = () => Array.from(document.querySelectorAll(".node-pick"));
  const sync = () => {
    const boxes = picks();
    const n = boxes.filter((c) => c.checked).length;
    all.checked = n > 0 && n === boxes.length;
    all.indeterminate = n > 0 && n < boxes.length; // some, not all: the partial state
  };
  all.addEventListener("change", () => {
    picks().forEach((c) => {
      c.checked = all.checked;
    });
    sync();
  });
  document.addEventListener("change", (e) => {
    if (e.target instanceof Element && e.target.classList.contains("node-pick")) sync();
  });
  window.addEventListener("pageshow", sync); // the browser may restore ticked boxes
  sync();
})();
