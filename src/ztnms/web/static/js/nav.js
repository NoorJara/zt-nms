// Keep native disclosure activation for keyboard, click and touch.
(function () {
  "use strict";
  var groups = document.querySelectorAll(".nav-group");
  var desktop = window.matchMedia("(width > 48rem) and (any-hover: hover)");
  var preview = null;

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
      if (!desktop.matches || event.pointerType !== "mouse" || group.open) { return; }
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
    if (event.key !== "Escape") { return; }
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
