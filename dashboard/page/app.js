/* 瑞典公司全景: calculations and drawings.
   Data: kub (counts by municipality x industry x period x legal form x AI kind), kommuner,
   karta, sni, ar, exempel, ai_bolag. Filters live in dash.params(): tema, region, sni,
   period, form, matt. */

// plain ASCII minus, so that a printed negative number reads the same as its data cell
const svLocale = d3.formatLocale({ decimal: '.', thousands: ',', grouping: [3], currency: ['', ''], minus: '-' });
const svInt = svLocale.format(',');
const svOne = svLocale.format(',.1f');
const svTwo = svLocale.format(',.2f');
const svRound = (v, digits) => (Number.isFinite(v) ? Number(v.toFixed(digits)) : null);
const svShare = (part, whole, digits = 1) => (whole > 0 ? svRound((100 * part) / whole, digits) : null);
const svPeriodYear = (label) => (label === '<1990' ? 1989 : label.startsWith('1990') ? 1999 : Number(label));
const svUnknown = '未分类';

/* Which cube cells the current filters keep. `skip` leaves one filter out, so a chart can
   show every choice along its own dimension. */
function svMasks(kub, p, skip) {
  const d = kub.dim;
  const region = skip === 'region' ? '' : p.region || '';
  const sni = skip === 'sni' ? '' : p.sni || '';
  const period = skip === 'period' ? '' : p.period || '';
  const form = skip === 'form' ? '' : p.form || '';
  const tema = skip === 'tema' ? '' : p.tema || '';
  return {
    A: d.ai.map((kind) => tema === '' || (tema === 'ai' ? kind.kod !== '' : kind.kod === tema)),
    K: d.kommun.map((kod) => region === '' || (region.length === 2 ? kod.slice(0, 2) === region : kod === region)),
    S: d.sni.map((kod, i) => sni === '' || (sni === '?' ? kod === '' : sni.length === 1 ? d.avd[i] === sni : kod !== '' && kod.startsWith(sni))),
    T: d.period.map((label) => period === '' || (period === 'lt2000' ? svPeriodYear(label) < 2000 : svPeriodYear(label) >= Number(period.slice(2)))),
    F: d.form.map((f) => form === '' || f.kod === form),
  };
}

/* Sum the kept cells, grouped by one cube column ('k', 's', 'p', 'f' or 'a'). */
function svSumBy(kub, m, column, size) {
  const out = new Array(size).fill(0);
  const { k, s, p, f, a, n } = kub;
  const g = kub[column];
  for (let i = 0; i < n.length; i++) {
    if (m.K[k[i]] && m.S[s[i]] && m.T[p[i]] && m.F[f[i]] && m.A[a[i]]) out[g[i]] += n[i];
  }
  return out;
}

/* Industry labels by code: section letters in Chinese, divisions and classes in English. */
function svLabels(sniRows) {
  const names = new Map([['?', svUnknown], ['', svUnknown]]);
  for (const r of sniRows) {
    names.set(r.kod, r.namn_en);
    names.set(r.huvudgrupp, r.huvudgrupp_en);
    names.set(r.avdelning, r.avdelning_zh);
  }
  return names;
}

/* The level the industry chart shows for a filter value, as [code of each cube class]. */
function svIndustryLevel(kub, sni) {
  const d = kub.dim;
  if (sni === '') return d.sni.map((kod, i) => (kod === '' ? '?' : d.avd[i]));
  if (sni === '?') return d.sni.map((kod) => (kod === '' ? '?' : null));
  if (sni.length === 1) return d.sni.map((kod, i) => (d.avd[i] === sni && kod !== '' ? kod.slice(0, 2) : null));
  const division = sni.slice(0, 2);
  return d.sni.map((kod) => (kod.startsWith(division) && kod !== '' ? kod : null));
}

/* Rows of the sample, or of the AI list when a theme is chosen, that pass the filters. */
function svSampleMatches(exempel, aiBolag, sniRows, p) {
  const tema = p.tema || '';
  const region = p.region || '';
  const sni = p.sni || '';
  const period = p.period || '';
  const form = p.form || '';
  const section = new Map(sniRows.map((r) => [r.kod, r.avdelning]));
  return (tema === '' ? exempel : aiBolag).filter(
    (r) =>
      (tema === '' || tema === 'ai' || r.typ === tema) &&
      (region === '' || (region.length === 2 ? r.kommun.slice(0, 2) === region : r.kommun === region)) &&
      (sni === '' || (sni.length === 1 ? section.get(r.sni) === sni : r.sni.startsWith(sni))) &&
      (period === '' || (period === 'lt2000' ? r.ar < 2000 : r.ar >= Number(period.slice(2)))) &&
      (form === '' || r.form === form),
  );
}

// ---------------------------------------------------------------- calculations

dash.calc('stand', {
  title: '数据日期和全国在营法人总数',
  description: '两份源文件的发布日期，以及立方体里全部在营法人的合计。',
  inputs: ['kub'],
  fn: (kub) => [{ bolagsverket: kub.stamp.bolagsverket, scb: kub.stamp.scb, aktiva: d3.sum(kub.n) }],
});

