/* ---------------------------------------------------------------------
 * markets-tab.js — Module 8: Markets.
 * A broad, free snapshot of Indian and global markets, read straight from
 * docs/data/markets-data.js (window.MARKETS_DATA), itself produced server-side
 * by pipeline/markets.py on a schedule. No API keys, no client-side fetches —
 * every figure here was baked into that JSON ahead of time.
 * ------------------------------------------------------------------- */

const MKT2_UP = '#00653a', MKT2_DOWN = '#ae253a';   // matches --up / --down in style.css

const Markets = {
  search: '',
  sort: { key: 'chg_pct', dir: -1 },

  get D() { return window.MARKETS_DATA; },

  /* ---------------- formatting helpers ---------------- */
  chgClass(v) { return v > 0 ? 'pos' : v < 0 ? 'neg' : ''; },

  priceStr(v, decimals) {
    if (v == null) return '—';
    const d = decimals != null ? decimals : (Math.abs(v) >= 1000 ? 0 : 2);
    return v.toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d });
  },

  /** IST-formatted timestamp from either a full ISO string or a free-text date. */
  fmtWhen(raw) {
    if (!raw) return '—';
    if (/^\d{4}-\d{2}-\d{2}T/.test(raw)) {
      const d = new Date(raw);
      if (!isNaN(d)) {
        return d.toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }) + ' IST';
      }
    }
    return raw;
  },

  statusChip(status) {
    if (status === 'ok') return '<span class="status-chip good">&#9679; live</span>';
    if (status === 'stale') return '<span class="status-chip warning">&#9679; stale</span>';
    return '<span class="status-chip critical">&#9679; unavailable</span>';
  },

  block(name) { return (this.D && this.D[name]) || { status: 'error' }; },

  tile(label, value, sub, cls) {
    return `<div class="snap-tile"><div class="snap-label">${esc(label)}</div><div class="snap-value ${cls || ''}">${value}</div><div class="snap-sub">${sub || ''}</div></div>`;
  },

  /** A snap-tile built from a Yahoo-shaped quote object ({last, chg_pct, ...}) or null. */
  quoteTile(label, q, decimals) {
    if (!q || q.last == null) return this.tile(label, '—', 'no data');
    const sub = q.chg_pct == null ? '' : `<span class="chg ${q.chg_pct >= 0 ? 'up' : 'down'}">${q.chg_pct >= 0 ? '&#9650;' : '&#9660;'} ${fmtSignedPct(q.chg_pct, 2)}</span>`;
    return this.tile(label, this.priceStr(q.last, decimals), sub);
  },

  statBox(label, value, sub) {
    return `<div class="stat-box"><div class="stat-label">${esc(label)}</div><div class="stat-value" style="font-size:16px">${value}</div><div class="stat-sub">${sub || ''}</div></div>`;
  },

  /* ---------------- sections ---------------- */
  renderUpdated() {
    const bs = (this.D && this.D.meta && this.D.meta.block_status) || {};
    const entries = Object.entries(bs);
    const okCount = entries.filter(([, v]) => v === 'ok').length;
    const gen = this.D && this.D.meta && this.D.meta.generated_utc;
    $('mkt2-updated').innerHTML = `
      <span>Pipeline run: <strong style="color:var(--text-primary)">${esc(this.fmtWhen(gen))}</strong></span>
      <span class="status-chip ${okCount === entries.length ? 'good' : okCount > 0 ? 'warning' : 'critical'}">${okCount}/${entries.length || 9} blocks live</span>
      <span style="color:var(--text-muted)">Each card below cites its own source and as-of time.</span>`;
  },

  renderSnapshot() {
    const idx = this.block('indices');
    const core = idx.core || {};
    $('mkt2-snapshot').innerHTML = [
      this.quoteTile('Nifty 50', core.NIFTY50),
      this.quoteTile('Sensex', core.SENSEX),
      this.quoteTile('Bank Nifty', core.BANKNIFTY),
      this.quoteTile('India VIX', core.INDIAVIX),
    ].join('') + `<div class="snap-tile"><div class="snap-label">Source</div><div class="snap-value" style="font-size:14px">Yahoo Finance</div><div class="snap-sub">${this.statusChip(idx.status)} &middot; as of ${esc(this.fmtWhen(idx.as_of))}</div></div>`;
  },

  renderSectors() {
    const idx = this.block('indices');
    const sectors = Object.entries(idx.sectors || {});
    $('mkt2-sectors-note').innerHTML = `${this.statusChip(idx.status)} NSE sector indices, 1-day change. Source: Yahoo Finance &middot; as of ${esc(this.fmtWhen(idx.as_of))}.`;
    if (!sectors.length) return;
    const sorted = sectors.slice().sort((a, b) => (b[1].chg_pct || 0) - (a[1].chg_pct || 0));
    upsertChart('chart-mkt2-sectors', {
      type: 'bar',
      data: {
        labels: sorted.map(([, v]) => v.name || v.name_hint),
        datasets: [{
          label: '1-day change',
          data: sorted.map(([, v]) => v.chg_pct || 0),
          backgroundColor: sorted.map(([, v]) => ((v.chg_pct || 0) >= 0 ? MKT2_UP : MKT2_DOWN)),
          borderRadius: 4,
        }],
      },
      options: {
        animation: false, indexAxis: 'y',
        scales: {
          x: { ticks: { callback: pctTick(1) }, grid: { color: (c) => (c.tick.value === 0 ? alpha(INK.secondary, 0.5) : INK.grid) } },
          y: { grid: { display: false } },
        },
        plugins: { tooltip: { callbacks: { label: (it) => fmtSignedPct(it.raw, 2) } } },
      },
    });
  },

  filteredStocks() {
    const stocks = this.block('stocks');
    const rows = stocks.universe || [];
    const q = this.search.trim().toLowerCase();
    const filtered = q ? rows.filter((r) => r.symbol.toLowerCase().includes(q) || r.name.toLowerCase().includes(q)) : rows;
    const { key, dir } = this.sort;
    return filtered.slice().sort((a, b) => {
      const x = a[key], y = b[key];
      if (x == null) return 1;
      if (y == null) return -1;
      return (typeof x === 'string' ? x.localeCompare(y) : x - y) * dir;
    });
  },

  renderStockTable() {
    const stocks = this.block('stocks');
    const cols = [['symbol', 'Symbol / Name'], ['sector', 'Sector'], ['last', 'Last (₹)'], ['chg_pct', 'Chg %'], ['day_low', 'Day range'], ['yr_low', '52W range']];
    const { key, dir } = this.sort;
    const rows = this.filteredStocks();
    const arrow = (k) => (k === key ? (dir > 0 ? ' &#9650;' : ' &#9660;') : '');
    $('mkt2-stock-table').innerHTML = `<thead><tr>${cols.map(([k, l]) => `<th data-sort="${k}" aria-sort="${k === key ? (dir > 0 ? 'ascending' : 'descending') : 'none'}" tabindex="0">${l}${arrow(k)}</th>`).join('')}</tr></thead><tbody>` +
      rows.map((r) => `<tr>
        <td class="sym"><b>${esc(r.symbol)}</b><span>${esc(r.name)}</span></td>
        <td style="color:var(--text-muted)">${esc(r.sector || '—')}</td>
        <td style="color:var(--text-primary)">${this.priceStr(r.last)}</td>
        <td class="${this.chgClass(r.chg_pct)}">${fmtSignedPct(r.chg_pct || 0, 2)}</td>
        <td style="color:var(--text-muted)">${this.priceStr(r.day_low)} &ndash; ${this.priceStr(r.day_high)}</td>
        <td style="color:var(--text-muted)">${this.priceStr(r.yr_low)} &ndash; ${this.priceStr(r.yr_high)}</td>
      </tr>`).join('') + '</tbody>';
    $('mkt2-stock-count').innerHTML = `Showing ${rows.length} of ${(stocks.universe || []).length} symbols (Nifty 50 + Nifty Next 50). ${this.statusChip(stocks.status)} Source: Yahoo Finance via NSE's published constituent lists &middot; as of ${esc(this.fmtWhen(stocks.as_of))}${stocks.failed_count ? ` &middot; ${stocks.failed_count} symbol(s) failed to fetch this run` : ''}.`;
  },

  renderMoversTable(elId, rows) {
    $(elId).innerHTML = `<thead><tr><th>Symbol</th><th>Last</th><th>Chg %</th></tr></thead><tbody>` +
      (rows || []).map((r) => `<tr>
        <td class="sym"><b>${esc(r.symbol)}</b><span>${esc(r.name)}</span></td>
        <td style="color:var(--text-primary)">${this.priceStr(r.last)}</td>
        <td class="${this.chgClass(r.chg_pct)}">${fmtSignedPct(r.chg_pct || 0, 2)}</td>
      </tr>`).join('') + '</tbody>';
  },

  renderMovers() {
    const movers = this.block('stocks').movers || {};
    this.renderMoversTable('mkt2-gainers', movers.gainers);
    this.renderMoversTable('mkt2-losers', movers.losers);
  },

  renderRbi() {
    const rbi = this.block('rbi');
    const r = rbi.rates || {};
    $('mkt2-rbi').innerHTML = [
      this.statBox('Repo rate', r.repo_rate != null ? r.repo_rate.toFixed(2) + '%' : '—'),
      this.statBox('SDF rate', r.sdf_rate != null ? r.sdf_rate.toFixed(2) + '%' : '—'),
      this.statBox('MSF rate', r.msf_rate != null ? r.msf_rate.toFixed(2) + '%' : '—'),
      this.statBox('Bank rate', r.bank_rate != null ? r.bank_rate.toFixed(2) + '%' : '—'),
      this.statBox('CRR', r.crr != null ? r.crr.toFixed(2) + '%' : '—'),
      this.statBox('SLR', r.slr != null ? r.slr.toFixed(2) + '%' : '—'),
    ].join('');
    $('mkt2-rbi-note').innerHTML = `${this.statusChip(rbi.status)} Source: <a href="${esc(rbi.source_url || '#')}" target="_blank" rel="noopener">${esc(rbi.source || 'RBI')}</a> &middot; as of ${esc(rbi.as_of || '—')}.${rbi.note ? ' ' + esc(rbi.note) : ''}`;
  },

  renderGsec() {
    const rbi = this.block('rbi');
    const curve = rbi.curve || [];
    $('mkt2-gsec').innerHTML = `<thead><tr><th>Tenor</th><th>Yield</th></tr></thead><tbody>` +
      curve.map((c) => `<tr><td>${esc(c.tenor)}</td><td style="color:var(--text-primary)">${c.yield != null ? c.yield.toFixed(2) + '%' : '—'}</td></tr>`).join('') + '</tbody>';
    $('mkt2-gsec-note').innerHTML = `${this.statusChip(rbi.status)} T-bill yields + FBIL's 10Y par yield, from the same RBI table above &middot; as of ${esc(rbi.as_of || '—')}.`;
  },

  renderFx() {
    const fx = this.block('fx');
    const r = fx.rates || {};
    $('mkt2-fx').innerHTML = [
      this.quoteTile('USD / INR', r.USDINR, 4),
      this.quoteTile('EUR / INR', r.EURINR, 4),
      this.quoteTile('GBP / INR', r.GBPINR, 4),
      this.quoteTile('JPY / INR', r.JPYINR, 4),
    ].join('') + `<div class="snap-tile"><div class="snap-label">Source</div><div class="snap-value" style="font-size:14px">Yahoo Finance</div><div class="snap-sub">${this.statusChip(fx.status)} &middot; ${esc(this.fmtWhen(fx.as_of))}</div></div>`;
  },

  renderCommodities() {
    const c = this.block('commodities');
    const it = c.items || {};
    $('mkt2-commod').innerHTML = [
      this.quoteTile('Gold (USD/oz)', it.GOLD),
      this.quoteTile('Silver (USD/oz)', it.SILVER),
      this.quoteTile('Crude WTI (USD/bbl)', it.CRUDE_WTI),
      this.quoteTile('Crude Brent (USD/bbl)', it.CRUDE_BRENT),
    ].join('');
    const est = c.inr_estimate || {};
    const estBits = [];
    if (est.gold_inr_per_10g != null) estBits.push(`Gold &#8776; ${fmtINR(est.gold_inr_per_10g, 0)}/10g`);
    if (est.silver_inr_per_kg != null) estBits.push(`Silver &#8776; ${fmtINR(est.silver_inr_per_kg, 0)}/kg`);
    $('mkt2-commod-note').innerHTML = `${this.statusChip(c.status)} Source: Yahoo Finance (COMEX/NYMEX futures, USD) &middot; as of ${esc(this.fmtWhen(c.as_of))}.${estBits.length ? ' Indicative INR: ' + estBits.join(' &middot; ') + '.' : ''}${c.inr_estimate_note ? ' ' + esc(c.inr_estimate_note) : ''}`;
  },

  renderGlobal() {
    const g = this.block('global');
    const idx = g.indices || {};
    const order = [['SPX', 'S&P 500'], ['DJI', 'Dow Jones'], ['NASDAQ', 'Nasdaq'], ['FTSE100', 'FTSE 100'], ['DAX', 'DAX'], ['CAC40', 'CAC 40'], ['NIKKEI225', 'Nikkei 225'], ['HANGSENG', 'Hang Seng'], ['SHANGHAI', 'Shanghai Composite']];
    $('mkt2-global').innerHTML =
      this.quoteTile('US 10Y yield', g.us_10y, 2) +
      order.map(([k, label]) => this.quoteTile(label, idx[k])).join('') +
      `<div class="snap-tile"><div class="snap-label">Source</div><div class="snap-value" style="font-size:14px">Yahoo Finance</div><div class="snap-sub">${this.statusChip(g.status)} &middot; ${esc(this.fmtWhen(g.as_of))}</div></div>`;
  },

  renderDamodaran() {
    const d = this.block('damodaran');
    if (d.status === 'error') {
      $('mkt2-damodaran').innerHTML = `<p class="legend-note">${this.statusChip('error')} Damodaran risk-premium data is unavailable this run.</p>`;
      return;
    }
    $('mkt2-damodaran').innerHTML = `
      <div class="mkt2-erp-grid">
        ${this.statBox('India total ERP', d.india_total_erp != null ? d.india_total_erp.toFixed(2) + '%' : '—', 'mature-market ERP + India CRP')}
        ${this.statBox('India country risk premium', d.india_country_risk_premium != null ? d.india_country_risk_premium.toFixed(2) + '%' : '—', `Moody's rating ${esc(d.india_rating || '—')}`)}
        ${this.statBox('US implied ERP', d.us_implied_erp != null ? d.us_implied_erp.toFixed(2) + '%' : '—', `FCFE-implied, ${esc(d.us_implied_erp_year || '—')}`)}
      </div>
      <p class="legend-note">${this.statusChip(d.status)} ${esc(d.note || '')} Source: ${esc(d.source || 'Aswath Damodaran, NYU Stern')} &middot; as of ${esc(d.as_of || '—')}.</p>`;
  },

  renderMacro() {
    const m = this.block('macro');
    if (m.status === 'error' || m.status === 'stale' || !m.cpi_yoy) {
      $('mkt2-macro').innerHTML = this.statBox('India CPI inflation (YoY)', '—', 'needs FRED_API_KEY') + this.statBox('India real GDP growth (YoY)', '—', 'needs FRED_API_KEY') +
        `<p class="legend-note" style="width:100%">${this.statusChip(m.status || 'error')} ${esc(m.last_error || 'FRED_API_KEY not configured — see README for the free sign-up.')}</p>`;
      return;
    }
    const cpi = m.cpi_yoy || {}, gdp = m.gdp_yoy || {};
    $('mkt2-macro').innerHTML = [
      this.statBox('India CPI inflation (YoY)', cpi.value != null ? cpi.value.toFixed(2) + '%' : '—', cpi.date ? 'as of ' + esc(cpi.date) : ''),
      this.statBox('India real GDP growth (YoY)', gdp.value != null ? gdp.value.toFixed(2) + '%' : '—', gdp.date ? 'as of ' + esc(gdp.date) : ''),
    ].join('') + `<p class="legend-note" style="width:100%">${this.statusChip(m.status)} Source: FRED (Federal Reserve Bank of St. Louis).</p>`;
  },

  renderNews() {
    const n = this.block('news');
    const items = n.items || [];
    $('mkt2-news').innerHTML = items.length
      ? items.map((it) => `<li class="mkt2-news-item">
          <a href="${esc(it.link)}" target="_blank" rel="noopener">${esc(it.title)}</a>
          <span class="mkt2-news-meta">${esc(it.source)} &middot; ${esc(it.published || '')}</span>
        </li>`).join('')
      : '<li>No news items available this run.</li>';
  },

  renderSources() {
    const names = {
      indices: 'Indices (Nifty 50, Sensex, Bank Nifty, VIX, sector indices)',
      fx: 'INR exchange rates', commodities: 'Commodities', global: 'Global markets & US 10Y',
      stocks: 'NSE stock quotes', rbi: 'RBI rates & G-sec/T-bill yields',
      damodaran: 'Damodaran India risk premiums', macro: 'India CPI & GDP (FRED)', news: 'Market news',
    };
    const order = ['indices', 'fx', 'commodities', 'global', 'stocks', 'rbi', 'damodaran', 'macro', 'news'];
    $('mkt2-sources').innerHTML = order.map((k) => {
      const b = this.block(k);
      const src = b.source || (k === 'indices' || k === 'fx' || k === 'commodities' || k === 'global' || k === 'stocks' ? 'Yahoo Finance' : '—');
      return `<li>${this.statusChip(b.status)} <strong style="color:var(--text-primary)">${esc(names[k])}</strong> — ${esc(src)} &middot; as of ${esc(this.fmtWhen(b.as_of) || '—')}${b.status === 'stale' ? ` <span style="color:var(--text-muted)">(stale since ${esc(this.fmtWhen(b.stale_since))}; last error: ${esc(b.last_error || '')})</span>` : ''}</li>`;
    }).join('');
  },

  /* ---------------- init / render ---------------- */
  init() {
    if (!this.D) return;
    $('mkt2-search').addEventListener('input', (e) => { this.search = e.target.value; this.renderStockTable(); });
    $('mkt2-stock-table').addEventListener('click', (e) => {
      const th = e.target.closest('th[data-sort]');
      if (!th) return;
      const k = th.dataset.sort;
      this.sort = { key: k, dir: this.sort.key === k ? -this.sort.dir : (k === 'symbol' || k === 'sector' ? 1 : -1) };
      this.renderStockTable();
    });
  },

  render() {
    if (!this.D) {
      $('mkt2-updated').innerHTML = '<p class="section-intro">Markets data was not produced in the latest pipeline run.</p>';
      return;
    }
    if (this._done) return;   // markets data is static per page load, not tied to client state
    this.renderUpdated();
    this.renderSnapshot();
    this.renderSectors();
    this.renderStockTable();
    this.renderMovers();
    this.renderRbi();
    this.renderGsec();
    this.renderFx();
    this.renderCommodities();
    this.renderGlobal();
    this.renderDamodaran();
    this.renderMacro();
    this.renderNews();
    this.renderSources();
    this._done = true;
  },
};
