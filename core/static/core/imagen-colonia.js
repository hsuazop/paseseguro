(() => {
  "use strict";

  const limiteBytes = 128 * 1024 * 1024;
  const ladoMaximo = 2560;

  function esSvg(archivo) {
    return archivo && (archivo.type.toLowerCase() === "image/svg+xml" || /\.svg$/i.test(archivo.name));
  }

  async function convertirAPng(archivo) {
    if (archivo.size > limiteBytes) {
      throw new Error("La imagen supera los 128 MB. Elegí una versión más pequeña.");
    }
    // Un SVG cargado como imagen se dibuja en el canvas sin insertar su XML en la página.
    const url = URL.createObjectURL(archivo.slice(0, archivo.size, "image/svg+xml"));
    try {
      const imagen = new Image();
      await new Promise((resolve, reject) => {
        imagen.onload = resolve;
        imagen.onerror = reject;
        imagen.src = url;
      });
      const ancho = imagen.naturalWidth;
      const alto = imagen.naturalHeight;
      if (!ancho || !alto) throw new Error();
      const escala = Math.min(1, ladoMaximo / Math.max(ancho, alto));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(ancho * escala));
      canvas.height = Math.max(1, Math.round(alto * escala));
      canvas.getContext("2d").drawImage(imagen, 0, 0, canvas.width, canvas.height);
      const png = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
      if (!png) throw new Error();
      return new File([png], archivo.name.replace(/\.svg$/i, "") + ".png", { type: "image/png" });
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  function configurar(widget) {
    const campo = widget.querySelector('input[type="file"]');
    const formulario = campo.form;
    const quitar = widget.querySelector('input[type="checkbox"]');
    const descartar = widget.querySelector("[data-descartar-imagen]");
    const estado = widget.querySelector("[data-estado-imagen]");
    let seleccion = 0;
    let procesando = null;
    let envioPendiente = null;

    function reiniciar() {
      seleccion++;
      procesando = null;
      envioPendiente = null;
      campo.setCustomValidity("");
      estado.textContent = "";
      estado.classList.remove("text-danger");
    }

    function descartarArchivo() {
      reiniciar();
      campo.value = "";
      descartar.hidden = true;
    }

    async function prepararSeleccion() {
      reiniciar();
      const archivo = campo.files[0];
      descartar.hidden = !archivo;
      if (!archivo) return;
      if (quitar) quitar.checked = false;
      if (!esSvg(archivo)) return;
      const turno = seleccion;
      procesando = archivo;
      estado.textContent = "Preparando la imagen…";
      try {
        const png = await convertirAPng(archivo);
        if (turno !== seleccion) return;
        const archivos = new DataTransfer();
        archivos.items.add(png);
        campo.files = archivos.files;
      } catch (error) {
        if (turno !== seleccion) return;
        procesando = null;
        envioPendiente = null;
        const mensaje = archivo.size > limiteBytes ? error.message :
          "No se pudo preparar el SVG. Elegí otra imagen o exportá el logo como PNG.";
        campo.setCustomValidity(mensaje);
        estado.classList.add("text-danger");
        estado.textContent = mensaje;
        return;
      }
      procesando = null;
      estado.textContent = "Imagen lista para guardar.";
      const envio = envioPendiente;
      envioPendiente = null;
      if (envio && formulario.requestSubmit) {
        formulario.requestSubmit(envio.boton?.form === formulario ? envio.boton : undefined);
      }
    }

    campo.addEventListener("change", prepararSeleccion);
    descartar.addEventListener("click", () => {
      descartarArchivo();
      campo.focus();
    });
    if (quitar) quitar.addEventListener("change", () => { if (quitar.checked) descartarArchivo(); });
    formulario.addEventListener("reset", descartarArchivo);
    formulario.addEventListener("submit", evento => {
      const archivo = campo.files[0];
      if (!esSvg(archivo)) return;
      evento.preventDefault();
      evento.stopImmediatePropagation();
      if (procesando !== archivo) prepararSeleccion();
      envioPendiente = { boton: evento.submitter };
    }, true);
  }

  document.querySelectorAll("[data-imagen-colonia]").forEach(widget => {
    if (!widget.dataset.imagenInicializada) {
      widget.dataset.imagenInicializada = "1";
      configurar(widget);
    }
  });
})();