dash.calc('urval', {
  title: '当前筛选的关键数字',
  description: '按主题、地区、行业、注册时间和法律形式筛选后的在营法人数，以及占全国的比例、每千居民数量、2022 年以来注册的占比和最大的行业。',
  inputs: ['kub', 'kommuner', 'sni'],
  fn: (kub, kommuner, sni) => {
    const p = dash.params();
    const d = kub.dim;
    const region = p.region || '';
    const byPeriod = svSumBy(kub, svMasks(kub, p), 'p', d.period.length);
    const antal = d3.sum(byPeriod);
    const unga = d3.sum(byPeriod.filter((_, i) => svPeriodYear(d.period[i]) >= 2022));
    const folkmangd = d3.sum(
      kommuner.filter((r) => region === '' || (region.length === 2 ? r.lan_kod === region : r.kod === region)),
      (r) => r.folkmangd,
    );
    const utanOrt = svSumBy(kub, svMasks(kub, p, 'region'), 'k', d.kommun.length)[d.kommun.length - 1];
    const level = svIndustryLevel(kub, p.sni || '');
    const byClass = svSumBy(kub, svMasks(kub, p), 's', d.sni.length);
    const byGroup = d3.rollup(d3.range(d.sni.length).filter((i) => level[i] !== null), (ix) => d3.sum(ix, (i) => byClass[i]), (i) => level[i]);
    const top = d3.greatest(byGroup, ([, n]) => n);
    const names = svLabels(sni);
    return [
      {
        antal,
        andel_pct: svShare(antal, d3.sum(kub.n)),
        folkmangd,
        per_1000: folkmangd > 0 ? svRound((1000 * antal) / folkmangd, 1) : null,
        unga,
        unga_pct: svShare(unga, antal),
        utan_ort: utanOrt,
        storst: top && top[1] > 0 ? names.get(top[0]) ?? top[0] : null,
        storst_pct: top ? svShare(top[1], antal) : null,
      },
    ];
  },
});

dash.calc('urval_kommun', {
  title: '各市镇的公司数',
  description: '每个市镇里符合行业、注册时间和法律形式筛选的在营法人数（不受地区筛选影响），每千居民数量，占该市镇全部在营法人的比例，以及集中度：该比例除以全国的同一比例。',
  inputs: ['kub', 'kommuner'],
  fn: (kub, kommuner) => {
    const p = dash.params();
    const size = kub.dim.kommun.length;
    const all = svMasks(kub, {});
    const vald = svSumBy(kub, svMasks(kub, p, 'region'), 'k', size);
    const alla = svSumBy(kub, all, 'k', size);
    const riket = d3.sum(vald) / d3.sum(alla);
    const region = p.region || '';
    return kommuner.map((r, i) => ({
      kod: r.kod,
      namn: r.namn,
      lan: r.lan,
      antal: vald[i],
      per_1000: svRound((1000 * vald[i]) / r.folkmangd, 1),
      andel_pct: svShare(vald[i], alla[i]),
      lq: alla[i] > 0 && riket > 0 ? svRound(vald[i] / alla[i] / riket, 2) : null,
      vald: region !== '' && (region.length === 2 ? r.lan_kod === region : r.kod === region),
    }));
  },
});

dash.calc('urval_bransch', {
  title: '各行业的公司数',
  description: '当前行业层级下每个行业的在营法人数（受地区、注册时间和法律形式筛选影响），以及占这一层合计的比例。',
  inputs: ['kub', 'sni'],
  fn: (kub, sni) => {
    const p = dash.params();
    const chosen = p.sni || '';
    const level = svIndustryLevel(kub, chosen);
    const byClass = svSumBy(kub, svMasks(kub, p, 'sni'), 's', kub.dim.sni.length);
    const groups = d3.rollup(d3.range(level.length).filter((i) => level[i] !== null), (ix) => d3.sum(ix, (i) => byClass[i]), (i) => level[i]);
    const total = d3.sum(groups.values());
    const names = svLabels(sni);
    return Array.from(groups, ([kod, antal]) => ({
      kod,
      namn: names.get(kod) ?? kod,
      antal,
      andel_pct: svShare(antal, total),
      vald: chosen.length === 5 && kod === chosen,
    })).sort((a, b) => d3.descending(a.antal, b.antal) || d3.ascending(a.kod, b.kod));
  },
});

dash.calc('urval_ar', {
  title: '按注册年份',
  description: '符合地区、行业和法律形式筛选的在营法人，按注册年份分组。2000 年以前合并成两组。',
  inputs: ['kub'],
  fn: (kub) => {
    const p = dash.params();
    const periods = kub.dim.period;
    const counts = svSumBy(kub, svMasks(kub, p, 'period'), 'p', periods.length);
    const kept = svMasks(kub, p).T;
    return periods.map((period, i) => ({ period, antal: counts[i], vald: kept[i] }));
  },
});

dash.calc('urval_form', {
  title: '按法律形式',
  description: '符合地区、行业和注册时间筛选的在营法人，按法律形式分组。',
  inputs: ['kub'],
  fn: (kub) => {
    const p = dash.params();
    const forms = kub.dim.form;
    const counts = svSumBy(kub, svMasks(kub, p, 'form'), 'f', forms.length);
    const total = d3.sum(counts);
    return forms
      .map((f, i) => ({ kod: f.kod, namn: f.namn, antal: counts[i], andel_pct: svShare(counts[i], total), vald: (p.form || '') === f.kod }))
      .sort((a, b) => d3.descending(a.antal, b.antal));
  },
});

dash.calc('urval_exempel', {
  title: '符合筛选的样本公司',
  description: '固定样本里符合当前筛选的公司，带上行业和市镇的名称。超过 60 家时等间隔取 60 家，让各行业都有机会出现。选了 AI 主题时不用这份样本。',
  inputs: ['exempel', 'sni', 'kommuner'],
  fn: (exempel, sni, kommuner) => {
    const p = dash.params();
    if (p.tema) return [];
    const names = new Map(sni.map((r) => [r.kod, r.namn_en]));
    const places = new Map(kommuner.map((r) => [r.kod, r.namn]));
    const matches = svSampleMatches(exempel, [], sni, p);
    const stride = Math.max(1, Math.floor(matches.length / 60));
    return matches
      .filter((_, i) => i % stride === 0)
      .slice(0, 60)
      .map((r) => ({ orgnr: r.orgnr, namn: r.namn, bransch: r.sni + ' ' + (names.get(r.sni) ?? ''), ort: places.get(r.kommun) ?? '', ar: r.ar, beskrivning: r.beskrivning }));
  },
});

