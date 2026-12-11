'use strict';
// Display-only views over app/server.py's JSON API. Routes live in the URL hash, so views are linkable and Back works:
//   #/                                       every run
//   #/runs/<id>?q=&status=&country=&page=   one run: settings, stats, errors and its results
//   #/links?q=&provider=&country=&status=   attempts across runs, grouped by link
//   #/attempt/<run id>/<i>?tab=source       one attempt and its stored page

const view = document.getElementById('view');
const PAGE = 100;           // results per page on a run; imported runs have thousands
const SOURCE_CUT = 100000;  // characters of page source shown before "Show all"
let token = 0;  // bumped by every navigation and filter change, so stale loads and polls stop
let timer;      // the pending poll

/* ── DOM, fetch and format helpers ── */

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (typeof value === 'function') el.addEventListener(key.slice(2), value);
    else if (value != null && value !== false) el.setAttribute(key, value === true ? '' : value);
  }
  el.append(...kids.flat(Infinity).filter(kid => kid != null && kid !== false));
  return el;
}

async function get(url, as = 'json') {
  let res;
  try {
    res = await fetch(url);
  } catch {
    throw new Error('The server did not answer. Is app/server.py still running?');
  }
  if (!res.ok) throw new Error((await res.text()) || `HTTP ${res.status}`);
  return res[as]();
}

const query = params => new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString();
const withQuery = (path, params) => (query(params) ? `${path}?${query(params)}` : path);
const debounce = (fn, ms) => { let t; return () => { clearTimeout(t); t = setTimeout(fn, ms); }; };
const show = root => root.isConnected || view.replaceChildren(root);

const numbers = new Intl.NumberFormat('en-US');
const num = n => numbers.format(n);
const plural = (n, word) => `${num(n)} ${word}${n === 1 ? '' : 's'}`;
const pct = (n, of) => (of ? `${((100 * n) / of).toFixed(1)}%` : '—');
const secs = s => (s == null ? '—' : `${s.toFixed(2)}s`);
const two = n => String(n).padStart(2, '0');
const clock = s => {  // H:MM:SS; clamped because the run's host clock may run ahead of this browser's
  s = Math.max(0, Math.round(s));
  return `${Math.floor(s / 3600)}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}`;
};

function size(bytes) {  // the units scrape_html.py prints
  let n = bytes, unit = 0;
  while (n >= 1024 && unit < 3) { n /= 1024; unit++; }
  return unit ? `${n.toFixed(1)} ${['B', 'KB', 'MB', 'GB'][unit]}` : `${Math.round(n)} B`;
}
// Self-check: sizes and wall times must read the same as scrape_html.py's printed summary.
console.assert(size(1023) === '1023 B' && size(95209) === '93.0 KB' && size(3019855156) === '2.8 GB' && clock(5537) === '1:32:17',
  'app.js size()/clock() no longer match scrape_html.py');

