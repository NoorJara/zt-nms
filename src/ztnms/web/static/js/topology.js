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
  var graph;
  var layoutNeeded = true;
  var positions = new Map();
  var shell = document.getElementById("topo-shell");
  var canvas = document.getElementById("cy");
  var search = document.getElementById("topo-search");
  if (!shell) { return; }
  var compact = shell.classList.contains("topo-compact");
  var panel = document.getElementById("topo-panel");
  var close = document.getElementById("topo-close");
  var pendingFocus = new URLSearchParams(window.location.search).get("focus");
  var map = canvas.parentElement;
  var returnFocus;
  var STATUS = { up: "Disponible", down: "Caído", warning: "Degradado", unmonitored: "Sin verificar" };

  function setDetailText(text) {
    detail.textContent = "";
    var p = document.createElement("p");
    p.className = "muted";
    p.textContent = text;
    detail.appendChild(p);
  }

  function filteredElements() {
    if (compact) { return graph.elements; }
    var filter = new FormData(form);
    var isolated = filter.has("isolated");
    var hideUnknown = filter.get("vendor") || filter.get("status");
    var managed = new Set(graph.elements.nodes.filter(function (item) {
      return item.data.node_id;
    }).map(function (item) { return item.data.id; }));
    var scope = new Set(graph.elements.nodes.filter(function (item) {
      return item.data.node_id && ["site", "vendor", "status"].every(function (key) {
        return !filter.get(key) || String(item.data[key] || "").toLowerCase() === filter.get(key).toLowerCase();
      });
    }).map(function (item) { return item.data.id; }));
    var edges = graph.elements.edges.filter(function (item) {
      var d = item.data;
      if (!scope.has(d.source) && !scope.has(d.target)) { return false; }
      if (hideUnknown && (!managed.has(d.source) || !managed.has(d.target))) { return false; }
      if (d.kind === "transport") { return !filter.has("hide_transport"); }
      if (d.kind === "descriptor") { return !filter.has("hide_inferred"); }
      if (!d.lldp_active) { return !filter.has("hide_stale"); }
      return !filter.has(d.both_sides ? "hide_confirmed" : "hide_oneway");
    });
    var endpoints = new Set(edges.flatMap(function (item) { return [item.data.source, item.data.target]; }));
    var nodes = graph.elements.nodes.filter(function (item) {
      return endpoints.has(item.data.id) || (isolated && scope.has(item.data.id));
    }).map(function (item) {
      return item.data.node_id && !scope.has(item.data.id)
        ? { data: item.data, classes: item.classes + " context" }
        : item;
    });
    return { nodes: nodes, edges: edges };
  }

  function highlight() {
    var terms = (search ? search.value : "").trim().toLowerCase().split(/\s+/).filter(Boolean);
    var matches = 0;
    cy.batch(function () {
      cy.elements().forEach(function (element) {
        var d = element.data();
        var endpoints = element.isEdge() ? [element.source().data().label, element.target().data().label] : [];
        var text = [d.label, d.mgmt_ip, d.site, d.vendor, d.model, d.status, d.kind,
          d.state, d.source_if, d.target_if].concat(endpoints).join(" ").toLowerCase();
        var match = terms.length > 0 && terms.every(function (term) { return text.includes(term); });
        if (match) { matches += 1; }
        element.toggleClass("search-hit", match);
        element.toggleClass("search-context", terms.length > 0 && !match);
      });
    });
    status.textContent = cy.nodes().length + " nodos · " + cy.edges().length + " enlaces"
      + (terms.length ? " · " + matches + " coincidencias" : "");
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
    var name = compact ? "grid" : form.elements.layout.value || "cose";
    var opts = { name: name, animate: false, padding: 35, fit: true, nodeDimensionsIncludeLabels: true };
    if (name === "cose") { opts.nodeRepulsion = function () { return 9000; }; opts.idealEdgeLength = function () { return 110; }; }
    cy.layout(opts).run();
  }

  function render() {
    var elements = filteredElements();
    var items = elements.nodes.concat(elements.edges);
    var visible = new Set(items.map(function (item) { return item.data.id; }));
    var addedNodes = false;
    document.getElementById("topo-empty").hidden = elements.nodes.length > 0;
    cy.batch(function () {
      var removed = cy.elements().filter(function (element) { return !visible.has(element.id()); });
      removed.nodes().forEach(function (node) { positions.set(node.id(), { ...node.position() }); });
      removed.remove();
      items.forEach(function (item) {
        var existing = cy.getElementById(item.data.id);
        if (existing.length) {
          existing.data(item.data);
          existing.classes(item.classes);
        } else {
          var position = positions.get(item.data.id);
          cy.add(position ? { ...item, position: position } : item);
          addedNodes = addedNodes || Boolean(!item.data.source && !position);
        }
      });
    });
    map.hidden = elements.nodes.length === 0;
    if (compact) {
      renderSummary(elements.nodes);
    } else {
      renderPicker(elements);
    }
    if (layoutNeeded || addedNodes) { layout(); }
    layoutNeeded = false;
    highlight();
    if (!compact) { restoreFocusFromLink(); }
  }

  function topologyLink(id) {
    return "/m/topology/?focus=" + encodeURIComponent(id);
  }

  function renderSummary(nodes) {
    var summary = document.getElementById("topo-summary");
    var managed = nodes.map(function (item) { return item.data; }).filter(function (d) { return d.node_id; });
    var sites = new Set(managed.map(function (d) { return d.site; }).filter(Boolean));
    summary.replaceChildren();
    Array.from(sites).slice(0, 4).forEach(function (site) {
      var link = document.createElement("a");
      link.href = topologyLink("site:" + site);
      link.textContent = site + " · " + managed.filter(function (d) { return d.site === site; }).length;
      summary.append(link);
    });
    managed.slice(0, 4).forEach(function (d) {
      var link = document.createElement("a");
      link.href = topologyLink(d.id);
      link.textContent = d.label + " · " + (STATUS[d.status] || "Sin verificar");
      link.title = [d.label, d.mgmt_ip, d.site].filter(Boolean).join(" · ");
      summary.append(link);
    });
  }

  function renderPicker(elements) {
    var previous = selectedId || picker.value;
    var nodes = new Map(elements.nodes.map(function (item) { return [item.data.id, item.data]; }));
    picker.replaceChildren();
    [
      { label: "Nodos", items: elements.nodes },
      { label: "Enlaces", items: elements.edges }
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
  }

  function restoreFocusFromLink() {
    if (!pendingFocus) { return; }
    var id = pendingFocus;
    pendingFocus = null;
    if (id.startsWith("site:")) {
      form.elements.site.value = id.slice(5);
      document.getElementById("topo-controls").open = true;
    } else {
      form.elements.isolated.checked = true;
    }
    render();
    var element = cy.getElementById(id);
    if (element.length) {
      element.select();
      cy.center(element);
      inspect(element, detailsButton);
    }
  }

  function load() {
    status.textContent = "cargando…";
    fetch("/api/v1/topology/graph?isolated=1", { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (r) { if (!r.ok) { throw new Error("HTTP " + r.status); } return r.json(); })
      .then(function (data) {
        graph = data;
        var knownNodes = new Set(data.elements.nodes.map(function (item) { return item.data.id; }));
        positions.forEach(function (_, id) { if (!knownNodes.has(id)) { positions.delete(id); } });
        if (form) {
          fillSelect(form.elements.site, graph.meta.filters.sites);
          fillSelect(form.elements.vendor, graph.meta.filters.vendors);
        }
        render();
      })
      .catch(function (e) {
        status.textContent = "No se pudo actualizar la topología (" + e.message + "). Recargue la página para reintentar.";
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
    var h = document.createElement("h3"); h.textContent = "Sitio inferido: " + d.label; detail.appendChild(h);
    var p = document.createElement("p"); p.className = "muted";
    p.textContent = "Punto de presencia con varios equipos (o ninguno monitoreado): lo nombran las interfaces de " + (d.seen_by || []).join(", ") + ". Enlaces inferidos por descripción, no por LLDP.";
    detail.appendChild(p);
  }

  function ajax(url, label) {
    setDetailText(label);
    window.htmx.ajax("GET", url, { target: "#detail", swap: "innerHTML" });
  }

  function wireControls() {
    var toolbar = shell.querySelector(".topo-map-tools");
    var full = toolbar.querySelector('[data-topo-action="full"]');
    var center = toolbar.querySelector('[data-topo-action="center"]');
    var navigation = document.getElementById("topo-nav");
    if (!shell.requestFullscreen) { full.hidden = true; }
    toolbar.addEventListener("click", function (event) {
      switch (event.target.dataset.topoAction) {
        case "zoom-in":
        case "zoom-out":
          cy.zoom({
            level: cy.zoom() * (event.target.dataset.topoAction === "zoom-in" ? 1.25 : 0.8),
            renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 }
          });
          break;
        case "fit": cy.fit(undefined, 35); break;
        case "center": cy.center(cy.elements(":selected")); break;
        case "reset": positions.clear(); layout(); break;
        case "full":
          if (document.fullscreenElement === shell) { document.exitFullscreen(); }
          else { shell.requestFullscreen().catch(function () { status.textContent = "Pantalla completa no disponible."; }); }
          break;
      }
    });
    center.disabled = true;
    cy.on("select unselect add remove", function () { center.disabled = !cy.elements(":selected").length; });
    document.addEventListener("fullscreenchange", function () {
      var active = document.fullscreenElement === shell;
      full.setAttribute("aria-pressed", String(active));
      full.textContent = active ? "Salir de pantalla completa" : "Pantalla completa";
    });
    if (navigation) {
      var nav = document.querySelector(".topbar > nav");
      function setNav(collapsed) {
        nav.hidden = collapsed;
        navigation.setAttribute("aria-pressed", String(collapsed));
        navigation.textContent = collapsed ? "Mostrar navegación" : "Contraer navegación";
      }
      navigation.addEventListener("click", function () { setNav(!nav.hidden); });
      document.addEventListener("keydown", function (event) {
        if (!event.defaultPrevented && event.key === "Escape" && nav.hidden && !document.fullscreenElement) { setNav(false); }
      });
    }
  }

  function closePanel() {
    panel.hidden = true;
    detailsButton.setAttribute("aria-expanded", "false");
    if (returnFocus) { returnFocus.focus(); }
  }

  function inspect(element, opener) {
      var d = element.data();
      selectedId = d.id;
      picker.value = d.id;
      returnFocus = opener;
      panel.hidden = false;
      detailsButton.setAttribute("aria-expanded", "true");
      close.focus({ preventScroll: true });
      if (matchMedia("(max-width: 640px)").matches && !document.fullscreenElement) {
        panel.scrollIntoView({ block: "nearest" });
      }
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

  function init() {
    cy = window.cytoscape({
      container: canvas,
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
        { selector: "edge.search-hit", style: { "overlay-color": "#175cd3", "overlay-opacity": 0.22 } },
        { selector: "node.search-hit", style: { "border-color": "#175cd3", "border-width": 4 } },
        { selector: ".search-context", style: { opacity: 0.3 } },
        { selector: ":selected", style: { "border-color": "#175cd3", "border-width": 4, "overlay-opacity": 0.08 } }
      ]
    });
    var tip = document.getElementById("cy-tip");
    cy.on("mouseover", "node, edge", function (evt) {
      var d = evt.target.data();
      var text = evt.target.isNode()
        ? [d.label, d.mgmt_ip, d.site, d.vendor, d.model, d.status].filter(Boolean).join(" · ")
        : [d.tip || d.label, d.kind, d.last_seen].filter(Boolean).join(" · ");
      if (!text) { return; }
      tip.textContent = text;
      tip.style.left = Math.max(8, Math.min(evt.originalEvent.clientX + 12, window.innerWidth - 260)) + "px";
      tip.style.top = Math.max(8, evt.originalEvent.clientY - 52) + "px";
      tip.hidden = false;
    });
    cy.on("mouseout", "node, edge", function () { tip.hidden = true; });
    new ResizeObserver(function () { cy.resize(); }).observe(canvas);
    cy.on("tap", "node, edge", function (evt) {
      if (compact) { window.location.assign(topologyLink(evt.target.id())); }
      else { inspect(evt.target, detailsButton); }
    });
    if (compact) {
      load();
      return;
    }
    close.addEventListener("click", closePanel);
    shell.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !panel.hidden) {
        event.preventDefault();
        closePanel();
      }
    });
    document.getElementById("topo-detail-picker").addEventListener("submit", function (event) {
      event.preventDefault();
      var element = cy.getElementById(picker.value);
      if (!element.length) { return; }
      cy.elements(":selected").unselect();
      element.select();
      inspect(element, detailsButton);
    });
    form.addEventListener("change", function (e) {
      if (e.target.name === "layout") { layout(); }
      else if (graph) { render(); }
    });
    form.addEventListener("submit", function (e) { e.preventDefault(); });
    search.addEventListener("input", highlight);
    wireControls();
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
