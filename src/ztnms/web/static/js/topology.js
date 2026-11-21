/* zt-nms network graph (M5b). Cytoscape.js draws what /api/v1/topology/graph returns; detail panels
 * are HTMX fragments rendered by the server (the live readings reuse the validator). All text from
 * the network goes through textContent: nothing from a device is ever written as HTML. */
(function () {
  "use strict";
  var COLORS = { up: "#1f7a3a", down: "#b42318", warning: "#b7791f", unmonitored: "#667085", external: "#98a2b3" };
  var EDGE = { ok: "#1f7a3a", warn: "#b7791f", degraded: "#e8590c", down: "#b42318", unknown: "#98a2b3", inferred: "#7a5af8" };
  var cy = null;
  var form = document.getElementById("topo-filters");
  var detail = document.getElementById("detail");
  var status = document.getElementById("topo-status");
  var picker = document.getElementById("topo-elements");
  var detailsButton = document.getElementById("topo-details-button");

  var selectedId = "";
  var expand = document.getElementById("topo-expand");

  function setDetailText(text) {
    detail.textContent = "";
    var p = document.createElement("p");
    p.className = "muted";
    p.textContent = text;
    detail.appendChild(p);
  }

  function query() {
    var data = new FormData(form);
    var params = new URLSearchParams();
    data.forEach(function (v, k) { if (v && k !== "layout") { params.append(k, v); } });
    return params.toString();
  }

  function fillSelect(sel, values, current) {
    var keep = current || sel.value;
    while (sel.options.length > 1) { sel.remove(1); }
    values.forEach(function (v) {
      var o = document.createElement("option");
      o.value = v; o.textContent = v;
      if (v === keep) { o.selected = true; }
      sel.appendChild(o);
    });
  }

  function layout() {
    var name = form.elements.layout.value || "cose";
    var opts = { name: name, animate: false, padding: 35, fit: true, nodeDimensionsIncludeLabels: true };
    if (name === "cose") { opts.nodeRepulsion = function () { return 9000; }; opts.idealEdgeLength = function () { return 110; }; }
    cy.layout(opts).run();
  }

  function render(graph) {
    var meta = graph.meta;
    fillSelect(form.elements.site, meta.filters.sites);
    fillSelect(form.elements.vendor, meta.filters.vendors);
    status.textContent = meta.nodes + " nodos · " + meta.edges + " enlaces";
    document.getElementById("topo-empty").hidden = meta.nodes > 0;
    cy.elements().remove();
    cy.add(graph.elements.nodes.concat(graph.elements.edges));
    var previous = selectedId || picker.value;
    var nodes = new Map(graph.elements.nodes.map(function (item) { return [item.data.id, item.data]; }));
    picker.replaceChildren();
    [
      { label: "Nodos", items: graph.elements.nodes },
      { label: "Enlaces", items: graph.elements.edges }
    ].forEach(function (group) {
      if (!group.items.length) { return; }
      var options = document.createElement("optgroup");
      options.label = group.label;
      group.items.forEach(function (item) {
        var d = item.data;
        var label = d.source
          ? nodes.get(d.source).label + " · " + d.label + " · " + nodes.get(d.target).label
          : d.label + (d.mgmt_ip ? " · " + d.mgmt_ip : "");
        options.appendChild(new Option(label, d.id));
      });
      picker.appendChild(options);
    });
    if (Array.from(picker.options).some(function (option) { return option.value === previous; })) {
      picker.value = previous;
      cy.getElementById(previous).select();
    }
    picker.disabled = detailsButton.disabled = !picker.options.length;
    layout();
  }

  function load() {
    status.textContent = "cargando…";
    fetch("/api/v1/topology/graph?" + query(), { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (r) { if (!r.ok) { throw new Error("HTTP " + r.status); } return r.json(); })
      .then(render)
      .catch(function (e) {
        status.textContent = "No se pudo actualizar la topología (" + e.message + "). Cambie un filtro o recargue la página.";
      });
  }

  function externalPanel(d) {
    detail.textContent = "";
    var h = document.createElement("h3"); h.textContent = d.label; detail.appendChild(h);
    var p = document.createElement("p"); p.className = "muted";
    p.textContent = "Vecino LLDP que no está en zt-nms. Chassis " + d.chassis_id + (d.mgmt_ip ? " · IP " + d.mgmt_ip : "") + ". Lo ven: " + (d.seen_by || []).join(", ") + ".";
    detail.appendChild(p);
  }

  function popPanel(d) {
    detail.textContent = "";
    var h = document.createElement("h3"); h.textContent = "POP " + d.label; detail.appendChild(h);
    var p = document.createElement("p"); p.className = "muted";
    p.textContent = "Punto de presencia con varios equipos (o ninguno monitoreado): lo nombran las interfaces de " + (d.seen_by || []).join(", ") + ". Enlaces inferidos por descripción, no por LLDP.";
    detail.appendChild(p);
  }

  function ajax(url, label) {
    setDetailText(label);
    window.htmx.ajax("GET", url, { target: "#detail", swap: "innerHTML" });
  }

  function init() {
    cy = window.cytoscape({
      container: document.getElementById("cy"),
      wheelSensitivity: 0.3,
      minZoom: 0.15, maxZoom: 3,
      style: [
        { selector: "node", style: {
          "background-color": function (n) { return COLORS[n.data("status")] || COLORS.unmonitored; },
          label: "data(label)", color: "#172b38", "font-size": 12, "font-weight": 600,
          "text-wrap": "wrap", "text-max-width": 145, "text-valign": "bottom", "text-margin-y": 6,
          "text-background-color": "#fff", "text-background-opacity": 0.9, "text-background-padding": 2,
          width: 26, height: 26, "border-width": 2, "border-color": "#fff" } },
        { selector: "node.external", style: { shape: "diamond", "background-color": "#fff", "border-color": "#98a2b3", "border-width": 2, "border-style": "dashed" } },
        { selector: "node.external.broken", style: { "border-color": "#b42318", "background-color": "#fee4e2", "border-width": 3 } },
        { selector: "node.pop", style: { shape: "hexagon", "background-color": "#eef4ff", "border-color": "#7a5af8", "border-width": 2, "border-style": "dashed" } },
        { selector: "node.context", style: { opacity: 0.55 } },
        { selector: "node.down", style: { shape: "round-rectangle" } },
        { selector: "edge", style: {
          width: 3, "curve-style": "bezier", "line-color": function (e) { return EDGE[e.data("state")] || EDGE.unknown; },
          "target-arrow-shape": "none" } },
        { selector: "edge.stale", style: { "line-style": "dashed" } },
        { selector: "edge.descriptor", style: { "line-style": "dashed", width: 2, "line-dash-pattern": [4, 4] } },
        { selector: "edge.oneway", style: { "line-style": "dotted" } },
        // Transport layer (M11): dotted, thicker, round dots. The colour is the state's, as always.
        { selector: "edge.transport", style: { "line-style": "dotted", width: 4, "line-cap": "round", "line-dash-pattern": [1, 7] } },
        { selector: "edge.degraded", style: { width: 4 } },
        { selector: "edge.down", style: { width: 6, "line-style": "solid" } },
        { selector: "edge.down.oneway", style: { "line-style": "dotted" } },
        { selector: ":selected", style: { "border-color": "#175cd3", "border-width": 4, "overlay-opacity": 0.08 } }
      ]
    });
    var tip = document.getElementById("cy-tip");
    cy.on("mouseover", "edge", function (evt) {
      var text = evt.target.data("tip");
      if (!tip || !text) { return; }
      tip.textContent = text;  // device-derived text: never HTML
      var box = document.getElementById("cy").getBoundingClientRect();
      tip.style.left = (box.left + window.scrollX + evt.renderedPosition.x + 12) + "px";
      tip.style.top = (box.top + window.scrollY + evt.renderedPosition.y + 12) + "px";
      tip.hidden = false;
    });
    cy.on("mouseout", "edge", function () { if (tip) { tip.hidden = true; } });
    function inspect(element) {
      var d = element.data();
      selectedId = d.id;
      picker.value = d.id;
      if (element.isNode()) {
        if (d.status === "external") { externalPanel(d); return; }
        if (d.status === "pop") { popPanel(d); return; }
        ajax("/m/topology/panel/node/" + d.node_id, "Cargando nodo…");
      } else if (d.kind === "descriptor" || d.kind === "transport") {
        ajax("/m/topology/panel/descriptor/" + d.link_id, "Cargando enlace inferido…");
      } else {
        ajax("/m/topology/panel/link/" + d.neighbour_id, "Cargando enlace…");
      }
    }
    picker.addEventListener("change", function () { selectedId = picker.value; });
    expand.addEventListener("click", function () {
      var expanded = document.getElementById("topo-layout").classList.toggle("topo-expanded");
      expand.setAttribute("aria-pressed", String(expanded));
      expand.textContent = expanded ? "Volver a vista dividida" : "Ampliar detalle";
      cy.resize();
      cy.fit(undefined, 35);
    });
    cy.on("tap", "node, edge", function (evt) { inspect(evt.target); });
    document.getElementById("topo-detail-picker").addEventListener("submit", function (event) {
      event.preventDefault();
      var element = cy.getElementById(picker.value);
      if (!element.length) { return; }
      cy.elements(":selected").unselect();
      element.select();
      inspect(element);
    });
    form.addEventListener("change", function (e) { if (e.target.name === "layout") { layout(); } else { load(); } });
    form.addEventListener("submit", function (e) { e.preventDefault(); load(); });
    document.body.addEventListener("topology-graph-changed", load);
    ["htmx:responseError", "htmx:sendError", "htmx:timeout"].forEach(function (name) {
      document.body.addEventListener(name, function (event) {
        var request = event.detail.elt;
        if (request && request.matches(".topo-live-request")) {
          request.nextElementSibling.textContent = "No se pudo completar la consulta. Reintente.";
        }
      });
    });
    load();
  }

  if (document.readyState === "loading") { document.addEventListener("DOMContentLoaded", init); } else { init(); }
})();
