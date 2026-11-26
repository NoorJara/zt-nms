// The trap rule editor: offer only the operators that suit the data type and the fields of the
// chosen threshold and scope. The server validates everything again.
(function () {
  "use strict";
  var form = document.getElementById("trap-rule-form");
  if (!form) { return; }
  function fitOperators(row) {
    var kind = row.querySelector("[data-kind]"), op = row.querySelector("[data-op]");
    if (!kind || !op) { return; }
    Array.from(op.options).forEach(function (option) {
      var suits = !option.value || (" " + option.getAttribute("data-for")).indexOf(" " + kind.value + " ") >= 0;
      option.hidden = !suits;
      option.disabled = !suits;
      if (!suits && option.selected) { op.value = ""; }
    });
  }
  function show(attribute, value) {
    form.querySelectorAll("[" + attribute + "]").forEach(function (field) {
      field.hidden = field.getAttribute(attribute) !== value;
    });
  }
  form.querySelectorAll("[data-row]").forEach(function (row) {
    fitOperators(row);
    var kind = row.querySelector("[data-kind]");
    if (kind) { kind.addEventListener("change", function () { fitOperators(row); }); }
  });
  var mode = document.getElementById("rule-mode"), scope = document.getElementById("scope-kind");
  show("data-mode", mode.value);
  show("data-scope", scope.value);
  mode.addEventListener("change", function () { show("data-mode", mode.value); });
  scope.addEventListener("change", function () { show("data-scope", scope.value); });
})();
