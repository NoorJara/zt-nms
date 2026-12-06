/* Open the <details> a link points to (#id), also after HTMX swaps the fragment in. */
(function () {
  function openHash() {
    var id = location.hash.slice(1);
    var el = id ? document.getElementById(id) : null;
    if (el && el.tagName === "DETAILS") { el.open = true; el.scrollIntoView(); }
  }
  document.addEventListener("DOMContentLoaded", openHash);
  window.addEventListener("hashchange", openHash);
  document.body && document.body.addEventListener("htmx:afterSettle", openHash);
  document.addEventListener("htmx:afterSettle", openHash);
})();
