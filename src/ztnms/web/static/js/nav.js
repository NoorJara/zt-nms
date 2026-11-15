// Drop-down menu: only one group open at a time; a click outside or Esc closes it.
// Without this file the menu still works (it is a plain <details>).
(function () {
  "use strict";
  var groups = function () { return document.querySelectorAll(".nav-group"); };
  document.addEventListener("click", function (event) {
    groups().forEach(function (g) {
      if (!g.contains(event.target)) { g.removeAttribute("open"); }
    });
  });
  document.addEventListener("toggle", function (event) {
    var opened = event.target;
    if (!opened.classList || !opened.classList.contains("nav-group") || !opened.open) { return; }
    groups().forEach(function (g) { if (g !== opened) { g.removeAttribute("open"); } });
  }, true);
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      groups().forEach(function (g) { g.removeAttribute("open"); });
    }
  });
})();
