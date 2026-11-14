/* zt-nms catalog (M10): "select all" checkbox of each category. Pure DOM, no HTML from the network. */
(function () {
  "use strict";
  document.addEventListener("change", function (ev) {
    var box = ev.target;
    if (!box || !box.matches || !box.matches("input[data-select-all]")) { return; }
    var form = box.closest("form");
    if (!form) { return; }
    var boxes = form.querySelectorAll('input[type="checkbox"][name="item"]:not(:disabled)');
    for (var i = 0; i < boxes.length; i++) { boxes[i].checked = box.checked; }
  });
})();
