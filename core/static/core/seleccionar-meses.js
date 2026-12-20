(() => {
  const dialogo = document.getElementById('dialogo-meses');
  if (!dialogo?.showModal) return;
  const selector = document.getElementById('selector-meses');
  const campo = selector.querySelector('input[type="hidden"]');
  const alternativa = document.getElementById('meses-sin-dialogo');
  const ultimoMes = alternativa?.querySelector('select, input');
  const controlesSimples = document.querySelectorAll('[data-periodo-simple]');
  const tipo = document.getElementById(selector.dataset.tipo);
  const abrir = document.getElementById('abrir-meses');
  const calendario = JSON.parse(document.getElementById('calendario-cuotas').textContent);
  const importes = JSON.parse(document.getElementById('importes-cuotas').textContent);
  function obtenerTarifas() {
    const vigencias = tipo ? importes.por_tipo[tipo.value] : importes.estimados;
    return (vigencias || []).slice().reverse();
  }
  let tarifas = obtenerTarifas();
  const pagados = new Set(calendario.pagados);
  const anulados = new Set(calendario.anulados);
  const formatoMes = new Intl.DateTimeFormat('es-HN', {month: 'long', timeZone: 'UTC'});
  const nombres = Array.from({length: 12}, (_, mes) => {
    const texto = formatoMes.format(new Date(Date.UTC(2000, mes, 1)));
    return texto[0].toUpperCase() + texto.slice(1);
  });
  const moneda = new Intl.NumberFormat('es-HN', {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const nombre = periodo => nombres[periodo % 12] + ' ' + Math.floor(periodo / 12);
  const clave = periodo => Math.floor(periodo / 12) + '-' + String(periodo % 12 + 1).padStart(2, '0');
  const lempiras = centavos => 'L ' + moneda.format(centavos / 100);
  const disponible = periodo => !pagados.has(periodo) && !anulados.has(periodo) && importe(periodo) != null;
  const {primero, actual, fin_anio_siguiente: finAnioSiguiente} = calendario;
  const eneroActual = calendario.inicio_anio_actual ?? Math.floor(actual / 12) * 12;
  const desde = Math.min(eneroActual, primero, calendario.inicio_retroactivo ?? eneroActual);
  const retroactivo = Number.isInteger(calendario.inicio_retroactivo);
  const puedeEmpezar = periodo => periodo === primero ||
    (retroactivo && periodo >= calendario.inicio_retroactivo && periodo <= primero);
  const filas = new Map();
  const lista = dialogo.querySelector('.conceptos-lista');
  const anios = document.getElementById('anios-calendario');
  const irPendiente = document.getElementById('ir-mes-pendiente');
  const irAnioSiguiente = document.getElementById('ir-anio-siguiente');
  const mas = document.getElementById('mas-meses');
  let confirmados = 0;
  let cantidad = 0;
  let inicioConfirmado = primero;
  let inicio = primero;
  let hasta = desde - 1;
  const enviados = campo.value.split(',').sort();
  if (retroactivo && /^\d{4}-(0[1-9]|1[0-2])$/.test(enviados[0])) {
    const [anio, mes] = enviados[0].split('-').map(Number);
    const solicitado = anio * 12 + mes - 1;
    if (puedeEmpezar(solicitado)) inicioConfirmado = solicitado;
  }
  for (const valor of enviados) {
    const siguiente = inicioConfirmado + confirmados;
    if (valor !== clave(siguiente) || !disponible(siguiente)) break;
    confirmados++;
  }
  if (!campo.value && selector.dataset.periodosEnviados !== '1') {
    if (ultimoMes && /^\d{4}-(0[1-9]|1[0-2])$/.test(ultimoMes.value)) {
      const [anio, mes] = ultimoMes.value.split('-').map(Number);
      const fin = anio * 12 + mes - 1;
      for (let p = primero; p <= fin && disponible(p); p++) confirmados++;
    } else if (!retroactivo && !document.querySelector('[data-form-errors]') && primero === actual) {
      confirmados = 1;
    }
  }

  function importe(periodo) {
    if (Object.prototype.hasOwnProperty.call(importes.registrados, periodo)) return importes.registrados[periodo];
    const tarifa = tarifas.find(([inicio]) => inicio <= periodo);
    return tarifa?.[1];
  }

  function agregarFila(periodo) {
    const anio = Math.floor(periodo / 12);
    let seccion = anios.lastElementChild;
    if (seccion?.dataset.anio !== String(anio)) {
      seccion = document.createElement('section');
      seccion.dataset.anio = String(anio);
      const encabezado = document.createElement('h3');
      encabezado.id = 'conceptos-anio-' + anio;
      encabezado.textContent = String(anio);
      seccion.setAttribute('aria-labelledby', encabezado.id);
      seccion.append(encabezado);
      anios.append(seccion);
    }
    const fila = document.createElement('label');
    fila.className = 'concepto-fila';
    const texto = document.createElement('span');
    const titulo = document.createElement('span');
    titulo.textContent = nombre(periodo);
    const detalle = document.createElement('span');
    texto.append(titulo, detalle);
    const casilla = document.createElement('input');
    casilla.type = 'checkbox';
    casilla.value = clave(periodo);
    casilla.addEventListener('change', () => {
      if (casilla.checked && !cantidad) inicio = periodo;
      cantidad += casilla.checked ? 1 : -1;
      if (!cantidad) inicio = primero;
      actualizar();
    });
    fila.append(texto, casilla);
    seccion.append(fila);
    filas.set(periodo, {casilla, detalle});
  }

  function ampliar(fin) {
    const limite = Math.min(fin, 9999 * 12 + 11);
    while (hasta < limite) agregarFila(++hasta);
    mas.hidden = hasta === 9999 * 12 + 11;
  }

  function actualizar() {
    const siguiente = inicio + cantidad;
    let suma = 0;
    for (const [periodo, {casilla, detalle}] of filas) {
      const cargo = importe(periodo);
      const estado = pagados.has(periodo) ? 'Ya pagado' : anulados.has(periodo) ? 'Anulado' : '';
      detalle.textContent = cargo == null ? 'Sin cuota configurada' : lempiras(cargo) + (estado ? ' · ' + estado : '');
      const seleccionado = periodo >= inicio && periodo < siguiente;
      casilla.checked = pagados.has(periodo) || seleccionado;
      const habilitado = cantidad ? periodo === siguiente || periodo === siguiente - 1 : puedeEmpezar(periodo);
      casilla.disabled = !disponible(periodo) || !habilitado;
      if (seleccionado) suma += cargo;
    }
    document.getElementById('total-meses').textContent = 'Suma seleccionada ' + lempiras(suma);
    irPendiente.hidden = siguiente >= actual || !disponible(siguiente);
    irPendiente.textContent = (retroactivo && cantidad ? 'Ir al mes siguiente · ' : 'Ir al mes pendiente · ') + nombre(siguiente);
  }

  function mostrarSeleccion() {
    const periodos = Array.from({length: confirmados}, (_, i) => inicioConfirmado + i);
    campo.value = periodos.map(clave).join(',');
    document.getElementById('meses-elegidos').textContent = periodos.map(nombre).join(', ') || 'Ningún mes seleccionado';
    const resumen = document.getElementById('importe-elegido');
    if (resumen) {
      abrir.disabled = !disponible(primero);
      resumen.textContent = abrir.disabled ? 'No hay una cuota disponible para este mes.' :
        'Suma seleccionada ' + lempiras(periodos.reduce((total, periodo) => total + importe(periodo), 0));
    }
    if (ultimoMes) {
      const fin = confirmados ? clave(inicioConfirmado + confirmados - 1) : '';
      if (fin && ultimoMes.options && !Array.from(ultimoMes.options).some(opcion => opcion.value === fin)) {
        const texto = nombre(inicioConfirmado + confirmados - 1) + ' · ' + lempiras(periodos.reduce((total, p) => total + importe(p), 0));
        ultimoMes.add(new Option(texto, fin));
      }
      ultimoMes.value = fin;
    }
  }

  function mostrarAlternativa() {
    if (dialogo.open) dialogo.close();
    campo.disabled = true;
    selector.hidden = true;
    for (const control of controlesSimples) {
      control.querySelector('input, select').disabled = false;
      control.hidden = false;
    }
    if (alternativa) {
      alternativa.open = true;
      ultimoMes.focus();
    }
  }

  function desplazarA(periodo) {
    const fila = filas.get(periodo)?.casilla.closest('label');
    if (fila) lista.scrollTop += fila.getBoundingClientRect().top - lista.getBoundingClientRect().top - fila.parentElement.querySelector('h3').offsetHeight;
  }
  irPendiente.addEventListener('click', () => {
    const siguiente = inicio + cantidad;
    desplazarA(siguiente);
    filas.get(siguiente)?.casilla.focus({preventScroll: true});
  });
  irAnioSiguiente.textContent = 'Ver meses de ' + Math.floor(finAnioSiguiente / 12);
  irAnioSiguiente.addEventListener('click', () => {
    const enero = finAnioSiguiente - 11;
    desplazarA(enero);
    const fila = filas.get(enero).casilla.closest('label');
    fila.tabIndex = -1;
    fila.focus({preventScroll: true});
  });
  mas.addEventListener('click', () => {
    const nuevo = hasta + 1;
    ampliar(hasta + 12);
    actualizar();
    desplazarA(nuevo);
  });
  abrir.addEventListener('click', () => {
    try {
      cantidad = confirmados;
      inicio = confirmados ? inicioConfirmado : primero;
      if (!filas.size) {
        const historicos = Object.keys(importes.registrados).map(Number).filter(p => p < desde);
        for (const p of historicos.sort((a, b) => a - b)) agregarFila(p);
      }
      ampliar(Math.max(finAnioSiguiente, inicio + cantidad));
      actualizar();
      dialogo.showModal();
      const sugerido = retroactivo ? Math.min(primero, Math.max(calendario.inicio_retroactivo, actual - 1)) : primero;
      const mesAlAbrir = confirmados ? inicioConfirmado : sugerido;
      desplazarA(mesAlAbrir);
    } catch {
      mostrarAlternativa();
    }
  });
  document.getElementById('guardar-meses').addEventListener('click', () => {
    confirmados = cantidad;
    inicioConfirmado = inicio;
    mostrarSeleccion();
    dialogo.close();
  });
  document.getElementById('cancelar-meses').addEventListener('click', () => dialogo.close());
  tipo?.addEventListener('change', () => {
    tarifas = obtenerTarifas();
    for (let i = 0; i < confirmados; i++) {
      if (!disponible(primero + i)) {
        confirmados = i;
        break;
      }
    }
    mostrarSeleccion();
  });
  mostrarSeleccion();
  document.getElementById('periodo-actual').textContent = nombre(actual);
  campo.disabled = false;
  selector.hidden = false;
  for (const contenedor of controlesSimples) {
    contenedor.querySelector('input, select').disabled = true;
    contenedor.hidden = true;
  }
})();
