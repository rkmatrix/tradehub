/**
 * Trading Universe panel — add / list / halt / remove / apply.
 * Talks to: GET /api/tickers, POST /api/tickers/{add,remove,halt,resume},
 *           POST /api/bot/restart, GET /api/market/quote/<sym>.
 *
 * "Apply (Restart Bot)" stops the python process; the detached wrapper
 * (run_bot_detached.bat) auto-relaunches in ~30s, and the bot then merges
 * data/ticker_config.json into its symbol universe (runner change).
 */

const tickersUI = (() => {
  const $form    = document.getElementById('tickers-add-form');
  const $input   = document.getElementById('tickers-add-input');
  const $addBtn  = document.getElementById('tickers-add-btn');
  const $msg     = document.getElementById('tickers-msg');
  const $list    = document.getElementById('ticker-list');
  const $count   = document.getElementById('tickers-count');
  const $refresh = document.getElementById('tickers-refresh-btn');
  const $apply   = document.getElementById('tickers-apply-btn');

  if (!$form || !$list) return null;          // panel not mounted on this page

  let lastTickers = [];

  function setMsg(text, level) {
    $msg.textContent = text || '';
    $msg.className = 'tickers-msg' + (level ? ' ' + level : '');
    if (text) setTimeout(() => { if ($msg.textContent === text) setMsg(''); }, 5000);
  }

  function fmtPrice(p) {
    if (p == null || isNaN(p)) return '—';
    return '$' + Number(p).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function fmtPct(v) {
    if (v == null || isNaN(v)) return '';
    const s = v >= 0 ? '+' : '';
    return `${s}${Number(v).toFixed(2)}%`;
  }

  function renderList(tickers) {
    lastTickers = tickers || [];
    $count.textContent = lastTickers.length;
    if (!lastTickers.length) {
      $list.innerHTML = '<li class="tickers-empty">No dashboard tickers. Bot uses its static universe only.</li>';
      return;
    }
    $list.innerHTML = lastTickers.map(t => {
      const sym = (t.symbol || '').toUpperCase();
      const price = fmtPrice(t.current_price ?? t.price);
      const chg = t.change_percent ?? t.change;
      const chgCls = (chg ?? 0) >= 0 ? 'gain' : 'loss';
      const chgStr = (chg != null && !isNaN(chg)) ? fmtPct(chg) : '';
      const halted = t.halted ? 'true' : 'false';
      const haltLabel = t.halted ? '▶' : '⏸';
      const haltTitle = t.halted ? 'Resume trading' : 'Halt trading';
      const haltAction = t.halted ? 'resume' : 'halt';
      return `<li class="ticker-row" data-halted="${halted}">
        <span class="ticker-row__sym">${sym}</span>
        <span class="ticker-row__price">${price} <span class="${chgCls}">${chgStr}</span></span>
        <span class="ticker-row__actions">
          <button class="ticker-row__btn" data-sym="${sym}" data-action="${haltAction}" title="${haltTitle}">${haltLabel}</button>
          <button class="ticker-row__btn ticker-row__btn--danger" data-sym="${sym}" data-action="remove" title="Remove">✕</button>
        </span>
      </li>`;
    }).join('');
  }

  async function loadTickers() {
    try {
      const r = await fetch('/api/tickers');
      const data = await r.json();
      renderList(data.tickers || []);
    } catch (err) {
      console.error('loadTickers failed', err);
      setMsg('Failed to load tickers', 'loss');
    }
  }

  async function addTicker(symbol) {
    symbol = (symbol || '').toUpperCase().trim();
    if (!symbol) return;
    $addBtn.disabled = true;
    setMsg(`Validating ${symbol}…`);
    try {
      const r = await fetch('/api/tickers/add', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ symbol }),
      });
      const data = await r.json();
      if (data.success) {
        $input.value = '';
        setMsg(`${symbol} added — click Apply to make the bot pick it up.`, 'gain');
        await loadTickers();
      } else {
        setMsg(data.message || `Add failed for ${symbol}`, 'loss');
      }
    } catch (err) {
      console.error(err);
      setMsg('Network error adding ticker', 'loss');
    } finally {
      $addBtn.disabled = false;
    }
  }

  async function doAction(symbol, action) {
    const endpointMap = { halt: '/api/tickers/halt', resume: '/api/tickers/resume', remove: '/api/tickers/remove' };
    const ep = endpointMap[action];
    if (!ep) return;
    try {
      const r = await fetch(ep, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ symbol }),
      });
      const data = await r.json();
      if (data.success) {
        setMsg(data.message || `${symbol} ${action} ok`, 'gain');
        await loadTickers();
      } else {
        setMsg(data.message || `${action} failed`, 'loss');
      }
    } catch (err) {
      console.error(err);
      setMsg('Network error', 'loss');
    }
  }

  async function restartBot() {
    if (!confirm('Restart bot to apply ticker changes?\n\nBot stops, detached wrapper auto-relaunches in ~30s.')) return;
    $apply.disabled = true;
    setMsg('Stopping bot…', 'warn');
    try {
      const r = await fetch('/api/bot/restart', { method: 'POST' });
      const data = await r.json();
      if (data.success || data.status === 'stopped' || data.note) {
        setMsg(data.note || 'Bot stopping. Wrapper will relaunch in ~30s.', 'gain');
      } else {
        setMsg(data.message || 'Restart returned an unclear response', 'warn');
      }
    } catch (err) {
      console.error(err);
      setMsg('Network error restarting bot', 'loss');
    } finally {
      setTimeout(() => { $apply.disabled = false; }, 35000);
    }
  }

  // Wiring
  $form.addEventListener('submit', (e) => {
    e.preventDefault();
    addTicker($input.value);
  });
  $list.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-action]');
    if (!btn) return;
    const sym = btn.dataset.sym;
    const action = btn.dataset.action;
    if (action === 'remove') {
      if (!confirm(`Remove ${sym} from the dashboard universe?\n\nThis does NOT close any open position; it only stops the bot from trading it after the next restart.`)) return;
    }
    doAction(sym, action);
  });
  $refresh.addEventListener('click', loadTickers);
  $apply.addEventListener('click', restartBot);

  // Initial load + periodic refresh of quotes
  loadTickers();
  setInterval(loadTickers, 15000);
  return { loadTickers, addTicker, doAction, restartBot };
})();
