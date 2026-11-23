// Use native details activation for click, Enter, Space and touch.
(function () {
  "use strict";
  var sidebar = document.getElementById("app-sidebar");
  if (!sidebar) { return; }
  var toggle = document.getElementById("app-nav-toggle");
  var groups = Array.from(sidebar.querySelectorAll(".nav-group"));
  var collapsed = true;

  function setCollapsed(value) {
    collapsed = value;
    sidebar.classList.toggle("sidebar-collapsed", value);
    var label = value ? "Mostrar navegación" : "Contraer navegación";
    toggle.setAttribute("aria-expanded", String(!value));
    toggle.setAttribute("aria-label", label);
    toggle.title = label;
    if (value) { groups.forEach(function (group) { group.open = false; }); }
  }

  toggle.addEventListener("click", function () {
    setCollapsed(!collapsed);
  });
  groups.forEach(function (group) {
    var summary = group.querySelector("summary");
    summary.addEventListener("click", function () {
      if (collapsed) { setCollapsed(false); }
    });
    group.addEventListener("toggle", function () {
      summary.setAttribute("aria-expanded", String(group.open));
    });
  });
  document.addEventListener("click", function (event) {
    if (!collapsed && !sidebar.contains(event.target)) {
      var focusWasInside = sidebar.contains(document.activeElement);
      setCollapsed(true);
      if (focusWasInside) { toggle.focus({preventScroll: true}); }
    }
  });
  sidebar.addEventListener("keydown", function (event) {
    if (event.key !== "Escape" || collapsed || event.defaultPrevented) { return; }
    var group = groups.find(function (entry) {
      return entry.open && entry.contains(document.activeElement);
    });
    if (group) {
      group.open = false;
      group.querySelector("summary").focus({preventScroll: true});
    } else {
      setCollapsed(true);
      toggle.focus({preventScroll: true});
    }
    event.preventDefault();
  });
})();
