/**
 * brands.js — Brand Configuration admin page
 * Calls GET/POST/PUT /api/brands
 */
const PageBrands = (() => {

  function render(container) {
    container.innerHTML = `
      <div class="breadcrumb"><span>Dashboard</span><span class="breadcrumb-sep">/</span><span>Brand Config</span></div>
      <div class="page-header">
        <div>
          <div class="page-title">🏷️ Brand Configuration</div>
          <div class="page-subtitle">Configure brand-specific AI tone, language, and recovery rules</div>
        </div>
        <button class="btn btn-accent btn-sm" id="new-brand-btn">+ New Brand</button>
      </div>
      <div id="brands-list"><div class="empty-state"><div class="spinner"></div></div></div>
      <div id="brand-form-wrap" style="display:none"></div>`;

    document.getElementById('new-brand-btn').addEventListener('click', () => _showForm(null));
    _loadBrands();
  }

  async function _loadBrands() {
    const list = document.getElementById('brands-list');
    let brands;
    try {
      const r = await fetch('/api/brands');
      if (!r.ok) {
        const txt = await r.text();
        let detail = `HTTP ${r.status}`;
        try { detail = JSON.parse(txt).detail || detail; } catch {}
        throw new Error(detail);
      }
      brands = await r.json();
    }
    catch (e) {
      list.innerHTML = `<div class="alert alert-error">${_esc(e.message)}</div>`;
      return;
    }
    if (!brands.length) {
      list.innerHTML = `<div class="empty-state">
        <div class="empty-icon">🏷️</div>
        <div class="empty-title">No brands configured</div>
        <div class="empty-desc">Click "+ New Brand" to add the first brand configuration.</div>
      </div>`;
      return;
    }
    list.innerHTML = `<div style="display:flex;flex-direction:column;gap:12px">
      ${brands.map(b => `
        <div class="card" style="padding:16px 20px">
          <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:12px">
            <div>
              <div style="font-size:15px;font-weight:700">${_esc(b.brand_name)}</div>
              <div style="font-size:12px;color:var(--text-muted);margin-top:4px">
                Agent: <strong>${_esc(b.agent_name)}</strong> ·
                Tone: <span class="badge badge-purple">${_esc(b.tone)}</span> ·
                Languages: ${_esc(b.allowed_languages)} ·
                ${b.active ? '<span class="badge badge-green">Active</span>' : '<span class="badge badge-grey">Inactive</span>'}
              </div>
              ${b.greeting ? `<div style="font-size:12px;color:var(--text-muted);margin-top:4px">Greeting: <em>${_esc(b.greeting)}</em></div>` : ''}
            </div>
            <button class="btn btn-outline btn-sm" data-brand="${_esc(b.brand_name)}" onclick="PageBrands._edit('${_esc(b.brand_name)}')">
              ✏️ Edit
            </button>
          </div>
        </div>`).join('')}
    </div>`;
  }

  async function _edit(brandName) {
    let b;
    try {
      const r = await fetch(`/api/brands/${encodeURIComponent(brandName)}`);
      if (!r.ok) {
        const txt = await r.text();
        let detail = `HTTP ${r.status}`;
        try { detail = JSON.parse(txt).detail || detail; } catch {}
        throw new Error(detail);
      }
      b = await r.json();
    }
    catch (e) {
      _formErr(`Could not load brand '${brandName}': ${e.message}`);
      return;
    }
    _showForm(b);
  }

  function _showForm(brand) {
    const wrap = document.getElementById('brand-form-wrap');
    const isNew = !brand;
    wrap.style.display = '';
    wrap.innerHTML = `
      <div class="card" style="margin-top:16px">
        <div class="card-header">
          <span class="card-title">${isNew ? '➕ New Brand' : `✏️ Edit: ${_esc(brand?.brand_name||'')}`}</span>
          <button class="btn btn-ghost btn-sm" onclick="document.getElementById('brand-form-wrap').style.display='none'">✕</button>
        </div>
        <div class="card-body" style="display:grid;grid-template-columns:1fr 1fr;gap:14px">
          <div class="form-group">
            <label class="form-label">Brand Name *</label>
            <input class="form-input" id="bf-brand" value="${_esc(brand?.brand_name||'')}" ${!isNew?'readonly':''}/>
          </div>
          <div class="form-group">
            <label class="form-label">Agent Name</label>
            <input class="form-input" id="bf-agent" value="${_esc(brand?.agent_name||'Delivery Assistant')}"/>
          </div>
          <div class="form-group">
            <label class="form-label">Tone</label>
            <select class="form-input" id="bf-tone">
              ${['empathetic','friendly','professional','formal'].map(t =>
                `<option value="${t}" ${(brand?.tone||'empathetic')===t?'selected':''}>${t}</option>`).join('')}
            </select>
          </div>
          <div class="form-group">
            <label class="form-label">Allowed Languages (comma-separated)</label>
            <input class="form-input" id="bf-langs" value="${_esc(brand?.allowed_languages||'en,hi,hinglish,ta')}"/>
          </div>
          <div class="form-group" style="grid-column:1/-1">
            <label class="form-label">Greeting (optional)</label>
            <input class="form-input" id="bf-greeting" value="${_esc(brand?.greeting||'')}" placeholder="e.g. Hello from Bewakoof Support!"/>
          </div>
          <div class="form-group" style="grid-column:1/-1">
            <label class="form-label">Recovery Instructions (optional)</label>
            <textarea class="form-input" id="bf-instructions" rows="3" placeholder="Brand-specific recovery rules for the AI…">${_esc(brand?.recovery_instructions||'')}</textarea>
          </div>
          <div class="form-group" style="grid-column:1/-1">
            <label class="form-label">Allowed Actions (comma-separated, blank = all)</label>
            <input class="form-input" id="bf-allowed" value="${_esc((brand?.allowed_actions||[]).join(','))}" placeholder="reattempt,address_update,prepaid,rto,opt_out"/>
          </div>
          <div class="form-group" style="grid-column:1/-1">
            <label class="form-label">Restricted Actions (comma-separated)</label>
            <input class="form-input" id="bf-restricted" value="${_esc((brand?.restricted_actions||[]).join(','))}" placeholder="prepaid"/>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn btn-outline" onclick="document.getElementById('brand-form-wrap').style.display='none'">Cancel</button>
          <button class="btn btn-accent" id="bf-save">💾 Save</button>
        </div>
        <div id="bf-err"></div>
      </div>`;

    document.getElementById('bf-save').addEventListener('click', () => _save(isNew));
  }

  async function _save(isNew) {
    const name  = document.getElementById('bf-brand').value.trim();
    const agent = document.getElementById('bf-agent').value.trim();
    const tone  = document.getElementById('bf-tone').value;
    const langs = document.getElementById('bf-langs').value.trim();
    const greet = document.getElementById('bf-greeting').value.trim();
    const instr = document.getElementById('bf-instructions').value.trim();
    const allowedRaw    = document.getElementById('bf-allowed').value.trim();
    const restrictedRaw = document.getElementById('bf-restricted').value.trim();

    if (!name) { _formErr('Brand name is required'); return; }
    if (!langs){ _formErr('At least one language is required'); return; }

    const payload = {
      brand_name: name, agent_name: agent, tone, allowed_languages: langs,
      greeting: greet || null, recovery_instructions: instr || null,
      allowed_actions:   allowedRaw   ? allowedRaw.split(',').map(s=>s.trim()).filter(Boolean) : null,
      restricted_actions:restrictedRaw? restrictedRaw.split(',').map(s=>s.trim()).filter(Boolean): null,
      active: true,
    };

    const url    = isNew ? '/api/brands' : `/api/brands/${encodeURIComponent(name)}`;
    const method = isNew ? 'POST' : 'PUT';

    const btn = document.getElementById('bf-save');
    btn.disabled = true; btn.textContent = '⏳ Saving…';

    try {
      const r = await fetch(url, { method, headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload) });
      if (!r.ok) {
        const txt = await r.text();
        let detail = `HTTP ${r.status}`;
        try { detail = JSON.parse(txt).detail || detail; } catch {}
        throw new Error(detail);
      }
      const data = await r.json();
      if (data && data.brand_name) { /* saved */ }
      document.getElementById('brand-form-wrap').style.display = 'none';
      await _loadBrands();
    } catch (e) {
      _formErr(e.message);
    } finally {
      btn.disabled = false; btn.textContent = '💾 Save';
    }
  }

  function _formErr(msg) {
    document.getElementById('bf-err').innerHTML = `<div class="alert alert-error" style="margin:0 20px 14px">${_esc(msg)}</div>`;
  }

  function _esc(s) {
    return String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
  }

  return { render, _edit };
})();
