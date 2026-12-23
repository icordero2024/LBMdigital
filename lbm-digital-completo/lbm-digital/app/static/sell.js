(function () {
  'use strict';
  const root = document.getElementById('sell');
  const did = root.dataset.draft;
  let draft = JSON.parse(document.getElementById('draft-data').textContent);
  const $ = s => document.querySelector(s);
  const NB = '\u00a0';
  const fmt = n => (n < 0 ? '-' : '') + '₡' + Math.abs(n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, NB);
  const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const q = $('#q'), results = $('#results'), msg = $('#msg'), tbody = $('#cart tbody');
  const dlg = $('#dlg'), dlgBody = $('#dlg-body');
  let busy = false, seq = 0, timer = null, finished = false;

  function say(text, kind) { msg.textContent = text || ''; msg.className = 'msg ' + (kind || 'warn'); msg.hidden = !text; }

  async function api(path, opts) {
    const r = await fetch('/api/borrador/' + did + '/' + path, Object.assign({ headers: { 'Content-Type': 'application/json' } }, opts));
    let j = {};
    try { j = await r.json(); } catch (e) { /* sin cuerpo */ }
    if (!r.ok) throw new Error(j.error || 'No se pudo completar la operación.');
    return j;
  }
  const post = (path, body) => api(path, { method: 'POST', body: JSON.stringify(body || {}) });

  function render() {
    tbody.innerHTML = '';
    draft.items.forEach(it => {
      const tr = document.createElement('tr');
      if (it.no_stock) tr.className = 'nostock';
      tr.dataset.id = it.id; tr.dataset.qty = it.quantity_milli;
      tr.innerHTML =
        '<td><b>' + esc(it.name) + '</b>' + (it.is_manual ? ' <small class="muted">(venta rápida)</small>' : '') +
        (it.no_stock ? '<br><small class="warnc">Sin existencias suficientes: se venderá igual</small>' : '') + '</td>' +
        '<td class="r">' + esc(it.price_display) + (it.unit_label ? ' / ' + esc(it.unit_label) : '') + '</td>' +
        '<td class="c"><div class="qty"><button type="button" class="step" data-act="dec" aria-label="Menos">−</button>' +
        '<input value="' + esc(it.qty_display) + '" data-id="' + it.id + '" inputmode="decimal" aria-label="Cantidad">' +
        '<button type="button" class="step" data-act="inc" aria-label="Más">+</button></div>' + (it.unit_label ? esc(it.unit_label) : '') + '</td>' +
        '<td class="r"><b>' + esc(it.subtotal_display) + '</b></td>' +
        '<td><button type="button" class="x" data-act="del" aria-label="Quitar">✕</button></td>';
      tbody.appendChild(tr);
    });
    $('#total').textContent = draft.total_display;
    $('#empty').hidden = draft.items.length > 0;
    ['efectivo', 'tarjeta', 'sinpe'].forEach(m => { $('#pay-' + m).disabled = !draft.items.length; });
  }

  const qtyText = milli => (milli / 1000).toFixed(3).replace(/\.?0+$/, '').replace('.', ',');

  tbody.addEventListener('click', async e => {
    const b = e.target.closest('button'); if (!b) return;
    const tr = b.closest('tr'), id = tr.dataset.id;
    try {
      if (b.dataset.act === 'del') draft = (await api('item/' + id, { method: 'DELETE' })).draft;
      else {
        const next = +tr.dataset.qty + (b.dataset.act === 'inc' ? 1000 : -1000);
        if (next <= 0) return;
        draft = (await post('item/' + id, { quantity: qtyText(next) })).draft;
      }
      say(''); render();
    } catch (err) { say(err.message, 'error'); }
    q.focus();
  });
  tbody.addEventListener('change', async e => {
    const inp = e.target.closest('input'); if (!inp) return;
    try { draft = (await post('item/' + inp.dataset.id, { quantity: inp.value })).draft; say(''); }
    catch (err) { say(err.message, 'error'); }
    render(); q.focus();
  });

  // ---------- búsqueda ----------
  function showResults(list) {
    if (!list.length) { results.innerHTML = '<div class="muted pad">No se encontró. Puede usar «Venta rápida».</div>'; results.hidden = false; return; }
    results.innerHTML = list.map(p =>
      '<button type="button" class="res" data-id="' + p.id + '"><b>' + esc(p.name) + '</b><span>' + esc(p.price_display) +
      (p.unit_label ? ' / ' + esc(p.unit_label) : '') + '</span><span class="badge ' + p.stock_status + '">' +
      esc(p.stock_status_label) + ' · ' + esc(p.stock_display) + '</span></button>').join('');
    results._list = list; results.hidden = false;
  }
  results.addEventListener('click', e => {
    const b = e.target.closest('.res'); if (!b) return;
    addProduct(results._list.find(x => String(x.id) === b.dataset.id));
  });
  q.addEventListener('input', () => {
    clearTimeout(timer);
    const v = q.value.trim(), my = ++seq;
    if (v.length < 2) { results.hidden = true; return; }
    timer = setTimeout(async () => {
      try {
        const r = await fetch('/api/buscar?q=' + encodeURIComponent(v)); const j = await r.json();
        if (my === seq) showResults(j.results);
      } catch (err) { /* sin conexión local: se ignora */ }
    }, 220);
  });
  q.addEventListener('keydown', async e => {
    if (e.key !== 'Enter') return;
    e.preventDefault();
    const v = q.value.trim(); if (!v) return;
    clearTimeout(timer); seq++;
    try {
      const j = await post('escanear', { text: v });
      if (j.draft) { draft = j.draft; render(); say(''); q.value = ''; results.hidden = true; }
      else if (j.ask_quantity) { q.value = ''; askQty(j.ask_quantity); }
      else if (j.results) {
        if (!j.results.length) { say('No se encontró «' + v + '». Revise el código o use «Venta rápida».', 'warn'); results.hidden = true; }
        else { say(''); showResults(j.results); }
      }
    } catch (err) { say(err.message, 'error'); }
  });
  async function addProduct(p, qty) {
    if (p.sell_mode === 'medida' && !qty) { results.hidden = true; return askQty(p); }
    try { draft = (await post('agregar', { product_id: p.id, quantity: qty || '1' })).draft; render(); say(''); }
    catch (err) { say(err.message, 'error'); }
    results.hidden = true; q.value = ''; q.focus();
  }

  // ---------- diálogos ----------
  function openDlg(html) { dlgBody.innerHTML = html; if (!dlg.open) dlg.showModal(); const f = dlgBody.querySelector('input'); if (f) f.focus(); }
  function closeDlg() { if (dlg.open) dlg.close(); }
  dlg.addEventListener('close', () => { if (finished) location.href = '/vender'; else q.focus(); });
  dlgBody.addEventListener('click', e => { if (e.target.id === 'd-cancel') closeDlg(); });
  const errBox = msg2 => { const b = $('#dlg-err'); if (b) { b.textContent = msg2; b.hidden = !msg2; } };
  const onEnter = fn => dlgBody.addEventListener('keydown', function h(e) { if (e.key === 'Enter') { e.preventDefault(); fn(); } }, { once: false });

  function askQty(p) {
    openDlg('<h2>' + esc(p.name) + '</h2><label class="field">¿Cuántos ' + esc(p.unit_label || 'unidades') + '?' +
      '<input id="a-qty" value="1" inputmode="decimal" class="bigin"></label><p class="muted">Precio: ' + esc(p.price_display) + ' por ' + esc(p.unit_label || 'unidad') + '</p>' +
      '<div class="row"><button class="btn gray" type="button" id="d-cancel">Cancelar</button><button class="btn green" type="button" id="d-ok">Agregar</button></div>');
    $('#a-qty').select();
    const go = () => { const v = $('#a-qty').value; closeDlg(); addProduct(p, v); };
    $('#d-ok').onclick = go; dlgBody.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); go(); } };
  }

  $('#quick').addEventListener('click', () => {
    openDlg('<h2>Venta rápida</h2><p class="muted">Para un artículo que no está en el inventario. No descuenta existencias.</p>' +
      '<label class="field">Nombre del artículo<input id="m-name" maxlength="120"></label>' +
      '<div class="row"><label class="field">Cantidad<input id="m-qty" value="1" inputmode="decimal"></label>' +
      '<label class="field">Precio unitario (₡)<input id="m-price" inputmode="numeric"></label></div>' +
      '<details><summary>Se vende por metro, kilo…</summary><label class="field">Unidad de medida (vacío si es por unidad)<input id="m-unit" maxlength="12"></label></details>' +
      '<div id="dlg-err" class="flash error" hidden></div>' +
      '<div class="row"><button class="btn gray" type="button" id="d-cancel">Cancelar</button><button class="btn orange" type="button" id="d-ok">Agregar a la venta</button></div>');
    const go = async () => {
      try {
        draft = (await post('manual', { name: $('#m-name').value, quantity: $('#m-qty').value, price: $('#m-price').value, unit_label: $('#m-unit').value })).draft;
        closeDlg(); render(); say('');
      } catch (err) { errBox(err.message); }
    };
    $('#d-ok').onclick = go; dlgBody.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); go(); } };
  });

  // ---------- cobro ----------
  async function finish(method, extra, btn) {
    if (busy) return; busy = true; btn.disabled = true;
    try {
      const j = await post('cobrar', Object.assign({ method: method }, extra));
      success(j.sale);
    } catch (err) { errBox(err.message); btn.disabled = false; }
    busy = false;
  }
  function success(s) {
    finished = true;
    dlgBody.onkeydown = null;
    openDlg('<h2>✔ Venta N.º ' + s.number + ' registrada</h2><div class="bigtotal">' + esc(s.total_display) + '</div>' +
      (s.change_display ? '<div class="result ok">VUELTO: ' + esc(s.change_display) + '</div>' : '') +
      '<button class="btn green xl" type="button" id="d-new">Nueva venta</button>');
    $('#d-new').onclick = () => { location.href = '/vender'; };
    $('#d-new').focus();
  }

  function payCash() {
    const total = draft.total;
    const bills = [1000, 2000, 5000, 10000, 20000, 50000].filter(b => b >= total).slice(0, 3);
    openDlg('<h2>Pago en efectivo</h2><div class="bigtotal">Total: ' + fmt(total) + '</div>' +
      '<label class="field">Dinero recibido (₡)<input id="rec" inputmode="numeric" autocomplete="off" class="bigin"></label>' +
      '<div class="row quick"><button type="button" class="btn gray" data-v="' + total + '">Exacto</button>' +
      bills.map(b => '<button type="button" class="btn gray" data-v="' + b + '">' + fmt(b) + '</button>').join('') + '</div>' +
      '<div id="change" class="result bad">Escriba el dinero recibido</div><div id="dlg-err" class="flash error" hidden></div>' +
      '<div class="row"><button class="btn gray" type="button" id="d-cancel">Cancelar</button><button class="btn green xl" type="button" id="d-ok" disabled>Cobrar</button></div>');
    const rec = $('#rec'), ok = $('#d-ok');
    const val = () => parseInt((rec.value || '').replace(/\D/g, '') || '0', 10);
    const upd = () => {
      const v = val(), ch = $('#change');
      if (!v) { ch.className = 'result bad'; ch.textContent = 'Escriba el dinero recibido'; ok.disabled = true; }
      else if (v < total) { ch.className = 'result bad'; ch.textContent = 'No alcanza. Faltan ' + fmt(total - v); ok.disabled = true; }
      else { ch.className = 'result ok'; ch.textContent = 'VUELTO: ' + fmt(v - total); ok.disabled = false; }
    };
    rec.addEventListener('input', upd);
    dlgBody.querySelector('.quick').addEventListener('click', e => { const b = e.target.closest('button'); if (b) { rec.value = b.dataset.v; upd(); ok.focus(); } });
    ok.onclick = () => finish('efectivo', { cash_received: String(val()) }, ok);
    dlgBody.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); if (!ok.disabled) ok.click(); } };
  }
  function payCard() {
    openDlg('<h2>Pago con tarjeta</h2><div class="datafono">INGRESAR ' + fmt(draft.total) + ' EN EL DATÁFONO</div>' +
      '<p class="center muted">Cuando el cliente termine de pagar, confirme aquí.</p><div id="dlg-err" class="flash error" hidden></div>' +
      '<div class="row"><button class="btn gray" type="button" id="d-cancel">Cancelar</button><button class="btn green xl" type="button" id="d-ok">Pago realizado</button></div>');
    $('#d-ok').onclick = () => finish('tarjeta', {}, $('#d-ok'));
    $('#d-ok').focus(); dlgBody.onkeydown = null;
  }
  function paySinpe() {
    openDlg('<h2>Pago por SINPE Móvil</h2><div class="bigtotal">Total: ' + fmt(draft.total) + '</div>' +
      '<label class="field">Nombre de la persona que hizo el SINPE<input id="s-name" maxlength="80" autocomplete="off" class="bigin"></label>' +
      '<div id="dlg-err" class="flash error" hidden></div>' +
      '<div class="row"><button class="btn gray" type="button" id="d-cancel">Cancelar</button><button class="btn purple xl" type="button" id="d-ok">Confirmar pago</button></div>');
    const go = () => finish('sinpe', { sinpe_name: $('#s-name').value }, $('#d-ok'));
    $('#d-ok').onclick = go; dlgBody.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); go(); } };
  }
  const pay = { efectivo: payCash, tarjeta: payCard, sinpe: paySinpe };
  Object.keys(pay).forEach(m => $('#pay-' + m).addEventListener('click', () => draft.items.length && pay[m]()));
  window.addEventListener('keydown', e => {
    const m = { F2: 'efectivo', F3: 'tarjeta', F4: 'sinpe' }[e.key];
    if (m && !dlg.open && draft.items.length) { e.preventDefault(); pay[m](); }
  });

  render(); q.focus();
})();
