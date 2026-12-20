// Composición original para Google Play con el escudo del portal.
const fs = require('node:fs');
const path = require('node:path');
const { createCanvas } = require('@napi-rs/canvas');
const base = path.resolve(__dirname, '..');
const destino = path.join(base,'output', 'Google Play');
const marca = path.join(base, 'core', 'static', 'core', 'brand');
fs.mkdirSync(destino, { recursive: true });
fs.copyFileSync(path.join(marca, 'icon-512.png'), path.join(destino, 'icono-512.png'));
const lienzo = createCanvas(1024, 500);
const ctx = lienzo.getContext('2d');
const degradado = ctx.createLinearGradient(0, 0, 980, 535);
degradado.addColorStop(0,'#0d2947');
degradado.addColorStop(.57,'#153b63');
degradado.addColorStop(1,'#075aa6');
ctx.fillStyle=degradado;
ctx.fillRect(0, 0, 1024, 500);
const arco=(r, color, relleno=false)=>{
  ctx.beginPath();
  ctx.arc(785,238,r,0,2*Math.PI);
  if(relleno){ctx.fillStyle=color; ctx.fill();}
  else {ctx.lineWidth=1.2;ctx.strokeStyle=color;ctx.stroke();}
};
arco(310,'#62b5da0a',true);
arco(238,'#72d5ed30');
arco(192,'#72d5ed45');
arco(150,'#72d5ed19',true);
const {Path2D}=require('@napi-rs/canvas');
const svg=fs.readFileSync(path.join(marca,'icon.svg'),'utf8');
const formas=Array.from(svg.matchAll(/<path d="([^"]+)"/g),m=>new Path2D(m[1]));
if(formas.length!==2) throw Error('Revisar el escudo de la aplicación');
ctx.save();
ctx.translate(785,238);
ctx.scale(.695,.695);
ctx.translate(-256,-259);
ctx.lineJoin='round';
ctx.lineCap='round';
ctx.fillStyle='#ffffff0f';ctx.fill(formas[0]);
ctx.lineWidth=18;ctx.strokeStyle='white';ctx.stroke(formas[0]);
ctx.lineWidth=23;ctx.strokeStyle='#72d5ed';ctx.stroke(formas[1]);
ctx.restore();
ctx.fillStyle='white';
ctx.font='bold 80px "Segoe UI", sans-serif';
ctx.fillText('Residencial',78,191);
ctx.fillText('Segura',78,278);
ctx.fillStyle='#72d5ed';ctx.fillRect(82,312,58,5);
ctx.font='28px "Segoe UI", sans-serif';
ctx.fillStyle='#e4f4ff';
ctx.fillText('Visitas, cuotas y comunidad',80,380);
// Google Play requiere un gráfico opaco en RGB.
const sharp = require('sharp');
const pixeles = ctx.getImageData(0, 0, 1024, 500);
sharp(Buffer.from(pixeles.data), {raw:{width:1024,height:500,channels:4}})
  .removeAlpha().png().toFile(path.join(destino,'grafico-1024x500.png'))
  .catch(error=>{console.error(error);process.exitCode=1;});
