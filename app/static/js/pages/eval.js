/**
 * eval.js — Evaluation Harness page
 * Calls POST /api/eval/run-harness and GET /api/eval/results/latest
 */
const PageEval = (() => {

  function render(container) {
    container.innerHTML = `
      <div class="breadcrumb"><span>Dashboard</span><span class="breadcrumb-sep">/</span><span>Evaluation</span></div>
      <div class="page-header">
        <div>
          <div class="page-title">📊 AI Evaluation Harness</div>
          <div class="page-subtitle">Measures outcome accuracy against 300 labelled sample conversations</div>
        </div>
        <button class="btn btn-accent btn-sm" id="run-eval-btn">▶ Run Evaluation</button>
      </div>

      <div id="eval-alert"></div>

      <!-- Latest result -->
      <div id="eval-result" style="display:none">
        <div class="stats-grid" id="eval-stats"></div>
        <div class="card" style="margin-top:16px">
          <div class="card-header"><span class="card-title">Breakdown by Action</span></div>
          <div class="card-body" id="eval-breakdown-action"></div>
        </div>
        <div class="card" style="margin-top:16px">
          <div class="card-header"><span class="card-title">Breakdown by Language</span></div>
          <div class="card-body" id="eval-breakdown-lang"></div>
        </div>
      </div>

      <!-- Cost panel — always visible, independent of any eval run -->
      <div class="card" style="margin-top:16px">
        <div class="card-header">
          <span class="card-title">Recovery Costs (₹ INR · <span class="badge badge-yellow">ESTIMATED</span>)</span>
        </div>
        <div class="card-body" id="eval-cost"></div>
      </div>

      <div id="eval-history"></div>`;

    document.getElementById('run-eval-btn').addEventListener('click', _runEval);
    _loadLatest();
    _loadCost();
  }

  async function _runEval() {
    const btn = document.getElementById('run-eval-btn');
    btn.disabled = true; btn.textContent = '⏳ Running…';
    document.getElementById('eval-alert').innerHTML =
      `<div class="alert alert-info">Evaluation started. Results will appear below when complete (usually 5-10 seconds).</div>`;
    try {
      const r = await fetch('/api/eval/run-harness', { method:'POST' });
      if (!r.ok) { const j = await r.json(); throw new Error(j.detail || `HTTP ${r.status}`); }
      // Poll for result
      let attempts = 0;
      while (attempts < 20) {
        await new Promise(res => setTimeout(res, 1500));
        try {
          const latest = await fetch('/api/eval/results/latest').then(r2 => r2.json());
          if (latest.total_samples > 0) {
            _renderResult(latest);
            document.getElementById('eval-alert').innerHTML = '';
            break;
          }
        } catch {}
        attempts++;
      }
    } catch (e) {
      document.getElementById('eval-alert').innerHTML = `<div class="alert alert-error">⚠️ ${e.message}</div>`;
    } finally {
      btn.disabled = false; btn.textContent = '▶ Run Evaluation';
    }
  }

  async function _loadLatest() {
    try {
      const r = await fetch('/api/eval/results/latest');
      if (r.status === 404) return;
      const data = await r.json();
      _renderResult(data);
    } catch {}
  }

  function _renderResult(d) {
    const wrap = document.getElementById('eval-result');
    wrap.style.display = '';

    // Stats cards
    document.getElementById('eval-stats').innerHTML = `
      <div class="stat-card blue">
        <div class="stat-label"><span class="stat-icon">📄</span> Total Samples</div>
        <div class="stat-value">${d.total_samples}</div>
        <div class="stat-sub">Run: ${Util.fmt.dt(d.run_at)}</div>
      </div>
      <div class="stat-card green">
        <div class="stat-label"><span class="stat-icon">✅</span> Correct Predictions</div>
        <div class="stat-value">${d.correct}</div>
        <div class="stat-sub">Heuristic classifier</div>
      </div>
      <div class="stat-card purple">
        <div class="stat-label"><span class="stat-icon">🎯</span> Accuracy</div>
        <div class="stat-value">${d.accuracy_pct}%</div>
        <div class="stat-sub">${d.incorrect} incorrect · ${d.skipped} skipped</div>
      </div>
      <div class="stat-card yellow">
        <div class="stat-label"><span class="stat-icon">❌</span> Incorrect</div>
        <div class="stat-value">${d.incorrect}</div>
        <div class="stat-sub">Out of ${d.total_samples - d.skipped} scored</div>
      </div>`;

    // Action breakdown
    const bd = d.breakdown || {};
    const byAction = bd.by_action || {};
    document.getElementById('eval-breakdown-action').innerHTML = Object.entries(byAction).map(([action, counts]) => {
      const total   = (counts.correct||0) + (counts.incorrect||0);
      const acc     = total > 0 ? Math.round((counts.correct||0) / total * 100) : 0;
      const barW    = acc;
      return `<div style="margin-bottom:12px">
        <div style="display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px">
          <span>${action}</span>
          <span style="color:var(--text-muted)">${counts.correct||0}/${total} (${acc}%)</span>
        </div>
        <div style="background:var(--border);border-radius:4px;height:6px">
          <div style="width:${barW}%;background:var(--green);border-radius:4px;height:100%;transition:width .4s"></div>
        </div>
      </div>`;
    }).join('') || '<div class="empty-state" style="padding:12px">No breakdown data yet.</div>';

    // Language breakdown
    const byLang = bd.by_language || {};
    document.getElementById('eval-breakdown-lang').innerHTML = Object.entries(byLang).map(([lang, counts]) => {
      const total = (counts.correct||0) + (counts.incorrect||0);
      const acc   = total > 0 ? Math.round((counts.correct||0) / total * 100) : 0;
      return `<div style="margin-bottom:12px">
        <div style="display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px">
          <span>${lang}</span>
          <span style="color:var(--text-muted)">${counts.correct||0}/${total} (${acc}%)</span>
        </div>
        <div style="background:var(--border);border-radius:4px;height:6px">
          <div style="width:${acc}%;background:var(--accent);border-radius:4px;height:100%;transition:width .4s"></div>
        </div>
      </div>`;
    }).join('') || '<div class="empty-state" style="padding:12px">No breakdown data yet.</div>';

    // Cost section — loaded from metrics
    _loadCost();
  }

  async function _loadCost() {
    const costEl = document.getElementById('eval-cost');
    if (!costEl) return;
    try {
      const a = await fetch('/api/dashboard/analytics').then(r => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      });
      const c   = a.cost_inr || {};
      const fmt = (v) => (v == null ? '—' : `₹${Number(v).toFixed(2)}`);
      costEl.innerHTML = `
        <div class="detail-row">
          <span class="detail-key">Total AI Evaluation Cost <span class="badge badge-yellow" style="margin-left:4px">ESTIMATED</span></span>
          <span class="detail-val">${fmt(c.total_ai_cost_inr)}</span>
        </div>
        <div class="detail-row">
          <span class="detail-key">Outbound Calling Cost (simulated)</span>
          <span class="detail-val">${fmt(c.outbound_call_cost_inr)} <span style="font-size:11px;color:var(--text-faint)">(${a.outbound?.simulated_calls ?? 0} simulated calls)</span></span>
        </div>
        <div class="detail-row">
          <span class="detail-key">Other Recovery Operation Cost</span>
          <span class="detail-val">${fmt(c.ops_cost_inr)}</span>
        </div>
        <div class="detail-row">
          <span class="detail-key">Total Recovery Operation Cost</span>
          <span class="detail-val"><strong>${fmt(c.total_recovery_cost_inr)}</strong></span>
        </div>
        <div class="detail-row">
          <span class="detail-key">Successfully Rescued Shipments</span>
          <span class="detail-val">${c.rescued_shipments ?? 0}</span>
        </div>
        <div class="detail-row">
          <span class="detail-key">Cost per Rescued Shipment</span>
          <span class="detail-val">${c.cost_per_rescued_inr == null ? 'N/A' : fmt(c.cost_per_rescued_inr)}</span>
        </div>
        <div class="detail-row">
          <span class="detail-key">Average AI Cost per Conversation</span>
          <span class="detail-val">${c.avg_ai_cost_per_conversation_inr == null ? 'N/A' : fmt(c.avg_ai_cost_per_conversation_inr)}</span>
        </div>
        <div class="alert alert-info" style="margin-top:10px;font-size:12px">
          ℹ️ All amounts are ESTIMATES computed from recorded Gemini token usage,
          simulated-call count, and per-conversation ops overhead.
          Exchange rate ₹${(c.usd_to_inr ?? 84)}/USD (configurable via USD_TO_INR).
          No real telephone calls are placed or billed.
        </div>`;
    } catch (e) {
      costEl.innerHTML = `<div class="alert alert-error">${e.message}</div>`;
    }
  }

  return { render };
})();
