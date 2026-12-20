(() => {
  'use strict';
  const aviso = document.createElement('dialog');
  aviso.id = 'estado-carga';
  aviso.hidden = true;
  aviso.setAttribute('aria-labelledby', 'titulo-carga');
  aviso.innerHTML = '<span class="giro" aria-hidden="true"></span><h2 id="titulo-carga">Procesando tu solicitud</h2><p>Un momento, por favor…</p>';
  document.body.append(aviso);
  aviso.addEventListener('cancel', e => e.preventDefault());

  const resultado = document.createElement('dialog');
  resultado.className = 'resultado-solicitud';
  resultado.setAttribute('aria-labelledby', 'titulo-resultado');
  resultado.innerHTML = '<h2 id="titulo-resultado"></h2><p></p><button type="button">Entendido</button>';
  document.body.append(resultado);
  resultado.querySelector('button').addEventListener('click', () => resultado.close());
  function notificar(titulo, detalle) {
    resultado.querySelector('h2').textContent = titulo;
    resultado.querySelector('p').textContent = detalle;
    if (!resultado.open) resultado.showModal();
  }
  const pendientes = new Set();
  function visibilidad() {
    aviso.hidden = !pendientes.size;
    if (!aviso.hidden && !aviso.open) aviso.showModal();
    if (aviso.hidden && aviso.open) aviso.close();
  }
  function iniciar() {
    const tarea = Symbol();
    pendientes.add(tarea);
    visibilidad();
    return () => {
      pendientes.delete(tarea);
      visibilidad();
    };
  }
  async function durante(operacion) {
    const terminar = iniciar();
    try { return await operacion(); }
    finally { terminar(); }
  }
  window.cargaSolicitud = {iniciar, durante, notificar};
  const errores = document.querySelector('[data-form-errors], .errornote');
  const mensajes = [...document.querySelectorAll('[data-mensaje-servidor], .messagelist li')];
  if (errores || mensajes.length) {
    const detalle = [errores, ...mensajes, ...(errores?.matches('.errornote') ? document.querySelectorAll('.errorlist') : [])]
      .filter(Boolean).map(n => n.textContent.trim()).join('\n');
    const fallo = errores || mensajes.some(n => n.matches('.alert-error,.alert-danger,.error'));
    const confirmado = mensajes.some(n => n.matches('.alert-success,.success'));
    const advertencia = mensajes.some(n => n.matches('.alert-warning,.warning'));
    const titulo = fallo ? 'No se completó la solicitud'
      : advertencia ? 'Revisá el resultado de la solicitud'
      : confirmado ? 'Operación realizada con éxito' : 'Resultado de la solicitud';
    notificar(titulo, detalle);
  }

  let terminarNavegacion;
  function navegando() {
    terminarNavegacion?.();
    terminarNavegacion = iniciar();
    return terminarNavegacion;
  }
  function restablecer() {
    pendientes.clear();
    terminarNavegacion = null;
    visibilidad();
    if (resultado.open) resultado.close();
  }
  window.addEventListener('pagehide', restablecer);
  window.addEventListener('pageshow', e => { if (e.persisted) restablecer(); });
  function paginaInterna(url) {
    return url.origin === location.origin && /^https?:$/.test(url.protocol)
      && !(url.hash && url.pathname === location.pathname && url.search === location.search);
  }
  if (window.navigation) {
    navigation.addEventListener('navigate', e => {
      if (e.defaultPrevented || e.hashChange || e.downloadRequest != null || e.destination.sameDocument ||
          !paginaInterna(new URL(e.destination.url))) return;
      e.signal.addEventListener('abort', navegando(), {once: true});
    });
    navigation.addEventListener('navigateerror', e => {
      terminarNavegacion?.();
      if (e.error?.name !== 'AbortError') notificar('No se completó la solicitud', e.message || 'Compruebe la conexión y vuelva a intentarlo.');
    });
  } else {
    window.addEventListener('submit', e => {
      const form = e.target;
      const destino = e.submitter?.getAttribute('formtarget') ?? form.target;
      const metodo = e.submitter?.getAttribute('formmethod') ?? form.method;
      if (!e.defaultPrevented && metodo !== 'dialog' && (!destino || destino === '_self')) navegando();
    });
    window.addEventListener('keydown', e => { if (e.key === 'Escape') terminarNavegacion?.(); });
  }

  async function descargar(enlace) {
    const respuesta = await fetch(enlace.href);
    const archivo = respuesta.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/i);
    if (respuesta.redirected && !archivo) {
      location.assign(respuesta.url);
      return;
    }
    if (!respuesta.ok || !archivo) throw new Error('El servidor no entregó el archivo solicitado (HTTP ' + respuesta.status + ').');
    const url = URL.createObjectURL(await respuesta.blob());
    const descarga = document.createElement('a');
    descarga.href = url;
    descarga.download = archivo[1];
    document.body.append(descarga);
    descarga.click();
    descarga.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }
  window.addEventListener('click', e => {
    const enlace = e.target.closest?.('a[href]');
    if (!enlace || e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey ||
        enlace.hasAttribute('download') || (enlace.target && enlace.target !== '_self') ||
        !paginaInterna(new URL(enlace.href))) return;
    if (enlace.hasAttribute('data-descarga')) {
      e.preventDefault();
      enlace.parentElement.querySelector('[data-error-descarga]')?.remove();
      durante(() => descargar(enlace)).catch(fallo => {
        const error = document.createElement('span');
        error.dataset.errorDescarga = '';
        error.setAttribute('role', 'alert');
        error.textContent = fallo.message || 'Compruebe la conexión e intente de nuevo.';
        notificar('No se pudo descargar el archivo', error.textContent);
        enlace.after(error);
      });
    } else if (!window.navigation && !enlace.getAttribute('href').startsWith('#') && !enlace.hasAttribute('data-bs-toggle')) {
      navegando();
    }
  });

  // El autocompletado del administrador usa su propia instancia de jQuery.
  document.addEventListener('DOMContentLoaded', () => {
    const $ = window.django?.jQuery;
    if (!$) return;
    const peticiones = new WeakMap();
    $(document).on('ajaxSend', (_, xhr) => peticiones.set(xhr, iniciar()));
    $(document).on('ajaxComplete', (_, xhr) => peticiones.get(xhr)?.());
  });
})();
