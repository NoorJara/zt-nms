// «Pregúntale a la IA sobre tu red». The conversation, the draft and the chosen failure live in the
// tab's session storage: a refresh or a filter change redraws them and never asks the model again.
// Everything is written with textContent: answers are data, never markup.
(function () {
  "use strict";
  var box = null, state = null, key = "";

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text !== undefined && text !== null) { node.textContent = text; }
    return node;
  }
  function load() {
    try {
      var saved = JSON.parse(window.sessionStorage.getItem(key) || "null");
      if (saved && Array.isArray(saved.turns)) { return saved; }
    } catch (error) { /* unreadable: start empty */ }
    return {turns: [], draft: "", alert: null, mode: ""};
  }
  function save() {
    try { window.sessionStorage.setItem(key, JSON.stringify(state)); } catch (error) { /* full */ }
  }
  function byId(id) { return box.querySelector("#" + id); }
  function safeHref(href) { return typeof href === "string" && /^\/(?!\/)/.test(href) ? href : null; }

  function scopeText() {
    if (state.alert) { return "Falla #" + state.alert.id + ": " + state.alert.title; }
    var site = box.getAttribute("data-site-name");
    return site ? "Sitio " + site : "Toda la red";
  }
  function paintScope() {
    byId("chat-scope").textContent = scopeText();
    byId("chat-scope-clear").hidden = !state.alert;
  }

  function paintAnswer(parent, data) {
    var report = data.report;
    parent.appendChild(el("p", "chat-summary", report.summary));
    parent.appendChild(el("p", "muted small", "Confianza: " + report.confidence_label +
      " · motor: " + report.provider + " · " + data.at.slice(0, 19).replace("T", " ") + " UTC"));
    var evidence = {};
    report.evidence.forEach(function (e) { evidence[e.id] = e; });
    var more = el("details", "chat-detail");
    more.appendChild(el("summary", null, "Hallazgos y evidencia (" + report.claims.length + ")"));
    var list = el("ul");
    report.claims.forEach(function (claim) {
      var item = el("li");
      item.appendChild(el("span", "ai-tag", claim.kind_label));
      item.appendChild(document.createTextNode(" " + claim.text + " "));
      claim.refs.forEach(function (ref) {
        var source = evidence[ref];
        if (!source) { return; }
        var href = safeHref(source.href);
        var mark = el(href ? "a" : "span", "chat-ref", "[" + ref + "] " + source.source +
          (source.age_s === null ? "" : " · " + source.age));
        if (href) { mark.href = href; }
        item.appendChild(mark);
      });
      list.appendChild(item);
    });
    more.appendChild(list);
    parent.appendChild(more);
    if (report.missing.length) {
      parent.appendChild(el("p", "muted small", "Falta: " + report.missing.join(" ")));
    }
  }

  function paintLog() {
    var log = byId("chat-log");
    log.replaceChildren();
    state.turns.forEach(function (turn) {
      var item = el("article", "chat-turn");
      item.appendChild(el("p", "chat-asked", turn.question));
      item.appendChild(el("p", "muted small", "Alcance: " + turn.data.scope));
      paintAnswer(item, turn.data);
      log.appendChild(item);
    });
    // show the newest answer from its beginning (question and summary), not from its end
    log.scrollTop = log.lastElementChild ? log.lastElementChild.offsetTop : 0;
  }

  function hideNeeds() {
    var needs = byId("chat-needs");
    needs.hidden = true;
    needs.replaceChildren();
  }

  function paintNeeds(body, data) {
    var area = byId("chat-needs");
    area.replaceChildren(el("p", "small", "Para responder falta un dato:"));
    var inputs = [];
    data.needs.forEach(function (need) {
      var label = el("label", null, need.label);
      label.appendChild(el("span", "muted small", need.why));
      if (need.field === "ospf") {
        ["ospf_origin", "ospf_target"].forEach(function (name) {
          var input = el("input");
          input.type = "text";
          input.maxLength = 15;
          input.placeholder = name === "ospf_origin" ? "Origen" : "Destino";
          input.setAttribute("aria-label", input.placeholder + " OSPF");
          label.appendChild(input);
          inputs.push([name, input]);
        });
      } else {
        var select = el("select");
        select.id = "chat-need-" + need.field;
        select.appendChild(el("option", null, "Elija…"));
        select.firstChild.value = "";
        need.options.forEach(function (option) {
          var entry = el("option", null, option.label);
          entry.value = option.value;
          select.appendChild(entry);
        });
        label.appendChild(select);
        inputs.push([need.field, select]);
      }
      area.appendChild(label);
    });
    var go = el("button", "primary", "Responder con este dato");
    go.type = "button";
    go.addEventListener("click", function () {
      var next = Object.assign({}, body);
      var complete = inputs.every(function (pair) {
        var value = pair[1].value.trim();
        if (value) { next[pair[0]] = pair[0] === "node_id" ? Number(value) : value; }
        return Boolean(value);
      });
      if (complete) { send(next); }
    });
    area.appendChild(go);
    area.hidden = false;
  }

  function busy(on, text) {
    byId("chat-send").disabled = on;
    byId("chat-form").setAttribute("aria-busy", String(on));
    byId("chat-status").textContent = text || "";
  }

  function send(body) {
    var current = box;
    busy(true, body.mode === "agent" ? "Consultando al modelo; puede tardar…" : "Consultando…");
    window.fetch("/api/v1/ai/chat", {
      method: "POST",
      credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-CSRF-Token": current.getAttribute("data-csrf")},
      body: JSON.stringify(body)
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok || !data.status) {
          throw new Error(typeof data.detail === "string" ? data.detail :
            "No se pudo responder (" + response.status + "). Recargue e intente de nuevo.");
        }
        return data;
      });
    }).then(function (data) {
      busy(false);
      if (data.status === "needs") { paintNeeds(body, data); return; }
      hideNeeds();
      state.turns.push({question: body.question, data: data});
      state.turns = state.turns.slice(-10);
      state.draft = "";
      byId("chat-question").value = "";
      save();
      paintLog();
    }).catch(function (error) { busy(false, error.message); });
  }

  function start() {
    var found = document.querySelector("#home-chat .home-chat");
    if (!found || found === box) { return; }
    box = found;
    key = "zt.homechat." + box.getAttribute("data-user");
    state = load();
    var question = byId("chat-question"), mode = byId("chat-mode");
    question.value = state.draft || "";
    if (state.mode && mode.querySelector('option[value="' + state.mode + '"]')) { mode.value = state.mode; }
    question.addEventListener("input", function () { state.draft = question.value; save(); });
    mode.addEventListener("change", function () { state.mode = mode.value; save(); });
    byId("chat-scope-clear").addEventListener("click", function () {
      state.alert = null;
      save(); paintScope(); hideNeeds();
    });
    byId("chat-reset").addEventListener("click", function () {
      state.turns = []; state.draft = ""; question.value = "";
      save(); paintLog(); hideNeeds();
    });
    byId("chat-form").addEventListener("submit", function (event) {
      event.preventDefault();
      var text = question.value.trim();
      if (text.length < 2 || byId("chat-send").disabled) { return; }
      var body = {question: text, mode: mode.value};
      if (state.alert) {
        body.alert_id = state.alert.id;
      } else if (box.getAttribute("data-site-id")) {
        body.site_id = Number(box.getAttribute("data-site-id"));
      }
      hideNeeds();
      send(body);
    });
    paintScope();
    paintLog();
  }

  // Delegated: the failures table is replaced every 30 s.
  document.addEventListener("click", function (event) {
    var button = event.target.closest && event.target.closest("[data-ask-failure]");
    if (!button || !box) { return; }
    state.alert = {id: Number(button.getAttribute("data-ask-failure")),
                   title: button.getAttribute("data-failure-title")};
    save(); paintScope(); hideNeeds();
    button.blur();
    byId("chat-question").focus({preventScroll: false});
  });
  document.addEventListener("htmx:afterSettle", start);
  start();
})();
