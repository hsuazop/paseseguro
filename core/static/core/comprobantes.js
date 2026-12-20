(() => {
  const modal = document.getElementById('vista-comprobante');
  if (!modal) return;
  const image = modal.querySelector('[data-preview-image]');
  const pdf = modal.querySelector('[data-preview-pdf]');
  let finalizar;
  modal.addEventListener('show.bs.modal', event => {
    const button = event.relatedTarget;
    const url = button?.dataset.previewUrl;
    if (!url) { event.preventDefault(); return; }
    const isImage = button.dataset.previewType === 'image';
    image.hidden = !isImage; pdf.hidden = isImage;
    const archivo = isImage ? image : pdf;
    finalizar?.();
    const terminar = window.cargaSolicitud?.iniciar();
    finalizar = () => {
      archivo.removeEventListener('load', finalizar);
      archivo.removeEventListener('error', finalizar);
      terminar?.();
      finalizar = null;
    };
    archivo.addEventListener('load', finalizar);
    archivo.addEventListener('error', finalizar);
    archivo.src = url;
    modal.querySelector('[data-preview-link]').href = button.dataset.originalUrl;
  });
  modal.addEventListener('hidden.bs.modal', () => {
    finalizar?.();
    image.removeAttribute('src'); pdf.removeAttribute('src');
  });

  document.querySelectorAll('[data-reemplazo-comprobante]').forEach(panel => {
    const entrada = panel.querySelector('input[type="file"]');
    const descartar = panel.querySelector('[data-descartar-reemplazo]');
    const vista = panel.querySelector('[data-vista-reemplazo]');
    const miniatura = vista.querySelector('img');
    const aviso = panel.querySelector('[data-aviso-vista]');
    const extensionesImagen = entrada.accept.split(',').filter(tipo => tipo.startsWith('.') && tipo !== '.pdf');
    let urlLocal;
    entrada.addEventListener('change', () => {
      if (urlLocal) URL.revokeObjectURL(urlLocal);
      urlLocal = undefined;
      miniatura.removeAttribute('src');
      vista.hidden = true;
      aviso.hidden = true;
      const archivo = entrada.files[0];
      descartar.hidden = !archivo;
      if (archivo) {
        panel.querySelector('[data-reintentar-archivo]')?.remove();
        const nombre = archivo.name.toLowerCase();
        const esImagen = archivo.type.startsWith('image/') || extensionesImagen.some(ext => nombre.endsWith(ext));
        if (esImagen && archivo.size <= 128 * 1024 * 1024) {
          urlLocal = URL.createObjectURL(archivo);
          miniatura.src = urlLocal;
          vista.hidden = false;
        } else if (!esImagen && archivo.type !== 'application/pdf' && !nombre.endsWith('.pdf')) {
          aviso.hidden = false;
        }
      }
    });
    miniatura.addEventListener('error', () => {
      if (urlLocal && miniatura.getAttribute('src') === urlLocal) {
        vista.hidden = true;
        aviso.hidden = false;
      }
    });
    descartar.addEventListener('click', () => {
      entrada.value = '';
      entrada.dispatchEvent(new Event('change'));
      entrada.focus();
    });
  });
})();
