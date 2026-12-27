/**
 * outbound.js — Simulated Outbound Call Queue & History
 *
 * ⚠️  ALL CALLS SHOWN HERE ARE SIMULATIONS — no real telephone calls are made.
 *
 * Layout:
 *   Top banner  — always-visible SIMULATED label
 *   Toolbar     — Refresh Queue button, status filter
 *   Queue table — pending items with Simulate button
 *   Call history table — completed simulations with transcript viewer
 */
const PageOutbound = (() => {

  let _selectedCallId = null;

  function render(container) {
    container.innerHTML = `
      <div class="breadcrumb">
        <span>Dashboard</span><span class="breadcrumb-sep">/</span>
        <span>Outbound Calls</span>
      </div>

      <!-- Always-visible simulation notice -->
      <div class="alert alert-warn" style="margin-bottom:16px">
        ⚠️ <strong>SIMULATION MODE</strong> — All calls displayed here are
        AI-generated simulations for demonstration purposes.
        <strong>No real telephone calls are placed to customers.</strong>
      </div>

      <div class="page-header">
        <div>
          <div class="page-title">📲 Outbound Call Simulation</div>
          <div class="page-subtitle">
            Identify no-reply customers · Run AI simulations · View outcomes
          </div>
        </div>
        <div style="display:flex;gap:8px">
          <button class="btn btn-outline btn-sm" id="ob-send-reminders" title="Send 6-hour reminders to pending conversations">
            🔔 Send Reminders
          </button>
          <button class="btn btn-outline btn-sm" id="ob-refresh-queue">
            🔍 Refresh Queue
          </button>
        </div>
      </div>

      <!-- Two-panel layout: queue left, transcript right -->
      <div style="display:grid;grid-template-columns:1fr 440px;gap:16px;
                  height:calc(100vh - 260px);overflow:hidden">

        <!-- Left: Queue + History -->
        <div style="display:flex;flex-direction:column;gap:14px;overflow-y:auto">

          <!-- Queue card -->
          <div class="card">
            <div class="card-header">
              <span class="card-title">📋 Pending Queue</span>
              <span id="ob-queue-count" style="font-size:12px;color:var(--text-muted)"></span>
            </div>
            <div class="table-wrap">
              <table>
                <thead><tr>
                  <th>AWB</th><th>Language</th>
                  <th>First Message (IST)</th><th>⏱ Eligible In</th>
                  <th>Reminder</th><th>Status</th><th>Action</th>
                </tr></thead>
                <tbody id="ob-queue-tbody">${Util.loadingTable(7)}</tbody>
              </table>
            </div>
          </div>

          <!-- History card -->
          <div class="card">
            <div class="card-header">
              <span class="card-title">📞 Simulated Call History</span>
            </div>
            <div class="table-wrap">
              <table>
                <thead><tr>
                  <th>Started (IST)</th><th>AWB</th><th>Language</th>
                  <th>Duration</th><th>Outcome</th>
                </tr></thead>
                <tbody id="ob-history-tbody">${Util.loadingTable(5)}</tbody>
              </table>
            </div>
          </div>
        </div>

        <!-- Right: Transcript viewer -->
        <div class="card" style="overflow-y:auto" id="ob-transcript-panel">
          <div class="chat-no-selection" style="height:100%">
            <div class="icon">📞</div>
            <div class="empty-title">Select a call</div>
            <div class="empty-desc">
              Click a row in the history table to view the simulated call transcript.
            </div>
          </div>
        </div>

      </div>`;

    document.getElementById('ob-refresh-queue')
            .addEventListener('click', _refreshQueue);
    document.getElementById('ob-send-reminders')
            .addEventListener('click', _sendReminders);

    _loadAll();
  }

  // ── Load queue + history ─────────────────────────────────────────
  async function _loadAll() {
    await Promise.all([_loadQueue(), _loadHistory()]);
  }

  async function _loadQueue() {
    const tbody = document.getElementById('ob-queue-tbody');
    if (!tbody) return;
    let items;
    try {
      const r = await fetch('/api/outbound/queue?limit=100');
      if (!r.ok) {
        const txt = await r.text();
        let detail = `HTTP ${r.status}`;
        try { detail = JSON.parse(txt).detail || detail; } catch {}
        throw new Error(detail);
      }
      items = await r.json();
    } catch (e) {
      tbody.innerHTML = `<tr><td colspan="5">
        <div class="alert alert-error" style="margin:10px">${_esc(e.message)}</div>
      </td></tr>`;
      return;
    }

    const count = document.getElementById('ob-queue-count');
    if (count) count.textContent = `${items.length} item${items.length !== 1 ? 's' : ''}`;

    if (!items.length) {
      tbody.innerHTML = Util.emptyTable(7,
        'No pending calls. Click "Refresh Queue" to scan for no-reply conversations.');
      return;
    }

    tbody.innerHTML = items.map(item => {
      const isPending    = item.status === 'pending';
      const isSimulated  = item.status === 'simulated';
      const statusBadge  = {
        pending:   '<span class="badge badge-blue">⏳ Pending</span>',
        simulated: '<span class="badge badge-green">✅ Simulated</span>',
        skipped:   '<span class="badge badge-grey">⏭ Skipped</span>',
        failed:    '<span class="badge badge-red">❌ Failed</span>',
      }[item.status] || `<span class="badge badge-grey">${item.status}</span>`;

      // Countdown to eligibility
      const countdownCell = _countdownCell(item);

      // Reminder badge
      const reminderBadge = item.reminder_sent_at
        ? `<span class="badge badge-green" title="${Util.fmt.dt(item.reminder_sent_at)}">✅ Sent</span>`
        : '<span class="badge badge-grey">Not sent</span>';

      const actionBtn = isPending
        ? `<button class="btn btn-accent btn-sm ob-simulate-btn"
              data-id="${item.id}" title="Run simulated call">
             📞 Simulate
           </button>`
        : (isSimulated
            ? `<button class="btn btn-ghost btn-sm ob-view-btn"
                  data-vcid="${item.voice_call_id}">View</button>`
            : '—');

      return `<tr>
        <td style="font-family:monospace;font-size:11px">${_esc(item.awb)}</td>
        <td>${_langBadge(item.language)}</td>
        <td class="td-muted" style="font-size:11px">${item.first_message_at ? Util.fmt.dt(item.first_message_at) : '—'}</td>
        <td>${countdownCell}</td>
        <td>${reminderBadge}</td>
        <td>${statusBadge}</td>
        <td>${actionBtn}</td>
      </tr>`;
    }).join('');

    // Wire simulate buttons
    tbody.querySelectorAll('.ob-simulate-btn').forEach(btn => {
      btn.addEventListener('click', () => _simulateCall(Number(btn.dataset.id), btn));
    });
    tbody.querySelectorAll('.ob-view-btn').forEach(btn => {
      btn.addEventListener('click', () => _loadTranscriptByVcId(Number(btn.dataset.vcid)));
    });
  }

  async function _loadHistory() {
    const tbody = document.getElementById('ob-history-tbody');
    if (!tbody) return;
    let calls;
    try {
      const r = await fetch('/api/outbound/calls?limit=50');
      if (!r.ok) {
        const txt = await r.text();
        let detail = `HTTP ${r.status}`;
        try { detail = JSON.parse(txt).detail || detail; } catch {}
        throw new Error(detail);
      }
      calls = await r.json();
    } catch (e) {
      tbody.innerHTML = `<tr><td colspan="5">
        <div class="alert alert-error" style="margin:10px">${_esc(e.message)}</div>
      </td></tr>`;
      return;
    }

    if (!calls.length) {
      tbody.innerHTML = Util.emptyTable(5, 'No simulated calls yet.');
      return;
    }

    tbody.innerHTML = calls.map(c => {
      const outcome = _outcomeBadge(c.outcome);
      return `<tr class="ob-hist-row" data-id="${c.id}" style="cursor:pointer">
        <td class="td-muted">${Util.fmt.dt(c.started_at)}</td>
        <td style="font-family:monospace;font-size:11px">${_esc(c.awb || '—')}</td>
        <td>${_langBadge(c.language)}</td>
        <td>${c.duration_seconds != null ? c.duration_seconds + 's' : '—'}</td>
        <td>${outcome}</td>
      </tr>`;
    }).join('');

    tbody.querySelectorAll('.ob-hist-row').forEach(row => {
      row.addEventListener('click', () => {
        tbody.querySelectorAll('.ob-hist-row').forEach(r => r.classList.remove('selected'));
        row.classList.add('selected');
        // Find matching call object
        const call = calls.find(c => String(c.id) === row.dataset.id);
        if (call) _showTranscript(call);
      });
    });
  }

  // ── Countdown cell ───────────────────────────────────────────────
  function _countdownCell(item) {
    if (!item.eligible_after) return '—';
    const eligibleMs = new Date(item.eligible_after).getTime();
    const nowMs      = Date.now();
    const diffMs     = eligibleMs - nowMs;
    if (diffMs <= 0) return '<span class="badge badge-green">✅ Eligible now</span>';
    const h = Math.floor(diffMs / 3_600_000);
    const m = Math.floor((diffMs % 3_600_000) / 60_000);
    return `<span class="badge badge-yellow" title="Eligible after ${Util.fmt.dt(item.eligible_after)}">⏱ ${h}h ${m}m</span>`;
  }

  // ── Send reminders ────────────────────────────────────────────────
  async function _sendReminders() {
    const btn = document.getElementById('ob-send-reminders');
    btn.disabled = true;
    btn.textContent = '⏳ Sending…';
    try {
      const r    = await fetch('/api/outbound/reminders/send', { method: 'POST' });
      const data = await r.json();
      btn.textContent = data.sent > 0 ? `✅ ${data.sent} sent` : '✅ None due';
      await _loadQueue();
    } catch (e) {
      btn.textContent = '❌ Error';
      alert('Error sending reminders: ' + e.message);
    } finally {
      setTimeout(() => { btn.disabled = false; btn.textContent = '🔔 Send Reminders'; }, 2000);
    }
  }

  // ── Refresh queue ────────────────────────────────────────────────
  async function _refreshQueue() {
    const btn = document.getElementById('ob-refresh-queue');
    btn.disabled = true;
    btn.textContent = '⏳ Scanning…';
    try {
      const r = await fetch('/api/outbound/queue/refresh', { method: 'POST' });
      const data = await r.json();
      const added = data.added || 0;
      btn.textContent = added > 0
        ? `✅ ${added} added`
        : '✅ Up to date';
      await _loadQueue();
    } catch (e) {
      btn.textContent = '❌ Error';
      alert('Error refreshing queue: ' + e.message);
    } finally {
      setTimeout(() => {
        btn.disabled = false;
        btn.textContent = '🔍 Refresh Queue';
      }, 2000);
    }
  }

  // ── Simulate a call ──────────────────────────────────────────────
  async function _simulateCall(queueItemId, btn) {
    btn.disabled = true;
    btn.textContent = '⏳ Running…';

    // Show a live progress panel while waiting
    const panel = document.getElementById('ob-transcript-panel');
    panel.innerHTML = `
      <div style="padding:20px">
        <div class="alert alert-warn" style="margin-bottom:12px">
          ⚠️ <strong>SIMULATED CALL IN PROGRESS</strong><br>
          No real telephone call is being made.
        </div>
        <div style="display:flex;align-items:center;gap:10px">
          <div class="spinner"></div>
          <span style="color:var(--text-muted)">AI is generating the simulated conversation…</span>
        </div>
        <div style="margin-top:12px;font-size:12px;color:var(--text-faint)">
          This may take 10–30 seconds depending on the number of turns.
        </div>
      </div>`;

    try {
      const r = await fetch(`/api/outbound/calls/${queueItemId}/simulate`, {
        method: 'POST',
      });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        throw new Error(j.detail || `HTTP ${r.status}`);
      }
      const result = await r.json();
      _showTranscript(result);
      await _loadAll();  // refresh both tables
    } catch (e) {
      panel.innerHTML = `
        <div style="padding:16px">
          <div class="alert alert-error">⚠️ Simulation failed: ${_esc(e.message)}</div>
        </div>`;
      btn.disabled = false;
      btn.textContent = '📞 Simulate';
    }
  }

  // ── Show transcript in right panel ───────────────────────────────
  function _showTranscript(call) {
    const panel = document.getElementById('ob-transcript-panel');
    const transcript = call.transcript || [];
    const duration   = call.duration_seconds != null ? `${call.duration_seconds}s` : '—';

    panel.innerHTML = `
      <div style="display:flex;flex-direction:column;height:100%">
        <!-- Panel header -->
        <div class="card-header" style="flex-shrink:0">
          <div>
            <div style="font-size:13px;font-weight:700">
              📞 ${_esc(call.awb || '—')}
              <span class="badge badge-yellow" style="margin-left:8px;font-size:10px">
                ⚠️ SIMULATED
              </span>
            </div>
            <div style="margin-top:5px;display:flex;gap:8px;flex-wrap:wrap">
              ${_langBadge(call.language)}
              ${_outcomeBadge(call.outcome)}
              <span class="badge badge-grey">⏱ ${duration}</span>
              <span class="badge badge-grey">🤖 TMS: ${_esc(call.tms_action_status || '—')}</span>
            </div>
          </div>
        </div>

        <!-- Simulation disclaimer inside panel -->
        <div class="alert alert-warn" style="
          margin:10px 14px 0;flex-shrink:0;font-size:11px;padding:7px 12px">
          ${_esc(call.simulation_label || '⚠️ SIMULATED CALL — not a real telephone call')}
        </div>

        <!-- Transcript bubbles -->
        <div style="flex:1;overflow-y:auto;padding:12px 14px;
                    display:flex;flex-direction:column;gap:9px" id="ob-bubbles">
          ${transcript.length
            ? transcript.map(t => _bubble(t)).join('')
            : '<div class="empty-state" style="padding:20px"><div class="empty-icon">🎙️</div><div class="empty-desc">No transcript recorded.</div></div>'}
        </div>
      </div>`;

    // Auto-scroll to bottom
    const bubbles = document.getElementById('ob-bubbles');
    if (bubbles) bubbles.scrollTop = bubbles.scrollHeight;
  }

  async function _loadTranscriptByVcId(vcId) {
    if (!vcId) return;
    try {
      const r = await fetch('/api/outbound/calls?limit=200');
      if (!r.ok) return;
      const calls = await r.json();
      const call  = calls.find(c => c.id === vcId);
      if (call) _showTranscript(call);
    } catch {}
  }

  // ── Bubble renderer ──────────────────────────────────────────────
  function _bubble(entry) {
    const isAgent = entry.role === 'agent';
    return `
      <div class="chat-bubble-wrap ${isAgent ? 'agent' : 'customer'}">
        <div class="chat-avatar ${isAgent ? 'agent-av' : 'customer-av'}">
          ${isAgent ? 'AI' : 'C'}
        </div>
        <div>
          <div class="chat-bubble">
            <div class="chat-bubble-role">
              ${isAgent ? 'AI AGENT (SIMULATED)' : 'CUSTOMER (SIMULATED)'}
            </div>
            <div>${_esc(entry.text)}</div>
          </div>
          <div class="chat-ts">${Util.fmt.timeAgo(entry.ts)}</div>
        </div>
      </div>`;
  }

  // ── Badge helpers ────────────────────────────────────────────────
  function _langBadge(lang) {
    const map = { en:'🇬🇧 EN', hi:'🇮🇳 HI', ta:'🇮🇳 TA', hinglish:'🇮🇳 Hinglish' };
    return `<span class="badge badge-purple">${map[lang] || (lang || '—')}</span>`;
  }

  function _outcomeBadge(outcome) {
    const map = {
      reattempt_or_recovery: ['badge-green',  '✅ Reattempt'],
      rto:                   ['badge-yellow', '🔄 RTO'],
      opt_out:               ['badge-red',    '🚫 Opt-out'],
      escalated:             ['badge-red',    '🔴 Escalated'],
      address_update:        ['badge-green',  '📍 Address Fixed'],
      prepaid:               ['badge-green',  '💳 Prepaid'],
      no_outcome:            ['badge-grey',   '—'],
    };
    const [cls, label] = map[outcome] || ['badge-grey', outcome || '—'];
    return `<span class="badge ${cls}">${label}</span>`;
  }

  function _esc(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;')
      .replace(/\n/g, '<br>');
  }

  return { render };
})();
