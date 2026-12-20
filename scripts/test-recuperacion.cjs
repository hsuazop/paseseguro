const http = require('node:http');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const { chromium } = require('playwright');

const pantalla = fs.readFileSync('templates/recuperacion.html', 'utf8');
const worker = fs.readFileSync('comunidad/service-worker.js', 'utf8')
  .replace('/*PANTALLA_RECUPERACION*/ ""', JSON.stringify(pantalla));
let disponible = true, pagos = 0, cierres = 0;
const server = http.createServer((req, res) => {
  if (req.url === '/service-worker.js') { res.setHeader('Content-Type', 'application/javascript'); return res.end(worker); }
  if (req.url === '/pago' && req.method === 'POST') pagos++;
  if (!disponible) { res.writeHead(502); return res.end('502 Bad Gateway'); }
  if (req.url === '/inicio') { res.writeHead(302, {Location:'/login/'}); return res.end(); }
  if (req.url === '/sin-permiso') { res.writeHead(403); return res.end('Acceso denegado'); }
  if (req.url === '/recuperar/sesion/') {
    res.setHeader('Content-Type', 'application/json');
    if (req.method === 'POST') { cierres++; return res.end(JSON.stringify({login:'/login/'})); }
    return res.end(JSON.stringify({csrf:'prueba', sesion:'sesion'}));
  }
  res.setHeader('Content-Type', 'text/html; charset=utf-8');
  res.end('<form action="/pago" method="post"><button>Pagar</button></form>');
});

(async () => {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const browser = await chromium.launch({executablePath:process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe'});
  try {
    const pagina = await browser.newPage();
    const origen = 'http://127.0.0.1:' + server.address().port;
    await pagina.goto(origen);
    await pagina.evaluate(async () => {
      await navigator.serviceWorker.register('/service-worker.js');
      await navigator.serviceWorker.ready;
      if (!navigator.serviceWorker.controller) await new Promise(resolve => navigator.serviceWorker.oncontrollerchange = resolve);
    });
    await pagina.goto(origen + '/inicio');
    assert.equal(pagina.url(), origen + '/login/');
    assert.equal((await pagina.goto(origen + '/sin-permiso')).status(), 403);
    await pagina.goto(origen);
    disponible = false;
    await pagina.getByRole('button', {name:'Pagar'}).click();
    await pagina.getByText('Estamos recuperando la conexión').waitFor();
    await pagina.getByRole('button', {name:'Reintentar ahora'}).waitFor();
    disponible = true;
    await pagina.getByRole('button', {name:'Reintentar ahora'}).click();
    await pagina.waitForURL(origen + '/login/');
    assert.equal(pagos, 1);
    assert.equal(cierres, 1);
    console.log('Verificados 502 en POST, recuperación, login, redirección y permisos.');
  } finally {
    await browser.close();
    server.close();
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
