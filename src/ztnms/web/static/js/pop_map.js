/* POP map: Leaflet + OpenStreetMap tiles (optional), POPs as circle markers (no images needed). All text
   from the server goes in with textContent, never as HTML. */
(function () {
  "use strict";
  var el = document.getElementById("pop-map");
  if (!el || typeof L === "undefined") { return; }
  var CHILE = [-35.7, -71.0];

  var map = L.map(el, { preferCanvas: true, worldCopyJump: false }).setView(CHILE, 4);
  var tiles = el.dataset.tiles;
  if (tiles) {
    var failed = 0;
    var layer = L.tileLayer(tiles, {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    }).addTo(map);
    layer.on("tileerror", function () {
      failed += 1;
      if (failed >= 3) { document.getElementById("map-notice").hidden = false; }
    });
    layer.on("tileload", function () { failed = 0; document.getElementById("map-notice").hidden = true; });
  } else {
    document.getElementById("map-notice").textContent = "Mapa base desactivado (ZTNMS_MAP_TILE_URL vacío): se muestran solo los puntos.";
    document.getElementById("map-notice").hidden = false;
  }

  function popup(m) {
    var box = document.createElement("div");
    var title = document.createElement("strong");
    title.textContent = m.nemo || "(sin nemónico)";
    box.appendChild(title);
    box.appendChild(document.createElement("br"));
    box.appendChild(document.createTextNode(m.name || ""));
    if (m.comuna) {
      box.appendChild(document.createElement("br"));
      box.appendChild(document.createTextNode(m.comuna));
    }
    box.appendChild(document.createElement("br"));
    var src = document.createElement("small");
    src.textContent = m.from ? "coordenadas de «" + m.from + "»" : "coordenadas cargadas por un operador";
    box.appendChild(src);
    box.appendChild(document.createElement("br"));
    var link = document.createElement("a");
    link.href = "/inventory/pops/" + encodeURIComponent(m.id);
    link.textContent = "Abrir el POP";
    box.appendChild(link);
    return box;
  }

  fetch(el.dataset.src, { credentials: "same-origin", headers: { Accept: "application/json" } })
    .then(function (r) { if (!r.ok) { throw new Error("HTTP " + r.status); } return r.json(); })
    .then(function (data) {
      var points = [];
      data.markers.forEach(function (m) {
        var own = !m.from;
        L.circleMarker([m.lat, m.lon], {
          radius: 6, weight: 2, color: own ? "#1f5fae" : "#9a6200", fillColor: own ? "#1f5fae" : "#e0a030", fillOpacity: 0.8
        }).bindPopup(popup(m)).bindTooltip(m.nemo || m.name || "", { direction: "top" }).addTo(map);
        points.push([m.lat, m.lon]);
      });
      if (points.length) { map.fitBounds(L.latLngBounds(points), { padding: [30, 30], maxZoom: 12 }); }
      var inherited = data.markers.filter(function (m) { return m.from; }).length;
      document.getElementById("map-summary").textContent =
        data.markers.length + " POP(s) en el mapa" +
        (inherited ? " (" + inherited + " con coordenadas del grafo externo, en ámbar)" : "") +
        "; " + data.missing_total + " sin coordenadas.";
      if (data.missing_total) {
        document.getElementById("map-missing").hidden = false;
        document.getElementById("missing-count").textContent = String(data.missing_total);
        var list = document.getElementById("missing-list");
        data.missing.forEach(function (s) {
          var li = document.createElement("li");
          var a = document.createElement("a");
          a.href = "/inventory/pops/" + encodeURIComponent(s.id);
          a.textContent = (s.nemo ? s.nemo + " · " : "") + (s.name || "");
          li.appendChild(a);
          list.appendChild(li);
        });
        if (data.missing_total > data.missing.length) {
          var more = document.getElementById("missing-more");
          more.textContent = "…y " + (data.missing_total - data.missing.length) + " más (use la lista de POPs para verlos todos).";
          more.hidden = false;
        }
      }
    })
    .catch(function (err) {
      document.getElementById("map-summary").textContent = "No se pudieron cargar los POPs: " + err.message;
    });
})();
