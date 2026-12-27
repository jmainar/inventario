'use strict';

/* =========================================================================
   Inventario personal - interfaz (JavaScript vanilla, sin dependencias)
   ========================================================================= */

const estado = {
  categorias: [],
  ubicaciones: [],
  items: [],
  filtros: { q: '', categoria_id: '', ubicacion_id: '' },
  vista: 'inventario',
  ubicacionSeleccionada: null,
  expandidas: new Set(),
  arbolInicializado: false,
  itemEditando: null,
  fotoPendiente: null,
  fotoQuitar: false,
  fotoPreviewUrl: null,
  categoriaEditando: null,
  ubicacionEditando: null,
};

/* ------------------------------- utilidades ------------------------------ */

const $ = (sel, raiz = document) => raiz.querySelector(sel);
const $$ = (sel, raiz = document) => Array.from(raiz.querySelectorAll(sel));

function el(tag, clase, texto) {
  const nodo = document.createElement(tag);
  if (clase) nodo.className = clase;
  if (texto !== undefined && texto !== null) nodo.textContent = texto;
  return nodo;
}

function botonIcono(simbolo, titulo, accion) {
  const b = el('button', 'btn-icono', simbolo);
  b.type = 'button';
  b.title = titulo;
  b.setAttribute('aria-label', titulo);
  b.addEventListener('click', (e) => { e.stopPropagation(); accion(); });
  return b;
}

async function api(ruta, opciones = {}) {
  let resp;
  try {
    resp = await fetch(ruta, opciones);
  } catch (err) {
    throw new Error('No se pudo conectar con el servidor local. ¿Sigue abierta la ventana de la app?');
  }
  if (resp.status === 204) return null;
  const tipo = resp.headers.get('content-type') || '';
  let datos = null;
  if (tipo.includes('application/json')) {
    try { datos = await resp.json(); } catch (err) { datos = null; }
  } else {
    datos = await resp.text();
  }
  if (!resp.ok) {
    const msg = (datos && typeof datos === 'object' && datos.error) ? datos.error : ('Error ' + resp.status);
    throw new Error(msg);
  }
  return datos;
}

function jsonOpciones(metodo, cuerpo) {
  return {
    method: metodo,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(cuerpo),
  };
}

function aviso(mensaje, tipo = 'ok') {
  const cont = $('#avisos');
  const nodo = el('div', 'aviso ' + (tipo === 'error' ? 'aviso-error' : 'aviso-ok'), mensaje);
  cont.appendChild(nodo);
  setTimeout(() => {
    nodo.classList.add('saliendo');
    setTimeout(() => nodo.remove(), 320);
  }, 3600);
}

function mostrarError(id, mensaje) {
  const nodo = $('#' + id);
  nodo.textContent = mensaje;
  nodo.classList.remove('oculto');
}

function ocultarError(id) {
  const nodo = $('#' + id);
  nodo.textContent = '';
  nodo.classList.add('oculto');
}

/* --------------------------------- modales -------------------------------- */

function abrirModal(id) {
  $('#' + id).classList.remove('oculto');
  document.body.classList.add('con-modal');
}

function cerrarModal(id) {
  $('#' + id).classList.add('oculto');
  if (!$$('.fondo-modal:not(.oculto)').length) document.body.classList.remove('con-modal');
}

let resolverConfirmacion = null;

function confirmar(titulo, mensaje, textoBoton = 'Confirmar') {
  return new Promise((resolve) => {
    resolverConfirmacion = resolve;
    $('#titulo-confirmar').textContent = titulo;
    $('#mensaje-confirmar').textContent = mensaje;
    $('#btn-confirmar-si').textContent = textoBoton;
    abrirModal('modal-confirmar');
    $('#btn-confirmar-si').focus();
  });
}

function resolverConfirmar(valor) {
  const r = resolverConfirmacion;
  resolverConfirmacion = null;
  cerrarModal('modal-confirmar');
  if (r) r(valor);
}

/** Cierre solicitado por el usuario (X, Cancelar, fondo o Escape). */
function solicitarCierre(id) {
  if (id === 'modal-confirmar') {
    resolverConfirmar(false);
    return;
  }
  cerrarModal(id);
}

/* ------------------------ datos derivados de ubicaciones ------------------ */

function hijosDe(padreId) {
  return estado.ubicaciones
    .filter((u) => (u.padre_id ?? null) === (padreId ?? null))
    .sort((a, b) => a.nombre.localeCompare(b.nombre, 'es', { sensitivity: 'base' }) || a.id - b.id);
}