const dateTime = new Intl.DateTimeFormat(undefined, {day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit'});
const timeOfDay = new Intl.DateTimeFormat(undefined, {hour: '2-digit', minute: '2-digit', second: '2-digit'});
const local = iso => dateTime.format(new Date(iso));
// local time, UTC on hover
const when = (iso, format = dateTime) =>
  (iso ? h('time', {datetime: iso, title: iso.replace('T', ' ').replace('Z', ' UTC')}, format.format(new Date(iso))) : '—');

const bare = url => url.replace(/^https?:\/\//i, '');
const host = url => { try { return new URL(url).host || url; } catch { return url; } };
// Only web links become clickable: a javascript: URL in an input file must not run inside the app.
const outLink = url => (/^https?:\/\//i.test(url) ? h('a', {class: 'out', href: url, target: '_blank', rel: 'noopener noreferrer'}, url) : url);

/* ── Shared pieces ── */

const hl = text => h('span', {class: 'hl'}, text);
const heading = (title, lede) => h('header', {class: 'head'}, h('h1', {}, title), lede && h('p', {class: 'lede'}, lede));
const crumbs = (...items) => h('nav', {class: 'crumbs', 'aria-label': 'Breadcrumb'}, items.map((item, n) => [n ? ' / ' : '', item]));
const cardHead = (title, note) => h('div', {class: 'card-head'}, h('h2', {}, title), note);
const tag = (text, kind) => h('span', {class: kind ? `tag ${kind}` : 'tag'}, text);
const muted = text => h('span', {class: 'muted'}, text);
const statusTag = r => tag(String(r.status), r.ok ? 'ok' : 'bad');
const country = cc => (cc ? tag(cc.toUpperCase()) : muted('provider default'));
const sizeOf = r => (r.bytes ? size(r.bytes) : '—');
const titleOrReason = r => h('td', {title: r.title || r.reason, class: r.ok ? null : 'muted'}, r.title || r.reason);
const fields = rows => h('dl', {class: 'fields'}, rows.filter(Boolean).map(([name, value]) => [h('dt', {}, name), h('dd', {}, value)]));
const row = (href, ...cells) => h('tr', {class: 'row', 'data-href': href}, cells);

// cols: [label, width, class]. Fixed tables keep every cell to one line, with the full text on hover.
const table = (cols, body, fixed) => h('div', {class: 'scroll'}, h('table', {class: fixed ? 'table fixed' : 'table'},
  h('thead', {}, h('tr', {}, cols.map(([label, width, cls]) => h('th', {scope: 'col', class: cls, style: width && `width:${width}`}, label)))),
  body));

function seg(label, options, value, pick) {  // a pill group; the pressed pill is the current value
  const group = h('div', {class: 'seg', role: 'group', 'aria-label': label});
  for (const [v, text] of options) {
    const button = h('button', {type: 'button', 'aria-pressed': String(v === value)}, text);
    button.addEventListener('click', () => {
      for (const b of group.children) b.setAttribute('aria-pressed', String(b === button));
      pick(v);
    });
    group.append(button);
  }
  return group;
}

function select(label, options, value, pick) {
  const el = h('select', {'aria-label': label}, options.map(([v, text]) => h('option', {value: v, selected: v === value}, text)));
  el.addEventListener('change', () => pick(el.value));
  return el;
}

function searchBox(label, value, pick) {
  const el = h('input', {type: 'search', value, placeholder: label, 'aria-label': label});
  el.addEventListener('input', debounce(() => pick(el.value.trim()), 250));
  return el;
}

const MASCOT = `<svg width="88" height="60" viewBox="0 0 88 60" fill="none" stroke="#0c0a09" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
  <path d="M23 52C23 31 31 15 44 13.5c3-4.5 8-6.5 14-6-3 2-4.5 5-4 8.5C61 23 65 36 65 52Z" fill="#fff"/>
  <path d="M31.5 52c0-11 5.5-18.5 12.5-18.5S56.5 41 56.5 52" fill="#fff"/>
  <path d="M39.5 42v3M48.5 42v3"/>
  <path d="M16 52c0-4 2.5-6.5 5.5-6.5S27 48 27 52M61 52c0-4 2.5-6.5 5.5-6.5S72 48 72 52" fill="#fff"/>
  <path d="M5 52h78"/>
</svg>`;

function empty(title, text) {  // the mascot peeks over empty and error states
  const art = h('span', {class: 'mascot', 'aria-hidden': 'true'});
  art.innerHTML = MASCOT;
  return h('div', {class: 'empty'}, art, h('h3', {}, title), text && h('p', {}, text));
}
const failure = e => empty("Couldn't load this", e.message);

// Loads now, then every ~5 s while load() reports a running run on screen, until the next navigation or filter change.
async function live(my, load, polled = false) {
  let again = polled;  // a failed poll tries again; a failed first load is the caller's to show
  try {
    again = await load(my);
  } catch (e) {
    if (!polled) throw e;
  }
  if (my !== token) return;
  document.body.classList.toggle('polling', again);
  if (again) timer = setTimeout(live, 5000, my, load, true);
}

function refilter(path, params, load, out) {  // a filter changed: same view, new data, no extra history entry
  if (!out.isConnected) return Promise.resolve();  // a debounced search that fires after the user left the view
  history.replaceState(null, '', withQuery(path, params));
  clearTimeout(timer);
  const my = ++token;
  return live(my, load).catch(e => my === token && out.replaceChildren(failure(e)));
}

/* ── Run pieces ── */

const who = run => run.provider_name || run.provider;
const unlocated = run => run.urls - Object.values(run.countries || {}).reduce((sum, n) => sum + n, 0);
const statusOf = run => tag(run.status, {running: 'live', interrupted: 'bad'}[run.status]);
const progress = run => h('span', {class: 'bar', title: `${num(run.stats.done)} of ${num(run.urls)}`},
  h('i', {style: `width:${run.urls ? (100 * run.stats.done) / run.urls : 0}%`}));
const runStatus = run => [statusOf(run), run.status === 'running' && progress(run)];

function perUrl(run) {  // per-URL country counts; rows without a country use the provider's default location
  const counts = Object.entries(run.countries || {}), rest = unlocated(run);
  if (!counts.length) return muted('provider default');
  const count = (text, n, kind) => tag([text, h('span', {class: 'n'}, `×${num(n)}`)], kind);
  return [counts.map(([cc, n]) => count(cc.toUpperCase(), n)), rest > 0 && count('provider default', rest, 'quiet')];
}

function paramTags(params) {
  const entries = Object.entries(params || {});
  return entries.length ? h('div', {class: 'tags'}, entries.map(([k, v]) => tag(`${k}=${v}`, 'mono'))) : muted('none');
}

function wallTime(run) {  // [value, note]
  const wall = run.stats.wall_secs;
  if (wall != null) return [clock(wall), wall ? `${(run.stats.done / wall).toFixed(2)} req/s` : ''];
  if (run.status === 'running') return [clock((Date.now() - Date.parse(run.started_at)) / 1000), 'so far'];
  return ['—', ''];
}

function runTitle(run) {
  const s = run.stats, done = `${num(s.done)} of ${num(run.urls)}`;
  if (run.status === 'running') return [`${who(run)} has done `, hl(done), ' links so far'];
  if (run.status === 'interrupted') return [`${who(run)} stopped after `, hl(done), ' links'];
  return [`${who(run)} fetched `, hl(pct(s.ok, s.done)), ` of ${plural(s.done, 'link')}`];
}

/* ── Views ── */

async function runsView(match, params, my) {
  document.title = 'Runs · GROW-Bench';
  const list = h('div');
  const root = h('div', {class: 'stack'},
    heading(['Every ', hl('scrape run'), ' you saved'], 'Newest first. Open a run for its settings, its errors and every link it fetched.'), list);
  await live(my, async my => {
    const {runs} = await get('/api/runs');
    if (my !== token) return false;
    list.replaceChildren(runs.length ? runsTable(runs)
      : h('section', {class: 'card'}, empty('No runs yet', 'Every run of scrape_html.py is saved to runs/ and shows up here.')));
    show(root);
    return runs.some(run => run.status === 'running');
  });
}

function runsTable(runs) {
  const cols = [['Run'], ['Input'], ['Done', null, 'num'], ['Success', null, 'num'], ['p50 / p95', null, 'num'], ['Wall', null, 'num'],
    ['Countries'], ['Params'], ['Status']];
  return h('section', {class: 'card flush'}, table(cols, runs.map(run => {
    const s = run.stats, href = `#/runs/${run.id}`, [wall, wallNote] = wallTime(run);
    return h('tbody', {class: 'row', 'data-href': href},
      h('tr', {},
        h('td', {}, h('a', {class: 'strong', href}, who(run)), h('div', {class: 'sub'}, when(run.started_at))),
        h('td', {}, h('div', {class: 'cut', title: run.input}, run.input),
          h('div', {class: 'sub'}, plural(run.urls, 'URL'), run.limit != null && ` · limit ${num(run.limit)}`)),
        h('td', {class: 'num'}, `${num(s.done)} / ${num(run.urls)}`),
        h('td', {class: 'num'}, pct(s.ok, s.done), h('div', {class: 'sub'}, `${num(s.failed)} failed`)),
        h('td', {class: 'num'}, `${secs(s.latency.p50)} / ${secs(s.latency.p95)}`),
        h('td', {class: 'num'}, wall, wallNote && h('div', {class: 'sub'}, wallNote)),
        h('td', {}, h('div', {class: 'tags'}, run.country && tag(`default ${run.country.toUpperCase()}`), perUrl(run))),
        h('td', {}, paramTags(run.params)),
        h('td', {}, runStatus(run))),
      run.note && h('tr', {class: 'note'}, h('td', {colspan: cols.length}, run.note, run.imported_from && ` (${run.imported_from})`)));
  })));
}

async function runView([, id], params, my) {
  const state = {q: params.q || '', status: params.status || '', country: params.country || '', page: Math.max(1, parseInt(params.page, 10) || 1)};
  const top = h('div'), stats = h('section', {class: 'card stats'}), settings = h('section', {class: 'card'});
  const errors = h('section', {class: 'card flush'}), count = h('span', {class: 'muted'}), tools = h('div', {class: 'tools'});
  const rows = h('div'), pager = h('div', {class: 'pager'});
  const results = h('section', {class: 'card flush'}, cardHead('Results', count), tools, rows, pager);
  const root = h('div', {class: 'stack'}, top, stats, h('div', {class: 'grid2'}, settings, errors), results);
  const reload = () => refilter(`#/runs/${id}`, {...state, page: state.page > 1 && state.page}, load, rows);
  const refine = change => { Object.assign(state, change, {page: 1}); return reload(); };
  const turn = page => {
    state.page = page;
    reload().then(() => results.getBoundingClientRect().top < 0 && results.scrollIntoView());
  };

  function filters(run) {
    const countries = Object.keys(run.countries || {}).sort().map(cc => [cc, cc.toUpperCase()]);
    if (unlocated(run) > 0) countries.push(['none', 'Provider default']);
    return [
      searchBox('Search URL, title or reason', state.q, q => refine({q})),
      seg('Status', [['', 'All'], ['ok', 'Succeeded'], ['failed', 'Failed']], state.status, status => refine({status})),
      countries.length > 1 && select('Country', [['', 'All countries'], ...countries], state.country, cc => refine({country: cc})),
    ];
  }

  async function load(my) {
    const offset = (state.page - 1) * PAGE;
    const d = await get(`/api/runs/${id}?${query({q: state.q, status: state.status, country: state.country, offset, limit: PAGE})}`);
    if (my !== token) return false;
    const {run, total} = d, s = run.stats, started = local(run.started_at), [wall, wallNote] = wallTime(run);
    document.title = `${who(run)} · ${started} · GROW-Bench`;

    top.replaceChildren(crumbs(h('a', {href: '#/'}, 'Runs'), `${who(run)} · ${started}`),
      heading(runTitle(run), [statusOf(run), 'Started ', when(run.started_at), ' from ', run.input]));
    stats.replaceChildren(...[
      ['Done', num(s.done), [`of ${plural(run.urls, 'link')}`, run.status === 'running' && progress(run)]],
      ['Succeeded', pct(s.ok, s.done), `${num(s.ok)} ok · ${num(s.failed)} failed` + (s.recovered ? ` · ${num(s.recovered)} after a retry` : '')],
      ['Latency p50', secs(s.latency.p50), `avg ${secs(s.latency.avg)}`],
      ['Latency p95', secs(s.latency.p95), `max ${secs(s.latency.max)}`],
      ['HTML', size(s.html_bytes), s.ok ? `avg ${size(s.html_bytes / s.ok)} a page` : 'successful pages only'],
      ['Wall time', wall, wallNote],
    ].map(([label, value, note]) => h('div', {class: 'tile'}, h('div', {class: 'label'}, label), h('div', {class: 'value'}, value),
      h('div', {class: 'sub'}, note))));
    settings.replaceChildren(h('h2', {}, 'Settings'), fields([
      ['Command', h('code', {}, run.command)],
      ['Product', run.provider_doc || who(run)],
      ['Input', run.input],
      ['URLs', [num(run.urls), run.limit != null && ` (limit ${num(run.limit)})`]],
      ['Concurrency', run.concurrency],
      ['Retries', run.retries ? `up to ${run.retries} rounds · ${num(s.retried || 0)} URLs retried, ${num(s.recovered || 0)} recovered · ${num(s.attempts || s.done)} requests` : muted('none')],
      ['Default country', run.country ? tag(run.country.toUpperCase()) : muted('provider default')],
      ['Countries by domain', run.country_map && Object.keys(run.country_map).length
        ? h('div', {class: 'tags'}, Object.entries(run.country_map).map(([domain, cc]) => tag(`${domain} → ${cc.toUpperCase()}`)))
        : muted('none')],
      ['Per-URL countries', h('div', {class: 'tags'}, perUrl(run))],
      ['Params', paramTags(run.params)],
      run.provider_settings && Object.keys(run.provider_settings).length
        && ['Provider settings', h('div', {class: 'tags'}, Object.entries(run.provider_settings).map(([name, value]) => tag(`${name}: ${value}`)))],
      run.reruns && run.reruns.length && ['Reruns', h('ul', {class: 'lines'}, run.reruns.map(p => h('li', {},
        when(p.started_at), ` · ${plural(p.urls, 'URL')} from ${p.input} · ${num(p.recovered || 0)} recovered · on ${p.host} · `,
        Object.keys(p.provider_settings || {}).length
          ? Object.entries(p.provider_settings).map(([name, value]) => `${name}: ${value}`).join(' · ') : 'no client proxy',
        h('div', {class: 'sub'}, h('code', {}, p.command)))))],
      ['Timeout', `${run.timeout}s`],
      ['Host', run.host],
      ['Started', when(run.started_at)],
      ['Finished', when(run.finished_at)],
      ['Status', statusOf(run)],
      run.imported_from && ['Imported from', [run.imported_from, run.note && h('div', {class: 'sub'}, run.note)]],
      !run.imported_from && run.note && ['Note', run.note],
    ]));
    errors.replaceChildren(cardHead('Errors', h('span', {class: 'muted'}, plural(s.failed, 'failed request'))), s.errors.length
      ? table([['Status', '88px'], ['Reason'], ['Count', '72px', 'num'], ['Share', '72px', 'num']], h('tbody', {}, s.errors.map(e =>
        h('tr', {}, h('td', {}, tag(e.status, 'bad')), h('td', {}, e.reason), h('td', {class: 'num'}, num(e.count)),
          h('td', {class: 'num'}, pct(e.count, s.done))))))
      : h('p', {class: 'pad muted'}, s.done ? 'No request failed.' : 'No results yet.'));

    if (!tools.firstChild) tools.append(...filters(run).filter(Boolean));
    count.textContent = d.results.length ? `${num(offset + 1)}–${num(offset + d.results.length)} of ${num(total)}` : plural(total, 'result');
    rows.replaceChildren(d.results.length
      ? table([['#', '84px', 'num'], ['URL'], ['Country', '132px'], ['Status', '76px'], ['Latency', '84px', 'num'], ['Size', '88px', 'num'],
        ['Title or reason'], ['Finished', '120px']], h('tbody', {}, d.results.map(r => row(`#/attempt/${id}/${r.i}`,
        h('td', {class: 'num'}, h('a', {href: `#/attempt/${id}/${r.i}`}, r.i)),
        h('td', {title: r.url}, bare(r.url)),
        h('td', {}, country(r.country)),
        h('td', {}, statusTag(r)),
        h('td', {class: 'num'}, secs(r.secs)),
        h('td', {class: 'num'}, sizeOf(r)),
        titleOrReason(r),
        h('td', {}, when(r.at, timeOfDay))))), true)
      : empty(total ? 'Nothing on this page' : state.q || state.status || state.country ? 'No result matches' : 'No results yet',
        total ? 'Go back a page.' : state.q || state.status || state.country ? 'Try another search or clear a filter.' : 'Results show up as the run fetches them.'));
    const pages = Math.max(1, Math.ceil(total / PAGE));
    pager.hidden = pages === 1 && state.page === 1;
    pager.replaceChildren(
      h('button', {class: 'btn', type: 'button', disabled: state.page <= 1, onclick: () => turn(state.page - 1)}, '← Previous'),
      h('span', {class: 'muted'}, `Page ${num(state.page)} of ${num(pages)}`),
      h('button', {class: 'btn', type: 'button', disabled: state.page >= pages, onclick: () => turn(state.page + 1)}, 'Next →'));
    show(root);
    return run.status === 'running';
  }

  await live(my, load);
}

async function linksView(match, params, my) {
  const state = {q: params.q || '', provider: params.provider || '', country: params.country || '', status: params.status || ''};
  document.title = 'Links · GROW-Bench';
  const tools = h('div', {class: 'tools card'}), count = h('p', {class: 'count muted'}), out = h('div');
  const root = h('div', {class: 'stack'},
    heading(['Search ', hl('every link'), ' you scraped'], 'Each link lists its attempts across runs and providers, newest run first.'),
    tools, count, out);
  const refine = change => refilter('#/links', Object.assign(state, change), load, out);

  async function load(my) {
    const search = query(state);
    const [{runs, facets}, found] = await Promise.all([get('/api/runs'), search ? get(`/api/search?${search}`) : null]);
    if (my !== token) return false;
    if (!tools.firstChild) {
      tools.append(
        searchBox('Search a URL, page title or error', state.q, q => refine({q})),
        select('Provider', [['', 'All providers'], ...facets.providers.map(p => [p.id, p.name])], state.provider, provider => refine({provider})),
        select('Country', [['', 'All countries'], ['none', 'Provider default'], ...facets.countries.map(cc => [cc, cc.toUpperCase()])],
          state.country, cc => refine({country: cc})),
        seg('Status', [['', 'All'], ['ok', 'Succeeded'], ['failed', 'Failed']], state.status, status => refine({status})));
      show(root);
      tools.firstChild.focus();
    }
    if (!found) {
      count.textContent = '';
      out.replaceChildren(h('section', {class: 'card'},
        empty('Search the links you scraped', 'Type part of a URL, a page title or an error, or pick a filter.')));
      return false;
    }
    const groups = [];  // results come sorted by URL, so each link's attempts are consecutive
    for (const r of found.results) {
      const last = groups[groups.length - 1];
      if (last && last[0].url === r.url) last.push(r);
      else groups.push([r]);
    }
    count.textContent = !found.total ? ''
      : found.total > found.results.length
        ? `Showing the first ${num(found.results.length)} of ${num(found.total)} attempts. Narrow the search to see the rest.`
        : `${plural(found.total, 'attempt')} at ${plural(groups.length, 'link')}`;
    out.replaceChildren(groups.length ? linksTable(groups)
      : h('section', {class: 'card'}, empty('No attempt matches', 'Try part of the address, or clear a filter.')));
    const running = new Set(runs.filter(run => run.status === 'running').map(run => run.id));
    return found.results.some(r => running.has(r.run));
  }

  await live(my, load);
}

function linksTable(groups) {
  const cols = [['Provider', '136px'], ['Country', '132px'], ['Status', '76px'], ['Latency', '84px', 'num'], ['Size', '88px', 'num'],
    ['Title or reason'], ['Run', '200px']];
  return h('section', {class: 'card flush'}, table(cols, groups.map(attempts => h('tbody', {},
    h('tr', {class: 'group'}, h('th', {colspan: cols.length, scope: 'rowgroup'}, outLink(attempts[0].url),
      h('span', {class: 'muted'}, ` · ${plural(attempts.length, 'attempt')}, ${num(attempts.filter(r => r.ok).length)} ok`))),
    attempts.map(r => row(`#/attempt/${r.run}/${r.i}`,
      h('td', {}, h('a', {href: `#/attempt/${r.run}/${r.i}`}, r.provider_name || r.provider)),
      h('td', {}, country(r.country)),
      h('td', {}, statusTag(r)),
      h('td', {class: 'num'}, secs(r.secs)),
      h('td', {class: 'num'}, sizeOf(r)),
      titleOrReason(r),
      h('td', {}, h('a', {href: `#/runs/${r.run}`}, when(r.run_started_at))))))), true));
}

// The API has no single-attempt call: page through the run's results (completion order) for input row i.
async function findAttempt(id, i) {
  for (let offset = 0; ; offset += 1000) {
    const d = await get(`/api/runs/${id}?offset=${offset}&limit=1000`);
    const r = d.results.find(x => x.i === i);
    if (r) return {run: d.run, r};
    if (offset + 1000 >= d.total) throw new Error(`Run ${id} has no row ${i}.`);
  }
}

async function attemptView([, id, i], params, my) {
  const {run, r} = await findAttempt(id, Number(i));
  if (my !== token) return;
  const started = local(run.started_at);
  document.title = `${host(r.url)} · ${who(run)} · GROW-Bench`;
  view.replaceChildren(h('div', {class: 'stack'},
    h('div', {},
      crumbs(h('a', {href: '#/'}, 'Runs'), h('a', {href: `#/runs/${id}`}, `${who(run)} · ${started}`), `Row ${r.i}`),
      heading([`${who(run)} on `, hl(host(r.url))], outLink(r.url))),
    h('section', {class: 'card'}, h('h2', {}, 'Attempt'), fields([
      ['Status', [statusTag(r), r.ok ? ' Succeeded' : ' Failed']],
      [r.ok ? 'Title' : 'Reason', r.title || r.reason || '—'],
      ['URL', outLink(r.url)],
      ['Country', country(r.country)],
      ['Latency', secs(r.secs)],
      ['Size', r.bytes ? `${size(r.bytes)} · ${plural(r.bytes, 'byte')}` : '—'],
      ['Details', r.details && r.details.length ? h('ul', {class: 'lines'}, r.details.map(line => h('li', {}, line))) : muted('none')],
      ['Input row', `${num(r.i)} of ${num(run.urls)} in ${run.input}`],
      ['Finished', when(r.at)],
      ['Run', h('a', {href: `#/runs/${id}`}, `${who(run)} · ${started}`)],
      ['Stored page', r.page ? h('code', {}, r.page) : muted('nothing stored')],
    ])),
    r.page ? storedPage(id, r, params.tab === 'source' ? 'source' : 'preview')
      : h('section', {class: 'card'}, h('h2', {}, 'Stored page'), empty('No page stored', run.imported_from
        ? run.note || `This run was imported from ${run.imported_from}.` : 'Nothing was saved for this attempt.'))));
}

function storedPage(id, r, tab) {
  const src = kind => `/api/page/${id}/${r.i}?view=${kind}`;
  const panel = h('div');
  let current, source;  // the page source, fetched the first time the Source tab opens

  async function pick(name) {
    current = name;
    history.replaceState(null, '', withQuery(`#/attempt/${id}/${r.i}`, {tab: name === 'source' && name}));
    if (name === 'preview') {
      panel.replaceChildren(h('div', {class: 'frame'}, h('iframe', {sandbox: '', src: src('preview'), title: `Stored page of ${r.url}`})));
      return;
    }
    panel.replaceChildren(h('p', {class: 'loading'}, 'Loading the source…'));
    try {
      source = source ?? await get(src('source'), 'text');
    } catch (e) {
      if (current === 'source') panel.replaceChildren(h('section', {class: 'card'}, failure(e)));
      return;
    }
    if (current !== 'source') return;
    const cut = source.length > SOURCE_CUT;
    const pre = h('pre', {class: 'source'}, cut ? source.slice(0, SOURCE_CUT) : source);
    const more = cut && h('p', {class: 'more muted'}, `Showing the first ${num(SOURCE_CUT)} of ${num(source.length)} characters.`,
      h('button', {class: 'btn', type: 'button', onclick: () => { pre.textContent = source; more.remove(); }}, 'Show all'));
    panel.replaceChildren(...[more, pre].filter(Boolean));
  }

  pick(tab);
  return h('section', {},
    h('div', {class: 'stored-head'}, h('h2', {}, 'Stored page'),
      h('div', {class: 'tabs'}, seg('Stored page view', [['preview', 'Preview'], ['source', 'Source']], tab, pick),
        h('a', {class: 'btn', href: src('download'), download: ''}, 'Download ↓'))),
    panel);
}

/* ── Router ── */

const routes = [
  [/^#?\/?$/, runsView],
  [/^#\/runs\/([\w.-]+)$/, runView],
  [/^#\/links$/, linksView],
  [/^#\/attempt\/([\w.-]+)\/(\d+)$/, attemptView],
];
const scrolls = {};  // scroll position per URL, restored when Back returns to it
history.scrollRestoration = 'manual';

async function route() {
  clearTimeout(timer);
  const my = ++token;
  document.body.classList.remove('polling');
  const [path, search] = location.hash.split('?');
  const [pattern, render] = routes.find(([re]) => re.test(path)) || [];
  for (const a of document.querySelectorAll('[data-nav]')) {
    if (a.dataset.nav === (path.startsWith('#/links') ? 'links' : 'runs')) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  view.replaceChildren(h('p', {class: 'loading'}, 'Loading…'));
  try {
    if (!render) throw new Error('There is no page at this address.');
    await render(path.match(pattern), Object.fromEntries(new URLSearchParams(search)), my);
    if (my === token) scrollTo(0, scrolls[location.href] || 0);
  } catch (e) {
    if (my === token) view.replaceChildren(h('section', {class: 'card'}, failure(e)));
  }
}

// Rows open their link; real links, buttons and text selections inside them keep their own behaviour.
document.addEventListener('click', e => {
  const target = e.target.closest('[data-href]');
  if (!target || e.target.closest('a, button') || String(getSelection())) return;
  if (e.metaKey || e.ctrlKey) open(target.dataset.href);
  else location.hash = target.dataset.href;
});
addEventListener('hashchange', e => { scrolls[e.oldURL] = scrollY; route(); });
route();
