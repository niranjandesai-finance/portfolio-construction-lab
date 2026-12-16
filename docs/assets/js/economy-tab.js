/* ---------------------------------------------------------------------
 * economy-tab.js — Module 10: Economy.
 * India vs. 13 other economies: GDP growth, CPI inflation, unemployment
 * and central-bank policy rates, each with up to 20 years of history, a
 * multi-country comparison and a cross-country heatmap. Reads
 * docs/data/economy-data.js (window.ECONOMY_DATA), produced server-side
 * by pipeline/economy.py on a schedule — no client-side fetch.
 * ------------------------------------------------------------------- */

const ECO_INDICATORS = [
  ['gdp_growth', 'GDP growth'],
  ['cpi_inflation', 'CPI inflation'],
  ['unemployment', 'Unemployment'],
  ['policy_rate', 'Policy rate'],
];

const Economy = {
  activeIndicator: 'gdp_growth',
  compareCountries: ['IN', 'US'],

  get D() { return window.ECONOMY_DATA; },
  block(name) { return (this.D && this.D[name]) || { status: 'error' }; },
  countries() { return (this.D && this.D.countries) || {}; },

  statusChip(status) { return Markets.statusChip(status); },
  fmtWhen(raw) { return Markets.fmtWhen(raw); },

  latestFor(indicatorKey, cc) {
    const b = this.block(indicatorKey);
    const c = (b.by_country || {})[cc];
    return c ? c.latest : null;
  },

  renderUpdated() {
    const bs = (this.D && this.D.meta && this.D.meta.block_status) || {};
    const entries = Object.entries(bs);
    const okCount = entries.filter(([, v]) => v === 'ok').length;
    const gen = this.D && this.D.meta && this.D.meta.generated_utc;
    $('eco-updated').innerHTML = this.D
      ? `<span>Refreshed: <strong style="color:var(--text-primary)">${esc(this.fmtWhen(gen))}</strong></span>
         <span class="status-chip ${okCount === entries.length ? 'good' : okCount > 0 ? 'warning' : 'critical'}">${okCount}/${entries.length || 4} blocks live</span>
         <span style="color:var(--text-muted)">"Refreshed" is when this pipeline last ran — "observation" (shown per figure) is the period the data itself describes.</span>`
      : '<p class="section-intro">Economy data was not produced in the latest pipeline run.</p>';
  },

  renderTiles() {
    const parts = ECO_INDICATORS.map(([key, label]) => {
      const latest = this.latestFor(key, 'IN');
      const b = this.block(key);
      if (!latest) return Markets.tile(label, '—', this.statusChip(b.status));
      const sub = `observation ${esc(latest.period)} ${this.statusChip(b.status)}`;
      const val = latest.value != null ? latest.value.toFixed(2) + '%' : '—';
      return Markets.tile(label, val, sub);
    });
    $('eco-tiles').innerHTML = parts.join('');
  },

  renderIndicatorSeg(containerId, onPick) {
    $(containerId).innerHTML = ECO_INDICATORS.map(([key, label]) =>
      `<button type="button" data-key="${key}" aria-pressed="${key === this.activeIndicator}">${label}</button>`).join('');
    $(containerId).querySelectorAll('button').forEach((btn) => btn.addEventListener('click', () => {
      this.activeIndicator = btn.dataset.key;
      onPick();
    }));
  },

  renderHistory() {
    const key = this.activeIndicator;
    const b = this.block(key);
    const india = (b.by_country || {})['IN'];
    const label = ECO_INDICATORS.find(([k]) => k === key)[1];
    if (!india || !india.history || !india.history.length) {
      $('eco-history-note').innerHTML = `${this.statusChip(b.status)} No history available for India on ${esc(label)} this run.`;
      upsertChart('chart-eco-history', { type: 'line', data: { labels: [], datasets: [] }, options: {} });
      return;
    }
    upsertChart('chart-eco-history', {
      type: 'line',
      data: {
        labels: india.history.map((h) => h.period),
        datasets: [{ label, data: india.history.map((h) => h.value), borderColor: SERIES_COLORS.IN_EQ, backgroundColor: alpha(SERIES_COLORS.IN_EQ, 0.12), fill: true, tension: 0.15 }],
      },
      options: {
        animation: false,
        scales: { y: { ticks: { callback: (v) => v.toFixed(1) + '%' } } },
        plugins: { tooltip: { callbacks: { label: (it) => `${it.raw.toFixed(2)}%` } } },
      },
    });
    const latest = india.history[india.history.length - 1];
    $('eco-history-note').innerHTML = `${this.statusChip(b.status)} India, ${esc(label)} &middot; ${india.history.length} observations &middot; source: ${esc(india.source || b.source || '—')} &middot; latest observation ${esc(latest.period)}.`;
  },

  renderCountryChips() {
    const countries = this.countries();
    const order = Object.keys(countries);
    $('eco-country-chips').innerHTML = order.map((cc) => {
      const c = countries[cc];
      const on = this.compareCountries.includes(cc);
      return `<button class="chip" type="button" data-cc="${cc}" aria-pressed="${on}"><span class="dot" style="--c:${on ? SERIES_COLORS.IN_EQ : INK.muted}"></span>${c.flag || ''} ${esc(c.name)}</button>`;
    }).join('');
    $('eco-country-chips').querySelectorAll('button').forEach((btn) => btn.addEventListener('click', () => {
      const cc = btn.dataset.cc;
      const i = this.compareCountries.indexOf(cc);
      if (i >= 0) {
        this.compareCountries.splice(i, 1);
      } else if (this.compareCountries.length < 4) {
        this.compareCountries.push(cc);
      }
      this.renderCountryChips();
      this.renderCompare();
    }));
  },

  renderCompare() {
    const key = this.activeIndicator;
    const b = this.block(key);
    const countries = this.countries();
    const palette = [SERIES_COLORS.IN_EQ, SERIES_COLORS.IN_GOLD, SERIES_COLORS.GL_EQ, SERIES_COLORS.GL_BOND];
    const datasets = [];
    const allPeriods = new Set();
    this.compareCountries.forEach((cc, i) => {
      const c = (b.by_country || {})[cc];
      if (!c || !c.history) return;
      c.history.forEach((h) => allPeriods.add(h.period));
    });
    const periods = Array.from(allPeriods).sort();
    this.compareCountries.forEach((cc, i) => {
      const c = (b.by_country || {})[cc];
      if (!c || !c.history) return;
      const byPeriod = Object.fromEntries(c.history.map((h) => [h.period, h.value]));
      datasets.push({
        label: (countries[cc] || {}).name || cc,
        data: periods.map((p) => (p in byPeriod ? byPeriod[p] : null)),
        borderColor: palette[i % palette.length], backgroundColor: alpha(palette[i % palette.length], 0.1),
        spanGaps: true, tension: 0.15,
      });
    });
    upsertChart('chart-eco-compare', {
      type: 'line',
      data: { labels: periods, datasets },
      options: {
        animation: false,
        plugins: { legend: { display: true, position: 'bottom' }, tooltip: { callbacks: { label: (it) => `${it.dataset.label}: ${it.raw == null ? '—' : it.raw.toFixed(2) + '%'}` } } },
        scales: { y: { ticks: { callback: (v) => v.toFixed(1) + '%' } } },
      },
    });
  },

  renderHeatmap() {
    const countries = this.countries();
    const order = Object.keys(countries);
    const cols = ECO_INDICATORS;
    const cellVals = {};
    cols.forEach(([key]) => {
      const b = this.block(key);
      cellVals[key] = order.map((cc) => {
        const latest = (b.by_country || {})[cc] && (b.by_country || {})[cc].latest;
        return latest ? latest.value : null;
      });
    });
    const colRange = {};
    cols.forEach(([key]) => {
      const vals = cellVals[key].filter((v) => v != null);
      colRange[key] = vals.length ? [Math.min(...vals), Math.max(...vals)] : [0, 1];
    });
    $('eco-heatmap').innerHTML = `<thead><tr><th>Country</th>${cols.map(([, l]) => `<th>${l}</th>`).join('')}</tr></thead><tbody>` +
      order.map((cc, ri) => {
        const c = countries[cc];
        return `<tr><td class="sym"><b>${c.flag || ''} ${esc(c.name)}</b></td>` +
          cols.map(([key]) => {
            const v = cellVals[key][ri];
            const b = this.block(key);
            const latest = (b.by_country || {})[cc] && (b.by_country || {})[cc].latest;
            if (v == null) return '<td style="color:var(--text-muted)">—</td>';
            const [lo, hi] = colRange[key];
            const t = hi > lo ? 2 * (v - lo) / (hi - lo) - 1 : 0;
            const bg = divergingColor(t);
            const title = latest ? `observation ${latest.period}` : '';
            return `<td title="${esc(title)}" style="background:${bg}">${v.toFixed(2)}%</td>`;
          }).join('') + '</tr>';
      }).join('') + '</tbody>';
  },

  renderSources() {
    const names = { gdp_growth: 'GDP growth', cpi_inflation: 'CPI inflation', unemployment: 'Unemployment', policy_rate: 'Policy rate' };
    $('eco-sources').innerHTML = Object.entries(names).map(([k, label]) => {
      const b = this.block(k);
      return `<li>${this.statusChip(b.status)} <strong style="color:var(--text-primary)">${esc(label)}</strong> — ${esc(b.source || '—')} &middot; refreshed ${esc(this.fmtWhen(b.as_of) || '—')}${(b.failed || []).length ? ` &middot; missing for: ${esc((b.failed || []).join(', '))}` : ''}</li>`;
    }).join('');
  },

  init() {},

  render() {
    if (!this.D) { this.renderUpdated(); return; }
    if (this._done) return;
    this.renderUpdated();
    this.renderTiles();
    this.renderIndicatorSeg('eco-indicator-seg', () => { this.renderHistory(); this.renderCompare(); });
    this.renderHistory();
    this.renderCountryChips();
    this.renderCompare();
    this.renderHeatmap();
    this.renderSources();
    this._done = true;
  },
};
