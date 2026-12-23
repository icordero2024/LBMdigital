// Confirmaciones grandes y claras + evitar doble clic en los formularios.
(function () {
  'use strict';
  const dlg = document.getElementById('confirm');
  const msg = document.getElementById('confirm-msg');
  const yes = document.getElementById('confirm-yes');
  const no = document.getElementById('confirm-no');
  function ask(text, label) {
    return new Promise(resolve => {
      msg.textContent = text;
      yes.textContent = label || 'Sí, continuar';
      const done = v => { dlg.close(); yes.onclick = no.onclick = null; resolve(v); };
      yes.onclick = () => done(true);
      no.onclick = () => done(false);
      dlg.oncancel = () => resolve(false);
      dlg.showModal();
      no.focus();
    });
  }
  document.addEventListener('submit', e => {
    const f = e.target;
    if (f.dataset.confirm && !f.dataset.confirmed) {
      e.preventDefault();
      ask(f.dataset.confirm, f.dataset.confirmLabel).then(ok => {
        if (ok) { f.dataset.confirmed = '1'; f.requestSubmit(); }
      });
      return;
    }
    f.querySelectorAll('button:not([type=button])').forEach(b => setTimeout(() => { b.disabled = true; }, 0));
  });
  // permite volver atrás sin que los botones queden bloqueados
  window.addEventListener('pageshow', () => document.querySelectorAll('button:disabled').forEach(b => {
    if (!b.hasAttribute('data-keep-disabled') && b.closest('form')) b.disabled = false;
  }));
})();
