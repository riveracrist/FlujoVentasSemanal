/* Solo navegación y presentación. Los valores y gráficos vienen del JSON validado. */
(() => {
  'use strict';
  const vistas = [...document.querySelectorAll('.vista')];
  const enlaces = [...document.querySelectorAll('[data-vista]')];
  const velo = document.getElementById('velo');
  const sidebar = document.getElementById('sidebar');
  const menu = document.querySelector('[aria-controls="sidebar"]');
  const tooltip = document.getElementById('tooltip');
  menu.classList.add('menu');
  function cerrarMenu() {
    sidebar.classList.remove('abierta');
    velo.classList.remove('activo');
    menu.setAttribute('aria-expanded', 'false');
    menu.setAttribute('aria-label', 'Abrir navegación');
  }
  function navegar(enfocar = false) {
    const id = location.hash.slice(1);
    const vista = vistas.find(v => v.id === id) || vistas[0];
    vistas.forEach(v => { v.hidden = v !== vista; v.classList.toggle('activa', v === vista); });
    enlaces.forEach(a => {
      if (a.dataset.vista === vista.id) a.setAttribute('aria-current', 'page');
      else a.removeAttribute('aria-current');
    });
    document.getElementById('vista-actual').textContent = vista.querySelector('h1').childNodes[0].textContent;
    tooltip.hidden = true;
    cerrarMenu();
    if (enfocar) {
      vista.querySelector('h1').focus({preventScroll: true});
      window.scrollTo({top: 0, behavior: 'instant'});
    }
  }
  vistas.forEach(v => {
    const select = v.querySelector('select');
    function cambiarMetrica() {
      v.querySelectorAll('[data-metrica]').forEach(g => { g.hidden = g.dataset.metrica !== select.value; });
      tooltip.hidden = true;
    }
    select.addEventListener('change', cambiarMetrica);
    cambiarMetrica();
  });
  document.querySelectorAll('[data-grafico="lineas"]').forEach(panel => {
    const botones = [...panel.querySelectorAll('[data-serie]')];
    const aviso = panel.querySelector('[data-sin-series]');
    const contador = panel.querySelector('[data-series-contador]');
    function aplicar() {
      botones.forEach(boton => {
        const activa = boton.type === 'checkbox' ? boton.checked : boton.getAttribute('aria-pressed') === 'true';
        panel.querySelectorAll('[data-trazo]').forEach(trazo => {
          if (trazo.dataset.trazo !== boton.dataset.serie) return;
          if (activa) trazo.removeAttribute('display');
          else trazo.setAttribute('display', 'none');
        });
      });
      const activas = botones.filter(b => b.type === 'checkbox' ? b.checked : b.getAttribute('aria-pressed') === 'true').length;
      aviso.hidden = activas > 0;
      if (contador) contador.textContent = `${activas} de ${botones.length}`;
      tooltip.hidden = true;
    }
    botones.forEach(boton => boton.addEventListener(boton.type === 'checkbox' ? 'change' : 'click', () => {
      if (boton.type !== 'checkbox') boton.setAttribute('aria-pressed', String(boton.getAttribute('aria-pressed') !== 'true'));
      aplicar();
    }));
    panel.querySelectorAll('[data-series-accion]').forEach(boton => boton.addEventListener('click', () => {
      botones.forEach(b => b.type === 'checkbox' ? b.checked = boton.dataset.seriesAccion === 'mostrar' : b.setAttribute('aria-pressed', String(boton.dataset.seriesAccion === 'mostrar')));
      aplicar();
    }));
    aplicar();
  });
  window.addEventListener('hashchange', () => navegar(true));
  enlaces.forEach(a => a.addEventListener('click', () => {
    if (location.hash === a.hash) navegar(true);
  }));
  menu.addEventListener('click', () => {
    const abierta = sidebar.classList.toggle('abierta');
    velo.classList.toggle('activo', abierta);
    menu.setAttribute('aria-expanded', String(abierta));
    menu.setAttribute('aria-label', abierta ? 'Cerrar navegación' : 'Abrir navegación');
    if (abierta) enlaces[0].focus();
  });
  document.addEventListener('click', e => {
    if (!sidebar.contains(e.target) && !menu.contains(e.target)) cerrarMenu();
  });
  function mostrarTooltip(target, x, y) {
    tooltip.textContent = target.dataset.tip;
    tooltip.hidden = false;
    tooltip.style.left = Math.max(8, Math.min(x + 14, innerWidth - tooltip.offsetWidth - 8)) + 'px';
    tooltip.style.top = Math.max(8, Math.min(y + 14, innerHeight - tooltip.offsetHeight - 8)) + 'px';
  }
  document.querySelectorAll('[data-tip]').forEach(target => {
    target.addEventListener('pointerenter', e => mostrarTooltip(target, e.clientX, e.clientY));
    target.addEventListener('pointermove', e => mostrarTooltip(target, e.clientX, e.clientY));
    target.addEventListener('pointerleave', () => { tooltip.hidden = true; });
    target.addEventListener('focus', () => {
      const rect = target.getBoundingClientRect();
      mostrarTooltip(target, rect.x + rect.width / 2, rect.y);
    });
    target.addEventListener('blur', () => { tooltip.hidden = true; });
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      tooltip.hidden = true;
      if (sidebar.classList.contains('abierta')) { cerrarMenu(); menu.focus(); }
    }
  });
  navegar();
})();
