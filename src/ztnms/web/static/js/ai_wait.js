// Assistant form: a model answer can take a while, so say so and keep the button from being pressed twice.
(function () {
  var form = document.querySelector("form.ai-form");
  var mode = document.getElementById("ai-mode");
  var button = document.getElementById("ai-submit");
  if (!form || !mode || !button) return;
  form.addEventListener("submit", function () {
    if (mode.value !== "agent") return;
    var busy = button.getAttribute("data-busy") || "Consultando…";
    // after the submit has been taken: a disabled control is not sent, and this one carries no value
    setTimeout(function () {
      button.disabled = true;
      button.textContent = busy;
      form.setAttribute("aria-busy", "true");
    }, 0);
  });
})();
