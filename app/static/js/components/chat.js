/**
 * chat.js — Live AI Agent Chat & Recovery Panel  (Phase 4 complete)
 *
 * Public API:
 *   Chat.renderEmpty(container)            — placeholder when nothing selected
 *   Chat.renderConversation(container, id) — load existing conversation by DB id
 *   Chat.startFromAwb(container, awb, meta)— start OR load conversation for an AWB
 *
 * Key design decisions:
 * - Conversation creation uses the server-side proxy (POST /api/dashboard/conversations/start).
 *   The TMS API key never touches the browser.
 * - After creation the component stores the conversation ID in-memory and reuses it
 *   for all subsequent sendMessage calls — multiple messages stay in one conversation.
 * - On send: customer bubble is appended optimistically, typing indicator shown,
 *   then AI reply appended. The textarea is re-enabled only after the response.
 * - Duplicate submission prevented by disabling input during the pending request.
 * - Messages scroll to bottom automatically after every append.
 * - All HTML inserted via textContent / setAttribute where possible; _escHtml()
 *   is applied to any user-supplied content set via innerHTML.
 */

const Chat = (() => {

  // ── Render the no-selection placeholder ─────────
  function renderEmpty(container) {
    container.innerHTML = `
      <div class="chat-no-selection">
        <div class="icon">💬</div>
        <div class="empty-title">No conversation selected</div>
        <div class="empty-desc">
          Select a row from the queue to view the conversation,
          or click a shipment and press <strong>Start AI Chat</strong>.
        </div>
      </div>`;
  }

  // ── Load an existing conversation by its DB UUID ─
  async function renderConversation(container, convId) {
    _setLoading(container);
    let detail;
    try {
      detail = await API.getConversation(convId);
    } catch (err) {
      container.innerHTML = `<div class="alert alert-error" style="margin:16px">${_escHtml(err.message)}</div>`;
      return;
    }
    _renderPanel(container, detail);
  }

  // ── Start OR resume a conversation for a TMS AWB ─
  // meta = { awb, brand, reason_code, customer_name, city }  (all optional except awb)
  async function startFromAwb(container, awb, meta = {}) {
    _setLoading(container, `Starting AI recovery chat for ${awb}…`);

    let result;
    try {
      result = await API.startConversationForAwb(awb);
    } catch (err) {
      container.innerHTML = `
        <div style="padding:16px">
          <div class="alert alert-error">
            ⚠️ Could not start conversation: ${_escHtml(err.message)}
          </div>
          <div style="margin-top:12px;font-size:12px;color:var(--text-muted)">
            Make sure the backend is running and <code>TMS_API_KEY</code> is set.
          </div>
        </div>`;
      return;
    }

    // Load the full conversation from the dashboard read endpoint
    // (which includes messages, actions, ndr_snapshot, status)
    await renderConversation(container, result.conversation_id);
  }

  // ── Internal: loading state ──────────────────────
  function _setLoading(container, msg = 'Loading…') {
    container.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:center;
                  height:100%;flex-direction:column;gap:12px">
        <div class="spinner spinner-lg"></div>
        <span style="color:var(--text-muted);font-size:13px">${_escHtml(msg)}</span>
      </div>`;
  }

  // ── Build the full panel HTML ────────────────────
  function _renderPanel(container, detail) {
    const snap         = detail.ndr_snapshot || {};
    const customerName = snap.customer?.name || 'Customer';
    const awb          = detail.awb || '';
    const brand        = detail.brand || '—';

    container.innerHTML = `
      <div class="chat-panel" style="height:100%;display:flex;flex-direction:column">

        <!-- ── Header ── -->
        <div class="chat-panel-header" style="flex-shrink:0">
          <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:8px">
            <div>
              <h3 style="font-size:13px;font-weight:700;margin-bottom:6px">
                🤖 Live AI Agent Chat &amp; Recovery
              </h3>
              <div class="chat-meta">
                <div class="chat-meta-item">
                  <span>👤</span><strong>${_escHtml(customerName)}</strong>
                </div>
                <div class="chat-meta-item">📦 ${_escHtml(awb)}</div>
                <div class="chat-meta-item">🏷️ ${_escHtml(brand)}</div>
                <div class="chat-meta-item">${Util.reasonChip(detail.reason_code)}</div>
                <div class="chat-meta-item">${Util.statusBadge(detail.status)}</div>
              </div>
            </div>
            ${!detail.escalated
              ? `<button class="btn btn-sm btn-outline" id="chat-escalate-btn" style="flex-shrink:0">
                   🔴 Take Over
                 </button>`
              : `<span class="badge badge-red" style="flex-shrink:0">👤 Human</span>`}
          </div>
        </div>

        <!-- ── Messages ── -->
        <div class="chat-messages" id="chat-messages" style="flex:1;overflow-y:auto"></div>

        <!-- ── Typing indicator ── -->
        <div class="chat-typing" id="chat-typing" style="display:none;flex-shrink:0">
          <div class="typing-dots">
            <span></span><span></span><span></span>
          </div>
          <span>AI is thinking…</span>
        </div>

        <!-- ── Error banner ── -->
        <div id="chat-error" style="display:none;flex-shrink:0"></div>

        <!-- ── Input or status banner ── -->
        ${detail.opted_out
          ? `<div class="alert alert-warn"
                  style="margin:10px 12px;flex-shrink:0;font-size:12px">
               🚫 Customer opted out. No further messages.
             </div>`
          : detail.escalated
          ? `<div class="alert alert-info"
                  style="margin:10px 12px;flex-shrink:0;font-size:12px">
               👤 Conversation escalated to ops team. AI is paused.
             </div>`
          : `<div class="chat-input-row" style="flex-shrink:0">
               <textarea id="chat-input" rows="1"
                 placeholder="Type a customer message… (Enter to send)"></textarea>
               <button class="chat-send-btn" id="chat-send-btn" title="Send (Enter)">➤</button>
             </div>`}

        <!-- ── Action buttons ── -->
        <div class="chat-actions" style="flex-shrink:0">
          <button class="action-btn approve" id="btn-reattempt">
            ✅ Re-attempt Details
          </button>
          <button class="action-btn" id="btn-address">
            📍 Address on File
          </button>
          <button class="action-btn" id="btn-transcript">
            📋 Call Transcript
          </button>
          <button class="action-btn takeover" id="btn-takeover">
            👤 Take Over Chat
          </button>
        </div>

      </div>`;

    _populateMessages(detail.messages || []);
    _wireEvents(container, detail);
  }

  // ── Populate the message list ────────────────────
  function _populateMessages(messages) {
    const box = document.getElementById('chat-messages');
    if (!box) return;
    box.innerHTML = '';
    if (!messages.length) {
      box.innerHTML = `
        <div class="empty-state" style="padding:20px">
          <div class="empty-icon">💬</div>
          <div class="empty-desc">No messages yet. Type a message below to begin.</div>
        </div>`;
      return;
    }
    messages.forEach(m => box.appendChild(_msgBubble(m)));
    box.scrollTop = box.scrollHeight;
  }

  // ── Build a single chat bubble ───────────────────
  function _msgBubble(m) {
    const isAgent = m.role === 'agent';
    const wrap    = document.createElement('div');
    wrap.className = `chat-bubble-wrap ${isAgent ? 'agent' : 'customer'}`;

    const roleLabel = isAgent ? 'AI AGENT' : 'CUSTOMER';
    const avatarCls = isAgent ? 'agent-av' : 'customer-av';
    const avatarTxt = isAgent ? 'AI' : 'C';

    wrap.innerHTML = `
      <div class="chat-avatar ${avatarCls}">${avatarTxt}</div>
      <div>
        <div class="chat-bubble">
          <div class="chat-bubble-role">${roleLabel}</div>
          <div>${_escHtml(m.text)}</div>
        </div>
        <div class="chat-ts">${Util.fmt.timeAgo(m.created_at)}</div>
      </div>`;
    return wrap;
  }

  // ── Append a single new bubble and scroll ────────
  function _appendMessage(m) {
    const box = document.getElementById('chat-messages');
    if (!box) return;
    const empty = box.querySelector('.empty-state');
    if (empty) empty.remove();
    box.appendChild(_msgBubble(m));
    box.scrollTop = box.scrollHeight;
  }

  // ── Wire all event listeners ─────────────────────
  function _wireEvents(container, detail) {
    const input   = document.getElementById('chat-input');
    const sendBtn = document.getElementById('chat-send-btn');

    // ── Send message ──
    if (input && sendBtn) {
      const send = async () => {
        const text = input.value.trim();
        if (!text) return;

        // Prevent duplicate sends
        input.value   = '';
        input.disabled  = true;
        sendBtn.disabled = true;

        // Optimistic customer bubble
        _appendMessage({ role: 'customer', text, created_at: new Date().toISOString() });

        // Show typing indicator
        const typing = document.getElementById('chat-typing');
        if (typing) typing.style.display = '';

        // Hide previous error
        const errDiv = document.getElementById('chat-error');
        if (errDiv) errDiv.style.display = 'none';

        try {
          const resp = await API.sendMessage(detail.id, text);
          if (typing) typing.style.display = 'none';

          if (resp.messages && resp.messages.length) {
            resp.messages.forEach(m2 => _appendMessage({
              role: 'agent',
              text: m2.text,
              created_at: new Date().toISOString(),
            }));
          } else {
            // Empty messages = opted-out or conversation ended
            _appendMessage({
              role: 'agent',
              text: '(No further messages — conversation has ended or customer has opted out.)',
              created_at: new Date().toISOString(),
            });
          }
        } catch (err) {
          if (typing) typing.style.display = 'none';
          if (errDiv) {
            errDiv.innerHTML = `
              <div class="alert alert-error" style="margin:0 12px 8px;font-size:12px">
                ⚠️ ${_escHtml(err.message)}
                <button onclick="document.getElementById('chat-error').style.display='none'"
                        style="float:right;background:none;border:none;cursor:pointer;font-size:14px">✕</button>
              </div>`;
            errDiv.style.display = '';
          }
        } finally {
          input.disabled   = false;
          sendBtn.disabled = false;
          input.focus();
          // Reset auto-height
          input.style.height = '';
        }
      };

      sendBtn.addEventListener('click', send);
      input.addEventListener('keydown', e => {
        if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
      });
      input.addEventListener('input', () => {
        input.style.height = 'auto';
        input.style.height = Math.min(input.scrollHeight, 100) + 'px';
      });
    }

    // ── Escalate / Take Over ──
    const _doEscalate = async () => {
      if (!Util.confirm('Hand this conversation to the ops team? AI replies will stop.')) return;
      try {
        await API.escalateConversation(detail.id);
        await renderConversation(container, detail.id);
      } catch (err) { alert('Error: ' + err.message); }
    };
    document.getElementById('chat-escalate-btn')?.addEventListener('click', _doEscalate);
    document.getElementById('btn-takeover')?.addEventListener('click', _doEscalate);

    // ── Re-attempt details modal ──
    document.getElementById('btn-reattempt')?.addEventListener('click', () => {
      const last = (detail.actions || [])
        .filter(a => a.action_type === 'reattempt')
        .slice(-1)[0];

      if (!last) {
        Util.showModal(`
          <div class="modal">
            <div class="modal-header">
              <span class="modal-title">✅ Re-attempt</span>
              <button class="modal-close" onclick="Util.closeModal()">✕</button>
            </div>
            <div class="modal-body">
              <div class="alert alert-info">
                No re-attempt has been scheduled yet for this shipment.<br><br>
                Send a message like <em>"Please deliver tomorrow morning"</em> in the chat.
                The AI will confirm the date and slot with the customer, then update the TMS.
              </div>
            </div>
            <div class="modal-footer">
              <button class="btn btn-outline" onclick="Util.closeModal()">Close</button>
            </div>
          </div>`);
        return;
      }

      const p = last.payload || {};
      const statusBadge = {
        success: '<span class="badge badge-green">✅ Success</span>',
        failed:  '<span class="badge badge-red">❌ Failed</span>',
        uncertain:'<span class="badge badge-yellow">⚠️ Uncertain</span>',
        pending: '<span class="badge badge-grey">⏳ Pending</span>',
      }[last.status] || `<span class="badge badge-grey">${last.status}</span>`;

      Util.showModal(`
        <div class="modal">
          <div class="modal-header">
            <span class="modal-title">✅ Re-attempt Details</span>
            <button class="modal-close" onclick="Util.closeModal()">✕</button>
          </div>
          <div class="modal-body">
            <div class="detail-row">
              <span class="detail-key">Date</span>
              <span class="detail-val">${_escHtml(p.date || '—')}</span>
            </div>
            <div class="detail-row">
              <span class="detail-key">Slot</span>
              <span class="detail-val">${_escHtml(p.slot || '—')}</span>
            </div>
            <div class="detail-row">
              <span class="detail-key">TMS Status</span>
              <span class="detail-val">${statusBadge}</span>
            </div>
            <div class="detail-row">
              <span class="detail-key">Recorded</span>
              <span class="detail-val">${Util.fmt.dt(last.created_at)}</span>
            </div>
            ${last.notes
              ? `<div class="alert alert-warn" style="margin-top:10px;font-size:12px">
                   ⚠️ ${_escHtml(last.notes)}
                 </div>`
              : ''}
            <div class="alert alert-info" style="margin-top:10px;font-size:12px">
              ℹ️ Re-attempt actions are executed automatically by the AI after customer
              confirmation via the documented TMS endpoint. Manual override is disabled
              to prevent double-booking (Idempotency-Key enforced).
            </div>
          </div>
          <div class="modal-footer">
            <button class="btn btn-outline" onclick="Util.closeModal()">Close</button>
          </div>
        </div>`);
    });

    // ── Address on file modal ──
    document.getElementById('btn-address')?.addEventListener('click', () => {
      const snap = detail.ndr_snapshot || {};
      const addr = snap.address || {};
      // Find last address update action if any
      const lastAddr = (detail.actions || [])
        .filter(a => a.action_type === 'address_update')
        .slice(-1)[0];

      Util.showModal(`
        <div class="modal">
          <div class="modal-header">
            <span class="modal-title">📍 Address Information</span>
            <button class="modal-close" onclick="Util.closeModal()">✕</button>
          </div>
          <div class="modal-body">
            <div style="font-size:11px;font-weight:700;color:var(--text-muted);
                        text-transform:uppercase;letter-spacing:.4px;margin-bottom:8px">
              Original Address (from TMS)
            </div>
            <div class="detail-row">
              <span class="detail-key">Line 1</span>
              <span class="detail-val">${_escHtml(addr.line1 || '—')}</span>
            </div>
            <div class="detail-row">
              <span class="detail-key">City</span>
              <span class="detail-val">${_escHtml(addr.city || '—')}</span>
            </div>
            <div class="detail-row">
              <span class="detail-key">Pincode</span>
              <span class="detail-val">${_escHtml(addr.pincode || '—')}</span>
            </div>
            ${lastAddr
              ? `<div style="font-size:11px;font-weight:700;color:var(--text-muted);
                              text-transform:uppercase;letter-spacing:.4px;
                              margin:12px 0 8px">
                   Updated Address (TMS Status: ${lastAddr.status})
                 </div>
                 <div class="detail-row">
                   <span class="detail-key">Line 1</span>
                   <span class="detail-val">${_escHtml((lastAddr.payload || {}).line1 || '—')}</span>
                 </div>
                 <div class="detail-row">
                   <span class="detail-key">Landmark</span>
                   <span class="detail-val">${_escHtml((lastAddr.payload || {}).landmark || '—')}</span>
                 </div>
                 <div class="detail-row">
                   <span class="detail-key">Pincode</span>
                   <span class="detail-val">${_escHtml((lastAddr.payload || {}).pincode || '—')}</span>
                 </div>`
              : ''}
            <div class="alert alert-info" style="margin-top:12px;font-size:12px">
              ℹ️ To correct the address, type the new address in the chat.
              The AI will collect the flat/house number, landmark, and pincode,
              validate the pincode against TMS serviceability, then update via TMS.
            </div>
          </div>
          <div class="modal-footer">
            <button class="btn btn-outline" onclick="Util.closeModal()">Close</button>
          </div>
        </div>`);
    });

    // ── Call Transcript modal (not implemented) ──
    document.getElementById('btn-transcript')?.addEventListener('click', () => {
      Util.showModal(`
        <div class="modal">
          <div class="modal-header">
            <span class="modal-title">📋 Call Transcript</span>
            <button class="modal-close" onclick="Util.closeModal()">✕</button>
          </div>
          <div class="modal-body">
            <div class="empty-state" style="padding:16px">
              <div class="empty-icon">📞</div>
              <div class="empty-title">Not Available</div>
              <div class="empty-desc">
                Call transcript recording requires a telephony integration
                (IVR/VOIP) which is outside the scope of this pilot.
              </div>
            </div>
          </div>
          <div class="modal-footer">
            <button class="btn btn-outline" onclick="Util.closeModal()">Close</button>
          </div>
        </div>`);
    });
  }

  // ── Utility ──────────────────────────────────────
  function _escHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/\n/g, '<br>');
  }

  // ── Public API ───────────────────────────────────
  return { renderEmpty, renderConversation, startFromAwb };
})();
