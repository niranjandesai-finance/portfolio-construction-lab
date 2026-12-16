/* ---------------------------------------------------------------------
 * sectors-tab.js — Module 9: Sectors.
 * NSE sector performance (returns, momentum, relative strength, rotation
 * map) and a fundamentals+technicals deep dive on 3 large caps per sector.
 * Reads docs/data/sectors-data.js (window.SECTORS_DATA), produced
 * server-side by pipeline/sectors.py on a schedule — no client-side fetch.
 * ------------------------------------------------------------------- */

const SECTOR_ORDER = ['banks', 'it', 'pharma', 'fmcg', 'auto', 'metals', 'energy', 'infra'];
const SECTOR_DOT_COLORS = { banks: '#225db4', it: '#007684', pharma: '#7351b0', fmcg: '#b15013', auto: '#00653a', metals: '#844a00', energy: '#ae253a', infra: '#556568' };

const Sectors = {
  activeSector: 'banks',

  get D() { return window.SECTORS_DATA; },
  block(name) { return (this.D && this.D[name]) || { status: 'error' }; },

  statusChip(status) { return Markets.statusChip.call(this, status); },
  fmtWhen(raw) { return Markets.fmtWhen.call(this, raw); },

  fmtPctOrDash(v, decimals) { return v == null ? '—' : fmtSignedPct(v, decimals != null ? decimals : 1); },
  fmtNumOrDash(v, decimals) { return v == null ? '—' : fmtNum(v, decimals != null ? decimals : 2); },
  fmtMoneyOrDash(v) {
    if (v == null) return '—';
    const abs = Math.abs(v);
    const scaled = abs >= 1e12 ? (v / 1e12).toFixed(2) + 'T' : abs >= 1e9 ? (v / 1e9).toFixed(2) + 'B' : (v / 1e6).toFixed(1) + 'M';
    return '₹' + scaled;
  },

  renderUpdated() {
    const bs = (this.D && this.D.meta && this.D.meta.block_status) || {};
    const entries = Object.entries(bs);
    const okCount = entries.filter(([, v]) => v === 'ok').length;
    const gen = this.D && this.D.meta && this.D.meta.generated_utc;
    $('sec-updated').innerHTML = this.D
      ? `<span>Refreshed: <strong style="color:var(--text-primary)">${esc(this.fmtWhen(gen))}</strong></span>
         <span class="status-chip ${okCount === entries.length ? 'good' : okCount > 0 ? 'warning' : 'critical'}">${okCount}/${entries.length || 2} blocks live</span>
         <span style="color:var(--text-muted)">Observation dates are shown separately, per table.</span>`
      : '<p class="section-intro">Sector data was not produced in the latest pipeline run.</p>';
  },

  renderPerformance() {
    const perf = this.block('performance');
    const sectors = perf.sectors || {};
    $('sec-perf-note').innerHTML = `${this.statusChip(perf.status)} Returns over trailing windows, relative strength vs. Nifty 50 (3m, indexed to 100) and 1-month momentum. Source: Yahoo Finance (NSE sector indices) &middot; as of ${esc(this.fmtWhen(perf.as_of))}.`;

    const order = SECTOR_ORDER.filter((k) => sectors[k]);
    const cols = ['1w', '1m', '3m', '6m', '1y'];
    $('sec-perf-table').innerHTML = `<thead><tr><th>Sector</th>${cols.map((c) => `<th>${c}</th>`).join('')}<th>RS vs Nifty (3m)</th><th>Momentum</th><th>Quadrant</th></tr></thead><tbody>` +
      order.map((k) => {
        const s = sectors[k];
        const r = s.returns || {};
        return `<tr>
          <td class="sym"><b>${esc(s.label)}</b><span>${esc(s.index_name)}</span></td>
          ${cols.map((c) => `<td class="${r[c] > 0 ? 'pos' : r[c] < 0 ? 'neg' : ''}">${this.fmtPctOrDash(r[c])}</td>`).join('')}
          <td>${s.relative_strength_vs_nifty_3m != null ? s.relative_strength_vs_nifty_3m.toFixed(1) : '—'}</td>
          <td class="${s.momentum > 0 ? 'pos' : s.momentum < 0 ? 'neg' : ''}">${s.momentum != null ? (s.momentum > 0 ? '+' : '') + s.momentum.toFixed(2) : '—'}</td>
          <td>${esc(s.quadrant || '—')}</td>
        </tr>`;
      }).join('') + '</tbody>';

    this.renderRotationMap(sectors, order);
  },

  renderRotationMap(sectors, order) {
    const points = order.map((k) => sectors[k]).filter((s) => s.relative_strength_vs_nifty_3m != null && s.momentum != null);
    const quadrantLabel = {
      id: 'quadrantLabel',
      afterDraw(chart) {
        const { ctx, chartArea: area, scales: { x, y } } = chart;
        ctx.save();
        ctx.font = '11px -apple-system, "Segoe UI", sans-serif';
        ctx.fillStyle = INK.muted;
        const xZero = x.getPixelForValue(100), yZero = y.getPixelForValue(0);
        ctx.strokeStyle = alpha(INK.secondary, 0.35);
        ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(xZero, area.top); ctx.lineTo(xZero, area.bottom); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(area.left, yZero); ctx.lineTo(area.right, yZero); ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillText('Improving', area.left + 6, area.top + 14);
        ctx.fillText('Leading', area.right - 50, area.top + 14);
        ctx.fillText('Lagging', area.left + 6, area.bottom - 6);
        ctx.fillText('Weakening', area.right - 62, area.bottom - 6);
        ctx.restore();
      },
    };
    upsertChart('chart-sec-rotation', {
      type: 'scatter',
      data: {
        datasets: [{
          data: points.map((s) => ({ x: s.relative_strength_vs_nifty_3m, y: s.momentum, label: s.label })),
          backgroundColor: points.map((s) => SECTOR_DOT_COLORS[SECTOR_ORDER.find((k) => sectors[k] === s)] || INK.primary),
          pointRadius: 7, pointHoverRadius: 9,
        }],
      },
      options: {
        animation: false,
        scales: {
          x: { title: { display: true, text: 'Relative strength vs. Nifty 50 (3m, 100 = parity)' } },
          y: { title: { display: true, text: 'Momentum (1-month change in RS-ratio)' } },
        },
        plugins: { tooltip: { callbacks: { label: (it) => `${it.raw.label}: RS ${it.raw.x.toFixed(1)}, momentum ${it.raw.y.toFixed(2)}` } } },
      },
      plugins: [quadrantLabel],
    });
  },

  renderChips() {
    const dd = this.block('deep_dive');
    const sectors = dd.sectors || {};
    const order = SECTOR_ORDER.filter((k) => sectors[k]);
    $('sec-chips').innerHTML = order.map((k) => `<button class="chip" type="button" data-sector="${k}" aria-pressed="${k === this.activeSector}" style="--c:${SECTOR_DOT_COLORS[k]}"><span class="dot"></span>${esc(sectors[k].label)}</button>`).join('');
    $('sec-chips').querySelectorAll('button').forEach((btn) => btn.addEventListener('click', () => {
      this.activeSector = btn.dataset.sector;
      this.renderChips();
      this.renderDeepDive();
    }));
  },

  renderDeepDive() {
    const dd = this.block('deep_dive');
    $('sec-deep-note').innerHTML = `${this.statusChip(dd.status)} ${esc(dd.note || '')} as of ${esc(this.fmtWhen(dd.as_of))}.`;
    const sector = (dd.sectors || {})[this.activeSector];
    if (!sector) { $('sec-deep-title').textContent = 'Deep dive'; $('sec-deep-table').innerHTML = ''; return; }
    $('sec-deep-title').textContent = sector.label + ' — 3 large caps';
    const stocks = Object.entries(sector.stocks || {});
    const cols = [
      ['Stock', (t, s) => `<b>${esc(s.name)}</b><span>${esc(t)}</span>`, 'sym'],
      ['Rev growth', (t, s) => this.fmtPctOrDash(s.revenue_growth)],
      ['Earnings growth', (t, s) => this.fmtPctOrDash(s.earnings_growth)],
      ['FCF', (t, s) => this.fmtMoneyOrDash(s.free_cash_flow)],
      ['ROE', (t, s) => this.fmtPctOrDash(s.return_on_equity)],
      ['P/E (TTM)', (t, s) => this.fmtNumOrDash(s.trailing_pe)],
      ['PEG', (t, s) => this.fmtNumOrDash(s.peg_ratio)],
      ['WACC', (t, s) => this.fmtPctOrDash(s.wacc, 2)],
      ['50-DMA', (t, s) => this.fmtNumOrDash(s.sma50)],
      ['200-DMA', (t, s) => this.fmtNumOrDash(s.sma200)],
      ['RSI(14)', (t, s) => this.fmtNumOrDash(s.rsi14, 1)],
      ['MACD', (t, s) => this.fmtNumOrDash(s.macd)],
    ];
    $('sec-deep-table').innerHTML = `<thead><tr>${cols.map(([l]) => `<th>${l}</th>`).join('')}</tr></thead><tbody>` +
      stocks.map(([ticker, s]) => `<tr>${cols.map(([, fn, cls]) => `<td class="${cls || ''}">${fn(ticker, s)}</td>`).join('')}</tr>`).join('') + '</tbody>';
  },

  init() {},

  render() {
    if (!this.D) { this.renderUpdated(); return; }
    if (this._done) return;
    this.renderUpdated();
    this.renderPerformance();
    this.renderChips();
    this.renderDeepDive();
    this._done = true;
  },
};
