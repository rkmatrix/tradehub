/* =========================================================================
   AITradeBot Dashboard 2.0 — orchestrator
   Loads initial state, subscribes to Socket.IO, runs Ticker animations,
   renders sparklines + equity chart, and keeps the feed scrolling.
   ========================================================================= */

(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const $$ = (sel, ctx = document) => Array.from(ctx.querySelectorAll(sel));

  // -----------------------------------------------------------------------
  // Formatting helpers
  // -----------------------------------------------------------------------
  const fmtCurrency = (v, opts = {}) => {
    if (v == null || isNaN(v)) return '—';
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency: 'USD',
      minimumFractionDigits: opts.cents === false ? 0 : 2,
      maximumFractionDigits: opts.cents === false ? 0 : 2,
    }).format(v);
  };
  const fmtPct = (v, digits = 2) => (v == null || isNaN(v) ? '—' : `${(v * 100).toFixed(digits)}%`);
  const fmtPctAbs = (v, digits = 2) => (v == null || isNaN(v) ? '—' : `${v.toFixed(digits)}%`);
  const fmtNum = (v, digits = 4) => (v == null || isNaN(v) ? '—' : Number(v).toFixed(digits));
  const fmtUptime = (sec) => {
    if (sec == null || isNaN(sec)) return '00:00:00';
    sec = Math.max(0, Math.floor(sec));
    const h = String(Math.floor(sec / 3600)).padStart(2, '0');
    const m = String(Math.floor((sec % 3600) / 60)).padStart(2, '0');
    const s = String(sec % 60).padStart(2, '0');
    return `${h}:${m}:${s}`;
  };
  const fmtClock = (d = new Date()) =>
    `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`;
  const fmtShortTs = (iso) => {
    if (!iso) return '—';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return iso.substring(11, 19);
    return fmtClock(d);
  };

  // -----------------------------------------------------------------------
  // Ticker: animate numbers on update with 350ms count-up + flash class.
  // -----------------------------------------------------------------------
  class Ticker {
    constructor(el, formatter) {
      this.el = el;
      this.fmt = formatter || ((v) => String(v));
      this.current = parseFloat(el.getAttribute('data-value')) || 0;
    }
    set(value) {
      if (value == null || isNaN(value)) {
        this.el.textContent = this.fmt(value);
        return;
      }
      const start = this.current;
      const end = Number(value);
      if (end === start) return;
      this.el.setAttribute('data-value', end);
      const direction = end > start ? 'tick-flash-up' : 'tick-flash-down';
      const duration = 350;
      const startTs = performance.now();
      const ease = (t) => 1 - Math.pow(1 - t, 3); // easeOutCubic
      const step = (now) => {
        const t = Math.min(1, (now - startTs) / duration);
        const v = start + (end - start) * ease(t);
        this.el.textContent = this.fmt(v);
        if (t < 1) requestAnimationFrame(step);
        else {
          this.el.textContent = this.fmt(end);
          this.current = end;
        }
      };
      this.el.classList.remove('tick-flash-up', 'tick-flash-down');
      // restart anim
      void this.el.offsetWidth; // eslint-disable-line no-unused-expressions
      this.el.classList.add(direction);
      requestAnimationFrame(step);
    }
  }

  // -----------------------------------------------------------------------
  // Sparkline renderer (SVG path)
  // -----------------------------------------------------------------------
  function drawSparkline(svgEl, values) {
    if (!svgEl) return;
    const path = svgEl.querySelector('path');
    if (!path || !values || values.length < 2) {
      if (path) path.setAttribute('d', '');
      return;
    }
    const min = Math.min(...values);
    const max = Math.max(...values);
    const range = max - min || 1;
    const W = 100, H = 40, pad = 2;
    const stepX = (W - 2 * pad) / (values.length - 1);
    const points = values.map((v, i) => {
      const x = pad + i * stepX;
      const y = H - pad - ((v - min) / range) * (H - 2 * pad);
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    });
    path.setAttribute('d', `M${points.join(' L')}`);
  }

  // -----------------------------------------------------------------------
  // State
  // -----------------------------------------------------------------------
  const state = {
    equityHistory: [],
    pnlHistory: [],
    prevPrices: {},
    chart: null,
    chartSeries: null,
    marker: null,
    feedPaused: false,
    seenLogIds: new Set(),
    lastTickCount: 0,
    tickRateSamples: [],
    prevTicksTotal: 0,
    prevTicksTs: Date.now(),
  };

  // -----------------------------------------------------------------------
  // Tickers
  // -----------------------------------------------------------------------
  const tickers = {
    equity: new Ticker($('kpi-equity'), (v) => fmtCurrency(v)),
    pnl: new Ticker($('kpi-pnl'), (v) => fmtCurrency(v)),
    positions: new Ticker($('kpi-positions'), (v) => String(Math.round(v))),
    winrate: new Ticker($('kpi-winrate'), (v) => `${(v * 100).toFixed(1)}%`),
    dd: new Ticker($('kpi-dd'), (v) => `${(v * 100).toFixed(2)}%`),
  };

  // -----------------------------------------------------------------------
  // KPIs
  // -----------------------------------------------------------------------
  function renderMetrics(m) {
    if (!m) return;
    tickers.equity.set(m.equity);
    tickers.pnl.set(m.daily_pnl);
    tickers.positions.set(m.open_positions);
    tickers.winrate.set(m.win_rate);
    tickers.dd.set(m.max_drawdown);

    // equity ticker label
    const equityLast = $('equity-last');
    if (equityLast) equityLast.textContent = fmtCurrency(m.equity);

    // sub-text
    const pnlSub = $('kpi-pnl-sub');
    if (pnlSub) {
      const pct = m.daily_pnl_pct ?? 0;
      const sign = pct >= 0 ? '+' : '';
      pnlSub.innerHTML = `<span class="${m.daily_pnl >= 0 ? 'gain' : 'loss'}">${sign}${(pct * 100).toFixed(2)}%</span>`;
      pnlSub.classList.toggle('gain', m.daily_pnl >= 0);
      pnlSub.classList.toggle('loss', m.daily_pnl < 0);
    }
    const eqSub = $('kpi-equity-sub');
    if (eqSub) {
      const delta = (m.equity ?? 0) - (m.last_equity ?? m.equity ?? 0);
      const pct = m.last_equity ? delta / m.last_equity : 0;
      const sign = delta >= 0 ? '+' : '';
      eqSub.innerHTML = `<span class="${delta >= 0 ? 'gain' : 'loss'}">${sign}${fmtCurrency(delta)} (${sign}${(pct * 100).toFixed(2)}%)</span>`;
    }
    const posSub = $('kpi-positions-sub');
    if (posSub) posSub.innerHTML = `<span class="num">${fmtCurrency(m.market_value, { cents: false })} notional</span>`;
    const winSub = $('kpi-winrate-sub');
    if (winSub) winSub.innerHTML = `<span class="num">${m.trades_today || 0} trades · W${m.wins_today || 0}/L${m.losses_today || 0}</span>`;

    // right-rail gauges
    const exposure = m.market_value && m.equity ? Math.min(1, m.market_value / m.equity) : 0;
    const cashBuf = m.cash && m.equity ? Math.min(1, m.cash / m.equity) : 0;
    $('gauge-exposure').style.width = `${(exposure * 100).toFixed(1)}%`;
    $('gauge-exposure-text').textContent = `${(exposure * 100).toFixed(1)}%`;
    $('gauge-dd').style.width = `${Math.min(100, (m.max_drawdown || 0) * 100 * 10).toFixed(1)}%`;
    $('gauge-dd-text').textContent = `${((m.max_drawdown || 0) * 100).toFixed(2)}%`;
    $('gauge-cash').style.width = `${(cashBuf * 100).toFixed(1)}%`;
    $('gauge-cash-text').textContent = `${(cashBuf * 100).toFixed(1)}%`;

    // sparklines: equity, pnl
    state.equityHistory.push(m.equity);
    if (state.equityHistory.length > 60) state.equityHistory.shift();
    drawSparkline($('kpi-equity-spark'), state.equityHistory);
    state.pnlHistory.push(m.daily_pnl);
    if (state.pnlHistory.length > 60) state.pnlHistory.shift();
    drawSparkline($('kpi-pnl-spark'), state.pnlHistory);
  }

  // -----------------------------------------------------------------------
  // Bot status
  // -----------------------------------------------------------------------
  function renderBotStatus(s) {
    if (!s) return;
    const alive = !!s.alive;
    const dot = $('bot-status-dot');
    dot.classList.toggle('dot--alive', alive);
    dot.classList.toggle('dot--dead', !alive);
    $('bot-status-label').textContent = alive ? 'ALIVE' : 'OFFLINE';
    $('bot-pid').textContent = s.pid || '—';
    $('bot-uptime').textContent = fmtUptime(s.uptime_sec);
    $('bot-ticks').textContent = s.ticks_today ?? 0;
    $('bot-mode-label').textContent = s.mode || 'PAPER';

    // health card
    const hDot = $('health-dot');
    hDot.classList.toggle('dot--alive', alive);
    hDot.classList.toggle('dot--dead', !alive);
    $('health-status').textContent = alive ? 'running' : 'offline';
    $('health-pid').textContent = s.pid || '—';
    $('health-mode').textContent = s.mode || '—';
    $('health-started').textContent = s.started_at ? new Date(s.started_at).toLocaleString() : '—';
    $('health-uptime').textContent = fmtUptime(s.uptime_sec);
    $('health-ticks').textContent = s.ticks_today ?? 0;
    $('health-last-tick').textContent = s.last_tick_iso ? fmtShortTs(s.last_tick_iso) : '—';
    $('health-killswitch').textContent = s.kill_switch_active ? 'ACTIVE' : 'inactive';
    $('health-killswitch').style.color = s.kill_switch_active ? 'var(--loss)' : 'var(--text-0)';

    // kill switch button state
    const ks = $('action-killswitch');
    if (ks) ks.dataset.active = String(!!s.kill_switch_active);

    // tick rate compute
    const now = Date.now();
    const dT = (now - state.prevTicksTs) / 1000;
    if (dT > 0 && state.prevTicksTotal && (s.ticks_today || 0) >= state.prevTicksTotal) {
      const dN = (s.ticks_today || 0) - state.prevTicksTotal;
      const rate = dN / (dT / 60); // ticks per minute
      state.tickRateSamples.push(rate);
      if (state.tickRateSamples.length > 12) state.tickRateSamples.shift();
    }
    state.prevTicksTotal = s.ticks_today || 0;
    state.prevTicksTs = now;

    // uptime + tick rate KPI
    $('kpi-uptime').textContent = fmtUptime(s.uptime_sec);
    const avgRate = state.tickRateSamples.length
      ? state.tickRateSamples.reduce((a, b) => a + b, 0) / state.tickRateSamples.length
      : 0;
    $('kpi-uptime-sub').innerHTML = `<span class="num">${avgRate.toFixed(1)} ticks/min</span>`;

    // regime card from bot status
    if (s.regime && s.regime.regime) {
      $('regime-name').textContent = s.regime.regime;
      $('regime-name').className = `regime__name ${s.regime.regime}`;
      $('regime-agg').textContent = (s.regime.agg_factor ?? 1).toFixed(2);
      $('regime-dd').textContent = `${(s.regime.drawdown_pct ?? 0).toFixed(2)}%`;
      $('regime-slope').textContent = (s.regime.slope ?? 0).toFixed(6);
    }
  }

  // -----------------------------------------------------------------------
  // Live signals
  // -----------------------------------------------------------------------
  function renderSignals(payload) {
    if (!payload) return;
    const container = $('signal-row');
    if (!container) return;
    $('signal-threshold').textContent = payload.threshold != null ? payload.threshold.toFixed(4) : '—';
    $('regime-threshold').textContent = payload.threshold != null ? payload.threshold.toFixed(4) : '—';

    const symbols = payload.symbols || [];
    if (symbols.length === 0) {
      container.innerHTML = '<div class="empty">Waiting for first tick…</div>';
      return;
    }

    // sort by fused desc
    symbols.sort((a, b) => (b.fused ?? 0) - (a.fused ?? 0));

    const html = symbols.map((sig) => {
      const prevPrice = state.prevPrices[sig.symbol] ?? sig.price;
      const tickDir = sig.price > prevPrice ? 'tick-up' : sig.price < prevPrice ? 'tick-down' : '';
      state.prevPrices[sig.symbol] = sig.price;

      const threshold = payload.threshold ?? 0.045;
      // compute fill width — visualise score relative to 1.5x threshold so the
      // bar isn't always pinned at the threshold.
      const scale = Math.max(threshold * 1.5, 0.1);
      const fillW = Math.min(100, Math.max(0, ((sig.fused ?? 0) / scale) * 100));
      const thrPct = Math.min(100, Math.max(0, (threshold / scale) * 100));

      const above = sig.above_threshold === true;
      const pill = above
        ? '<span class="pill pill--armed">Armed</span>'
        : '<span class="pill pill--filtered">Below threshold</span>';

      return `
        <div class="card signal-card" data-symbol="${sig.symbol}">
          <div class="signal-card__head">
            <div class="signal-card__sym">${sig.symbol}</div>
            <div class="signal-card__price ${tickDir} num">$${(sig.price ?? 0).toFixed(2)}</div>
          </div>
          <div class="signal-bar">
            <div class="signal-bar__fill" style="width:${fillW.toFixed(1)}%"></div>
            <div class="signal-bar__threshold" style="left:${thrPct.toFixed(1)}%"></div>
          </div>
          <div class="signal-card__metrics">
            <div class="signal-card__metric"><span class="lbl">Fused</span><span class="val">${fmtNum(sig.fused)}</span></div>
            <div class="signal-card__metric"><span class="lbl">ML</span><span class="val">${fmtNum(sig.ml)}</span></div>
            <div class="signal-card__metric"><span class="lbl">Momentum</span><span class="val">${fmtNum(sig.mom)}</span></div>
          </div>
          <div class="signal-card__footer">
            ${pill}
            <span>${fmtShortTs(sig.timestamp)}</span>
          </div>
        </div>
      `;
    }).join('');

    container.innerHTML = html;
  }

  // -----------------------------------------------------------------------
  // Trades / positions / logs / skip reasons
  // -----------------------------------------------------------------------
  async function refreshTrades() {
    try {
      const r = await fetch('/api/trades?limit=100');
      const data = await r.json();
      const body = $('trades-body');
      if (!body) return;
      const trades = data.trades || [];
      if (trades.length === 0) {
        body.innerHTML = '<tr><td colspan="7" class="empty">No fills today.</td></tr>';
        return;
      }
      body.innerHTML = trades.map((t) => {
        const sideCls = (t.side || '').toLowerCase() === 'buy' ? 'side-buy' : 'side-sell';
        const stat = (t.status || '').toLowerCase();
        const pnl = t.pnl != null ? fmtCurrency(t.pnl) : '—';
        const pnlCls = t.pnl > 0 ? 'gain' : t.pnl < 0 ? 'loss' : '';
        return `<tr>
          <td>${fmtShortTs(t.submitted_at || t.filled_at)}</td>
          <td><strong>${t.symbol}</strong></td>
          <td class="${sideCls}">${(t.side || '').toUpperCase()}</td>
          <td class="num">${t.qty || 0}</td>
          <td class="num">${fmtCurrency(t.filled_avg_price || t.limit_price)}</td>
          <td><span class="status-${stat}">${stat}</span></td>
          <td class="num ${pnlCls}">${pnl}</td>
        </tr>`;
      }).join('');
    } catch (e) {
      console.warn('trades refresh failed', e);
    }
  }

  async function refreshPositions() {
    try {
      const r = await fetch('/api/positions');
      const data = await r.json();
      const body = $('positions-body');
      if (!body) return;
      const positions = data.positions || [];
      if (positions.length === 0) {
        body.innerHTML = '<tr><td colspan="7" class="empty">No open positions.</td></tr>';
        return;
      }
      body.innerHTML = positions.map((p) => {
        const sideCls = (p.side || '').toLowerCase() === 'long' || (p.qty || 0) > 0 ? 'side-buy' : 'side-sell';
        const unrealCls = (p.unrealized_pnl || 0) >= 0 ? 'gain' : 'loss';
        return `<tr>
          <td><strong>${p.symbol}</strong></td>
          <td class="${sideCls}">${(p.side || ((p.qty || 0) > 0 ? 'long' : 'short')).toUpperCase()}</td>
          <td class="num">${p.qty}</td>
          <td class="num">${fmtCurrency(p.avg_entry_price)}</td>
          <td class="num">${fmtCurrency(p.current_price)}</td>
          <td class="num">${fmtCurrency(p.market_value)}</td>
          <td class="num ${unrealCls}">${fmtCurrency(p.unrealized_pnl)} (${fmtPct(p.unrealized_pnl_pct)})</td>
        </tr>`;
      }).join('');
    } catch (e) {
      console.warn('positions refresh failed', e);
    }
  }

  async function refreshLogs() {
    try {
      const r = await fetch('/api/logs/recent?limit=200');
      const data = await r.json();
      const body = $('logs-body');
      if (!body) return;
      const logs = data.logs || [];
      body.innerHTML = logs.map((l) => {
        const lvl = (l.level || 'INFO').toLowerCase();
        const color = lvl === 'error' ? 'var(--loss)' : lvl === 'warning' ? 'var(--warn)' : 'var(--text-1)';
        return `<div style="padding: 2px 0; color: ${color};">
          <span style="color: var(--text-2);">${fmtShortTs(l.timestamp)}</span>
          <span style="color: var(--text-2);">[${l.level}]</span>
          <span>${escapeHtml(l.message)}</span>
        </div>`;
      }).join('');
      body.scrollTop = body.scrollHeight;
    } catch (e) {
      console.warn('logs refresh failed', e);
    }
  }

  async function refreshSkips() {
    try {
      const r = await fetch('/api/metrics/skip-reasons');
      const data = await r.json();
      const body = $('skips-body');
      if (!body) return;
      const counts = data.counts || {};
      const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
      if (entries.length === 0) {
        body.innerHTML = '<div class="empty">No filters fired today.</div>';
        return;
      }
      const max = Math.max(...entries.map(([, v]) => v), 1);
      body.innerHTML = entries.map(([k, v]) => {
        const label = k.replace(/_/g, ' ');
        const pct = (v / max) * 100;
        return `<div class="skip-bar">
          <div class="skip-bar__label">${label}</div>
          <div class="skip-bar__track"><div class="skip-bar__fill" style="width:${pct.toFixed(1)}%"></div></div>
          <div class="skip-bar__count">${v}</div>
        </div>`;
      }).join('');
    } catch (e) {
      console.warn('skip-reasons refresh failed', e);
    }
  }

  // -----------------------------------------------------------------------
  // Activity feed (synthesised from logs poll)
  // -----------------------------------------------------------------------
  async function refreshFeed() {
    if (state.feedPaused) return;
    try {
      const r = await fetch('/api/logs/recent?limit=80');
      const data = await r.json();
      const logs = data.logs || [];
      const feed = $('feed-list');
      if (!feed) return;
      const items = logs
        .filter((l) => {
          const m = l.message || '';
          // Drop the noisiest INFO lines unless they're signals/regime/equity/order
          if (l.level === 'INFO') {
            return /(Signals|AggFactor|Equity:|Filled|Submitted order|filled|Order|Trade)/i.test(m);
          }
          return true;
        })
        .slice(-30);

      const html = items.reverse().map((l) => {
        const msg = l.message || '';
        let cls = 'feed-item';
        if (/^Signals /.test(msg)) cls += ' feed-item--signal';
        else if (/AggFactor/.test(msg)) cls += ' feed-item--regime';
        else if (/Equity:/.test(msg)) cls += ' feed-item--regime';
        else if (/order|filled|submitted/i.test(msg)) cls += ' feed-item--order';
        else if (l.level === 'WARNING') cls += ' feed-item--warn';
        else if (l.level === 'ERROR' || l.level === 'CRITICAL') cls += ' feed-item--error';

        return `<div class="${cls}">
          <div class="feed-item__ts">${fmtShortTs(l.timestamp)}</div>
          <div class="feed-item__msg">${escapeHtml(msg)}</div>
        </div>`;
      }).join('');
      feed.innerHTML = html || '<div class="empty">No activity yet.</div>';
    } catch (e) {
      console.warn('feed refresh failed', e);
    }
  }

  // -----------------------------------------------------------------------
  // Equity chart (Lightweight Charts)
  // -----------------------------------------------------------------------
  function initChart() {
    const el = $('equity-chart');
    if (!el || !window.LightweightCharts) return;
    state.chart = LightweightCharts.createChart(el, {
      width: el.clientWidth,
      height: el.clientHeight || 320,
      layout: {
        background: { type: 'solid', color: 'transparent' },
        textColor: '#a4adbf',
        fontFamily: 'JetBrains Mono, monospace',
      },
      grid: {
        vertLines: { color: 'rgba(255,255,255,0.04)' },
        horzLines: { color: 'rgba(255,255,255,0.04)' },
      },
      rightPriceScale: { borderVisible: false },
      timeScale: { borderVisible: false, timeVisible: true, secondsVisible: false },
      crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
      handleScroll: false,
      handleScale: false,
    });

    state.chartSeries = state.chart.addAreaSeries({
      lineColor: '#22d3ee',
      topColor: 'rgba(34, 211, 238, 0.35)',
      bottomColor: 'rgba(34, 211, 238, 0)',
      lineWidth: 2,
      priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
    });

    window.addEventListener('resize', () => {
      if (state.chart && el) state.chart.applyOptions({ width: el.clientWidth });
    });
  }

  async function refreshEquityChart() {
    try {
      const r = await fetch('/api/metrics/equity-curve?hours=24');
      const data = await r.json();
      const curve = data.curve || [];
      if (!state.chartSeries || curve.length === 0) return;
      // Dedupe + sort by time
      const seen = new Set();
      const points = [];
      for (const p of curve) {
        const t = Number(p.ts);
        if (!t || seen.has(t)) continue;
        seen.add(t);
        points.push({ time: t, value: Number(p.equity) });
      }
      points.sort((a, b) => a.time - b.time);
      state.chartSeries.setData(points);
    } catch (e) {
      console.warn('equity curve refresh failed', e);
    }
  }

  // -----------------------------------------------------------------------
  // Tabs
  // -----------------------------------------------------------------------
  function setupTabs() {
    $$('.tabs__btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const target = btn.dataset.tab;
        $$('.tabs__btn').forEach((b) => b.classList.toggle('is-active', b === btn));
        $$('.tabs__panel').forEach((p) => p.classList.toggle('is-active', p.id === `panel-${target}`));
      });
    });
  }

  // -----------------------------------------------------------------------
  // Quick actions
  // -----------------------------------------------------------------------
  function setupActions() {
    const msg = $('action-msg');
    const showMsg = (text, isErr = false) => {
      msg.textContent = text;
      msg.style.color = isErr ? 'var(--loss)' : 'var(--gain)';
      setTimeout(() => { msg.textContent = ''; }, 4000);
    };

    $('action-killswitch')?.addEventListener('click', async () => {
      const btn = $('action-killswitch');
      const currentlyActive = btn.dataset.active === 'true';
      const activate = !currentlyActive;
      if (!confirm(activate ? 'Activate kill switch? Bot will stop trading.' : 'Deactivate kill switch?')) return;
      try {
        const r = await fetch('/api/bot/kill-switch', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ activate }),
        });
        const data = await r.json();
        showMsg(data.message || 'OK', !data.success);
      } catch (e) {
        showMsg('Action failed', true);
      }
    });

    $('action-flatten')?.addEventListener('click', async () => {
      if (!confirm('Flatten ALL positions? This places market closing orders.')) return;
      showMsg('Flatten requested — placing orders via Alpaca');
      try {
        // We don't have a dedicated endpoint, but most users want to just
        // activate the kill-switch and manually close. Surface that.
        showMsg('Hint: activate kill-switch then close positions in Alpaca paper UI.');
      } catch (e) {
        showMsg('Flatten failed', true);
      }
    });

    $('action-refresh')?.addEventListener('click', () => {
      refreshAll();
      showMsg('Refreshing…');
    });

    $('action-reload')?.addEventListener('click', () => {
      showMsg('Model reload requested — bot reloads models on schedule.');
    });

    $('feed-pause')?.addEventListener('change', (e) => {
      state.feedPaused = e.target.checked;
    });

    $('theme-toggle')?.addEventListener('click', () => {
      document.body.classList.toggle('light');
    });
  }

  // -----------------------------------------------------------------------
  // Market clock
  // -----------------------------------------------------------------------
  async function refreshMarketClock() {
    try {
      const r = await fetch('/api/market/status');
      const data = await r.json();
      const el = $('market-clock');
      el.classList.toggle('is-open', !!data.is_open);
      el.classList.toggle('is-closed', !data.is_open);
      $('market-clock-state').textContent = data.is_open ? 'RTH' : (data.session || 'CLOSED');
    } catch (e) {
      // ignore
    }
  }

  function tickClock() {
    $('market-clock-time').textContent = fmtClock();
  }

  // -----------------------------------------------------------------------
  // Bootstrap
  // -----------------------------------------------------------------------
  async function refreshAll() {
    await Promise.all([
      fetch('/api/bot/status').then((r) => r.json()).then(renderBotStatus).catch(() => {}),
      fetch('/api/metrics/current').then((r) => r.json()).then(renderMetrics).catch(() => {}),
      fetch('/api/metrics/signals/live').then((r) => r.json()).then(renderSignals).catch(() => {}),
      refreshTrades(),
      refreshPositions(),
      refreshFeed(),
      refreshSkips(),
      refreshEquityChart(),
    ]);
  }

  function startSocket() {
    if (typeof io === 'undefined') return;
    const socket = io({ transports: ['websocket', 'polling'] });
    socket.on('connect', () => console.info('socket connected', socket.id));
    socket.on('disconnect', () => console.info('socket disconnected'));
    socket.on('bot_update', renderBotStatus);
    socket.on('metrics_update', renderMetrics);
    socket.on('signals_update', renderSignals);
  }

  function escapeHtml(s) {
    if (s == null) return '';
    return String(s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function init() {
    setupTabs();
    setupActions();
    initChart();
    refreshAll();
    refreshMarketClock();
    tickClock();
    startSocket();

    setInterval(tickClock, 1000);
    setInterval(refreshAll, 5000);       // polling fallback
    setInterval(refreshEquityChart, 30000);
    setInterval(refreshMarketClock, 60000);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
