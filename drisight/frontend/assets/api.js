/* Small helpers shared by every page. */
(function () {
  const API = '/api';

  // Free servers sleep when idle. If a request is slow, tell the user why.
  let pending = 0, wakeTimer = null;
  function wakeOn() {
    pending++;
    if (!wakeTimer) wakeTimer = setTimeout(() => {
      let el = document.getElementById('wake');
      if (!el) { el = document.createElement('div'); el.id = 'wake'; el.setAttribute('role', 'status'); document.body.prepend(el); }
      el.textContent = 'Starting the server. Free hosting sleeps when idle, so the first request can take up to a minute.';
      el.classList.add('show');
    }, 4000);
  }
  function wakeOff() {
    pending = Math.max(0, pending - 1);
    if (pending === 0) { clearTimeout(wakeTimer); wakeTimer = null; const el = document.getElementById('wake'); if (el) el.classList.remove('show'); }
  }

  async function api(path, opts = {}) {
    const o = { credentials: 'same-origin', ...opts, headers: { ...(opts.headers || {}) } };
    if (o.json !== undefined) { o.body = JSON.stringify(o.json); o.headers['Content-Type'] = 'application/json'; delete o.json; }
    wakeOn();
    let res;
    try { res = await fetch(API + path, o); }
    catch (e) { throw Object.assign(new Error('Cannot reach the server. Check your internet connection and try again.'), { network: true }); }
    finally { wakeOff(); }
    let data = null;
    const type = res.headers.get('content-type') || '';
    if (type.includes('application/json')) data = await res.json();
    if (res.status === 401 && !opts.noRedirect) {
      location.href = '/login?next=' + encodeURIComponent(location.pathname + location.hash);
      throw new Error('Please log in.');
    }
    if (!res.ok) {
      const msg = (data && data.detail) || (res.status >= 500 ? 'The server had a problem. Try again in a moment.' : 'Request failed (' + res.status + ').');
      throw Object.assign(new Error(typeof msg === 'string' ? msg : 'Check the form and try again.'), { status: res.status, data });
    }
    return data;
  }

  function esc(v) {
    return String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function toast(msg, isErr) {
    let t = document.getElementById('toast');
    if (!t) { t = document.createElement('div'); t.id = 'toast'; t.setAttribute('role', 'status'); document.body.appendChild(t); }
    t.textContent = msg; t.className = 'show' + (isErr ? ' err' : '');
    clearTimeout(toast.t); toast.t = setTimeout(() => t.className = '', isErr ? 5000 : 2800);
  }

  function theme(set) {
    const root = document.documentElement;
    if (set) { root.dataset.theme = set; try { localStorage.setItem('dri-theme', set); } catch (e) {} return set; }
    let t = null; try { t = localStorage.getItem('dri-theme'); } catch (e) {}
    t = t || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
    root.dataset.theme = t; return t;
  }

  window.Dri = { api, esc, toast, theme };
})();
