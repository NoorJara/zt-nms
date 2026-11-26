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

  ["htmx:sendError", "htmx:timeout", "htmx:responseError"].forEach(function (type) {
    document.addEventListener(type, function (event) {
      if (progress && event.detail.target === progress) { notice.hidden = false; }
    });
  });
})();
