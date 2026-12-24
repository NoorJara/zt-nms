/* POP map: Leaflet + OpenStreetMap tiles (optional). Draws the POPs and, from the external transport graph,
   the places that only exist there and the links between places (fibre, microwave, E band, logical).
   POPs are circle markers (no images needed). All text from the server goes in with textContent. */
(function () {
  "use strict";
  var el = document.getElementById("pop-map");
  if (!el || typeof L === "undefined") { return; }
  var CHILE = [-35.7, -71.0];
  var byId = function (id) { return document.getElementById(id); };

  var map = L.map(el, { preferCanvas: true, worldCopyJump: false }).setView(CHILE, 4);
  var tiles = el.dataset.tiles;
  if (tiles) {
    var failed = 0;
    var layer = L.tileLayer(tiles, {
      maxZoom: 19,
      // The app sends no Referer to other sites (Referrer-Policy: same-origin), but the OpenStreetMap tile
      // servers refuse requests without one (403). For the tile images only, send just the origin.
      referrerPolicy: "origin",
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    }).addTo(map);
    layer.on("tileerror", function () {
      failed += 1;
      if (failed >= 3) { byId("map-notice").hidden = false; }
    });
    layer.on("tileload", function () { failed = 0; byId("map-notice").hidden = true; });
  } else {
    byId("map-notice").textContent = ztT("Mapa base desactivado (ZTNMS_MAP_TILE_URL vacío): se muestran solo los puntos y enlaces.");
    byId("map-notice").hidden = false;
  }

  // How each kind of link is drawn. Colour says the technology, the dash says it is not a cable.
  var STYLE = {
    FO:      { color: "#1e7a3c", weight: 4, dashArray: null,  label: ztT("Fibra óptica") },
    MMOO:    { color: "#1f5fae", weight: 3, dashArray: "8 6", label: "Microondas" },
    MMOO_BE: { color: "#8a2be2", weight: 3, dashArray: "2 6", label: "Microondas banda E" },
    OTHER:   { color: "#6b7280", weight: 2, dashArray: "8 6", label: ztT("Otro medio físico") },
    LOGICAL: { color: "#9aa3ad", weight: 1.5, dashArray: "1 5", label: ztT("Enlace lógico (servicio/VLAN)") }
  };
  function styleFor(link) {
    if (link.kind === "logical") { return "LOGICAL"; }
    var tech = (link.techs || [])[0] || "";
    return STYLE[tech] ? tech : "OTHER";
  }
  // The TYPE of a site is the ring of its circle (the fill says where its coordinates come from).
  var TIPO = {
    RE:         { ring: "#b91c1c", radius: 9, weight: 3 },
    NOC:        { ring: "#111827", radius: 9, weight: 3 },
    DATACENTER: { ring: "#0f766e", radius: 9, weight: 3 }
  };
  var groups = {};
  Object.keys(STYLE).forEach(function (k) { groups[k] = L.layerGroup().addTo(map); });

  function line(parent, label, text) {
    var row = document.createElement("div");
    if (label) { var b = document.createElement("strong"); b.textContent = label; row.appendChild(b); }
    row.appendChild(document.createTextNode(text));
    parent.appendChild(row);
    return row;
  }

  function placePopup(m) {
    var box = document.createElement("div");
    var title = document.createElement("strong");
    title.textContent = m.nemo || ztT("(sin nemónico)");
    box.appendChild(title);
    line(box, "", m.name || "");
    if (m.comuna) { line(box, "", m.comuna); }
    if (m.tipo_label) { line(box, "Tipo: ", m.tipo_label); }
    if (m.status) {
      line(box, "Estado: ", m.status.label + " (" + m.status.nodes + " nodo(s)" +
        (m.status.down ? ", " + m.status.down + ztT(" caído(s)") : "") +
        (m.status.alerts ? ", " + m.status.alerts + " alerta(s)" : "") + ")");
    }
    var small = document.createElement("small");
    small.textContent = !m.local ? ztT("solo en el grafo externo («") + m.from + ztT("»)") :
      (m.from ? ztT("coordenadas de «") + m.from + ztT("»") : ztT("coordenadas cargadas por un operador"));
    box.appendChild(small);
    var hosts = m.hosts || [];
    var head = document.createElement("div");
    head.className = "popmap-h";
    head.textContent = ztT("Equipos de transporte (") + hosts.length + ")";
    box.appendChild(head);
    if (!hosts.length) { line(box, "", ztT("Sin equipos en el grafo.")); }
    var ul = document.createElement("ul");
    ul.className = "popmap-hosts";
    hosts.slice(0, 12).forEach(function (h) {
      var li = document.createElement("li");
      var what = [h.brand, h.model].filter(Boolean).join(" ");
      var tech = h.tech || h.kind || "";
      li.textContent = h.name + (what ? " · " + what : "") + (tech ? " (" + tech + ")" : "") + (h.is_agg ? " [AGG]" : "");
      ul.appendChild(li);
    });
    box.appendChild(ul);
    if (hosts.length > 12) { line(box, "", "…y " + (hosts.length - 12) + ztT(" más.")); }
    if (m.id) {
      var link = document.createElement("a");
      link.href = "/inventory/pops/" + encodeURIComponent(m.id);
      link.textContent = ztT("Abrir el POP");
      box.appendChild(link);
    }
    return box;
  }

  function linkPopup(l, key) {
    var box = document.createElement("div");
    var title = document.createElement("strong");
    title.textContent = l.a + " ↔ " + l.b;
    box.appendChild(title);
    line(box, "", STYLE[key].label + " · " + (l.kind === "physical" ? ztT("físico") : l.kind === "logical" ? ztT("lógico") : ztT("sin clasificar")) +
      (l.link_types && l.link_types.length ? " (" + l.link_types.join(", ") + ")" : ""));
    (l.links || []).slice(0, 8).forEach(function (x) {
      var ports = (x.ports_from.length || x.ports_to.length) ? " [" + (x.ports_from.join(",") || "?") + " → " + (x.ports_to.join(",") || "?") + "]" : "";
      line(box, "", x.from + " ↔ " + x.to + ports + (x.lines > 1 ? " ×" + x.lines : ""));
    });
    if ((l.links || []).length > 8) { line(box, "", "…y " + (l.links.length - 8) + ztT(" más.")); }
    return box;
  }

  // parallel links between the same two places (the two bands) are drawn side by side, not over each other
  function offsetPath(a, b, index, count) {
    if (count < 2) { return [a, b]; }
    var dx = b[1] - a[1], dy = b[0] - a[0], len = Math.sqrt(dx * dx + dy * dy) || 1;
    var shift = (index - (count - 1) / 2) * 0.012;
    var ox = -dy / len * shift, oy = dx / len * shift;
    return [[a[0] + oy, a[1] + ox], [b[0] + oy, b[1] + ox]];
  }

  function legend() {
    var box = byId("map-legend");
    Object.keys(STYLE).forEach(function (k) {
      var label = document.createElement("label");
      label.className = "check";
      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = k !== "LOGICAL";  // logical links are many and not a medium: off until asked for
      cb.addEventListener("change", function () {
        if (cb.checked) { groups[k].addTo(map); } else { map.removeLayer(groups[k]); }
      });
      if (!cb.checked) { map.removeLayer(groups[k]); }
      var sw = document.createElement("span");
      sw.className = "popmap-swatch";
      sw.style.borderTopColor = STYLE[k].color;
      sw.style.borderTopStyle = k === "FO" ? "solid" : "dashed";
      sw.style.borderTopWidth = Math.max(2, Math.round(STYLE[k].weight)) + "px";
      label.appendChild(cb);
      label.appendChild(sw);
      label.appendChild(document.createTextNode(" " + STYLE[k].label));
      box.appendChild(label);
    });
  }

  function typeLegend(types, markers) {
    var box = byId("map-types");
    var used = {};
    markers.forEach(function (m) { if (m.tipo) { used[m.tipo] = (used[m.tipo] || 0) + 1; } });
    types.forEach(function (t) {
      if (!TIPO[t.code]) { return; }
      var label = document.createElement("span");
      label.className = "check";
      var sw = document.createElement("span");
      sw.className = "popmap-ring";
      sw.style.borderColor = TIPO[t.code].ring;
      label.appendChild(sw);
      label.appendChild(document.createTextNode(" " + t.label + (used[t.code] ? " (" + used[t.code] + ")" : "")));
      box.appendChild(label);
    });
    if (!box.children.length) { box.hidden = true; }
  }

  fetch(el.dataset.src, { credentials: "same-origin", headers: { Accept: "application/json" } })
    .then(function (r) { if (!r.ok) { throw new Error("HTTP " + r.status); } return r.json(); })
    .then(function (data) {
      var points = [], pos = {}, painted = [];
      data.markers.forEach(function (m) {
        var local = m.local, own = !m.from;
        var color = !local ? "#6b7280" : own ? "#1f5fae" : "#9a6200";
        var fill = !local ? "#c7ccd3" : own ? "#1f5fae" : "#e0a030";
        var ring = (m.tipo && TIPO[m.tipo]) || null;
        var cm = L.circleMarker([m.lat, m.lon], {
          radius: ring ? ring.radius : (local ? 7 : 5), weight: ring ? ring.weight : 2,
          color: ring ? ring.ring : color, fillColor: fill, fillOpacity: 0.9
        })
          .bindPopup(placePopup(m)).bindTooltip(m.nemo || m.name || "", { direction: "top" }).addTo(map);
        if (m.status) { painted.push({ marker: cm, own: fill, status: m.status_color }); }
        points.push([m.lat, m.lon]);
        if (m.nemo) { pos[m.nemo] = [m.lat, m.lon]; }
      });
      var pairs = {};
      data.links.forEach(function (l) { var k = l.a + "|" + l.b; pairs[k] = (pairs[k] || 0) + 1; });
      var seen = {};
      data.links.forEach(function (l) {
        var key = styleFor(l), k = l.a + "|" + l.b;
        seen[k] = (seen[k] || 0);
        var path = offsetPath(pos[l.a], pos[l.b], seen[k], pairs[k]);
        seen[k] += 1;
        L.polyline(path, { color: STYLE[key].color, weight: STYLE[key].weight, dashArray: STYLE[key].dashArray, opacity: 0.85 })
          .bindPopup(linkPopup(l, key)).addTo(groups[key]);
      });
      var byState = document.getElementById("map-by-state");
      if (byState) {
        byState.addEventListener("change", function () {
          painted.forEach(function (p) { p.marker.setStyle({ fillColor: byState.checked ? p.status : p.own }); });
        });
      }
      legend();
      typeLegend(data.types || [], data.markers);
      if (points.length) { map.fitBounds(L.latLngBounds(points), { padding: [30, 30], maxZoom: 12 }); }

      var local = data.markers.filter(function (m) { return m.local; }).length;
      var ext = data.markers.length - local;
      var text = local + ztT(" POP(s) en el mapa") + (ext ? " + " + ext + ztT(" lugar(es) solo del grafo externo") : "") +
        "; " + data.links.length + ztT(" enlace(s) de transporte") +
        (data.links_undrawn ? " (" + data.links_undrawn + ztT(" sin dibujar: un extremo sin coordenadas)") : "") +
        "; " + data.missing_total + ztT(" POP(s) sin coordenadas.");
      byId("map-summary").textContent = text;
      var g = data.graph || { sources: [] };
      if (g.notice) { byId("map-graph").textContent = g.notice; byId("map-graph").hidden = false; }
      else if (!g.sources.length) {
        byId("map-graph").textContent = ztT("No hay una fuente de datos activa: solo se muestran los POP. Configure el grafo de transporte en «Fuentes de datos».");
        byId("map-graph").hidden = false;
      } else {
        var stale = g.sources.filter(function (s) { return s.state === "stale" || s.state === "unavailable"; });
        if (stale.length) {
          byId("map-graph").textContent = ztT("La fuente «") + stale[0].source + ztT("» no responde") +
            (stale[0].age_s != null ? ztT(": se muestra el último dato guardado (hace ") + Math.round(stale[0].age_s / 60) + " min)." : ztT(" y no hay datos guardados."));
          byId("map-graph").hidden = false;
        }
      }
      if (data.missing_total) {
        byId("map-missing").hidden = false;
        byId("missing-count").textContent = String(data.missing_total);
        var list = byId("missing-list");
        data.missing.forEach(function (s) {
          var li = document.createElement("li");
          var a = document.createElement("a");
          a.href = "/inventory/pops/" + encodeURIComponent(s.id);
          a.textContent = (s.nemo ? s.nemo + " · " : "") + (s.name || "");
          li.appendChild(a);
          list.appendChild(li);
        });
        if (data.missing_total > data.missing.length) {
          var more = byId("missing-more");
          more.textContent = "…y " + (data.missing_total - data.missing.length) + ztT(" más (use la lista de POPs para verlos todos).");
          more.hidden = false;
        }
      }
    })
    .catch(function (err) {
      byId("map-summary").textContent = ztT("No se pudieron cargar los datos del mapa: ") + err.message;
    });
})();
