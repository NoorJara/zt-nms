// Operator's local clock (browser time zone, not the server's). Minute resolution is enough:
// it only gives context to correlate with the timestamps of events and alerts on screen.
(function () {
  "use strict";
  var el = document.getElementById("app-clock");
  if (!el) { return; }

  function tick() {
    var now = new Date();
    el.textContent = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    el.setAttribute("datetime", now.toISOString());
    el.title = now.toLocaleString([], { dateStyle: "full", timeStyle: "long" });
    // wake up again at the start of the next minute
    window.setTimeout(tick, 60000 - (now.getSeconds() * 1000 + now.getMilliseconds()) + 50);
  }
  tick();
})();