dash.calc('urval_ai_lista', {
  title: 'AI 相关公司清单',
  description: '选了 AI 主题时，符合筛选的 AI 相关公司，带最新一份数字年报的营收、净利润和员工数（金额为千克朗）。默认新注册的在前；按营收、净利润或员工排序时只列有该数字的公司。最多 300 家。',
  inputs: ['ai_bolag', 'sni', 'kommuner', 'kub'],
  fn: (aiBolag, sni, kommuner, kub) => {
    const p = dash.params();
    if (!p.tema) return [];
    const places = new Map(kommuner.map((r) => [r.kod, r.namn]));
    const kinds = new Map(kub.dim.ai.map((kind) => [kind.kod, kind.namn]));
    const key = p.sort === 'oms' ? 'omsattning_tkr' : p.sort === 'res' ? 'resultat_tkr' : p.sort === 'anst' ? 'anstallda' : null;
    const matches = svSampleMatches([], aiBolag, sni, p);
    const value = (r) => (key === 'omsattning_tkr' ? r.omsattning_tkr : key === 'resultat_tkr' ? r.resultat_tkr : r.anstallda);
    const ordered = key === null ? matches : matches.filter((r) => value(r) !== null && value(r) !== undefined).sort((x, y) => value(y) - value(x));
    return ordered.slice(0, 300).map((r) => ({
      orgnr: r.orgnr,
      namn: r.namn,
      typ: kinds.get(r.typ) ?? r.typ,
      ar: r.ar,
      ort: places.get(r.kommun) ?? '',
      bokslut: r.bokslut,
      omsattning_tkr: r.omsattning_tkr ?? null,
      resultat_tkr: r.resultat_tkr ?? null,
      anstallda: r.anstallda ?? null,
      beskrivning: r.beskrivning,
    }));
  },
});

dash.calc('urval_ai_ekonomi', {
  title: 'AI 相关公司的财务汇总',
  description: '选了 AI 主题时，符合筛选的 AI 相关公司里有数字年报的家数，以及它们最新一年的合计营收（百万克朗）、营收中位数（千克朗，只算有营收的）、净利润为正的比例和员工合计。',
  inputs: ['ai_bolag', 'sni'],
  fn: (aiBolag, sni) => {
    const p = dash.params();
    const rows = p.tema ? svSampleMatches([], aiBolag, sni, p) : [];
    const filed = rows.filter((r) => r.bokslut);
    const sales = filed.map((r) => r.omsattning_tkr).filter((v) => v > 0);
    return [
      {
        med_arsredovisning: filed.length,
        omsattning_msek: svRound(d3.sum(filed, (r) => r.omsattning_tkr || 0) / 1000, 1),
        median_oms_tkr: sales.length > 0 ? Math.round(d3.median(sales)) : null,
        vinst_pct: svShare(filed.filter((r) => r.vinst === true).length, filed.length),
        anstallda: d3.sum(filed, (r) => r.anstallda || 0),
      },
    ];
  },
});

dash.calc('urval_exempel_antal', {
  title: '符合筛选的公司数',
  description: '固定样本（没选主题时）或 AI 相关公司清单（选了主题时）里符合当前筛选的公司总数。',
  inputs: ['exempel', 'ai_bolag', 'sni'],
  fn: (exempel, aiBolag, sni) => svSampleMatches(exempel, aiBolag, sni, dash.params()).length,
});

dash.calc('urval_tema', {
  title: '三类 AI 相关公司的数量',
  description: '按登记的名称和经营范围识别出的三类 AI 相关公司，在当前地区、行业、注册时间和法律形式下各有多少，以及占同样条件下全部在营法人的比例。',
  inputs: ['kub'],
  fn: (kub) => {
    const p = dash.params();
    const kinds = kub.dim.ai;
    const counts = svSumBy(kub, svMasks(kub, p, 'tema'), 'a', kinds.length);
    const total = d3.sum(counts);
    return kinds
      .map((kind, i) => ({ kod: kind.kod, namn: kind.namn, antal: counts[i], andel_pct: svShare(counts[i], total, 2), vald: (p.tema || '') === kind.kod }))
      .filter((r) => r.kod !== '');
  },
});

dash.calc('urval_tema_antal', {
  title: 'AI 相关公司合计',
  description: '三类 AI 相关公司在当前地区、行业、注册时间和法律形式下的合计。',
  inputs: ['kub'],
  fn: (kub) => {
    const counts = svSumBy(kub, svMasks(kub, dash.params(), 'tema'), 'a', kub.dim.ai.length);
    return d3.sum(counts.filter((_, i) => kub.dim.ai[i].kod !== ''));
  },
});

dash.calc('flode', {
  title: '每年新注册和注销',
  description: '在 Bolagsverket 登记的法人每年的新注册数和按原因分的注销数，只按法律形式筛选。',
  inputs: ['ar'],
  fn: (ar) => {
    const form = dash.params().form || '';
    const rows = ar.filter((r) => form === '' || r.form === form);
    return Array.from(
      d3.rollup(
        rows,
        (g) => ({
          nya: d3.sum(g, (r) => r.nya),
          konkurs: d3.sum(g, (r) => r.konkurs),
          likvidation: d3.sum(g, (r) => r.likvidation),
          fusion: d3.sum(g, (r) => r.fusion),
          ovrigt: d3.sum(g, (r) => r.ovrigt),
        }),
        (r) => r.ar,
      ),
      ([year, v]) => ({ ar: year, ...v }),
    ).sort((a, b) => a.ar - b.ar);
  },
});

// ---------------------------------------------------------------- drawing helpers

const svMake = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

/* 'ok' when every source is loaded, otherwise the worst status. */
function svStatus(...ids) {
  const all = ids.map((id) => dash.data(id).status);
  return all.find((s) => s === 'error' || s === 'missing') ?? all.find((s) => s !== 'ok') ?? 'ok';
}

/* Shared handling of loading and failure. Returns true when the drawing may go on. */
function svReady(el, status, placeholder) {
  if (status === 'ok') {
    el.classList.remove('dash-skeleton');
    return true;
  }
  if (status !== 'loading') el.classList.remove('dash-skeleton');
  if (status === 'error' || status === 'missing') el.replaceChildren(svMake('span', 'sv-fail', '这部分数据没有加载出来'));
  else if (placeholder === null) el.replaceChildren();
  else el.textContent = placeholder;
  return false;
}