function aplanar(padreId = null, profundidad = 0, acumulado = []) {
  for (const u of hijosDe(padreId)) {
    acumulado.push(Object.assign({}, u, { profundidad }));
    aplanar(u.id, profundidad + 1, acumulado);
  }
  return acumulado;
}

function descendientesDe(id) {
  const resultado = new Set();
  const pendientes = [id];
  while (pendientes.length) {
    const actual = pendientes.pop();
    for (const u of estado.ubicaciones) {
      if ((u.padre_id ?? null) === actual && !resultado.has(u.id)) {
        resultado.add(u.id);
        pendientes.push(u.id);
      }
    }
  }
  return resultado;
}

function rutaDe(id) {
  const porId = new Map(estado.ubicaciones.map((u) => [u.id, u]));
  const partes = [];
  const vistos = new Set();
  let actual = id;
  while (actual !== null && actual !== undefined && porId.has(actual) && !vistos.has(actual)) {
    vistos.add(actual);
    const nodo = porId.get(actual);
    partes.push(nodo.nombre);
    actual = nodo.padre_id ?? null;
  }
  return partes.reverse().join(' > ');
}

function prefijoSelect(u) {
  return '\u00A0\u00A0'.repeat(u.profundidad) + (u.profundidad ? '↳ ' : '') + u.nombre;
}

/* ------------------------------ selectores -------------------------------- */

function llenarSelectCategoria(sel, valor, conTodas) {
  sel.textContent = '';
  const o0 = el('option', '', conTodas ? 'Todas las categorías' : 'Sin categoría');
  o0.value = '';
  sel.appendChild(o0);
  if (conTodas) {
    const oSin = el('option', '', 'Sin categoría');
    oSin.value = 'sin';
    sel.appendChild(oSin);
  }
  for (const c of estado.categorias) {
    const o = el('option', '', c.nombre);
    o.value = String(c.id);
    sel.appendChild(o);
  }
  sel.value = valor;
  if (sel.selectedIndex === -1) sel.value = '';
}

function llenarSelectUbicacion(sel, valor, modo) {
  sel.textContent = '';
  const o0 = el('option', '', modo === 'filtro' ? 'Todas las ubicaciones' : 'Sin ubicación');
  o0.value = '';
  sel.appendChild(o0);
  if (modo === 'filtro') {
    const oSin = el('option', '', 'Sin ubicación');
    oSin.value = 'sin';
    sel.appendChild(oSin);
  }
  for (const u of aplanar()) {
    const o = el('option', '', prefijoSelect(u));
    o.value = String(u.id);
    sel.appendChild(o);
  }
  sel.value = valor;
  if (sel.selectedIndex === -1) sel.value = '';
}

function renderSelectores() {
  llenarSelectCategoria($('#filtro-categoria'), String(estado.filtros.categoria_id), true);
  llenarSelectUbicacion($('#filtro-ubicacion'), String(estado.filtros.ubicacion_id), 'filtro');
}

function sanitizarFiltros() {
  const f = estado.filtros;
  if (f.categoria_id && f.categoria_id !== 'sin' && !estado.categorias.some((c) => String(c.id) === String(f.categoria_id))) {
    f.categoria_id = '';
  }
  if (f.ubicacion_id && f.ubicacion_id !== 'sin' && !estado.ubicaciones.some((u) => String(u.id) === String(f.ubicacion_id))) {
    f.ubicacion_id = '';
  }
}

/* ------------------------------- carga de datos --------------------------- */

function parametrosItems() {
  const p = new URLSearchParams();
  const f = estado.filtros;
  if (f.q.trim()) p.set('q', f.q.trim());
  if (f.categoria_id === 'sin') p.set('sin_categoria', '1');
  else if (f.categoria_id) p.set('categoria_id', f.categoria_id);
  if (f.ubicacion_id === 'sin') p.set('sin_ubicacion', '1');
  else if (f.ubicacion_id) p.set('ubicacion_id', f.ubicacion_id);
  return p.toString();
}

async function cargarItems() {
  sanitizarFiltros();
  const qs = parametrosItems();
  estado.items = await api('/api/items' + (qs ? '?' + qs : ''));
  renderTablaItems();
}

