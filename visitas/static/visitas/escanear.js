(() => {
  const boton = document.querySelector('#activar-camara');
  const visor = document.querySelector('#visor');
  const estado = document.querySelector('#estado-lector');
  const lienzo = document.createElement('canvas');
  const contexto = lienzo.getContext('2d', {willReadFrequently: true});
  let camara, temporizador, intento = 0;

  function cerrar() {
    intento++;
    clearTimeout(temporizador);
    camara?.getTracks().forEach(pista => pista.stop());
    camara = null;
    visor.srcObject = null;
    visor.hidden = true;
    boton.disabled = false;
    boton.textContent = 'Escanear con la cámara';
    estado.textContent = '';
  }
  function leer() {
    if (visor.readyState >= 2 && visor.videoWidth) {
      const escala = Math.min(1, 800 / Math.max(visor.videoWidth, visor.videoHeight));
      lienzo.width = Math.round(visor.videoWidth * escala);
      lienzo.height = Math.round(visor.videoHeight * escala);
      contexto.drawImage(visor, 0, 0, lienzo.width, lienzo.height);
      const datos = contexto.getImageData(0, 0, lienzo.width, lienzo.height);
      const qr = jsQR(datos.data, datos.width, datos.height, {inversionAttempts:'dontInvert'});
      if (qr) {
        cerrar();
        document.querySelector('#codigo').value = qr.data;
        document.querySelector('#buscar-visita').requestSubmit();
        return;
      }
    }
    temporizador = setTimeout(leer, 160);
  }
  boton.addEventListener('click', async () => {
    if (camara) { cerrar(); return; }
    const actual = ++intento;
    boton.disabled = true;
    try {
      if (!window.jsQR || !contexto) throw Error();
      const flujo = await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:'environment'}}, audio:false});
      if (actual !== intento) { flujo.getTracks().forEach(pista => pista.stop()); return; }
      camara = flujo;
      visor.srcObject = flujo;
      visor.hidden = false;
      await visor.play();
      if (actual !== intento) return;
      estado.textContent = 'Apunta al QR de la invitación.';
      boton.textContent = 'Cerrar cámara';
      boton.disabled = false;
      leer();
    } catch {
      if (actual !== intento) return;
      cerrar();
      estado.textContent = 'No se pudo abrir la cámara. Revisa el permiso o escribe la clave de la invitación.';
    }
  });
  window.addEventListener('pagehide', cerrar);
  document.addEventListener('visibilitychange', () => { if (document.hidden) cerrar(); });
})();
