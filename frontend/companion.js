// ==============================================================================
// BHUMI AI — Minimal Desktop Companion Controller & Real-Time Backend Sync
// Connects directly to the single authoritative BHUMI FastAPI brain.
// ==============================================================================

const API_BASE = window.location.origin;

let wsAvatar = null;
let wsConnected = false;
let lifecycleState = 'ACTIVE_CONVERSATION';
let wakeWordEnabled = true;
let dndEnabled = false;
let manualMute = false;
let subtitlesEnabled = true;
let currentMicMode = 'browser';
let micAvailable = true;
let isListening = false;
let isSpeaking = false;
let voiceSpeed = 1.05;
let voiceVolume = 1.0;
let lastWakeTs = 0;

let speechRecognizer = null;
let wakeRecognizer = null;
let currentAudio = null;
let playbackSeq = 0;
let idleReactionCount = 0;
let pendingConfirmToken = null;
let subtitleHideTimer = null;

// Notify any open full console tab so Companion claims primary TTS output without double echo
const busChannel = ('BroadcastChannel' in window) ? new BroadcastChannel('bhumi_companion_bus') : null;
if (busChannel) {
  busChannel.postMessage({ type: 'companion_active', ts: Date.now() });
  setInterval(() => busChannel.postMessage({ type: 'companion_active', ts: Date.now() }), 3000);
}

document.addEventListener('DOMContentLoaded', async () => {
  if (window.BhumiAvatar) {
    window.BhumiAvatar.init('#bhumiCompanionStage');
  }
  bindUiControls();
  initSpeechEngines();
  connectAvatarWebSocket();
  await loadCompanionConfig();
});

function reportClientState(payload) {
  const msg = { type: 'client_state', source: 'companion_ui', ...payload };
  if (wsAvatar && wsAvatar.readyState === WebSocket.OPEN) {
    try {
      wsAvatar.send(JSON.stringify(msg));
      return;
    } catch (e) {}
  }
  fetch(`${API_BASE}/api/avatar/client-state`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }).catch(() => {});
}

function sendWindowAction(action, value = null, extra = {}) {
  return fetch(`${API_BASE}/api/companion/window`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, value, ...extra }),
  }).catch(() => {});
}

function setStatusUI(stateUpper, expression, labelOverride = null, isError = false) {
  const norm = String(stateUpper || 'IDLE').toUpperCase();
  const dot = document.getElementById('compStateDot');
  const lbl = document.getElementById('compStateLabel');
  const stopBtn = document.getElementById('compStopVoiceBtn');
  const sleepBtn = document.getElementById('compSleepBtn');
  const micBtn = document.getElementById('compMicBtn');

  if (window.BhumiAvatar) {
    window.BhumiAvatar.setState(norm);
    if (expression) window.BhumiAvatar.setExpression(expression);
  }
  if (dot) {
    dot.className = 'comp-dot';
    if (norm === 'LISTENING') dot.classList.add('listening');
    else if (norm === 'THINKING') dot.classList.add('thinking');
    else if (norm === 'SPEAKING') dot.classList.add('speaking');
    else if (norm === 'SLEEPING') dot.classList.add('sleeping');
    else if (norm === 'ERROR' || isError) dot.classList.add('error');
  }
  if (lbl) {
    lbl.textContent = labelOverride || `BHUMI • ${norm}`;
  }
  if (stopBtn) stopBtn.style.display = isSpeaking ? 'inline-block' : 'none';
  if (sleepBtn) {
    const sleeping = lifecycleState === 'WAKE_WORD_ONLY' || norm === 'SLEEPING';
    sleepBtn.textContent = sleeping ? 'Wake' : 'Sleep';
    sleepBtn.classList.toggle('active', sleeping);
  }
  if (micBtn) {
    micBtn.classList.toggle('listening', isListening);
    micBtn.classList.toggle('error', !micAvailable);
  }
}

function showSubtitle(text, isError = false, autoFadeMs = 0) {
  const box = document.getElementById('compSubtitleBox');
  if (!box) return;
  if (subtitleHideTimer) {
    clearTimeout(subtitleHideTimer);
    subtitleHideTimer = null;
  }
  if (!text || (!subtitlesEnabled && !isError)) {
    box.style.display = 'none';
    return;
  }
  box.textContent = text;
  box.className = isError ? 'comp-subtitle error' : 'comp-subtitle';
  box.style.display = 'block';
  box.scrollTop = box.scrollHeight;
  if (autoFadeMs > 0) {
    subtitleHideTimer = setTimeout(() => {
      if (!isSpeaking) box.style.display = 'none';
    }, autoFadeMs);
  }
}

