/**
 * analytics.js — Analytics & Reports page
 * Renders GET /api/dashboard/analytics:
 *   totals · language-wise · reason-wise · status · daily trend · outbound · ₹ costs
 */
const PageAnalytics = (() => {

  function render(container) {
    container.innerHTML = `
      <div class="breadcrumb"><span>Dashboard</span><span class="breadcrumb-sep">/</span><span>Analytics &amp; Reports</span></div>
      <div class="page-header">
        <div>
          <div class="page-title">📈 Analytics &amp; Reports</div>
          <div class="page-subtitle">Delivery performance, NDR breakdown, recovery success rate and language statistics</div>
        </div>
        <button class="btn btn-outline btn-sm" id="an-refresh">🔄 Refresh</button>
      </div>

      <div id="an-stats" class="stats-grid">
        ${['blue','purple','green','yellow'].map(c => `
          <div class="stat-card ${c}">
            <div class="stat-label"><span class="stat-icon">⏳</span> Loading…</div>
            <div class="stat-value" style="font-size:20px;color:var(--text-faint)">—</div>
          </div>`).join('')}
      </div>

      <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:4px">
        <div class="card">
          <div class="card-header"><span class="card-title">🌐 Language-wise Statistics</span></div>
          <div class="card-body" id="an-language"></div>
        </div>
        <div class="card">
          <div class="card-header"><span class="card-title">💥 NDR Failure-Reason Analysis</span></div>
          <div class="card-body" id="an-reason"></div>
        </div>
      </div>

      <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:16px">
        <div class="card">
          <div class="card-header"><span class="card-title">📅 Recovery Trend (conversations per day)</span></div>
          <div class="card-body" id="an-trend"></div>
        </div>
        <div class="card">
          <div class="card-header"><span class="card-title">📲 Outbound Call Eligibility &amp; Status</span></div>
          <div class="card-body" id="an-outbound"></div>
        </div>
      </div>

      <div class="card" style="margin-top:16px">
        <div class="card-header">
          <span class="card-title">💰 Recovery Cost Summary (₹ INR · <span class="badge badge-yellow">ESTIMATED</span>)</span>
        </div>
        <div class="card-body" id="an-cost"></div>
      </div>`;

    document.getElementById('an-refresh').addEventListener('click', _load);
    _load();
  }

  async function _load() {
    let data;
    try {
      const r = await fetch('/api/dashboard/analytics');
      if (!r.ok) {
        const txt = await r.text();
        let detail = `HTTP ${r.status}`;
        try { detail = JSON.parse(txt).detail || detail; } catch {}
        throw new Error(detail);
      }
      data = await r.json();
    } catch (e) {
      document.getElementById('an-stats').innerHTML =
        `<div class="alert alert-error" style="grid-column:1/-1">${_esc(e.message)}</div>`;
      return;
    }

    const t = data.totals || {};

    document.getElementById('an-stats').innerHTML = `
      <div class="stat-card blue">
        <div class="stat-label"><span class="stat-icon">📦</span> Total Shipments (conversations)</div>
        <div class="stat-value">${t.conversations ?? 0}</div>
        <div class="stat-sub">All tracked NDR recovery records</div>
      </div>
      <div class="stat-card green">
        <div class="stat-label"><span class="stat-icon">✅</span> Successful Recoveries</div>
        <div class="stat-value">${t.resolved ?? 0}</div>
        <div class="stat-sub">Rescue rate ${t.rescue_rate_pct ?? 0}%</div>
      </div>
      <div class="stat-card purple">
        <div class="stat-label"><span class="stat-icon">🚫</span> NDR · RTO · Opt-outs</div>
        <div class="stat-value">${(t.rto ?? 0) + (t.opted_out ?? 0)}</div>
        <div class="stat-sub">RTO ${t.rto ?? 0} · Opt-out ${t.opted_out ?? 0}</div>
      </div>
      <div class="stat-card yellow">
        <div class="stat-label"><span class="stat-icon">⏳</span> Pending Customer Responses</div>
        <div class="stat-value">${(t.no_reply ?? 0) + (t.open ?? 0)}</div>
        <div class="stat-sub">No-reply ${t.no_reply ?? 0} · Open ${t.open ?? 0}</div>
      </div>`;

    // Language-wise
    const byLang = data.by_language || {};
    const langMax = Math.max(1, ...Object.values(byLang).map(v => v.total || 0));
    const langNames = { en:'English', hi:'Hindi', hinglish:'Hinglish', ta:'Tamil', unknown:'Unknown' };
    document.getElementById('an-language').innerHTML = Object.entries(byLang).map(([lang, v]) => `
      <div style="margin-bottom:12px">
        <div style="display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px">
          <span>${langNames[lang] || lang}</span>
          <span style="color:var(--text-muted)">${v.total} total · ${v.resolved} recovered · ${v.rto} RTO</span>
        </div>
        <div style="background:var(--border);border-radius:4px;height:6px">
          <div style="width:${Math.round((v.total / langMax) * 100)}%;background:var(--accent);border-radius:4px;height:100%"></div>
        </div>
      </div>`).join('') || '<div class="empty-state" style="padding:12px">No data yet.</div>';

    // Reason-wise
    const byReason = data.by_reason || {};
    const reasonMax = Math.max(1, ...Object.values(byReason).map(v => v.total || 0));
    document.getElementById('an-reason').innerHTML = Object.entries(byReason).map(([reason, v]) => {
      const rescue = v.total ? Math.round((v.resolved || 0) / v.total * 100) : 0;
      return `<div style="margin-bottom:12px">
        <div style="display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px">
          <span>${Util.reasonChip(reason === 'UNKNOWN' ? '' : reason)}</span>
          <span style="color:var(--text-muted)">${v.total} NDR · ${rescue}% recovered</span>
        </div>
        <div style="background:var(--border);border-radius:4px;height:6px">
          <div style="width:${Math.round((v.total / reasonMax) * 100)}%;background:var(--purple);border-radius:4px;height:100%"></div>
        </div>
      </div>`;
    }).join('') || '<div class="empty-state" style="padding:12px">No data yet.</div>';

    // Daily trend (simple CSS bar chart)
    const daily = data.daily || [];
    const dMax = Math.max(1, ...daily.map(d => d.created || 0));
    document.getElementById('an-trend').innerHTML = daily.length ? `
      <div style="display:flex;align-items:flex-end;gap:6px;height:140px">
        ${daily.slice(-14).map(d => `
          <div style="flex:1;display:flex;flex-direction:column;align-items:center;gap:4px;height:100%;justify-content:flex-end">
            <span style="font-size:10px;color:var(--text-muted)">${d.created}</span>
            <div title="${d.date}: ${d.created} conversations, ${d.resolved} recovered"
                 style="width:100%;background:var(--accent);border-radius:4px 4px 0 0;
                        height:${Math.max(6, Math.round((d.created / dMax) * 100))}%"></div>
            <span style="font-size:9px;color:var(--text-faint)">${d.date.slice(5)}</span>
          </div>`).join('')}
      </div>` : '<div class="empty-state" style="padding:12px">No conversations recorded yet.</div>';

    // Outbound
    const ob = data.outbound || {};
    document.getElementById('an-outbound').innerHTML = `
      <div class="detail-row"><span class="detail-key">Queue — pending 12-hour timers</span><span class="badge badge-blue">${ob.queue_pending ?? 0}</span></div>
      <div class="detail-row"><span class="detail-key">Eligible for outbound call now</span><span class="badge badge-green">${ob.queue_eligible ?? 0}</span></div>
      <div class="detail-row"><span class="detail-key">Simulated calls completed</span><span class="badge badge-purple">${ob.simulated_calls ?? 0}</span></div>
      <div class="alert alert-info" style="margin-top:10px;font-size:12px">
        Outbound calls are SIMULATIONS only — no real telephone calls are placed.
      </div>`;

    // Cost summary in ₹
    const c = data.cost_inr || {};
    const fmt = (v) => (v == null ? '—' : `₹${Number(v).toFixed(2)}`);
    document.getElementById('an-cost').innerHTML = `
      <div class="detail-row"><span class="detail-key">Total AI Cost</span><span class="detail-val">${fmt(c.total_ai_cost_inr)}</span></div>
      <div class="detail-row"><span class="detail-key">Outbound Calling Cost (simulated)</span><span class="detail-val">${fmt(c.outbound_call_cost_inr)}</span></div>
      <div class="detail-row"><span class="detail-key">Other Recovery Operation Cost</span><span class="detail-val">${fmt(c.ops_cost_inr)}</span></div>
      <div class="detail-row"><span class="detail-key">Total Recovery Operation Cost</span><span class="detail-val"><strong>${fmt(c.total_recovery_cost_inr)}</strong></span></div>
      <div class="detail-row"><span class="detail-key">Successfully Rescued Shipments</span><span class="detail-val">${c.rescued_shipments ?? 0}</span></div>
      <div class="detail-row"><span class="detail-key">Cost per Rescued Shipment</span><span class="detail-val">${c.cost_per_rescued_inr == null ? '— (no rescued shipments yet)' : fmt(c.cost_per_rescued_inr)}</span></div>
      <div class="detail-row"><span class="detail-key">Average AI Cost per Conversation</span><span class="detail-val">${fmt(c.avg_ai_cost_per_conversation_inr)}</span></div>
      <div class="alert alert-info" style="margin-top:10px;font-size:12px">
        All figures are ESTIMATED from token usage and simulated-call counts · ₹${c.usd_to_inr ?? 84}/USD.
      </div>`;
  }

  function _esc(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  return { render };
})();
