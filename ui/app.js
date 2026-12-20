/* RUDRA-AI Unified Frontend Controller (Desktop + Rudra EYE Co-Pilot + 24/7 Hub + Mobile PWA) */
(function () {
  const state = {
    view: 'deck',
    mode: 'dry-run',
    hud: false,
    eyeEmbedMode: true,
    eyeReady: false,
    eyeLoadedSrc: '',
    eyeActiveLayers: new Set(['flights', 'satellites']),
    eyeStyle: 'normal',
    brain: { state: 'offline', port: 8765, listening: false },
    rudraEye: { state: 'offline', port: 4173, listening: false, layers: [] },
    task: { running: false, active: null, lines: [], stepsOk: 0 },
    mcp: { running: false, port: 8766 },
    configFile: {}, configEffective: {},
    keys: [], consent: [], presets: [], geoPresets: [], history: [],
    schedules: [], nodes: [], windows: [], catalog: [],
    freellmapi: {},
    customProviders: { providers: [], active_id: null, defaults: {}, has_dpapi: false },
    cpKind: 'openai', cpEditingId: '', cpModels: [],
    brainLogs: [], eyeLogs: [],
    paletteIdx: 0, paletteItems: [],
  };
  let heroOrb, railOrb, hudOrb;
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  async function api(path, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (opts.body && typeof opts.body === 'object') {
      headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(opts.body);
    }
    const r = await fetch(path, Object.assign({}, opts, { headers }));
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      const error = new Error(d.error || `HTTP ${r.status}`);
      error.status = r.status;
      throw error;
    }
    return d;
  }

  function toast(msg, kind = 'info') {
    const el = document.createElement('div');
    el.className = `toast ${kind}`;
    el.textContent = msg;
    $('toasts').appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity 0.25s'; setTimeout(() => el.remove(), 260); }, 3400);
  }

  function shortModel(spec) {
    if (!spec) return '—';
    const parts = String(spec).split('/');
    return parts.length > 1 ? parts[parts.length - 1] : String(spec).slice(0, 26);
  }

  function activeProvider() {
    return state.brain.provider_override || state.configFile.provider || state.configEffective.provider || 'openrouter:anthropic/claude-haiku-5.5';
  }

  function syncUI() {
    const b = state.brain, g = state.rudraEye;
    let orbSt = 'offline';
    if (state.task.running) orbSt = 'running';
    else if (state.task.active?.status === 'consent_required') orbSt = 'consent';
    else if (b.state === 'booting' || g.state === 'booting') orbSt = 'booting';
    else if (state.view === 'rudra-eye' && g.state === 'ready') orbSt = 'geo';
    else if (b.state === 'error') orbSt = 'error';
    else if (b.state === 'ready') orbSt = 'ready';
    else if (b.state === 'external') orbSt = 'external';

    heroOrb?.setState(orbSt);
    railOrb?.setState(orbSt);
    hudOrb?.setState(orbSt);

    const prov = activeProvider();
    $('rail-brain-dot').className = `dot ${state.task.running ? 'running' : b.state}`;
    $('rail-eye-dot').className = `dot ${g.listening ? 'ready' : g.state}`;
    $('top-dot').className = `dot ${state.task.running ? 'running' : b.state}`;
    $('top-eye-dot').className = `dot ${g.listening ? 'ready' : g.state}`;
    $('eye-live-dot').className = `dot ${g.listening ? 'ready' : g.state}`;

    $('top-brain-text').textContent = state.task.running ? 'Executing' : (b.state === 'ready' ? 'Brain Ready' : (b.state === 'external' ? 'External' : 'Brain Standby'));
    $('top-eye-text').textContent = g.listening ? 'Rudra EYE Live' : (g.state === 'booting' ? 'Rudra EYE Boot' : 'Rudra EYE Off');
    $('top-model-chip').textContent = shortModel(prov);
    $('rail-model-meta').textContent = prov;
    $('models-active-chip').textContent = prov;

    const mc = $('top-mode-chip');
    mc.textContent = state.mode.toUpperCase();
    mc.className = `chip ${state.mode === 'dry-run' ? 'gold' : (state.mode === 'background' ? 'cyan' : 'mint')}`;

    const bOn = b.state === 'ready' || b.state === 'booting';
    $('btn-brain-toggle').textContent = bOn ? 'Stop' : 'Start';
    $('btn-brain-toggle').className = `btn btn-xs ${bOn ? 'btn-danger' : 'btn-primary'}`;
    $('hero-brain-btn').textContent = bOn ? 'Stop Brain' : 'Start Brain';
    $('hero-brain-btn').className = `btn ${bOn ? 'btn-danger' : 'btn-primary'}`;

    const gOn = g.state === 'ready' || g.state === 'booting' || g.state === 'external';
    $('btn-eye-toggle').textContent = gOn ? 'Stop' : 'Start';
    $('btn-eye-startstop').textContent = gOn ? 'Stop Rudra EYE' : 'Start Rudra EYE';
    $('btn-eye-startstop').className = `btn btn-xs ${gOn ? 'btn-danger' : 'btn-primary'}`;
    $('eye-offline-overlay').style.display = g.listening ? 'none' : 'flex';
    $('bridge-eye-meta').textContent = g.listening ? `LIVE :${g.port} · postMessage + MCP` : (g.built ? 'Built · Ready to Launch' : 'Build pending');
    $('bridge-hub-meta').textContent = `${state.nodes.filter((n) => n.online).length} nodes · ${state.schedules.filter((s) => s.enabled).length} 24/7 jobs`;
    $('nav-nodes-pill').textContent = String(state.nodes.filter((n) => n.online).length || state.schedules.length);

    $('port-banner').style.display = b.state === 'external' ? 'flex' : 'none';
    const run = state.task.running;
    $('btn-run-omni').style.display = run ? 'none' : 'inline-flex';
    $('btn-stop-task').style.display = run ? 'inline-flex' : 'none';
    $('btn-global-stop').style.display = run ? 'inline-flex' : 'none';
    $('hud-send').style.display = run ? 'none' : 'inline-flex';
    $('hud-stop').style.display = run ? 'inline-flex' : 'none';
    $('hud-status').textContent = `RUDRA-AI · ${run ? 'RUNNING' : (g.listening ? 'Rudra EYE LIVE' : 'STANDBY')}`;

    // Mount iframe once Rudra EYE is listening
    if (g.listening) {
      const targetSrc = state.eyeEmbedMode ? g.embed_url : g.full_url;
      if (state.eyeLoadedSrc !== targetSrc) {
        state.eyeLoadedSrc = targetSrc;
        state.eyeReady = false;
        $('eye-iframe').src = targetSrc;
        $('eye-bridge-status').textContent = `Loading ${state.eyeEmbedMode ? 'Co-Pilot embed' : 'Full Console'}…`;
      }
    }
  }

  function switchView(view) {
    state.view = view;
    document.querySelectorAll('.nav-btn, .m-btn').forEach((b) => b.classList.toggle('active', b.dataset.view === view));
    document.querySelectorAll('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${view}`));
    const titles = {
      team: 'Team room',
      deck: 'RUDRA-AI Command Deck',
      'rudra-eye': 'Rudra EYE · 3D Co-Pilot',
      hub: '24/7 Hub, Nodes & Mobile App',
      models: 'Models & Encrypted Key Vault',
      safety: 'Safety Gate & Privacy',
      voice: 'Voice, Speech & MCP Bridge',
      doctor: 'Diagnostics & System Logs',
    };
    $('topbar-title').textContent = titles[view] || 'RUDRA-AI';
    syncUI();
    if (view === 'rudra-eye' && !state.rudraEye.listening && state.rudraEye.built) startRudraEye();
    if (view === 'models') { loadLocalServers(); loadFreellmapiStatus(); if (!state.catalog.length) loadCatalog(false); }
    if (view === 'safety') { loadNotes(); loadConsent(); }
    if (view === 'voice') { loadSpeechModels(); loadMcpStatus(); }
    if (view === 'doctor') { runDoctor(); loadRawToml(); }
    window.teamRoom?.activate(view === 'team');
    if (view === 'hub') { loadHub(); refreshCloud(); }
  }

  // ---------- Rudra EYE Bidirectional Bridge ----------

  function postRudraEyeView(view, label = '') {
    const iframe = $('eye-iframe');
    if (!iframe || !iframe.contentWindow) return false;
    const id = 'rv_' + Math.random().toString(36).slice(2, 8);
    iframe.contentWindow.postMessage({ type: 'gev:view', id, view }, '*');
    $('eye-bridge-status').textContent = `Sent: ${label || 'view update'} (${id})`;
    if (Array.isArray(view.layers)) {
      state.eyeActiveLayers = new Set(view.layers);
      renderRudraEyeLayers();
    }
    if (view.style) {
      state.eyeStyle = view.style;
      document.querySelectorAll('.style-btn').forEach((b) => b.classList.toggle('on', b.dataset.style === view.style));
    }
    return true;
  }

  window.addEventListener('message', (e) => {
    const d = e.data;
    if (!d || typeof d !== 'object') return;
    if (d.type === 'gev:ready' || d.type === 'rudra-eye:ready') {
      state.eyeReady = true;
      $('eye-bridge-status').textContent = 'Bridge: LIVE (Rudra EYE ready)';
      toast('Rudra EYE 3D bridge connected.', 'ok');
    } else if (d.type === 'gev:view-applied' || d.type === 'rudra-eye:view-applied') {
      $('eye-bridge-status').textContent = d.ok ? `Applied OK (${(d.steps || []).length} steps)` : `View warning: ${d.error || 'partial'}`;
    }
  });

  function renderRudraEyeLayers() {
    const box = $('eye-layers-grid');
    box.innerHTML = (state.rudraEye.layers || []).map((l) => {
      const on = state.eyeActiveLayers.has(l.id);
      return `<button class="layer-btn ${on ? 'on' : ''}" data-layer="${esc(l.id)}"><span>${esc(l.label)}</span><span style="font-size:9px;opacity:0.7">${on ? 'ON' : ''}</span></button>`;
    }).join('');
    box.querySelectorAll('.layer-btn').forEach((b) => {
      b.addEventListener('click', () => {
        const lid = b.dataset.layer;
        if (state.eyeActiveLayers.has(lid)) state.eyeActiveLayers.delete(lid);
        else state.eyeActiveLayers.add(lid);
        renderRudraEyeLayers();
        postRudraEyeView({ layers: Array.from(state.eyeActiveLayers), style: state.eyeStyle }, `toggle ${lid}`);
      });
    });
  }

  function renderGeoPresets() {
    const box = $('eye-presets-list');
    box.innerHTML = state.geoPresets.map((p) => `<div class="item-row" style="cursor:pointer;padding:7px 9px" data-gp="${esc(p.id)}">
      <div style="min-width:0"><div style="font-size:11.8px;font-weight:620">${esc(p.name)}</div><div style="font-size:10px;color:var(--t3)">${esc(p.description)}</div></div>
      <span class="chip cyan" style="font-size:9.5px;padding:1px 6px">Fly</span>
    </div>`).join('');
    box.querySelectorAll('[data-gp]').forEach((el) => {
      el.addEventListener('click', () => {
        const p = state.geoPresets.find((x) => x.id === el.dataset.gp);
        if (!p) return;
        postRudraEyeView(p.view, p.name);
        toast(`Flying Rudra EYE → ${p.name}`, 'ok');
      });
    });
  }

  async function startRudraEye() {
    try {
      toast('Starting Rudra EYE 3D server…');
      const r = await api('/rudra/api/rudra-eye/start', { method: 'POST' });
      state.rudraEye = r.status;
      syncUI();
      toast('Rudra EYE LIVE!', 'ok');
    } catch (e) { toast(e.message, 'err'); }
  }

  // ---------- Unified Omni Command Router ----------

  async function runOmni(overrideText = null, forceFake = null) {
    const text = (overrideText ?? $('prompt-input').value).trim();
    if (!text) return toast('Enter a command first.', 'err');
    const fake = forceFake !== null ? forceFake : $('chk-fake').checked;
    const priv = $('target-app').value || null;
    const seconds = Number($('task-seconds').value || 60);
    try {
      const res = await api('/rudra/api/omni', {
        method: 'POST',
        body: { text, mode: state.mode, private_app: priv, seconds, fake, origin: 'desktop' },
      });
      if (res.intent?.route === 'geo' || res.intent?.route === 'hybrid') {
        toast(`Geo-Bridge → ${res.intent.summary}`, 'ok');
        if (state.view !== 'rudra-eye') switchView('rudra-eye');
        if (res.geo?.command?.view) {
          setTimeout(() => postRudraEyeView(res.geo.command.view, text), state.eyeReady ? 80 : 900);
        }
      }
      if (res.schedule) {
        toast(`Scheduled 24/7 job every ${res.schedule.interval_s}s`, 'ok');
        loadHub();
      }
      if (res.task?.task) {
        state.task.running = true;
        state.task.active = res.task.task;
        state.task.lines = [];
        state.task.stepsOk = 0;
        renderTaskStream();
      }
      syncUI();
    } catch (e) { toast(e.message, 'err'); }
  }

  // ---------- Renderers ----------

  function renderTaskStream() {
    $('stream-steps-chip').textContent = `${state.task.stepsOk || 0} steps`;
    const box = $('task-stream');
    if (!state.task.lines.length) return;
    box.innerHTML = state.task.lines.map((l) => {
      const k = l.kind || 'stdout';
      const tag = k === 'step_ok' ? 'STEP' : (k === 'say' ? 'REPLY' : k.toUpperCase());
      return `<div class="log-row ${esc(k)}"><span class="tag">${esc(tag)}</span><span>${esc(l.text)}</span></div>`;
    }).join('');
    box.scrollTop = box.scrollHeight;
    $('hud-last-line').textContent = state.task.lines[state.task.lines.length - 1].text;
  }

  function renderHistory() {
    const box = $('history-list');
    if (!state.history.length) { box.innerHTML = '<div style="color:var(--t3);font-size:12px;padding:8px">No executions yet.</div>'; return; }
    box.innerHTML = state.history.slice(0, 20).map((h) => `<div class="item-row" style="cursor:pointer" data-re="${esc(h.prompt)}">
      <div style="min-width:0;flex:1">
        <div style="font-size:12.2px;font-weight:560;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(h.prompt)}</div>
        <div style="font-size:10px;color:var(--t3);font-family:var(--font-mono)">${esc(h.route || 'desktop')} · ${esc(h.mode)} · ${h.steps_ok || 0} steps</div>
      </div>
      <span class="chip ${h.status === 'done' ? 'mint' : (h.status === 'error' ? 'coral' : 'gold')}" style="font-size:9.8px;padding:2px 7px">${esc(h.status)}</span>
    </div>`).join('');
    box.querySelectorAll('[data-re]').forEach((el) => el.addEventListener('click', () => { $('prompt-input').value = el.dataset.re; switchView('deck'); }));
  }

  function renderHub() {
    const nb = $('nodes-list');
    nb.innerHTML = state.nodes.length
      ? state.nodes.map((n) => `<div class="item-row"><div><strong style="font-size:12.5px"><span class="dot ${n.online ? 'online' : ''}"></span>${esc(n.name)}</strong><div style="font-size:10.3px;color:var(--t3);font-family:var(--font-mono)">${esc(n.platform)} · ${esc(n.kind)}</div></div><button class="btn btn-xs btn-danger" data-del-node="${esc(n.id)}">Remove</button></div>`).join('')
      : '<div style="color:var(--t3);font-size:12px">No remote nodes paired yet. Click Generate QR to connect your phone or another PC.</div>';
    nb.querySelectorAll('[data-del-node]').forEach((b) => b.addEventListener('click', async () => { await api(`/rudra/api/nodes?id=${encodeURIComponent(b.dataset.delNode)}`, { method: 'DELETE' }); loadHub(); }));

    const sb = $('schedules-list');
    sb.innerHTML = state.schedules.length
      ? state.schedules.map((s) => `<div class="item-row"><div style="min-width:0;flex:1"><div style="font-size:12.2px;font-weight:600">${esc(s.name)}</div><div style="font-size:10.2px;color:var(--t3);font-family:var(--font-mono)">${esc(s.route)} · every ${s.interval_s}s · runs: ${s.run_count} · ${esc(s.last_status)}</div></div><div class="row"><button class="btn btn-xs" data-tog-sch="${esc(s.id)}" data-en="${s.enabled ? 0 : 1}">${s.enabled ? 'Pause' : 'Resume'}</button><button class="btn btn-xs btn-danger" data-del-sch="${esc(s.id)}">×</button></div></div>`).join('')
      : '<div style="color:var(--t3);font-size:12px">No 24/7 recurring automations yet. Add one above or type "every 30 min" in the Command Deck.</div>';
    sb.querySelectorAll('[data-tog-sch]').forEach((b) => b.addEventListener('click', async () => { await api('/rudra/api/schedules/toggle', { method: 'POST', body: { id: b.dataset.togSch, enabled: b.dataset.en === '1' } }); loadHub(); }));
    sb.querySelectorAll('[data-del-sch]').forEach((b) => b.addEventListener('click', async () => { await api(`/rudra/api/schedules?id=${encodeURIComponent(b.dataset.delSch)}`, { method: 'DELETE' }); loadHub(); }));
  }

  async function loadHub() {
    try {
      const [n, s] = await Promise.all([api('/rudra/api/nodes'), api('/rudra/api/schedules')]);
      state.nodes = n.nodes || [];
      renderRuns($('device-jobs'), n.jobs || [], 'Desktop jobs');
      state.schedules = s.schedules || [];
      renderHub();
      syncUI();
    } catch {}
  }

  function renderRuns(container, runs, heading = '') {
    const expanded = new Set(Array.from(container.querySelectorAll('details[open]'), el => el.dataset.runId));
    const markup = runs.map(run => `<details data-run-id="${esc(run.id)}" ${expanded.has(run.id) ? 'open' : ''}>
      <summary><span class="chip ${run.status === 'done' ? 'mint' : 'gold'}">${esc(run.status)}</span> ${esc(run.workspaceName ? run.workspaceName + ' · ' : '')}${esc(run.prompt)}</summary>
      <pre>${esc(run.result || '')}</pre>
      ${run.kind === 'task' && ['running', 'queued'].includes(run.status)
        ? '<button class="btn" type="button" data-stop>Stop stage</button>' : ''}
      ${run.kind === 'task' && !run.replacement && ['error', 'interrupted'].includes(run.status)
        ? '<button class="btn" type="button" data-retry>Retry from this stage</button>' : ''}</details>`).join('');
    container.innerHTML = runs.length ? (heading ? `<h3>${esc(heading)}</h3>` : '') + markup : '';
  }

  function renderWorkers(engines) {
    const roles = {
      solo: ['Worker'], coding: ['Planner', 'Developer', 'Reviewer'],
      business: ['Analyst', 'Operator', 'Auditor'],
    }[$('cloud-team').value];
    const container = $('cloud-engines');
    const key = JSON.stringify([roles, engines]);
    if (container.dataset.layout === key) return;
    container.dataset.layout = key;
    const options = '<option value="">Team profile</option>' + engines.map(name =>
      `<option value="${esc(name)}">${workerNames[name] || name}</option>`).join('');
    container.innerHTML = engines.length ? roles.map(role =>
      `<label>${role}<select class="input">${options}</select></label>`).join('') : '';
  }

  async function refreshCloud() {
    try {
      const cloud = await api('/rudra/api/workspaces');
      const select = $('cloud-project');
      const current = select.value;
      select.innerHTML = cloud.workspaces.map(w => `<option value="${esc(w.id)}">${esc(w.name)}</option>`).join('');
      if (cloud.workspaces.some(w => w.id === current)) select.value = current;
      state.engines = cloud.engines || [];
      renderWorkers(state.engines);
      $('cloud-worker').textContent = cloud.worker_ready ? `${cloud.active} of ${cloud.slots} workspace slots active` : 'VPS worker unavailable';
      $('cloud-submit').disabled = !cloud.worker_ready || !cloud.workspaces.length;
      const names = new Map(cloud.workspaces.map(w => [w.id, w.name]));
      renderRuns($('cloud-runs'), cloud.runs.map(run => ({ ...run, workspaceName: [names.get(run.workspace), run.kind === 'task' && run.engine].filter(Boolean).join(' · ') })));
    } catch (e) {
      $('cloud-worker').textContent = e.message;
    }
  }

  function wireEditor() {
    const editor = $('project-text');
    const status = $('project-status');
    const files = $('project-files');
    const save = $('project-save');
    let documentRef;
    let pending = false;
    let dirty = false;
    async function perform(action) {
      if (pending) return;
      pending = true;
      editor.readOnly = true;
      save.disabled = true;
      try {
        await action();
      } catch (error) {
        status.textContent = error.message;
      } finally {
        pending = false;
        editor.readOnly = !documentRef;
        save.disabled = !dirty;
      }
    }
    $('project-list').onclick = () => perform(async () => {
      const project = $('cloud-project');
      if (!project.value) throw new Error('Choose a workspace first.');
      const id = project.value;
      const label = project.selectedOptions[0].textContent;
      const result = await api('/rudra/api/workspaces/files?id=' + encodeURIComponent(id));
      files.replaceChildren(...result.files.map(name => new Option(name, name)));
      files.dataset.id = id;
      files.dataset.project = label;
      $('project-folder').textContent = label + ' · ' + result.files.length + ' files';
    });
    $('project-open').onclick = () => perform(async () => {
      if (!files.value) throw new Error('List files and choose one to open.');
      if (dirty && !confirm('Discard changes to the open file?')) return;
      const id = files.dataset.id;
      const name = files.value;
      const title = files.dataset.project + ' / ' + name;
      const result = await api('/rudra/api/workspaces/document?' + new URLSearchParams({id, name}));
      documentRef = {id, name, revision: result.revision};
      $('project-path').textContent = title;
      editor.value = result.text;
      dirty = false;
      status.textContent = 'Loaded';
    });
    editor.oninput = () => {
      dirty = true;
      status.textContent = 'Unsaved changes';
      save.disabled = false;
    };
    save.onclick = () => perform(async () => {
      if (!documentRef || !dirty) return;
      const result = await api('/rudra/api/workspaces/document', {
        method: 'POST', body: {...documentRef, text: editor.value},
      });
      documentRef.revision = result.revision;
      dirty = false;
      status.textContent = 'Saved';
    });
    editor.onkeydown = event => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
        event.preventDefault();
        save.click();
      }
    };
    window.addEventListener('beforeunload', event => {
      if (dirty) {
        event.preventDefault();
        event.returnValue = '';
      }
    });
  }

  function wireCloud() {
    wireEditor();
    $('cloud-team').addEventListener('change', () => renderWorkers(state.engines || []));
    $('cloud-runs').addEventListener('click', async event => {
      const stop = event.target.closest('[data-stop]');
      if (stop) {
        if (!confirm('Stop this stage and block its remaining steps? Partial edits may remain.')) return;
        try {
          await api('/rudra/api/workspaces/cancel', {method: 'POST', body: {id: stop.closest('details').dataset.runId}});
          await refreshCloud();
        } catch (error) {
          toast(error.message, 'err');
        }
        return;
      }
      const button = event.target.closest('[data-retry]');
      if (!button || !confirm('Repeat this stage and its remaining steps using current files? Review any partial changes first.')) return;
      button.disabled = true;
      try {
        await api('/rudra/api/workspaces/retry', {
          method: 'POST', body: { id: button.closest('details').dataset.runId },
        });
        await refreshCloud();
      } catch (error) {
        button.disabled = false;
        toast(error.message, 'err');
      }
    });
    $('hub-login').addEventListener('cancel', event => event.preventDefault());
    $('hub-login-form').addEventListener('submit', async event => {
      event.preventDefault();
      try {
        await api('/rudra/api/session', { method: 'POST', body: { password: $('hub-password').value } });
        location.reload();
      } catch (e) {
        $('hub-login-error').textContent = e.message;
      }
    });
    $('cloud-export').addEventListener('click', async () => {
      try {
        const id = $('cloud-project').value;
        if (!id) throw new Error('Select a workspace.');
        const response = await fetch(`/rudra/api/workspaces/export?id=${encodeURIComponent(id)}`);
        if (!response.ok) throw new Error((await response.json()).error);
        const url = URL.createObjectURL(await response.blob());
        const link = document.createElement('a');
        link.href = url;
        link.download = 'rudra-workspace.zip';
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch (e) {
        toast(e.message, 'err');
      }
    });
    $('cloud-import').addEventListener('submit', async event => {
      event.preventDefault();
      try {
        const files = JSON.parse($('cloud-files').value || '{}');
        const file = $('cloud-archive').files[0];
        let archive = '';
        if (file) {
          if (file.size > 8 * 1024 * 1024) throw new Error('ZIP files are limited to 8 MB.');
          const data = await new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result);
            reader.onerror = () => reject(reader.error);
            reader.readAsDataURL(file);
          });
          archive = data.split(',', 2)[1];
        }
        const r = await api('/rudra/api/workspaces', { method: 'POST', body: {
          name: $('cloud-name').value, repo: $('cloud-repo').value, files, archive,
        } });
        event.target.reset();
        await refreshCloud();
        $('cloud-project').value = r.id;
      } catch (e) {
        toast(e.message, 'err');
      }
    });
    $('cloud-run').addEventListener('submit', async event => {
      event.preventDefault();
      try {
        await api('/rudra/api/workspaces/run', { method: 'POST', body: {
          engines: Array.from($('cloud-engines').querySelectorAll('select'), select => select.value),
          workspace: $('cloud-project').value, team: $('cloud-team').value, interval: Number($('cloud-repeat').value), prompt: $('cloud-prompt').value,
        } });
        $('cloud-prompt').value = '';
        $('cloud-repeat').value = '0';
        loadHub();
        refreshCloud();
      } catch (e) {
        toast(e.message, 'err');
      }
    });
  }

  async function generatePairQR() {
    try {
      const r = await api('/rudra/api/nodes/pair', { method: 'POST', body: { label: 'Mobile / Remote PC' } });
      $('pair-box').style.display = 'flex';
      $('pair-code').textContent = r.code;
      $('pair-url').textContent = r.pair_url;
      $('pair-qr-svg').innerHTML = r.qr_svg || `<div style="padding:18px;border:1px dashed var(--border);border-radius:10px;font-size:11px">${esc(r.code)}</div>`;
      switchView('hub');
      toast(`Pairing code ${r.code} ready (valid 10 min).`, 'ok');
    } catch (e) { toast(e.message, 'err'); }
  }

  function renderWindows() {
    const sel = $('target-app');
    const prev = sel.value;
    sel.innerHTML = '<option value="">Full Screen (default)</option>';
    for (const w of state.windows) {
      const o = document.createElement('option');
      o.value = w.allowed ? w.target : '';
      o.disabled = !w.allowed;
      o.textContent = w.allowed ? `${w.minimized ? '[min] ' : ''}${w.target} — ${w.title}` : `[blocked] ${w.target} (${w.reason})`;
      sel.appendChild(o);
    }
    if (prev) sel.value = prev;
  }

  function renderPresets() {
    const cur = activeProvider();
    const km = Object.fromEntries(state.keys.map((k) => [k.vendor, k.available]));
    $('preset-grid').innerHTML = state.presets.map((p) => {
      const local = ['fake', 'ollama', 'lmstudio', 'vllm'].includes(p.vendor);
      const ok = local || !!km[p.vendor];
      return `<div class="preset-card ${p.spec === cur ? 'selected' : ''}" data-spec="${esc(p.spec)}">
        <div class="between"><strong style="font-size:13px">${esc(p.label)}</strong><span class="chip ${ok ? 'mint' : ''}" style="font-size:9.5px;padding:1px 6px">${ok ? (local ? 'Local' : 'Key OK') : 'Needs Key'}</span></div>
        <div style="font-family:var(--font-mono);font-size:10.3px;color:var(--cyan)">${esc(p.spec)}</div>
        <div style="font-size:11px;color:var(--t3)">${esc(p.desc)}</div>
      </div>`;
    }).join('');
    $('preset-grid').querySelectorAll('.preset-card').forEach((c) => c.addEventListener('click', () => { $('custom-provider-input').value = c.dataset.spec; toast(`Selected ${c.dataset.spec}`); }));
  }

  function renderKeys() {
    $('nav-keys-pill').textContent = String(state.keys.filter((k) => k.available).length);
    const box = $('keys-list');
    box.innerHTML = state.keys.map((k) => `<div class="key-row">
      <div><div style="font-weight:620;font-size:12.2px">${esc(k.label)}</div><div style="font-family:var(--font-mono);font-size:9.8px;color:var(--t3)">${esc(k.env)}</div></div>
      <div class="row" style="flex-wrap:nowrap">
        <input class="input" type="password" placeholder="${k.available ? 'Configured (' + esc(k.sources.join(',')) + ')' : 'Paste API key…'}" data-ki="${esc(k.env)}" style="padding:5px 8px;font-size:11.5px" />
        <label style="font-size:10px;color:var(--t3);display:flex;align-items:center;gap:3px"><input type="checkbox" data-kp="${esc(k.env)}" ${k.has_dpapi ? 'checked' : 'disabled'} />Save</label>
      </div>
      <div class="row" style="flex-wrap:nowrap">
        <button class="btn btn-xs btn-primary" data-ks="${esc(k.env)}">Set</button>
        ${(k.in_vault || k.in_session) ? `<button class="btn btn-xs btn-danger" data-kd="${esc(k.env)}">×</button>` : ''}
      </div>
    </div>`).join('');
    box.querySelectorAll('[data-ks]').forEach((b) => b.addEventListener('click', async () => {
      const env = b.dataset.ks, inp = box.querySelector(`[data-ki="${env}"]`), chk = box.querySelector(`[data-kp="${env}"]`);
      if (!inp.value.trim()) return toast('Paste key first.', 'err');
      try { const r = await api('/rudra/api/keys', { method: 'POST', body: { env, value: inp.value.trim(), persist: !!chk?.checked } }); inp.value = ''; state.keys = r.keys; renderKeys(); renderPresets(); toast(`${env} saved.`, 'ok'); } catch (e) { toast(e.message, 'err'); }
    }));
    box.querySelectorAll('[data-kd]').forEach((b) => b.addEventListener('click', async () => {
      const r = await api(`/rudra/api/keys?env=${encodeURIComponent(b.dataset.kd)}`, { method: 'DELETE' }); state.keys = r.keys; renderKeys(); renderPresets();
    }));
  }

  function renderCatalog() {
    const q = $('catalog-search').value.trim().toLowerCase(), v = $('catalog-vendor').value;
    const list = state.catalog.filter((m) => !q || (m.id + ' ' + (m.name || '')).toLowerCase().includes(q));
    const prefix = v === 'freellmapi' ? 'openai-compatible:' : (v + ':');
    $('catalog-list').innerHTML = list.slice(0, 100).map((m) => {
      const spec = m.spec || (prefix + m.id);
      const unavailable = m.available === false;
      return `<div class="catalog-row"><div style="min-width:0"><div style="font-size:12px;font-weight:580;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(m.name || m.id)}${unavailable ? ' <span class="chip coral" style="font-size:9px;padding:1px 5px">unavailable</span>' : ''}</div><div style="font-family:var(--font-mono);font-size:10px;color:var(--t3)">${esc(m.id)}${m.owned_by && v === 'freellmapi' ? ' · ' + esc(m.owned_by) : ''}</div></div><button class="btn btn-xs" data-pick="${esc(spec)}">Use</button></div>`;
    }).join('') || '<div style="color:var(--t3);font-size:12px;padding:12px">No matches.</div>';
    $('catalog-list').querySelectorAll('[data-pick]').forEach((b) => b.addEventListener('click', () => { $('custom-provider-input').value = b.dataset.pick; toast(`Picked ${b.dataset.pick}`); }));
  }

  async function loadCatalog(refresh = false) {
    try {
      const r = await api(`/rudra/api/models?provider=${$('catalog-vendor').value}&vision=${$('catalog-vision').checked ? 1 : 0}&tools=${$('catalog-tools').checked ? 1 : 0}&refresh=${refresh ? 1 : 0}`);
      state.catalog = r.models || [];
      renderCatalog();
    } catch (e) { $('catalog-list').innerHTML = `<div style="color:var(--coral);font-size:12px;padding:12px">${esc(e.message)}</div>`; }
  }

  async function loadLocalServers() {
    try {
      const r = await api('/rudra/api/local-servers');
      $('local-servers-list').innerHTML = (r.servers || []).map((s) => `<div class="item-row"><div><strong style="font-size:12px">${esc(s.label)}</strong><div style="font-family:var(--font-mono);font-size:10px;color:var(--t3)">${esc(s.url)}</div></div><span class="chip ${s.online ? 'mint' : ''}" style="font-size:10px">${s.online ? 'Online' : 'Offline'}</span></div>`).join('');
    } catch {}
  }

  const CP_OPENAI_HINT = 'OpenAI-Compatible lane sends <code>Authorization: Bearer</code> to <code>{base_url}/chat/completions</code> and discovers models from <code>/models</code>. Freefall provider: <code>openai-compatible:&lt;model&gt;</code>.';
  const CP_ANTHROPIC_HINT = 'Anthropic-Compatible lane sends <code>x-api-key</code> + <code>anthropic-version: 2023-06-01</code> to <code>{base_url}/messages</code> and discovers models from <code>/models</code>. Freefall provider: <code>anthropic:&lt;model&gt;</code>.';
  const CP_DEFAULT_HINT = 'Define one or more custom endpoints. Each profile gets its own encrypted key slot, live model discovery and one-click activation that wires Freefall\'s <code>base_urls</code> + <code>key_envs</code> safely.';

  function cpIcon(kind) {
    if (kind === 'anthropic') return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v18M3 12h18M5.6 5.6l12.8 12.8M18.4 5.6 5.6 18.4"/><circle cx="12" cy="12" r="3.1" fill="currentColor" stroke="none"/></svg>';
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2.8 20 7.4v9.2l-8 4.6-8-4.6V7.4z"/><path d="M12 7.2v9.6M8.1 9.5l7.8 4.5M15.9 9.5l-7.8 4.5"/></svg>';
  }

  function cpDefaultBase(kind) {
    const d = state.customProviders?.defaults?.[kind === 'anthropic' ? 'anthropic' : 'openai'];
    return (d && d.base_url) || (kind === 'anthropic' ? 'https://api.anthropic.com/v1' : 'http://127.0.0.1:8000/v1');
  }

  function setCpHint(text, cls = '', html = false) {
    const el = $('cp-hint');
    if (!el) return;
    el.className = `cp-hint ${cls}`.trim();
    if (html) el.innerHTML = text; else el.textContent = text;
  }

  function syncCpKindUI(kind) {
    const k = kind === 'anthropic' ? 'anthropic' : 'openai';
    state.cpKind = k;
    document.querySelectorAll('.cp-lane').forEach((l) => l.classList.toggle('selected', l.dataset.cpKind === k));
    const base = $('cp-base-input'), model = $('cp-model-input'), name = $('cp-name-input'), key = $('cp-key-input');
    if (!base) return;
    if (k === 'anthropic') {
      base.placeholder = 'https://api.anthropic.com/v1';
      model.placeholder = 'claude-sonnet-4-6';
      name.placeholder = 'Claude Messages Proxy';
      key.placeholder = 'Paste the x-api-key value (optional for localhost)';
    } else {
      base.placeholder = 'http://127.0.0.1:8000/v1';
      model.placeholder = 'qwen2.5-vl:7b';
      name.placeholder = 'My vLLM / Local Gateway';
      key.placeholder = 'Paste key for this endpoint (optional for localhost)';
    }
  }

  function setCpKind(kind) {
    const prev = state.cpKind;
    const k = kind === 'anthropic' ? 'anthropic' : 'openai';
    syncCpKindUI(k);
    const base = $('cp-base-input');
    if (base) {
      const cur = base.value.trim();
      if (!cur || cur === cpDefaultBase(prev)) base.value = cpDefaultBase(k);
    }
    state.cpModels = []; renderCpModels();
    setCpHint(k === 'anthropic' ? CP_ANTHROPIC_HINT : CP_OPENAI_HINT, '', true);
  }

  function renderCpModels() {
    const box = $('cp-models');
    if (!box) return;
    const models = state.cpModels || [];
    if (!models.length) { box.style.display = 'none'; box.innerHTML = ''; return; }
    box.style.display = 'flex';
    box.innerHTML = models.slice(0, 60).map((m) => `<button type="button" class="cp-model-chip" data-cp-model="${esc(m.id)}" title="${esc(m.id)}">${esc(m.name && m.name !== m.id ? m.name : m.id)}</button>`).join('')
      + (models.length > 60 ? `<span class="cp-chip cyan">+${models.length - 60} more</span>` : '');
    box.querySelectorAll('[data-cp-model]').forEach((b) => b.addEventListener('click', () => {
      $('cp-model-input').value = b.dataset.cpModel;
      toast(`Model set: ${b.dataset.cpModel}`, 'ok');
    }));
  }

  function renderCustomProviders(st) {
    if (st) state.customProviders = st;
    const data = state.customProviders || {};
    const list = data.providers || [];
    const active = list.find((p) => p.active);
    const chip = $('cp-active-chip'), deact = $('btn-cp-deactivate');
    if (chip) {
      if (active) { chip.textContent = `${active.name} · ${active.kind_label}`; chip.className = 'chip mint'; }
      else if (data.stored_active_id) { chip.textContent = 'Custom override pending'; chip.className = 'chip gold'; }
      else { chip.textContent = `${list.length} profile${list.length === 1 ? '' : 's'} · none active`; chip.className = 'chip'; }
    }
    if (deact) deact.style.display = (data.stored_active_id || active) ? 'inline-flex' : 'none';
    const box = $('cp-list');
    if (!box) return;
    if (!list.length) {
      box.innerHTML = '<div class="cp-empty">No custom endpoints saved yet. Pick a protocol lane above, enter its <strong>Base URL</strong> + <strong>Model</strong> (and optional key), then <strong>Test &amp; Fetch Models</strong> → <strong>Save &amp; Activate</strong>.</div>';
      return;
    }
    box.innerHTML = list.map((p) => {
      const k = p.kind === 'anthropic' ? 'anthropic' : 'openai';
      const keyChip = p.has_key
        ? `<span class="cp-chip mint">key ${p.key_in_vault ? 'in vault' : (p.key_in_session ? 'session' : 'env')}</span>`
        : '<span class="cp-chip coral">no key</span>';
      const activeChip = p.active ? '<span class="cp-chip mint">ACTIVE</span>' : '';
      return `<div class="cp-card ${p.active ? 'active' : ''}">
        <span class="cp-card-icon ${k}">${cpIcon(k)}</span>
        <div class="cp-card-main">
          <div class="cp-card-title"><strong>${esc(p.name)}</strong><span class="cp-chip ${k === 'anthropic' ? 'gold' : 'cyan'}">${esc(p.kind_label)}</span>${activeChip}${p.config_wired ? '' : '<span class="cp-chip coral">not wired</span>'}</div>
          <div class="cp-card-meta"><span class="cp-url" title="${esc(p.base_url)}">${esc(p.base_url)}</span><span>·</span><span>${esc(p.spec)}</span><span>·</span>${keyChip}</div>
        </div>
        <div class="cp-card-actions">
          ${p.active ? '' : `<button class="btn btn-xs btn-primary" data-cp-activate="${esc(p.id)}">Activate</button>`}
          <button class="btn btn-xs" data-cp-test-saved="${esc(p.id)}">Test</button>
          <button class="btn btn-xs" data-cp-edit="${esc(p.id)}">Edit</button>
          <button class="btn btn-xs btn-danger" data-cp-delete="${esc(p.id)}" title="Delete profile and its vault key">×</button>
        </div>
      </div>`;
    }).join('');
    box.querySelectorAll('[data-cp-activate]').forEach((b) => b.addEventListener('click', () => cpActivate(b.dataset.cpActivate)));
    box.querySelectorAll('[data-cp-edit]').forEach((b) => b.addEventListener('click', () => editCpProfile(b.dataset.cpEdit)));
    box.querySelectorAll('[data-cp-test-saved]').forEach((b) => b.addEventListener('click', () => cpTestSaved(b.dataset.cpTestSaved)));
    box.querySelectorAll('[data-cp-delete]').forEach((b) => b.addEventListener('click', () => cpDelete(b.dataset.cpDelete)));
  }

  function editCpProfile(id) {
    const p = (state.customProviders.providers || []).find((x) => x.id === id);
    if (!p) return;
    state.cpEditingId = p.id;
    syncCpKindUI(p.kind);
    $('cp-name-input').value = p.name || '';
    $('cp-base-input').value = p.base_url || '';
    $('cp-model-input').value = p.model || '';
    $('cp-key-input').value = '';
    $('cp-key-input').placeholder = p.has_key ? `Key stored (${p.key_sources.join(', ')}) — leave blank to keep it` : 'Paste key for this endpoint (optional for localhost)';
    $('cp-persist-key').checked = !!state.customProviders.has_dpapi;
    state.cpModels = []; renderCpModels();
    setCpHint(`Editing “${p.name}”. Leave API key blank to keep the saved key.`, 'busy');
    const panel = $('cp-name-input')?.closest('.cp-panel');
    if (panel && panel.scrollIntoView) panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    $('cp-name-input')?.focus();
  }

  function resetCpForm() {
    state.cpEditingId = '';
    $('cp-name-input').value = '';
    $('cp-base-input').value = cpDefaultBase(state.cpKind);
    $('cp-model-input').value = '';
    $('cp-key-input').value = '';
    syncCpKindUI(state.cpKind);
    $('cp-persist-key').checked = !!state.customProviders.has_dpapi;
    state.cpModels = []; renderCpModels();
    setCpHint(state.cpKind === 'anthropic' ? CP_ANTHROPIC_HINT : CP_OPENAI_HINT, '', true);
  }

  function cpPayload(activate) {
    const payload = {
      name: $('cp-name-input').value.trim(),
      kind: state.cpKind,
      base_url: $('cp-base-input').value.trim(),
      model: $('cp-model-input').value.trim(),
      api_key: $('cp-key-input').value.trim(),
      persist_key: !!$('cp-persist-key')?.checked,
      activate: !!activate,
    };
    if (state.cpEditingId) payload.id = state.cpEditingId;
    return payload;
  }

  async function cpTest() {
    const btn = $('btn-cp-test');
    if (btn) btn.disabled = true;
    setCpHint('Probing endpoint and fetching models…', 'busy');
    try {
      const payload = cpPayload(false);
      delete payload.persist_key; delete payload.activate; delete payload.name;
      const r = await api('/rudra/api/custom-providers/test', { method: 'POST', body: payload });
      if (r.base_url && document.activeElement !== $('cp-base-input')) $('cp-base-input').value = r.base_url;
      state.cpModels = r.models || [];
      renderCpModels();
      const extra = r.note ? ` · ${r.note}` : '';
      setCpHint(`Endpoint live · ${r.count || 0} models · ${r.latency_ms || 0} ms · ${r.mode === 'ping' ? 'minimal completion OK' : 'model list OK'}${extra}`, 'ok');
      toast(`Custom endpoint reachable · ${r.count || 0} models.`, 'ok');
    } catch (e) {
      setCpHint(e.message, 'err');
      toast(e.message, 'err');
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function cpTestSaved(id) {
    setCpHint('Testing saved profile with vault key…', 'busy');
    try {
      const r = await api('/rudra/api/custom-providers/test', { method: 'POST', body: { id } });
      const p = (state.customProviders.providers || []).find((x) => x.id === id);
      state.cpModels = r.models || [];
      if (p && state.cpEditingId === id) renderCpModels();
      const extra = r.note ? ` · ${r.note}` : '';
      setCpHint(`${p?.name || 'Profile'} reachable · ${r.count || 0} models · ${r.latency_ms || 0} ms${extra}`, 'ok');
      toast(`${p?.name || 'Profile'}: ${r.count || 0} models live.`, 'ok');
    } catch (e) {
      setCpHint(e.message, 'err');
      toast(e.message, 'err');
    }
  }

  async function restartBrainAfterProviderSwitch() {
    try {
      const br = await api('/rudra/api/brain/restart', { method: 'POST', body: { port: state.brain.port || 8765, provider: '', decider: '' } });
      if (br.status) state.brain = br.status;
      syncUI();
      return true;
    } catch (e) {
      toast(`Provider saved, but brain restart failed: ${e.message}`, 'err');
      return false;
    }
  }

  async function cpSave(activate) {
    const btn = activate ? $('btn-cp-save-activate') : $('btn-cp-save');
    if (btn) btn.disabled = true;
    setCpHint(activate ? 'Uploading profile and activating endpoint…' : 'Saving profile…', 'busy');
    try {
      const r = await api('/rudra/api/custom-providers', { method: 'POST', body: cpPayload(activate) });
      if (r.provider) {
        state.cpEditingId = r.provider.id;
        $('cp-key-input').value = '';
        const savedRow = (r.status?.providers || []).find((x) => x.id === r.provider.id);
        const keyKept = r.key_saved || savedRow?.has_key;
        $('cp-key-input').placeholder = keyKept
          ? `Key saved (${savedRow?.key_in_vault ? 'vault' : (savedRow?.key_in_session ? 'session' : 'env')}) — leave blank to keep it`
          : 'Paste key for this endpoint (optional for localhost)';
        if (r.provider.base_url && document.activeElement !== $('cp-base-input')) $('cp-base-input').value = r.provider.base_url;
      }
      if (r.status) renderCustomProviders(r.status);
      if (r.config_file) state.configFile = r.config_file;
      if (r.config_effective) state.configEffective = r.config_effective;
      renderPresets(); hydrateForms(); syncUI();
      if (r.activated) {
        setCpHint(`Activated ${r.provider_spec || ''} — restarting brain…`, 'busy');
        const ok = await restartBrainAfterProviderSwitch();
        setCpHint(`Active: ${r.provider_spec || ''}${r.warning ? ' · ' + r.warning : ''}`, 'ok');
        toast(ok ? `Activated ${r.provider_spec}` : `Saved ${r.provider_spec}; restart brain manually.`, ok ? 'ok' : 'info');
      } else {
        const keyNote = r.key_saved
          ? (r.persisted ? ' API key encrypted in the DPAPI vault.' : ' API key kept for this session only (DPAPI unavailable or save unchecked).')
          : '';
        setCpHint(`Profile saved.${keyNote} Click Activate (or Save & Activate) to wire it into Freefall config.toml.`, 'ok');
        toast('Custom provider profile saved.', 'ok');
      }
    } catch (e) {
      setCpHint(e.message, 'err');
      toast(e.message, 'err');
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function cpActivate(id) {
    setCpHint('Activating custom endpoint and wiring Freefall…', 'busy');
    try {
      const r = await api('/rudra/api/custom-providers/activate', { method: 'POST', body: { id } });
      if (r.status) renderCustomProviders(r.status);
      if (r.config_file) state.configFile = r.config_file;
      if (r.config_effective) state.configEffective = r.config_effective;
      hydrateForms(); renderPresets(); syncUI();
      const ok = await restartBrainAfterProviderSwitch();
      setCpHint(`Active: ${r.provider_spec || ''}${r.warning ? ' · ' + r.warning : ''}`, 'ok');
      toast(ok ? `Activated ${r.provider_spec}` : `Activated ${r.provider_spec}; restart brain manually.`, ok ? 'ok' : 'info');
    } catch (e) {
      setCpHint(e.message, 'err');
      toast(e.message, 'err');
    }
  }

  async function cpDeactivate() {
    setCpHint('Restoring official Freefall endpoint…', 'busy');
    try {
      const r = await api('/rudra/api/custom-providers/deactivate', { method: 'POST', body: {} });
      if (r.status) renderCustomProviders(r.status);
      if (r.config_file) state.configFile = r.config_file;
      if (r.config_effective) state.configEffective = r.config_effective;
      hydrateForms(); renderPresets(); syncUI();
      if (state.brain.state === 'ready' || state.brain.state === 'booting') await restartBrainAfterProviderSwitch();
      setCpHint(`Custom endpoint deactivated — official endpoint restored${r.restored_provider ? ' · provider: ' + r.restored_provider : ''} in config.toml.`, 'ok');
      toast(r.restored_provider ? `Official endpoint + ${r.restored_provider} restored.` : 'Official endpoint restored.', 'ok');
    } catch (e) {
      setCpHint(e.message, 'err');
      toast(e.message, 'err');
    }
  }

  async function cpDelete(id) {
    const p = (state.customProviders.providers || []).find((x) => x.id === id);
    if (!p) return;
    if (!window.confirm(`Delete custom provider “${p.name}” and its saved API key?`)) return;
    try {
      const r = await api(`/rudra/api/custom-providers?id=${encodeURIComponent(id)}`, { method: 'DELETE' });
      if (r.status) renderCustomProviders(r.status);
      if (r.config_file) state.configFile = r.config_file;
      if (r.config_effective) state.configEffective = r.config_effective;
      if (state.cpEditingId === id) resetCpForm();
      hydrateForms(); renderPresets(); syncUI();
      if (p.active && (state.brain.state === 'ready' || state.brain.state === 'booting')) await restartBrainAfterProviderSwitch();
      setCpHint(`Deleted “${p.name}” and removed its encrypted key slot.`, 'ok');
      toast(`Deleted ${p.name}.`, 'ok');
    } catch (e) {
      setCpHint(e.message, 'err');
      toast(e.message, 'err');
    }
  }

  async function loadCustomProviders() {
    try { renderCustomProviders(await api('/rudra/api/custom-providers')); }
    catch (e) { setCpHint(e.message, 'err'); }
  }

  function renderFreellmapi(st) {
    if (!st) return;
    state.freellmapi = st;
    const chip = $('freellmapi-status-chip');
    if (!chip) return;
    if (st.running && st.authenticated) {
      chip.textContent = `Online · ${st.model_count ?? 0} models`;
      chip.className = 'chip mint';
    } else if (st.running) {
      chip.textContent = st.configured ? 'Key rejected' : 'Key needed';
      chip.className = 'chip gold';
    } else if (st.running === null || typeof st.running === 'undefined') {
      chip.textContent = st.configured ? 'Configured' : 'Not connected';
      chip.className = 'chip';
    } else {
      chip.textContent = 'Offline';
      chip.className = 'chip coral';
    }
    const urlInput = $('freellmapi-url-input');
    if (urlInput && st.base_url && document.activeElement !== urlInput) urlInput.value = st.base_url;
    const hint = $('freellmapi-hint');
    if (hint) {
      if (st.running && st.authenticated) hint.textContent = `Connected · ${st.base_url} · ${st.model_count || 0} models · ${st.latency_ms ?? 0} ms · key ${st.configured ? 'stored' : 'not saved'}`;
      else if (st.error) hint.textContent = st.error;
      else hint.textContent = 'Self-hosted OpenAI-compatible router. Paste the unified key from the FreeLLMAPI dashboard or use Auto-Connect Local.';
    }
    const openBtn = $('btn-freellmapi-open');
    if (openBtn) { openBtn.disabled = !st.base_url; openBtn.dataset.url = st.dashboard_url || st.base_url || ''; }
  }

  async function refreshKeys() {
    try { const r = await api('/rudra/api/keys'); state.keys = r.keys || []; renderKeys(); renderPresets(); } catch {}
  }

  async function loadFreellmapiStatus() {
    try { renderFreellmapi(await api('/rudra/api/freellmapi/status')); }
    catch (e) {
      const chip = $('freellmapi-status-chip');
      if (chip) { chip.textContent = 'Error'; chip.className = 'chip coral'; }
      const hint = $('freellmapi-hint');
      if (hint) hint.textContent = e.message;
    }
  }

  function freellmapiConnectPayload(overrides = {}) {
    const payload = { base_url: $('freellmapi-url-input')?.value.trim() || '', persist: !!$('freellmapi-save-key')?.checked };
    const key = $('freellmapi-key-input')?.value.trim();
    if (key) payload.api_key = key;
    return Object.assign(payload, overrides);
  }

  async function finishFreellmapiConnect(r, toastMsg) {
    if (r.config_file) state.configFile = r.config_file;
    renderFreellmapi(r.status);
    if ($('freellmapi-key-input')) $('freellmapi-key-input').value = '';
    await refreshKeys();
    hydrateForms();
    await loadCustomProviders();
    if (r.status?.running && r.status?.authenticated) toast(toastMsg || `FreeLLMAPI connected · ${r.status.model_count || 0} models`, 'ok');
    else toast('Saved, but FreeLLMAPI is not reachable yet. Start the FreeLLMAPI app/server and test again.', 'info');
  }

  function hydrateForms() {
    const e = Object.assign({}, state.configEffective, state.configFile);
    $('custom-provider-input').value = state.configFile.provider || state.configEffective.provider || '';
    $('cfg-decider').value = e.decider || 'local';
    $('cfg-risk-check').value = e.risk_check || 'mutating';
    $('cfg-risk-threshold').value = Number(e.risk_threshold ?? 0.6);
    $('risk-thresh-val').textContent = Number(e.risk_threshold ?? 0.6).toFixed(2);
    $('cfg-max-seconds').value = e.max_seconds ?? 120;
    $('cfg-max-edge').value = e.max_edge ?? 1280;
    $('cfg-jpeg-q').value = e.jpeg_quality ?? 70;
    $('cfg-confirmations').checked = e.confirmations !== false;
    $('cfg-risk-fast-path').checked = e.risk_fast_path !== false;
    $('cfg-app-notes').checked = e.app_notes !== false;
    $('cfg-log-sessions').checked = !!e.log_sessions;
    $('cfg-stt').value = e.stt || 'openai:gpt-4o-mini-transcribe';
    $('cfg-stt-lang').value = e.stt_language || '';
    $('cfg-stt-early').value = e.stt_early || 'auto';
  }

  async function loadConsent() { try { state.consent = (await api('/rudra/api/consent')).accepted || []; $('consent-list').innerHTML = state.consent.map((s) => `<div class="item-row"><span>${esc(s)}</span><button class="btn btn-xs btn-danger" data-rv="${esc(s)}">Revoke</button></div>`).join('') || '<div style="color:var(--t3);font-size:12px">None accepted yet.</div>'; $('consent-list').querySelectorAll('[data-rv]').forEach((b) => b.addEventListener('click', async () => { await api('/rudra/api/consent/revoke', { method: 'POST', body: { service: b.dataset.rv } }); loadConsent(); })); } catch {} }
  async function loadNotes() { try { const r = await api('/rudra/api/notes'); const apps = r.apps || {}; $('notes-list').innerHTML = Object.keys(apps).map((a) => `<div class="item-row"><div><strong style="color:var(--cyan)">${esc(a)}</strong><div style="font-size:11.5px;color:var(--t2)">${(apps[a] || []).map(esc).join(' · ')}</div></div><button class="btn btn-xs btn-danger" data-na="${esc(a)}">×</button></div>`).join('') || '<div style="color:var(--t3);font-size:12px">No per-app notes.</div>'; $('notes-list').querySelectorAll('[data-na]').forEach((b) => b.addEventListener('click', async () => { await api(`/rudra/api/notes?app=${encodeURIComponent(b.dataset.na)}`, { method: 'DELETE' }); loadNotes(); })); } catch {} }
  async function loadSpeechModels() { try { const r = await api('/rudra/api/speech-models'); $('speech-runtime-chip').textContent = r.runtime || 'unknown'; $('speech-models-list').innerHTML = (r.models || []).map((m) => `<div class="item-row"><span style="font-family:var(--font-mono);font-size:11.5px">${esc(m.id)}</span><span class="chip">${esc(m.status)}</span></div>`).join(''); } catch {} }
  function renderMcp(m) { state.mcp = m; $('mcp-status-chip').textContent = m.running ? `Live :${m.port}` : 'Stopped'; $('mcp-status-chip').className = `chip ${m.running ? 'mint' : ''}`; $('btn-mcp-toggle').textContent = m.running ? 'Stop MCP' : 'Start MCP'; $('mcp-details').style.display = m.running ? 'flex' : 'none'; if (m.running) { $('mcp-url-chip').textContent = m.url; $('mcp-snippet').textContent = JSON.stringify({ mcpServers: { 'rudra-ai': { url: m.url, headers: { Authorization: `Bearer ${m.token}` } } } }, null, 2); } }
  async function loadMcpStatus() { try { renderMcp(await api('/rudra/api/mcp/status')); } catch {} }
  async function runDoctor() { try { const d = await api('/rudra/api/doctor'); $('doctor-cards').innerHTML = (d.permissions || []).map((p) => `<div class="stat-card"><div class="k">${esc(p.name)}</div><div class="v" style="color:${p.status === 'ok' ? 'var(--mint)' : 'var(--gold)'}">${esc(p.status.toUpperCase())}</div><div class="s">${esc(p.detail)}</div></div>`).join('') + `<div class="stat-card"><div class="k">Rudra EYE</div><div class="v" style="color:${state.rudraEye.listening ? 'var(--mint)' : 'var(--gold)'}">${state.rudraEye.listening ? 'LIVE' : 'STANDBY'}</div><div class="s">:${state.rudraEye.port}</div></div>`; $('doctor-fixes').innerHTML = [...(d.notes || []), ...(d.fixes || [])].map((f) => `<div class="log-row warn" style="margin-bottom:5px"><span class="tag">NOTE</span><span>${esc(f)}</span></div>`).join(''); } catch {} }
  async function loadRawToml() { try { $('raw-toml-editor').value = (await api('/rudra/api/config/raw')).text || ''; } catch {} }
  function renderLogs() {
    $('brain-logs-box').textContent = state.brainLogs.slice(-120).map((l) => `[${(l.ts || '').slice(11, 19)}] ${l.text}`).join('\n') || 'No brain logs yet.';
    $('eye-logs-box').textContent = state.eyeLogs.slice(-120).map((l) => `[${(l.ts || '').slice(11, 19)}] ${l.text}`).join('\n') || 'No Rudra EYE logs yet.';
  }

  // Spotlight cursor tracking across all .panel cards
  function wireSpotlights() {
    document.addEventListener('pointermove', (e) => {
      const card = e.target.closest?.('.panel');
      if (!card) return;
      const r = card.getBoundingClientRect();
      card.style.setProperty('--mx', `${e.clientX - r.left}px`);
      card.style.setProperty('--my', `${e.clientY - r.top}px`);
    }, { passive: true });
  }

  const PALETTE = [
    { label: 'Command Deck', run: () => switchView('deck') },
    { label: 'Rudra EYE (3D Globe)', run: () => switchView('rudra-eye') },
    { label: '24/7 Hub, Nodes & Mobile App', run: () => switchView('hub') },
    { label: 'Pair Mobile App (Generate QR)', run: generatePairQR },
    { label: 'Fly to Delhi (NVG Military Air)', run: () => runOmni('Show military flights over Delhi in night vision') },
    { label: 'Track ISS Live (NORAD 25544)', run: () => runOmni('Track ISS satellite live') },
    { label: 'Reset Globe to Full Earth', run: () => runOmni('reset globe') },
    { label: 'Models & Encrypted Key Vault', run: () => switchView('models') },
    { label: 'Safety, Consent & Per-App Notes', run: () => switchView('safety') },
    { label: 'Voice & MCP Bridge', run: () => switchView('voice') },
    { label: 'Run Health Diagnostics', run: () => { switchView('doctor'); runDoctor(); } },
    { label: 'Start Offline Demo (No Key)', run: () => runOmni('hi', true) },
    { label: 'Toggle Floating Mini HUD', run: () => toggleHud() },
  ];

  async function toggleHud(force) {
    const next = typeof force === 'boolean' ? force : !state.hud;
    state.hud = next;
    document.body.classList.toggle('hud-mode', next);
    try { await api('/rudra/api/window/hud', { method: 'POST', body: { enabled: next } }); } catch {}
    setTimeout(() => { hudOrb?._resize(); heroOrb?._resize(); }, 90);
  }

  function openPalette() { $('palette-modal').classList.add('open'); $('palette-input').value = ''; state.paletteIdx = 0; renderPalette(); setTimeout(() => $('palette-input').focus(), 20); }
  function renderPalette() {
    const q = $('palette-input').value.trim().toLowerCase();
    state.paletteItems = PALETTE.filter((a) => !q || a.label.toLowerCase().includes(q));
    $('palette-list').innerHTML = state.paletteItems.map((a, i) => `<div class="palette-item ${i === state.paletteIdx ? 'sel' : ''}" data-pi="${i}">${esc(a.label)}</div>`).join('');
    $('palette-list').querySelectorAll('.palette-item').forEach((el) => el.addEventListener('click', () => { $('palette-modal').classList.remove('open'); state.paletteItems[Number(el.dataset.pi)]?.run(); }));
  }

  function connectSSE() {
    const es = new EventSource("/rudra/api/events");
    es.addEventListener('brain_state', (e) => { state.brain = JSON.parse(e.data); syncUI(); });
    es.addEventListener('rudra_eye_state', (e) => { state.rudraEye = JSON.parse(e.data); syncUI(); });
    es.addEventListener('brain_log', (e) => { state.brainLogs.push(JSON.parse(e.data)); if (state.view === 'doctor') renderLogs(); });
    es.addEventListener('rudra_eye_log', (e) => { state.eyeLogs.push(JSON.parse(e.data)); if (state.view === 'doctor') renderLogs(); });
    es.addEventListener('task_line', (e) => { const d = JSON.parse(e.data); state.task.lines.push(d); if (d.kind === 'step_ok') state.task.stepsOk++; renderTaskStream(); });
    es.addEventListener('task_state', (e) => { const p = JSON.parse(e.data); state.task.running = !!p.running; state.task.active = p.active; syncUI(); if (!p.running) api('/rudra/api/history').then((h) => { state.history = h.history || []; renderHistory(); }).catch(() => {}); });
    es.addEventListener('geo_command', (e) => { const cmd = JSON.parse(e.data); if (cmd.view) postRudraEyeView(cmd.view, cmd.label); });
    es.addEventListener('schedule_updated', () => loadHub());
    es.addEventListener('nodes_updated', () => loadHub());
    es.addEventListener('consent_required', (e) => { $('consent-modal-text').textContent = JSON.parse(e.data).message; $('consent-modal').classList.add('open'); });
    es.addEventListener('mcp_state', (e) => renderMcp(JSON.parse(e.data)));
  }

  function wire() {
    window.teamRoom = createTeamRoom(api, toast);
    wireCloud();
    document.querySelectorAll('.nav-btn, .m-btn').forEach((b) => b.addEventListener('click', () => switchView(b.dataset.view)));
    setCpKind('openai');
    document.querySelectorAll('.cp-lane').forEach((b) => b.addEventListener('click', () => setCpKind(b.dataset.cpKind)));
    $('btn-cp-test').addEventListener('click', cpTest);
    $('btn-cp-save').addEventListener('click', () => cpSave(false));
    $('btn-cp-save-activate').addEventListener('click', () => cpSave(true));
    $('btn-cp-new').addEventListener('click', resetCpForm);
    $('btn-cp-deactivate').addEventListener('click', cpDeactivate);
    document.querySelectorAll('.mode-btn').forEach((b) => b.addEventListener('click', () => { state.mode = b.dataset.mode; document.querySelectorAll('.mode-btn').forEach((x) => x.classList.toggle('active', x === b)); $('target-req-hint').textContent = state.mode === 'background' ? 'REQUIRED' : 'optional'; syncUI(); }));
    document.querySelectorAll('.qchip').forEach((c) => c.addEventListener('click', () => { $('prompt-input').value = c.dataset.prompt; if (c.dataset.fake === '1') $('chk-fake').checked = true; $('prompt-input').focus(); }));

    $('bridge-eye-jump').addEventListener('click', () => switchView('rudra-eye'));
    $('bridge-hub-jump').addEventListener('click', () => switchView('hub'));
    $('hero-eye-btn').addEventListener('click', () => switchView('rudra-eye'));
    $('btn-pair-quick').addEventListener('click', generatePairQR);
    $('btn-gen-pair').addEventListener('click', generatePairQR);
    $('btn-copy-pair').addEventListener('click', () => { navigator.clipboard.writeText($('pair-url').textContent); toast('Pairing URL copied.', 'ok'); });

    $('btn-brain-toggle').addEventListener('click', async () => {
      try {
        const on = state.brain.state === 'ready' || state.brain.state === 'booting';
        const r = await api(on ? '/rudra/api/brain/stop' : '/rudra/api/brain/start', { method: 'POST', body: { port: 8765 } });
        state.brain = r.status; syncUI(); toast(on ? 'Brain stopped.' : 'RUDRA-AI brain online.', on ? 'info' : 'ok');
      } catch (e) { toast(e.message, 'err'); }
    });
    $('hero-brain-btn').addEventListener('click', () => $('btn-brain-toggle').click());
    $('btn-reclaim-port').addEventListener('click', async () => { const r = await api('/rudra/api/brain/reclaim', { method: 'POST', body: { port: 8765 } }); state.brain = r.status; syncUI(); toast('Port 8765 reclaimed.', 'ok'); });
    $('btn-eye-toggle').addEventListener('click', async () => { const on = state.rudraEye.listening; const r = await api(on ? '/rudra/api/rudra-eye/stop' : '/rudra/api/rudra-eye/start', { method: 'POST' }); state.rudraEye = r.status; state.eyeLoadedSrc = ''; syncUI(); });
    $('btn-eye-startstop').addEventListener('click', () => $('btn-eye-toggle').click());
    $('btn-eye-overlay-start').addEventListener('click', startRudraEye);
    $('btn-eye-mode').addEventListener('click', () => { state.eyeEmbedMode = !state.eyeEmbedMode; $('btn-eye-mode').textContent = state.eyeEmbedMode ? 'Full Console' : 'Co-Pilot Embed'; state.eyeLoadedSrc = ''; syncUI(); });
    $('btn-eye-reset').addEventListener('click', () => postRudraEyeView({ camera: { lat: 20, lon: 20, altitude_m: 18000000, heading_deg: 0, pitch_deg: -90 }, layers: [], style: 'normal' }, 'Reset Earth'));
    $('btn-eye-cmd-go').addEventListener('click', () => { const t = $('eye-cmd-input').value.trim(); if (t) runOmni(t); });
    $('eye-cmd-input').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('btn-eye-cmd-go').click(); });
    $('btn-eye-layers-clear').addEventListener('click', () => { state.eyeActiveLayers.clear(); renderRudraEyeLayers(); postRudraEyeView({ layers: [], style: state.eyeStyle }, 'Clear Layers'); });
    document.querySelectorAll('.style-btn').forEach((b) => b.addEventListener('click', () => { state.eyeStyle = b.dataset.style; document.querySelectorAll('.style-btn').forEach((x) => x.classList.toggle('on', x === b)); postRudraEyeView({ style: state.eyeStyle, layers: Array.from(state.eyeActiveLayers) }, `Style ${state.eyeStyle}`); }));
    $('btn-eye-mcp-list').addEventListener('click', async () => { $('eye-mcp-out').textContent = 'Querying Rudra EYE /mcp…'; const r = await api('/rudra/api/rudra-eye/tools'); $('eye-mcp-out').textContent = JSON.stringify((r.result?.tools || r).slice ? (r.result.tools.map((t) => t.name)) : r, null, 2); });

    $('btn-demo-quick').addEventListener('click', async () => { await api('/rudra/api/brain/restart', { method: 'POST', body: { port: 8765, provider: 'fake:demo', decider: 'local' } }); runOmni('hi', true); });
    $('hero-demo-btn').addEventListener('click', () => $('btn-demo-quick').click());
    $('btn-run-omni').addEventListener('click', () => runOmni());
    $('btn-stop-task').addEventListener('click', () => api('/rudra/api/task/stop', { method: 'POST' }));
    $('btn-global-stop').addEventListener('click', () => api('/rudra/api/task/stop', { method: 'POST' }));
    $('prompt-input').addEventListener('keydown', (e) => { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); runOmni(); } });
    $('btn-refresh-windows').addEventListener('click', async () => { state.windows = (await api('/rudra/api/windows')).windows || []; renderWindows(); });
    $('btn-clear-stream').addEventListener('click', () => { state.task.lines = []; state.task.stepsOk = 0; $('task-stream').innerHTML = ''; $('stream-steps-chip').textContent = '0 steps'; });
    $('btn-clear-history').addEventListener('click', async () => { await api('/rudra/api/history/clear', { method: 'POST' }); state.history = []; renderHistory(); });
    $('hero-preview-btn').addEventListener('click', async () => { const r = await api('/rudra/api/capture/preview', { method: 'POST' }); if (r.ok) { $('preview-img').src = r.data_url; $('preview-meta').textContent = `${r.width}×${r.height}`; $('preview-card').style.display = 'block'; } else toast(r.error, 'err'); });
    $('btn-preview-refresh').addEventListener('click', () => $('hero-preview-btn').click());
    $('btn-preview-close').addEventListener('click', () => $('preview-card').style.display = 'none');

    $('btn-hud-toggle').addEventListener('click', () => toggleHud(true));
    $('hud-expand').addEventListener('click', () => toggleHud(false));
    $('hud-send').addEventListener('click', () => { const t = $('hud-input').value.trim(); if (t) { runOmni(t); $('hud-input').value = ''; } });
    $('hud-input').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('hud-send').click(); });
    $('hud-stop').addEventListener('click', () => api('/rudra/api/task/stop', { method: 'POST' }));

    $('btn-sch-add').addEventListener('click', async () => {
      const prompt = $('sch-prompt').value.trim();
      if (!prompt) return toast('Enter automation prompt.', 'err');
      await api('/rudra/api/schedules', { method: 'POST', body: { name: $('sch-name').value.trim() || prompt.slice(0, 32), prompt, route: /fly|flight|ship|earth|sat|iss|globe/i.test(prompt) ? 'geo' : 'desktop', interval_s: Number($('sch-interval').value || 1800) } });
      $('sch-prompt').value = ''; $('sch-name').value = ''; loadHub(); toast('24/7 automation saved.', 'ok');
    });
    document.querySelectorAll('[data-copy]').forEach((b) => b.addEventListener('click', () => { navigator.clipboard.writeText(b.dataset.copy); toast('Copied command.', 'ok'); }));
    $('btn-open-cfg-dir').addEventListener('click', () => api('/rudra/api/open-folder', { method: 'POST', body: { which: 'config' } }));

    async function saveProviderAndMaybeRestart(restart) {
      try {
        const r = await api('/rudra/api/config', { method: 'POST', body: { updates: { provider: $('custom-provider-input').value.trim() } } });
        if (r.config_file) state.configFile = r.config_file;
        if (r.config_effective) state.configEffective = r.config_effective;
        hydrateForms(); renderPresets(); syncUI();
        await loadCustomProviders();
        await refreshKeys();
        if (restart) {
          const br = await api('/rudra/api/brain/restart', { method: 'POST', body: { provider: '', decider: '' } });
          if (br.status) state.brain = br.status;
          syncUI();
          toast('Provider saved & brain restarted.', 'ok');
        } else {
          toast('Provider saved to config.toml.', 'ok');
        }
      } catch (e) { toast(e.message, 'err'); }
    }
    $('btn-save-provider').addEventListener('click', () => saveProviderAndMaybeRestart(true));
    $('btn-save-provider-only').addEventListener('click', () => saveProviderAndMaybeRestart(false));
    $('btn-catalog-refresh').addEventListener('click', () => loadCatalog(true));
    $('catalog-vendor').addEventListener('change', () => loadCatalog(false));
    $('catalog-vision').addEventListener('change', () => loadCatalog(false));
    $('catalog-tools').addEventListener('change', () => loadCatalog(false));
    $('catalog-search').addEventListener('input', renderCatalog);
    $('btn-probe-local').addEventListener('click', loadLocalServers);
    $('btn-freellmapi-open').addEventListener('click', () => {
      const url = $('btn-freellmapi-open').dataset.url || ($('freellmapi-url-input').value.trim() || '').replace(/\/v1\/?$/, '');
      if (url) window.open(url, '_blank');
    });
    $('btn-freellmapi-auto').addEventListener('click', async () => {
      try {
        const r = await api('/rudra/api/freellmapi/connect', { method: 'POST', body: freellmapiConnectPayload({ auto_local: true }) });
        await finishFreellmapiConnect(r, 'Local FreeLLMAPI auto-connected.');
      } catch (e) { toast(e.message, 'err'); }
    });
    $('btn-freellmapi-connect').addEventListener('click', async () => {
      try {
        const r = await api('/rudra/api/freellmapi/connect', { method: 'POST', body: freellmapiConnectPayload() });
        await finishFreellmapiConnect(r, 'FreeLLMAPI connected.');
      } catch (e) { toast(e.message, 'err'); }
    });
    $('btn-freellmapi-use').addEventListener('click', async () => {
      try {
        const r = await api('/rudra/api/freellmapi/connect', { method: 'POST', body: freellmapiConnectPayload({ set_provider: true, provider: 'openai-compatible:auto' }) });
        await finishFreellmapiConnect(r, 'FreeLLMAPI Auto active.');
        if (!(r.status?.running && r.status?.authenticated)) return;
        const br = await api('/rudra/api/brain/restart', { method: 'POST', body: { port: 8765, provider: '', decider: '' } });
        if (br.status) state.brain = br.status;
        syncUI();
        toast('FreeLLMAPI Auto active · brain restarted.', 'ok');
      } catch (e) { toast(e.message, 'err'); }
    });

    $('cfg-risk-threshold').addEventListener('input', (e) => $('risk-thresh-val').textContent = Number(e.target.value).toFixed(2));
    $('btn-save-safety').addEventListener('click', async () => { await api('/rudra/api/config', { method: 'POST', body: { updates: { decider: $('cfg-decider').value.trim(), risk_check: $('cfg-risk-check').value, risk_threshold: Number($('cfg-risk-threshold').value), max_seconds: Number($('cfg-max-seconds').value), max_edge: Number($('cfg-max-edge').value), jpeg_quality: Number($('cfg-jpeg-q').value), confirmations: $('cfg-confirmations').checked, risk_fast_path: $('cfg-risk-fast-path').checked, app_notes: $('cfg-app-notes').checked, log_sessions: $('cfg-log-sessions').checked } } }); toast('Safety config saved.', 'ok'); });
    $('btn-consent-revoke-all').addEventListener('click', async () => { await api('/rudra/api/consent/revoke', { method: 'POST', body: { service: '*' } }); loadConsent(); });
    $('btn-note-add').addEventListener('click', async () => { await api('/rudra/api/notes', { method: 'POST', body: { app: $('note-app').value.trim(), note: $('note-text').value.trim() } }); $('note-text').value = ''; loadNotes(); });
    $('btn-notes-clear').addEventListener('click', async () => { await api('/rudra/api/notes/clear', { method: 'POST' }); loadNotes(); });
    $('btn-save-voice').addEventListener('click', async () => { await api('/rudra/api/config', { method: 'POST', body: { updates: { stt: $('cfg-stt').value.trim(), stt_language: $('cfg-stt-lang').value.trim(), stt_early: $('cfg-stt-early').value } } }); toast('Voice settings saved.', 'ok'); });
    $('btn-mcp-toggle').addEventListener('click', async () => { const r = await api(state.mcp.running ? '/rudra/api/mcp/stop' : '/rudra/api/mcp/start', { method: 'POST', body: { port: 8766 } }); renderMcp(r.status); });
    $('btn-copy-mcp-token').addEventListener('click', () => { navigator.clipboard.writeText(state.mcp.token || ''); toast('MCP token copied.', 'ok'); });
    $('btn-run-doctor').addEventListener('click', runDoctor);
    $('btn-reload-toml').addEventListener('click', loadRawToml);
    $('btn-save-toml').addEventListener('click', async () => { try { await api('/rudra/api/config/raw', { method: 'POST', body: { text: $('raw-toml-editor').value } }); toast('config.toml saved.', 'ok'); } catch (e) { toast(e.message, 'err'); } });
    $('btn-consent-cancel').addEventListener('click', async () => { $('consent-modal').classList.remove('open'); await api('/rudra/api/task/consent', { method: 'POST', body: { allow: false } }); });
    $('btn-consent-accept').addEventListener('click', async () => { $('consent-modal').classList.remove('open'); await api('/rudra/api/task/consent', { method: 'POST', body: { allow: true } }); });
    $('btn-ping-modal').addEventListener('click', () => { $('ping-output-box').style.display = 'none'; $('ping-modal').classList.add('open'); });
    $('btn-ping-close').addEventListener('click', () => $('ping-modal').classList.remove('open'));
    $('btn-ping-go').addEventListener('click', async () => { $('ping-output-box').style.display = 'block'; $('ping-output-box').textContent = 'Pinging…'; const r = await api('/rudra/api/doctor/ping', { method: 'POST', body: { spec: $('ping-spec-input').value.trim() } }); $('ping-output-box').textContent = r.output; });

    $('btn-open-palette').addEventListener('click', openPalette);
    $('palette-modal').addEventListener('click', (e) => { if (e.target === $('palette-modal')) $('palette-modal').classList.remove('open'); });
    $('palette-input').addEventListener('input', () => { state.paletteIdx = 0; renderPalette(); });
    $('palette-input').addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown') { e.preventDefault(); state.paletteIdx = (state.paletteIdx + 1) % Math.max(1, state.paletteItems.length); renderPalette(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); state.paletteIdx = (state.paletteIdx - 1 + Math.max(1, state.paletteItems.length)) % Math.max(1, state.paletteItems.length); renderPalette(); }
      else if (e.key === 'Enter') { e.preventDefault(); $('palette-modal').classList.remove('open'); state.paletteItems[state.paletteIdx]?.run(); }
    });
    window.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openPalette(); }
      else if (e.key === 'Escape') { ['palette-modal', 'ping-modal', 'consent-modal'].forEach((id) => $(id).classList.remove('open')); }
    });
  }

  async function init() {
    if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
    heroOrb = new window.RudraOrb($('hero-orb'));
    railOrb = new window.RudraOrb($('rail-orb'), { mini: true });
    hudOrb = new window.RudraOrb($('hud-orb'), { mini: true });
    wireSpotlights();
    wire();
    try {
      const b = await api('/rudra/api/bootstrap');
      state.brain = b.brain; state.rudraEye = b.rudra_eye; state.brainLogs = b.brain_logs || []; state.eyeLogs = b.rudra_eye_logs || [];
      state.task.running = !!b.task?.running; state.task.active = b.task?.active; state.task.lines = b.task?.lines || []; state.task.stepsOk = state.task.active?.steps_ok || 0;
      state.configFile = b.config_file || {}; state.configEffective = b.config_effective || {};
      state.keys = b.keys || []; state.consent = b.consent || []; state.presets = b.presets || [];
      state.freellmapi = b.freellmapi || {};
      state.customProviders = b.custom_providers || state.customProviders || {};
      state.geoPresets = b.geo_presets || []; state.history = b.history || [];
      state.schedules = b.schedules || []; state.nodes = b.nodes || [];
      connectSSE();
      refreshCloud();
      setInterval(() => { if (state.view === 'hub') { refreshCloud(); loadHub(); } }, 3000);
      renderMcp(b.mcp || {}); renderPresets(); renderKeys(); renderHistory(); renderGeoPresets(); renderRudraEyeLayers(); renderHub(); renderLogs(); renderFreellmapi(b.freellmapi || {}); renderCustomProviders(state.customProviders); hydrateForms(); syncUI();
      api('/rudra/api/windows').then((w) => { state.windows = w.windows || []; renderWindows(); }).catch(() => {});
    } catch (e) {
      if (e.status === 401) {
        $('hub-login').showModal();
        return;
      }
      toast(`Bootstrap failed: ${e.message}`, 'err');
    }
    loadFreellmapiStatus();
  }
  window.addEventListener('DOMContentLoaded', init);
})();