const svRow = (id) => {
  const d = dash.data(id);
  return d.status === 'ok' && Array.isArray(d.data) ? d.data[0] ?? null : null;
};

/* A text drawing fed by one field of a one-row calculation. */
function svText(name, id, field, format) {
  dash.draw(name, (el) => {
    if (!svReady(el, svStatus(id), '—')) return;
    const row = svRow(id);
    const value = row ? row[field] : null;
    el.textContent = value === null || value === undefined ? '—' : format(value);
  });
}

function svTip(host) {
  const tip = svMake('div', 'sv-tip');
  tip.hidden = true;
  host.append(tip);
  return {
    show(event, title, lines) {
      tip.replaceChildren(svMake('strong', '', title), ...lines.map((line) => svMake('span', '', line)));
      tip.hidden = false;
      const box = host.getBoundingClientRect();
      const x = event.clientX - box.left;
      const y = event.clientY - box.top;
      const w = tip.offsetWidth;
      const h = tip.offsetHeight;
      tip.style.left = Math.max(0, Math.min(box.width - w, x + 14 + w > box.width ? x - w - 14 : x + 14)) + 'px';
      tip.style.top = Math.max(0, y + 14 + h > box.height ? y - h - 10 : y + 14) + 'px';
    },
    hide() {
      tip.hidden = true;
    },
  };
}

const svSetFilter = (patch) => {
  window.svPage = 0;
  dash.setParams(patch);
};

/* Widest label among `labels`, measured in the chart's own text style. */
function svTextWidth(svg, labels) {
  const probe = svg.append('text').attr('opacity', 0);
  let width = 0;
  for (const label of labels) {
    probe.text(label);
    width = Math.max(width, probe.node().getComputedTextLength());
  }
  probe.remove();
  return Math.ceil(width);
}

const svTicks = (max) => d3.ticks(0, max, 4);
const svShort = (v) => (Math.abs(v) >= 1000 ? d3.format('~s')(v) : String(v));

// ---------------------------------------------------------------- headline and KPIs

svText('datum', 'stand', 'bolagsverket', String);
svText('datum-bv', 'stand', 'bolagsverket', String);
svText('datum-scb', 'stand', 'scb', String);
svText('riket', 'stand', 'aktiva', svInt);
svText('vald', 'urval', 'antal', svInt);
svText('vald-andel', 'urval', 'andel_pct', (v) => svOne(v) + '%');
svText('kpi-antal', 'urval', 'antal', svInt);
svText('kpi-andel', 'urval', 'andel_pct', (v) => svOne(v) + '%');
svText('kpi-per1000', 'urval', 'per_1000', svOne);
svText('kpi-folk', 'urval', 'folkmangd', svInt);
svText('kpi-unga', 'urval', 'unga_pct', (v) => svOne(v) + '%');
svText('kpi-unga-antal', 'urval', 'unga', svInt);
svText('kpi-topp', 'urval', 'storst', String);
svText('kpi-topp-andel', 'urval', 'storst_pct', (v) => svOne(v) + '%');
svText('utan-ort', 'urval', 'utan_ort', svInt);
svText('ek-antal', 'urval_ai_ekonomi', 'med_arsredovisning', svInt);
svText('ek-oms', 'urval_ai_ekonomi', 'omsattning_msek', svOne);
svText('ek-median', 'urval_ai_ekonomi', 'median_oms_tkr', svInt);
svText('ek-vinst', 'urval_ai_ekonomi', 'vinst_pct', (v) => svOne(v) + '%');
svText('ek-anst', 'urval_ai_ekonomi', 'anstallda', svInt);

for (const [name, id] of [['ex-antal', 'urval_exempel_antal'], ['ex-antal-ai', 'urval_exempel_antal'], ['ai-antal', 'urval_tema_antal']]) {
  dash.draw(name, (el) => {
    if (!svReady(el, svStatus(id), '—')) return;
    el.textContent = svInt(dash.data(id).data ?? 0);
  });
}

for (const [name, period] of [['ar-90', '1990–1999'], ['ar-pre', '<1990']]) {
  dash.draw(name, (el) => {
    if (!svReady(el, svStatus('urval_ar'), '—')) return;
    const row = dash.data('urval_ar').data.find((r) => r.period === period);
    el.textContent = row ? svInt(row.antal) : '—';
  });
}

// ---------------------------------------------------------------- filter controls

dash.draw('region-val', (sel) => {
  const g = dash.data('kommuner');
  const rows = g.status === 'ok' ? g.data : [];
  const groups = d3.groups(rows, (r) => r.lan_kod).sort((a, b) => d3.ascending(a[0], b[0]));
  sel.replaceChildren(
    new Option('全国', ''),
    ...groups.map(([lan, list]) => {
      const group = document.createElement('optgroup');
      group.label = list[0].lan;
      group.append(new Option('整个 ' + list[0].lan, lan), ...list.slice().sort((a, b) => a.namn.localeCompare(b.namn, 'sv')).map((r) => new Option(r.namn, r.kod)));
      return group;
    }),
  );
  sel.value = dash.params().region || '';
  sel.onchange = () => svSetFilter({ region: sel.value });
});

dash.draw('form-val', (sel) => {
  const g = dash.data('kub');
  const forms = g.status === 'ok' && g.data ? g.data.dim.form : [];
  sel.replaceChildren(new Option('全部形式', ''), ...forms.map((f) => new Option(f.namn, f.kod)));
  sel.value = dash.params().form || '';
  sel.onchange = () => svSetFilter({ form: sel.value });
});

const svPeriodLabels = { ge2025: '2025 年以来', ge2023: '2023 年以来', ge2020: '2020 年以来', ge2015: '2015 年以来', ge2000: '2000 年以来', lt2000: '2000 年以前' };

