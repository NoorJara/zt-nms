// Keep native disclosure activation for keyboard, click and touch.
(function () {
  "use strict";
  var groups = document.querySelectorAll(".nav-group");
  var desktop = window.matchMedia("(width > 48rem) and (any-hover: hover)");
  var preview = null;

  var sidebar = document.getElementById("app-sidebar");
  var toggle = document.getElementById("app-nav-toggle");
  var mobile = window.matchMedia("(max-width: 48rem)");
  var compact = window.matchMedia("(max-width: 72rem)");
  var collapsed = compact.matches;
  try {
    var saved = sessionStorage.getItem("navigation-collapsed");
    if (!mobile.matches && saved !== null) { collapsed = saved === "true"; }
  } catch (_) {}

  function setCollapsed(value, persist) {
    if (!sidebar) { return; }
    collapsed = value;
    sidebar.classList.toggle("sidebar-collapsed", value);
    document.body.classList.toggle("sidebar-narrow", value);
    var label = value ? "Mostrar navegación" : "Contraer navegación";
    toggle.setAttribute("aria-expanded", String(!value));
    toggle.setAttribute("aria-label", label);
    toggle.title = label;
    if (persist && !mobile.matches) {
      try { sessionStorage.setItem("navigation-collapsed", String(value)); } catch (_) {}
    }
  }

  if (sidebar) {
    setCollapsed(collapsed, false);
    toggle.addEventListener("click", function () { setCollapsed(!collapsed, true); });
    compact.addEventListener("change", function () { setCollapsed(compact.matches, false); });
    mobile.addEventListener("change", function () { setCollapsed(compact.matches, false); });
  }

  function sync(group) {
    group.querySelector("summary").setAttribute("aria-expanded", String(group.open));
  }

  function close(group) {
    group.open = false;
    if (preview === group) { preview = null; }
    sync(group);
  }

  groups.forEach(function (group) {
    var summary = group.querySelector("summary");
    sync(group);
    group.addEventListener("toggle", function () {
      sync(group);
      if (group.open) {
        groups.forEach(function (other) { if (other !== group) { close(other); } });
      }
    });
    group.addEventListener("pointerenter", function (event) {
      if (collapsed || !desktop.matches || event.pointerType !== "mouse" || group.open) { return; }
      if (Array.from(groups).some(function (other) {
        return other.open && other.querySelector(".nav-menu").contains(document.activeElement);
      })) { return; }
      groups.forEach(function (other) { if (other !== group) { close(other); } });
      preview = group;
      group.open = true;
      sync(group);
    });
    group.addEventListener("pointerleave", function (event) {
      if (event.pointerType === "mouse" && preview === group &&
          !group.querySelector(".nav-menu").contains(document.activeElement)) { close(group); }
    });
    group.addEventListener("focusout", function (event) {
      if (preview === group && !group.contains(event.relatedTarget) && !group.matches(":hover")) {
        close(group);
      }
    });
    summary.addEventListener("click", function (event) {
      if (collapsed) { setCollapsed(false, true); }
      if (preview === group) {
        // Activating a hover preview keeps it open after the pointer leaves.
        event.preventDefault();
        preview = null;
      }
    });
  });
  document.addEventListener("click", function (event) {
    groups.forEach(function (group) {
      if (!group.contains(event.target)) { close(group); }
    });
  });
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape" || event.defaultPrevented) { return; }
    if (sidebar && mobile.matches && !collapsed && sidebar.contains(document.activeElement)) {
      setCollapsed(true, false);
      toggle.focus();
    }
    groups.forEach(function (group) {
      if (!group.open) { return; }
      if (group.contains(document.activeElement)) { group.querySelector("summary").focus(); }
      close(group);
    });
  });
  desktop.addEventListener("change", function () {
    if (!desktop.matches && preview) { close(preview); }
  });
})();