async function recargarTodo() {
  const [categorias, ubicaciones] = await Promise.all([api('/api/categorias'), api('/api/ubicaciones')]);
  estado.categorias = categorias;
  estado.ubicaciones = ubicaciones;
  if (estado.ubicacionSeleccionada !== null && !ubicaciones.some((u) => u.id === estado.ubicacionSeleccionada)) {
    estado.ubicacionSeleccionada = null;
  }
  sanitizarFiltros();
  if (!estado.arbolInicializado) {
    estado.expandidas = new Set(ubicaciones.filter((u) => ubicaciones.some((h) => h.padre_id === u.id)).map((u) => u.id));
    estado.arbolInicializado = true;
  }
  renderSelectores();
  renderCategorias();
  renderArbol();
  await Promise.all([cargarItems(), cargarDetalleUbicacion()]);
}

/* --------------------------------- ítems ---------------------------------- */

function renderTablaItems() {
  const cuerpo = $('#cuerpo-items');
  cuerpo.textContent = '';
  const totalUnidades = estado.items.reduce((suma, it) => suma + it.cantidad, 0);
  $('#resumen-inventario').textContent =
    `${estado.items.length} ${estado.items.length === 1 ? 'ítem' : 'ítems'}, ` +
    `${totalUnidades} ${totalUnidades === 1 ? 'unidad' : 'unidades'}`;

  if (!estado.items.length) {
    const tr = el('tr');
    const td = el('td', 'celda-vacia', 'No hay ítems para mostrar.');
    td.colSpan = 6;
    tr.appendChild(td);
    cuerpo.appendChild(tr);
    return;
  }

  for (const it of estado.items) {
    const tr = el('tr');

    const tdFoto = el('td', 'celda-foto');
    if (it.foto_url) {
      const img = el('img', 'miniatura');
      img.src = it.foto_url;
      img.alt = 'Foto de ' + it.nombre;
      img.loading = 'lazy';
      tdFoto.appendChild(img);
    } else {
      tdFoto.appendChild(el('span', 'sin-foto', '—'));
    }
    tr.appendChild(tdFoto);

    const tdNombre = el('td');
    tdNombre.appendChild(el('div', 'nombre-item', it.nombre));
    if (it.observaciones) {
      const obs = el('div', 'obs-item', it.observaciones);
      obs.title = it.observaciones;
      tdNombre.appendChild(obs);
    }
    tr.appendChild(tdNombre);

    tr.appendChild(el('td', it.categoria_nombre ? '' : 'texto-tenue', it.categoria_nombre || 'Sin categoría'));
    tr.appendChild(el('td', it.ubicacion_ruta ? '' : 'texto-tenue', it.ubicacion_ruta || 'Sin ubicación'));
    tr.appendChild(el('td', 'num', String(it.cantidad)));

    const tdAcciones = el('td', 'celda-acciones');
    const bEditar = el('button', 'btn btn-pequeno', 'Editar');
    bEditar.type = 'button';
    bEditar.addEventListener('click', () => abrirModalItem(it));
    const bEliminar = el('button', 'btn btn-pequeno btn-peligro-suave', 'Eliminar');
    bEliminar.type = 'button';
    bEliminar.addEventListener('click', () => eliminarItem(it));
    tdAcciones.append(bEditar, bEliminar);
    tr.appendChild(tdAcciones);

    cuerpo.appendChild(tr);
  }
}

function mostrarPreview(url) {
  const img = $('#item-foto-preview');
  if (url) {
    img.src = url;
    img.classList.remove('oculto');
  } else {
    img.removeAttribute('src');
    img.classList.add('oculto');
  }
  $('#btn-quitar-foto').disabled = !url;
}

function abrirModalItem(item) {
  const esNuevo = !item;
  if (estado.fotoPreviewUrl) {
    URL.revokeObjectURL(estado.fotoPreviewUrl);
    estado.fotoPreviewUrl = null;
  }
  estado.itemEditando = item || null;
  estado.fotoPendiente = null;
  estado.fotoQuitar = false;

  $('#titulo-modal-item').textContent = esNuevo ? 'Nuevo ítem' : 'Editar ítem';
  $('#item-nombre').value = esNuevo ? '' : item.nombre;

  const catPreferida = esNuevo
    ? (/^\d+$/.test(estado.filtros.categoria_id) ? estado.filtros.categoria_id : '')
    : String(item.categoria_id ?? '');
  llenarSelectCategoria($('#item-categoria'), catPreferida, false);

  const ubiPreferida = esNuevo
    ? (/^\d+$/.test(estado.filtros.ubicacion_id) ? estado.filtros.ubicacion_id : '')
    : String(item.ubicacion_id ?? '');
  llenarSelectUbicacion($('#item-ubicacion'), ubiPreferida, 'item');

  $('#item-cantidad').value = esNuevo ? '1' : String(item.cantidad);
  $('#item-observaciones').value = esNuevo ? '' : item.observaciones;
  $('#item-foto').value = '';
  mostrarPreview(esNuevo ? null : item.foto_url);
  ocultarError('item-error');

  abrirModal('modal-item');
  $('#item-nombre').focus();
}