function connectAvatarWebSocket() {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  try {
    wsAvatar = new WebSocket(`${proto}//${window.location.host}/ws/avatar`);
    wsAvatar.onopen = () => {
      wsConnected = true;
      fetch(`${API_BASE}/api/avatar/state`)
        .then(r => r.json())
        .then(applyBackendSnapshot)
        .catch(() => {});
    };
    wsAvatar.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'avatar_state') {
          applyBackendSnapshot(msg);
        } else if (msg.type === 'lifecycle_state') {
          lifecycleState = msg.state || lifecycleState;
          if (lifecycleState === 'WAKE_WORD_ONLY' || lifecycleState === 'DO_NOT_DISTURB') {
            stopSpeech();
            stopListening(false);
          }
          setStatusUI(lifecycleState === 'ACTIVE_CONVERSATION' ? 'IDLE' : 'SLEEPING', null);
        } else if (msg.type === 'wake_only') {
          handleDesktopWakePayload(msg);
        } else if (msg.type === 'wake_command' && msg.response) {
          handleBackendResponse(msg.response);
        } else if (msg.type === 'whatsapp_incoming' && msg.message) {
          const askMsg = msg.ask_prompt || `${msg.message.sender} ka WhatsApp par naya message aaya hai, read karun?`;
          showSubtitle(askMsg, false, 11000);
          setStatusUI('HAPPY', 'curious', 'BHUMI • WHATSAPP');
          if (!msg.silent && lifecycleState === 'ACTIVE_CONVERSATION') {
            speakCompanion(askMsg, 'warm', 'curious', false, () => {
              if (!isListening && lifecycleState === 'ACTIVE_CONVERSATION') toggleListening();
            });
          }
        } else if (msg.type === 'notification' && msg.event) {
          const ev = msg.event;
          if (ev.kind === 'whatsapp') return;
          const nMsg = ev.message || ev.title || 'Notification';
          showSubtitle(nMsg, false, 9000);
          setStatusUI('HAPPY', 'warm_smile', `BHUMI • ${(ev.kind || 'ALERT').toUpperCase()}`);
          if (!ev.silent) {
            speakCompanion(nMsg, 'warm', 'warm_smile', false, () => setStatusUI('IDLE', 'warm_smile'));
          }
        } else if (msg.type === 'companion_command' && msg.window) {
          applyWindowSettingsToDOM(msg.window);
        }
      } catch (e) {}
    };
    wsAvatar.onclose = () => {
      wsConnected = false;
      isListening = false;
      isSpeaking = false;
      setStatusUI('ERROR', 'empathetic', 'BACKEND DISCONNECTED', true);
      showSubtitle('Backend server disconnected — retrying connection...', true);
      setTimeout(connectAvatarWebSocket, 3500);
    };
  } catch (e) {
    setStatusUI('ERROR', 'empathetic', 'WS ERROR', true);
    setTimeout(connectAvatarWebSocket, 3500);
  }
}

function applyBackendSnapshot(snap) {
  if (!snap) return;
  const st = String(snap.state || 'IDLE').toUpperCase();
  // Local speaking playback retains SPEAKING until audio ends
  if (isSpeaking && st !== 'SLEEPING' && st !== 'ERROR') return;
  if (isListening && st !== 'THINKING' && st !== 'SLEEPING') return;

  if (st === 'ERROR') {
    setStatusUI('ERROR', 'empathetic', 'ERROR • CHECK STATUS', true);
    if (snap.error_message || snap.subtitle) showSubtitle(snap.error_message || snap.subtitle, true);
    return;
  }
  setStatusUI(st, snap.expression || 'warm_smile');
  if (window.BhumiAvatar && snap.gesture) {
    window.BhumiAvatar.setGesture(snap.gesture);
  }
  if (snap.subtitle && st !== 'THINKING') {
    showSubtitle(snap.subtitle, false);
  }
}

function applyWindowSettingsToDOM(win) {
  if (!win) return;
  const transparentBg = Boolean(win.transparent_bg ?? true);
  document.body.classList.toggle('cutout-mode', transparentBg);
  document.body.classList.toggle('translucent-mode', !transparentBg);
  if (window.BhumiAvatar) {
    window.BhumiAvatar.setCutoutMode(transparentBg);
    window.BhumiAvatar.setQuality(win.animation_quality || 'balanced');
  }
  const stage = document.getElementById('bhumiCompanionStage');
  const sizeScale = Number(win.size ?? 1.0);
  if (stage) stage.style.transform = `scale(${sizeScale.toFixed(2)})`;
  document.body.classList.toggle('compact-mode', Boolean(win.compact_mode));
  subtitlesEnabled = Boolean(win.subtitles ?? true);

  const pinBtn = document.getElementById('compPinBtn');
  if (pinBtn) pinBtn.classList.toggle('active', Boolean(win.always_on_top));

  const setMap = [
    ['compSizeRange', String(sizeScale)],
    ['compQualitySelect', String(win.animation_quality || 'balanced')],
    ['compOpacityRange', String(win.transparency ?? 0.96)],
  ];
  setMap.forEach(([id, v]) => { const el = document.getElementById(id); if (el) el.value = v; });

  const chkMap = [
    ['compSetAlwaysOnTop', Boolean(win.always_on_top)],
    ['compSetCutout', transparentBg],
    ['compSetClickThrough', Boolean(win.click_through)],
    ['compSetSubtitles', subtitlesEnabled],
  ];
  chkMap.forEach(([id, v]) => { const el = document.getElementById(id); if (el) el.checked = v; });
}

