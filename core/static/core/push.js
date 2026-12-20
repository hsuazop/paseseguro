(() => {
 'use strict';
 const panel=document.querySelector('[data-push-panel]');
 if(!panel) return;
 const residente=panel.hasAttribute('data-avisos-visita');
 const status=panel.querySelector('[data-push-status]'),button=panel.querySelector('[data-push-enable]');
 const csrf=panel.querySelector('[name=csrfmiddlewaretoken]').value;
 const api=async(url,data)=>{
  const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify(data),credentials:'same-origin',redirect:'error'});
  const result=await r.json();
  if(!r.ok) throw Error(result.error || 'No se pudo registrar el dispositivo. Intenta nuevamente.');
  return result;
 };
 const android = /Android/i.test(navigator.userAgent) || navigator.userAgentData?.platform === 'Android'
   || document.referrer.startsWith('android-app://com.paseseguro.app');
 const testButton=panel.querySelector('[data-push-test]');
 const disable=panel.querySelector('[data-push-disable]');
 const alPulsar = (control, accion) => control.addEventListener('click', async () => {
  control.disabled=true;
  try {
   if(window.cargaSolicitud) await window.cargaSolicitud.durante(accion);
   else await accion();
  } catch(e) {
   status.textContent=e.message;
   window.cargaSolicitud?.notificar('No se completó la solicitud', e.message);
  } finally { control.disabled=false; }
 });
 if(android){
  const abrir=panel.querySelector('[data-push-android]');
  const descripcion=residente ? 'Visitas, pagos, comunicados, respuestas a solicitudes y reservaciones.' : 'Emergencias SOS de tu residencial.';
  let vigente=false;
  const actualizar=async()=>{
   const r=await fetch('/push/config/?android=1',{cache:'no-store',redirect:'error'});
   const config=await r.json();
   vigente=config.activo;
   button.hidden=vigente;
   button.disabled=!config.configured;
   testButton.hidden=disable.hidden=!vigente;
   if(vigente) abrir.hidden=true;
   status.textContent=!config.configured ? 'El servicio de avisos de Android todavía no está configurado.' :
     (vigente ? 'Avisos de Android activos para esta sesión. ' : 'Activa los avisos en Residencial Segura 1.3.0 o posterior. ') + descripcion;
  };
  button.textContent='Activar avisos de Android';
  button.disabled=true;
  testButton.hidden=disable.hidden=true;
  testButton.textContent='Probar en 10 segundos';
  alPulsar(button,async()=>{
   const {codigo}=await api('/push/android/preparar/',{});
   abrir.href='intent://activar/'+codigo+'#Intent;scheme=residencialsegura;package=com.paseseguro.app;end';
   abrir.hidden=false;
   button.hidden=true;
   status.textContent='Pulsa Continuar y permite los avisos en Android. Si no se abre, actualiza la app. El enlace dura 3 minutos.';
   setTimeout(()=>{abrir.hidden=true;abrir.removeAttribute('href');button.hidden=vigente;},180000);
  });
  alPulsar(testButton,async()=>{status.textContent=(await api('/push/android/probar/',{})).mensaje;});
  alPulsar(disable,async()=>{
   await api('/push/desactivar/',{});
   await actualizar();
   status.textContent='Avisos de Android desactivados para esta sesión.';
  });
  const consultar=()=>actualizar().catch(()=>{status.textContent='No se pudo consultar el estado de los avisos. Vuelve a abrir la aplicación.';});
  consultar();
  document.addEventListener('visibilitychange',()=>{if(!document.hidden) consultar();});
  window.addEventListener('focus',consultar);
 } else {
 const supported='serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window && window.isSecureContext;
 if(!supported){status.textContent='Este navegador no permite push. Usa Chrome actualizado en Android y conexión HTTPS.';button.disabled=true;}
 const bind=async(ask)=>{
  if(ask && await Notification.requestPermission()!=='granted') throw Error('Permiso no concedido. Puedes habilitarlo en la configuración del navegador o de Android.');
  if(Notification.permission!=='granted') return;
  const r=await fetch('/push/config/',{cache:'no-store',redirect:'error'});const config=await r.json();
  if(!config.configured) throw Error('El servidor todavía no tiene configuradas las notificaciones.');
  await navigator.serviceWorker.register('/service-worker.js',{scope:'/'});
  const reg=await navigator.serviceWorker.ready;
  let sub=await reg.pushManager.getSubscription();
  if(!sub && !ask) return;
  if(!sub){const encoded=config.publicKey.replace(/-/g,'+').replace(/_/g,'/'); const bytes=Uint8Array.from(atob(encoded+'='.repeat((4-encoded.length%4)%4)),c=>c.charCodeAt(0));sub=await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:bytes});}
  await api('/push/suscribir/',sub.toJSON());
  status.textContent=residente ? 'Recibirás un aviso en este dispositivo cuando ingrese tu visita.' : 'Notificaciones habilitadas para esta sesión. Revisa sonido y vibración en Android.';
  if(residente){button.hidden=true;panel.querySelector('[data-push-disable]').hidden=false;}
 };
 alPulsar(button,()=>bind(true));
 if(testButton) testButton.disabled=!supported;
 if(testButton) alPulsar(testButton,async()=>{
   const reg=await navigator.serviceWorker.getRegistration('/');
   const sub=await reg?.pushManager.getSubscription();
   if(!sub || Notification.permission!=='granted') throw Error('Activa primero las notificaciones SOS.');
   const result=await api('/push/probar/',{endpoint:sub.endpoint});
   status.textContent=result.mensaje;
 });
 alPulsar(panel.querySelector('[data-push-disable]'),async()=>{
   await api('/push/desactivar/',{});
   const reg=await navigator.serviceWorker.getRegistration('/');
   const sub=await reg?.pushManager.getSubscription();
   await sub?.unsubscribe();
   reg?.active?.postMessage({type:'clear-sos'});
   status.textContent='Notificaciones desactivadas en este dispositivo.';
   if(residente){button.hidden=false;panel.querySelector('[data-push-disable]').hidden=true;}
 });
 if(supported && Notification.permission==='granted') bind(false).catch(e=>status.textContent=e.message);
 }
 if(residente) return;
 let seen=new Set();
 const refresh=async()=>{
  if(document.hidden)return;
  try{
   const r=await fetch('/guardia/sos/?format=json',{cache:'no-store',redirect:'error'});if(!r.ok)return;
   const {alertas}=await r.json();const list=panel.querySelector('[data-sos-live]');list.replaceChildren();
   for(const alert of alertas){const link=document.createElement('a');link.className='btn btn-outline-danger m-1';link.href=`/guardia/sos/${alert.id}/`;link.textContent=`${alert.estado==='NUEVA'?'SOS':'Atendiendo'} · ${alert.nombre} · Casa ${alert.casa}`;list.append(link);}
   if(alertas.some(a=>a.estado==='NUEVA'&&!seen.has(a.id))) navigator.vibrate?.([500,200,500]);
   seen=new Set(alertas.map(a=>a.id));
  }catch(_){}
 };
 refresh();setInterval(refresh,10000);document.addEventListener('visibilitychange',refresh);
 navigator.serviceWorker?.addEventListener('message',refresh);
 document.querySelectorAll('form[action$="/logout/"]').forEach(form=>form.addEventListener('submit',()=>navigator.serviceWorker?.controller?.postMessage({type:'clear-sos'})));
})();