async function eliminarItem(it) {
  const ok = await confirmar(
    'Eliminar ítem',
    `¿Eliminar "${it.nombre}" (cantidad ${it.cantidad})?\nEsta acción no se puede deshacer.`,
    'Eliminar'
  );
  if (!ok) return;
  try {
    await api('/api/items/' + it.id, { method: 'DELETE' });
    aviso('Ítem eliminado.');
    await recargarTodo();
  } catch (err) {
    aviso(err.message, 'error');
  }
}

/* ------------------------------ ubicaciones ------------------------------- */

function renderArbol() {
  const cont = $('#arbol-ubicaciones');
  cont.textContent = '';
  if (!estado.ubicaciones.length) {
    cont.appendChild(el('p', 'vacio', 'Todavía no hay ubicaciones. Creá la primera con "Nueva ubicación" (ej.: Living, Garage, Cocina).'));
    return;
  }
  cont.appendChild(renderNodos(null));
}

function renderNodos(padreId) {
  const lista = el('ul', 'nodos-arbol');
  for (const u of hijosDe(padreId)) {
    const li = el('li', 'nodo-arbol');
    const hijos = hijosDe(u.id);
    const fila = el('div', 'fila-nodo' + (estado.ubicacionSeleccionada === u.id ? ' seleccionado' : ''));

    const toggle = el('button', 'toggle-nodo');
    toggle.type = 'button';
    if (hijos.length) {
      const expandido = estado.expandidas.has(u.id);
      toggle.textContent = expandido ? '▾' : '▸';
      toggle.setAttribute('aria-label', expandido ? 'Colapsar' : 'Expandir');
      toggle.addEventListener('click', (e) => {
        e.stopPropagation();
        if (estado.expandidas.has(u.id)) estado.expandidas.delete(u.id);
        else estado.expandidas.add(u.id);
        renderArbol();
      });
    } else {
      toggle.textContent = '•';
      toggle.classList.add('hoja');
      toggle.disabled = true;
      toggle.tabIndex = -1;
    }
    fila.appendChild(toggle);

    const nombreBtn = el('button', 'nombre-nodo', u.nombre);
    nombreBtn.type = 'button';
    nombreBtn.addEventListener('click', () => seleccionarUbicacion(u.id));
    fila.appendChild(nombreBtn);

    if (u.tipo) fila.appendChild(el('span', 'etiqueta-tipo etiqueta-' + u.tipo, u.tipo));

    const contador = el('span', 'contador-nodo', String(u.items_subarbol));
    contador.title = `${u.items_directos} aquí, ${u.items_subarbol} en total (con sububicaciones)`;
    fila.appendChild(contador);

    const acciones = el('span', 'acciones-nodo');
    acciones.append(
      botonIcono('＋', 'Nueva sububicación', () => abrirModalUbicacion(null, { padre_id: u.id })),
      botonIcono('✎', 'Editar ubicación', () => abrirModalUbicacion(u)),
      botonIcono('🗑', 'Eliminar ubicación', () => eliminarUbicacion(u)),
    );
    fila.appendChild(acciones);

    fila.addEventListener('click', (e) => {
      if (!e.target.closest('button')) seleccionarUbicacion(u.id);
    });

    li.appendChild(fila);
    if (hijos.length && estado.expandidas.has(u.id)) li.appendChild(renderNodos(u.id));
    lista.appendChild(li);
  }
  return lista;
}

function seleccionarUbicacion(id) {
  estado.ubicacionSeleccionada = id;
  renderArbol();
  cargarDetalleUbicacion();
}