dash.draw('chips', (el) => {
  const p = dash.params();
  const chips = [];
  const kommuner = dash.data('kommuner');
  const sni = dash.data('sni');
  const kub = dash.data('kub');
  if (p.tema) {
    const kinds = kub.status === 'ok' && kub.data ? kub.data.dim.ai : [];
    chips.push(['tema', '主题：' + (p.tema === 'ai' ? 'AI 相关' : kinds.find((kind) => kind.kod === p.tema)?.namn ?? p.tema)]);
  }
  if (p.region) {
    const rows = kommuner.status === 'ok' ? kommuner.data : [];
    const hit = rows.find((r) => (p.region.length === 2 ? r.lan_kod === p.region : r.kod === p.region));
    chips.push(['region', '地区：' + (hit ? (p.region.length === 2 ? hit.lan : hit.namn) : p.region)]);
  }
  if (p.sni) {
    const names = sni.status === 'ok' ? svLabels(sni.data) : new Map();
    chips.push(['sni', '行业：' + (p.sni.length === 1 ? '' : p.sni + ' ') + (names.get(p.sni) ?? '')]);
  }
  if (p.period) chips.push(['period', '注册时间：' + (svPeriodLabels[p.period] ?? p.period)]);
  if (p.form) {
    const forms = kub.status === 'ok' && kub.data ? kub.data.dim.form : [];
    chips.push(['form', '法律形式：' + (forms.find((f) => f.kod === p.form)?.namn ?? p.form)]);
  }
  el.replaceChildren(
    ...chips.map(([key, label]) => {
      const chip = svMake('button', 'sv-chip', label + '  ×');
      chip.type = 'button';
      chip.title = '取消这个条件';
      chip.onclick = () => svSetFilter({ [key]: '' });
      return chip;
    }),
  );
});

for (const sel of document.querySelectorAll('#val-period')) sel.addEventListener('change', () => svSetFilter({ period: sel.value }));
for (const sel of document.querySelectorAll('#val-tema')) sel.addEventListener('change', () => svSetFilter({ tema: sel.value }));
for (const sel of document.querySelectorAll('#val-sort')) sel.addEventListener('change', () => svSetFilter({ sort: sel.value }));
for (const sel of document.querySelectorAll('#val-matt')) sel.addEventListener('change', () => dash.setParams({ matt: sel.value }));
for (const btn of document.querySelectorAll('#rensa')) btn.addEventListener('click', () => svSetFilter({ tema: '', region: '', sni: '', period: '', form: '' }));
for (const btn of document.querySelectorAll('#nasta')) {
  btn.addEventListener('click', () => {
    window.svPage = (window.svPage || 0) + 1;
    dash.draw('exempel');
    dash.draw('ai-lista');
  });
}
document.querySelectorAll('.sv-swatch[data-serie]').forEach((node) => {
  node.style.background = dash.colors[Number(node.dataset.serie)];
});

const svNarrowed = (p) => Boolean(p.tema || p.sni || p.period || p.form);
const svMetric = (p) => (p.matt === 'lq' && !svNarrowed(p) ? 'antal' : p.matt || 'antal');

dash.onData(() => {
  const p = dash.params();
  const filtered = Boolean(p.tema || p.region || p.sni || p.period || p.form);
  document.querySelectorAll('#lage-urval').forEach((node) => { node.hidden = !filtered; });
  document.querySelectorAll('#lage-alla').forEach((node) => { node.hidden = filtered; });
  document.querySelectorAll('#rensa').forEach((node) => { node.disabled = !filtered; });
  document.querySelectorAll('.sv-chips').forEach((node) => { node.hidden = !filtered; });
  document.querySelectorAll('.sv-only-narrowed').forEach((node) => { node.hidden = !svNarrowed(p); });
  document.querySelectorAll('#val-period').forEach((node) => { if (document.activeElement !== node) node.value = p.period || ''; });
  document.querySelectorAll('#val-tema').forEach((node) => { if (document.activeElement !== node) node.value = p.tema || ''; });
  document.querySelectorAll('#val-sort').forEach((node) => { if (document.activeElement !== node) node.value = p.sort || 'ny'; });
  document.querySelectorAll('.sv-only-tema').forEach((node) => { node.hidden = !p.tema; });
  document.querySelectorAll('.sv-not-tema').forEach((node) => { node.hidden = Boolean(p.tema); });
  document.querySelectorAll('#val-matt').forEach((node) => {
    node.querySelectorAll('option[value="lq"]').forEach((option) => { option.disabled = !svNarrowed(p); });
    if (document.activeElement !== node) node.value = svMetric(p);
  });
  const sample = dash.data('urval_exempel_antal');
  document.querySelectorAll('#exempel-tomt').forEach((node) => { node.hidden = !(sample.status === 'ok' && sample.data === 0); });
  document.querySelectorAll('#nasta').forEach((node) => { node.disabled = !(sample.status === 'ok' && sample.data > 10); });
});

// ---------------------------------------------------------------- map

const svMetricInfo = {
  antal: { field: 'antal', label: '公司数量', format: d3.format(',.0f') },
  per1000: { field: 'per_1000', label: '每千居民公司数', format: svOne },
  lq: { field: 'lq', label: '集中度', format: svTwo },
};

function svFeatures(karta) {
  if (window.svGeo && window.svGeo.source === karta) return window.svGeo.features;
  const features = Object.entries(karta.kommuner).map(([kod, rings]) => ({
    type: 'Feature',
    id: kod,
    geometry: { type: 'Polygon', coordinates: rings.map((flat) => d3.range(flat.length / 2).map((i) => [flat[2 * i], flat[2 * i + 1]])) },
  }));
  window.svGeo = { source: karta, features, paths: new Map(), width: 0 };
  return features;
}