async function loadCompanionConfig() {
  try {
    const [stRes, pRes, srvRes, csRes] = await Promise.all([
      fetch(`${API_BASE}/api/settings`),
      fetch(`${API_BASE}/api/personality`),
      fetch(`${API_BASE}/api/services/status`),
      fetch(`${API_BASE}/api/companion/status`),
    ]);
    const st = (await stRes.json()).settings || {};
    const pers = await pRes.json();
    const srv = await srvRes.json();
    const cs = await csRes.json();

    wakeWordEnabled = Boolean(st.wake_word_enabled ?? true);
    dndEnabled = Boolean(st.dnd_enabled);
    manualMute = Boolean(st.manual_mute);
    voiceSpeed = Number(st.voice_speed ?? 1.05);
    voiceVolume = Number(st.voice_volume ?? 1.0);
    lifecycleState = cs.avatar?.state === 'SLEEPING' ? 'WAKE_WORD_ONLY' : (srv.lifecycle_state || 'ACTIVE_CONVERSATION');

    applyWindowSettingsToDOM(cs.window);

    if (window.BhumiAvatar) {
      window.BhumiAvatar.setExpressionIntensity(pers.expression_intensity ?? st.expression_intensity ?? 1.0);
      if (st.avatar_plugin) window.BhumiAvatar.switchPlugin(st.avatar_plugin);
    }

    const els = {
      compVoiceSelect: st.voice_name || 'hi-IN-SwaraNeural',
      compSpeedRange: String(voiceSpeed),
      compExprIntRange: String(pers.expression_intensity ?? 1.0),
      compJealousIntRange: String(pers.jealousy_intensity ?? 0.85),
      compPersonalitySelect: pers.personality_intensity || 'playfully_jealous',
      compPluginSelect: st.avatar_plugin || 'bhumi-holo-avatar',
    };
    Object.entries(els).forEach(([id, val]) => { const e = document.getElementById(id); if (e) e.value = val; });

    const ww = document.getElementById('compSetWakeWord');
    const au = document.getElementById('compSetAutostart');
    const dn = document.getElementById('compSetDnd');
    if (ww) ww.checked = wakeWordEnabled;
    if (au) au.checked = Boolean(srv.startup?.enabled ?? st.windows_autostart_enabled);
    if (dn) dn.checked = dndEnabled;

    if (wakeWordEnabled) startWakeWord();
  } catch (e) {
    setStatusUI('ERROR', 'empathetic', 'BACKEND OFFLINE', true);
    showSubtitle('Unable to reach BHUMI backend.', true);
  }
}