async function cargarDetalleUbicacion() {
  const cont = $('#detalle-ubicacion');
  cont.textContent = '';
  const id = estado.ubicacionSeleccionada;
  if (id === null) {
    cont.appendChild(el('p', 'vacio', 'Seleccioná una ubicación del árbol para ver su contenido.'));
    return;
  }
  const u = estado.ubicaciones.find((x) => x.id === id);
  if (!u) {
    estado.ubicacionSeleccionada = null;
    cont.appendChild(el('p', 'vacio', 'Seleccioná una ubicación del árbol para ver su contenido.'));
    return;
  }

  let items;
  try {
    items = await api('/api/items?ubicacion_id=' + id);
  } catch (err) {
    cont.appendChild(el('p', 'vacio', err.message));
    return;
  }

  cont.appendChild(el('h3', 'titulo-detalle', rutaDe(id)));
  cont.appendChild(el(
    'p', 'meta-detalle',
    `${u.items_directos} ${u.items_directos === 1 ? 'ítem' : 'ítems'} en esta ubicación · ` +
    `${u.items_subarbol} en total contando sububicaciones`
  ));

  const bVer = el('button', 'btn btn-secundario', 'Ver en Inventario');
  bVer.type = 'button';
  bVer.addEventListener('click', () => {
    estado.filtros = { q: '', categoria_id: '', ubicacion_id: String(id) };
    $('#filtro-q').value = '';
    renderSelectores();
    cambiarVista('inventario');
    cargarItems().catch((err) => aviso(err.message, 'error'));
  });
  cont.appendChild(bVer);

  if (!items.length) {
    cont.appendChild(el('p', 'vacio', 'No hay ítems en esta ubicación ni en sus sububicaciones.'));
    return;
  }

  const lista = el('ul', 'lista-detalle');
  for (const it of items) {
    const li = el('li', 'item-detalle');
    if (it.foto_url) {
      const img = el('img', 'miniatura-pequena');
      img.src = it.foto_url;
      img.alt = '';
      img.loading = 'lazy';
      li.appendChild(img);
    }
    const info = el('div', 'info-detalle');
    info.appendChild(el('div', 'nombre-item', it.nombre));
    info.appendChild(el('div', 'texto-tenue', `${it.categoria_nombre || 'Sin categoría'} · ${it.ubicacion_ruta || 'Sin ubicación'}`));
    li.appendChild(info);
    li.appendChild(el('span', 'cantidad-detalle', '× ' + it.cantidad));
    const bEditar = el('button', 'btn btn-pequeno', 'Editar');
    bEditar.type = 'button';
    bEditar.addEventListener('click', () => abrirModalItem(it));
    li.appendChild(bEditar);
    lista.appendChild(li);
  }
  cont.appendChild(lista);
}

function abrirModalUbicacion(ubi, prefill = {}) {
  estado.ubicacionEditando = ubi || null;
  $('#titulo-modal-ubicacion').textContent = ubi ? 'Editar ubicación' : 'Nueva ubicación';
  $('#ubicacion-nombre').value = ubi ? ubi.nombre : '';
  $('#ubicacion-tipo').value = ubi ? (ubi.tipo || '') : (prefill.tipo || '');

  const sel = $('#ubicacion-padre');
  sel.textContent = '';
  const optRaiz = el('option', '', 'Ninguna (ubicación de primer nivel)');
  optRaiz.value = '';
  sel.appendChild(optRaiz);

  const excluidos = new Set();
  if (ubi) {
    excluidos.add(ubi.id);
    for (const d of descendientesDe(ubi.id)) excluidos.add(d);
  }
  for (const u of aplanar()) {
    if (excluidos.has(u.id)) continue;
    const o = el('option', '', prefijoSelect(u));
    o.value = String(u.id);
    sel.appendChild(o);
  }
  const padreInicial = ubi ? (ubi.padre_id ?? '') : (prefill.padre_id ?? '');
  sel.value = String(padreInicial);
  if (sel.selectedIndex === -1) sel.value = '';

  ocultarError('ubicacion-error');
  abrirModal('modal-ubicacion');
  $('#ubicacion-nombre').focus();
  $('#ubicacion-nombre').select();
}

async function eliminarUbicacion(u) {
  const ok = await confirmar(
    'Eliminar ubicación',
    `¿Eliminar la ubicación "${u.nombre}"?\nSolo es posible si no tiene ítems ni sububicaciones.`,
    'Eliminar'
  );
  if (!ok) return;
  try {
    await api('/api/ubicaciones/' + u.id, { method: 'DELETE' });
    aviso('Ubicación eliminada.');
    if (estado.ubicacionSeleccionada === u.id) estado.ubicacionSeleccionada = null;
    await recargarTodo();
  } catch (err) {
    aviso(err.message, 'error');
  }
}

/* ------------------------------ categorías -------------------------------- */

