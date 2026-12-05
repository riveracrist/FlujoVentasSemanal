/* Pruebas de eventos del script incluido, sin dependencias externas.
 * El DOM mínimo permite comprobar estados; no sustituye una prueba visual. */
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');
const script = readFileSync(join(__dirname, '../src/ventas_semanales/dashboard.js'), 'utf8');
class Elemento {
  constructor() {
    this.attrs = {}; this.dataset = {}; this.eventos = {}; this.hidden = false;
    this.style = {}; this.offsetWidth = 220; this.offsetHeight = 40;
    const clases = new Set();
    this.classList = {add: c => clases.add(c), remove: c => clases.delete(c), contains: c => clases.has(c),
      toggle(c, fuerza) { const valor = fuerza === undefined ? !clases.has(c) : fuerza; valor ? clases.add(c) : clases.delete(c); return valor; }};
  }
  addEventListener(tipo, fn) { (this.eventos[tipo] ||= []).push(fn); }
  evento(tipo, data = {}) { (this.eventos[tipo] || []).forEach(fn => fn({target: this, ...data})); }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  removeAttribute(k) { delete this.attrs[k]; }
  focus() { this.enfocado = true; }
  contains(target) { return this === target; }
  getBoundingClientRect() { return {x: 30, y: 40, width: 10}; }
}
function iniciar(hash = '') {
  const enlaces = [], vistas = [];
  for (const [i, id] of ['consolidado', 'id1', 'id2', 'id3'].entries()) {
    const enlace = new Elemento(); enlace.dataset.vista = id; enlace.hash = '#' + id; enlaces.push(enlace);
    const vista = new Elemento(); vista.id = id;
    vista.titulo = new Elemento(); vista.titulo.childNodes = [{textContent: i ? 'Tienda ' + i : 'Consolidado'}];
    vista.select = new Elemento(); vista.select.value = 'ventas_cop';
    vista.graficos = ['ventas_cop', 'unidades', 'transacciones'].map(campo => {
      const g = new Elemento(); g.dataset.metrica = campo; return g;
    });
    vista.querySelector = selector => selector === 'h1' ? vista.titulo : vista.select;
    vista.querySelectorAll = () => vista.graficos;
    vistas.push(vista);
  }
  const ids = Object.fromEntries(['sidebar','velo','tooltip','vista-actual'].map(id => [id,new Elemento()]));
  const menu = new Elemento(), punto = new Elemento(); punto.dataset.tip = '<script>texto sin ejecutar</script> · 12 COP';
  const paneles = [0,1].map(() => {
    const panel = new Elemento();
    panel.botones = [0,1].map(i => {
      const b = new Elemento(); b.dataset.serie = String(i); b.attrs['aria-pressed'] = 'true'; return b;
    });
    panel.trazos = [0,1,0,1,0,1].map(i => {const t = new Elemento(); t.dataset.trazo = String(i); return t;});
    panel.acciones = ['mostrar','ocultar'].map(accion => {const b = new Elemento(); b.dataset.seriesAccion = accion; return b;});
    panel.aviso = new Elemento();
    panel.querySelector = () => panel.aviso;
    panel.querySelectorAll = s => s === '[data-serie]' ? panel.botones : s === '[data-trazo]' ? panel.trazos : panel.acciones;
    return panel;
  });
  const document = new Elemento();
  document.getElementById = id => ids[id];
  document.querySelector = () => menu;
  document.querySelectorAll = s => s === '.vista' ? vistas : s === '[data-vista]' ? enlaces : s === '[data-grafico="lineas"]' ? paneles : [punto];
  const window = new Elemento(); window.scrollTo = opts => { window.desplazamiento = opts; };
  const location = {hash};
  vm.runInNewContext(script, {document, window, location, innerWidth:390, innerHeight:844});
  return {paneles, enlaces, vistas, ids, menu, punto, document, window, location};
}
test('consolidado inicial y cambio de vistas con historial', () => {
  const d = iniciar();
  assert.deepEqual(d.vistas.map(v => v.hidden), [false,true,true,true]);
  assert.equal(d.enlaces[0].attrs['aria-current'], 'page');
  d.location.hash = '#id2'; d.window.evento('hashchange');
  assert.deepEqual(d.vistas.map(v => v.hidden), [true,true,false,true]);
  assert.equal(d.ids['vista-actual'].textContent, 'Tienda 2');
  assert.equal(d.enlaces[0].attrs['aria-current'], undefined);
  assert.equal(d.enlaces[2].attrs['aria-current'], 'page');
  assert.ok(d.vistas[2].titulo.enfocado);
  d.location.hash = '#consolidado'; d.window.evento('hashchange');
  assert.equal(d.vistas[0].hidden, false);
});
test('enlace directo y hash desconocido', () => {
  assert.equal(iniciar('#id3').vistas[3].hidden, false);
  assert.equal(iniciar('#desconocido').vistas[0].hidden, false);
});
test('selector independiente en cada tienda y métricas iniciales', () => {
  const d = iniciar();
  d.vistas.forEach(v => assert.deepEqual(v.graficos.map(g => g.hidden), [false,true,true]));
  d.vistas[1].select.value = 'unidades'; d.vistas[1].select.evento('change');
  assert.deepEqual(d.vistas[1].graficos.map(g => g.hidden), [true,false,true]);
  assert.deepEqual(d.vistas[0].graficos.map(g => g.hidden), [false,true,true]);
  d.vistas[1].select.value = 'transacciones'; d.vistas[1].select.evento('change');
  assert.deepEqual(d.vistas[1].graficos.map(g => g.hidden), [true,true,false]);
});
test('menú móvil, cierre exterior y Escape', () => {
  const d = iniciar();
  d.menu.evento('click');
  assert.equal(d.menu.attrs['aria-expanded'], 'true');
  assert.ok(d.ids.velo.classList.contains('activo'));
  d.document.evento('keydown', {key:'Escape'});
  assert.equal(d.menu.attrs['aria-expanded'], 'false');
  assert.ok(d.menu.enfocado);
  assert.ok(!d.ids.velo.classList.contains('activo'));
  d.menu.evento('click'); d.document.evento('click', {target:new Elemento()});
  assert.equal(d.menu.attrs['aria-expanded'], 'false');
});
test('tooltip seguro, teclado, escape y cambio de métrica', () => {
  const d = iniciar();
  d.punto.evento('focus');
  assert.equal(d.ids.tooltip.hidden, false);
  assert.equal(d.ids.tooltip.textContent, d.punto.dataset.tip);
  d.document.evento('keydown', {key:'Escape'}); assert.equal(d.ids.tooltip.hidden, true);
  d.punto.evento('pointerenter', {clientX:380,clientY:830});
  assert.equal(d.ids.tooltip.hidden, false);
  assert.ok(parseInt(d.ids.tooltip.style.left) >= 8);
  d.vistas[0].select.evento('change'); assert.equal(d.ids.tooltip.hidden, true);
});

test('líneas independientes, estado conservado y controles masivos', () => {
  const d=iniciar(), p=d.paneles[0], otro=d.paneles[1];
  p.botones[0].evento('click');
  assert.equal(p.botones[0].getAttribute('aria-pressed'),'false');
  assert.deepEqual(p.trazos.map(t=>t.attrs.display),['none',undefined,'none',undefined,'none',undefined]);
  assert.ok(otro.trazos.every(t=>t.attrs.display===undefined));
  d.vistas[0].select.evento('change');
  assert.equal(p.botones[0].getAttribute('aria-pressed'),'false');
  p.acciones[1].evento('click');
  assert.ok(p.trazos.every(t=>t.attrs.display==='none'));
  assert.equal(p.aviso.hidden,false);
  p.acciones[0].evento('click');
  assert.ok(p.trazos.every(t=>t.attrs.display===undefined));
  assert.equal(p.aviso.hidden,true);
});