function bindUiControls() {
  const dragEl = document.getElementById('compDragArea');
  if (dragEl) {
    dragEl.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      sendWindowAction('start_drag');
    });
  }
  const resizeEl = document.getElementById('compResizeGrip');
  if (resizeEl) {
    resizeEl.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      e.stopPropagation();
      sendWindowAction('start_resize');
    });
  }

  document.getElementById('compCompactBtn')?.addEventListener('click', () => {
    const next = !document.body.classList.contains('compact-mode');
    document.body.classList.toggle('compact-mode', next);
    sendWindowAction(next ? 'compact' : 'full');
  });

  document.getElementById('compPinBtn')?.addEventListener('click', () => {
    const pinBtn = document.getElementById('compPinBtn');
    const next = !pinBtn.classList.contains('active');
    pinBtn.classList.toggle('active', next);
    sendWindowAction('always_on_top', next);
  });

  document.getElementById('compHideBtn')?.addEventListener('click', () => sendWindowAction('hide'));
  document.getElementById('compMinBtn')?.addEventListener('click', () => sendWindowAction('minimize'));
  document.getElementById('compExitBtn')?.addEventListener('click', () => sendWindowAction('exit'));

  const drawer = document.getElementById('compSettingsDrawer');
  document.getElementById('compSettingsBtn')?.addEventListener('click', () => drawer?.classList.toggle('open'));
  document.getElementById('compCloseSettingsBtn')?.addEventListener('click', () => drawer?.classList.remove('open'));

  // Clicking BHUMI reacts softly or opens dialogue without firing unintended system actions
  document.getElementById('compCharacterArea')?.addEventListener('click', async () => {
    if (lifecycleState === 'WAKE_WORD_ONLY' || lifecycleState === 'DO_NOT_DISTURB') {
      await fetch(`${API_BASE}/api/lifecycle/wake`, { method: 'POST' });
      lifecycleState = 'ACTIVE_CONVERSATION';
      setStatusUI('HAPPY', 'warm_smile', 'BHUMI • AWAKE');
      showSubtitle('Haan ji! Boliye, main sun rahi hoon.', false, 4500);
      toggleListening();
      return;
    }
    idleReactionCount += 1;
    if (window.BhumiAvatar) window.BhumiAvatar.triggerReaction();
    if (!isListening && !isSpeaking) {
      const notes = ['Haan ji? Boliye!', 'Main yahin hoon! Kuch poochna hai?', 'Hehe, click kiya? Boliye kya kaam hai!'];
      showSubtitle(notes[idleReactionCount % notes.length], false, 3200);
    }
  });

  document.getElementById('compMicBtn')?.addEventListener('click', toggleListening);
  document.getElementById('compStopVoiceBtn')?.addEventListener('click', () => {
    stopSpeech();
    setStatusUI('IDLE', 'warm_smile');
  });

  document.getElementById('compSleepBtn')?.addEventListener('click', async () => {
    const sleeping = lifecycleState === 'WAKE_WORD_ONLY';
    const ep = sleeping ? '/api/lifecycle/wake' : '/api/lifecycle/sleep';
    if (!sleeping) stopSpeech();
    const res = await fetch(`${API_BASE}${ep}`, { method: 'POST' });
    const data = await res.json();
    lifecycleState = data.state;
    setStatusUI(lifecycleState === 'ACTIVE_CONVERSATION' ? 'IDLE' : 'SLEEPING', 'warm_smile');
    showSubtitle(sleeping ? 'Good to see you again! Boliye.' : 'Sleep mode ON — say "Bhumi" to wake.', false, 3500);
  });

  const inp = document.getElementById('compChatInput');
  document.getElementById('compSendBtn')?.addEventListener('click', () => {
    const q = (inp?.value || '').trim();
    if (!q) return;
    inp.value = '';
    sendCommand(q, 'text');
  });
  inp?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') document.getElementById('compSendBtn')?.click();
  });

  // Settings drawer live bindings
  document.getElementById('compSizeRange')?.addEventListener('input', (e) => {
    const val = Number(e.target.value);
    const stage = document.getElementById('bhumiCompanionStage');
    if (stage) stage.style.transform = `scale(${val.toFixed(2)})`;
    sendWindowAction('size', val);
  });
  document.getElementById('compQualitySelect')?.addEventListener('change', (e) => {
    window.BhumiAvatar?.setQuality(e.target.value);
    sendWindowAction('animation_quality', e.target.value);
  });
  document.getElementById('compSetAlwaysOnTop')?.addEventListener('change', (e) => sendWindowAction('always_on_top', e.target.checked));
  document.getElementById('compSetCutout')?.addEventListener('change', (e) => {
    applyWindowSettingsToDOM({ transparent_bg: e.target.checked });
    sendWindowAction('transparent_bg', e.target.checked);
  });
  document.getElementById('compOpacityRange')?.addEventListener('input', (e) => sendWindowAction('opacity', Number(e.target.value)));
  document.getElementById('compSetClickThrough')?.addEventListener('change', (e) => sendWindowAction('click_through', e.target.checked));
  document.getElementById('compSetSubtitles')?.addEventListener('change', (e) => {
    subtitlesEnabled = e.target.checked;
    saveSetting('companion_subtitles', subtitlesEnabled);
  });
  document.getElementById('compVoiceSelect')?.addEventListener('change', (e) => saveSetting('voice_name', e.target.value));
  document.getElementById('compSpeedRange')?.addEventListener('change', (e) => {
    voiceSpeed = Number(e.target.value);
    saveSetting('voice_speed', voiceSpeed);
  });
  document.getElementById('compExprIntRange')?.addEventListener('change', (e) => {
    const v = Number(e.target.value);
    window.BhumiAvatar?.setExpressionIntensity(v);
    savePersonality({ expression_intensity: v });
  });
  document.getElementById('compJealousIntRange')?.addEventListener('change', (e) => {
    savePersonality({ jealousy_intensity: Number(e.target.value) });
  });
  document.getElementById('compPersonalitySelect')?.addEventListener('change', (e) => {
    savePersonality({ personality_intensity: e.target.value });
  });
  document.getElementById('compMicModeSelect')?.addEventListener('change', (e) => {
    currentMicMode = e.target.value;
    restartWakeWord();
  });
  document.getElementById('compSetWakeWord')?.addEventListener('change', (e) => {
    wakeWordEnabled = e.target.checked;
    saveSetting('wake_word_enabled', wakeWordEnabled);
    if (wakeWordEnabled) startWakeWord();
    else stopWakeWord();
  });
  document.getElementById('compSetAutostart')?.addEventListener('change', (e) => {
    fetch(`${API_BASE}/api/system/startup`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: e.target.checked, companion_mode: true }),
    }).catch(() => {});
  });
  document.getElementById('compSetDnd')?.addEventListener('change', async (e) => {
    dndEnabled = e.target.checked;
    await fetch(`${API_BASE}/api/lifecycle/dnd?enabled=${dndEnabled ? 'true' : 'false'}`, { method: 'POST' });
    if (dndEnabled) stopSpeech();
  });
  document.getElementById('compPluginSelect')?.addEventListener('change', (e) => {
    window.BhumiAvatar?.switchPlugin(e.target.value);
    saveSetting('avatar_plugin', e.target.value);
  });
  document.getElementById('compResetPosBtn')?.addEventListener('click', () => sendWindowAction('reset_position'));
  document.getElementById('compEnablePermsBtn')?.addEventListener('click', async () => {
    await fetch(`${API_BASE}/api/permissions/enable-all`, { method: 'POST' }).catch(() => {});
    if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
      navigator.mediaDevices.getUserMedia({ audio: true }).then(s => s.getTracks().forEach(t => t.stop())).catch(() => {});
    }
    showSubtitle('Desktop, browser aur mic permissions enable ho gayi hain!', false, 4500);
    restartWakeWord();
  });
  document.getElementById('compOpenConsoleBtn')?.addEventListener('click', () => window.open(`${API_BASE}/`, '_blank'));
}