function renderCategorias() {
  const cuerpo = $('#cuerpo-categorias');
  cuerpo.textContent = '';
  if (!estado.categorias.length) {
    const tr = el('tr');
    const td = el('td', 'celda-vacia', 'No hay categorías. Creá la primera con "Nueva categoría".');
    td.colSpan = 3;
    tr.appendChild(td);
    cuerpo.appendChild(tr);
    return;
  }
  for (const c of estado.categorias) {
    const tr = el('tr');
    tr.appendChild(el('td', 'nombre-item', c.nombre));
    tr.appendChild(el('td', 'num', String(c.items_count)));

    const tdAcciones = el('td', 'celda-acciones');
    const bRenombrar = el('button', 'btn btn-pequeno', 'Renombrar');
    bRenombrar.type = 'button';
    bRenombrar.addEventListener('click', () => abrirModalCategoria(c));
    const bEliminar = el('button', 'btn btn-pequeno btn-peligro-suave', 'Eliminar');
    bEliminar.type = 'button';
    if (c.items_count > 0) {
      bEliminar.disabled = true;
      bEliminar.title = `No se puede eliminar: está en uso por ${c.items_count} ${c.items_count === 1 ? 'ítem' : 'ítems'}`;
    }
    bEliminar.addEventListener('click', () => eliminarCategoria(c));
    tdAcciones.append(bRenombrar, bEliminar);
    tr.appendChild(tdAcciones);
    cuerpo.appendChild(tr);
  }
}

function abrirModalCategoria(cat) {
  estado.categoriaEditando = cat || null;
  $('#titulo-modal-categoria').textContent = cat ? 'Renombrar categoría' : 'Nueva categoría';
  $('#categoria-nombre').value = cat ? cat.nombre : '';
  ocultarError('categoria-error');
  abrirModal('modal-categoria');
  $('#categoria-nombre').focus();
  $('#categoria-nombre').select();
}

async function eliminarCategoria(cat) {
  const ok = await confirmar(
    'Eliminar categoría',
    `¿Eliminar la categoría "${cat.nombre}"?\nLos ítems no se borran; la categoría debe estar vacía.`,
    'Eliminar'
  );
  if (!ok) return;
  try {
    await api('/api/categorias/' + cat.id, { method: 'DELETE' });
    aviso('Categoría eliminada.');
    await recargarTodo();
  } catch (err) {
    aviso(err.message, 'error');
  }
}

/* ---------------------------------- vistas -------------------------------- */

function cambiarVista(vista) {
  estado.vista = vista;
  $$('.pestana').forEach((b) => {
    const activa = b.dataset.vista === vista;
    b.classList.toggle('activa', activa);
    b.setAttribute('aria-selected', String(activa));
  });
  $$('.vista').forEach((s) => s.classList.toggle('activa', s.id === 'vista-' + vista));
}

/* --------------------------------- respaldo ------------------------------- */

function cerrarMenuRespaldo() {
  $('#menu-respaldo').classList.add('oculto');
  $('#btn-respaldo').setAttribute('aria-expanded', 'false');
}

