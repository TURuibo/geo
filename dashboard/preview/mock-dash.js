/* A small stand-in for the dashboard runtime's `dash` object. It follows the documented
   behaviour closely enough to exercise the page's calculations and drawings locally. */
(async () => {
  const DATASETS = ['kub', 'kommuner', 'karta', 'sni', 'ar', 'exempel', 'ai_bolag'];
  const DEFAULTS = { tema: '', region: '', sni: '', period: '', form: '', matt: 'antal', sort: 'ny' };
  const query = new URLSearchParams(location.search);
  if (query.get('theme')) document.documentElement.dataset.theme = query.get('theme');

  const sources = Object.fromEntries(DATASETS.map((id) => [id, { status: 'loading', data: [] }]));
  const calcs = {};
  const draws = {};
  const listeners = [];
  let params = { ...DEFAULTS, ...Object.fromEntries([...query].filter(([k]) => k in DEFAULTS)) };
  let cache = new Map();

  function data(id) {
    if (!(id in calcs)) return sources[id] ?? { status: 'missing', data: [] };
    if (!cache.has(id)) {
      const inputs = calcs[id].inputs.map(data);
      const waiting = inputs.find((s) => s.status !== 'ok');
      cache.set(id, waiting ? { status: waiting.status, data: null } : { status: 'ok', data: calcs[id].fn(...inputs.map((s) => s.data)) });
    }
    return cache.get(id);
  }
  function runDraw(name) {
    const d = draws[name];
    if (!d) return;
    document.querySelectorAll(`[data-draw="${name}"]`).forEach((el) => {
      if (el.closest('[hidden]')) return;
      try { d(el); } catch (e) { console.error('draw ' + name + ' threw', e); window.__errors.push(name + ': ' + e.message); }
    });
  }
  function run() {
    cache = new Map();
    listeners.forEach((fn) => fn());
    Object.keys(draws).forEach(runDraw);
  }
  window.__errors = [];
  window.addEventListener('error', (e) => window.__errors.push(e.message));
  window.dash = {
    data,
    calc: (id, def) => { calcs[id] = def; },
    loader: () => {},
    draw: (name, fn) => (fn ? (draws[name] = typeof fn === 'function' ? fn : fn.update) : runDraw(name)),
    onData: (fn) => listeners.push(fn),
    params: () => ({ ...params }),
    setParams: (patch) => { params = { ...params, ...patch }; run(); },
    resetParams: () => { params = { ...DEFAULTS }; run(); },
    refresh: () => {},
    setLink: () => {},
    colors: ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--c4)', 'var(--c5)', 'var(--c6)'],
  };

  const root = document.getElementById('dash-root');
  const html = await (await fetch('../page/index.html')).text();
  root.innerHTML = html.replace(/<script[^>]*><\/script>/g, '');
  const script = document.createElement('script');
  script.textContent = '{' + (await (await fetch('../page/app.js')).text()) + '\n}';
  document.body.append(script);
  run(); // first frame: everything still loading

  await Promise.all(DATASETS.map(async (id) => {
    const value = await (await fetch('../../data/dashboard/' + id + '.json')).json();
    const rows = Array.isArray(value.rows) && value.rows.every((r) => r && typeof r === 'object') ? value.rows : null;
    sources[id] = { status: 'ok', data: rows ?? value };
  }));
  run();
  let timer;
  window.addEventListener('resize', () => { clearTimeout(timer); timer = setTimeout(run, 60); });
  window.__ready = true;
})();
