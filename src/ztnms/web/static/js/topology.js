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
    var opts = { name: name, animate: false, padding: 30, fit: true };
    if (name === "cose") { opts.nodeRepulsion = function () { return 9000; }; opts.idealEdgeLength = function () { return 110; }; }
    cy.layout(opts).run();
  }

  function render(graph) {
    var meta = graph.meta;
    fillSelect(form.elements.site, meta.filters.sites);
    fillSelect(form.elements.vendor, meta.filters.vendors);
    status.textContent = meta.nodes + " nodos · " + meta.edges + " enlaces LLDP";
    document.getElementById("topo-empty").hidden = meta.nodes > 0;
    cy.elements().remove();
    cy.add(graph.elements.nodes.concat(graph.elements.edges));
    layout();
  }

  function load() {
    status.textContent = "cargando…";
    fetch("/api/v1/topology/graph?" + query(), { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (r) { if (!r.ok) { throw new Error("HTTP " + r.status); } return r.json(); })
      .then(render)
      .catch(function (e) { status.textContent = "No se pudo cargar el grafo: " + e.message; });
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
          label: "data(label)", color: "#344054", "font-size": 11, "text-valign": "bottom", "text-margin-y": 4,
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
    cy.on("tap", "node", function (evt) {
      var d = evt.target.data();
      if (d.status === "external") { externalPanel(d); return; }
      if (d.status === "pop") { popPanel(d); return; }
      ajax("/m/topology/panel/node/" + d.node_id, "Cargando nodo…");
    });
    cy.on("tap", "edge", function (evt) {
      if (evt.target.data("kind") === "descriptor" || evt.target.data("kind") === "transport") {
        ajax("/m/topology/panel/descriptor/" + evt.target.data("link_id"), "Cargando enlace inferido…");
        return;
      }
      ajax("/m/topology/panel/link/" + evt.target.data("neighbour_id"), "Leyendo el enlace en vivo (SNMP, unos segundos)…");
    });
    form.addEventListener("change", function (e) { if (e.target.name === "layout") { layout(); } else { load(); } });
    form.addEventListener("submit", function (e) { e.preventDefault(); load(); });
    load();
  }

  if (document.readyState === "loading") { document.addEventListener("DOMContentLoaded", init); } else { init(); }
})();