function descargar(ruta) {
  const a = document.createElement('a');
  a.href = ruta;
  a.download = '';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/* --------------------------------- eventos -------------------------------- */

function conectarEventos() {
  // Pestañas
  $$('.pestana').forEach((b) => b.addEventListener('click', () => cambiarVista(b.dataset.vista)));

  // Cierre de modales (botones con data-cerrar)
  $$('[data-cerrar]').forEach((b) => b.addEventListener('click', () => solicitarCierre(b.dataset.cerrar)));
  $$('.fondo-modal').forEach((f) => f.addEventListener('mousedown', (e) => {
    if (e.target === f) solicitarCierre(f.id);
  }));
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    cerrarMenuRespaldo();
    const abiertos = $$('.fondo-modal:not(.oculto)');
    if (abiertos.length) solicitarCierre(abiertos[abiertos.length - 1].id);
  });

  // Confirmación
  $('#btn-confirmar-si').addEventListener('click', () => resolverConfirmar(true));
  $('#btn-confirmar-no').addEventListener('click', () => resolverConfirmar(false));

  // Filtros de inventario
  let temporizadorBusqueda = null;
  $('#filtro-q').addEventListener('input', () => {
    estado.filtros.q = $('#filtro-q').value;
    clearTimeout(temporizadorBusqueda);
    temporizadorBusqueda = setTimeout(() => {
      cargarItems().catch((err) => aviso(err.message, 'error'));
    }, 250);
  });
  $('#filtro-categoria').addEventListener('change', () => {
    estado.filtros.categoria_id = $('#filtro-categoria').value;
    cargarItems().catch((err) => aviso(err.message, 'error'));
  });
  $('#filtro-ubicacion').addEventListener('change', () => {
    estado.filtros.ubicacion_id = $('#filtro-ubicacion').value;
    cargarItems().catch((err) => aviso(err.message, 'error'));
  });

  // Ítem: nuevo / guardar / foto
  $('#btn-nuevo-item').addEventListener('click', () => abrirModalItem(null));

  $('#item-foto').addEventListener('change', (e) => {
    const archivo = e.target.files[0];
    if (!archivo) return;
    const permitidos = ['image/jpeg', 'image/png', 'image/webp'];
    if (!permitidos.includes(archivo.type)) {
      mostrarError('item-error', 'Formato no admitido. Usá JPG, PNG o WEBP.');
      e.target.value = '';
      return;
    }
    if (archivo.size > 10 * 1024 * 1024) {
      mostrarError('item-error', 'La foto supera el máximo de 10 MB.');
      e.target.value = '';
      return;
    }
    ocultarError('item-error');
    estado.fotoPendiente = archivo;
    estado.fotoQuitar = false;
    if (estado.fotoPreviewUrl) URL.revokeObjectURL(estado.fotoPreviewUrl);
    estado.fotoPreviewUrl = URL.createObjectURL(archivo);
    mostrarPreview(estado.fotoPreviewUrl);
  });

  $('#btn-quitar-foto').addEventListener('click', () => {
    estado.fotoPendiente = null;
    estado.fotoQuitar = !!(estado.itemEditando && estado.itemEditando.foto_url);
    $('#item-foto').value = '';
    if (estado.fotoPreviewUrl) {
      URL.revokeObjectURL(estado.fotoPreviewUrl);
      estado.fotoPreviewUrl = null;
    }
    mostrarPreview(null);
  });

  $('#form-item').addEventListener('submit', async (e) => {
    e.preventDefault();
    ocultarError('item-error');
    const nombre = $('#item-nombre').value.trim();
    if (!nombre) {
      mostrarError('item-error', 'El nombre es obligatorio.');
      $('#item-nombre').focus();
      return;
    }
    const cantTexto = $('#item-cantidad').value.trim();
    const cantidad = Number(cantTexto);
    if (cantTexto === '' || !Number.isInteger(cantidad) || cantidad < 0) {
      mostrarError('item-error', 'La cantidad debe ser un número entero mayor o igual a 0.');
      $('#item-cantidad').focus();
      return;
    }
    if (cantidad > 1000000) {
      mostrarError('item-error', 'La cantidad máxima es 1.000.000.');
      $('#item-cantidad').focus();
      return;
    }
    const catVal = $('#item-categoria').value;
    const ubiVal = $('#item-ubicacion').value;
    const cuerpo = {
      nombre,
      categoria_id: catVal === '' ? null : Number(catVal),
      ubicacion_id: ubiVal === '' ? null : Number(ubiVal),
      cantidad,
      observaciones: $('#item-observaciones').value,
    };

    const boton = $('#btn-guardar-item');
    boton.disabled = true;
    try {
      let item;
      if (estado.itemEditando) {
        item = await api('/api/items/' + estado.itemEditando.id, jsonOpciones('PUT', cuerpo));
      } else {
        item = await api('/api/items', jsonOpciones('POST', cuerpo));
        estado.itemEditando = item; // si falla la foto, reintentar guarda sobre este ítem
      }
      if (estado.fotoPendiente) {
        const archivo = estado.fotoPendiente;
        item = await api('/api/items/' + item.id + '/foto', {
          method: 'POST',
          headers: { 'Content-Type': archivo.type || 'application/octet-stream' },
          body: archivo,
        });
        estado.fotoPendiente = null;
      } else if (estado.fotoQuitar) {
        item = await api('/api/items/' + item.id + '/foto', { method: 'DELETE' });
        estado.fotoQuitar = false;
      }
      estado.itemEditando = item;
      cerrarModal('modal-item');
      aviso('Ítem guardado.');
      await recargarTodo();
    } catch (err) {
      mostrarError('item-error', err.message);
      try { await recargarTodo(); } catch (err2) { /* sin conexión: se muestra el error original */ }
    } finally {
      boton.disabled = false;
    }
  });

  // Ubicaciones
  $('#btn-nueva-ubicacion').addEventListener('click', () => abrirModalUbicacion(null));

  $('#form-ubicacion').addEventListener('submit', async (e) => {
    e.preventDefault();
    const nombre = $('#ubicacion-nombre').value.trim();
    if (!nombre) {
      mostrarError('ubicacion-error', 'El nombre es obligatorio.');
      $('#ubicacion-nombre').focus();
      return;
    }
    const padreVal = $('#ubicacion-padre').value;
    const cuerpo = {
      nombre,
      padre_id: padreVal === '' ? null : Number(padreVal),
      tipo: $('#ubicacion-tipo').value || null,
    };
    try {
      if (estado.ubicacionEditando) {
        await api('/api/ubicaciones/' + estado.ubicacionEditando.id, jsonOpciones('PUT', cuerpo));
      } else {
        await api('/api/ubicaciones', jsonOpciones('POST', cuerpo));
      }
      const existia = !!estado.ubicacionEditando;
      if (cuerpo.padre_id !== null) estado.expandidas.add(cuerpo.padre_id);
      cerrarModal('modal-ubicacion');
      aviso('Ubicación guardada.');
      if (!existia) estado.arbolInicializado = true; // conservar lo expandido por el usuario
      await recargarTodo();
    } catch (err) {
      mostrarError('ubicacion-error', err.message);
    }
  });

  // Categorías
  $('#btn-nueva-categoria').addEventListener('click', () => abrirModalCategoria(null));

  $('#form-categoria').addEventListener('submit', async (e) => {
    e.preventDefault();
    const nombre = $('#categoria-nombre').value.trim();
    if (!nombre) {
      mostrarError('categoria-error', 'El nombre es obligatorio.');
      $('#categoria-nombre').focus();
      return;
    }
    try {
      if (estado.categoriaEditando) {
        await api('/api/categorias/' + estado.categoriaEditando.id, jsonOpciones('PUT', { nombre }));
      } else {
        await api('/api/categorias', jsonOpciones('POST', { nombre }));
      }
      cerrarModal('modal-categoria');
      aviso('Categoría guardada.');
      await recargarTodo();
    } catch (err) {
      mostrarError('categoria-error', err.message);
    }
  });

  // Menú de respaldo
  $('#btn-respaldo').addEventListener('click', (e) => {
    e.stopPropagation();
    const menu = $('#menu-respaldo');
    const abierto = !menu.classList.contains('oculto');
    menu.classList.toggle('oculto');
    $('#btn-respaldo').setAttribute('aria-expanded', String(!abierto));
  });
  document.addEventListener('click', (e) => {
    if (!e.target.closest('#respaldo')) cerrarMenuRespaldo();
  });

  $('#btn-descargar-respaldo').addEventListener('click', () => {
    cerrarMenuRespaldo();
    descargar('/api/respaldo');
  });
  $('#btn-exportar-csv').addEventListener('click', () => {
    cerrarMenuRespaldo();
    descargar('/api/exportar.csv');
  });
  $('#btn-restaurar').addEventListener('click', () => {
    cerrarMenuRespaldo();
    $('#archivo-restaurar').value = '';
    $('#archivo-restaurar').click();
  });
  $('#archivo-restaurar').addEventListener('change', async (e) => {
    const archivo = e.target.files[0];
    if (!archivo) return;
    const ok = await confirmar(
      'Restaurar copia de seguridad',
      'Se reemplazarán TODOS los datos actuales (ítems, categorías, ubicaciones y fotos) por los de la copia.\n' +
      'Antes de reemplazar se guardará automáticamente una copia del estado actual en la carpeta datos\\respaldos.\n¿Continuar?',
      'Restaurar'
    );
    if (!ok) return;
    try {
      const res = await api('/api/restaurar', {
        method: 'POST',
        headers: { 'Content-Type': 'application/zip' },
        body: archivo,
      });
      estado.ubicacionSeleccionada = null;
      estado.filtros = { q: '', categoria_id: '', ubicacion_id: '' };
      $('#filtro-q').value = '';
      estado.expandidas = new Set();
      estado.arbolInicializado = false;
      aviso(`Respaldo restaurado: ${res.items} ${res.items === 1 ? 'ítem' : 'ítems'}.`);
      await recargarTodo();
    } catch (err) {
      aviso(err.message, 'error');
    }
  });
}

/* --------------------------------- inicio --------------------------------- */

async function iniciar() {
  conectarEventos();
  try {
    await recargarTodo();
  } catch (err) {
    aviso(err.message, 'error');
  }
}

iniciar();
