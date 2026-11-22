/* zt-nms network graph (M5b). Cytoscape.js draws what /api/v1/topology/graph returns; detail panels
 * are HTMX fragments rendered by the server (the live readings reuse the validator). All text from
 * the network goes through textContent: nothing from a device is ever written as HTML. */
(function () {
  "use strict";
  var RINGS = { up: "#219362", down: "#d04d54", warning: "#c88624", closed: "#718da8", unknown: "#a0a9b8" };
  var ROOT = "view:network";
  var MARKERS = {
    root: { color: "#21596e", size: 49, glyph: "scope" },
    site: { color: "#219a95", size: 44 },
    provider_edge: { color: "#8052c9", size: 43, glyph: "router" },
    core_router: { color: "#8052c9", size: 43, glyph: "router" },
    site_gateway: { color: "#347ac6", size: 37, glyph: "router" },
    aggregation_extension: { color: "#d87837", size: 37, glyph: "switch" },
    access_extension: { color: "#347ac6", size: 36, glyph: "switch" },
    radio: { color: "#ce608c", size: 39 },
    external: { color: "#8893a4", size: 34 },
    inferred: { color: "#8893a4", size: 34, glyph: "site" },
    server: { color: "#268eaf", size: 39 },
    unknown: { color: "#757f90", size: 39 }
  };
  var markerCache = new Map();
  var symbols = new Map();
  var EDGE = { ok: "#26839a", warn: "#a36d20", degraded: "#c75a23", down: "#c34047", unknown: "#7b8ba1", inferred: "#7456b3" };
  var cy = null;
  var form = document.getElementById("topo-filters");
  var detail = document.getElementById("detail");
  var status = document.getElementById("topo-status");
  var picker = document.getElementById("topo-elements");
  var detailsButton = document.getElementById("topo-details-button");


  var selectedId = "";
  var graph;
  var fetching = false;
  var layoutNeeded = true;
  var positions = new Map();
  var shell = document.getElementById("topo-shell");
  var canvas = document.getElementById("cy");
  var search = document.getElementById("topo-search");
  if (!shell) { return; }
  var narrowMap = window.matchMedia("(max-width: 640px)");
  var panel = document.getElementById("topo-panel");
  var close = document.getElementById("topo-close");
  var evidence = document.getElementById("topo-selection-evidence");
  var contextTabs = document.getElementById("topo-context-tabs");
  var contextPrompt = document.getElementById("topo-context-prompt");
  var toolbar = document.getElementById("topo-toolbar");
  var centerControl = toolbar && toolbar.querySelector('[data-topo-action="center"]');
  var empty = document.getElementById("topo-empty");
  var filterEmpty = document.getElementById("topo-filter-empty");
  var pendingFocus = new URLSearchParams(window.location.search).get("focus");
  var map = canvas.parentElement;
  var returnFocus;
  var pickerMenu = document.getElementById("topo-picker-menu");
  var expandedSites = new Set();
  var impactId = "";
  var siteCards = new Map();
  var searchable = new Map();
  var visibleNodes = 0;
  var visibleLinks = 0;
  var impact = document.getElementById("topo-impact");
  var STATUS = { up: "Disponible", down: "Caído", warning: "Degradado", unmonitored: "Sin verificar" };

  function setDetailText(text, role) {
    detail.textContent = "";
    contextTabs.replaceChildren();
    var p = document.createElement("p");
    p.className = "muted";
    if (role) { p.setAttribute("role", role); }
    p.textContent = text;
    detail.appendChild(p);
  }

  function filteredElements() {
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

  function siteKey(d) { return d.site_id ? "site:" + d.site_id : ""; }

  function summarizeSites(nodes) {
    var sites = new Map();
    nodes.forEach(function (item) {
      var d = item.data;
      var key = siteKey(d);
      if (!key) { return; }
      if (!sites.has(key)) {
        sites.set(key, { id: key, label: d.location_name || d.site, location_type: d.location_type, members: [], alerts: {}, checked_at: null });
      }
      var site = sites.get(key);
      site.members.push(d);
      if (d.checked_at && (!site.checked_at || d.checked_at > site.checked_at)) {
        site.checked_at = d.checked_at;
      }
      Object.entries(d.alerts || {}).forEach(function ([severity, count]) {
        site.alerts[severity] = (site.alerts[severity] || 0) + count;
      });
    });
    sites.forEach(function (site) {
      var verified = site.members.filter(function (d) { return d.checked_at && d.status !== "unmonitored"; });
      var down = verified.filter(function (d) { return d.status === "down"; }).length;
      var warning = verified.some(function (d) { return d.status === "warning"; });
      var total = down && down === site.members.length;
      site.status = total ? "down" : down || warning ? "warning" : verified.length ? "up" : "unmonitored";
      site.condition = total ? "Afectación total"
        : down ? "Afectación parcial confirmada"
          : (STATUS[site.status] || "Sin verificar");
      site.verified = verified.length;
      site.alertCount = Object.values(site.alerts).reduce(function (total, count) { return total + count; }, 0);
      site.mapLabel = shortLabel(site.label, 18) + " · " + site.members.length;
    });
    return sites;
  }

  function layerName(d) {
    if (d.kind === "site") { return "Agrupación de inventario"; }
    if (d.kind !== "lldp") { return d.kind === "transport" ? "Transporte" : "Inferido"; }
    if (!d.lldp_active) { return "LLDP perdido"; }
    return d.both_sides ? "LLDP confirmado" : "LLDP unilateral";
  }

  function project(elements) {
    var representatives = new Map();
    var membership = [];
    var nodes = elements.nodes.filter(function (item) {
      var key = siteKey(item.data);
      if (!key) { return true; }
      if (expandedSites.has(key)) {
        membership.push({
          data: { id: "membership:" + item.data.id, source: key, target: item.data.id,
            label: "Pertenece al sitio", kind: "site" },
          classes: "membership"
        });
        return true;
      }
      representatives.set(item.data.id, key);
      return false;
    });
    siteCards.forEach(function (site, key) {
      var expanded = expandedSites.has(key);
      nodes.push({
        data: { ...site, mapLabel: site.mapLabel + (expanded ? " −" : " +") },
        classes: "site-group" + (site.alertCount ? " has-alerts" : "")
      });
    });
    var bundled = new Map();
    var edges = elements.edges.filter(function (item) {
      var d = item.data;
      var source = representatives.get(d.source) || d.source;
      var target = representatives.get(d.target) || d.target;
      if (source === d.source && target === d.target) { return true; }
      if (source === target) { return false; }
      var pair = [source, target].sort();
      var key = JSON.stringify([pair, layerName(d), d.state]);
      if (!bundled.has(key)) {
        bundled.set(key, { data: {
          id: "group:" + key, source: pair[0], target: pair[1],
          state: d.state, label: layerName(d), members: []
        }, classes: item.classes + " bundled" });
      }
      bundled.get(key).data.members.push(d);
      return false;
    });
    if (nodes.length) {
      nodes.unshift({
        data: { id: ROOT, label: "Red", kind: "visual-root" },
        classes: "visual-root",
        selectable: false
      });
      siteCards.forEach(function (site) {
        membership.push({
          data: { id: "scope:" + site.id, source: ROOT, target: site.id,
            label: "Sitio en la vista", kind: "site" },
          classes: "membership scope-branch",
          selectable: false
        });
      });
    }
    var drawEdges = edges.concat(Array.from(bundled.values()), membership).map(function (item) { return { ...item }; });
    var parallels = new Map();
    drawEdges.forEach(function (item) {
      var d = item.data;
      var key = JSON.stringify([d.source, d.target].sort());
      if (!parallels.has(key)) { parallels.set(key, []); }
      parallels.get(key).push(item);
    });
    parallels.forEach(function (pair) {
      pair.sort(function (a, b) { return a.data.id.localeCompare(b.data.id); });
      pair.forEach(function (item, index) {
        item.data = {
          ...item.data,
          parallelOffset: (index - (pair.length - 1) / 2) * 26
        };
      });
    });
    return { nodes: nodes, edges: drawEdges };
  }

  function brief(d) {
    if (d.id === ROOT) { return "Red · Agrupación visual de los sitios en esta vista"; }
    if (d.id.startsWith("site:")) {
      return [d.label, d.location_type, d.condition, d.members.length + " nodos", d.alertCount + " alertas abiertas",
        d.verified + " con comprobación", dateLabel(d.checked_at)].join(" · ");
    }
    return [d.label, d.mgmt_ip, d.functional_label,
      "Ubicación: " + (d.location_name ? [d.location_name, d.location_type].filter(Boolean).join(" / ") : "Sin registrar"),
      d.role_source_label ? "Fuente: " + d.role_source_label : "", d.role_evidence,
      d.vendor, d.model, STATUS[d.status],
      d.collection_closed ? "Fuera de horario de métricas programadas" : "",
      d.node_id ? (d.sample_at ? "Última muestra: " + dateLabel(d.sample_at) : "Sin muestras") : "",
      d.alerts && Object.entries(d.alerts).map(function ([severity, n]) { return severity + " " + n; }).join(", ")
    ].filter(Boolean).join(" · ");
  }

  function dateLabel(value) {
    return value ? new Date(value).toLocaleString() : "Sin fecha registrada";
  }

  function searchText(d) {
    return [d.label, d.mgmt_ip, d.site, d.vendor, d.model, d.family, d.tipo, d.role,
      d.status, STATUS[d.status], d.kind, d.state, d.source_if, d.target_if,
      d.source ? layerName(d) : "", d.alerts ? Object.keys(d.alerts).join(" ") : "",
      d.collection_closed ? "fuera de horario" : ""].join(" ").toLowerCase();
  }

  function highlight() {
    var terms = (search ? search.value : "").trim().toLowerCase().split(/\s+/).filter(Boolean);
    var matches = 0;
    cy.batch(function () {
      cy.elements().forEach(function (element) {
        var d = element.data();
        var candidates = d.members ? d.members.map(searchText) : [];
        candidates.push(searchText(d));
        if (element.isEdge()) { candidates.push(searchText(element.source().data()) + " " + searchText(element.target().data())); }
        var match = terms.length > 0 && candidates.some(function (text) {
          return terms.every(function (term) { return text.includes(term); });
        });
        if (match) { matches += 1; }
        element.toggleClass("search-hit", match);
        element.toggleClass("search-context", terms.length > 0 && !match);
      });
    });
    status.textContent = visibleNodes + " nodos · " + visibleLinks + " enlaces guardados · "
      + cy.edges().not(".membership").length + " enlaces visibles"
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
    var name = form.elements.layout.value || "breadthfirst";
    var opts = { name: name, animate: false, fit: false, nodeDimensionsIncludeLabels: true };
    if (name === "breadthfirst") {
      var roots = cy.collection();
      cy.elements().components().forEach(function (component) {
        var candidates = component.nodes().toArray();
        candidates.sort(function (a, b) {
          return rank(b) - rank(a) || b.degree() - a.degree() || a.id().localeCompare(b.id());
        });
        if (candidates.length) { roots = roots.union(candidates[0]); }
      });
      opts.roots = roots;
      opts.directed = false;
      opts.spacingFactor = 1.18;
    }
    if (name === "cose") { opts.nodeRepulsion = function () { return 9000; }; opts.idealEdgeLength = function () { return 110; }; }
    cy.layout(opts).run();
    if (name === "breadthfirst") { spaceLevels(); }
    else { map.style.removeProperty("--topo-map-height"); }
    routeEdges();
    fitMap();
  }

  function spaceLevels() {
    var levels = new Map();
    cy.nodes().forEach(function (node) {
      var y = Math.round(node.position("y"));
      if (!levels.has(y)) { levels.set(y, []); }
      levels.get(y).push(node);
    });
    var perRow = narrowMap.matches ? 2 : Math.max(2, Math.floor((cy.width() - 80) / 145));
    var gapX = narrowMap.matches ? 150 : cy.nodes().length <= 12 ? 210 : 154;
    var gapY = 96;
    var row = 0;
    cy.batch(function () {
      Array.from(levels.keys()).sort(function (a, b) { return a - b; }).forEach(function (y) {
        function anchor(node) {
          var parent = cy.getElementById(siteKey(node.data()) || "");
          if (parent.length) { return parent.position("x"); }
          if (node.data("status") === "external") {
            var neighbour = node.neighborhood("node").first();
            if (neighbour.length) { return neighbour.position("x"); }
          }
          return node.position("x");
        }
        var nodes = levels.get(y).sort(function (a, b) { return anchor(a) - anchor(b); });
        nodes.forEach(function (node, i) {
          var inRow = Math.min(perRow, nodes.length - perRow * Math.floor(i / perRow));
          node.position({
            x: ((i % perRow) - (inRow - 1) / 2) * gapX,
            y: (row + Math.floor(i / perRow)) * gapY
          });
        });
        row += Math.ceil(nodes.length / perRow);
      });
    });
    map.style.setProperty("--topo-map-height", Math.min(800, 130 + row * 66) + "px");
    cy.resize();
  }

  function routeEdges() {
    cy.batch(function () {
      cy.edges().forEach(function (edge) {
        var forward = edge.data("source") < edge.data("target");
        var from = (forward ? edge.source() : edge.target()).position();
        var to = (forward ? edge.target() : edge.source()).position();
        var dx = to.x - from.x;
        var dy = to.y - from.y;
        var bend = 0;
        if (Math.abs(dy) < 12 && Math.abs(dx) > 260) {
          bend = Math.sign(dx) * 98;
        } else if (Math.abs(dx) > 30) {
          bend = Math.sign(dx * dy) * Math.min(22, Math.abs(dx) / 7);
        }
        if (edge.hasClass("membership")) { bend *= 0.55; }
        edge.data("curve", (bend + edge.data("parallelOffset")) * (forward ? 1 : -1));
      });
    });
  }

  function fitMap() {
    if (!cy.nodes().length || !cy.width() || !cy.height()) { return; }
    if (form.elements.layout.value !== "breadthfirst") {
      cy.fit(undefined, 64);
      return;
    }
    var bounds = cy.elements().boundingBox();
    var top = 24;
    var side = narrowMap.matches ? 22 : 44;
    var zoom = Math.max(cy.minZoom(), Math.min(1.22,
      (cy.width() - side * 2) / Math.max(bounds.w, 1),
      (cy.height() - top * 2) / Math.max(bounds.h, 1)));
    cy.viewport({
      zoom: zoom,
      pan: { x: cy.width() / 2 - (bounds.x1 + bounds.w / 2) * zoom,
        y: cy.height() / 2 - (bounds.y1 + bounds.h / 2) * zoom }
    });
  }

  function rank(node) {
    if (node.id() === ROOT) { return 5; }
    if (node.id() === selectedId) { return 4; }
    if (node.hasClass("site-group")) { return 3; }
    if (["provider_edge", "core_router"].includes(node.data("functional_role"))) { return 2; }
    return node.data("node_id") ? 1 : 0;
  }

  function shortLabel(value, limit) {
    return value.length > limit ? value.slice(0, limit - 1) + "…" : value;
  }

  function render() {
    var elements = filteredElements();
    visibleNodes = elements.nodes.length;
    visibleLinks = elements.edges.length;
    var visibleSites = new Set(elements.nodes.map(function (item) { return siteKey(item.data); }));
    siteCards = new Map(Array.from(summarizeSites(graph.elements.nodes)).filter(function ([key]) {
      return visibleSites.has(key);
    }));
    elements.nodes = elements.nodes.map(function (item) {
      return Object.keys(item.data.alerts || {}).length
        ? { ...item, classes: item.classes + " has-alerts" } : item;
    });
    searchable = new Map(elements.nodes.concat(elements.edges).map(function (item) { return [item.data.id, item.data]; }));
    var projection = project(elements);
    var items = projection.nodes.concat(projection.edges);
    if (projection.nodes.length) { layoutNeeded = layoutNeeded || !cy.getElementById(ROOT).length; }
    var visible = new Set(items.map(function (item) { return item.data.id; }));
    var memberPositions = new Map();
    expandedSites.forEach(function (key) {
      var group = cy.getElementById(key);
      if (!group.length || !siteCards.has(key)) { return; }
      var anchor = group.position();
      siteCards.get(key).members.forEach(function (d, index) {
        memberPositions.set(d.id, {
          x: anchor.x + (index % 7 - 3) * 105,
          y: anchor.y + (Math.floor(index / 7) + 1) * 85
        });
      });
    });
    var nodeCountChanged = cy.nodes().length !== projection.nodes.length;
    var addedNodes = false;
    var hasInventory = graph.elements.nodes.some(function (item) { return item.data.node_id; });
    shell.classList.toggle("topo-no-results", !visibleNodes);
    empty.hidden = hasInventory;
    toolbar.hidden = !hasInventory;
    filterEmpty.hidden = !hasInventory || Boolean(visibleNodes);
    if (hasInventory && !visibleNodes) {
      var focusInPopover = toolbar.contains(document.activeElement);
      toolbar.querySelectorAll(".topo-popover[open]").forEach(function (menu) { menu.open = false; });
      if (focusInPopover) { document.getElementById("topo-clear-filters").focus(); }
    }
    if (!visible.has(selectedId) && !searchable.has(selectedId)) {
      selectedId = "";
      if (!panel.hidden) { closePanel(false); }
    }
    contextPrompt.hidden = !visibleNodes || !panel.hidden;
    document.getElementById("topo-edge-keys").hidden = !visibleNodes;
    toolbar.querySelectorAll('[data-topo-action]:not([data-topo-action="full"])').forEach(function (button) {
      button.disabled = !visibleNodes || (button.dataset.topoAction === "center" && !selectedId);
    });
    toolbar.querySelector('[data-topo-action="full"]').disabled =
      !visibleNodes && document.fullscreenElement !== shell;
    document.getElementById("topo-controls").classList.toggle("filters-active",
      ["site", "vendor", "status"].some(function (name) { return Boolean(form.elements[name].value); }) ||
      form.elements.layout.value !== "breadthfirst");
    document.getElementById("topo-layers").classList.toggle("filters-active",
      Array.from(form.querySelectorAll('input[type="checkbox"]')).some(function (input) {
        return input.checked !== input.defaultChecked;
      }));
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
          var position = positions.get(item.data.id) || memberPositions.get(item.data.id);
          cy.add(position ? { ...item, position: position } : item);
          addedNodes = addedNodes || Boolean(!item.data.source && !position);
        }
      });
    });
    renderPicker(elements, projection);
    if (layoutNeeded || nodeCountChanged || addedNodes || memberPositions.size) { layout(); }
    else { routeEdges(); }
    layoutNeeded = false;
    highlight();
    drawImpact();
    markSelection();
    restoreFocusFromLink();
  }

  function renderPicker(elements, projection) {
    var previous = selectedId || picker.value;
    var nodes = new Map(projection.nodes.map(function (item) { return [item.data.id, item.data]; }));
    picker.replaceChildren(new Option("Seleccionar…", ""));
    [
      { label: "Sitios", items: Array.from(siteCards.values()).map(function (data) { return { data: data }; }) },
      { label: "Nodos", items: elements.nodes },
      { label: "Enlaces", items: elements.edges },
      { label: "Enlaces resumidos", items: projection.edges.filter(function (item) { return item.data.members; }) }
    ].forEach(function (group) {
      if (!group.items.length) { return; }
      var options = document.createElement("optgroup");
      options.label = group.label;
      group.items.forEach(function (item) {
        var d = item.data;
        var label = d.source
          ? (nodes.get(d.source) || searchable.get(d.source)).label + " · " + d.label + " · "
            + (nodes.get(d.target) || searchable.get(d.target)).label
          : (d.mapLabel || d.label) + (d.mgmt_ip ? " · " + d.mgmt_ip : "");
        options.appendChild(new Option(label, d.id));
      });
      picker.appendChild(options);
    });
    if (Array.from(picker.options).some(function (option) { return option.value === previous; })) {
      picker.value = previous;
    }
    picker.disabled = picker.options.length <= 1;
    detailsButton.disabled = !picker.value;
  }

  function restoreFocusFromLink() {
    if (!pendingFocus) { return; }
    var id = pendingFocus;
    pendingFocus = null;
    var element = reveal(id);
    if (element.length) {
      cy.center(element);
      inspect(element, pickerMenu.querySelector("summary"));
    }
  }

  function load() {
    if (fetching) { return; }
    fetching = true;
    if (!graph) { status.textContent = "cargando…"; }
    fetch("/api/v1/topology/graph?isolated=1&view=map", { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (r) { if (!r.ok) { throw new Error("HTTP " + r.status); } return r.json(); })
      .then(function (data) {
        if (!graph && data.elements.nodes.length <= 12 && !pendingFocus) {
          data.elements.nodes.map(function (item) { return siteKey(item.data); })
            .filter(Boolean).forEach(function (key) { expandedSites.add(key); });
        }
        graph = data;
        var knownNodes = new Set(data.elements.nodes.map(function (item) { return item.data.id; }));
        positions.forEach(function (_, id) { if (!knownNodes.has(id) && !id.startsWith("site:")) { positions.delete(id); } });
        if (form) {
          fillSelect(form.elements.site, graph.meta.filters.sites);
          fillSelect(form.elements.vendor, graph.meta.filters.vendors);
        }
        render();
        shell.classList.add("topo-ready");
      })
      .catch(function (e) {
        status.textContent = "No se pudo actualizar la topología (" + e.message + "). Recargue la página para reintentar.";
      }).finally(function () { fetching = false; });
  }

  function externalPanel(d) {
    detail.textContent = "";
    var h = document.createElement("h3"); h.textContent = d.label; detail.appendChild(h);
    var p = document.createElement("p"); p.className = "muted";
    p.textContent = "Vecino LLDP que no está en zt-nms. Chassis " + d.chassis_id + (d.mgmt_ip ? " · IP " + d.mgmt_ip : "") + ". Lo ven: " + (d.seen_by || []).join(", ") + ". " + brief(d);
    detail.appendChild(p);
  }

  function popPanel(d) {
    detail.textContent = "";
    var h = document.createElement("h3"); h.textContent = "Sitio inferido: " + d.label; detail.appendChild(h);
    var p = document.createElement("p"); p.className = "muted";
    p.textContent = "Punto de presencia con varios equipos (o ninguno monitoreado): lo nombran las interfaces de " + (d.seen_by || []).join(", ") + ". Enlaces inferidos por descripción, no por LLDP.";
    detail.appendChild(p);
  }

  var detailVersion = 0;

  function ajax(url, label, version) {
    setDetailText(label, "status");
    bindContext();
    fetch(url, { redirect: "error" }).then(function (response) {
      if (!response.ok) { throw new Error("HTTP " + response.status); }
      return response.text();
    }).then(function (html) {
      if (version !== detailVersion) { return; }
      detail.innerHTML = html;
      bindContext();
      window.htmx.process(detail);
    }).catch(function (error) {
      if (version !== detailVersion) { return; }
      setDetailText("No se pudo cargar el detalle (" + error.message + "). Seleccione el elemento otra vez.", "alert");
      bindContext();
    });
  }

  function wireControls() {
    var toolbar = document.getElementById("topo-layout");
    var full = toolbar.querySelector('[data-topo-action="full"]');
    if (!shell.requestFullscreen) { full.hidden = true; }
    toolbar.addEventListener("click", function (event) {
      var control = event.target.closest("[data-topo-action]");
      if (!control) { return; }
      switch (control.dataset.topoAction) {
        case "zoom-in":
        case "zoom-out":
          cy.zoom({
            level: cy.zoom() * (control.dataset.topoAction === "zoom-in" ? 1.25 : 0.8),
            renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 }
          });
          break;
        case "fit": fitMap(); break;
        case "center": cy.center(cy.getElementById(selectedId)); break;
        case "reset": positions.clear(); layout(); break;
        case "full":
          if (document.fullscreenElement === shell) { document.exitFullscreen(); }
          else { shell.requestFullscreen().catch(function () { status.textContent = "Pantalla completa no disponible."; }); }
          break;
      }
    });
    document.addEventListener("fullscreenchange", function () {
      var active = document.fullscreenElement === shell;
      full.setAttribute("aria-pressed", String(active));
      var label = active ? "Salir de pantalla completa" : "Pantalla completa";
      full.setAttribute("aria-label", label);
      full.title = label;
      full.disabled = !active && !visibleNodes;
      cy.resize();
      routeEdges();
      fitMap();
    });
  }

  function reveal(id) {
    var data = searchable.get(id);
    if (data && !cy.getElementById(id).length) {
      var keys = data.source
        ? [searchable.get(data.source), searchable.get(data.target)].map(siteKey)
        : [siteKey(data)];
      keys.filter(Boolean).forEach(function (key) { expandedSites.add(key); });
      render();
      fitMap();
    }
    return cy.getElementById(id);
  }

  function drawImpact() {
    if (!impact) { return; }
    var subject = cy.getElementById(impactId);
    var related = subject.isEdge() ? subject.connectedNodes().union(subject) : subject.closedNeighborhood();
    var site = subject.isNode() && subject.length ? subject.data("site_id") : null;
    if (site) { related = related.union(cy.getElementById("site:" + site)); }
    cy.elements().toggleClass("impact-context", subject.length > 0);
    related.removeClass("impact-context");
    impact.setAttribute("aria-pressed", String(subject.length > 0));
    impact.textContent = subject.length ? "Quitar enfoque" : "Enfocar impacto";
    impact.disabled = !selectedId;
  }

  function inspectSite(d) {
    setDetailText(brief(d));
    var summary = document.createElement("p");
    summary.textContent = "Disponibilidad guardada del chequeo del NMS · " +
      (Object.entries(d.alerts).map(function ([severity, n]) { return severity + " " + n; }).join(", ") || "Sin alertas abiertas");
    var toggle = document.createElement("button");
    toggle.type = "button";
    toggle.textContent = expandedSites.has(d.id) ? "Contraer sitio" : "Expandir sitio";
    toggle.addEventListener("click", function () {
      if (!expandedSites.delete(d.id)) { expandedSites.add(d.id); }
      render();
      inspectSite(d);
      bindContext();
      detail.querySelector("button").focus();
    });
    detail.append(summary, toggle);
  }

  function inspectBundle(d, opener) {
    setDetailText(d.label + " · " + d.members.length + " enlaces guardados");
    var list = document.createElement("ul");
    d.members.forEach(function (link) {
      var item = document.createElement("li");
      var button = document.createElement("button");
      button.type = "button";
      button.textContent = searchable.get(link.source).label + " · " + link.label + " · " + searchable.get(link.target).label;
      button.addEventListener("click", function () { inspect(reveal(link.id), opener); });
      item.append(button);
      list.append(item);
    });
    detail.append(list);
  }

  function bindContext() {
    contextTabs.replaceChildren();
    var data = searchable.get(selectedId) || {};
    var sample = detail.querySelector("[data-node-sample]");
    if (sample) { sample.textContent = data.sample_at ? "Última muestra: " + dateLabel(data.sample_at) : "Sin muestras"; }
    var alerts = detail.querySelector("[data-node-alerts]");
    if (alerts) {
      var counts = Object.entries(data.alerts || {});
      if (counts.length) {
        alerts.textContent = counts.map(function ([severity, count]) { return severity + ": " + count; }).join(" · ");
        alerts.hidden = false;
      } else { alerts.remove(); }
    }
    var sections = Array.from(detail.querySelectorAll("[data-context]"));
    if (!sections.length && detail.textContent.trim()) {
      var summary = document.createElement("section");
      summary.dataset.context = "Resumen";
      summary.append(...detail.childNodes);
      detail.append(summary);
      sections.push(summary);
    }
    contextTabs.hidden = sections.length === 0;
    if (!sections.length) { return; }
    var contextOrder = ["Resumen", "Capacidades", "Interfaces", "Alertas", "LLDP", "Datos"];
    sections.sort(function (a, b) {
      return contextOrder.indexOf(a.dataset.context) - contextOrder.indexOf(b.dataset.context);
    });
    var tabs = sections.map(function (section, i) {
      var button = document.createElement("button");
      button.type = "button";
      button.id = "topo-tab-" + i;
      var tabIcon = { Resumen: "list", Capacidades: "inventory", Interfaces: "interfaces",
        Alertas: "alerts", LLDP: "terminal", Datos: "monitor" }[section.dataset.context];
      if (tabIcon) {
        var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        var use = document.createElementNS("http://www.w3.org/2000/svg", "use");
        svg.setAttribute("class", "app-icon");
        svg.setAttribute("aria-hidden", "true");
        svg.setAttribute("viewBox", "0 0 24 24");
        svg.setAttribute("fill", "none");
        svg.setAttribute("stroke", "currentColor");
        svg.setAttribute("stroke-width", "2");
        use.setAttribute("href", "/static/vendor/tabler/icons.svg#" + tabIcon);
        svg.append(use);
        button.append(svg);
      }
      button.append(document.createTextNode(section.dataset.context));
      button.setAttribute("role", "tab");
      section.id = "topo-tab-content-" + i;
      button.setAttribute("aria-controls", section.id);
      section.setAttribute("role", "tabpanel");
      section.setAttribute("aria-labelledby", button.id);
      contextTabs.append(button);
      return button;
    });
    function activate(index, focus) {
      tabs.forEach(function (button, i) {
        button.setAttribute("aria-selected", String(i === index));
        button.tabIndex = i === index ? 0 : -1;
        sections[i].hidden = i !== index;
      });
      if (focus) { tabs[index].focus(); }
    }
    tabs.forEach(function (button, index) {
      button.addEventListener("click", function () { activate(index, false); });
      button.addEventListener("keydown", function (event) {
        var offset = event.key === "ArrowLeft" ? -1 : event.key === "ArrowRight" ? 1 : 0;
        if (!offset) { return; }
        event.preventDefault();
        activate((index + offset + tabs.length) % tabs.length, true);
      });
    });
    activate(0, false);
  }

  function closePanel(restoreFocus) {
    detailVersion++;
    selectedId = "";
    impactId = "";
    panel.hidden = true;
    contextPrompt.hidden = !visibleNodes;
    markSelection();
    drawImpact();
    picker.value = "";
    detailsButton.disabled = true;
    detailsButton.setAttribute("aria-expanded", "false");
    if (restoreFocus !== false && returnFocus) { returnFocus.focus(); }
  }

  function markSelection() {
    cy.elements().removeClass("detail-selected selection-context");
    var element = cy.getElementById(selectedId);
    centerControl.disabled = !element.length;
    if (element.length) {
      element.addClass("detail-selected");
      emphasize(element, "selection-context");
    }
  }

  function inspect(element, opener) {
    if (!element.length) { return; }
    var version = ++detailVersion;
    var d = element.data();
    selectedId = d.id;
    picker.value = d.id;
    detailsButton.disabled = !picker.value;
    drawImpact();
    returnFocus = opener;
    panel.hidden = false;
    document.getElementById("topo-detail-title").textContent =
      d.source ? (d.members ? "Enlaces resumidos" : layerName(d)) : d.label;
    contextPrompt.hidden = true;
    contextTabs.replaceChildren();
    contextTabs.hidden = true;
    markSelection();
    evidence.hidden = !d.node_id && !d.source;
    evidence.textContent = d.source
      ? [element.source().data("label"), d.label, element.target().data("label")].join(" · ")
      : d.node_id ? brief(d) : "";
    detailsButton.setAttribute("aria-expanded", "true");
    close.focus({ preventScroll: true });
    if (narrowMap.matches || document.fullscreenElement === shell) {
      panel.scrollIntoView({ block: "nearest" });
    }
    if (element.isNode()) {
      if (d.id.startsWith("site:")) { inspectSite(d); bindContext(); return; }
      if (d.status === "external") { externalPanel(d); bindContext(); return; }
      if (d.status === "pop") { popPanel(d); bindContext(); return; }
      ajax("/m/topology/panel/node/" + d.node_id, "Cargando nodo…", version);
    } else if (d.members) {
      inspectBundle(d, opener);
      bindContext();
    } else if (d.kind === "descriptor" || d.kind === "transport") {
      ajax("/m/topology/panel/descriptor/" + d.link_id, "Cargando enlace inferido…", version);
    } else {
      ajax("/m/topology/panel/link/" + d.neighbour_id, "Cargando enlace…", version);
    }
  }

  function emphasize(element, className) {
    var neighbours = element.isNode() ? element.closedNeighborhood()
      : element.connectedNodes().union(element);
    cy.batch(function () {
      cy.elements().addClass(className);
      neighbours.removeClass(className);
    });
  }

  function markerType(d) {
    if (d.id === ROOT) { return "root"; }
    if (d.id.startsWith("site:")) { return "site"; }
    if (d.status === "pop") { return "inferred"; }
    return Object.hasOwn(MARKERS, d.functional_role) ? d.functional_role : "unknown";
  }

  function markerSize(node) {
    return MARKERS[markerType(node.data())].size;
  }

  function marker(node) {
    var d = node.data();
    var type = markerType(d);
    var spec = MARKERS[type];
    var alerts = Math.min(100, Object.values(d.alerts || {}).reduce(function (total, n) { return total + n; }, 0));
    var ring = RINGS[d.collection_closed ? "closed" : d.status] || RINGS.unknown;
    var key = [type, ring, alerts].join(":");
    if (!markerCache.has(key)) {
      var center = spec.size / 2;
      var glyphSize = spec.size * 0.56;
      var origin = center - glyphSize / 2;
      var glyph = symbols.get(spec.glyph || type);
      var imageSize = spec.size + 10;
      var svg = '<svg xmlns="http://www.w3.org/2000/svg" width="' + imageSize + '" height="' +
        imageSize + '" viewBox="-5 -5 ' + imageSize + ' ' + imageSize + '">' +
        '<circle cx="' + center + '" cy="' + center + '" r="' + (center - 1) + '" fill="' + spec.color +
        '" stroke="' + ring + '" stroke-width="1.7"/>' +
        '<g transform="translate(' + origin + ' ' + origin + ') scale(' + (glyphSize / 24) +
        ')" fill="none" stroke="white" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        (glyph || "") + '</g>';
      if (alerts) {
        var x = spec.size - 6;
        var count = alerts === 100 ? "99+" : String(alerts);
        svg += '<rect x="' + (x - 7) + '" y="-3" width="16" height="13" rx="6" fill="#9b4150" stroke="white"/>' +
          '<text x="' + (x + 1) + '" y="6.4" fill="white" font-family="sans-serif" font-size="8" font-weight="700" text-anchor="middle">' +
          count + '</text>';
      }
      if (markerCache.size >= 256) { markerCache.delete(markerCache.keys().next().value); }
      markerCache.set(key, "data:image/svg+xml," + encodeURIComponent(svg + '</svg>'));
    }
    return markerCache.get(key);
  }

  function init() {
    cy = window.cytoscape({
      container: canvas,
      autounselectify: true,
      wheelSensitivity: 0.3,
      minZoom: 0.15, maxZoom: 3,
      style: [
        { selector: "node", style: {
          shape: "ellipse", "background-opacity": 0, "background-image": marker, "background-fit": "none",
          "background-width": function (n) { return markerSize(n) + 10; },
          "background-height": function (n) { return markerSize(n) + 10; },
          "background-clip": "none", "bounds-expansion": 5, "z-index": 3,
          label: function (n) { return shortLabel(n.data("label") || "", narrowMap.matches ? 15 : 21); },
          color: "#172b38", "font-size": 12, "font-weight": 650,
          "text-wrap": "none", "text-valign": "bottom", "text-margin-y": 5,
          "text-background-color": "#f3f7fb", "text-background-opacity": 1,
          "text-background-padding": 2, "text-background-shape": "roundrectangle",
          width: markerSize, height: markerSize, "border-width": 0 } },
        { selector: "node.visual-root", style: { "font-size": 14, "font-weight": 750 } },
        { selector: ".impact-context", style: { opacity: 0.2 } },
        { selector: "node.context", style: { opacity: 0.55 } },
        { selector: "edge", style: {
          width: 2, "curve-style": "unbundled-bezier", "z-index": 1,
          "source-distance-from-node": 3, "target-distance-from-node": 3,
          "control-point-distances": "data(curve)", "control-point-weights": 0.5, "line-color": function (e) { return EDGE[e.data("state")] || EDGE.unknown; },
          "target-arrow-shape": "none" } },
        { selector: "edge.membership", style: {
          "line-color": "#aebdca", "line-style": "dashed", "line-dash-pattern": [3, 5], width: 1, "z-index": 0
        } },
        { selector: "edge.scope-branch", style: { "line-color": "#91a4b6", "line-style": "dashed", "events": "no" } },
        { selector: "edge.stale", style: { "line-color": "#8d9cb1", "line-style": "dashed" } },
        { selector: "edge.descriptor", style: { "line-style": "dashed", width: 1.6, "line-dash-pattern": [7, 4, 2, 4] } },
        { selector: "edge.oneway", style: { "line-style": "dotted" } },
        // Transport layer (M11): dotted, thicker, round dots. The colour is the state's, as always.
        { selector: "edge.transport", style: { "line-style": "dotted", width: 2, "line-cap": "round", "line-dash-pattern": [1, 7] } },
        { selector: "edge.degraded", style: { width: 2.5 } },
        { selector: "edge.down", style: { width: 3, "line-style": "solid" } },
        { selector: "edge.down.oneway, edge.transport.down", style: { "line-style": "dotted" } },
        { selector: "edge.stale.down, edge.descriptor.down", style: { "line-style": "dashed" } },
        { selector: "edge.bundled", style: {
          width: 3, "line-color": "#657b98", "line-style": "dashed", "line-dash-pattern": [9, 5],
          label: function (e) { return "×" + e.data("members").length; },
          color: "#425876", "font-size": 11, "font-weight": 700,
          "text-background-color": "#f3f7fb", "text-background-opacity": 1,
          "text-background-padding": 3, "text-background-shape": "roundrectangle"
        } },
        { selector: "edge.search-hit", style: { "overlay-color": "#175cd3", "overlay-opacity": 0.22 } },
        { selector: "node.search-hit", style: { "border-color": "#175cd3", "border-width": 4 } },
        { selector: ".search-context", style: { opacity: 0.3 } },
        { selector: ".hover-context", style: { opacity: 0.68 } },
        { selector: "node.selection-context", style: { opacity: 0.78 } },
        { selector: "edge.selection-context", style: { opacity: 0.58 } },
        { selector: "node.detail-selected", style: { "underlay-color": "#497fc4", "underlay-padding": 5, "underlay-opacity": 0.24, "underlay-shape": "ellipse" } },
        { selector: "edge.detail-selected", style: { "line-color": "#175cb5", "underlay-color": "#4a8bdb", "underlay-opacity": 0.17, "underlay-padding": 3, "z-index": 2 } }
      ]
    });
    var tip = document.getElementById("cy-tip");
    cy.on("dragfree", "node", routeEdges);
    cy.on("mouseover", "node, edge", function (evt) {
      if (panel.hidden) { emphasize(evt.target, "hover-context"); }
      var d = evt.target.data();
      var text = evt.target.isNode()
        ? brief(d)
        : [d.tip || d.label, d.members ? d.members.length + " enlaces guardados" : layerName(d),
          d.last_seen ? dateLabel(d.last_seen) : ""].filter(Boolean).join(" · ");
      if (!text) { return; }
      tip.textContent = text;
      tip.style.left = Math.max(8, Math.min(evt.originalEvent.clientX + 12, window.innerWidth - 260)) + "px";
      tip.style.top = Math.max(8, evt.originalEvent.clientY - 52) + "px";
      tip.hidden = false;
    });
    cy.on("mouseout", "node, edge", function () {
      tip.hidden = true;
      cy.elements(".hover-context").removeClass("hover-context");
    });
    var observedWidth = canvas.clientWidth;
    new ResizeObserver(function () {
      var width = canvas.clientWidth;
      var widthChanged = width !== observedWidth;
      observedWidth = width;
      cy.resize();
      if (widthChanged && graph) { layout(); }
    }).observe(canvas);
    narrowMap.addEventListener("change", function () { if (graph) { cy.style().update(); layout(); } });
    cy.on("tap", "node, edge", function (evt) {
      var target = evt.target;
      if (target.id() === ROOT || target.hasClass("scope-branch")) { return; }
      if (target.hasClass("membership")) { target = target.target(); }
      inspect(target, pickerMenu.querySelector("summary"));
    });
    close.addEventListener("click", closePanel);
    impact.addEventListener("click", function () {
      impactId = impactId === selectedId ? "" : selectedId;
      drawImpact();
    });
    document.addEventListener("pointerdown", function (event) {
      var control = event.target.closest(".topo-map-tools, .topo-map-left, .topo-picker-menu");
      if (!document.fullscreenElement && !panel.hidden && !shell.contains(event.target) && !control) {
        closePanel(false);
      }
      shell.querySelectorAll(".topo-popover[open]").forEach(function (menu) {
        if (!menu.contains(event.target)) { menu.open = false; }
      });
    });
    shell.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && document.fullscreenElement === shell) {
        event.preventDefault();
        document.exitFullscreen();
        return;
      }
      if (event.key === "Escape" && !panel.hidden) {
        event.preventDefault();
        closePanel();
      }
    });
    document.getElementById("topo-detail-picker").addEventListener("submit", function (event) {
      event.preventDefault();
      var element = reveal(picker.value);
      if (!element.length) { return; }
      pickerMenu.open = false;
      inspect(element, pickerMenu.querySelector("summary"));
    });
    picker.addEventListener("change", function () { detailsButton.disabled = !picker.value; });
    form.addEventListener("change", function (e) {
      if (e.target.name === "layout") { layoutNeeded = true; }
      if (graph) { render(); }
    });
    form.addEventListener("submit", function (e) { e.preventDefault(); });
    document.getElementById("topo-clear-filters").addEventListener("click", function () {
      form.reset();
      search.value = "";
      layoutNeeded = true;
      render();
      search.focus();
    });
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

  function start() {
    fetch("/static/vendor/tabler/icons.svg").then(function (response) {
      if (!response.ok) { throw new Error("Iconos no disponibles"); }
      return response.text();
    }).then(function (svg) {
      new DOMParser().parseFromString(svg, "image/svg+xml").querySelectorAll("symbol").forEach(function (icon) {
        symbols.set(icon.id, icon.innerHTML);
      });
    }).then(init, init);
  }

  if (document.readyState === "loading") { document.addEventListener("DOMContentLoaded", start); } else { start(); }
})();
