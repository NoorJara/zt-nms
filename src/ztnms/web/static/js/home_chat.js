// «Pregúntale a la IA sobre tu red». The conversation and the draft live in the tab's session
// storage: a refresh, a filter or a selection redraws them and never asks the model again. The scope
// comes from the page (site filter or selected failure), shared with the summary and the list.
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
      if (saved && Array.isArray(saved.turns)) {
        saved.analyses = saved.analyses || {};
        return saved;
      }
    } catch (error) { /* unreadable: start empty */ }
    return {turns: [], draft: "", mode: "", analyses: {}};
  }
  function save() {
    try { window.sessionStorage.setItem(key, JSON.stringify(state)); } catch (error) { /* full */ }
  }
  function byId(id) { return box.querySelector("#" + id); }
  function safeHref(href) { return typeof href === "string" && /^\/(?!\/)/.test(href) ? href : null; }

  function openLink(text, href, cls) {
    var safe = safeHref(href);
    if (!safe) { return el("span", "muted small", text); }
    var link = el("a", cls, text);
    link.href = safe;
    return link;
  }
  function block(parent, title) {
    var part = el("section", "chat-block");
    part.appendChild(el("h4", null, title));
    parent.appendChild(part);
    return part;
  }
  function factList(part, cls, facts) {
    var list = el("ul", cls);
    facts.forEach(function (fact) {
      var item = el("li", null, fact.text + " ");
      if (fact.href) { item.appendChild(openLink(fact.link, fact.href, "chat-ref")); }
      list.appendChild(item);
    });
    part.appendChild(list);
  }
  // the cited page keeps the way back to this same context
  function withReturn(href) {
    if (!safeHref(href) || href.indexOf("/documents/") !== 0) { return href; }
    var from = window.location.pathname + window.location.search + "#home-chat";
    return href + (href.indexOf("?") < 0 ? "?" : "&") + "volver=" + encodeURIComponent(from);
  }
  // which guides the checks come from and how far each applies to this device
  function paintGuides(part, checks) {
    var seen = {};
    checks.forEach(function (check) {
      if (!check.guide || seen[check.guide]) { return; }
      seen[check.guide] = true;
      var line = el("p", "chat-guide", ztT("Guía usada: "));
      line.appendChild(openLink(check.guide, check.guide_href, "chat-guide-name"));
      line.appendChild(el("span", "small chat-guide-applies", " · " + (check.applies ||
        ztT("Coincide con el modelo o la familia que zt-nms registra para el equipo."))));
      part.appendChild(line);
    });
  }
  function citeLine(check) {
    var cite = el("div", "muted small", ztT("Fuente: "));
    cite.appendChild(openLink(check.cite, withReturn(check.href), "chat-cite"));
    if (check.changes) {
      cite.appendChild(document.createTextNode(ztT(" · implica intervenir; zt-nms no lo ejecuta")));
    }
    return cite;
  }
  // «Revisa primero» with its reason and source; the rest folded, all of them listed
  function paintChecks(part, found) {
    var first = found.checks[0];
    var top = el("div", "chat-first");
    top.setAttribute("data-check", first.text);
    top.appendChild(el("p", "chat-first-label", ztT("Revisa primero")));
    top.appendChild(el("p", "chat-first-action", first.action));
    top.appendChild(el("p", "chat-first-reason",
      first.reason ? ztT("Motivo (de la guía): ") + first.reason : found.first_note));
    if (found.model_note) {
      top.appendChild(el("p", "small chat-model-note", ztT("Explicación del modelo (no es texto ") +
        ztT("de la guía): ") + found.model_note.text + ztT(" Se apoya en la ") + found.model_note.from +
        ztT(": «") + found.model_note.support + ztT("»")));
    }
    top.appendChild(citeLine(first));
    if (found.order_by) { top.appendChild(el("p", "small chat-order", found.order_by)); }
    part.appendChild(top);
    var others = found.checks.slice(1);
    if (!others.length) { return; }
    var more = el("details", "chat-others");
    more.open = Boolean(found.expanded);
    more.appendChild(el("summary", null, others.length === 1 ? ztT("Ver la otra comprobación") :
      ztT("Ver las otras ") + others.length + " comprobaciones"));
    var steps = el("ol", "chat-checks");
    steps.start = 2;
    others.forEach(function (check) {
      var item = el("li", null, check.text);
      item.setAttribute("data-check", check.text);
      item.appendChild(citeLine(check));
      steps.appendChild(item);
    });
    more.appendChild(steps);
    part.appendChild(more);
  }
  // the diagnosis of one alarm, each block with its source: observed, meaning (MIB), why (rule),
  // documented checks (each with its page) and what is unverified
  function paintDiagnosis(parent, found) {
    var parts = {};
    var seen = parts.observed = block(parent, ztT("Qué se observó"));
    seen.appendChild(el("p", "chat-origin", ztT("Telemetría y registros guardados por zt-nms")));
    factList(seen, "chat-observed", found.observed);
    if (found.meaning.length) {
      parts.meaning = block(parent, ztT("Qué significa según la MIB"));
      factList(parts.meaning, "chat-meaning", found.meaning);
    }
    if (found.why) {
      parts.why = block(parent, ztT("Por qué se abrió"));
      factList(parts.why, "chat-why", [found.why]);
      if (found.why.events.length) {
        var from = el("p", "small chat-why-events", ztT("Recepciones que contaron: "));
        found.why.events.forEach(function (event, i) {
          if (i) { from.appendChild(document.createTextNode(" · ")); }
          from.appendChild(openLink(event.text, event.href, "chat-ref"));
        });
        parts.why.appendChild(from);
      }
    }
    var told = block(parent, ztT("Qué recomienda la documentación"));
    told.appendChild(el("p", "chat-origin", ztT("Texto de guías cargadas: no es una medición")));
    paintGuides(told, found.checks);
    if (found.checks.length) { paintChecks(told, found); }
    if (found.docs_note) { told.appendChild(el("p", "chat-docs-note", found.docs_note)); }
    found.notes.forEach(function (text) {
      // said once: on the assistant the guide line already carries its own limit
      var repeated = explained() && found.checks.some(function (c) { return c.applies === text; });
      if (!repeated) { told.appendChild(el("p", "small chat-limit", text)); }
    });
    told.appendChild(el("p", "muted small",
      [found.checks.length ? "" : found.order_by, found.searched].filter(Boolean).join(" ")));
    parts.told = told;
    var open = parts.open = block(parent, ztT("Qué falta verificar"));
    var gaps = el("ul", "chat-pending");
    found.pending.forEach(function (text) { gaps.appendChild(el("li", null, text)); });
    open.appendChild(gaps);
    // the block that answers the question first; on the assistant, the others fold below it
    var rest = null, answered = false;
    found.order.forEach(function (name) {
      if (!parts[name]) { return; }
      if (!explained() || !answered) {
        answered = true;
        parent.appendChild(parts[name]);
        return;
      }
      if (!rest) {
        rest = el("details", "chat-proof chat-rest");
        rest.appendChild(el("summary", null, ztT("Todo lo observado y lo que falta verificar")));
        parent.appendChild(rest);
      }
      rest.appendChild(parts[name]);
    });
  }

  function when(iso) {
    return iso ? iso.slice(0, 19).replace("T", " ") + " UTC" : ztT("sin fecha");
  }
  // a sentence of the model with the evidence it cites, each one openable
  function said(part, title, entries, index, empty, quiet) {
    part.appendChild(el("h5", null, title));
    if (!entries.length) {
      if (!quiet) { part.appendChild(el("p", "small chat-limit", empty)); }
      return;
    }
    var list = el("ul", "chat-said");
    entries.forEach(function (entry) {
      var item = el("li", null, entry.text + " ");
      entry.refs.forEach(function (id) {
        var link = openLink("[" + id + "]", (index[id] || {}).href, "chat-ref");
        if (index[id]) { link.title = index[id].text; }
        link.setAttribute("data-ref", id);
        item.appendChild(link);
      });
      list.appendChild(item);
    });
    part.appendChild(list);
  }
  // «Análisis con IA»: what the model wrote, what the system adds and what it rests on
  function paintAnalysis(parent, found) {
    var part = el("div", "chat-ai");
    var index = {};
    found.evidence.forEach(function (e) { index[e.id] = e; });
    part.appendChild(el("h4", null, ztT("Análisis con IA")));
    part.appendChild(el("p", "muted small chat-ai-meta", ztT("Motor: ") + found.engine +
      ztT(" · analizado ") + when(found.at) + " (" + found.seconds + " s)" + ztT(" · datos utilizados: ") +
      (found.data_from ? ztT("del ") + when(found.data_from) + ztT(" al ") + when(found.data_to) :
        ztT("sin fecha"))));
    said(part, ztT("Qué muestra la evidencia"), found.shows, index,
      ztT("El modelo no dejó ninguna frase respaldada por la evidencia: lea el resumen y la lista."));
    said(part, ztT("Qué sigue incierto"), found.uncertain, index,
      ztT("El modelo no aportó frases verificables aquí."), found.limits.length > 0);
    if (found.limits.length) {
      part.appendChild(el("p", "chat-system-label", ztT("Límites que añade zt-nms (no el modelo)")));
      var limits = el("ul", "chat-pending");
      found.limits.forEach(function (text) { limits.appendChild(el("li", null, text)); });
      part.appendChild(limits);
    }
    part.appendChild(el("p", "muted small chat-ai-check", ztT("Cada frase del modelo se contrasta ") +
      ztT("con la evidencia que cita (cifras, horas, estados y causas). Eso no garantiza que esté ") +
      ztT("bien redactada o completa: abra la cita.")));
    part.appendChild(el("h5", null, ztT("Qué revisaría primero")));
    paintGuides(part, found.checks);
    if (found.checks.length) {
      paintChecks(part, {checks: found.checks, order_by: found.order_by, expanded: false,
        first_note: ztT("La guía no da un motivo para priorizar este paso."), model_note: null});
    } else {
      part.appendChild(el("p", "chat-docs-note", found.guide_note));
    }
    found.notes.forEach(function (text) { part.appendChild(el("p", "small chat-limit", text)); });
    var used = el("details", "chat-proof chat-used");
    used.appendChild(el("summary", null, ztT("Evidencia entregada al modelo (") +
      found.evidence.length + ")"));
    var rows = el("ul");
    found.evidence.forEach(function (e) {
      var item = el("li", null, e.id + " · " + e.text + " ");
      item.appendChild(openLink(ztT("Abrir"), e.href, "chat-ref"));
      rows.appendChild(item);
    });
    used.appendChild(rows);
    part.appendChild(used);
    if (found.dropped_count) {
      part.appendChild(el("p", "muted small chat-dropped", ztT("Se descartaron ") +
        found.dropped_count + ztT(" frase(s) del modelo: ") + found.dropped.join("; ") + "."));
    }
    parent.appendChild(part);
  }

  // the analysis of the picked alarm lives in the tab: drawing it again asks nothing
  function paintStored() {
    var area = box.querySelector("#chat-analysis");
    if (!area) { return; }
    var found = state.analyses[box.getAttribute("data-alert-id")];
    var button = byId("chat-analyze");
    area.replaceChildren();
    if (button) { button.textContent = found ? "Volver a analizar" : ztT("Analizar con IA"); }
    if (!found) { return; }
    if (found.data_key !== area.getAttribute("data-key")) {
      area.appendChild(el("p", "chat-stale", ztT("Desde este análisis se registraron datos ") +
        ztT("nuevos (por ejemplo, otro sondeo): el resumen está al día; puede volver a analizar.")));
    }
    paintAnalysis(area, found);
    paintHow(area, found.how);
  }
  function analyze() {
    var current = box, button = byId("chat-analyze"), status = byId("chat-analyze-status");
    var alarm = current.getAttribute("data-alert-id");
    var started = Date.now();
    function progress() {
      status.textContent = ztT("Analizando la alerta #") + alarm + ztT(" con el modelo… ") +
        Math.round((Date.now() - started) / 1000) + " s (puede tardar varios minutos)";
    }
    button.disabled = true;
    status.className = "small chat-working";
    progress();
    var tick = window.setInterval(progress, 1000);
    function finish(error) {
      window.clearInterval(tick);
      button.disabled = false;
      status.className = error ? "small chat-failed" : "small";
      status.textContent = error ? ztT("No se pudo analizar: ") + error +
        ztT(". El resumen sigue disponible.") : "";
      if (error) { button.textContent = ztT("Reintentar el análisis"); }
    }
    window.fetch("/api/v1/ai/analyze", {
      method: "POST",
      credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-CSRF-Token": current.getAttribute("data-csrf")},
      body: JSON.stringify({alert_id: Number(alarm)})
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok || !data.status) {
          throw new Error(ztT("el servidor respondió ") + response.status);
        }
        return data;
      });
    }).then(function (data) {
      if (data.status !== "analysis") { finish(data.reason); return; }
      data.analysis.how = data.how;
      state.analyses[alarm] = data.analysis;
      save();
      finish("");
      paintStored();
    }).catch(function (error) { finish(error.message); });
  }

  // the assistant screen: the answering block in sight, the rest folded and explained
  function explained() { return box.getAttribute("data-view") === "asistente"; }
  function paintHow(parent, how) {
    if (!how || !explained()) { return; }
    var panel = el("details", "chat-proof chat-how");
    panel.appendChild(el("summary", null, ztT("Cómo se obtuvo esta respuesta")));
    panel.appendChild(el("h5", null, ztT("Dato de red")));
    if (how.data.length) {
      var rows = el("ul", "chat-how-data");
      how.data.forEach(function (fact) {
        var item = el("li", null, fact.text + " ");
        item.appendChild(el("span", "muted small chat-how-time",
          fact.at ? ztT("Hora del dato: ") + when(fact.at) + " " : ztT("Sin hora guardada ")));
        if (fact.href) { item.appendChild(openLink(fact.link, fact.href, "chat-ref")); }
        rows.appendChild(item);
      });
      panel.appendChild(rows);
      if (how.data_total > how.data.length) {
        panel.appendChild(el("p", "muted small", ztT("Se muestran ") + how.data.length + " de " +
          how.data_total + " datos."));
      }
    } else {
      panel.appendChild(el("p", "small", ztT("No hay un dato de red guardado detrás.")));
    }
    panel.appendChild(el("h5", null, ztT("Pasaje citado")));
    if (how.passage) {
      panel.appendChild(el("blockquote", "chat-how-quote", how.passage.text));
      var source = el("p", "small");
      source.appendChild(openLink(ztT("Abrir el pasaje: ") + how.passage.cite,
        withReturn(how.passage.href), "chat-how-cite"));
      panel.appendChild(source);
      panel.appendChild(el("h5", null, ztT("Aplicabilidad de la guía")));
      panel.appendChild(el("p", "small chat-how-applies", how.passage.applies));
    } else {
      panel.appendChild(el("p", "small chat-how-none", how.passage_note));
    }
    if (how.selection.length) {
      panel.appendChild(el("h5", null, how.passage ? ztT("Por qué se eligió") : ztT("Qué se buscó")));
      var why = el("ul", "chat-how-why");
      how.selection.forEach(function (text) { why.appendChild(el("li", null, text)); });
      panel.appendChild(why);
    }
    if (how.others.length) {
      panel.appendChild(el("h5", null, ztT("Otras páginas que coincidieron")));
      var others = el("ul", "chat-how-others");
      how.others.forEach(function (text) { others.appendChild(el("li", null, text)); });
      panel.appendChild(others);
    }
    panel.appendChild(el("h5", null, ztT("Motor que respondió")));
    panel.appendChild(el("p", "small chat-how-engine", how.engine.name +
      (how.engine.role ? ". " + how.engine.role : "")));
    parent.appendChild(panel);
  }

  function paintAnswer(parent, data) {
    if (data.analysis) {
      paintAnalysis(parent, data.analysis);
      paintHow(parent, data.how);
      return;
    }
    var report = data.report;
    if (data.filter_text) {
      parent.appendChild(el("p", "muted small chat-filter", data.filter_text));
    }
    if (!data.diagnosis) {  // the three blocks are the answer: a summary would repeat them
      parent.appendChild(el("p", "chat-summary", report.summary));
    }
    // what the server counted, in plain words, stays in sight; the references fold below
    var told = report.claims.filter(function (c) { return c.text !== report.summary; });
    if (data.diagnosis) {
      paintDiagnosis(parent, data.diagnosis);
    } else if ((data.filter || data.alert_id) && told.length) {
      var facts = el("ul", "chat-facts");
      told.filter(function (c) {
        return c.text.indexOf("Alerta #") !== 0 && c.text.indexOf(ztT("Trap de ")) !== 0;
      }).slice(0, 12)
        .forEach(function (c) { facts.appendChild(el("li", null, c.text)); });
      if (facts.children.length) { parent.appendChild(facts); }
    }
    var seeAll = safeHref(data.link);
    if (seeAll) {
      var all = el("a", "chat-all", data.alert_id ? ztT("Abrir el registro de la alerta #") +
        data.alert_id : data.filter && data.filter.traps ?
        ztT("Ver los traps recibidos") : ztT("Ver alertas con este filtro"));
      all.href = seeAll;
      parent.appendChild(all);
    }
    var evidence = {};
    report.evidence.forEach(function (e) { evidence[e.id] = e; });
    // only what the model or the rules add: a claim that just repeats its evidence is listed once
    var said = report.evidence.map(function (e) { return e.text; });
    var claims = report.claims.filter(function (c) {
      return !data.alert_id && c.text !== report.summary && said.indexOf(c.text) < 0;
    });
    var more = el("details", "chat-detail");
    more.appendChild(el("summary", null, ztT("Referencias") + " (" + report.evidence.length + ")"));
    var list = el("ol", "chat-evidence");
    report.evidence.forEach(function (source) {
      var item = el("li");
      item.appendChild(el("strong", null, source.id + " "));
      item.appendChild(document.createTextNode(source.text));
      var ref = el("div", "muted small", ztT("Fuente: ") + source.source_label +
        (source.at ? " · " + source.at.slice(0, 19).replace("T", " ") + " UTC" : "") + " ");
      var href = safeHref(source.href);
      if (href) {
        var link = el("a", "chat-ref", ztT("Abrir ") + source.id);
        link.href = href;
        ref.appendChild(link);
      }
      item.appendChild(ref);
      list.appendChild(item);
    });
    more.appendChild(list);
    parent.appendChild(more);
    if (claims.length) {  // below the evidence and folded: they must not hide what backs the answer
      var remarks = el("details", "chat-remarks");
      remarks.appendChild(el("summary", null, (report.provider.indexOf("llm:") === 0 ?
        ztT("Observaciones del modelo") : ztT("Otros hallazgos")) + " (" + claims.length + ")"));
      var found = el("ul", "chat-claims");
      claims.forEach(function (claim) {
        var item = el("li", null, claim.text + " ");
        item.appendChild(el("span", "muted small", "[" + claim.refs.join(", ") + "]"));
        found.appendChild(item);
      });
      remarks.appendChild(found);
      parent.appendChild(remarks);
    }
    if (report.missing.length) {
      var gaps = el("ul", "chat-missing muted small");
      report.missing.forEach(function (text) { gaps.appendChild(el("li", null, text)); });
      parent.appendChild(gaps);
    }
    if (explained() && data.how) { paintHow(parent, data.how); return; }
    // how it was answered is a detail of the chat, not a finding about the network
    parent.appendChild(el("p", "muted small chat-engine", ztT("Motor: ") + report.provider +
      ztT(" · confianza: ") + report.confidence_label + " · " +
      data.at.slice(0, 19).replace("T", " ") + " UTC"));
  }

  function pageScope() {
    var node = box.getAttribute("data-node-id");
    return (box.getAttribute("data-site-id") || "") + "/" +
      (box.getAttribute("data-alert-id") || "") + (node ? "/" + node : "");
  }
  // with an alarm or a device picked, only what was asked about it: the other answers stay
  // stored and come back with their context
  function shownTurns() {
    var alarm = box.getAttribute("data-alert-id"), node = box.getAttribute("data-node-id");
    if (!alarm && node) {
      return state.turns.filter(function (turn) { return String(turn.page).split("/")[2] === node; });
    }
    if (!alarm) { return state.turns; }
    return state.turns.filter(function (turn) {
      return String(turn.page).split("/")[1] === alarm;
    });
  }

  function paintLog() {
    var log = byId("chat-log");
    log.replaceChildren();
    shownTurns().forEach(function (turn) {
      var item = el("article", "chat-turn");
      item.appendChild(el("p", "chat-asked", turn.question));
      item.appendChild(el("p", "muted small", ztT("Alcance: ") + turn.data.scope));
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

  function deviceWords(device) { return device.name + " · " + device.ip; }
  function actionButton(parent, text, cls, run) {
    var button = el("button", cls, text);
    button.type = "button";
    button.addEventListener("click", run);
    parent.appendChild(button);
    return button;
  }
  function withIp(device) { return device.name + " (" + device.ip + ")"; }
  function newToken() {
    var bytes = new Uint8Array(18);
    window.crypto.getRandomValues(bytes);
    return Array.prototype.map.call(bytes, function (b) {
      return ("0" + b.toString(16)).slice(-2);
    }).join("");
  }
  // THE way the chat connects: a click on a button that names the device, sending its id. The
  // token names this button, so clicking twice cannot run twice.
  function confirmButton(area, device, goal, question, forget) {
    var token = newToken();
    var button = actionButton(area, ztT("Confirmar diagnóstico de ") + withIp(device),
      "primary chat-confirm", function () {
        if (button.disabled) { return; }
        button.disabled = true;
        if (forget) { forget(); }
        send({node_id: device.id, ip: device.ip, goal: goal, token: token},
          "/api/v1/ai/chat/diagnose", question);
      });
  }
  function notYet(area, goal) {
    area.appendChild(el("p", "small chat-goal", goal === "cpu" ?
      ztT("Se pide leer la CPU actual (solo lectura).") : ztT("Se pide un diagnóstico (solo lectura).")));
  }
  // a live diagnosis was asked for: nothing ran. One device: its button. Several or another one:
  // choose it first.
  function paintProposal(body, data) {
    var found = data.proposal;
    var area = byId("chat-needs");
    var selected = found.selected;
    area.replaceChildren(el("p", "chat-conflict-title", ztT("Todavía no se abrió ninguna conexión.")));
    notYet(area, found.goal);
    var same = found.candidates.length === 1 && !found.unknown.length &&
      (!selected || selected.id === found.candidates[0].id);
    if (!same) {
      area.appendChild(el("p", "chat-conflict-selected", ztT("Seleccionado: ") + (selected ?
        deviceWords(selected) : found.selected_context ?
        found.selected_context + ztT(" (sin equipo)") : ztT("ningún equipo")) +
        (selected && found.selected_context ? " (" + found.selected_context + ")" : "")));
      var asked = found.candidates.map(deviceWords).concat(found.unknown.map(function (word) {
        return ztT("«") + word + ztT("» (no se reconoce como un equipo de su inventario)");
      }));
      area.appendChild(el("p", "chat-conflict-requested", ztT("Pedido: ") + asked.join("; ")));
    }
    if (found.denied) {
      area.appendChild(el("p", "chat-denied", ztT("No puede ejecutarlo: ") + found.denied));
      actionButton(area, ztT("Cerrar"), "linkbtn chat-conflict-cancel", hideNeeds);
      area.hidden = false;
      return;
    }
    function choose(device) {
      // another device than the one on screen: the context changes first, then it is confirmed
      if (selected && selected.id === device.id) {
        area.replaceChildren(el("p", "chat-conflict-title",
          ztT("Todavía no se abrió ninguna conexión.")));
        notYet(area, found.goal);
        confirmButton(area, device, found.goal, body.question);
        actionButton(area, ztT("Cancelar"), "linkbtn chat-conflict-cancel", hideNeeds);
        return;
      }
      state.pending = {node_id: device.id, name: device.name, ip: device.ip, goal: found.goal,
        question: body.question};
      state.draft = body.question;
      save();
      window.location.assign("/m/ai/assistant?nodo=" + Number(device.id));
    }
    if (same) {
      confirmButton(area, found.candidates[0], found.goal, body.question);
    } else {
      var offered = found.candidates.length ? found.candidates : selected ? [selected] : [];
      offered.forEach(function (device) {
        actionButton(area, (selected && selected.id === device.id ? "Elegir " :
          ztT("Cambiar el contexto a ")) + withIp(device), "chat-conflict-change",
          function () { choose(device); });
      });
    }
    actionButton(area, ztT("Cancelar"), "linkbtn chat-conflict-cancel", hideNeeds);
    area.hidden = false;
  }
  // a question whose device or alarm is unclear: nothing ran, the operator writes it again
  function paintConflict(body, data) {
    var found = data.conflict;
    var area = byId("chat-needs");
    area.replaceChildren(el("p", "chat-conflict-title", (found.kind === "history" ?
      ztT("No está claro sobre qué equipo o alarma pregunta.") :
      ztT("El equipo escrito no es el seleccionado o no es único.")) +
      ztT(" No se abrió ninguna conexión.")));
    area.appendChild(el("p", "chat-conflict-selected", ztT("Seleccionado: ") + (found.selected ?
      deviceWords(found.selected) : found.selected_context ?
      found.selected_context + ztT(" (sin equipo)") : ztT("ningún equipo"))));
    var asked = found.requested.map(deviceWords).concat(found.unknown.map(function (word) {
      return word.indexOf("alarma #") === 0 ? word + ztT(" (no existe)") :
        ztT("«") + word + ztT("» (no se reconoce)");
    }));
    if (asked.length) {
      area.appendChild(el("p", "chat-conflict-requested", ztT("Pedido: ") + asked.join("; ")));
    }
    if (found.why) { area.appendChild(el("p", "chat-conflict-why", found.why)); }
    area.appendChild(el("p", "small chat-conflict-precise", ztT("Precise la pregunta: nombre ") +
      ztT("completo o IP de cada equipo, o el número de una alarma con #.")));
    actionButton(area, ztT("Cerrar"), "linkbtn chat-conflict-cancel", hideNeeds);
    area.hidden = false;
  }
  function paintPending() {
    var pending = state.pending;
    if (!pending || String(pending.node_id) !== box.getAttribute("data-node-id")) { return; }
    var area = byId("chat-needs");
    area.replaceChildren(el("p", "chat-conflict-title", ztT("Contexto cambiado a ") +
      deviceWords(pending) + ztT(". Todavía no se abrió ninguna conexión.")));
    notYet(area, pending.goal);
    area.appendChild(el("p", "small", ztT("Usted escribió: «") + pending.question + ztT("».")));
    function forget() { delete state.pending; state.draft = ""; byId("chat-question").value = "";
      save(); }
    confirmButton(area, {id: pending.node_id, name: pending.name, ip: pending.ip}, pending.goal,
      pending.question, forget);
    actionButton(area, ztT("Cancelar"), "linkbtn chat-conflict-cancel", function () {
      forget(); hideNeeds(); });
    area.hidden = false;
  }

  function paintNeeds(body, data) {
    var area = byId("chat-needs");
    area.replaceChildren(el("p", "small", ztT("Para responder falta un dato:")));
    var inputs = [];
    var search = document.getElementById("node-search");
    // a long list of devices is searched, not scrolled: the question stays written
    if (explained() && search && data.needs.length === 1 && data.needs[0].field === "node_id" &&
        data.needs[0].options.length > 10) {
      area.appendChild(el("p", "small", data.needs[0].why));
      var find = el("button", "primary", ztT("Buscar el equipo"));
      find.type = "button";
      find.addEventListener("click", function () { search.focus(); });
      area.appendChild(find);
      area.hidden = false;
      return;
    }
    data.needs.forEach(function (need) {
      var label = el("label", null, need.label);
      label.appendChild(el("span", "muted small", need.why));
      if (need.field === "ospf") {
        ["ospf_origin", "ospf_target"].forEach(function (name) {
          var input = el("input");
          input.type = "text";
          input.maxLength = 15;
          input.placeholder = name === "ospf_origin" ? ztT("Origen") : ztT("Destino");
          input.setAttribute("aria-label", input.placeholder + " OSPF");
          label.appendChild(input);
          inputs.push([name, input]);
        });
      } else {
        var select = el("select");
        select.id = "chat-need-" + need.field;
        select.appendChild(el("option", null, ztT("Elija…")));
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
    var go = el("button", "primary", ztT("Responder con este dato"));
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

  function send(body, url, asked) {
    var current = box;
    busy(true, url ? ztT("Diagnosticando; puede tardar…") :
      body.mode === "agent" ? ztT("Consultando al modelo; puede tardar…") : ztT("Consultando…"));
    window.fetch(url || "/api/v1/ai/chat", {
      method: "POST",
      credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-CSRF-Token": current.getAttribute("data-csrf")},
      body: JSON.stringify(body)
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok || !data.status) {
          throw new Error(typeof data.detail === "string" ? data.detail :
            ztT("No se pudo responder (") + response.status + ztT("). Recargue e intente de nuevo."));
        }
        return data;
      });
    }).then(function (data) {
      busy(false);
      if (data.status === "needs") { paintNeeds(body, data); return; }
      if (data.status === "conflict") { paintConflict(body, data); return; }
      if (data.status === "confirm") { paintProposal(body, data); return; }
      hideNeeds();
      state.turns.push({question: asked || body.question, data: data, page: pageScope()});
      state.turns = state.turns.slice(-10);
      state.draft = "";
      byId("chat-question").value = "";
      save();
      paintLog();
      var newest = byId("chat-log").lastElementChild;
      if (explained() && newest) { newest.scrollIntoView({block: "nearest"}); }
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
    byId("chat-reset").addEventListener("click", function () {
      state.turns = []; state.draft = ""; state.analyses = {}; question.value = "";
      delete state.pending;
      save(); paintLog(); paintStored(); hideNeeds();
    });
    byId("chat-form").addEventListener("submit", function (event) {
      event.preventDefault();
      var text = question.value.trim();
      if (text.length < 2 || byId("chat-send").disabled) { return; }
      var body = {question: text, mode: mode.value};
      if (box.getAttribute("data-alert-id")) {
        body.alert_id = Number(box.getAttribute("data-alert-id"));
      } else if (box.getAttribute("data-node-id")) {
        body.node_id = Number(box.getAttribute("data-node-id"));
      } else if (box.getAttribute("data-site-id")) {
        body.site_id = Number(box.getAttribute("data-site-id"));
      }
      var last = shownTurns().slice(-1)[0];
      // a follow-up changes only what it names: send back the last filter of the same page scope
      if (last && last.data.filter && last.page === pageScope()) {
        body.previous = last.data.filter;
      }
      delete state.pending;  // a new question replaces whatever was waiting to be confirmed
      hideNeeds();
      send(body);
    });
    paintLog();
    paintPending();
    var analyzeButton = byId("chat-analyze");
    if (analyzeButton) { analyzeButton.addEventListener("click", analyze); }
    paintStored();
    // «Preguntar a la IA» lands on what happened, with the follow-up right below it
    if (window.location.hash === "#home-chat") {
      var picked = Boolean(box.getAttribute("data-alert-id"));
      box.scrollIntoView({block: picked ? "start" : "nearest"});
      if (picked) { question.focus({preventScroll: true}); }
    }
  }

  // the row already picked: following its link would only scroll, so read the alarm again
  document.addEventListener("click", function (event) {
    var link = event.target.closest ? event.target.closest("a[data-ask]") : null;
    if (link && link.href === window.location.href) {
      event.preventDefault();
      window.location.reload();
    }
  });
  document.addEventListener("htmx:afterSettle", start);
  start();
})();
