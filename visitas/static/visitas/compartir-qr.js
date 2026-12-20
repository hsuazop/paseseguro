'use strict';

(async function prepararImagenQR() {
  if (!navigator.share || !navigator.canShare || typeof File === 'undefined') return;

  const descarga = document.getElementById('descargarQr');
  const boton = document.getElementById('shareBtn');
  const estado = document.getElementById('estadoCompartirQr');

  // Preparar el PNG antes del toque conserva el gesto que requiere el selector de aplicaciones.
  let archivo;
  try {
    const respuesta = await fetch(descarga.href, {mode: 'same-origin'});
    if (!respuesta.ok) throw new Error();
    const imagen = await respuesta.blob();
    if (imagen.type !== 'image/png' || !imagen.size) throw new Error();
    archivo = new File([imagen], descarga.download, {type: 'image/png'});
    if (!navigator.canShare({files: [archivo]})) return;
  } catch {
    estado.textContent = 'No se pudo preparar la imagen para compartir. Podés usar Descargar pase con QR.';
    return;
  }

  boton.hidden = false;
  boton.addEventListener('click', async () => {
    estado.textContent = '';
    boton.disabled = true;
    try {
      await navigator.share({files: [archivo]});
    } catch (error) {
      if (error.name !== 'AbortError') {
        estado.textContent = 'No se pudo compartir la imagen. Podés descargarla y adjuntarla al mensaje.';
      }
    } finally {
      boton.disabled = false;
    }
  });
})();