async function saveSetting(key, value) {
  const updates = {};
  updates[key] = value;
  await fetch(`${API_BASE}/api/settings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates }),
  }).catch(() => {});
}

async function savePersonality(payload) {
  await fetch(`${API_BASE}/api/personality`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }).catch(() => {});
}

// ==============================================================================
// SPEECH INPUT, WAKE WORD ("BHUMI") & INTERRUPTIBLE SPEAKING
// ==============================================================================
const STRICT_WAKE_RE = /(?:\b(?:(?:hey|ok|okay|hi|hello|suno|oye|sun|yo|he|ha|arre|are|a|o)\s+)?(?:bh?[uo]{1,2}m[iey]{1,3}|bhumika|bhoomika|bhume|bhomi|bhoom|bhum|ph[uo]{1,2}m[iey]{1,3})(?:\s+(?:ji|please|plz))?\b|(?:(?:हे|है|ए|हाय|ओके|सुनो|ओये|अरे)\s+)?(?:भूमि|भूमी|भुमि|भुमी|भूमिका|भुमिका|भोमी|बुमी|भूमे)(?:\s+जी)?)/i;
const ACTIVE_WAKE_RE = STRICT_WAKE_RE;
const _WAKE_PHONETIC_REF = ['bhumi', 'bhoomi', 'bhoomee', 'bhumee', 'bhomi', 'boomi', 'bumi', 'phoomi'];
const _WAKE_ANTI_SPOOF = /^(?:booming|boom|roommate|room|human|filming|bloom|blooming|gloom|broom|mummy|dummy|tummy|yummy)$/i;
let wakePendingTimer = null;

function _levenshteinSim(a, b) {
  if (!a || !b) return 0;
  const m = a.length;
  const n = b.length;
  const dp = Array.from({ length: m + 1 }, () => new Array(n + 1).fill(0));
  for (let i = 0; i <= m; i++) dp[i][0] = i;
  for (let j = 0; j <= n; j++) dp[0][j] = j;
  for (let i = 1; i <= m; i++) {
    for (let j = 1; j <= n; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      dp[i][j] = Math.min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost);
    }
  }
  return 1 - dp[m][n] / Math.max(m, n);
}

function matchWakeTranscript(transcript) {
  const txt = (transcript || '').trim();
  if (!txt) return null;
  const regex = lifecycleState === 'ACTIVE_CONVERSATION' ? ACTIVE_WAKE_RE : STRICT_WAKE_RE;
  const found = regex.exec(txt);
  if (found) {
    const after = txt.slice(found.index + found[0].length).replace(/^[\s,.:;!?।-]+/, '').trim();
    const before = txt.slice(0, found.index).replace(/[\s,.:;!?।-]+$/, '').trim();
    return { matched: txt, cmd: after || before };
  }
  // Phonetic similarity fallback for short ASR misspellings of "Bhumi"
  const clean = txt.replace(/[^\w\s]/g, ' ').trim();
  const words = clean ? clean.split(/\s+/) : [];
  if (!words.length || words.length > 4) return null;
  let idx = 0;
  if (words.length >= 2 && /^(hey|ok|okay|hi|hello|suno|oye|sun|yo|he|ha|arre|are)$/i.test(words[0])) idx = 1;
  const tok = (words[idx] || '').toLowerCase();
  if (tok.length < 3 || _WAKE_ANTI_SPOOF.test(tok) || !/^(b|p|f|v)/.test(tok)) return null;
  let best = 0;
  for (const ref of _WAKE_PHONETIC_REF) {
    const s = _levenshteinSim(tok, ref);
    if (s > best) best = s;
  }
  if (best >= 0.78) {
    const cmd = words.slice(idx + 1).join(' ').trim();
    return { matched: txt, cmd };
  }
  return null;
}

function initSpeechEngines() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    currentMicMode = 'desktop';
    const sel = document.getElementById('compMicModeSelect');
    if (sel) sel.value = 'desktop';
    return;
  }
  try {
    speechRecognizer = new SR();
    speechRecognizer.continuous = false;
    speechRecognizer.interimResults = false;
    speechRecognizer.maxAlternatives = 4;
    speechRecognizer.lang = 'en-IN';

    speechRecognizer.onstart = () => {
      micAvailable = true;
      isListening = true;
      setStatusUI('LISTENING', 'curious', 'BHUMI • LISTENING...');
      reportClientState({ state: 'LISTENING', mic_active: true, source: 'browser_mic' });
    };
    speechRecognizer.onresult = (ev) => {
      const text = ev.results?.[0]?.[0]?.transcript || '';
      stopListening(true);
      if (text) sendCommand(text, 'voice_wake');
    };
    speechRecognizer.onerror = (ev) => {
      isListening = false;
      reportClientState({ state: 'IDLE', mic_active: false, source: 'browser_mic' });
      if (['not-allowed', 'audio-capture', 'service-not-allowed', 'network'].includes(ev.error)) {
        micAvailable = false;
        setStatusUI('ERROR', 'empathetic', 'MIC UNAVAILABLE', true);
        showSubtitle(`Browser mic (${ev.error}) — switching to PC desktop mic.`, true, 3500);
        currentMicMode = 'desktop';
        const sel = document.getElementById('compMicModeSelect');
        if (sel) sel.value = 'desktop';
      } else {
        setStatusUI('IDLE', 'warm_smile');
      }
    };
    speechRecognizer.onend = () => {
      if (isListening) stopListening(false);
    };
  } catch (e) {
    speechRecognizer = null;
  }
}

function toggleListening() {
  if (isSpeaking) {
    // Interrupt speech cleanly when user starts talking!
    stopSpeech();
  }
  if (isListening) {
    stopListening(false);
    return;
  }
  pauseWakeWord();
  if (currentMicMode === 'desktop' || !speechRecognizer) {
    listenViaBackendMic();
    return;
  }
  try {
    speechRecognizer.start();
  } catch (e) {
    listenViaBackendMic();
  }
}

async function listenViaBackendMic() {
  isListening = true;
  setStatusUI('LISTENING', 'curious', 'BHUMI • LISTENING (PC MIC)...');
  try {
    const res = await fetch(`${API_BASE}/api/voice/listen?speak_output=false`, { method: 'POST' });
    const data = await res.json();
    isListening = false;
    if (data.success && data.query) {
      micAvailable = true;
      handleBackendResponse(data.response || data);
    } else if (data.message && data.message.toLowerCase().includes('microphone')) {
      micAvailable = false;
      setStatusUI('ERROR', 'empathetic', 'MIC UNAVAILABLE', true);
      showSubtitle(data.message, true, 4000);
    } else {
      setStatusUI(lifecycleState === 'WAKE_WORD_ONLY' ? 'SLEEPING' : 'IDLE', 'warm_smile');
      if (data.message && lifecycleState === 'ACTIVE_CONVERSATION') showSubtitle(data.message, false, 3000);
    }
  } catch (e) {
    isListening = false;
    micAvailable = false;
    setStatusUI('ERROR', 'empathetic', 'VOICE ENGINE OFFLINE', true);
  } finally {
    resumeWakeWord();
  }
}

function stopListening(keepWakePaused = false) {
  isListening = false;
  if (speechRecognizer) {
    try { speechRecognizer.stop(); } catch (e) {}
  }
  reportClientState({ state: lifecycleState === 'WAKE_WORD_ONLY' ? 'SLEEPING' : 'IDLE', mic_active: false, source: 'companion_mic' });
  if (!isSpeaking) setStatusUI(lifecycleState === 'WAKE_WORD_ONLY' ? 'SLEEPING' : 'IDLE', 'warm_smile');
  if (!keepWakePaused) resumeWakeWord();
}

function startWakeWord() {
  if (!wakeWordEnabled) return;
  if (currentMicMode === 'desktop' || !('SpeechRecognition' in window || 'webkitSpeechRecognition' in window)) {
    fetch(`${API_BASE}/api/voice/wake/start`, { method: 'POST' }).catch(() => {});
    return;
  }
  if (wakeRecognizer || isListening || isSpeaking) return;
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  try {
    wakeRecognizer = new SR();
    wakeRecognizer.continuous = true;
    wakeRecognizer.interimResults = true;
    wakeRecognizer.maxAlternatives = 6;
    wakeRecognizer.lang = 'en-IN';
    const SGL = window.SpeechGrammarList || window.webkitSpeechGrammarList;
    if (SGL) {
      try {
        const g = new SGL();
        g.addFromString('#JSGF V1.0; grammar wake; public <wake> = bhumi | bhoomi | bhumi open youtube | bhumi open whatsapp | bhumi open calculator;', 1);
        wakeRecognizer.grammars = g;
      } catch (e) {}
    }

    const dispatchWake = (cmd) => {
      if (wakePendingTimer) {
        clearTimeout(wakePendingTimer);
        wakePendingTimer = null;
      }
      const now = Date.now();
      if (now - lastWakeTs < 1700) return;
      lastWakeTs = now;
      if (isSpeaking) stopSpeech();
      lifecycleState = 'ACTIVE_CONVERSATION';
      if (cmd) sendCommand(cmd, 'voice_wake');
      else sendCommand('bhumi', 'voice_wake', true);
    };

    wakeRecognizer.onresult = (ev) => {
      if (!wakeWordEnabled || isListening || dndEnabled) return;
      const list = ev.results[ev.results.length - 1];
      let hit = null;
      for (let i = 0; i < list.length; i++) {
        const res = matchWakeTranscript(list[i].transcript || '');
        if (res) { hit = res; break; }
      }
      if (!hit) return;

      if (list.isFinal) {
        dispatchWake(hit.cmd);
      } else {
        // Settle briefly (380ms) on interim wake so standalone "Bhumi" fires fast while "Bhumi open ..." completes cleanly
        if (wakePendingTimer) clearTimeout(wakePendingTimer);
        const capturedCmd = hit.cmd;
        wakePendingTimer = setTimeout(() => {
          if (wakeWordEnabled && !isListening && !dndEnabled) dispatchWake(capturedCmd);
        }, 380);
      }
    };
    wakeRecognizer.onerror = (ev) => {
      if (['network', 'not-allowed', 'service-not-allowed', 'audio-capture'].includes(ev.error)) {
        stopWakeWord();
        currentMicMode = 'desktop';
        const sel = document.getElementById('compMicModeSelect');
        if (sel) sel.value = 'desktop';
        fetch(`${API_BASE}/api/voice/wake/start`, { method: 'POST' }).catch(() => {});
      }
    };
    wakeRecognizer.onend = () => {
      wakeRecognizer = null;
      if (wakeWordEnabled && currentMicMode === 'browser' && !isSpeaking && !isListening) {
        setTimeout(startWakeWord, 180);
      }
    };
    wakeRecognizer.start();
  } catch (e) {
    wakeRecognizer = null;
  }
}

function pauseWakeWord() {
  if (wakePendingTimer) {
    clearTimeout(wakePendingTimer);
    wakePendingTimer = null;
  }
  if (wakeRecognizer) {
    try { wakeRecognizer.onend = null; wakeRecognizer.stop(); } catch (e) {}
    wakeRecognizer = null;
  }
  fetch(`${API_BASE}/api/voice/wake/pause`, { method: 'POST' }).catch(() => {});
}

function resumeWakeWord() {
  if (!wakeWordEnabled || isSpeaking || isListening) return;
  if (currentMicMode === 'desktop') {
    fetch(`${API_BASE}/api/voice/wake/resume`, { method: 'POST' }).catch(() => {});
  } else {
    setTimeout(startWakeWord, 220);
  }
}

function stopWakeWord() {
  if (wakePendingTimer) {
    clearTimeout(wakePendingTimer);
    wakePendingTimer = null;
  }
  if (wakeRecognizer) {
    try { wakeRecognizer.onend = null; wakeRecognizer.stop(); } catch (e) {}
    wakeRecognizer = null;
  }
  fetch(`${API_BASE}/api/voice/wake/stop`, { method: 'POST' }).catch(() => {});
}

function restartWakeWord() {
  stopWakeWord();
  if (wakeWordEnabled) startWakeWord();
}

function handleDesktopWakePayload(payload) {
  if (!wakeWordEnabled || dndEnabled) return;
  if (isSpeaking) stopSpeech();
  lifecycleState = 'ACTIVE_CONVERSATION';
  showSubtitle(payload.message || 'Haan ji! Boliye.');
  setStatusUI('LISTENING', 'warm_smile', 'BHUMI • LISTENING...');
  listenViaBackendMic();
}

async function sendCommand(query, inputSource = 'text', listenAfter = false) {
  stopSpeech();
  setStatusUI('THINKING', 'curious', 'BHUMI • THINKING...');
  try {
    const res = await fetch(`${API_BASE}/api/command`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, speak_output: false, input_source: inputSource }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    handleBackendResponse(data, listenAfter);
  } catch (e) {
    setStatusUI('ERROR', 'empathetic', 'BACKEND DISCONNECTED', true);
    showSubtitle('Backend server reachable nahi hai. Connection check karein.', true);
  }
}

function showConfirmationStrip(msg, token, candidates = []) {
  pendingConfirmToken = token;
  const strip = document.getElementById('compConfirmStrip');
  const txt = document.getElementById('compConfirmMsg');
  const row = document.getElementById('compConfirmBtns');
  if (!strip || !txt || !row) return;
  txt.textContent = msg;
  row.innerHTML = '';

  const resolve = async (approve, chosen = null) => {
    strip.classList.remove('open');
    const r = await fetch(`${API_BASE}/api/confirm`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: pendingConfirmToken, chosen_recipient: chosen, approve }),
    });
    handleBackendResponse(await r.json());
  };

  if (Array.isArray(candidates) && candidates.length) {
    candidates.forEach(c => {
      const b = document.createElement('button');
      b.className = 'comp-pill-btn';
      b.textContent = c;
      b.onclick = () => resolve(true, c);
      row.appendChild(b);
    });
  } else {
    const yes = document.createElement('button');
    yes.className = 'comp-pill-btn';
    yes.textContent = 'Confirm';
    yes.onclick = () => resolve(true);
    row.appendChild(yes);
  }
  const no = document.createElement('button');
  no.className = 'comp-pill-btn';
  no.textContent = 'Cancel';
  no.onclick = () => resolve(false);
  row.appendChild(no);
  strip.classList.add('open');
}

function handleBackendResponse(data, listenAfter = false) {
  if (!data || data.ignored) return;
  if (data.lifecycle_state) lifecycleState = data.lifecycle_state;

  const msg = data.message || 'Done!';
  const tts = data.tts_text || msg;
  const expr = data.avatar_expression || 'warm_smile';
  const mood = data.mood || 'warm';
  const targetSt = data.sleep_mode ? 'SLEEPING' : (data.avatar_state || 'IDLE');

  const targetUrl = data.url || (data.data && data.data.url);
  const serverOpened = Boolean(data.data && data.data.server_opened);
  let blockedUrl = null;
  if (targetUrl && !serverOpened) {
    try {
      const opened = window.open(targetUrl, '_blank');
      if (!opened || opened.closed) blockedUrl = targetUrl;
    } catch (e) {
      blockedUrl = targetUrl;
    }
  }

  if (data.require_confirmation || data.data?.require_confirmation) {
    showConfirmationStrip(msg, data.confirmation_token || data.data?.confirmation_token, data.candidates || []);
  }

  showSubtitle(msg, false);
  if (blockedUrl) {
    const box = document.getElementById('compSubtitleBox');
    if (box) {
      const a = document.createElement('a');
      a.href = blockedUrl;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.className = 'comp-pill-btn';
      a.style.marginLeft = '8px';
      a.textContent = 'Open Link';
      box.appendChild(a);
    }
  }
  if (data.wake_only) {
    setStatusUI('HAPPY', 'warm_smile', 'BHUMI • AWAKE');
    speakCompanion(tts, mood, expr, false, () => toggleListening());
    return;
  }

  const shouldListenFollowup = Boolean(
    listenAfter ||
    (data.data && (data.data.awaiting_reply || data.data.awaiting_send_text))
  );
  speakCompanion(tts, mood, expr, Boolean(data.sleep_mode), () => {
    setStatusUI(targetSt, expr);
    if (shouldListenFollowup && lifecycleState === 'ACTIVE_CONVERSATION') {
      toggleListening();
    } else {
      resumeWakeWord();
    }
  });
}

function stopSpeech() {
  playbackSeq += 1;
  isSpeaking = false;
  if (currentAudio) {
    try { currentAudio.pause(); currentAudio.onended = null; currentAudio.onerror = null; } catch (e) {}
    currentAudio = null;
  }
  if ('speechSynthesis' in window) {
    try { window.speechSynthesis.cancel(); } catch (e) {}
  }
  window.BhumiAvatar?.setSynthSpeaking(false);
  reportClientState({ state: lifecycleState === 'WAKE_WORD_ONLY' ? 'SLEEPING' : 'IDLE', audio_active: false, source: 'companion_tts' });
  const stopBtn = document.getElementById('compStopVoiceBtn');
  if (stopBtn) stopBtn.style.display = 'none';
}

function speakCompanion(text, mood, expression, allowSleepFarewell, onDone) {
  const blocked = manualMute || dndEnabled || (lifecycleState !== 'ACTIVE_CONVERSATION' && !allowSleepFarewell);
  if (!text || blocked) {
    if (onDone) onDone();
    return;
  }
  stopSpeech();
  const seq = playbackSeq;
  pauseWakeWord();

  const finish = () => {
    if (seq !== playbackSeq) return;
    isSpeaking = false;
    window.BhumiAvatar?.setSynthSpeaking(false);
    reportClientState({
      state: lifecycleState === 'WAKE_WORD_ONLY' ? 'SLEEPING' : 'IDLE',
      expression: 'warm_smile',
      audio_active: false,
      source: 'companion_tts',
    });
    if (onDone) onDone();
  };

  try {
    const url = `${API_BASE}/api/tts?text=${encodeURIComponent(text)}&mood=${encodeURIComponent(mood)}&expression=${encodeURIComponent(expression || '')}&allow_sleep_farewell=${allowSleepFarewell ? 'true' : 'false'}`;
    const audio = new Audio(url);
    audio.volume = Math.max(0, Math.min(1, voiceVolume));
    window.BhumiAvatar?.attachAudioElement(audio);
    currentAudio = audio;

    audio.onplaying = () => {
      if (seq !== playbackSeq) return;
      isSpeaking = true;
      setStatusUI('SPEAKING', expression, 'BHUMI • SPEAKING...');
      reportClientState({ state: 'SPEAKING', expression, audio_active: true, source: 'companion_tts' });
    };
    audio.onended = () => {
      if (currentAudio === audio) currentAudio = null;
      finish();
    };
    audio.onerror = () => {
      currentAudio = null;
      speakFallbackSynth(text, seq, expression, finish);
    };
    audio.play().catch(() => {
      currentAudio = null;
      speakFallbackSynth(text, seq, expression, finish);
    });
  } catch (e) {
    speakFallbackSynth(text, seq, expression, finish);
  }
}

function speakFallbackSynth(text, seq, expression, finish) {
  if (seq !== playbackSeq || !('speechSynthesis' in window)) {
    finish();
    return;
  }
  const u = new SpeechSynthesisUtterance(text);
  u.lang = /[\u0900-\u097F]/.test(text) ? 'hi-IN' : 'en-IN';
  u.rate = Math.max(0.7, Math.min(1.5, voiceSpeed));
  u.volume = voiceVolume;
  u.onstart = () => {
    isSpeaking = true;
    window.BhumiAvatar?.setSynthSpeaking(true);
    setStatusUI('SPEAKING', expression, 'BHUMI • SPEAKING...');
    reportClientState({ state: 'SPEAKING', expression, audio_active: true, source: 'companion_webspeech' });
  };
  u.onboundary = (ev) => {
    window.BhumiAvatar?.pulseSpeechBoundary(ev.charLength || 4);
  };
  u.onend = finish;
  u.onerror = () => {
    setStatusUI('ERROR', 'empathetic', 'AUDIO PLAYBACK ERROR', true);
    finish();
  };
  window.speechSynthesis.speak(u);
}
