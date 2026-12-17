/* A short-lived, per-login tab cache. Never uses public HTTP caching. */
(() => {
  const session = document.currentScript.dataset.session;
  const key = 'co2-saved-readings:' + session;
  const lifetime = 60000;
  let pending = null;
  let controller = null;
  let generation = 0;
  function read() {
    try {
      const entry = JSON.parse(sessionStorage.getItem(key));
      if (!entry || Date.now()-entry.at > lifetime || !Array.isArray(entry.page.items)) return null;
      return entry.page;
    } catch { return null; }
  }
  function clear() {
    generation++;
    if (controller) controller.abort();
    pending = null;
    try { sessionStorage.removeItem(key); } catch {}
  }
  function clearAll() {
    clear();
    try {
      for (const name of Object.keys(sessionStorage)) {
        if (name.startsWith('co2-saved-readings:')) sessionStorage.removeItem(name);
      }
    } catch {}
  }
  function refresh() {
    if (pending) return pending;
    const version = generation;
    const activeController = new AbortController();
    controller = activeController;
    const timer = setTimeout(() => activeController.abort(), 12000);
    const operation = (async () => {
      const response = await fetch('/api/saved-readings', {cache:'no-store',signal:activeController.signal});
      if (response.status === 401) {
        clearAll();
        location.assign('/login');
        throw Error('Sign in required');
      }
      if (!response.ok) throw Error('Saved readings unavailable');
      const page = await response.json();
      if (!Array.isArray(page.items)) throw Error('Invalid saved readings');
      if (version === generation) {
        try { sessionStorage.setItem(key,JSON.stringify({at:Date.now(),page})); } catch {}
      }
      return page;
    })();
    pending = operation;
    operation.finally(() => {
      clearTimeout(timer);
      if (pending === operation) { pending=null;controller=null; }
    }).catch(() => {});
    return operation;
  }
  function prefetch() { return read() ? Promise.resolve(read()) : refresh(); }
  window.CO2SavedCache = {read,refresh,prefetch,clear,clearAll};
  document.addEventListener('DOMContentLoaded', () => {
    // Remove leftovers from an earlier login in this tab.
    try {
      for (const name of Object.keys(sessionStorage)) {
        if (name.startsWith('co2-saved-readings:') && name !== key) sessionStorage.removeItem(name);
      }
    } catch {}
    document.querySelectorAll('form[action="/logout"]').forEach(form => form.addEventListener('submit',clearAll));
    document.querySelectorAll('a[href="/saved-readings"]').forEach(link => {
      for (const event of ['pointerenter','focus','touchstart']) link.addEventListener(event,()=>prefetch().catch(()=>{}),{passive:true});
    });
    if (location.pathname !== '/saved-readings') {
      setTimeout(() => { if (!document.hidden) prefetch().catch(()=>{}); },700);
    }
  });
})();
