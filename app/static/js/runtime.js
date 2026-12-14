/* JSW Control Tower - front-end runtime safeguards */
(function (w, d) {
  'use strict';
  if (w.JSWApp) return;
  const state = { toastTimer: null, errorCount: 0 };
  function toast(message) {
    let node = d.getElementById('jswGlobalToast');
    if (!node) {
      node = d.createElement('div'); node.id = 'jswGlobalToast'; node.setAttribute('role', 'status');
      node.setAttribute('aria-live', 'polite'); node.hidden = true; d.body.appendChild(node);
    }
    node.textContent = String(message || 'Something went wrong. Please retry.');
    node.hidden = false; node.classList.add('is-visible');
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => { node.classList.remove('is-visible'); setTimeout(() => { node.hidden = true; }, 220); }, 5200);
  }
  function safeMessage(reason) {
    const raw = reason && (reason.message || reason.reason || reason);
    const text = String(raw || 'Unexpected application error');
    // Do not expose server traces, file paths, or internal exception details to users.
    if (/traceback|file ".*", line|sqlite|sqlalchemy|password|token|secret/i.test(text))
      return 'The request could not be completed. Please retry or contact the Control Tower administrator.';
    return text.length > 180 ? text.slice(0, 177) + '…' : text;
  }
  w.addEventListener('error', function (event) {
    state.errorCount += 1;
    console.error('[JSW UI] Runtime error', event.error || event.message);
    toast('A page component encountered an error. Refresh the page if the issue continues.');
  });
  w.addEventListener('unhandledrejection', function (event) {
    state.errorCount += 1;
    console.error('[JSW UI] Unhandled async error', event.reason);
    toast(safeMessage(event.reason));
  });
  // Mark external navigation links and icon-only controls accessibly where labels exist.
  d.addEventListener('DOMContentLoaded', function () {
    d.querySelectorAll('a[target="_blank"]').forEach(a => {
      const rel = new Set((a.getAttribute('rel') || '').split(/\s+/).filter(Boolean));
      rel.add('noopener'); rel.add('noreferrer'); a.setAttribute('rel', Array.from(rel).join(' '));
    });
    d.querySelectorAll('button:not([aria-label])').forEach(button => {
      const text = (button.textContent || '').trim();
      if (text) button.setAttribute('aria-label', text.replace(/\s+/g, ' ').slice(0, 100));
    });
  });
  w.JSWApp = Object.freeze({ toast, getErrorCount: () => state.errorCount });
})(window, document);