dash.draw('karta', (el) => {
  if (!svReady(el, svStatus('karta', 'urval_kommun'), null)) return;
  const karta = dash.data('karta').data;
  const rows = dash.data('urval_kommun').data;
  const p = dash.params();
  const metric = svMetricInfo[svMetric(p)];
  const features = svFeatures(karta);
  const collection = { type: 'FeatureCollection', features };
  const width = Math.max(220, el.clientWidth);
  const cache = window.svGeo;
  if (cache.width !== width) {
    const projection = d3.geoIdentity().reflectY(true).fitWidth(width, collection);
    let height = d3.geoPath(projection).bounds(collection)[1][1];
    if (height > 640) {
      projection.fitSize([width, 640], collection);
      height = 640;
    }
    const path = d3.geoPath(projection);
    cache.paths = new Map(features.map((f) => [f.id, path(f)]));
    cache.width = width;
    cache.height = Math.ceil(height);
  }
  const byCode = new Map(rows.map((r) => [r.kod, r]));
  const value = (kod) => byCode.get(kod)?.[metric.field] ?? null;
  const positive = rows.map((r) => r[metric.field]).filter((v) => v > 0).sort(d3.ascending);
  // five quantile classes, fewer when the values are too alike to fill five
  const lowest = positive[0];
  const highest = positive[positive.length - 1];
  const cuts = Array.from(new Set(d3.scaleQuantile().domain(positive).range(d3.range(5)).quantiles())).filter((t) => t > lowest);
  const steps = cuts.length === 0 ? [1] : d3.quantize(d3.interpolateNumber(0.18, 1), cuts.length + 1);
  const scale = d3.scaleThreshold().domain(cuts).range(steps);

  el.replaceChildren();
  const tip = svTip(el);
  const svg = d3
    .select(el)
    .insert('svg', ':first-child')
    .attr('viewBox', `0 0 ${width} ${cache.height}`)
    .attr('role', 'img')
    .attr('aria-label', '瑞典 290 个市镇的地图，按' + metric.label + '着色');
  svg
    .selectAll('path')
    .data(features)
    .join('path')
    .attr('d', (f) => cache.paths.get(f.id))
    .attr('class', (f) => 'sv-area' + (value(f.id) > 0 ? '' : ' is-empty') + (byCode.get(f.id)?.vald ? ((p.region || '').length === 2 ? ' is-in' : ' is-on') : ''))
    .style('fill', (f) => (value(f.id) > 0 ? dash.colors[0] : null))
    .style('fill-opacity', (f) => (value(f.id) > 0 ? scale(value(f.id)) : null))
    .on('pointermove', (event, f) => {
      const r = byCode.get(f.id);
      if (!r) return;
      tip.show(event, r.namn, [
        r.lan,
        '公司数量 ' + svInt(r.antal),
        '每千居民 ' + (r.per_1000 === null ? '—' : svOne(r.per_1000)),
        ...(svNarrowed(p) ? ['占该市镇全部法人 ' + (r.andel_pct === null ? '—' : svOne(r.andel_pct) + '%'), '集中度 ' + (r.lq === null ? '—' : svTwo(r.lq))] : []),
      ]);
    })
    .on('pointerleave', () => tip.hide())
    .on('click', (event, f) => svSetFilter({ region: (p.region || '') === f.id ? '' : f.id }));
  svg.selectAll('path.is-in, path.is-on').raise();

  const legend = svMake('div', 'sv-legend');
  legend.append(svMake('span', '', metric.label + '：'));
  if (positive.length === 0) {
    legend.append(svMake('span', '', '没有符合条件的公司'));
  } else {
    const whole = metric.field === 'antal';
    const bounds = [lowest, ...cuts, highest];
    steps.forEach((opacity, i) => {
      const from = whole ? Math.ceil(bounds[i]) : bounds[i];
      const to = i === steps.length - 1 ? highest : whole ? Math.ceil(bounds[i + 1]) - 1 : bounds[i + 1];
      if (from > to) return;
      const key = svMake('span', 'sv-key');
      const swatch = svMake('i', 'sv-swatch');
      swatch.style.background = dash.colors[0];
      swatch.style.opacity = opacity;
      key.append(swatch, svMake('span', '', from === to ? metric.format(from) : metric.format(from) + '–' + metric.format(to)));
      legend.append(key);
    });
  }
  el.append(legend);
});

// ---------------------------------------------------------------- bar lists

function svBarList(el, rows, { onPick, anyChosen, label, share = svOne }) {
  const max = d3.max(rows, (r) => r.antal) || 1;
  const tip = svTip(el);
  for (const r of rows) {
    const row = svMake('button', 'sv-row' + (r.vald ? ' is-on' : anyChosen ? ' is-dim' : ''));
    row.type = 'button';
    const fill = svMake('span', 'sv-row-fill');
    fill.style.width = (100 * r.antal) / max + '%';
    fill.style.background = dash.colors[0];
    const track = svMake('span', 'sv-row-track');
    track.append(fill);
    row.append(svMake('span', 'sv-row-name', label(r)), svMake('span', 'sv-row-val', svInt(r.antal)), track);
    row.onclick = () => onPick(r);
    row.onpointermove = (event) => tip.show(event, label(r), [svInt(r.antal) + ' 个', '占 ' + (r.andel_pct === null ? '—' : share(r.andel_pct) + '%')]);
    row.onpointerleave = () => tip.hide();
    el.append(row);
  }
}

const svIndustryLabel = (r) => (r.kod.length === 1 ? r.namn : r.kod + ' ' + r.namn);

dash.draw('bransch', (el) => {
  if (!svReady(el, svStatus('urval_bransch'), null)) return;
  const rows = dash.data('urval_bransch').data.filter((r) => r.antal > 0);
  const chosen = dash.params().sni || '';
  el.replaceChildren();
  if (rows.length === 0) {
    el.append(svMake('p', 'sv-note', '没有符合条件的公司。'));
    return;
  }
  svBarList(el, rows, {
    anyChosen: chosen.length === 5,
    label: svIndustryLabel,
    onPick: (r) => svSetFilter({ sni: r.kod === chosen ? chosen.slice(0, 2) : r.kod }),
  });
});

