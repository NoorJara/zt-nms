// Device search of the assistant: part of a name or of an address, usable with the keyboard
// (arrows, Enter, Escape) and by touch. Choosing one reloads the screen with it as the context.
// Everything is written with textContent.
(function () {
  "use strict";
  var input = document.getElementById("node-search");
  if (!input) { return; }
  var list = document.getElementById("node-results");
  var status = document.getElementById("node-search-status");
  var timer = null, asked = 0, active = -1;

  function options() { return list.querySelectorAll('[role="option"]'); }
  function close() {
    list.hidden = true;
    list.replaceChildren();
    active = -1;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }
  function mark(next) {
    var all = options();
    if (!all.length) { return; }
    active = (next + all.length) % all.length;
    all.forEach(function (option, i) { option.setAttribute("aria-selected", String(i === active)); });
    input.setAttribute("aria-activedescendant", all[active].id);
    all[active].scrollIntoView({block: "nearest"});
  }
  function choose(id) { window.location.assign("/m/ai/assistant?nodo=" + encodeURIComponent(id)); }
  function show(data) {
    close();
    data.nodes.forEach(function (node) {
      var option = document.createElement("li");
      option.id = "node-option-" + node.id;
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", "false");
      option.textContent = (node.name || "nombre pendiente") + " · " + node.ip;
      // before the input loses focus
      option.addEventListener("mousedown", function (event) { event.preventDefault(); });
      option.addEventListener("click", function () { choose(node.id); });
      list.appendChild(option);
    });
    if (!data.nodes.length) {
      status.textContent = ztT("Ningún equipo coincide con «") + input.value.trim() + ztT("».");
      return;
    }
    status.textContent = data.total > data.nodes.length ?
      ztT("Se muestran ") + data.nodes.length + " de " + data.total + ztT(": escriba más para acotar.") :
      data.total + (data.total === 1 ? " equipo coincide." : " equipos coinciden.");
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }
  function search() {
    var query = input.value.trim(), turn = ++asked;
    if (!query) { close(); status.textContent = ""; return; }
    window.fetch("/api/v1/ai/nodes?q=" + encodeURIComponent(query), {credentials: "same-origin"})
      .then(function (response) {
        if (!response.ok) { throw new Error(String(response.status)); }
        return response.json();
      })
      .then(function (data) { if (turn === asked) { show(data); } })  // an older reply is ignored
      .catch(function (error) {
        if (turn !== asked) { return; }
        close();
        status.textContent = ztT("No se pudo buscar (") + error.message + ztT("). Recargue la página.");
      });
  }
  input.addEventListener("input", function () {
    close();
    status.textContent = "";
    asked += 1;
    window.clearTimeout(timer);
    timer = window.setTimeout(search, 200);
  });
  input.addEventListener("keydown", function (event) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      mark(active < 0 && event.key === "ArrowUp" ? -1 :
        active + (event.key === "ArrowDown" ? 1 : -1));
    } else if (event.key === "Enter") {
      event.preventDefault();
      var all = options();
      var picked = all[active] || (all.length === 1 ? all[0] : null);
      if (picked) { picked.click(); }
    } else if (event.key === "Escape") {
      event.preventDefault();
      if (list.hidden) { input.value = ""; status.textContent = ""; }
      asked += 1;
      close();
    }
  });
  input.addEventListener("blur", close);
  input.addEventListener("focus", function () { if (input.value.trim()) { search(); } });
})();
