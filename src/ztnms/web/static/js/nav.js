// Use native details activation for click, Enter, Space and touch.
// The group of the current page arrives open from the server. On desktop the operator's choice of
// an expanded or collapsed sidebar survives navigation and reloads; on a phone the menu is a drawer
// that starts closed (opening it shows the active group already unfolded).
(function () {
  "use strict";
  var sidebar = document.getElementById("app-sidebar");
  if (!sidebar) { return; }
  var KEY = "zt.nav.expanded";
  var toggle = document.getElementById("app-nav-toggle");
  var groups = Array.from(sidebar.querySelectorAll(".nav-group"));
  var phone = window.matchMedia("(max-width: 48rem)");
  var collapsed = true;

  function remembered() {
    try { return window.localStorage.getItem(KEY) === "1"; } catch (error) { return false; }
  }

  function setCollapsed(value, remember) {
    collapsed = value;
    sidebar.classList.toggle("sidebar-collapsed", value);
    var label = value ? ztT("Mostrar navegación") : ztT("Contraer navegación");
    toggle.setAttribute("aria-expanded", String(!value));
    toggle.setAttribute("aria-label", label);
    toggle.title = label;
    if (remember && !phone.matches) {
      try { window.localStorage.setItem(KEY, value ? "0" : "1"); } catch (error) { /* private */ }
    }
  }

  setCollapsed(phone.matches || !remembered(), false);
  phone.addEventListener("change", function () {
    setCollapsed(phone.matches || !remembered(), false);
  });

  toggle.addEventListener("click", function () {
    setCollapsed(!collapsed, true);
  });
  groups.forEach(function (group) {
    var summary = group.querySelector("summary");
    summary.addEventListener("click", function (event) {
      if (collapsed) {  // an icon of the rail: expand and show that group, never close it
        event.preventDefault();
        setCollapsed(false, true);
        group.open = true;
      }
    });
    group.addEventListener("toggle", function () {
      summary.setAttribute("aria-expanded", String(group.open));
    });
  });
  // Choosing an option keeps the sidebar expanded on the next page.
  sidebar.querySelectorAll(".nav a").forEach(function (link) {
    link.addEventListener("click", function () {
      if (!collapsed) { setCollapsed(false, true); }
    });
  });
  document.addEventListener("click", function (event) {
    // only the phone drawer closes when the page behind it is touched
    if (phone.matches && !collapsed && !sidebar.contains(event.target)) {
      var focusWasInside = sidebar.contains(document.activeElement);
      setCollapsed(true, false);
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
      setCollapsed(true, true);
      toggle.focus({preventScroll: true});
    }
    event.preventDefault();
  });
  // A conversation of the home page does not outlive the session.
  var logout = sidebar.querySelector('form[action="/logout"]');
  if (logout) {
    logout.addEventListener("submit", function () {
      try {
        Object.keys(window.sessionStorage).forEach(function (key) {
          if (key.indexOf("zt.homechat.") === 0) { window.sessionStorage.removeItem(key); }
        });
      } catch (error) { /* storage blocked: nothing was kept */ }
    });
  }
})();