dash.draw('bransch-stig', (el) => {
  const chosen = dash.params().sni || '';
  const sni = dash.data('sni');
  const names = sni.status === 'ok' ? svLabels(sni.data) : new Map();
  const section = sni.status === 'ok' && chosen.length >= 2 ? sni.data.find((r) => r.kod.startsWith(chosen.slice(0, 2)))?.avdelning ?? '' : chosen.length === 1 ? chosen : '';
  const steps = [['', '全部行业']];
  if (section) steps.push([section, names.get(section) ?? section]);
  if (chosen.length >= 2) steps.push([chosen.slice(0, 2), chosen.slice(0, 2) + ' ' + (names.get(chosen.slice(0, 2)) ?? '')]);
  if (chosen.length === 5) steps.push([chosen, chosen + ' ' + (names.get(chosen) ?? '')]);
  el.replaceChildren(
    ...steps.flatMap(([kod, label], i) => {
      const crumb = svMake('button', 'sv-crumb', label);
      crumb.type = 'button';
      crumb.disabled = i === steps.length - 1;
      crumb.onclick = () => svSetFilter({ sni: kod });
      return i === 0 ? [crumb] : [svMake('span', 'sv-muted', '›'), crumb];
    }),
  );
});

dash.draw('form', (el) => {
  if (!svReady(el, svStatus('urval_form'), null)) return;
  const rows = dash.data('urval_form').data.filter((r) => r.antal > 0);
  const chosen = dash.params().form || '';
  el.replaceChildren();
  if (rows.length === 0) {
    el.append(svMake('p', 'sv-note', '没有符合条件的公司。'));
    return;
  }
  svBarList(el, rows, { anyChosen: chosen !== '', label: (r) => r.namn, onPick: (r) => svSetFilter({ form: r.kod === chosen ? '' : r.kod }) });
});

dash.draw('tema', (el) => {
  if (!svReady(el, svStatus('urval_tema'), null)) return;
  const rows = dash.data('urval_tema').data;
  const chosen = dash.params().tema || '';
  el.replaceChildren();
  svBarList(el, rows, {
    anyChosen: chosen !== '' && chosen !== 'ai',
    label: (r) => r.namn,
    share: svTwo,
    onPick: (r) => svSetFilter({ tema: r.kod === chosen ? '' : r.kod }),
  });
});

// ---------------------------------------------------------------- registration years

dash.draw('ar', (el) => {
  if (!svReady(el, svStatus('urval_ar'), null)) return;
  const rows = dash.data('urval_ar').data.filter((r) => svPeriodYear(r.period) >= 2000);
  const filtered = Boolean(dash.params().period);
  const width = Math.max(240, el.clientWidth);
  const height = 220;
  el.replaceChildren();
  const tip = svTip(el);
  const svg = d3.select(el).insert('svg', ':first-child').attr('viewBox', `0 0 ${width} ${height}`).attr('role', 'img').attr('aria-label', '今天在营的法人按注册年份的柱状图，2000 到 2026 年');
  const max = d3.max(rows, (r) => r.antal) || 1;
  const ticks = svTicks(max);
  const left = svTextWidth(svg, ticks.map(svShort)) + 10;
  const x = d3.scaleBand().domain(rows.map((r) => r.period)).range([left, width - 4]).paddingInner(0.22);
  const y = d3.scaleLinear().domain([0, Math.max(max, ticks[ticks.length - 1])]).range([height - 22, 8]);
  svg.append('g').selectAll('line').data(ticks).join('line').attr('x1', left).attr('x2', width - 4).attr('y1', y).attr('y2', y).style('stroke', (t) => (t === 0 ? 'var(--cds-chart-axis)' : 'var(--cds-chart-grid)'));
  svg.append('g').selectAll('text').data(ticks).join('text').attr('x', left - 6).attr('y', y).attr('dy', '0.32em').attr('text-anchor', 'end').text(svShort);
  svg
    .append('g')
    .selectAll('rect')
    .data(rows)
    .join('rect')
    .attr('x', (r) => x(r.period))
    .attr('width', x.bandwidth())
    .attr('y', (r) => y(r.antal))
    .attr('height', (r) => y(0) - y(r.antal))
    .attr('rx', Math.min(3, x.bandwidth() / 2))
    .style('fill', (r) => (filtered && !r.vald ? 'var(--cds-chart-muted)' : dash.colors[0]));
  const step = width < 380 ? 10 : 5;
  svg
    .append('g')
    .selectAll('text')
    .data(rows.filter((r) => Number(r.period) % step === 0))
    .join('text')
    .attr('x', (r) => x(r.period) + x.bandwidth() / 2)
    .attr('y', height - 6)
    .attr('text-anchor', 'middle')
    .text((r) => r.period);
  // one hit area per year, taller than the bar
  svg
    .append('g')
    .selectAll('rect')
    .data(rows)
    .join('rect')
    .attr('x', (r) => x(r.period) - (x.step() - x.bandwidth()) / 2)
    .attr('width', x.step())
    .attr('y', 0)
    .attr('height', height - 22)
    .style('fill', 'transparent')
    .on('pointermove', (event, r) => tip.show(event, r.period + ' 年注册', [svInt(r.antal) + ' 个至今在营']))
    .on('pointerleave', () => tip.hide());
});

// ---------------------------------------------------------------- tables

dash.draw('topp', (body) => {
  const status = svStatus('urval_kommun');
  if (status !== 'ok') {
    body.replaceChildren();
    return;
  }
  const p = dash.params();
  const metric = svMetricInfo[svMetric(p)];
  const rows = dash.data('urval_kommun').data.filter((r) => r[metric.field] !== null && r.antal > 0).sort((a, b) => d3.descending(a[metric.field], b[metric.field]) || d3.descending(a.antal, b.antal)).slice(0, 15);
  body.replaceChildren(
    ...rows.map((r) => {
      const tr = document.createElement('tr');
      tr.dataset.key = encodeURIComponent(r.kod);
      tr.append(
        svMake('td', '', r.namn),
        svMake('td', 'sv-muted', r.lan),
        svMake('td', 'sv-num', svInt(r.antal)),
        svMake('td', 'sv-num', r.per_1000 === null ? '—' : svOne(r.per_1000)),
      );
      if (svNarrowed(p)) {
        tr.append(svMake('td', 'sv-num', r.andel_pct === null ? '—' : svOne(r.andel_pct) + '%'), svMake('td', 'sv-num', r.lq === null ? '—' : svTwo(r.lq)));
      }
      return tr;
    }),
  );
});

