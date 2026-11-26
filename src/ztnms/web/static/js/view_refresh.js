(function () {
  "use strict";
  var home = document.getElementById("home-panels");
  var failures = document.getElementById("home-failures");
  var summary = document.getElementById("home-summary");
  var progress = document.getElementById("import-progress");
  var notice = document.getElementById("import-progress-notice");

  document.addEventListener("htmx:beforeSwap", function (event) {
    var detail = event.detail;
    if (progress && detail.target === progress) {
      var url = detail.xhr.responseURL;
      if (url && new URL(url).pathname === "/login") {
        detail.shouldSwap = false;
        notice.hidden = false;
        return;
      }
      if (detail.xhr.status === 200) { notice.hidden = true; }
    }
    if ((home && detail.target === home || failures && detail.target === failures ||
        summary && detail.target === summary || progress && detail.target === progress) &&
        detail.target.contains(document.activeElement)) {
      detail.shouldSwap = false;
    }
  });

  // the 30 s redraw keeps what the operator had unfolded
  var unfolded = [];
  document.addEventListener("htmx:beforeSwap", function (event) {
    if (!failures || event.detail.target !== failures) { return; }
    unfolded = Array.from(failures.querySelectorAll("details[data-history][open]"))
      .map(function (d) { return d.getAttribute("data-history"); });
    var events = failures.querySelector("#home-events");
    if (events && !events.open) { unfolded.push("events-closed"); }
  });
  document.addEventListener("htmx:afterSwap", function (event) {
    if (!failures || event.detail.target !== failures) { return; }
    unfolded.forEach(function (id) {
      var d = failures.querySelector('details[data-history="' + id + '"]');
      if (d) { d.open = true; }
    });
    var events = failures.querySelector("#home-events");
    if (events && unfolded.indexOf("events-closed") >= 0) { events.open = false; }
  });

  ["htmx:sendError", "htmx:timeout", "htmx:responseError"].forEach(function (type) {
    document.addEventListener(type, function (event) {
      if (progress && event.detail.target === progress) { notice.hidden = false; }
    });
  });
})();
