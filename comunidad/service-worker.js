'use strict';
// No caching of accounts, attachments or authenticated pages.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
const recuperacion = /*PANTALLA_RECUPERACION*/ "";
self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.mode !== 'navigate' || req.destination !== 'document' || new URL(req.url).origin !== self.location.origin) return;
  if (req.method === 'POST') {
    const tipo = req.headers.get('Content-Type')?.split(';', 1)[0].trim().toLowerCase();
    // El navegador conserva el cuerpo original al subir archivos, incluso si oculta esta cabecera.
    if (!tipo || tipo === 'multipart/form-data') return;
  }
  event.respondWith((async () => {
    try {
      const respuesta = await fetch(req);
      if (respuesta.status < 500) return respuesta;
    } catch (error) {
      if (req.signal.aborted) throw error;
    }
    return new Response(recuperacion.replace('data-interrumpida="0"', 'data-interrumpida="1"'), {
      headers: {'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store','Referrer-Policy':'no-referrer'}
    });
  })());
});
async function notificarIngreso(id) {
  if (!Number.isSafeInteger(id) || id <= 0) return;
  let aviso;
  try {
    const respuesta = await fetch(`/push/ingresos/${id}/`, {credentials:'same-origin',cache:'no-store',redirect:'manual'});
    if (respuesta.status >= 500) throw Error();
    if (!respuesta.ok) return;
    aviso = await respuesta.json();
  } catch {
    await self.registration.showNotification('Residencial Segura', {
      body:'Abre la aplicación para consultar tus avisos.', tag:`visita-${id}`, data:{url:'/'}
    });
    return;
  }
  await self.registration.showNotification('Tu visita ha ingresado', {
    body:aviso.body, tag:`visita-${id}`, icon:'/static/core/brand/icon-192.png', data:{url:aviso.url}
  });
}
self.addEventListener('push', event => {
  event.waitUntil((async () => {
    let payload;
    try { payload = event.data?.json(); } catch { return; }
    if (payload?.tipo === 'ingreso_visita') return notificarIngreso(payload.ingreso);
    try {
      if (payload?.tipo === 'prueba') {
        await self.registration.showNotification('Residencial Segura · Prueba de notificación', {
          body:'Prueba de aviso y vibración. No es una emergencia.', tag:'sos-prueba',
          renotify:true, vibrate:[500,200,500,200,800],
          icon:'/static/core/brand/icon-192.png', data:{url:'/guardia/sos/'}
        });
        return;
      }
      const id = payload?.alerta;
      if (!Number.isSafeInteger(id)) return;
      const response = await fetch(`/guardia/sos/${id}/datos/`, {credentials:'same-origin',cache:'no-store',redirect:'error'});
      if (response.status >= 500) throw Error('Servidor temporalmente no disponible');
      if (!response.ok) return;
      const data = await response.json();
      if (!data.active) return;
      await self.registration.showNotification(data.title, {
        body:data.body, tag:`sos-${id}`, renotify:true, requireInteraction:true,
        vibrate:[500,200,500,200,800], icon:'/static/core/brand/icon-192.png',
        data:{url:data.url}, actions:[{action:'abrir',title:'Ver emergencia'}]
      });
      for (const client of await self.clients.matchAll({type:'window'})) client.postMessage({type:'sos',id});
    } catch (_) {
      // A temporary network failure must not silently swallow an emergency.
      // Never include personal information without a fresh authorization check.
      await self.registration.showNotification('Residencial Segura · Revisar emergencias', {
        body:'Llegó un aviso. Abre la bandeja SOS para comprobarlo cuando tengas conexión.',
        tag:'sos-conexion', renotify:true, vibrate:[500,200,500,200,800],
        icon:'/static/core/brand/icon-192.png', data:{url:'/guardia/sos/'}
      });
    }
  })());
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil((async()=>{
    const url = new URL(event.notification.data?.url || '/guardia/sos/',self.location.origin);
    if(url.origin!==self.location.origin) return;
    const windows = await self.clients.matchAll({type:'window',includeUncontrolled:true});
    for(const win of windows) if(new URL(win.url).origin===url.origin) {await win.navigate(url.href);return win.focus();}
    return self.clients.openWindow(url.href);
  })());
});
self.addEventListener('message',event=>{
  if(event.data?.type==='clear-sos') event.waitUntil(self.registration.getNotifications().then(items=>items.forEach(n=>n.close())));
});