dash.draw('exempel', (body) => {
  const status = svStatus('urval_exempel');
  if (status !== 'ok') {
    body.replaceChildren();
    return;
  }
  const all = dash.data('urval_exempel').data;
  const size = 10;
  const pages = Math.max(1, Math.ceil(all.length / size));
  const page = (window.svPage || 0) % pages;
  body.replaceChildren(
    ...all.slice(page * size, page * size + size).map((r) => {
      const tr = document.createElement('tr');
      tr.dataset.key = encodeURIComponent(r.orgnr);
      tr.append(svMake('td', 'sv-name', r.namn), svMake('td', 'sv-ind', r.bransch), svMake('td', '', r.ort), svMake('td', 'sv-num', String(r.ar)), svMake('td', 'sv-desc', r.beskrivning));
      return tr;
    }),
  );
});

dash.draw('ai-lista', (body) => {
  if (svStatus('urval_ai_lista') !== 'ok') {
    body.replaceChildren();
    return;
  }
  const all = dash.data('urval_ai_lista').data;
  const size = 10;
  const pages = Math.max(1, Math.ceil(all.length / size));
  const page = (window.svPage || 0) % pages;
  const amount = (v) => svMake('td', 'sv-num' + (v < 0 ? ' sv-neg' : ''), v === null ? '—' : svInt(v));
  body.replaceChildren(
    ...all.slice(page * size, page * size + size).map((r) => {
      const tr = document.createElement('tr');
      tr.dataset.key = encodeURIComponent(r.orgnr);
      tr.append(
        svMake('td', 'sv-name', r.namn),
        svMake('td', 'sv-kind', r.typ),
        svMake('td', 'sv-num', String(r.ar)),
        svMake('td', '', r.ort),
        svMake('td', 'sv-num', r.bokslut || '—'),
        amount(r.omsattning_tkr),
        amount(r.resultat_tkr),
        svMake('td', 'sv-num', r.anstallda === null ? '—' : svInt(r.anstallda)),
        svMake('td', 'sv-desc', r.beskrivning),
      );
      return tr;
    }),
  );
});

// ---------------------------------------------------------------- yearly flow

const svFlowSeries = [
  ['konkurs', '破产后注销'],
  ['likvidation', '清算后注销'],
  ['fusion', '合并后注销'],
  ['ovrigt', '其他原因注销'],
];

dash.draw('flode', (el) => {
  if (!svReady(el, svStatus('flode'), null)) return;
  const rows = dash.data('flode').data;
  el.replaceChildren();
  if (rows.length === 0 || d3.sum(rows, (r) => r.nya) === 0) {
    el.append(svMake('p', 'sv-note', '这种法律形式不在 Bolagsverket 登记，所以这里没有数据。'));
    return;
  }
  const width = Math.max(260, el.clientWidth);
  const height = 300;
  const tip = svTip(el);
  const svg = d3.select(el).insert('svg', ':first-child').attr('viewBox', `0 0 ${width} ${height}`).attr('role', 'img').attr('aria-label', '1990 到 2026 年每年新注册（向上）和注销（向下，按原因堆叠）的法人数量');
  const gone = (r) => d3.sum(svFlowSeries, ([key]) => r[key]);
  const up = d3.max(rows, (r) => r.nya) || 1;
  const down = d3.max(rows, gone) || 1;
  const ticks = d3.ticks(-down, up, 6);
  const left = svTextWidth(svg, ticks.map((t) => svShort(Math.abs(t)))) + 10;
  const x = d3.scaleBand().domain(rows.map((r) => r.ar)).range([left, width - 4]).paddingInner(0.24);
  const y = d3.scaleLinear().domain([Math.min(-down, ticks[0]), Math.max(up, ticks[ticks.length - 1])]).range([height - 22, 8]);
  svg.append('g').selectAll('line').data(ticks).join('line').attr('x1', left).attr('x2', width - 4).attr('y1', y).attr('y2', y).style('stroke', (t) => (t === 0 ? 'var(--cds-chart-axis)' : 'var(--cds-chart-grid)'));
  svg.append('g').selectAll('text').data(ticks).join('text').attr('x', left - 6).attr('y', y).attr('dy', '0.32em').attr('text-anchor', 'end').text((t) => svShort(Math.abs(t)));
  const gap = 1;
  svg
    .append('g')
    .selectAll('rect')
    .data(rows)
    .join('rect')
    .attr('x', (r) => x(r.ar))
    .attr('width', x.bandwidth())
    .attr('y', (r) => y(r.nya))
    .attr('height', (r) => Math.max(0, y(0) - y(r.nya) - gap))
    .style('fill', dash.colors[0]);
  svFlowSeries.forEach(([key], i) => {
    svg
      .append('g')
      .selectAll('rect')
      .data(rows)
      .join('rect')
      .attr('x', (r) => x(r.ar))
      .attr('width', x.bandwidth())
      .attr('y', (r) => y(-d3.sum(svFlowSeries.slice(0, i), ([k]) => r[k])) + gap)
      .attr('height', (r) => Math.max(0, y(0) - y(r[key]) - gap))
      .style('fill', dash.colors[i + 1]);
  });
  const step = width < 420 ? 10 : 5;
  svg
    .append('g')
    .selectAll('text')
    .data(rows.filter((r) => r.ar % step === 0))
    .join('text')
    .attr('x', (r) => x(r.ar) + x.bandwidth() / 2)
    .attr('y', height - 6)
    .attr('text-anchor', 'middle')
    .text((r) => r.ar);
  svg
    .append('g')
    .selectAll('rect')
    .data(rows)
    .join('rect')
    .attr('x', (r) => x(r.ar) - (x.step() - x.bandwidth()) / 2)
    .attr('width', x.step())
    .attr('y', 0)
    .attr('height', height - 22)
    .style('fill', 'transparent')
    .on('pointermove', (event, r) => tip.show(event, r.ar + ' 年', ['新注册 ' + svInt(r.nya), ...svFlowSeries.map(([key, label]) => label + ' ' + svInt(r[key])), '净增 ' + svInt(r.nya - gone(r))]))
    .on('pointerleave', () => tip.hide());
});
