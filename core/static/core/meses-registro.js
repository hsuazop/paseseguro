(() => {
  const dialogo = document.getElementById('dialogo-meses');
  if (!dialogo?.showModal) return;
  const alternativa = document.getElementById('meses-sin-dialogo');
  const selector = document.getElementById('selector-meses');
  const lista = dialogo.querySelector('.conceptos-lista');
  function desplazarFila(fila) {
    const altoTitulo = fila.closest('section').querySelector('h3').offsetHeight;
    lista.scrollTop += fila.getBoundingClientRect().top - lista.getBoundingClientRect().top - altoTitulo;
  }

  if (selector.hasAttribute('data-mes-unico')) {
    const anio = document.getElementById('id_anio');
    const mes = document.getElementById('id_mes');
    const opciones = Array.from(lista.querySelectorAll('input[type="radio"]'));
    const elegido = document.getElementById('meses-elegidos');
    const borrador = document.getElementById('total-meses');
    const guardar = document.getElementById('guardar-meses');
    const mostrarElegido = () => {
      elegido.textContent = anio.validity.valid && mes.value
        ? mes.selectedOptions[0].textContent + ' ' + anio.value : 'Por seleccionar';
    };
    for (const campo of [anio, mes]) {
      campo.addEventListener('input', mostrarElegido);
      campo.addEventListener('invalid', () => { alternativa.open = true; });
    }
    lista.addEventListener('change', evento => {
      borrador.textContent = evento.target.closest('label').textContent.trim();
      guardar.disabled = false;
    });
    document.getElementById('abrir-meses').addEventListener('click', () => {
      const periodo = anio.value + '-' + mes.value.padStart(2, '0');
      let fila;
      for (const opcion of opciones) {
        opcion.checked = opcion.value === periodo;
        if (opcion.checked) fila = opcion.closest('label');
      }
      guardar.disabled = !fila;
      borrador.textContent = fila ? fila.textContent.trim() : 'Elige un mes';
      dialogo.showModal();
      desplazarFila(fila || lista.querySelector('section:nth-last-of-type(2) label'));
    });
    document.getElementById('cancelar-meses').addEventListener('click', () => dialogo.close());
    guardar.addEventListener('click', () => {
      const [nuevoAnio, nuevoMes] = lista.querySelector('input:checked').value.split('-');
      anio.value = nuevoAnio;
      mes.value = String(Number(nuevoMes));
      mostrarElegido();
      alternativa.open = false;
      dialogo.close();
    });
    mostrarElegido();
    selector.hidden = false;
    alternativa.open = !!alternativa.querySelector('.errorlist');
    return;
  }

  const campo = selector.querySelector('input[type="hidden"]');
  const desde = document.getElementById('id_pago-desde');
  const hasta = document.getElementById('id_pago-hasta');
  if (!desde || !hasta) return;

  const {minimo, fin_anio_siguiente: ultimoInicio} = JSON.parse(document.getElementById('calendario-cuotas').textContent);
  const {estimados} = JSON.parse(document.getElementById('importes-cuotas').textContent);
  const tarifas = estimados.slice().reverse();
  const maxMeses = Number(selector.dataset.maxMeses);
  const formatoMes = new Intl.DateTimeFormat('es-HN', {month: 'long', timeZone: 'UTC'});
  const moneda = new Intl.NumberFormat('es-HN', {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const meses = Array.from({length: 12}, (_, i) => {
    const mes = formatoMes.format(new Date(Date.UTC(2000, i, 1)));
    return mes[0].toUpperCase() + mes.slice(1);
  });
  const nombre = p => meses[p % 12] + ' ' + Math.floor(p / 12);
  const clave = p => Math.floor(p / 12) + '-' + String(p % 12 + 1).padStart(2, '0');
  const leer = valor => /^\d{4}-(0[1-9]|1[0-2])$/.test(valor) ? Number(valor.slice(0, 4)) * 12 + Number(valor.slice(5)) - 1 : NaN;
  const importe = p => tarifas.find(([inicio]) => inicio <= p)?.[1];
  const dinero = valor => 'L ' + moneda.format(valor / 100);
  function suma(inicio, fin) {
    if (!(inicio >= minimo && inicio <= ultimoInicio && fin >= inicio && fin - inicio < maxMeses)) return null;
    let total = 0;
    for (let p = inicio; p <= fin; p++) {
      const cuota = importe(p);
      if (cuota == null) return null;
      total += cuota;
    }
    return total;
  }

  let inicio = leer(desde.value);
  let fin = leer(hasta.value);
  if (selector.dataset.periodosEnviados === '1') {
    const enviados = campo.value.split(',').map(leer).sort((a, b) => a - b);
    if (!enviados.every((p, i) => p === enviados[0] + i)) return;
    inicio = enviados[0];
    fin = enviados[enviados.length - 1];
  }
  if (suma(inicio, fin) == null) return;
  let inicioBorrador = inicio, finBorrador = fin;
  const modoInicio = document.getElementById('modo-inicio');
  const modoFin = document.getElementById('modo-fin');
  const anios = document.getElementById('anios-calendario');
  const mas = document.getElementById('mas-meses');
  const casillas = new Map();
  let mostradoHasta = minimo - 1;

  function sincronizar(control, periodo) {
    const valor = clave(periodo);
    if (control.options && !Array.from(control.options).some(opcion => opcion.value === valor)) {
      control.add(new Option(nombre(periodo) + ' · ' + dinero(importe(periodo)), valor));
    }
    control.value = valor;
  }

  function confirmar() {
    inicio = inicioBorrador;
    fin = finBorrador;
    campo.value = Array.from({length: fin - inicio + 1}, (_, i) => clave(inicio + i)).join(',');
    sincronizar(desde, inicio);
    sincronizar(hasta, fin);
    document.getElementById('meses-elegidos').textContent = inicio === fin ? nombre(inicio) : nombre(inicio) + ' – ' + nombre(fin);
    document.getElementById('importe-elegido').textContent = 'Suma seleccionada ' + dinero(suma(inicio, fin));
  }

  function agregarMes(periodo, seccion) {
    const fila = document.createElement('label');
    fila.className = 'concepto-fila';
    const texto = document.createElement('span');
    const titulo = document.createElement('span');
    titulo.textContent = nombre(periodo);
    const precio = document.createElement('span');
    const cuota = importe(periodo);
    precio.textContent = cuota == null ? 'Sin cuota configurada' : dinero(cuota);
    texto.append(titulo, precio);
    const casilla = document.createElement('input');
    casilla.type = 'checkbox';
    casilla.value = clave(periodo);
    fila.append(texto, casilla);
    seccion.append(fila);
    casillas.set(periodo, casilla);
    casilla.addEventListener('change', () => {
      if (modoInicio.checked) {
        inicioBorrador = periodo;
        modoFin.checked = true;
      }
      finBorrador = periodo;
      actualizar();
    });
  }

  function mostrarHasta(limite) {
    // Agrega años completos sin reconstruir las filas que se están recorriendo.
    while (mostradoHasta < limite) {
      const anio = Math.floor((mostradoHasta + 1) / 12);
      const seccion = document.createElement('section');
      const titulo = document.createElement('h3');
      titulo.textContent = anio;
      titulo.id = 'anio-' + anio;
      seccion.setAttribute('aria-labelledby', titulo.id);
      seccion.append(titulo);
      for (let mes = 0; mes < 12; mes++) agregarMes(anio * 12 + mes, seccion);
      anios.append(seccion);
      mostradoHasta = anio * 12 + 11;
    }
  }

  function actualizar() {
    let limite = ultimoInicio;
    if (!modoInicio.checked) {
      limite = inicioBorrador;
      while (limite + 1 < inicioBorrador + maxMeses && importe(limite + 1) != null) limite++;
    }
    for (const [p, casilla] of casillas) {
      casilla.checked = inicioBorrador <= p && p <= finBorrador;
      casilla.disabled = importe(p) == null || p > limite || (!modoInicio.checked && p < inicioBorrador);
    }
    mas.hidden = mostradoHasta >= limite;
    document.getElementById('total-meses').textContent = 'Suma seleccionada ' + dinero(suma(inicioBorrador, finBorrador));
  }

  function desplazarA(periodo) {
    desplazarFila(casillas.get(periodo).closest('label'));
  }

  modoInicio.addEventListener('change', () => { actualizar(); desplazarA(inicioBorrador); });
  modoFin.addEventListener('change', () => { actualizar(); desplazarA(finBorrador); });
  mas.addEventListener('click', () => {
    const proximo = mostradoHasta + 1;
    mostrarHasta(proximo);
    actualizar();
    desplazarA(proximo);
    casillas.get(proximo).focus({preventScroll: true});
  });
  document.getElementById('abrir-meses').addEventListener('click', () => {
    try {
      inicioBorrador = inicio;
      finBorrador = fin;
      modoInicio.checked = true;
      mostrarHasta(Math.max(ultimoInicio, finBorrador));
      actualizar();
      dialogo.showModal();
      desplazarA(inicioBorrador);
    } catch {
      if (dialogo.open) dialogo.close();
      selector.hidden = campo.disabled = true;
      alternativa.hidden = desde.disabled = hasta.disabled = false;
      alternativa.open = true;
      desde.focus();
    }
  });
  document.getElementById('cancelar-meses').addEventListener('click', () => dialogo.close());
  document.getElementById('guardar-meses').addEventListener('click', () => { confirmar(); dialogo.close(); });

  confirmar();
  selector.hidden = campo.disabled = false;
  alternativa.hidden = desde.disabled = hasta.disabled = true;
})();
