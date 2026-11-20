// Render known command errors in the console while preserving their HTTP status.
document.addEventListener("htmx:beforeSwap", function (event) {
  var detail = event.detail;
  if (!detail.target || detail.target.id !== "console-out") { return; }
  if (detail.xhr.status === 400 || detail.xhr.status === 502) {
    detail.shouldSwap = true;
  }
});
