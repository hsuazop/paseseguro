(() => {
  const formulario = document.querySelector('form[data-contacto-hn]');
  if (!formulario) return;
  const identidad = formulario.elements.identidad;
  const celular = formulario.elements.telefono;

  function formatearIdentidad() {
    const anterior = identidad.value;
    const digitos = anterior.replace(/[\s-]/g, '');
    if (!/^\d{0,13}$/.test(digitos)) return;
    const grupos = [digitos.slice(0, 4), digitos.slice(4, 8), digitos.slice(8)];
    const nuevo = grupos.filter(Boolean).join('-');
    if (anterior === nuevo) return;

    const posicion = anterior.slice(0, identidad.selectionStart).replace(/\D/g, '').length;
    identidad.value = nuevo;
    const cursor = posicion + Number(posicion > 4) + Number(posicion > 8);
    identidad.setSelectionRange(cursor, cursor);
  }

  identidad.addEventListener('beforeinput', (evento) => {
    if (evento.inputType === 'insertText' && /[^\d-]/.test(evento.data || '')) {
      evento.preventDefault();
      return;
    }
    const cursor = identidad.selectionStart;
    if (cursor !== identidad.selectionEnd) return;
    if (evento.inputType === 'deleteContentBackward' && identidad.value[cursor - 1] === '-') {
      identidad.setSelectionRange(cursor - 1, cursor - 1);
    } else if (evento.inputType === 'deleteContentForward' && identidad.value[cursor] === '-') {
      identidad.setSelectionRange(cursor + 1, cursor + 1);
    }
  });
  identidad.addEventListener('paste', (evento) => {
    // Antes del maxlength del navegador, leer también los separadores del portapapeles.
    if (!evento.clipboardData) return;
    const texto = evento.clipboardData.getData('text/plain').trim();
    evento.preventDefault();
    identidad.setRangeText(texto, identidad.selectionStart, identidad.selectionEnd, 'end');
    identidad.dispatchEvent(new Event('input', {bubbles: true}));
  });
  identidad.addEventListener('input', formatearIdentidad);
  formatearIdentidad();

  function mostrarNumeroNacional() {
    const internacional = celular.value.trim().match(/^(?:\+|00)?504[\s-]*(\d{4}[\s-]?\d{4})$/);
    if (internacional) celular.value = internacional[1];
  }
  celular.addEventListener('input', mostrarNumeroNacional);
  mostrarNumeroNacional();
})();
