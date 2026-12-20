(function () {
  "use strict";

  const selector = document.querySelector("[data-selector-ubicacion]");
  if (!selector) return;

  const campo = document.getElementById(selector.dataset.selectorUbicacion);
  const abrir = selector.querySelector("[data-mapa-abrir]");
  const panel = selector.querySelector("[data-mapa-panel]");
  const lienzo = selector.querySelector("[data-mapa-lienzo]");
  const centro = selector.querySelector("[data-mapa-centro]");
  const estado = selector.querySelector("[data-mapa-estado]");
  const error = selector.querySelector("[data-mapa-error]");
  let mapa;
  let marcador;

  function coordenadasDelEnlace() {
    // El enlace generado por este selector contiene las coordenadas exactas del punto.
    let enlace;
    try {
      enlace = new URL(campo.value);
    } catch {
      return null;
    }
    if (enlace.hostname !== "www.google.com" || enlace.pathname !== "/maps/search/") return null;
    const consulta = enlace.searchParams.get("query") || "";
    const par = /^(-?\d+(?:\.\d+)?),\s*(-?\d+(?:\.\d+)?)$/.exec(consulta);
    if (!par) return null;
    const lat = Number(par[1]);
    const lng = Number(par[2]);
    return Math.abs(lat) <= 85.05113 && Math.abs(lng) <= 180 ? [lat, lng] : null;
  }

  function mostrarPunto(punto) {
    if (marcador) {
      marcador.setLatLng(punto);
    } else {
      marcador = L.circleMarker(punto, {
        radius: 9, color: "#ffffff", weight: 3, fillColor: "#124c75",
        fillOpacity: 1, interactive: false
      }).addTo(mapa);
    }
  }

  function elegir(punto) {
    const ubicacion = punto.wrap();
    const lat = ubicacion.lat.toFixed(6);
    const lng = ubicacion.lng.toFixed(6);
    const enlace = new URL("https://www.google.com/maps/search/");
    enlace.searchParams.set("api", "1");
    enlace.searchParams.set("query", lat + "," + lng);
    campo.value = enlace.href;
    campo.dispatchEvent(new Event("input", { bubbles: true }));
    campo.dispatchEvent(new Event("change", { bubbles: true }));
    estado.hidden = false;
    estado.textContent = "Punto seleccionado (" + lat + ", " + lng + ").";
  }

  function abrirMapa() {
    if (!window.L) {
      error.hidden = false;
      centro.hidden = true;
      lienzo.hidden = true;
      return;
    }
    const guardado = coordenadasDelEnlace();
    if (!mapa) {
      mapa = L.map(lienzo, {
        zoomControl: false, doubleClickZoom: false,
        maxBounds: [[-85.05113, -180], [85.05113, 180]]
      }).setView(guardado || [14.8, -86.6], guardado ? 16 : 7);
      L.control.zoom({ zoomInTitle: "Acercar", zoomOutTitle: "Alejar" }).addTo(mapa);
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19, minZoom: 2, referrerPolicy: "strict-origin-when-cross-origin",
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
      }).on("tileerror", () => { error.hidden = false; })
        .on("tileload", () => { error.hidden = true; }).addTo(mapa);
      mapa.on("click", (evento) => elegir(evento.latlng));
    } else {
      mapa.invalidateSize();
    }
    if (guardado) {
      mostrarPunto(guardado);
      mapa.setView(guardado, Math.max(mapa.getZoom(), 16));
    }
    lienzo.focus({ preventScroll: true });
  }

  abrir.hidden = false;
  abrir.addEventListener("click", () => {
    panel.hidden = !panel.hidden;
    abrir.setAttribute("aria-expanded", String(!panel.hidden));
    abrir.textContent = panel.hidden ? "Elegir en el mapa" : "Ocultar mapa";
    if (!panel.hidden) abrirMapa();
  });
  centro.addEventListener("click", () => elegir(mapa.getCenter()));
  campo.addEventListener("input", () => {
    estado.hidden = true;
    const punto = coordenadasDelEnlace();
    if (mapa && punto) {
      mostrarPunto(punto);
    } else if (marcador) {
      marcador.remove();
      marcador = null;
    }
  });
})();
