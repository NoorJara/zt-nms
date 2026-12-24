/* zt-nms catalog: marking only. Nothing is saved until the operator reviews and confirms on the
   next page. Pure DOM, no HTML from the network. */
(function () {
  "use strict";
  var BOX = 'input[type="checkbox"][name="item"]:not(:disabled)';
  function summary() {
    var out = document.getElementById("seleccion-resumen");
    if (!out) { return; }
    var boxes = document.querySelectorAll("#seleccion " + BOX), chosen = 0, fresh = 0, stop = 0;
    boxes.forEach(function (b) {
      if (b.checked) { chosen += 1; if (!b.defaultChecked) { fresh += 1; } }
      else if (b.defaultChecked) { stop += 1; }
    });
    out.textContent = ztT("Encontrados") + " " + out.dataset.found + " · " + ztT("elegidos") + " " + chosen +
      " · " + ztT("por activar") + " " + fresh + (stop ? " · " + ztT("por detener") + " " + stop : "") +
      (fresh || stop ? " " + ztT("(sin confirmar)") : "");
  }
  document.addEventListener("change", function (ev) {
    var box = ev.target;
    if (!box || !box.matches) { return; }
    if (box.matches("input[data-select-all]")) {
      box.closest("details").querySelectorAll(BOX).forEach(function (b) { b.checked = box.checked; });
    }
    summary();
  });
  document.addEventListener("click", function (ev) {
    var mark = ev.target.closest && ev.target.closest("[data-mark]");
    if (mark) {
      mark.closest("details").querySelectorAll(BOX).forEach(function (b) {
        if (mark.dataset.mark === "all") { b.checked = true; }
        else if (mark.dataset.mark === "none") { b.checked = false; }
        else if (b.closest("label").classList.contains("rec") ||
                 (mark.dataset.mark === "fleet" && b.closest("label").classList.contains("fleet"))) {
          b.checked = true;
        }
      });
      summary();
      return;
    }
    var open = ev.target.closest && ev.target.closest("[data-open-category]");
    if (open) {
      var section = document.getElementById("cat-" + open.dataset.openCategory);
      if (section) { section.open = true; }
    }
  });
  summary();
})();
