/* zt-nms network graph (M5b). Cytoscape.js draws what /api/v1/topology/graph returns; detail panels
 * are HTMX fragments rendered by the server (the live readings reuse the validator). All text from
 * the network goes through textContent: nothing from a device is ever written as HTML. */
(function () {
  "use strict";
  var COLORS = { up: "#158050", down: "#c34047", warning: "#b46d13", unmonitored: "#8495a8", external: "#8495a8" };
  var ROOT = "view:network";
  var ICONS = {
    root: ["#32495f", "M4 4h6v5H4z M14 4h6v5h-6z M9 15h6v5H9z M7 9v3h10V9 M12 12v3"],
    site: ["#196875", "M3 20h18 M5 20V8l7-4 7 4v12 M10 20v-5h4v5 M9 10h.1 M15 10h.1"],
    router: ["#5d49b5", "M4 9h16v6H4z M8 5l2 2-2 2 M9 7H5 M16 19l-2-2 2-2 M15 17h4"],
    switch: ["#087a74", "M3 7h18v10H3z M7 10v4 M12 10v4 M17 10v4"],
    aggregation: ["#176b85", "M3 6h18v4H3z M7 10v4h10v-4 M7 14v4 M17 14v4 M4 18h6 M14 18h6"],
    radio: ["#865714", "M12 14v6 M8 20h8 M12 10h.1 M8 6a6 6 0 0 0 0 8 M16 6a6 6 0 0 1 0 8 M5 3a10 10 0 0 0 0 14 M19 3a10 10 0 0 1 0 14"],
    transport: ["#865714", "M4 5h16v4H4z M4 11h16v4H4z M4 17h16v3H4z M8 7h.1 M8 13h.1 M8 19h.1"],
    external: ["#5d6c7f", "M10 8l2-2a4 4 0 0 1 6 6l-2 2 M14 16l-2 2a4 4 0 0 1-6-6l2-2 M9 15l6-6"],
    server: ["#506a83", "M5 5h14v14H5z M5 12h14 M8 8h.1 M8 16h.1"],
    unknown: ["#556881", "M5 5h14v14H5z M8 9h8 M8 15h4"]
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
  var compact = shell.classList.contains("topo-compact");
  var narrowMap = window.matchMedia("(max-width: 640px)");
  var panel = document.getElementById("topo-panel");
  var close = document.getElementById("topo-close");
  var evidence = document.getElementById("topo-selection-evidence");
  var contextTabs = document.getElementById("topo-context-tabs");
  var contextPrompt = document.getElementById("topo-context-prompt");
  var toolbar = document.getElementById("topo-toolbar");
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

  function setDetailText(text) {
    detail.textContent = "";
    contextTabs.replaceChildren();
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

  function siteKey(d) { return d.site_id ? "site:" + d.site_id : ""; }

  function summarizeSites(nodes) {
    var sites = new Map();
    nodes.forEach(function (item) {
      var d = item.data;
      var key = siteKey(d);
      if (!key) { return; }
      if (!sites.has(key)) {
        sites.set(key, { id: key, label: d.site, members: [], alerts: {}, checked_at: null });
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
    var primary = new Set();
    if (compact && siteCards.size <= 8) {
      var links = new Map();
      elements.edges.forEach(function (item) {
        [item.data.source, item.data.target].forEach(function (id) {
          links.set(id, (links.get(id) || 0) + 1);
        });
      });
      siteCards.forEach(function (site) {
        site.members.slice().sort(function (a, b) {
          return (links.get(b.id) || 0) - (links.get(a.id) || 0) || a.label.localeCompare(b.label);
        }).slice(0, elements.nodes.length <= 12 ? 4 : 2).forEach(function (node) { primary.add(node.id); });
      });
    }
    var membership = [];
    var nodes = elements.nodes.filter(function (item) {
      var key = siteKey(item.data);
      if (!key) { return true; }
      if (expandedSites.has(key) || primary.has(item.data.id)) {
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
      pair.forEach(function (item, index) {
        var d = item.data;
        item.data = { ...d, curve: (13 + index * 15) * (d.source < d.target ? 1 : -1) };
      });
    });
    return { nodes: nodes, edges: drawEdges };
  }

  function brief(d) {
    if (d.id === ROOT) { return "Red · Agrupación visual de los sitios en esta vista"; }
    if (d.id.startsWith("site:")) {
      return [d.label, d.condition, d.members.length + " nodos", d.alertCount + " alertas abiertas",
        d.verified + " con comprobación", dateLabel(d.checked_at)].join(" · ");
    }
    return [d.label, d.mgmt_ip, d.site, d.vendor, d.model, d.tipo || d.role, STATUS[d.status],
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
    var name = compact ? "breadthfirst" : form.elements.layout.value || "breadthfirst";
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
    else if (!compact) { map.style.removeProperty("--topo-map-height"); }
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
    var gapX = narrowMap.matches ? 138 : cy.nodes().length <= 12 ? 174 : 148;
    var gapY = compact ? 74 : 90;
    var row = 0;
    cy.batch(function () {
      Array.from(levels.keys()).sort(function (a, b) { return a - b; }).forEach(function (y) {
        var nodes = levels.get(y).sort(function (a, b) { return a.position("x") - b.position("x"); });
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
    if (!compact) {
      map.style.setProperty("--topo-map-height", Math.min(800, 130 + row * 66) + "px");
      cy.resize();
    }
  }

  function fitMap() {
    if (!cy.nodes().length || !cy.width() || !cy.height()) { return; }
    if (!compact && form.elements.layout.value !== "breadthfirst") {
      cy.fit(undefined, 64);
      return;
    }
    var bounds = cy.elements().boundingBox();
    var top = 24;
    var side = narrowMap.matches ? 22 : 44;
    var zoom = Math.max(cy.minZoom(), Math.min(compact ? 1.08 : 1.22,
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
    if (["P", "PE"].includes(node.data("role")) || node.data("tipo") === "PE") { return 2; }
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
    if (!compact) {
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
    }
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
    if (compact) {
      renderSummary(elements.nodes);
    } else {
      renderPicker(elements);
    }
    if (layoutNeeded || nodeCountChanged || addedNodes || memberPositions.size) { layout(); }
    layoutNeeded = false;
    highlight();
    drawImpact();
    var selected = cy.getElementById(selectedId);
    if (!compact && !panel.hidden && selected.length) { emphasize(selected, "selection-context"); }
    if (!compact) { restoreFocusFromLink(); }
  }

  function topologyLink(id) {
    return "/m/topology/?focus=" + encodeURIComponent(id);
  }

  function renderSummary(nodes) {
    var summary = document.getElementById("topo-summary");
    var managed = nodes.map(function (item) { return item.data; }).filter(function (d) { return d.node_id; });
    summary.replaceChildren();
    Array.from(siteCards.values()).slice(0, 4).forEach(function (site) {
      var link = document.createElement("a");
      link.href = topologyLink(site.id);
      link.textContent = site.mapLabel;
      link.title = brief(site);
      summary.append(link);
    });
    managed.slice(0, 4).forEach(function (d) {
      var link = document.createElement("a");
      link.href = topologyLink(d.id);
      link.textContent = d.label + " · " + (STATUS[d.status] || "Sin verificar");
      link.title = brief(d);
      summary.append(link);
    });
  }

  function renderPicker(elements) {
    var previous = selectedId || picker.value;
    var nodes = searchable;
    picker.replaceChildren();
    [
      { label: "Sitios", items: Array.from(siteCards.values()).map(function (data) { return { data: data }; }) },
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
          : (d.mapLabel || d.label) + (d.mgmt_ip ? " · " + d.mgmt_ip : "");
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
    var element = reveal(id);
    if (element.length) {
      element.select();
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
        if (!graph && !compact && data.elements.nodes.length <= 12 && !pendingFocus) {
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

  var detailVersion = 0;

  function ajax(url, label, version) {
    setDetailText(label);
    fetch(url, { redirect: "error" }).then(function (response) {
      if (!response.ok) { throw new Error(response.status); }
      return response.text();
    }).then(function (html) {
      if (version !== detailVersion) { return; }
      detail.innerHTML = html;
      bindContext();
      window.htmx.process(detail);
    }).catch(function () {
      if (version === detailVersion) { setDetailText("No se pudo cargar el detalle. Seleccione el elemento otra vez."); }
    });
  }

  function wireControls() {
    var toolbar = document.getElementById("topo-layout");
    var full = toolbar.querySelector('[data-topo-action="full"]');
    var center = toolbar.querySelector('[data-topo-action="center"]');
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
      var label = active ? "Salir de pantalla completa" : "Pantalla completa";
      full.setAttribute("aria-label", label);
      full.title = label;
      full.disabled = !active && !visibleNodes;
      cy.resize();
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
      selectedId = id;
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
    panel.hidden = true;
    contextPrompt.hidden = !visibleNodes;
    cy.elements().removeClass("selection-context");
    detailsButton.setAttribute("aria-expanded", "false");
    if (restoreFocus !== false && returnFocus) { returnFocus.focus(); }
  }

  function inspect(element, opener) {
    if (!element.length) { return; }
    var version = ++detailVersion;
    var d = element.data();
    selectedId = d.id;
    cy.elements(":selected").unselect();
    element.select();
    if (Array.from(picker.options).some(function (option) { return option.value === d.id; })) { picker.value = d.id; }
    drawImpact();
    returnFocus = opener;
    panel.hidden = false;
    document.getElementById("topo-detail-title").textContent =
      d.source ? (d.members ? "Enlaces resumidos" : layerName(d)) : d.label;
    contextPrompt.hidden = true;
    contextTabs.replaceChildren();
    contextTabs.hidden = true;
    emphasize(element, "selection-context");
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
    if (d.id.startsWith("site:") || d.status === "pop") { return "site"; }
    if (d.status === "external") { return "external"; }
    if (d.role === "servidor" || d.tipo === "SERVER") { return "server"; }
    if (d.tipo === "R6K") { return "radio"; }
    if (["ATN", "ACSR"].includes(d.tipo) || d.role === "agregacion") { return "aggregation"; }
    if (["P", "PE"].includes(d.role) || d.tipo === "PE") { return "router"; }
    if (d.role === "transporte") { return "transport"; }
    if (d.role === "acceso") { return "switch"; }
    return "unknown";
  }

  function badge(value, y, color) {
    if (!value) { return ""; }
    var text = value > 99 ? "99+" : String(value);
    return '<rect x="40" y="' + y + '" width="21" height="14" rx="7" fill="' + color +
      '" stroke="white"/><text x="50.5" y="' + (y + 10) +
      '" fill="white" font-family="sans-serif" font-size="9" font-weight="700" text-anchor="middle">' +
      text + '</text>';
  }

  function marker(node) {
    var d = node.data();
    var type = markerType(d);
    var count = type === "site" && d.members ? d.members.length : 0;
    var alerts = Object.values(d.alerts || {}).reduce(function (total, n) { return total + n; }, 0);
    var ring = type === "root" ? "#718699" : COLORS[d.status] || COLORS.unmonitored;
    // Key on the displayed values, so varied inventory sizes share a bounded set of icons.
    var bits = [type, ring, Boolean(d.collection_closed), Math.min(count, 100), Math.min(alerts, 100)];
    var key = bits.join(":");
    if (!markerCache.has(key)) {
      var definition = ICONS[type];
      var svg = '<svg xmlns="http://www.w3.org/2000/svg" width="62" height="52" viewBox="0 0 62 52">' +
        '<circle cx="29" cy="26" r="22" fill="white" stroke="' + ring + '" stroke-width="2.5"' +
        (d.collection_closed ? ' stroke-dasharray="3 2"' : '') + '/>' +
        '<circle cx="29" cy="26" r="18" fill="' + definition[0] + '"/>' +
        '<g transform="translate(17 14)" fill="none" stroke="white" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        (symbols.get(type === "root" ? "scope" : type === "transport" ? "radio" : type) || '<path d="' + definition[1] + '"/>') + '</g>' +
        badge(count, 1, "#32495f") + badge(alerts, 36, "#a64821") + '</svg>';
      if (markerCache.size >= 256) { markerCache.delete(markerCache.keys().next().value); }
      markerCache.set(key, "data:image/svg+xml," + encodeURIComponent(svg));
    }
    return markerCache.get(key);
  }

  function init() {
    cy = window.cytoscape({
      container: canvas,
      wheelSensitivity: 0.3,
      minZoom: 0.15, maxZoom: 3,
      style: [
        { selector: "node", style: {
          "background-opacity": 0, "background-image": marker, "background-fit": "contain",
          label: function (n) { return shortLabel(n.data("label") || "", narrowMap.matches ? 15 : 21); },
          color: "#172b38", "font-size": 12, "font-weight": 650,
          "text-wrap": "none", "text-valign": "bottom", "text-margin-y": 2,
          width: 62, height: 52, "border-width": 0 } },
        { selector: "node.visual-root", style: { "font-size": 14, "font-weight": 750 } },
        { selector: ".impact-context", style: { opacity: 0.2 } },
        { selector: "node.context", style: { opacity: 0.55 } },
        { selector: "edge", style: {
          width: 1.5, "curve-style": "unbundled-bezier",
          "control-point-distances": "data(curve)", "control-point-weights": 0.5, "line-color": function (e) { return EDGE[e.data("state")] || EDGE.unknown; },
          "target-arrow-shape": "none" } },
        { selector: "edge.membership", style: {
          "line-color": "#a6b9c4", "line-style": "dashed", width: 1, "z-index": 0
        } },
        { selector: "edge.scope-branch", style: { "line-color": "#91a4b6", "line-style": "dashed", "events": "no" } },
        { selector: "edge.stale", style: { "line-color": "#8d9cb1", "line-style": "dashed" } },
        { selector: "edge.descriptor", style: { "line-style": "dashed", width: 1.5, "line-dash-pattern": [4, 4] } },
        { selector: "edge.oneway", style: { "line-style": "dotted" } },
        // Transport layer (M11): dotted, thicker, round dots. The colour is the state's, as always.
        { selector: "edge.transport", style: { "line-style": "dotted", width: 2, "line-cap": "round", "line-dash-pattern": [1, 7] } },
        { selector: "edge.degraded", style: { width: 2.5 } },
        { selector: "edge.down", style: { width: 3, "line-style": "solid" } },
        { selector: "edge.down.oneway, edge.transport.down", style: { "line-style": "dotted" } },
        { selector: "edge.stale.down, edge.descriptor.down", style: { "line-style": "dashed" } },
        { selector: "edge.bundled", style: { "line-style": "dashed", "line-dash-pattern": [8, 4, 2, 4] } },
        { selector: "edge.search-hit", style: { "overlay-color": "#175cd3", "overlay-opacity": 0.22 } },
        { selector: "node.search-hit", style: { "border-color": "#175cd3", "border-width": 4 } },
        { selector: ".search-context", style: { opacity: 0.3 } },
        { selector: ".selection-context, .hover-context", style: { opacity: 0.42 } },
        { selector: ":selected", style: { "border-color": "#175cd3", "border-width": 4, "overlay-opacity": 0.08 } }
      ]
    });
    var tip = document.getElementById("cy-tip");
    cy.on("mouseover", "node, edge", function (evt) {
      if (compact || panel.hidden) { emphasize(evt.target, "hover-context"); }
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
    if (!compact) {
      narrowMap.addEventListener("change", function () { if (graph) { cy.style().update(); layout(); } });
    }
    cy.on("tap", "node, edge", function (evt) {
      var target = evt.target;
      if (target.id() === ROOT || target.hasClass("scope-branch")) { return; }
      if (target.hasClass("membership")) { target = target.target(); }
      if (compact) {
        var members = target.data("members");
        window.location.assign(topologyLink(target.isEdge() && members ? members[0].id : target.id()));
      }
      else { inspect(target, pickerMenu.querySelector("summary")); }
    });
    if (compact) {
      document.body.addEventListener("htmx:afterSwap", function (event) {
        if (event.detail.target.id === "home-panels") { load(); }
      });
      load();
      return;
    }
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
      cy.elements(":selected").unselect();
      element.select();
      pickerMenu.open = false;
      inspect(element, pickerMenu.querySelector("summary"));
    });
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
