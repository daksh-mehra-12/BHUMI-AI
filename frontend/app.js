// ==============================================================================
// BHUMI AI V3.0 - 3D Holographic Engine, Emotional Intelligence & Wake Word Core
// ==============================================================================

const API_BASE = window.location.origin;

// Global Runtime State
let currentAppMode = 'immersive'; // 'immersive' | 'companion' | 'control'
let currentTab = 'dashboard';
let isListening = false;
let isSpeaking = false;
let sessionActivated = false;
let wakeWordEnabled = true;
let desktopWakeActive = false;
let currentMicMode = 'browser'; // auto-switches to 'desktop' when physical mic available
let ambientAudioCtx = null;
let ambientAudioPlaying = false;
let currentEnvironmentTheme = 'auto';
let currentAvatarOutfit = 'cardigan';
let voiceDiagPoller = null;
let camVisionEnabled = false;
let camStream = null;
let camVideoEl = null;
let camCanvasEl = null;
let camSyncTimer = null;
let camGazeTimer = null;
let camLastPulseTs = 0;
let camFaceDetector = (typeof window !== 'undefined' && 'FaceDetector' in window)
  ? new window.FaceDetector({ fastMode: true, maxDetectedFaces: 1 })
  : null;

let speechRecognizer = null;
let wakeRecognizer = null;
let wsTelemetry = null;
let wsVoice = null;
let wsAvatar = null;
let wsConnected = false;
let companionActiveLastTs = 0;

const companionBus = ('BroadcastChannel' in window) ? new BroadcastChannel('bhumi_companion_bus') : null;
if (companionBus) {
  companionBus.onmessage = (ev) => {
    if (ev.data && ev.data.type === 'companion_active') {
      companionActiveLastTs = Date.now();
    }
  };
}

let pomodoroInterval = null;
let pomodoroRemaining = 25 * 60;
let pomodoroRunning = false;

let lastUserActivityTs = Date.now();
let pendingIdleTimer = null;
let currentCpuUsage = 0;

// Lifecycle State Machine (mirrors backend LifecycleManager)
let lifecycleState = 'ACTIVE_CONVERSATION'; // ACTIVE_CONVERSATION | GOODBYE_PROCESSING | WAKE_WORD_ONLY | DO_NOT_DISTURB | APPLICATION_SHUTDOWN
let manualMute = false;
let dndEnabled = false;
let conversationTimeoutSec = 120;
let lastWakeHandledTs = 0;
let voiceVolume = 1.0;
let voiceSpeed = 1.05;

// Emotion & 3D Theme State
let currentBhumiMood = 'warm';
let currentUserEmotion = 'neutral';
let currentExpression = 'warm_smile';
let aiVisualState = 'online'; // 'online' | 'listening' | 'thinking' | 'speaking' | 'sleeping' | 'dnd'

const WAKE_WORD_REGEX = /(?:\b(?:(?:hey|ok|okay|hi|hello|suno|oye|sun|yo|he|ha|arre|are|a|o)\s+)?(?:bh?[uo]{1,2}m[iey]{1,3}|bhumika|bhoomika|bhume|bhomi|bhoom|bhum|ph[uo]{1,2}m[iey]{1,3})(?:\s+(?:ji|please|plz))?\b|(?:(?:हे|है|ए|हाय|ओके|सुनो|ओये|अरे)\s+)?(?:भूमि|भूमी|भुमि|भुमी|भूमिका|भुमिका|भोमी|बुमी|भूमे)(?:\s+जी)?)/i;
const STRICT_WAKE_WORD_REGEX = WAKE_WORD_REGEX;
const _APP_WAKE_PHONETIC_REF = ['bhumi', 'bhoomi', 'bhoomee', 'bhumee', 'bhomi', 'boomi', 'bumi', 'phoomi'];
const _APP_WAKE_ANTI_SPOOF = /^(?:booming|boom|roommate|room|human|filming|bloom|blooming|gloom|broom|mummy|dummy|tummy|yummy)$/i;
let _appWakePendingTimer = null;

function _appLevenshteinSim(a, b) {
  if (!a || !b) return 0;
  const m = a.length, n = b.length;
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

function matchAppWakeTranscript(transcript) {
  const txt = (transcript || '').trim();
  if (!txt) return null;
  const regex = (lifecycleState === 'ACTIVE_CONVERSATION') ? WAKE_WORD_REGEX : STRICT_WAKE_WORD_REGEX;
  const found = regex.exec(txt);
  if (found) {
    const after = txt.slice(found.index + found[0].length).replace(/^[\s,.:;!?।-]+/, '').trim();
    const before = txt.slice(0, found.index).replace(/[\s,.:;!?।-]+$/, '').trim();
    return { matched: txt, cmd: after || before };
  }
  const clean = txt.replace(/[^\w\s]/g, ' ').trim();
  const words = clean ? clean.split(/\s+/) : [];
  if (!words.length || words.length > 4) return null;
  let idx = 0;
  if (words.length >= 2 && /^(hey|ok|okay|hi|hello|suno|oye|sun|yo|he|ha|arre|are)$/i.test(words[0])) idx = 1;
  const tok = (words[idx] || '').toLowerCase();
  if (tok.length < 3 || _APP_WAKE_ANTI_SPOOF.test(tok) || !/^(b|p|f|v)/.test(tok)) return null;
  let best = 0;
  for (const ref of _APP_WAKE_PHONETIC_REF) {
    const s = _appLevenshteinSim(tok, ref);
    if (s > best) best = s;
  }
  if (best >= 0.78) {
    return { matched: txt, cmd: words.slice(idx + 1).join(' ').trim() };
  }
  return null;
}

const MOOD_PALETTES = {
  online:     { primary: [0, 240, 255],   secondary: [139, 92, 246],  accentHex: '#00f0ff', label: 'Warm & Ready' },
  warm:       { primary: [0, 240, 255],   secondary: [168, 85, 247],  accentHex: '#00f0ff', label: 'Warm' },
  empathetic: { primary: [251, 113, 133], secondary: [245, 158, 11],  accentHex: '#fb7185', label: 'Empathetic ♥' },
  cheerful:   { primary: [52, 211, 153],  secondary: [251, 191, 36],  accentHex: '#34d399', label: 'Cheerful ✨' },
  playful:    { primary: [236, 72, 153],  secondary: [34, 211, 238],  accentHex: '#ec4899', label: 'Playful 😄' },
  jealous:    { primary: [244, 114, 182], secondary: [168, 85, 247],  accentHex: '#f472b6', label: 'Playfully Jealous 😏' },
  sulking:    { primary: [244, 114, 182], secondary: [129, 140, 248], accentHex: '#f472b6', label: 'Cute Sulk 🙄' },
  shy:        { primary: [253, 164, 175], secondary: [56, 189, 248],  accentHex: '#fda4af', label: 'Shy Smile 😌' },
  curious:    { primary: [245, 158, 11],  secondary: [34, 211, 238],  accentHex: '#f59e0b', label: 'Curious Tease 🤨' },
  focused:    { primary: [99, 102, 241],  secondary: [0, 240, 255],   accentHex: '#818cf8', label: 'Focused 🎯' },
  calm:       { primary: [56, 189, 248],  secondary: [45, 212, 191],  accentHex: '#38bdf8', label: 'Calm 🌊' },
  inspired:   { primary: [192, 132, 252], secondary: [251, 191, 36],  accentHex: '#c084fc', label: 'Inspired ⚡' },
  listening:  { primary: [244, 63, 94],   secondary: [0, 240, 255],   accentHex: '#f43f5e', label: 'Listening...' },
  thinking:   { primary: [129, 140, 248], secondary: [192, 132, 252], accentHex: '#818cf8', label: 'Thinking...' },
  speaking:   { primary: [34, 211, 238],  secondary: [16, 185, 129],  accentHex: '#22d3ee', label: 'Speaking' },
  sleeping:   { primary: [71, 85, 105],   secondary: [99, 102, 241],  accentHex: '#64748b', label: 'Sleeping' },
  dnd:        { primary: [148, 163, 184], secondary: [71, 85, 105],   accentHex: '#94a3b8', label: 'Do Not Disturb' },
};

// ==============================================================================
// BOOTSTRAP
// ==============================================================================
document.addEventListener('DOMContentLoaded', async () => {
  initClock();
  initTabs();
  initChatInputs();
  init3DStarfield();
  if (window.BhumiAvatar) {
    window.BhumiAvatar.init('#immersiveAvatarStage');
  } else {
    init3DBhumiOrb();
  }
  initSpeechRecognition();
  initWaveform();
  initWebSocketTelemetry();
  initWebSocketVoice();
  initWebSocketAvatar();
  initWebSocketWhatsApp();
  loadInitialData();
  await loadPrivacySettings();
  await initImmersiveAndVoiceDefaults();
  setupTodoListener();
  setupFirstClickActivation();
  bindGlobalModeShortcuts();

  // Periodic backup telemetry ONLY if WebSocket drops
  setInterval(() => {
    if (!wsConnected) fetchTelemetry();
  }, 6000);

  // Check idle proactive companion every 35s
  pendingIdleTimer = setInterval(checkIdleCompanion, 35000);
});

function setupFirstClickActivation() {
  const banner = document.getElementById('wakeUnlockBanner');
  const orbTrigger = document.getElementById('orbClickTrigger');
  const immTrigger = document.getElementById('immStageClickWrap');
  [orbTrigger, immTrigger].forEach(el => {
    if (!el) return;
    el.addEventListener('click', () => {
      if (window.BhumiAvatar) window.BhumiAvatar.triggerReaction();
      if (!sessionActivated) {
        activateBhumiSession();
      } else {
        toggleSpeech();
      }
    });
  });

  // First click anywhere in the document unlocks audio + starts BHUMI seamlessly
  const onceHandler = (e) => {
    if (e.target && e.target.closest && e.target.closest('#wakeWordBtn')) return;
    if (!sessionActivated) {
      activateBhumiSession();
    }
    document.removeEventListener('click', onceHandler);
  };
  document.addEventListener('click', onceHandler);
  if (banner) {
    banner.addEventListener('click', (e) => {
      e.stopPropagation();
      activateBhumiSession();
    });
  }
}

async function activateBhumiSession() {
  const firstRun = !sessionActivated;
  sessionActivated = true;
  lastUserActivityTs = Date.now();

  const banner = document.getElementById('wakeUnlockBanner');
  if (banner) banner.classList.add('hidden');

  if (!firstRun) return;
  playChime('wake');

  // Always ensure wake word engine runs if toggle is enabled
  if (wakeWordEnabled) {
    startWakeEngine();
  }
  if (!camVisionEnabled && window._bhumiAutoCamAllowed !== false) {
    initWebcamVision(true);
  }

  // Proactive greeting if Companion Mode is enabled
  const companion = document.getElementById('companionToggle');
  if (companion && companion.checked) {
    try {
      const res = await fetch(`${API_BASE}/api/bhumi/greet`);
      const data = await res.json();
      if (data && data.message) {
        updateEmotionHUD(data.user_emotion || 'neutral', data.bhumi_mood || 'warm');
        const ttsMsg = data.tts_text || data.message;
        speakBrowser(ttsMsg, data.bhumi_mood || 'warm', null, () => {
          appendChatMessage('ai', data.message);
        });
      }
    } catch (err) {
      console.warn('Proactive greet error:', err);
    }
  }
}

function ensureWakeStarted() {
  sessionActivated = true;
  const banner = document.getElementById('wakeUnlockBanner');
  if (banner) banner.classList.add('hidden');
  if (wakeWordEnabled && !wakeRecognizer && !desktopWakeActive) {
    startWakeEngine();
  }
}

// ==============================================================================
// AUDIO CHIME SYNTHESIZER (Zero dependencies via Web Audio API)
// ==============================================================================
let audioCtx = null;
function playChime(type = 'wake') {
  try {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) return;
    if (!audioCtx) audioCtx = new AudioContextClass();
    if (audioCtx.state === 'suspended') audioCtx.resume();

    const now = audioCtx.currentTime;
    const osc = audioCtx.createOscillator();
    const gain = audioCtx.createGain();
    osc.connect(gain);
    gain.connect(audioCtx.destination);

    if (type === 'wake') {
      osc.type = 'sine';
      osc.frequency.setValueAtTime(520, now);
      osc.frequency.exponentialRampToValueAtTime(880, now + 0.14);
      gain.gain.setValueAtTime(0.08, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.28);
      osc.start(now);
      osc.stop(now + 0.29);
    } else {
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(660, now);
      osc.frequency.exponentialRampToValueAtTime(440, now + 0.12);
      gain.gain.setValueAtTime(0.05, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.18);
      osc.start(now);
      osc.stop(now + 0.19);
    }
  } catch (e) {
    // Ignore audio context autoplay guard
  }
}

// ==============================================================================
// 3D HOLOGRAPHIC STARFIELD & BHUMI NEURAL ORB ENGINE
// ==============================================================================
function init3DStarfield() {
  const canvas = document.getElementById('bgCanvas3D');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');

  let w = canvas.width = window.innerWidth;
  let h = canvas.height = window.innerHeight;
  let mx = 0, my = 0;

  window.addEventListener('resize', () => {
    w = canvas.width = window.innerWidth;
    h = canvas.height = window.innerHeight;
  });
  window.addEventListener('mousemove', (e) => {
    mx = (e.clientX / w - 0.5) * 2;
    my = (e.clientY / h - 0.5) * 2;
  });

  const stars = Array.from({ length: 130 }, () => ({
    x: (Math.random() - 0.5) * 2,
    y: (Math.random() - 0.5) * 2,
    z: Math.random() * 1.5 + 0.2,
    r: Math.random() * 1.8 + 0.5,
    hue: Math.random() > 0.5 ? '0, 240, 255' : '168, 85, 247',
  }));

  function renderBg() {
    ctx.clearRect(0, 0, w, h);
    for (const s of stars) {
      s.z -= 0.0016;
      if (s.z <= 0.12) {
        s.z = 1.6;
        s.x = (Math.random() - 0.5) * 2;
        s.y = (Math.random() - 0.5) * 2;
      }
      const px = w * 0.5 + ((s.x - mx * 0.06) / s.z) * (w * 0.42);
      const py = h * 0.5 + ((s.y - my * 0.06) / s.z) * (h * 0.42);
      const alpha = Math.min(0.85, (1.6 - s.z) * 0.55);
      const rad = s.r / s.z;
      ctx.beginPath();
      ctx.arc(px, py, Math.max(0.5, rad), 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${s.hue}, ${alpha})`;
      ctx.fill();
    }
    requestAnimationFrame(renderBg);
  }
  renderBg();
}

function init3DBhumiOrb() {
  const canvas = document.getElementById('bhumiOrb3D');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const size = 260;
  canvas.width = size * dpr;
  canvas.height = size * dpr;
  ctx.scale(dpr, dpr);

  // Fibonacci lattice 3D sphere points
  const N = 340;
  const points = [];
  const goldenRatio = (1 + Math.sqrt(5)) / 2;
  for (let i = 0; i < N; i++) {
    const theta = (2 * Math.PI * i) / goldenRatio;
    const phi = Math.acos(1 - (2 * (i + 0.5)) / N);
    points.push({
      bx: Math.cos(theta) * Math.sin(phi),
      by: Math.sin(theta) * Math.sin(phi),
      bz: Math.cos(phi),
      phase: Math.random() * Math.PI * 2,
    });
  }

  let rotY = 0;
  let rotX = 0.25;
  let tiltTargetX = 0, tiltTargetY = 0;
  let t = 0;

  const stage = document.getElementById('orbStageCard');
  if (stage) {
    stage.addEventListener('mousemove', (e) => {
      const rect = stage.getBoundingClientRect();
      tiltTargetY = ((e.clientX - rect.left) / rect.width - 0.5) * 0.7;
      tiltTargetX = ((e.clientY - rect.top) / rect.height - 0.5) * 0.7;
    });
    stage.addEventListener('mouseleave', () => {
      tiltTargetX = 0;
      tiltTargetY = 0;
    });
  }

  function project(x, y, z, radius) {
    const fov = 340;
    const scale = fov / (fov + z * radius + 110);
    return {
      sx: size / 2 + x * radius * scale,
      sy: size / 2 + y * radius * scale,
      scale,
      z,
    };
  }

  function renderOrb() {
    ctx.clearRect(0, 0, size, size);
    t += 0.032;

    const activeKey = aiVisualState !== 'online' ? aiVisualState : currentBhumiMood;
    const pal = MOOD_PALETTES[activeKey] || MOOD_PALETTES.warm;
    const [r1, g1, b1] = pal.primary;
    const [r2, g2, b2] = pal.secondary;

    let spinSpeed = 0.011;
    let pulseAmp = 0.035;
    if (aiVisualState === 'listening') { spinSpeed = 0.026; pulseAmp = 0.14; }
    else if (aiVisualState === 'thinking') { spinSpeed = 0.035; pulseAmp = 0.08; }
    else if (aiVisualState === 'speaking') { spinSpeed = 0.022; pulseAmp = 0.17; }
    else if (aiVisualState === 'sleeping' || aiVisualState === 'dnd') { spinSpeed = 0.0025; pulseAmp = 0.012; }

    rotY += spinSpeed + tiltTargetY * 0.03;
    rotX += (0.28 + tiltTargetX - rotX) * 0.06;

    const baseRadius = 74;

    // Inner holographic core glow
    const grad = ctx.createRadialGradient(size / 2, size / 2, 4, size / 2, size / 2, 95);
    grad.addColorStop(0, `rgba(${r1}, ${g1}, ${b1}, ${aiVisualState === 'speaking' ? 0.55 : 0.34})`);
    grad.addColorStop(0.55, `rgba(${r2}, ${g2}, ${b2}, 0.14)`);
    grad.addColorStop(1, 'rgba(0, 0, 0, 0)');
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(size / 2, size / 2, 95, 0, Math.PI * 2);
    ctx.fill();

    // 3 Gyroscopic 3D Orbital Rings
    const ringConfigs = [
      { rx: t * 0.55, ry: t * 0.4, rad: 96, color: `rgba(${r1}, ${g1}, ${b1}, 0.42)` },
      { rx: -t * 0.45 + 1.1, ry: t * 0.65, rad: 103, color: `rgba(${r2}, ${g2}, ${b2}, 0.36)` },
      { rx: t * 0.3 + 2.2, ry: -t * 0.5, rad: 88, color: `rgba(255, 255, 255, 0.18)` },
    ];
    for (const rc of ringConfigs) {
      ctx.beginPath();
      const segs = 48;
      for (let i = 0; i <= segs; i++) {
        const a = (i / segs) * Math.PI * 2;
        const px0 = Math.cos(a);
        const py0 = Math.sin(a);
        const pz0 = 0;
        // Rotate around X & Y
        const y1 = py0 * Math.cos(rc.rx) - pz0 * Math.sin(rc.rx);
        const z1 = py0 * Math.sin(rc.rx) + pz0 * Math.cos(rc.rx);
        const x2 = px0 * Math.cos(rc.ry) + z1 * Math.sin(rc.ry);
        const z2 = -px0 * Math.sin(rc.ry) + z1 * Math.cos(rc.ry);
        const pr = project(x2, y1, z2, rc.rad);
        if (i === 0) ctx.moveTo(pr.sx, pr.sy);
        else ctx.lineTo(pr.sx, pr.sy);
      }
      ctx.strokeStyle = rc.color;
      ctx.lineWidth = 1.25;
      ctx.stroke();
    }

    // Rotate & project neural sphere nodes
    const cosY = Math.cos(rotY), sinY = Math.sin(rotY);
    const cosX = Math.cos(rotX), sinX = Math.sin(rotX);

    const projected = [];
    for (const pt of points) {
      const wave = 1 + Math.sin(t * 3.5 + pt.phase + pt.by * 4) * pulseAmp;
      const vx = pt.bx * wave;
      const vy = pt.by * wave;
      const vz = pt.bz * wave;

      // Rotate Y
      const x1 = vx * cosY - vz * sinY;
      const z1 = vx * sinY + vz * cosY;
      // Rotate X
      const y2 = vy * cosX - z1 * sinX;
      const z2 = vy * sinX + z1 * cosX;

      const pr = project(x1, y2, z2, baseRadius);
      projected.push(pr);
    }

    // Depth sort back-to-front
    projected.sort((a, b) => b.z - a.z);

    // Subtle neural synapse connections on front hemisphere nodes
    const frontNodes = projected.filter(p => p.z < 0.25).slice(0, 36);
    ctx.lineWidth = 0.6;
    for (let i = 0; i < frontNodes.length; i++) {
      for (let j = i + 1; j < frontNodes.length; j++) {
        const dx = frontNodes[i].sx - frontNodes[j].sx;
        const dy = frontNodes[i].sy - frontNodes[j].sy;
        const distSq = dx * dx + dy * dy;
        if (distSq < 460) {
          ctx.beginPath();
          ctx.moveTo(frontNodes[i].sx, frontNodes[i].sy);
          ctx.lineTo(frontNodes[j].sx, frontNodes[j].sy);
          ctx.strokeStyle = `rgba(${r1}, ${g1}, ${b1}, ${(1 - distSq / 460) * 0.28})`;
          ctx.stroke();
        }
      }
    }

    // Draw particles
    for (let i = 0; i < projected.length; i++) {
      const p = projected[i];
      const depthAlpha = Math.max(0.14, Math.min(0.98, 0.62 - p.z * 0.45));
      const useSecondary = i % 3 === 0;
      const cr = useSecondary ? r2 : r1;
      const cg = useSecondary ? g2 : g1;
      const cb = useSecondary ? b2 : b1;
      const dotSize = Math.max(0.9, p.scale * (p.z < 0 ? 2.1 : 1.3));

      ctx.beginPath();
      ctx.arc(p.sx, p.sy, dotSize, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${cr}, ${cg}, ${cb}, ${depthAlpha})`;
      ctx.fill();
    }

    requestAnimationFrame(renderOrb);
  }
  renderOrb();
}

// ==============================================================================
// EMOTIONAL INTELLIGENCE & HUD MOOD SYNC
// ==============================================================================
function updateEmotionHUD(userEmotion, bhumiMood) {
  if (userEmotion) currentUserEmotion = userEmotion.toLowerCase();
  if (bhumiMood) currentBhumiMood = bhumiMood.toLowerCase();

  const moodEl = document.getElementById('bhumiMoodLabel');
  const emoEl = document.getElementById('userEmotionLabel');
  const heroEqPill = document.getElementById('heroEqPill');

  if (moodEl) moodEl.innerText = currentBhumiMood;
  if (emoEl) emoEl.innerText = currentUserEmotion;

  const immMood = document.getElementById('immMoodLabel');
  const immExpr = document.getElementById('immExprLabel');
  if (immMood) immMood.textContent = currentBhumiMood.charAt(0).toUpperCase() + currentBhumiMood.slice(1);
  if (immExpr) immExpr.textContent = `• ${currentExpression}`;

  const pal = MOOD_PALETTES[currentBhumiMood] || MOOD_PALETTES.warm;
  document.documentElement.style.setProperty('--orb-accent', pal.accentHex);

  if (heroEqPill) {
    heroEqPill.innerHTML = `<i class="fa-solid fa-heart"></i> ${pal.label}`;
    heroEqPill.style.borderColor = pal.accentHex;
    heroEqPill.style.color = pal.accentHex;
  }
}

function setAiState(state, text) {
  aiVisualState = state.toLowerCase();
  if (window.BhumiAvatar) {
    window.BhumiAvatar.setState(aiVisualState);
  }
  const badge = document.getElementById('aiStateBadge');
  const stateText = document.getElementById('aiStateText');
  const orbLabel = document.getElementById('orbStateCaption');
  const immDot = document.getElementById('immStatusDot');
  const immText = document.getElementById('immStatusText');
  const immMic = document.getElementById('immMicBtn');
  const immBarge = document.getElementById('immBargeInBtn');

  if (stateText) stateText.innerText = text;
  if (badge) {
    badge.className = 'ai-state-badge';
    if (aiVisualState === 'listening') badge.classList.add('badge-listening');
    if (aiVisualState === 'speaking') badge.classList.add('badge-speaking');
    if (aiVisualState === 'sleeping') badge.classList.add('badge-sleeping');
    if (aiVisualState === 'dnd') badge.classList.add('badge-dnd');
  }
  if (immDot) {
    immDot.className = 'imm-status-dot';
    if (['listening', 'speaking', 'thinking', 'sleeping'].includes(aiVisualState)) {
      immDot.classList.add(aiVisualState);
    }
  }
  if (immText) {
    if (aiVisualState === 'listening') immText.textContent = 'LISTENING...';
    else if (aiVisualState === 'speaking') immText.textContent = 'SPEAKING...';
    else if (aiVisualState === 'thinking') immText.textContent = 'THINKING...';
    else if (aiVisualState === 'sleeping') immText.textContent = wakeWordEnabled ? 'SLEEPING • SAY "BHUMI"' : 'SLEEPING (WAKE OFF)';
    else if (aiVisualState === 'dnd') immText.textContent = 'DO NOT DISTURB';
    else immText.textContent = lifecycleState === 'ACTIVE_CONVERSATION' ? 'ACTIVE • NO WAKE NEEDED' : 'READY • SAY "BHUMI"';
  }
  if (immMic) immMic.classList.toggle('listening', aiVisualState === 'listening');
  if (immBarge) immBarge.style.display = aiVisualState === 'speaking' ? 'inline-flex' : 'none';
  if (orbLabel) {
    if (aiVisualState === 'listening') orbLabel.innerText = 'LISTENING...';
    else if (aiVisualState === 'speaking') orbLabel.innerText = 'SPEAKING...';
    else if (aiVisualState === 'thinking') orbLabel.innerText = 'THINKING...';
    else if (aiVisualState === 'sleeping') orbLabel.innerText = wakeWordEnabled ? 'SLEEPING • SAY "BHUMI"' : 'SLEEPING (WAKE OFF)';
    else if (aiVisualState === 'dnd') orbLabel.innerText = 'DO NOT DISTURB';
    else orbLabel.innerText = wakeWordEnabled ? 'SAY "BHUMI"' : 'TAP TO SPEAK';
  }
}

function applyLifecycleState(newState) {
  if (!newState) return;
  lifecycleState = newState;
  const sleepBtn = document.getElementById('sleepBtn');
  const sleepLbl = document.getElementById('sleepBtnLabel');
  if (sleepBtn) sleepBtn.classList.toggle('pill-active', newState === 'WAKE_WORD_ONLY');
  if (sleepLbl) sleepLbl.textContent = newState === 'WAKE_WORD_ONLY' ? 'Wake' : 'Sleep';

  if (newState === 'WAKE_WORD_ONLY' || newState === 'GOODBYE_PROCESSING') {
    stopListening(false);
    if (!isSpeaking) setAiState('sleeping', 'BHUMI SLEEPING');
  } else if (newState === 'DO_NOT_DISTURB') {
    stopActiveAudio();
    stopListening(true);
    setAiState('dnd', 'DO NOT DISTURB');
  } else if (newState === 'APPLICATION_SHUTDOWN') {
    stopActiveAudio();
    stopWakeEngine(false);
    stopListening(true);
    setAiState('sleeping', 'SHUTTING DOWN');
  } else if (!isListening && !isSpeaking) {
    setAiState('online', 'BHUMI ONLINE');
  }
}

// ==============================================================================
// HUD TOASTS (Non-blocking UI notifications)
// ==============================================================================
function showHudToast(message, variant = 'info', duration = 4200, actionLinkUrl = null) {
  const container = document.getElementById('hudToastContainer');
  if (!container) return;

  const toast = document.createElement('div');
  toast.className = `hud-toast ${variant}`;

  const span = document.createElement('span');
  span.textContent = message;
  toast.appendChild(span);

  if (actionLinkUrl) {
    const a = document.createElement('a');
    a.href = actionLinkUrl;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    a.className = 'popup-fallback-btn';
    a.textContent = 'Open Tab';
    toast.appendChild(a);
  }

  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = '0';
    setTimeout(() => toast.remove(), 250);
  }, duration);
}

// ==============================================================================
// CLOCK & TABS
// ==============================================================================
function initClock() {
  const clockEl = document.getElementById('hudClock');
  function updateTime() {
    if (clockEl) clockEl.innerText = new Date().toLocaleTimeString();
  }
  updateTime();
  setInterval(updateTime, 1000);
}

function initTabs() {
  document.querySelectorAll('.nav-item').forEach(btn => {
    btn.addEventListener('click', () => {
      switchTab(btn.getAttribute('data-tab'));
    });
  });
}

function switchTab(tabId) {
  currentTab = tabId;
  document.querySelectorAll('.nav-item').forEach(b => {
    b.classList.toggle('active', b.getAttribute('data-tab') === tabId);
  });
  document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
  const targetPane = document.getElementById(`pane-${tabId}`);
  if (targetPane) targetPane.classList.add('active');

  if (tabId === 'media') loadGallery();
  if (tabId === 'logs') fetchLogs();
  if (tabId === 'productivity') { loadTodos(); loadNotes(); }
  if (tabId === 'weather-news') { fetchWeather(); fetchNews(); }
  if (tabId === 'system') { fetchTelemetry(); loadPerformanceMetrics(); }
  if (tabId === 'whatsapp') loadWhatsAppPanel();
  if (tabId === 'priorities') loadPrioritiesAndInboxPanel();
  if (tabId === 'brain-vision') loadBrainVisionPanel();
  if (tabId === 'voice') loadVoiceDiagnosticsPanel();
  if (tabId === 'settings') loadSettingsPanel();
}

// ==============================================================================
// WEBSOCKETS (LIVE TELEMETRY + DESKTOP WAKE WORD STREAM)
// ==============================================================================
function initWebSocketTelemetry() {
  const wsProto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  try {
    wsTelemetry = new WebSocket(`${wsProto}//${window.location.host}/ws/telemetry`);
    wsTelemetry.onopen = () => {
      wsConnected = true;
      const ind = document.getElementById('ws-indicator');
      if (ind) ind.innerText = 'Core Linked (Live WS)';
    };
    wsTelemetry.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === 'telemetry') updateLiveMetrics(data);
      } catch (e) {}
    };
    wsTelemetry.onclose = () => {
      wsConnected = false;
      const ind = document.getElementById('ws-indicator');
      if (ind) ind.innerText = 'Core Polling (HTTP)';
      setTimeout(initWebSocketTelemetry, 5000);
    };
  } catch (e) {
    wsConnected = false;
  }
}

function initWebSocketVoice() {
  const wsProto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  try {
    wsVoice = new WebSocket(`${wsProto}//${window.location.host}/ws/voice`);
    wsVoice.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data);
        handleDesktopWakeEvent(payload);
      } catch (e) {
        console.error('Voice WS parse error:', e);
      }
    };
    wsVoice.onclose = () => {
      setTimeout(initWebSocketVoice, 4000);
    };
  } catch (e) {}
}

function initWebSocketAvatar() {
  const wsProto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  try {
    wsAvatar = new WebSocket(`${wsProto}//${window.location.host}/ws/avatar`);
    wsAvatar.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'avatar_state' && window.BhumiAvatar) {
          if (msg.gesture && typeof window.BhumiAvatar.setGesture === 'function') {
            window.BhumiAvatar.setGesture(msg.gesture, 3400);
          }
          if (isSpeaking && msg.state !== 'SLEEPING' && msg.state !== 'ERROR') return;
          window.BhumiAvatar.setState(msg.state || 'IDLE');
          if (msg.expression) window.BhumiAvatar.setExpression(msg.expression);
        }
      } catch (e) {}
    };
    wsAvatar.onclose = () => {
      if (window.BhumiAvatar) window.BhumiAvatar.setState('ERROR');
      setTimeout(initWebSocketAvatar, 4000);
    };
  } catch (e) {}
}

async function launchDesktopCompanion() {
  try {
    const res = await fetch(`${API_BASE}/api/companion/launch`, { method: 'POST' });
    const data = await res.json();
    if (data.success) {
      showHudToast(data.message || 'Desktop Companion launched!', 'info');
      return;
    }
    if (data.url) {
      openBrowserTabSafely(data.url);
    }
    showHudToast(data.message || 'Opening Companion window', 'warn', 5500);
  } catch (e) {
    openBrowserTabSafely(`${API_BASE}/companion`);
  }
}

function handleDesktopWakeEvent(payload) {
  if (!payload) return;
  if (payload.type === 'lifecycle_state') {
    applyLifecycleState(payload.state);
    return;
  }
  if (payload.type === 'voice_diagnostics' && payload.diagnostics) {
    updateVoiceDiagnosticsUI(payload.diagnostics);
    return;
  }
  if (payload.type === 'barge_in') {
    stopActiveAudio();
    setAiState('listening', 'Listening (Interrupted)...');
    setImmersiveSubtitle('YOU', 'Interrupted — boliye, main sun rahi hoon.');
    return;
  }
  if (payload.type === 'notification' && payload.event) {
    const ev = payload.event;
    if (ev.kind === 'whatsapp') return;
    if (lifecycleState === 'WAKE_WORD_ONLY' || lifecycleState === 'DO_NOT_DISTURB' || lifecycleState === 'APPLICATION_SHUTDOWN') {
      return;
    }
    if (ev.message) {
      showHudToast(`${ev.title || 'BHUMI'}: ${ev.message}`, 'info', 6500);
      setImmersiveSubtitle('BHUMI', ev.message);
      appendChatMessage('ai', ev.message);
      if (!ev.silent && !manualMute && !dndEnabled && lifecycleState === 'ACTIVE_CONVERSATION') {
        speakBrowser(ev.message, 'warm');
      }
    }
    return;
  }
  if (!wakeWordEnabled || lifecycleState === 'DO_NOT_DISTURB' || lifecycleState === 'APPLICATION_SHUTDOWN') return;

  if (payload.type === 'voice_utterance' && payload.response) {
    lastUserActivityTs = Date.now();
    applyLifecycleState(payload.lifecycle_state || 'ACTIVE_CONVERSATION');
    appendChatMessage('user', payload.transcript || '');
    setImmersiveSubtitle('YOU', payload.transcript || '');
    processCommandResponse(payload.response);
    return;
  }

  const now = Date.now();
  if (now - lastWakeHandledTs < 1500) return;
  lastWakeHandledTs = now;

  applyLifecycleState('ACTIVE_CONVERSATION');
  lastUserActivityTs = now;
  if (!manualMute) playChime('wake');

  if (payload.type === 'wake_only') {
    const greetText = payload.message || 'Haan bolo, sun rahi hoon!';
    const greetTts = payload.tts_text || greetText;
    updateEmotionHUD(null, payload.mood || 'cheerful');
    currentExpression = 'excited';
    if (window.BhumiAvatar) window.BhumiAvatar.setExpression('excited');
    appendChatMessage('ai', greetText);
    setImmersiveSubtitle('BHUMI', greetText);
    speakBrowser(greetTts, payload.mood || 'cheerful', null, null, false, 'excited');
  } else if (payload.type === 'wake_command' && payload.response) {
    appendChatMessage('user', payload.transcript || payload.query);
    setImmersiveSubtitle('YOU', payload.transcript || payload.query);
    processCommandResponse(payload.response);
  }
}

function updateLiveMetrics(data) {
  currentCpuUsage = Math.round(data.cpu_usage || 0);
  const miniCpu = document.getElementById('miniCpu');
  const miniRam = document.getElementById('miniRam');
  if (miniCpu) miniCpu.innerText = `${currentCpuUsage}%`;
  if (miniRam) miniRam.innerText = `${Math.round(data.ram_percent || 0)}%`;

  const dashCpuVal = document.getElementById('dashCpuVal');
  const dashCpuBar = document.getElementById('dashCpuBar');
  if (dashCpuVal) dashCpuVal.innerText = `${currentCpuUsage}%`;
  if (dashCpuBar) dashCpuBar.style.width = `${Math.min(100, currentCpuUsage)}%`;

  const dashRamVal = document.getElementById('dashRamVal');
  const dashRamBar = document.getElementById('dashRamBar');
  if (dashRamVal) dashRamVal.innerText = `${Math.round(data.ram_percent || 0)}%`;
  if (dashRamBar) dashRamBar.style.width = `${Math.min(100, data.ram_percent || 0)}%`;

  const dashBatteryVal = document.getElementById('dashBatteryVal');
  const dashBatteryBar = document.getElementById('dashBatteryBar');
  const dashBatteryInfo = document.getElementById('dashBatteryInfo');
  if (dashBatteryVal) dashBatteryVal.innerText = `${data.battery || 100}%`;
  if (dashBatteryBar) dashBatteryBar.style.width = `${data.battery || 100}%`;
  if (dashBatteryInfo) dashBatteryInfo.innerText = data.battery_plugged ? 'Power: Plugged In' : 'Power: Battery Active';
  if (data.perf) renderPerformanceMetrics(data.perf);
}

async function fetchTelemetry() {
  try {
    const res = await fetch(`${API_BASE}/api/system/telemetry`);
    if (!res.ok) return;
    const data = await res.json();
    const status = data.status || {};
    const battery = data.battery || {};
    const disk = data.disk || {};
    const info = data.info || {};

    updateLiveMetrics({
      cpu_usage: status.cpu_usage,
      ram_percent: status.ram_percent,
      ram_used_gb: status.ram_used_gb,
      battery: battery.percent,
      battery_plugged: battery.plugged,
    });

    if (data.emotion) {
      updateEmotionHUD(data.emotion.user_emotion, data.emotion.bhumi_mood);
    }

    if (document.getElementById('specOs')) document.getElementById('specOs').innerText = `${info.os || 'Windows'} ${info.release || ''}`;
    if (document.getElementById('specCpu')) document.getElementById('specCpu').innerText = info.processor || 'x64 CPU';
    if (document.getElementById('specArch')) document.getElementById('specArch').innerText = info.arch || '64-bit';
    if (document.getElementById('specCores')) document.getElementById('specCores').innerText = info.cores || '--';
    if (document.getElementById('specTotalRam')) document.getElementById('specTotalRam').innerText = `${info.ram_total_gb || status.ram_total_gb || '--'} GB`;

    if (document.getElementById('memUsedStat')) document.getElementById('memUsedStat').innerText = `${status.ram_used_gb || '--'} GB`;
    if (document.getElementById('memAvailStat')) document.getElementById('memAvailStat').innerText = `${status.ram_available_gb || '--'} GB`;
    if (document.getElementById('memBarStat')) document.getElementById('memBarStat').style.width = `${status.ram_percent || 0}%`;

    if (document.getElementById('dashDiskVal')) document.getElementById('dashDiskVal').innerText = `${disk.percent || 0}%`;
    if (document.getElementById('dashDiskBar')) document.getElementById('dashDiskBar').style.width = `${disk.percent || 0}%`;
    if (document.getElementById('dashDiskInfo')) document.getElementById('dashDiskInfo').innerText = `Free: ${disk.free_gb || '--'} GB`;
    if (document.getElementById('diskUsedStat')) document.getElementById('diskUsedStat').innerText = `${disk.used_gb || '--'} GB`;
    if (document.getElementById('diskFreeStat')) document.getElementById('diskFreeStat').innerText = `${disk.free_gb || '--'} GB`;
    if (document.getElementById('diskBarStat')) document.getElementById('diskBarStat').style.width = `${disk.percent || 0}%`;
  } catch (err) {
    console.error('Telemetry fetch error:', err);
  }
}

// ==============================================================================
// BROWSER URL OPENING & POPUP HANDLING
// ==============================================================================
function openBrowserTabSafely(url) {
  if (!url) return { opened: false, blocked: false };
  try {
    const win = window.open(url, '_blank');
    if (win && !win.closed) {
      return { opened: true, blocked: false };
    }
    return { opened: false, blocked: true };
  } catch (e) {
    return { opened: false, blocked: true };
  }
}

// ==============================================================================
// HARDWARE CONTROLS
// ==============================================================================
async function triggerVolume(action) {
  try {
    const res = await fetch(`${API_BASE}/api/system/volume`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action }),
    });
    const data = await res.json();
    showHudToast(data.message || 'Volume adjusted');
  } catch (e) { console.error(e); }
}

async function triggerBrightness(val) {
  document.getElementById('brightValDisplay').innerText = `${val}%`;
  try {
    await fetch(`${API_BASE}/api/system/brightness`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ value: parseInt(val, 10) }),
    });
  } catch (e) { console.error(e); }
}

async function triggerPower(action) {
  try {
    const res = await fetch(`${API_BASE}/api/system/power?action=${encodeURIComponent(action)}`, { method: 'POST' });
    const data = await res.json();
    showHudToast(data.message || `Executed ${action}`);
  } catch (e) { console.error(e); }
}

// ==============================================================================
// DUAL WAKE WORD ENGINE ("BHUMI") + VOICE RECOGNITION
// ==============================================================================
function switchMicMode(mode, silent = false) {
  currentMicMode = mode;
  const btnBrowser = document.getElementById('micBtnBrowser');
  const btnDesktop = document.getElementById('micBtnDesktop');
  if (btnBrowser) btnBrowser.classList.toggle('active', mode === 'browser');
  if (btnDesktop) btnDesktop.classList.toggle('active', mode === 'desktop');

  if (!silent) {
    showVoiceStatus(`Mic mode: ${mode === 'browser' ? 'Browser Web Speech' : 'PC Desktop Mic (Brave-safe)'}`, false);
    setTimeout(hideVoiceStatus, 2500);
  }

  // Re-sync wake word engine to match active mic mode
  if (wakeWordEnabled && sessionActivated) {
    stopWakeEngine(true);
    startWakeEngine();
  }
}

function toggleWakeWord() {
  wakeWordEnabled = !wakeWordEnabled;
  updatePrivacySetting('wake_word_enabled', wakeWordEnabled);
  updateWakeWordUI();
  if (wakeWordEnabled) {
    sessionActivated = true;
    const banner = document.getElementById('wakeUnlockBanner');
    if (banner) banner.classList.add('hidden');
    startWakeEngine();
    showHudToast('Wake Word active! Say "Bhumi" anytime.');
  } else {
    stopWakeEngine();
    showHudToast('Wake Word paused.', 'warn');
  }
}

function updateWakeWordUI() {
  const btn = document.getElementById('wakeWordBtn');
  const label = document.getElementById('wakeWordStatusText');
  if (btn) btn.classList.toggle('active', wakeWordEnabled);
  if (label) {
    label.innerText = wakeWordEnabled
      ? (desktopWakeActive ? 'Wake: BHUMI (PC Mic)' : 'Wake: BHUMI')
      : 'Wake Word: OFF';
  }
  if (!isListening && !isSpeaking) {
    if (lifecycleState === 'WAKE_WORD_ONLY' || lifecycleState === 'GOODBYE_PROCESSING') setAiState('sleeping', 'BHUMI SLEEPING');
    else if (lifecycleState === 'DO_NOT_DISTURB') setAiState('dnd', 'DO NOT DISTURB');
    else setAiState('online', 'BHUMI ONLINE');
  }
}

function startWakeEngine() {
  if (!wakeWordEnabled) return;

  if (currentMicMode === 'desktop' || !('SpeechRecognition' in window || 'webkitSpeechRecognition' in window)) {
    startDesktopWakeEngine();
    return;
  }
  startBrowserWakeEngine();
}

function stopWakeEngine(keepFlag = false) {
  if (!keepFlag) wakeWordEnabled = false;
  if (wakeRecognizer) {
    try { wakeRecognizer.onend = null; wakeRecognizer.stop(); } catch (e) {}
    wakeRecognizer = null;
  }
  if (desktopWakeActive) {
    desktopWakeActive = false;
    fetch(`${API_BASE}/api/voice/wake/stop`, { method: 'POST' }).catch(() => {});
  }
  updateWakeWordUI();
}

async function startDesktopWakeEngine() {
  try {
    const res = await fetch(`${API_BASE}/api/voice/wake/start`, { method: 'POST' });
    const data = await res.json();
    desktopWakeActive = Boolean(data.running);
    updateWakeWordUI();
  } catch (e) {
    console.warn('Desktop wake start failed:', e);
  }
}

function startBrowserWakeEngine() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    switchMicMode('desktop', true);
    return;
  }

  if (wakeRecognizer) return;
  if (isSpeaking || isListening) return;

  try {
    wakeRecognizer = new SpeechRecognition();
    wakeRecognizer.continuous = true;
    wakeRecognizer.interimResults = true;
    wakeRecognizer.maxAlternatives = 6;
    wakeRecognizer.lang = 'en-IN';
    const SGL = window.SpeechGrammarList || window.webkitSpeechGrammarList;
    if (SGL) {
      try {
        const g = new SGL();
        g.addFromString('#JSGF V1.0; grammar wake; public <wake> = bhumi | bhoomi | bhumi open youtube | bhumi open whatsapp;', 1);
        wakeRecognizer.grammars = g;
      } catch (e) {}
    }

    const dispatchAppWake = (cmd) => {
      if (_appWakePendingTimer) {
        clearTimeout(_appWakePendingTimer);
        _appWakePendingTimer = null;
      }
      const now = Date.now();
      if (now - lastWakeHandledTs < 1700) return;
      lastWakeHandledTs = now;
      applyLifecycleState('ACTIVE_CONVERSATION');
      lastUserActivityTs = now;
      if (!manualMute) playChime('wake');
      if (cmd) {
        showVoiceStatus(`Bhumi detected -> "${cmd}"`, true);
        handleUserCommand(cmd, { inputSource: 'voice_wake' });
      } else {
        handleUserCommand('bhumi', { autoListenAfter: true, inputSource: 'voice_wake' });
      }
    };

    wakeRecognizer.onresult = (event) => {
      if (isSpeaking || !wakeWordEnabled || lifecycleState === 'DO_NOT_DISTURB' || lifecycleState === 'APPLICATION_SHUTDOWN') return;
      const lastIdx = event.results.length - 1;
      const resList = event.results[lastIdx];

      let hit = null;
      for (let i = 0; i < resList.length; i++) {
        const parsed = matchAppWakeTranscript(resList[i].transcript || '');
        if (parsed) {
          hit = parsed;
          break;
        }
      }
      if (!hit) return;

      if (resList.isFinal) {
        dispatchAppWake(hit.cmd);
      } else {
        if (_appWakePendingTimer) clearTimeout(_appWakePendingTimer);
        const capCmd = hit.cmd;
        _appWakePendingTimer = setTimeout(() => {
          if (!isSpeaking && wakeWordEnabled && lifecycleState !== 'DO_NOT_DISTURB') {
            dispatchAppWake(capCmd);
          }
        }, 380);
      }
    };

    wakeRecognizer.onerror = (event) => {
      if (event.error === 'network' || event.error === 'not-allowed' || event.error === 'service-not-allowed' || event.error === 'audio-capture') {
        console.warn('Browser wake error (common on Brave):', event.error, '-> switching to PC Desktop Wake Engine');
        try { wakeRecognizer.onend = null; wakeRecognizer.stop(); } catch (e) {}
        wakeRecognizer = null;
        switchMicMode('desktop', true);
      }
    };

    wakeRecognizer.onend = () => {
      wakeRecognizer = null;
      if (wakeWordEnabled && currentMicMode === 'browser' && !isSpeaking && !isListening) {
        setTimeout(startBrowserWakeEngine, 180);
      }
    };

    wakeRecognizer.start();
    updateWakeWordUI();
  } catch (e) {
    wakeRecognizer = null;
    switchMicMode('desktop', true);
  }
}

function pauseAllWakeListeners() {
  if (_appWakePendingTimer) {
    clearTimeout(_appWakePendingTimer);
    _appWakePendingTimer = null;
  }
  if (wakeRecognizer) {
    try { wakeRecognizer.onend = null; wakeRecognizer.stop(); } catch (e) {}
    wakeRecognizer = null;
  }
  // Keep persistent V4 PC Mic running during TTS when EchoGuard + Barge-In are active!
  if (desktopWakeActive && currentMicMode !== 'desktop') {
    fetch(`${API_BASE}/api/voice/wake/pause`, { method: 'POST' }).catch(() => {});
  }
}

function resumeAllWakeListeners() {
  if (!wakeWordEnabled || isSpeaking || isListening) return;
  if (desktopWakeActive) {
    fetch(`${API_BASE}/api/voice/wake/resume`, { method: 'POST' }).catch(() => {});
  } else if (currentMicMode === 'browser' && sessionActivated) {
    setTimeout(startBrowserWakeEngine, 350);
  }
}

function initSpeechRecognition() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

  if (SpeechRecognition) {
    try {
      speechRecognizer = new SpeechRecognition();
      speechRecognizer.continuous = false;
      speechRecognizer.interimResults = false;
      speechRecognizer.lang = 'en-IN';

      speechRecognizer.onstart = () => {
        isListening = true;
        updateMicButtons(true);
        setAiState('listening', 'Listening...');
        showVoiceStatus('Listening... Boliye, main sun rahi hoon!', true);
      };

      speechRecognizer.onresult = (event) => {
        const transcript = event.results[0][0].transcript;
        showVoiceStatus(`Heard: "${transcript}"`, true);
        stopListening(true);
        handleUserCommand(transcript);
      };

      speechRecognizer.onerror = (event) => {
        console.warn('Browser SpeechRecognition error:', event.error);
        if (['not-allowed', 'service-not-allowed', 'network', 'audio-capture'].includes(event.error)) {
          showVoiceStatus(`Browser mic (${event.error}) — switching to PC Desktop Mic...`, true);
          stopListening(true);
          setTimeout(() => {
            switchMicMode('desktop', true);
            listenDesktopMic();
          }, 300);
        } else if (event.error === 'no-speech') {
          showVoiceStatus('Koi aawaz nahi aayi. Dobara try karne ke liye mic click karein.', false);
          setTimeout(() => stopListening(), 1600);
        } else {
          stopListening();
        }
      };

      speechRecognizer.onend = () => {
        if (isListening && currentMicMode === 'browser') {
          stopListening();
        }
      };
    } catch (e) {
      speechRecognizer = null;
    }
  }

  const dashMicBtn = document.getElementById('dashMicBtn');
  const fullMicBtn = document.getElementById('fullMicBtn');
  if (dashMicBtn) dashMicBtn.addEventListener('click', toggleSpeech);
  if (fullMicBtn) fullMicBtn.addEventListener('click', toggleSpeech);
}

function toggleSpeech() {
  ensureWakeStarted();

  if (isListening) {
    stopListening();
    return;
  }

  pauseAllWakeListeners();
  playChime('wake');

  if (currentMicMode === 'desktop' || !speechRecognizer) {
    listenDesktopMic();
    return;
  }

  try {
    speechRecognizer.start();
  } catch (err) {
    switchMicMode('desktop', true);
    listenDesktopMic();
  }
}

async function listenDesktopMic() {
  isListening = true;
  pauseAllWakeListeners();
  updateMicButtons(true);
  setAiState('listening', 'PC Mic Listening...');
  showVoiceStatus('Desktop Mic Listening... Boliye apna command!', true);

  try {
    const res = await fetch(`${API_BASE}/api/voice/listen?speak_output=false`, { method: 'POST' });
    const data = await res.json();

    if (data.success && data.query) {
      lastUserActivityTs = Date.now();
      showVoiceStatus(`Heard: "${data.query}"`, true);
      clearInputBars();
      appendChatMessage('user', data.query);
      processCommandResponse(data.response || data);
    } else {
      const errMsg = data.message || 'No speech detected. Speak clearly into your mic.';
      showVoiceStatus(errMsg, false);
    }
  } catch (err) {
    console.error('Desktop mic listen error:', err);
    showVoiceStatus('Desktop mic connection error. Is server running?', false);
  } finally {
    setTimeout(() => {
      stopListening();
      hideVoiceStatus();
    }, 1800);
  }
}

function stopListening(keepWakePaused = false) {
  isListening = false;
  if (speechRecognizer) {
    try { speechRecognizer.stop(); } catch (e) {}
  }
  updateMicButtons(false);
  if (!isSpeaking) {
    if (lifecycleState === 'WAKE_WORD_ONLY' || lifecycleState === 'GOODBYE_PROCESSING') setAiState('sleeping', 'BHUMI SLEEPING');
    else if (lifecycleState === 'DO_NOT_DISTURB') setAiState('dnd', 'DO NOT DISTURB');
    else setAiState('online', 'BHUMI ONLINE');
  }
  const notice = document.getElementById('voiceListeningNotice');
  if (notice) notice.style.display = 'none';
  if (!keepWakePaused) resumeAllWakeListeners();
}

function showVoiceStatus(msg, isListeningState) {
  const bars = [
    { bar: document.getElementById('dashVoiceStatusBar'), text: document.getElementById('dashVoiceStatusText') },
    { bar: document.getElementById('fullVoiceStatusBar'), text: document.getElementById('fullVoiceStatusText') },
  ];
  bars.forEach(item => {
    if (item.bar && item.text) {
      item.bar.style.display = 'flex';
      item.text.innerText = msg;
      item.bar.classList.toggle('active-listening', Boolean(isListeningState));
    }
  });
  const waveNotice = document.getElementById('voiceListeningNotice');
  if (waveNotice) waveNotice.style.display = isListeningState ? 'flex' : 'none';
}

function hideVoiceStatus() {
  ['dashVoiceStatusBar', 'fullVoiceStatusBar'].forEach(id => {
    const b = document.getElementById(id);
    if (b) b.style.display = 'none';
  });
}

function updateMicButtons(listening) {
  ['dashMicBtn', 'fullMicBtn'].forEach(id => {
    const b = document.getElementById(id);
    if (b) b.classList.toggle('listening', listening);
  });
}

// ==============================================================================
// NEURAL HINDI + ENGLISH TTS ENGINE (/api/tts SwaraNeural + Offline Fallback)
// ==============================================================================
let selectedVoice = null;
let currentTtsAudio = null;
let currentTtsBlobUrl = null;
let ttsPlaybackSeq = 0;

function pickBestVoice() {
  if (!('speechSynthesis' in window)) return null;
  const voices = window.speechSynthesis.getVoices() || [];
  if (!voices.length) return null;

  const preferredKeywords = ['neerja', 'heera', 'swara', 'kalpana', 'google हिन्दी', 'hi-in', 'en-in', 'zira'];
  for (const kw of preferredKeywords) {
    const found = voices.find(v => (v.name + ' ' + v.lang).toLowerCase().includes(kw));
    if (found) return found;
  }
  return voices[0];
}

if ('speechSynthesis' in window) {
  window.speechSynthesis.onvoiceschanged = () => { selectedVoice = pickBestVoice(); };
}

function stopActiveAudio() {
  ttsPlaybackSeq += 1;
  isSpeaking = false;
  if (currentTtsAudio) {
    try {
      currentTtsAudio.pause();
      currentTtsAudio.onended = null;
      currentTtsAudio.onerror = null;
    } catch (e) {}
    currentTtsAudio = null;
  }
  if (currentTtsBlobUrl) {
    try { URL.revokeObjectURL(currentTtsBlobUrl); } catch (e) {}
    currentTtsBlobUrl = null;
  }
  if ('speechSynthesis' in window) {
    try { window.speechSynthesis.cancel(); } catch (e) {}
  }
  fetch(`${API_BASE}/api/tts/client-playback`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ active: false }),
  }).catch(() => {});
}

async function speakBrowser(ttsText, mood = currentBhumiMood, onDoneCallback = null, onAudioStart = null, allowSleepFarewell = false, expression = currentExpression) {
  let shownText = false;
  const revealTextOnce = () => {
    if (!shownText) {
      shownText = true;
      if (onAudioStart) onAudioStart();
    }
  };

  const toggle = document.getElementById('ttsToggle');
  const companionOwnsAudio = (Date.now() - companionActiveLastTs) < 5000;
  const blockedBySilence = companionOwnsAudio || manualMute || dndEnabled || (lifecycleState !== 'ACTIVE_CONVERSATION' && !allowSleepFarewell);
  if (!toggle || !toggle.checked || !ttsText || blockedBySilence) {
    revealTextOnce();
    if (onDoneCallback) onDoneCallback();
    return;
  }

  stopActiveAudio();
  const seq = ttsPlaybackSeq;

  const finishSpeech = () => {
    if (seq !== ttsPlaybackSeq) return;
    revealTextOnce();
    isSpeaking = false;
    fetch(`${API_BASE}/api/tts/client-playback`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ active: false }),
    }).catch(() => {});
    // Gently return avatar back to warm_smile only after synchronized speech completes
    currentExpression = 'warm_smile';
    if (window.BhumiAvatar) window.BhumiAvatar.setExpression('warm_smile');
    if (lifecycleState === 'WAKE_WORD_ONLY' || lifecycleState === 'GOODBYE_PROCESSING') setAiState('sleeping', 'BHUMI SLEEPING');
    else if (lifecycleState === 'DO_NOT_DISTURB') setAiState('dnd', 'DO NOT DISTURB');
    else setAiState('online', 'BHUMI ONLINE');
    setTimeout(() => {
      if (seq !== ttsPlaybackSeq) return;
      if (onDoneCallback) {
        onDoneCallback();
      } else {
        resumeAllWakeListeners();
      }
    }, 320);
  };

  // Reveal text cleanly within max 1.1s even if network buffers, OR instantaneously when audio starts!
  const revealSafetyTimer = setTimeout(revealTextOnce, 1100);

  // Progressive GET streaming audio playback (starts on first audio packet instead of downloading full blob!)
  try {
    pauseAllWakeListeners();
    if (window.BhumiAvatar && expression) window.BhumiAvatar.setExpression(expression);

    const streamUrl = `${API_BASE}/api/tts?text=${encodeURIComponent(ttsText)}&mood=${encodeURIComponent(mood)}&expression=${encodeURIComponent(expression || '')}&allow_sleep_farewell=${allowSleepFarewell ? 'true' : 'false'}`;
    const audio = new Audio(streamUrl);
    audio.preload = 'auto';
    audio.volume = Math.max(0, Math.min(1, voiceVolume));
    if (window.BhumiAvatar) window.BhumiAvatar.attachAudioElement(audio);
    currentTtsAudio = audio;

    let handledError = false;
    audio.onplaying = () => {
      if (seq !== ttsPlaybackSeq) return;
      isSpeaking = true;
      setAiState('speaking', 'BHUMI Speaking...');
      fetch(`${API_BASE}/api/tts/client-playback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ active: true, text: ttsText, duration_sec: Math.max(1.5, ttsText.length / 11) }),
      }).catch(() => {});
      clearTimeout(revealSafetyTimer);
      revealTextOnce();
    };
    audio.onended = () => {
      clearTimeout(revealSafetyTimer);
      if (currentTtsAudio === audio) currentTtsAudio = null;
      finishSpeech();
    };
    audio.onerror = () => {
      if (handledError || seq !== ttsPlaybackSeq) return;
      handledError = true;
      clearTimeout(revealSafetyTimer);
      currentTtsAudio = null;
      // Fallback to browser SpeechSynthesis
      fallbackWebSpeech(ttsText, mood, seq, revealTextOnce, finishSpeech, expression);
    };

    await audio.play();
    return;
  } catch (err) {
    clearTimeout(revealSafetyTimer);
    console.warn('Progressive neural TTS fallback triggered:', err);
  }

  fallbackWebSpeech(ttsText, mood, seq, revealTextOnce, finishSpeech, expression);
}

function fallbackWebSpeech(text, mood, seq, revealFn, finishFn, expression = 'warm_smile') {
  if (seq !== ttsPlaybackSeq || !('speechSynthesis' in window)) {
    finishFn();
    return;
  }
  const utterance = new SpeechSynthesisUtterance(text);
  if (!selectedVoice) selectedVoice = pickBestVoice();
  if (selectedVoice) utterance.voice = selectedVoice;
  utterance.lang = /[\u0900-\u097F]/.test(text) ? 'hi-IN' : 'en-IN';
  const expr = String(expression || mood || '').toLowerCase();
  let rateAdj = 0;
  let pitchAdj = 1.12;
  if (expr === 'cute_sulk' || expr === 'shy' || expr === 'supportive' || expr === 'empathetic') {
    rateAdj = -0.05;
    pitchAdj = expr === 'shy' ? 1.18 : 1.04;
  } else if (expr === 'happy_laugh' || expr === 'mock_anger') {
    rateAdj = 0.05;
    pitchAdj = 1.20;
  }
  utterance.rate = Math.max(0.7, Math.min(1.5, voiceSpeed + rateAdj));
  utterance.volume = Math.max(0, Math.min(1, voiceVolume));
  utterance.pitch = pitchAdj;
  utterance.onstart = () => {
    isSpeaking = true;
    setAiState('speaking', 'BHUMI Speaking...');
    if (window.BhumiAvatar) window.BhumiAvatar.setSynthSpeaking(true);
    fetch(`${API_BASE}/api/tts/client-playback`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ active: true, text, duration_sec: Math.max(1.5, text.length / 11) }),
    }).catch(() => {});
    revealFn();
  };
  utterance.onboundary = (ev) => {
    if (window.BhumiAvatar) window.BhumiAvatar.pulseSpeechBoundary(ev.charLength || 4);
  };
  utterance.onend = () => {
    if (window.BhumiAvatar) window.BhumiAvatar.setSynthSpeaking(false);
    finishFn();
  };
  utterance.onerror = () => {
    if (window.BhumiAvatar) window.BhumiAvatar.setSynthSpeaking(false);
    finishFn();
  };
  window.speechSynthesis.speak(utterance);
}

// Audio Waveform Visualizer
function initWaveform() {
  const canvas = document.getElementById('waveCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  let step = 0;

  function renderWave() {
    canvas.width = canvas.parentElement.clientWidth || 600;
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    const active = isListening || isSpeaking;
    ctx.beginPath();
    ctx.lineWidth = active ? 2.5 : 1.2;
    ctx.strokeStyle = isListening ? '#f43f5e' : (isSpeaking ? '#00f0ff' : 'rgba(0, 240, 255, 0.24)');

    const mid = canvas.height / 2;
    const amp = isListening ? 14 : (isSpeaking ? 11 : 4);
    for (let x = 0; x < canvas.width; x += 5) {
      const y = mid + Math.sin((x + step) * 0.045) * amp * Math.sin(step * 0.07);
      if (x === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
    step += active ? 4 : 1.2;
    requestAnimationFrame(renderWave);
  }
  renderWave();
}

// ==============================================================================
// CHAT, COMMAND DISPATCH & AGENTIC RESPONSE PROCESSING
// ==============================================================================
function clearInputBars() {
  ['dashTextInput', 'fullTextInput', 'immTextInput'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = '';
  });
}

function initChatInputs() {
  const pairs = [
    { inputId: 'dashTextInput', btnId: 'dashSendBtn' },
    { inputId: 'fullTextInput', btnId: 'fullSendBtn' },
    { inputId: 'immTextInput', btnId: 'immSendBtn' },
  ];
  pairs.forEach(({ inputId, btnId }) => {
    const inputEl = document.getElementById(inputId);
    const btnEl = document.getElementById(btnId);
    if (inputEl && btnEl) {
      btnEl.addEventListener('click', () => {
        const q = inputEl.value.trim();
        if (q) {
          clearInputBars();
          handleUserCommand(q);
        }
      });
      inputEl.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') btnEl.click();
      });
    }
  });
}

function quickPrompt(text) {
  ensureWakeStarted();
  handleUserCommand(text);
}

async function handleUserCommand(query, opts = {}) {
  if (!query) return;
  const inputSource = opts.inputSource || 'text';
  stopActiveAudio();
  lastUserActivityTs = Date.now();
  clearInputBars();
  if (inputSource === 'text' || inputSource === 'voice_wake') {
    ensureWakeStarted();
  }

  if (!['bhumi', 'hey bhumi'].includes(query.toLowerCase().trim())) {
    appendChatMessage('user', query);
    setImmersiveSubtitle('YOU', query);
  }
  setAiState('thinking', 'Samajh rahi hoon...');
  setImmersiveSubtitle('BHUMI', 'Samajh rahi hoon...');
  if (window.BhumiAvatar && typeof window.BhumiAvatar.setGesture === 'function') {
    window.BhumiAvatar.setGesture('thinking', 0);
  }
  const camFrame = (typeof captureCameraFrameB64 === 'function') ? captureCameraFrameB64(480) : null;

  try {
    const res = await fetch(`${API_BASE}/api/command/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, speak_output: false, input_source: inputSource, camera_frame_b64: camFrame }),
    });
    if (res.ok && res.body && typeof res.body.getReader === 'function') {
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';
      let finalPayload = null;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split('\n\n');
        buf = lines.pop() || '';
        for (const block of lines) {
          const ln = block.trim();
          if (!ln.startsWith('data:')) continue;
          try {
            const ev = JSON.parse(ln.slice(5).trim());
            if (ev.type === 'delta' && ev.partial) {
              setImmersiveSubtitle('BHUMI', ev.partial);
            } else if (ev.type === 'final') {
              finalPayload = ev.response;
              if (ev.metrics) renderPerformanceMetrics(ev.metrics);
            }
          } catch (e) {}
        }
      }
      if (finalPayload) {
        processCommandResponse(finalPayload, opts);
        return;
      }
    }

    const res2 = await fetch(`${API_BASE}/api/command`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, speak_output: false, input_source: inputSource, camera_frame_b64: camFrame }),
    });
    const data = await res2.json();
    processCommandResponse(data, opts);
  } catch (err) {
    console.error('Command execution error', err);
    appendChatMessage('ai', 'Backend server se connection nahi ho paa raha. Please check if server chal raha hai.');
    applyLifecycleState(lifecycleState);
  } finally {
    clearInputBars();
  }
}

function processCommandResponse(data, opts = {}) {
  if (data.lifecycle_state) {
    lifecycleState = data.lifecycle_state;
  }
  if (data.ignored) {
    applyLifecycleState(lifecycleState);
    return;
  }

  const replyText = data.message || 'Done!';
  const rawTts = data.tts_text || (data.data && data.data.tts_text) || replyText;
  const targetUrl = data.url || (data.data && data.data.url);
  const serverOpened = Boolean(data.data && data.data.server_opened);
  const mood = data.mood || currentBhumiMood;
  const userEmo = data.emotion || currentUserEmotion;
  currentExpression = data.avatar_expression || 'warm_smile';

  updateEmotionHUD(userEmo, mood);
  if (window.BhumiAvatar) {
    window.BhumiAvatar.setExpression(currentExpression);
    if (data.gesture && typeof window.BhumiAvatar.setGesture === 'function') {
      window.BhumiAvatar.setGesture(data.gesture, 3800);
    }
  }

  // Immediately try browser tab launch when server didn't already open it natively
  let blockedFallbackUrl = null;
  if (targetUrl && !serverOpened) {
    const openResult = openBrowserTabSafely(targetUrl);
    if (openResult.blocked) {
      blockedFallbackUrl = targetUrl;
      showHudToast('Browser ne popup block kiya! Address bar se localhost popups allow karein ya click karein.', 'warn', 5500, targetUrl);
    }
  }

  // Open built-in HUD Calculator or Notepad modal immediately
  const uiWidget = data.ui_widget || (data.data && data.data.ui_widget);
  if (uiWidget === 'calculator') openHudWidget('hudCalculatorModal');
  if (uiWidget === 'notepad') openHudWidget('hudNotepadModal');

  if (data.require_confirmation || (data.data && data.data.require_confirmation)) {
    const token = data.confirmation_token || (data.data && data.data.confirmation_token) || null;
    const candidates = data.candidates || (data.data && data.data.candidates) || [];
    openConfirmModal(replyText, token, candidates);
  }

  const sources = data.sources || (data.data && data.data.sources) || [];
  let displayText = replyText;
  if (data.proactive_followup && !displayText.includes(data.proactive_followup)) {
    displayText = `${replyText} ${data.proactive_followup}`;
  }
  const speechText = (data.proactive_followup && rawTts === replyText) ? displayText : rawTts;

  // Goodbye / Sleep Mode: stop continuous listening, clear queued speech, lock into WAKE_WORD_ONLY
  if (data.sleep_mode || data.stop_continuous_listening) {
    stopListening(true);
    speakBrowser(
      speechText,
      'calm',
      () => {
        applyLifecycleState(data.lifecycle_state || 'WAKE_WORD_ONLY');
        resumeAllWakeListeners();
      },
      () => {
        appendChatMessage('ai', displayText, blockedFallbackUrl, sources);
      },
      true
    );
    return;
  }

  // Application Shutdown confirmed
  if (data.app_exit || (data.data && data.data.app_exit)) {
    applyLifecycleState('APPLICATION_SHUTDOWN');
    appendChatMessage('ai', displayText);
    return;
  }

  // Bare wake word or multi-turn WhatsApp ask/reply prompt: listen right after speaking!
  const shouldListenAfter = Boolean(
    opts.autoListenAfter ||
    data.wake_only ||
    (data.data && (data.data.awaiting_reply || data.data.awaiting_send_text))
  );
  if (data.wake_only) {
    applyLifecycleState('ACTIVE_CONVERSATION');
    appendChatMessage('ai', displayText, blockedFallbackUrl, sources);
    showVoiceStatus('Haan boliye! Listening directly...', true);
    toggleSpeech();
    return;
  }

  // Synchronize Hinglish chat bubble with audio start & expression voice modulation so text, expression + voice arrive together!
  speakBrowser(
    speechText,
    mood,
    () => {
      if (shouldListenAfter && lifecycleState === 'ACTIVE_CONVERSATION') {
        toggleSpeech();
      } else {
        resumeAllWakeListeners();
      }
    },
    () => {
      appendChatMessage('ai', displayText, blockedFallbackUrl, sources);
    },
    false,
    currentExpression
  );

  if (data.category === 'productivity') { loadTodos(); loadNotes(); }
  if (data.category === 'media') loadGallery();
  if (data.category === 'whatsapp') loadWhatsAppPanel();
  if (!wsConnected) fetchTelemetry();
}

function appendChatMessage(sender, text, blockedUrl = null, sources = []) {
  if (sender === 'ai' && text) {
    setImmersiveSubtitle('BHUMI', text);
  }
  const boxes = [document.getElementById('dashChatBox'), document.getElementById('fullChatBox')];

  boxes.forEach(box => {
    if (!box) return;

    const msgDiv = document.createElement('div');
    msgDiv.className = `chat-msg ${sender}-msg`;

    const avatar = document.createElement('div');
    avatar.className = 'avatar';
    avatar.innerHTML = sender === 'user' ? '<i class="fa-solid fa-user"></i>' : '<i class="fa-solid fa-atom"></i>';

    const bubble = document.createElement('div');
    bubble.className = 'bubble';

    const textNode = document.createElement('div');
    textNode.textContent = text;
    bubble.appendChild(textNode);

    // Only shown when browser's popup blocker literally blocked window.open()
    if (blockedUrl && sender === 'ai') {
      const fbRow = document.createElement('div');
      fbRow.className = 'popup-fallback-row';
      const btn = document.createElement('a');
      btn.href = blockedUrl;
      btn.target = '_blank';
      btn.rel = 'noopener noreferrer';
      btn.className = 'popup-fallback-btn';
      btn.innerHTML = '<i class="fa-solid fa-arrow-up-right-from-square"></i> Popup Blocked — Open Tab';
      fbRow.appendChild(btn);
      bubble.appendChild(fbRow);
    }

    if (sender === 'ai' && Array.isArray(sources) && sources.length > 0) {
      const srcRow = document.createElement('div');
      srcRow.className = 'source-links-row';
      sources.slice(0, 4).forEach((src, i) => {
        if (!src || !src.url) return;
        const a = document.createElement('a');
        a.href = src.url;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        a.className = 'source-link-chip';
        a.textContent = `[${i + 1}] ${(src.title || src.url).slice(0, 42)}`;
        srcRow.appendChild(a);
      });
      bubble.appendChild(srcRow);
    }

    msgDiv.appendChild(avatar);
    msgDiv.appendChild(bubble);
    box.appendChild(msgDiv);
    box.scrollTop = box.scrollHeight;
  });
}

function clearChat() {
  const fullBox = document.getElementById('fullChatBox');
  if (fullBox) {
    fullBox.innerHTML = `
      <div class="chat-msg ai-msg">
        <div class="avatar"><i class="fa-solid fa-atom"></i></div>
        <div class="bubble">Chat stream clean kar diya! Boliye ab kya baat karni hai?</div>
      </div>
    `;
  }
}

async function resetBhumiMemory() {
  try {
    const res = await fetch(`${API_BASE}/api/bhumi/reset`, { method: 'POST' });
    const data = await res.json();
    updateEmotionHUD('neutral', 'warm');
    appendChatMessage('ai', data.message);
    speakBrowser(data.message, 'warm');
    showHudToast('BHUMI conversation memory reset');
  } catch (e) { console.error(e); }
}

// ==============================================================================
// PROACTIVE COMPANION ENGINE ("SAMNE SE BAAT KARE")
// ==============================================================================
async function triggerProactiveCheckin(triggerType = 'idle') {
  lastUserActivityTs = Date.now();
  setAiState('thinking', 'BHUMI Checking In...');
  try {
    const res = await fetch(`${API_BASE}/api/bhumi/proactive`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ trigger: triggerType, cpu: currentCpuUsage }),
    });
    const data = await res.json();
    if (data && data.message) {
      updateEmotionHUD(data.user_emotion, data.bhumi_mood || 'warm');
      if (window.BhumiAvatar) {
        if (data.avatar_expression) window.BhumiAvatar.setExpression(data.avatar_expression);
        if (data.gesture && typeof window.BhumiAvatar.setGesture === 'function') {
          window.BhumiAvatar.setGesture(data.gesture, 3800);
        }
      }
      const ttsMsg = data.tts_text || data.message;
      speakBrowser(ttsMsg, data.bhumi_mood || 'warm', null, () => {
        appendChatMessage('ai', data.message);
      });
    }
  } catch (e) {
    setAiState('online', 'BHUMI ONLINE');
  }
}

function checkIdleCompanion() {
  if (lifecycleState !== 'ACTIVE_CONVERSATION' || dndEnabled || manualMute) return;
  if (isListening || isSpeaking) return;

  const idleMs = Date.now() - lastUserActivityTs;
  // Auto-enter sleep standby when conversation timeout elapses without disturbing user
  if (conversationTimeoutSec > 0 && idleMs > conversationTimeoutSec * 1000) {
    fetch(`${API_BASE}/api/lifecycle/sleep`, { method: 'POST' })
      .then(r => r.json())
      .then(st => applyLifecycleState(st.state || 'WAKE_WORD_ONLY'))
      .catch(() => applyLifecycleState('WAKE_WORD_ONLY'));
    return;
  }

  const companion = document.getElementById('companionToggle');
  if (!companion || !companion.checked || !sessionActivated) return;
  if (camVisionEnabled && idleMs > 28000 && (Date.now() - camLastPulseTs) > 55000) {
    runWebcamPresenceCheck(false);
    return;
  }
  if (idleMs > 95000) {
    triggerProactiveCheckin('idle');
  }
}

// ==============================================================================
// PRODUCTIVITY HUB (TODOS, NOTES, POMODORO)
// ==============================================================================
async function loadTodos() {
  try {
    const res = await fetch(`${API_BASE}/api/productivity/todos`);
    const data = await res.json();
    const listEl = document.getElementById('todoList');
    const badge = document.getElementById('todoCountBadge');

    const todos = data.todos || [];
    if (badge) badge.innerText = `${todos.length} Tasks`;
    if (!listEl) return;
    listEl.innerHTML = '';

    if (todos.length === 0) {
      const empty = document.createElement('li');
      empty.className = 'empty-list';
      empty.textContent = 'No pending tasks. Great job!';
      listEl.appendChild(empty);
      return;
    }

    todos.forEach((item, index) => {
      const li = document.createElement('li');
      li.className = 'todo-item';

      const leftSpan = document.createElement('span');
      const icon = document.createElement('i');
      icon.className = 'fa-regular fa-circle-check';
      icon.style.color = 'var(--neon-cyan)';
      icon.style.marginRight = '8px';
      leftSpan.appendChild(icon);
      leftSpan.appendChild(document.createTextNode(item.task || ''));

      const delBtn = document.createElement('button');
      delBtn.className = 'delete-btn';
      delBtn.innerHTML = '<i class="fa-solid fa-trash"></i>';
      delBtn.onclick = () => deleteTodo(String(index + 1));

      li.appendChild(leftSpan);
      li.appendChild(delBtn);
      listEl.appendChild(li);
    });
  } catch (err) { console.error(err); }
}

function setupTodoListener() {
  const addTodoBtn = document.getElementById('addTodoBtn');
  const todoInput = document.getElementById('todoInput');
  if (addTodoBtn && todoInput) {
    addTodoBtn.addEventListener('click', async () => {
      const task = todoInput.value.trim();
      if (!task) return;
      try {
        await fetch(`${API_BASE}/api/productivity/todos`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ task }),
        });
        todoInput.value = '';
        loadTodos();
        showHudToast('Task added!');
      } catch (e) { console.error(e); }
    });
    todoInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') addTodoBtn.click();
    });
  }
}

async function deleteTodo(id) {
  try {
    await fetch(`${API_BASE}/api/productivity/todos/${id}`, { method: 'DELETE' });
    loadTodos();
  } catch (err) { console.error(err); }
}

async function loadNotes() {
  try {
    const res = await fetch(`${API_BASE}/api/productivity/notes`);
    const data = await res.json();
    const board = document.getElementById('notesBoard');
    if (!board) return;

    const notes = data.notes || [];
    board.innerHTML = '';

    if (notes.length === 0) {
      const p = document.createElement('p');
      p.className = 'empty-notes';
      p.textContent = 'No saved notes.';
      board.appendChild(p);
      return;
    }

    notes.forEach(note => {
      const card = document.createElement('div');
      card.className = 'note-card-item';
      card.innerText = note;
      board.appendChild(card);
    });
  } catch (e) { console.error(e); }
}

async function saveNote() {
  const input = document.getElementById('noteInput');
  if (!input || !input.value.trim()) return;
  try {
    await fetch(`${API_BASE}/api/productivity/notes`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: input.value.trim() }),
    });
    input.value = '';
    loadNotes();
    showHudToast('Note saved!');
  } catch (e) { console.error(e); }
}

async function clearNotes() {
  try {
    await fetch(`${API_BASE}/api/productivity/notes`, { method: 'DELETE' });
    loadNotes();
    showHudToast('All notes cleared.');
  } catch (e) { console.error(e); }
}

function togglePomodoro() {
  const btn = document.getElementById('startPomodoroBtn');
  if (pomodoroRunning) {
    clearInterval(pomodoroInterval);
    pomodoroRunning = false;
    btn.innerHTML = '<i class="fa-solid fa-play"></i> Resume Focus';
  } else {
    pomodoroRunning = true;
    btn.innerHTML = '<i class="fa-solid fa-pause"></i> Pause Focus';
    pomodoroInterval = setInterval(() => {
      if (pomodoroRemaining > 0) {
        pomodoroRemaining--;
        updatePomodoroDisplay();
      } else {
        clearInterval(pomodoroInterval);
        pomodoroRunning = false;
        const doneMsg = 'Pomodoro session complete! Chalo 5 minute ka break le lo!';
        showHudToast(doneMsg);
        speakBrowser(doneMsg, 'cheerful');
        resetPomodoro();
      }
    }, 1000);
  }
}

function resetPomodoro() {
  clearInterval(pomodoroInterval);
  pomodoroRunning = false;
  pomodoroRemaining = 25 * 60;
  updatePomodoroDisplay();
  const btn = document.getElementById('startPomodoroBtn');
  if (btn) btn.innerHTML = '<i class="fa-solid fa-play"></i> Start Focus';
}

function updatePomodoroDisplay() {
  const display = document.getElementById('pomodoroTime');
  if (!display) return;
  const m = Math.floor(pomodoroRemaining / 60);
  const s = pomodoroRemaining % 60;
  display.innerText = `${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;
}

// ==============================================================================
// MEDIA STUDIO, UTILITIES, WEATHER, NEWS & LOGS
// ==============================================================================
async function takeScreenshot() {
  setAiState('thinking', 'Capturing Screen...');
  try {
    const res = await fetch(`${API_BASE}/api/media/screenshot`, { method: 'POST' });
    const data = await res.json();
    showHudToast(data.message || 'Screenshot updated', data.success ? 'info' : 'warn');
    loadGallery();
  } catch (e) { console.error(e); }
  finally { setAiState('online', 'BHUMI ONLINE'); }
}

async function takePhoto() {
  setAiState('thinking', 'Taking Webcam Photo...');
  try {
    const res = await fetch(`${API_BASE}/api/media/photo`, { method: 'POST' });
    const data = await res.json();
    showHudToast(data.message || 'Photo captured!', data.success ? 'info' : 'warn');
    loadGallery();
  } catch (e) { console.error(e); }
  finally { setAiState('online', 'BHUMI ONLINE'); }
}

async function recordAudio() {
  setAiState('listening', 'Recording 10s audio...');
  try {
    const res = await fetch(`${API_BASE}/api/media/record?duration=10`, { method: 'POST' });
    const data = await res.json();
    showHudToast(data.message || 'Audio saved!');
    loadGallery();
  } catch (e) { console.error(e); }
  finally { setAiState('online', 'BHUMI ONLINE'); }
}

async function loadGallery() {
  const grid = document.getElementById('galleryGrid');
  if (!grid) return;
  try {
    const res = await fetch(`${API_BASE}/api/media/gallery`);
    const data = await res.json();
    grid.innerHTML = '';
    const allItems = [...(data.screenshots || []), ...(data.photos || [])];
    if (allItems.length === 0) {
      grid.innerHTML = '<p class="empty-gallery">No media captured yet.</p>';
      return;
    }
    allItems.forEach(item => {
      const card = document.createElement('div');
      card.className = 'gallery-item';
      const img = document.createElement('img');
      img.src = item.url;
      img.alt = item.filename;
      img.loading = 'lazy';
      const link = document.createElement('a');
      link.href = item.url;
      link.target = '_blank';
      link.download = item.filename;
      link.textContent = item.filename;
      card.appendChild(img);
      card.appendChild(link);
      grid.appendChild(card);
    });
  } catch (e) { console.error(e); }
}

async function generateQR() {
  const input = document.getElementById('qrInput');
  const preview = document.getElementById('qrPreviewArea');
  if (!input || !input.value.trim() || !preview) return;
  try {
    const res = await fetch(`${API_BASE}/api/utility/qr`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ data: input.value.trim() }),
    });
    const data = await res.json();
    if (data.url) {
      preview.innerHTML = `<img src="${data.url}" alt="QR Code"><br><a href="${data.url}" target="_blank" download style="color:var(--neon-cyan); font-size:0.8rem; margin-top:6px; display:inline-block;">Download PNG</a>`;
    }
  } catch (e) { console.error(e); }
}

async function generatePassword() {
  const slider = document.getElementById('passLengthSlider');
  const output = document.getElementById('passOutput');
  const len = slider ? parseInt(slider.value, 10) : 16;
  try {
    const res = await fetch(`${API_BASE}/api/utility/password`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ length: len }),
    });
    const data = await res.json();
    if (output) output.value = data.password || '';
  } catch (e) { console.error(e); }
}

function copyPassword() {
  const output = document.getElementById('passOutput');
  if (output && output.value) {
    navigator.clipboard.writeText(output.value);
    showHudToast('Password copied to clipboard!');
  }
}

async function convertCurrency() {
  const amount = parseFloat(document.getElementById('currAmount').value) || 100;
  const from_currency = document.getElementById('currFrom').value;
  const to_currency = document.getElementById('currTo').value;
  const resultEl = document.getElementById('currResultText');
  try {
    const res = await fetch(`${API_BASE}/api/utility/currency`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ amount, from_currency, to_currency }),
    });
    const data = await res.json();
    if (resultEl) resultEl.innerText = data.message || 'Failed to convert';
  } catch (e) { console.error(e); }
}

async function calculateMath() {
  const input = document.getElementById('mathInput');
  const resultEl = document.getElementById('mathResultText');
  if (!input || !resultEl || !input.value.trim()) return;
  try {
    const res = await fetch(`${API_BASE}/api/utility/calculate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ expression: input.value.trim() }),
    });
    const data = await res.json();
    resultEl.innerText = data.message || 'Error evaluating expression.';
  } catch (e) { console.error(e); }
}

async function fetchWeather() {
  const cityInput = document.getElementById('weatherCityInput');
  const city = cityInput && cityInput.value.trim() ? cityInput.value.trim() : 'Delhi';
  try {
    const res = await fetch(`${API_BASE}/api/weather?city=${encodeURIComponent(city)}`);
    const data = await res.json();
    if (document.getElementById('weatherTemp')) document.getElementById('weatherTemp').innerText = `${data.temp || '--'}°C`;
    if (document.getElementById('weatherDesc')) document.getElementById('weatherDesc').innerText = data.description || '--';
    if (document.getElementById('weatherCity')) document.getElementById('weatherCity').innerText = data.city || city;
    if (document.getElementById('weatherHumidity')) document.getElementById('weatherHumidity').innerText = `${data.humidity || '--'}%`;
    if (document.getElementById('weatherWind')) document.getElementById('weatherWind').innerText = `${data.wind_speed || '--'} km/h`;
  } catch (e) { console.error(e); }
}

async function fetchNews() {
  const listEl = document.getElementById('newsFeedList');
  if (!listEl) return;
  try {
    const res = await fetch(`${API_BASE}/api/news`);
    const data = await res.json();
    const articles = data.articles || [];
    listEl.innerHTML = '';
    if (articles.length === 0) {
      listEl.innerHTML = '<p class="loading-news">No news headlines available.</p>';
      return;
    }
    articles.forEach(a => {
      const item = document.createElement('div');
      item.className = 'news-item';
      const link = document.createElement('a');
      link.href = a.link || '#';
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.textContent = a.title || '';
      const tag = document.createElement('span');
      tag.className = 'source-tag';
      tag.textContent = `${a.source || 'Intel'}${a.date ? ' • ' + a.date.slice(0, 16) : ''}`;
      item.appendChild(link);
      item.appendChild(tag);
      listEl.appendChild(item);
    });
  } catch (e) { console.error(e); }
}

async function loadQuote() {
  try {
    const res = await fetch(`${API_BASE}/api/productivity/quote`);
    const data = await res.json();
    const box = document.getElementById('dashQuoteBox');
    if (box && data.quote) box.querySelector('.quote-text').innerText = `"${data.quote}"`;
  } catch (e) { console.error(e); }
}

async function loadFact() {
  try {
    const res = await fetch(`${API_BASE}/api/productivity/fact`);
    const data = await res.json();
    const box = document.getElementById('dashFactBox');
    if (box && data.fact) box.querySelector('.fact-text').innerText = `"${data.fact}"`;
  } catch (e) { console.error(e); }
}

async function fetchLogs() {
  const terminal = document.getElementById('logsTerminal');
  if (!terminal) return;
  try {
    const res = await fetch(`${API_BASE}/api/logs?limit=25`);
    const data = await res.json();
    const logs = data.logs || [];
    terminal.innerHTML = '';
    if (logs.length === 0) {
      terminal.innerHTML = '<p class="loading-logs">No command logs found.</p>';
      return;
    }
    logs.forEach(log => {
      const line = document.createElement('div');
      line.className = 'log-line';
      line.innerText = log;
      terminal.appendChild(line);
    });
    terminal.scrollTop = terminal.scrollHeight;
  } catch (e) { console.error(e); }
}

function loadInitialData() {
  fetchTelemetry();
  loadQuote();
  loadFact();
  loadTodos();
  fetchWeather();
}

// ==============================================================================
// FLOATING HUD CALCULATOR & QUICK NOTEPAD WIDGETS
// ==============================================================================
let hudCalcExpr = '';

function openHudWidget(modalId) {
  const el = document.getElementById(modalId);
  if (el) el.style.display = 'flex';
}

function closeHudWidget(modalId) {
  const el = document.getElementById(modalId);
  if (el) el.style.display = 'none';
}

function safeEvaluateMathExpr(rawExpr) {
  const expr = String(rawExpr || '').replace(/\s+/g, '');
  if (!expr || expr.length > 80 || !/^[0-9+\-*/.%()]+$/.test(expr)) {
    throw new Error('Invalid math expression');
  }
  const tokens = expr.match(/\d*\.?\d+|[+\-*/%()]/g);
  if (!tokens || tokens.join('') !== expr) {
    throw new Error('Invalid tokens');
  }
  let pos = 0;
  function parseExpr() {
    let val = parseTerm();
    while (pos < tokens.length && (tokens[pos] === '+' || tokens[pos] === '-')) {
      const op = tokens[pos++];
      const rhs = parseTerm();
      val = op === '+' ? val + rhs : val - rhs;
    }
    return val;
  }
  function parseTerm() {
    let val = parseFactor();
    while (pos < tokens.length && (tokens[pos] === '*' || tokens[pos] === '/' || tokens[pos] === '%')) {
      const op = tokens[pos++];
      const rhs = parseFactor();
      if (op === '*') val *= rhs;
      else if (op === '/') {
        if (rhs === 0) throw new Error('Division by zero');
        val /= rhs;
      } else {
        if (rhs === 0) throw new Error('Division by zero');
        val %= rhs;
      }
    }
    return val;
  }
  function parseFactor() {
    if (tokens[pos] === '+') { pos++; return parseFactor(); }
    if (tokens[pos] === '-') { pos++; return -parseFactor(); }
    if (tokens[pos] === '(') {
      pos++;
      const val = parseExpr();
      if (tokens[pos++] !== ')') throw new Error('Unbalanced parentheses');
      return val;
    }
    const numStr = tokens[pos++];
    const num = Number(numStr);
    if (!Number.isFinite(num)) throw new Error('Invalid number');
    return num;
  }
  const result = parseExpr();
  if (pos !== tokens.length || !Number.isFinite(result)) {
    throw new Error('Syntax error');
  }
  return Math.round(result * 1e10) / 1e10;
}

function hudCalcKey(key) {
  const disp = document.getElementById('hudCalcDisplay');
  if (!disp) return;

  if (key === 'C') {
    hudCalcExpr = '';
    disp.value = '0';
    return;
  }
  if (key === 'BACK') {
    hudCalcExpr = hudCalcExpr.slice(0, -1);
    disp.value = hudCalcExpr || '0';
    return;
  }
  if (key === '=') {
    if (!hudCalcExpr) return;
    try {
      const result = safeEvaluateMathExpr(hudCalcExpr);
      hudCalcExpr = Number.isFinite(result) ? String(result) : 'Error';
      disp.value = hudCalcExpr;
      if (hudCalcExpr === 'Error') hudCalcExpr = '';
    } catch (e) {
      disp.value = 'Error';
      hudCalcExpr = '';
    }
    return;
  }

  hudCalcExpr += key;
  disp.value = hudCalcExpr;
}

async function saveHudNotepad() {
  const area = document.getElementById('hudNotepadArea');
  if (!area || !area.value.trim()) {
    showHudToast('Please write something first!', 'warn');
    return;
  }
  try {
    await fetch(`${API_BASE}/api/productivity/notes`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: area.value.trim() }),
    });
    area.value = '';
    closeHudWidget('hudNotepadModal');
    loadNotes();
    showHudToast('Note saved cleanly!');
  } catch (e) {
    console.error(e);
    showHudToast('Failed to save note', 'error');
  }
}


// ==============================================================================
// WHATSAPP HUB, PRIVACY SETTINGS, REMINDERS, STORAGE & CONFIRMATIONS
// ==============================================================================
let wsWhatsApp = null;
let activeConfirmToken = null;

function initWebSocketWhatsApp() {
  const wsProto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  try {
    wsWhatsApp = new WebSocket(`${wsProto}//${window.location.host}/ws/whatsapp`);
    wsWhatsApp.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data);
        if (payload.type === 'lifecycle_state') {
          applyLifecycleState(payload.state);
          return;
        }
        if (payload.type === 'whatsapp_incoming' && payload.message) {
          const m = payload.message;
          const askText = payload.ask_prompt || `${m.sender} ka WhatsApp par naya message aaya hai, read karun?`;
          if (!payload.silent && lifecycleState === 'ACTIVE_CONVERSATION' && !dndEnabled) {
            showHudToast(`WhatsApp • ${askText}`, 'info', 5500);
            setImmersiveSubtitle('BHUMI', askText);
          }
          if (currentTab === 'whatsapp') loadWhatsAppPanel();
          const spk = document.getElementById('waSpeakToggle');
          if (!payload.silent && !m.muted && !manualMute && !dndEnabled && lifecycleState === 'ACTIVE_CONVERSATION' && (!spk || spk.checked)) {
            speakBrowser(askText, 'warm', () => {
              if (!isSpeaking && !isListening && lifecycleState === 'ACTIVE_CONVERSATION') {
                toggleSpeech();
              }
            });
          }
          refreshWhatsAppStatusOnly();
        } else if (payload.type === 'notification' && payload.event) {
          if (payload.event.kind === 'whatsapp') return;
          if (!payload.event.silent && lifecycleState === 'ACTIVE_CONVERSATION' && !dndEnabled) {
            showHudToast(`${payload.event.title}: ${payload.event.message}`, 'info', 5000);
          }
          if (currentTab === 'settings') loadReminders();
        }
      } catch (e) {}
    };
    wsWhatsApp.onclose = () => {
      setTimeout(initWebSocketWhatsApp, 6000);
    };
  } catch (e) {}
}

function openConfirmModal(message, token, candidates = []) {
  activeConfirmToken = token;
  const modal = document.getElementById('confirmActionModal');
  const msgEl = document.getElementById('confirmActionMessage');
  const candRow = document.getElementById('confirmCandidatesRow');
  if (!modal || !msgEl || !candRow) return;
  msgEl.textContent = message;
  candRow.innerHTML = '';
  if (Array.isArray(candidates) && candidates.length > 0) {
    candidates.forEach(c => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'hud-btn-sm';
      btn.textContent = c;
      btn.onclick = () => resolvePendingConfirm(true, c);
      candRow.appendChild(btn);
    });
  }
  modal.style.display = 'flex';
}

async function resolvePendingConfirm(approve, chosenRecipient = null) {
  const modal = document.getElementById('confirmActionModal');
  if (modal) modal.style.display = 'none';
  try {
    const res = await fetch(`${API_BASE}/api/confirm`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        token: activeConfirmToken,
        chosen_recipient: chosenRecipient,
        approve: Boolean(approve),
      }),
    });
    const data = await res.json();
    activeConfirmToken = null;
    if (data.message) {
      appendChatMessage('ai', data.message);
      speakBrowser(data.message, 'warm');
    }
    if (currentTab === 'whatsapp') loadWhatsAppPanel();
  } catch (e) {
    showHudToast('Confirmation request failed', 'error');
  }
}

async function refreshWhatsAppStatusOnly() {
  try {
    const res = await fetch(`${API_BASE}/api/whatsapp/status`);
    const st = await res.json();
    const badge = document.getElementById('waStatusBadge');
    const hint = document.getElementById('waSessionHint');
    const en = document.getElementById('waEnabledToggle');
    const spk = document.getElementById('waSpeakToggle');
    const ar = document.getElementById('waAutoReplyToggle');
    const pill = document.getElementById('waUnreadBadge');

    if (en) en.checked = Boolean(st.enabled);
    if (spk) spk.checked = Boolean(st.speak_incoming);
    if (ar) ar.checked = Boolean(st.auto_reply_enabled);

    if (badge) {
      let label = st.enabled ? (st.state || 'Waiting') : 'Disabled';
      if (st.connected) {
        label = st.transport === 'dual'
          ? 'Connected (Desktop + Web)'
          : (st.transport === 'windows_desktop' ? 'Connected (WhatsApp Desktop)' : 'Connected (WhatsApp Web)');
      }
      badge.textContent = label;
      badge.style.color = st.connected ? '#00e676' : (st.enabled ? '#ffd166' : '#8fd9ff');
    }
    if (hint && st.connected) {
      hint.textContent = st.cdp_connected
        ? 'WhatsApp Web CDP + Desktop notifications active. Voice send, call & incoming ask-to-read are ready!'
        : 'Windows WhatsApp Desktop connected! Voice send, call & incoming notification ask-to-read are active. (Optional: Launch WhatsApp Web QR for full live message body history sync.)';
    }
    if (pill) {
      const cnt = st.unread_count || 0;
      pill.textContent = String(cnt);
      pill.style.display = cnt > 0 ? 'inline-block' : 'none';
    }
  } catch (e) {}
}

async function autoConnectWhatsAppAndPerms() {
  try {
    await fetch(`${API_BASE}/api/permissions/enable-all`, { method: 'POST' });
    await fetch(`${API_BASE}/api/whatsapp/toggle`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: true, speak_incoming: true }),
    });
    const res = await fetch(`${API_BASE}/api/whatsapp/launch`, { method: 'POST' });
    const data = await res.json();
    await loadPrivacySettings();
    await loadWhatsAppPanel();
    showHudToast(data.message || 'WhatsApp & sabhi permissions connect ho gayi hain!', 'info', 5000);
  } catch (e) {
    showHudToast('WhatsApp connect karne mein dikkat aayi.', 'warn');
  }
}

async function loadWhatsAppPanel() {
  await refreshWhatsAppStatusOnly();
  await Promise.all([loadWhatsAppMessages(), loadWhatsAppContacts(), loadWhatsAppScheduled()]);
}

async function toggleWhatsAppEnabled(enabled) {
  await fetch(`${API_BASE}/api/whatsapp/toggle`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  });
  await loadWhatsAppPanel();
}

async function toggleWhatsAppSetting(field, value) {
  const payload = { enabled: Boolean(document.getElementById('waEnabledToggle')?.checked) };
  payload[field] = Boolean(value);
  await fetch(`${API_BASE}/api/whatsapp/toggle`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  await refreshWhatsAppStatusOnly();
}

async function launchWhatsAppBrowser() {
  showHudToast('Launching WhatsApp Web CDP window...', 'info');
  const res = await fetch(`${API_BASE}/api/whatsapp/launch`, { method: 'POST' });
  const data = await res.json();
  showHudToast(data.message || 'Done', data.success ? 'info' : 'warn', 5000);
  await loadWhatsAppPanel();
}

async function pollWhatsAppNow() {
  const res = await fetch(`${API_BASE}/api/whatsapp/poll`, { method: 'POST' });
  const data = await res.json();
  showHudToast(`WhatsApp Sync: ${data.state} (+${(data.new_messages || []).length} new)`, 'info');
  await loadWhatsAppPanel();
}

async function disconnectWhatsApp() {
  const res = await fetch(`${API_BASE}/api/whatsapp/disconnect`, { method: 'POST' });
  const data = await res.json();
  showHudToast(data.message || 'Disconnected', 'warn');
  await loadWhatsAppPanel();
}

async function loadWhatsAppMessages() {
  const box = document.getElementById('waFeedList');
  if (!box) return;
  const kw = (document.getElementById('waSearchInput')?.value || '').trim();
  const qs = kw ? `?keyword=${encodeURIComponent(kw)}&limit=30` : '?limit=30';
  const res = await fetch(`${API_BASE}/api/whatsapp/messages${qs}`);
  const data = await res.json();
  const msgs = data.messages || [];
  box.innerHTML = '';
  if (msgs.length === 0) {
    box.innerHTML = '<p class="empty-list">No WhatsApp messages recorded yet.</p>';
    return;
  }
  msgs.forEach(m => {
    const card = document.createElement('div');
    card.className = `wa-msg-card ${m.is_unread ? 'unread' : ''}`;
    const meta = document.createElement('div');
    meta.className = 'wa-msg-meta';
    meta.textContent = `${m.direction === 'outgoing' ? 'You -> ' + m.chat_title : m.sender} • ${m.msg_timestamp || ''}`;
    const body = document.createElement('div');
    body.textContent = m.body;
    card.appendChild(meta);
    card.appendChild(body);
    card.onclick = () => {
      const recInput = document.getElementById('waRecipientInput');
      if (recInput) recInput.value = m.chat_title;
    };
    box.appendChild(card);
  });
}

async function sendWhatsAppFromUI() {
  const rec = (document.getElementById('waRecipientInput')?.value || '').trim();
  const msg = (document.getElementById('waMessageInput')?.value || '').trim();
  if (!rec || !msg) { showHudToast('Recipient aur message likhein.', 'warn'); return; }
  const res = await fetch(`${API_BASE}/api/whatsapp/send`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ recipient: rec, message: msg, confirmed: false }),
  });
  const data = await res.json();
  if (data.require_confirmation) {
    openConfirmModal(data.message, data.confirmation_token || null, data.candidates || []);
    return;
  }
  showHudToast(data.message || 'Done', data.success ? 'info' : 'error', 4500);
  if (data.success && document.getElementById('waMessageInput')) {
    document.getElementById('waMessageInput').value = '';
    loadWhatsAppMessages();
  }
}

async function scheduleWhatsAppFromUI() {
  const rec = (document.getElementById('waRecipientInput')?.value || '').trim();
  const msg = (document.getElementById('waMessageInput')?.value || '').trim();
  const dt = (document.getElementById('waScheduleInput')?.value || '').trim();
  if (!rec || !msg || !dt) { showHudToast('Recipient, message aur schedule time select karein.', 'warn'); return; }
  const res = await fetch(`${API_BASE}/api/whatsapp/scheduled`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ recipient: rec, message: msg, send_at: dt }),
  });
  const data = await res.json();
  showHudToast(data.message || 'Scheduled', data.success ? 'info' : 'error');
  loadWhatsAppScheduled();
}

async function summarizeWhatsAppUnread() {
  const res = await fetch(`${API_BASE}/api/whatsapp/summary`);
  const data = await res.json();
  const text = data.summary || data.message || 'No unread summary.';
  appendChatMessage('ai', text);
  speakBrowser(text, 'warm');
  showHudToast('Unread summary ready in chat!', 'info');
}

async function suggestWhatsAppReply() {
  const rec = (document.getElementById('waRecipientInput')?.value || '').trim() || '';
  const url = rec ? `${API_BASE}/api/whatsapp/suggest-reply?contact=${encodeURIComponent(rec)}` : `${API_BASE}/api/whatsapp/suggest-reply`;
  const res = await fetch(url, { method: 'POST' });
  const data = await res.json();
  if (data.suggested_reply) {
    const msgEl = document.getElementById('waMessageInput');
    const recEl = document.getElementById('waRecipientInput');
    if (msgEl) msgEl.value = data.suggested_reply;
    if (recEl && data.recipient) recEl.value = data.recipient;
  }
  showHudToast(data.message || 'Draft prepared', data.success ? 'info' : 'warn', 4500);
}

async function loadWhatsAppContacts() {
  const box = document.getElementById('waContactsList');
  if (!box) return;
  const res = await fetch(`${API_BASE}/api/whatsapp/contacts`);
  const data = await res.json();
  const list = data.contacts || [];
  box.innerHTML = '';
  if (list.length === 0) {
    box.innerHTML = '<p class="empty-list">Contacts appear here automatically after sync.</p>';
    return;
  }
  list.forEach(c => {
    const row = document.createElement('div');
    row.className = 'wa-msg-card';
    row.style.display = 'flex';
    row.style.justifyContent = 'space-between';
    row.style.alignItems = 'center';
    const label = document.createElement('span');
    label.textContent = c.name;
    const btns = document.createElement('div');
    btns.style.display = 'flex';
    btns.style.gap = '6px';
    const pBtn = document.createElement('button');
    pBtn.type = 'button';
    pBtn.className = 'hud-btn-sm';
    pBtn.textContent = c.priority ? '★ Priority' : '☆ Normal';
    pBtn.onclick = () => toggleContactPref(c.name, !c.priority, c.muted);
    const mBtn = document.createElement('button');
    mBtn.type = 'button';
    mBtn.className = 'hud-btn-sm';
    mBtn.textContent = c.muted ? 'Muted' : 'Mute';
    mBtn.onclick = () => toggleContactPref(c.name, c.priority, !c.muted);
    btns.appendChild(pBtn);
    btns.appendChild(mBtn);
    row.appendChild(label);
    row.appendChild(btns);
    box.appendChild(row);
  });
}

async function toggleContactPref(name, priority, muted) {
  await fetch(`${API_BASE}/api/whatsapp/contacts`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, priority, muted }),
  });
  loadWhatsAppContacts();
}

async function loadWhatsAppScheduled() {
  const box = document.getElementById('waScheduledList');
  if (!box) return;
  const res = await fetch(`${API_BASE}/api/whatsapp/scheduled`);
  const data = await res.json();
  const rows = data.scheduled || [];
  box.innerHTML = '';
  if (rows.length === 0) {
    box.innerHTML = '<p class="empty-list">No scheduled messages.</p>';
    return;
  }
  rows.forEach(s => {
    const row = document.createElement('div');
    row.className = 'wa-msg-card';
    row.textContent = `[${s.status}] ${s.recipient} (${s.send_at}): ${s.message}`;
    box.appendChild(row);
  });
}

// ==============================================================================
// PRIVACY, REMINDERS, MEMORY & STORAGE PANEL
// ==============================================================================
async function loadPrivacySettings() {
  try {
    const [res, lcRes] = await Promise.all([
      fetch(`${API_BASE}/api/settings`),
      fetch(`${API_BASE}/api/lifecycle/state`),
    ]);
    const data = await res.json();
    const lc = await lcRes.json();
    const st = data.settings || {};

    manualMute = Boolean(st.manual_mute);
    dndEnabled = Boolean(st.dnd_enabled);
    conversationTimeoutSec = Number(st.conversation_timeout_sec ?? 120);
    wakeWordEnabled = Boolean(st.wake_word_enabled ?? true);
    if (st.voice_speed !== undefined) voiceSpeed = Number(st.voice_speed);
    if (st.voice_volume !== undefined) voiceVolume = Number(st.voice_volume);
    if (st.avatar_plugin && window.BhumiAvatar && window.BhumiAvatar.pluginId !== st.avatar_plugin) {
      window.BhumiAvatar.switchPlugin(st.avatar_plugin);
    }
    if (window.BhumiAvatar) {
      if (st.animation_quality) window.BhumiAvatar.setQuality(st.animation_quality);
      if (st.expression_intensity !== undefined) window.BhumiAvatar.setExpressionIntensity(st.expression_intensity);
    }
    const qSel = document.getElementById('animationQualitySelect');
    if (qSel && st.animation_quality) qSel.value = st.animation_quality;

    const comp = document.getElementById('companionToggle');
    const idleBox = document.getElementById('setIdleToggle');
    const notif = document.getElementById('setDesktopNotifToggle');
    const qh = document.getElementById('setQuietHoursToggle');
    const qs = document.getElementById('setQuietStart');
    const qe = document.getElementById('setQuietEnd');
    const ww = document.getElementById('setWakeWordToggle');
    const dndBox = document.getElementById('setDndToggle');
    const muteBox = document.getElementById('setManualMuteToggle');
    const nSound = document.getElementById('setNotifSoundToggle');
    const critSleep = document.getElementById('setCriticalSleepToggle');
    const stStandby = document.getElementById('setStartStandbyToggle');
    const ctInp = document.getElementById('setConvTimeoutInput');
    const pChk = document.getElementById('setPriorityCheckinToggle');
    const pSel = document.getElementById('personalityIntensitySelect');
    const jTog = document.getElementById('jealousyEnabledToggle');
    const rfTog = document.getElementById('setReminderFollowupToggle');
    const mpSel = document.getElementById('missedReminderPolicySelect');
    const wsTog = document.getElementById('setWinAutostartToggle');

    if (comp) comp.checked = Boolean(st.idle_companion_enabled);
    if (idleBox) idleBox.checked = Boolean(st.idle_companion_enabled);
    const proEn = document.getElementById('setProEnabledToggle');
    const busyBox = document.getElementById('setBusyModeToggle');
    const proCool = document.getElementById('setProCooldownInput');
    const proMax = document.getElementById('setProMaxInput');
    if (proEn) proEn.checked = Boolean(st.proactive_enabled ?? true);
    if (busyBox) busyBox.checked = Boolean(st.proactive_busy_mode ?? false);
    if (proCool && st.proactive_cooldown_min) proCool.value = String(st.proactive_cooldown_min);
    if (proMax && st.proactive_daily_max) proMax.value = String(st.proactive_daily_max);
    if (notif) notif.checked = Boolean(st.allow_desktop_notifications);
    const deskAuto = document.getElementById('setDesktopAutoToggle');
    const webAuto = document.getElementById('setBrowserAutoToggle');
    if (deskAuto) deskAuto.checked = Boolean(st.allow_desktop_automation ?? true);
    if (webAuto) webAuto.checked = Boolean(st.allow_browser_automation ?? true);
    if (qh) qh.checked = Boolean(st.quiet_hours_enabled);
    if (qs && st.quiet_hours_start) qs.value = st.quiet_hours_start;
    if (qe && st.quiet_hours_end) qe.value = st.quiet_hours_end;
    if (ww) ww.checked = wakeWordEnabled;
    if (dndBox) dndBox.checked = dndEnabled;
    if (muteBox) muteBox.checked = manualMute;
    if (nSound) nSound.checked = Boolean(st.notification_sound_enabled ?? true);
    if (critSleep) critSleep.checked = Boolean(st.allow_critical_reminders_during_sleep);
    if (stStandby) stStandby.checked = Boolean(st.start_in_standby);
    if (ctInp) ctInp.value = String(conversationTimeoutSec);
    if (pChk) pChk.checked = Boolean(st.priority_checkin_enabled ?? true);
    if (pSel && st.personality_intensity) pSel.value = st.personality_intensity;
    if (jTog && st.jealousy_enabled !== undefined) jTog.checked = Boolean(st.jealousy_enabled);
    if (rfTog) rfTog.checked = Boolean(st.reminder_followup_enabled ?? true);
    if (mpSel && st.missed_reminder_policy) mpSel.value = st.missed_reminder_policy;
    if (wsTog) wsTog.checked = Boolean(st.windows_autostart_enabled);

    const dndBtn = document.getElementById('dndBtn');
    const muteBtn = document.getElementById('muteBtn');
    const muteLbl = document.getElementById('muteBtnLabel');
    if (dndBtn) dndBtn.classList.toggle('pill-active', dndEnabled);
    if (muteBtn) muteBtn.classList.toggle('pill-active', manualMute);
    if (muteLbl) muteLbl.textContent = manualMute ? 'Muted' : 'Mute';

    updateWakeWordUI();
    applyLifecycleState(lc.state || 'ACTIVE_CONVERSATION');
    await refreshWhatsAppStatusOnly();
  } catch (e) {}
}

async function enableAllPermissionsUI() {
  try {
    const res = await fetch(`${API_BASE}/api/permissions/enable-all`, { method: 'POST' });
    const data = await res.json();
    if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
      navigator.mediaDevices.getUserMedia({ audio: true }).then(s => s.getTracks().forEach(t => t.stop())).catch(() => {});
    }
    await loadPrivacySettings();
    showHudToast(data.message || 'Desktop, browser, screen vision aur mic permissions enable ho gayi hain!', 'info');
  } catch (e) {
    showHudToast('Permissions enable karne mein error aaya.', 'warn');
  }
}

async function toggleSleepStandby() {
  const enteringSleep = lifecycleState === 'ACTIVE_CONVERSATION';
  const ep = enteringSleep ? '/api/lifecycle/sleep' : '/api/lifecycle/wake';
  const res = await fetch(`${API_BASE}${ep}`, { method: 'POST' });
  const data = await res.json();
  if (enteringSleep) stopActiveAudio();
  applyLifecycleState(data.state);
  showHudToast(enteringSleep ? 'BHUMI entered sleep standby (say "Bhumi" to wake).' : 'BHUMI awake & ready!', 'info');
}

async function toggleDndMode() {
  const next = !dndEnabled;
  await fetch(`${API_BASE}/api/lifecycle/dnd?enabled=${next ? 'true' : 'false'}`, { method: 'POST' });
  await loadPrivacySettings();
  showHudToast(next ? 'Do Not Disturb ON — voice & notifications silenced.' : 'Do Not Disturb OFF.', next ? 'warn' : 'info');
}

async function toggleManualMute() {
  const next = !manualMute;
  await fetch(`${API_BASE}/api/lifecycle/mute?muted=${next ? 'true' : 'false'}`, { method: 'POST' });
  if (next) stopActiveAudio();
  await loadPrivacySettings();
  showHudToast(next ? 'Manual Mute ON.' : 'Audio Unmuted.', 'info');
}

async function saveConversationTimeout() {
  const val = Math.max(0, Math.min(3600, Number(document.getElementById('setConvTimeoutInput')?.value || 120)));
  await updatePrivacySetting('conversation_timeout_sec', val);
}

async function updatePrivacySetting(key, value) {
  const updates = {};
  updates[key] = value;
  await fetch(`${API_BASE}/api/settings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates }),
  });
  await loadPrivacySettings();
  showHudToast(`Setting '${key}' updated!`, 'info');
}

async function saveQuietHoursWindow() {
  const s = document.getElementById('setQuietStart')?.value || '23:00';
  const e = document.getElementById('setQuietEnd')?.value || '07:00';
  await fetch(`${API_BASE}/api/settings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates: { quiet_hours_start: s, quiet_hours_end: e } }),
  });
  showHudToast(`Quiet hours window saved (${s} - ${e})`, 'info');
}

async function loadSettingsPanel() {
  await Promise.all([loadPrivacySettings(), loadStoragePanel(), loadReminders(), loadMemories(), loadServicesPanel()]);
}

function fmtBytes(b) {
  if (!b) return '0 B';
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / (1024 * 1024)).toFixed(2)} MB`;
}

async function loadStoragePanel() {
  const statsBox = document.getElementById('storageStatsBox');
  const bkpBox = document.getElementById('backupListBox');
  if (!statsBox) return;
  const [stRes, bRes] = await Promise.all([
    fetch(`${API_BASE}/api/storage/stats`),
    fetch(`${API_BASE}/api/storage/backups`),
  ]);
  const st = await stRes.json();
  const bkps = (await bRes.json()).backups || [];
  statsBox.innerHTML = `
    <div class="storage-stat-cell"><b>SQLite DB</b><div>${fmtBytes(st.db_bytes)}</div></div>
    <div class="storage-stat-cell"><b>Logs</b><div>${fmtBytes(st.logs?.bytes)} (${st.logs?.files || 0} files)</div></div>
    <div class="storage-stat-cell"><b>Backups</b><div>${fmtBytes(st.backups?.bytes)} (${st.backups?.files || 0})</div></div>
    <div class="storage-stat-cell"><b>Total Tracked</b><div>${fmtBytes(st.total_bytes)}</div></div>
  `;
  if (bkpBox) {
    bkpBox.innerHTML = '';
    if (bkps.length === 0) {
      bkpBox.innerHTML = '<p class="empty-list">No backups yet.</p>';
    } else {
      bkps.forEach(b => {
        const div = document.createElement('div');
        div.className = 'wa-msg-card';
        div.style.display = 'flex';
        div.style.justifyContent = 'space-between';
        div.style.alignItems = 'center';
        const span = document.createElement('span');
        span.textContent = `${b.filename} (${fmtBytes(b.bytes)})`;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'hud-btn-sm';
        btn.textContent = 'Restore';
        btn.onclick = () => restoreDatabaseBackup(b.filename);
        div.appendChild(span);
        div.appendChild(btn);
        bkpBox.appendChild(div);
      });
    }
  }
}

async function createDatabaseBackup() {
  const res = await fetch(`${API_BASE}/api/storage/backup`, { method: 'POST' });
  const data = await res.json();
  showHudToast(`Backup created: ${data.filename}`, 'info');
  loadStoragePanel();
}

async function restoreDatabaseBackup(filename) {
  const res = await fetch(`${API_BASE}/api/storage/restore`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename }),
  });
  const data = await res.json();
  showHudToast(data.message || 'Restore done', data.success ? 'info' : 'error');
  loadSettingsPanel();
}

async function cleanupStorageNow() {
  const res = await fetch(`${API_BASE}/api/storage/cleanup`, { method: 'POST' });
  const data = await res.json();
  showHudToast(`Storage cleaned! Freed ${fmtBytes(data.bytes_freed || 0)}`, 'info');
  loadStoragePanel();
}

async function loadReminders(searchQuery = '') {
  const box = document.getElementById('remindersListBox');
  if (!box) return;
  const url = searchQuery ? `${API_BASE}/api/productivity/reminders?q=${encodeURIComponent(searchQuery)}` : `${API_BASE}/api/productivity/reminders`;
  const res = await fetch(url);
  const data = await res.json();
  const list = data.reminders || [];
  box.innerHTML = '';
  if (list.length === 0) {
    box.innerHTML = '<p class="empty-list">No active reminders.</p>';
    return;
  }
  list.forEach(r => {
    const row = document.createElement('div');
    row.className = 'wa-msg-card';
    row.style.display = 'flex';
    row.style.justifyContent = 'space-between';
    row.style.alignItems = 'center';
    const txt = document.createElement('span');
    const recTag = r.recurrence && r.recurrence !== 'none' ? ` [${r.recurrence}]` : '';
    txt.textContent = `[${r.status}]${recTag} ${r.task} (${(r.trigger_at || '').replace('T', ' ').slice(0, 16)})`;
    const acts = document.createElement('div');
    acts.style.display = 'flex';
    acts.style.gap = '6px';
    const snz = document.createElement('button');
    snz.type = 'button';
    snz.className = 'hud-btn-sm';
    snz.textContent = '+5m';
    snz.onclick = async () => { await fetch(`${API_BASE}/api/productivity/reminders/${r.id}/snooze?minutes=5`, { method: 'POST' }); loadReminders(searchQuery); };
    const doneB = document.createElement('button');
    doneB.type = 'button';
    doneB.className = 'hud-btn-sm';
    doneB.textContent = 'Done';
    doneB.onclick = async () => { await fetch(`${API_BASE}/api/productivity/reminders/${r.id}/status?status=completed`, { method: 'POST' }); loadReminders(searchQuery); };
    const delB = document.createElement('button');
    delB.type = 'button';
    delB.className = 'hud-btn-sm';
    delB.textContent = '×';
    delB.onclick = async () => { await fetch(`${API_BASE}/api/productivity/reminders/${r.id}`, { method: 'DELETE' }); loadReminders(searchQuery); };
    acts.appendChild(snz);
    acts.appendChild(doneB);
    acts.appendChild(delB);
    row.appendChild(txt);
    row.appendChild(acts);
    box.appendChild(row);
  });
}

function searchRemindersUI(q) {
  loadReminders((q || '').trim());
}

async function addReminderFromUI() {
  const inp = document.getElementById('newReminderInput');
  const q = (inp?.value || '').trim();
  if (!q) return;
  const res = await fetch(`${API_BASE}/api/productivity/reminders`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query: q }),
  });
  const data = await res.json();
  showHudToast(data.message || 'Reminder updated', data.success ? 'info' : 'warn');
  if (data.success && inp) inp.value = '';
  loadReminders();
}

async function loadMemories() {
  const box = document.getElementById('memoriesListBox');
  if (!box) return;
  const res = await fetch(`${API_BASE}/api/memory`);
  const data = await res.json();
  const list = data.memories || [];
  box.innerHTML = '';
  if (list.length === 0) {
    box.innerHTML = '<p class="empty-list">No personal memories stored yet.</p>';
    return;
  }
  list.forEach(m => {
    const row = document.createElement('div');
    row.className = 'wa-msg-card';
    row.style.display = 'flex';
    row.style.justifyContent = 'space-between';
    row.style.alignItems = 'center';
    row.style.gap = '6px';
    const span = document.createElement('span');
    span.textContent = `${m.key}: ${m.value}`;
    const acts = document.createElement('div');
    acts.style.display = 'flex';
    acts.style.gap = '6px';
    const editBtn = document.createElement('button');
    editBtn.type = 'button';
    editBtn.className = 'hud-btn-sm';
    editBtn.textContent = 'Edit';
    editBtn.onclick = async () => {
      const nv = window.prompt(`Update memory '${m.key}':`, m.value);
      if (nv && nv.trim()) {
        await fetch(`${API_BASE}/api/memory/${m.id}`, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ value: nv.trim() }),
        });
        loadMemories();
      }
    };
    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'hud-btn-sm';
    del.textContent = '×';
    del.onclick = async () => { await fetch(`${API_BASE}/api/memory/${m.id}`, { method: 'DELETE' }); loadMemories(); };
    acts.appendChild(editBtn);
    acts.appendChild(del);
    row.appendChild(span);
    row.appendChild(acts);
    box.appendChild(row);
  });
}

async function searchMemoriesUI(queryText) {
  const q = (queryText || '').trim();
  if (!q) { loadMemories(); return; }
  const box = document.getElementById('memoriesListBox');
  if (!box) return;
  const res = await fetch(`${API_BASE}/api/memory/search?q=${encodeURIComponent(q)}`);
  const hits = (await res.json()).hits || [];
  box.innerHTML = '';
  if (hits.length === 0) {
    box.innerHTML = '<p class="empty-list">No matching memories found.</p>';
    return;
  }
  hits.forEach(h => {
    const row = document.createElement('div');
    row.className = 'wa-msg-card';
    row.textContent = `[${h.source}] ${h.title}: ${h.content}`;
    box.appendChild(row);
  });
}

async function loadServicesPanel() {
  const box = document.getElementById('servicesStatusBox');
  if (!box) return;
  try {
    const res = await fetch(`${API_BASE}/api/services/status`);
    const s = await res.json();
    box.innerHTML = `
      <div class="storage-stat-cell"><b>Scheduler</b><div>${s.scheduler_running ? 'Running (' + s.scheduler_jobs + ' jobs)' : 'Stopped'}</div></div>
      <div class="storage-stat-cell"><b>WhatsApp Poller</b><div>${s.whatsapp_poller_alive ? 'Active' : (s.whatsapp_poller_enabled ? 'Enabled (Idle)' : 'Off')}</div></div>
      <div class="storage-stat-cell"><b>Wake Listener</b><div>${s.wake_listener_running ? 'Active' : 'Browser/Standby'}</div></div>
      <div class="storage-stat-cell"><b>Win Autostart</b><div>${s.startup?.enabled ? 'Enabled' : 'Disabled'}</div></div>
    `;
  } catch (e) {}
}

async function controlServiceUI(service, action) {
  const res = await fetch(`${API_BASE}/api/services/${encodeURIComponent(service)}/${encodeURIComponent(action)}`, { method: 'POST' });
  if (res.ok) {
    showHudToast(`Service '${service}' -> ${action} completed.`, 'info');
    loadServicesPanel();
  }
}

async function toggleWindowsAutostartUI(enabled) {
  const res = await fetch(`${API_BASE}/api/system/startup`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled: Boolean(enabled) }),
  });
  const data = await res.json();
  showHudToast(data.message || 'Startup setting updated', data.success ? 'info' : 'error');
  loadServicesPanel();
}

async function loadPriorityReport(scope = 'daily') {
  const box = document.getElementById('priorityReportBox');
  if (!box) return;
  const res = await fetch(`${API_BASE}/api/priorities/report?scope=${encodeURIComponent(scope)}`);
  const data = await res.json();
  box.textContent = data.message || 'No report available.';
}

async function triggerPriorityCheckinUI() {
  const res = await fetch(`${API_BASE}/api/priorities/checkin/trigger`, { method: 'POST' });
  const data = await res.json();
  showHudToast(data.message || 'No check-in due', data.success ? 'info' : 'warn', 5500);
}

async function addMemoryFromUI() {
  const inp = document.getElementById('newMemoryInput');
  const val = (inp?.value || '').trim();
  if (!val) return;
  await fetch(`${API_BASE}/api/memory`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ key: val.slice(0, 48), value: val, category: 'fact' }),
  });
  if (inp) inp.value = '';
  loadMemories();
}


// ==============================================================================
// PRIORITY TASKS, SMART INBOX FOLLOW-UPS, AI MODELS, VOICE & SCREEN VISION UI
// ==============================================================================
async function loadPrioritiesAndInboxPanel() {
  await Promise.all([loadPrioritiesList(), loadFollowupsPanel()]);
}

async function loadPrioritiesList() {
  const box = document.getElementById('prioritiesListBox');
  const statsLbl = document.getElementById('prioritiesStatsLabel');
  if (!box) return;
  const res = await fetch(`${API_BASE}/api/priorities`);
  const data = await res.json();
  const list = data.tasks || [];
  if (statsLbl) statsLbl.textContent = `${data.completed_count || 0}/${data.total || 0} completed (${data.completion_pct || 0}%)`;
  box.innerHTML = '';
  if (list.length === 0) {
    box.innerHTML = '<p class="empty-list">No priority tasks set for today.</p>';
    return;
  }
  list.forEach(t => {
    const row = document.createElement('div');
    row.className = 'wa-msg-card';
    row.style.display = 'flex';
    row.style.justifyContent = 'space-between';
    row.style.alignItems = 'center';
    row.style.gap = '8px';
    const info = document.createElement('div');
    info.innerHTML = `<b>[${t.priority_level}]</b> ${t.title} <small style="color:#8fd9ff;">(${t.status}, ${t.progress_pct}%)</small>`;
    const acts = document.createElement('div');
    acts.style.display = 'flex';
    acts.style.gap = '6px';
    const p50 = document.createElement('button');
    p50.type = 'button';
    p50.className = 'hud-btn-sm';
    p50.textContent = '50%';
    p50.onclick = async () => {
      await fetch(`${API_BASE}/api/priorities/${t.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ progress_pct: 50, status: 'PARTIALLY_COMPLETED' }) });
      loadPrioritiesList();
    };
    const pDone = document.createElement('button');
    pDone.type = 'button';
    pDone.className = 'hud-btn-sm';
    pDone.textContent = 'Done';
    pDone.onclick = async () => {
      await fetch(`${API_BASE}/api/priorities/${t.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ progress_pct: 100, status: 'COMPLETED' }) });
      loadPrioritiesList();
    };
    const pDel = document.createElement('button');
    pDel.type = 'button';
    pDel.className = 'hud-btn-sm';
    pDel.textContent = '×';
    pDel.onclick = async () => {
      await fetch(`${API_BASE}/api/priorities/${t.id}`, { method: 'DELETE' });
      loadPrioritiesList();
    };
    acts.appendChild(p50);
    acts.appendChild(pDone);
    acts.appendChild(pDel);
    row.appendChild(info);
    row.appendChild(acts);
    box.appendChild(row);
  });
}

async function addPriorityTasksFromUI() {
  const inp = document.getElementById('priorityBatchInput');
  const q = (inp?.value || '').trim();
  if (!q) return;
  const res = await fetch(`${API_BASE}/api/priorities`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query: q }),
  });
  const data = await res.json();
  if (data.success && inp) inp.value = '';
  showHudToast(data.message || 'Priorities updated!', data.success ? 'info' : 'warn', 4500);
  loadPrioritiesList();
}

async function carryForwardPrioritiesUI() {
  const res = await fetch(`${API_BASE}/api/priorities/carry-forward?confirmed=false`, { method: 'POST' });
  const data = await res.json();
  if (data.require_confirmation) {
    openConfirmModal(data.message, data.confirmation_token || null, []);
  } else {
    showHudToast(data.message || 'Done', 'info');
  }
}

async function loadFollowupsPanel() {
  const box = document.getElementById('followupsListBox');
  if (!box) return;
  const res = await fetch(`${API_BASE}/api/followups`);
  const data = await res.json();
  const list = data.followups || [];
  box.innerHTML = '';
  if (list.length === 0) {
    box.innerHTML = '<p class="empty-list">No follow-up suggestions yet.</p>';
    return;
  }
  list.forEach(f => {
    const row = document.createElement('div');
    row.className = 'wa-msg-card';
    row.style.display = 'flex';
    row.style.justifyContent = 'space-between';
    row.style.alignItems = 'center';
    row.style.gap = '8px';
    const txt = document.createElement('div');
    txt.textContent = `[${f.status}] ${f.summary}${f.suggested_due ? ' (Due: ' + f.suggested_due + ')' : ''}`;
    const acts = document.createElement('div');
    acts.style.display = 'flex';
    acts.style.gap = '6px';
    const convBtn = document.createElement('button');
    convBtn.type = 'button';
    convBtn.className = 'hud-btn-sm';
    convBtn.textContent = '+Priority';
    convBtn.onclick = async () => {
      await fetch(`${API_BASE}/api/followups/${f.id}/convert`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target: 'priority' }) });
      loadPrioritiesAndInboxPanel();
      showHudToast('Follow-up promoted to priority task!', 'info');
    };
    const disBtn = document.createElement('button');
    disBtn.type = 'button';
    disBtn.className = 'hud-btn-sm';
    disBtn.textContent = 'Dismiss';
    disBtn.onclick = async () => {
      await fetch(`${API_BASE}/api/followups/${f.id}/status?status=dismissed`, { method: 'POST' });
      loadFollowupsPanel();
    };
    acts.appendChild(convBtn);
    acts.appendChild(disBtn);
    row.appendChild(txt);
    row.appendChild(acts);
    box.appendChild(row);
  });
}

async function addFollowupFromUI() {
  const c = (document.getElementById('followupContactInput')?.value || '').trim() || 'Self';
  const s = (document.getElementById('followupSummaryInput')?.value || '').trim();
  if (!s) return;
  await fetch(`${API_BASE}/api/followups`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ contact: c, summary: s, status: 'approved' }),
  });
  if (document.getElementById('followupSummaryInput')) document.getElementById('followupSummaryInput').value = '';
  loadFollowupsPanel();
}

async function loadBrainVisionPanel() {
  const [mRes, vRes, sRes, pRes] = await Promise.all([
    fetch(`${API_BASE}/api/ai/models`),
    fetch(`${API_BASE}/api/ai/voice-capabilities`),
    fetch(`${API_BASE}/api/settings`),
    fetch(`${API_BASE}/api/personality`),
  ]);
  const m = await mRes.json();
  const vc = await vRes.json();
  const st = (await sRes.json()).settings || {};
  const pers = await pRes.json();

  const statusBox = document.getElementById('aiModelStatusBox');
  if (statusBox) {
    statusBox.innerHTML = `
      <div class="storage-stat-cell"><b>Cloud Gemini</b><div>${m.cloud_configured ? 'Configured' : 'API Key Missing'}</div></div>
      <div class="storage-stat-cell"><b>Local Ollama</b><div>${m.ollama_running ? 'Running (' + (m.ollama_installed_models?.length || 0) + ' models)' : 'Not Running'}</div></div>
      <div class="storage-stat-cell"><b>Active Mode</b><div>${m.ai_mode}</div></div>
      <div class="storage-stat-cell"><b>Local Model</b><div>${m.ollama_active_model}</div></div>
    `;
  }
  const modeSel = document.getElementById('aiModeSelect');
  const olSel = document.getElementById('ollamaModelSelect');
  const avSel = document.getElementById('avatarPluginSelect');
  const svTog = document.getElementById('setScreenVisionToggle');
  const pSel = document.getElementById('personalityIntensitySelect');
  const jTog = document.getElementById('jealousyEnabledToggle');
  const pLbl = document.getElementById('personalityActiveLabel');
  if (modeSel) modeSel.value = m.ai_mode || 'auto';
  if (olSel && m.ollama_active_model) olSel.value = m.ollama_active_model;
  if (avSel && st.avatar_plugin) avSel.value = st.avatar_plugin;
  if (svTog) svTog.checked = Boolean(st.allow_screen_vision ?? true);
  if (pSel && pers.personality_intensity) pSel.value = pers.personality_intensity;
  if (jTog) jTog.checked = Boolean(pers.jealousy_setting_enabled ?? true);
  if (pLbl && pers.label) pLbl.textContent = `${pers.label}${pers.jealousy_enabled ? ' • Jealousy ON' : ' • Jealousy OFF'}`;

  voiceSpeed = Number(vc.voice_speed ?? 1.05);
  voiceVolume = Number(vc.voice_volume ?? 1.0);
  const spdSl = document.getElementById('voiceSpeedSlider');
  const volSl = document.getElementById('voiceVolSlider');
  const vSel = document.getElementById('voiceNameSelect');
  const capsBox = document.getElementById('voiceCapsBox');
  if (spdSl) { spdSl.value = String(voiceSpeed); document.getElementById('voiceSpeedVal').textContent = `${voiceSpeed}x`; }
  if (volSl) { volSl.value = String(voiceVolume); document.getElementById('voiceVolVal').textContent = `${Math.round(voiceVolume * 100)}%`; }
  if (vSel && vc.voice_name) vSel.value = vc.voice_name;
  if (capsBox) {
    capsBox.textContent = `Active Audio: Edge TTS (${vc.online_tts_edge ? 'Ready' : 'Missing'}), Offline SAPI5 (${vc.offline_tts_sapi5 ? 'Ready' : 'Missing'}), Faster-Whisper (${vc.offline_stt_faster_whisper_installed ? 'Installed' : 'Optional'}), Piper (${vc.offline_tts_piper_installed ? 'Installed' : 'Optional'})`;
  }
}

async function savePersonalityConfig() {
  const personality_intensity = document.getElementById('personalityIntensitySelect')?.value || 'playfully_jealous';
  const jealousy_enabled = Boolean(document.getElementById('jealousyEnabledToggle')?.checked);
  const res = await fetch(`${API_BASE}/api/personality`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ personality_intensity, jealousy_enabled }),
  });
  const data = await res.json();
  const pLbl = document.getElementById('personalityActiveLabel');
  if (pLbl && data.label) pLbl.textContent = `${data.label}${data.jealousy_enabled ? ' • Jealousy ON' : ' • Jealousy OFF'}`;
  showHudToast(`Personality updated: ${data.label || personality_intensity}`, 'info');
}

async function saveAiModelConfig() {
  const ai_mode = document.getElementById('aiModeSelect')?.value || 'auto';
  const ollama_model = document.getElementById('ollamaModelSelect')?.value || 'qwen2.5:3b';
  const res = await fetch(`${API_BASE}/api/ai/models`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ai_mode, ollama_model }),
  });
  const data = await res.json();
  showHudToast(`AI Engine updated: ${data.ai_mode} (${data.ollama_active_model})`, 'info');
  loadBrainVisionPanel();
}

async function saveVoiceCustomization() {
  voiceSpeed = Number(document.getElementById('voiceSpeedSlider')?.value || 1.05);
  voiceVolume = Number(document.getElementById('voiceVolSlider')?.value || 1.0);
  const voice_name = document.getElementById('voiceNameSelect')?.value || 'hi-IN-SwaraNeural';
  await fetch(`${API_BASE}/api/settings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates: { voice_speed: voiceSpeed, voice_volume: voiceVolume, voice_name } }),
  });
  showHudToast(`Voice updated (${voice_name}, ${voiceSpeed}x, ${Math.round(voiceVolume * 100)}%)`, 'info');
}

function switchAvatarPluginUI(pluginId) {
  if (window.BhumiAvatar) {
    window.BhumiAvatar.switchPlugin(pluginId);
  }
  updatePrivacySetting('avatar_plugin', pluginId);
}

async function analyzeScreenFromUI() {
  const question = (document.getElementById('visionQuestionInput')?.value || '').trim() || 'Screen par kya hai samjhao?';
  const fileInp = document.getElementById('visionFileInput');
  const outBox = document.getElementById('visionResultBox');
  if (outBox) outBox.textContent = 'Analyzing screen / image via WinRT OCR & Vision...';

  let image_base64 = null;
  if (fileInp && fileInp.files && fileInp.files[0]) {
    image_base64 = await new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ''));
      reader.readAsDataURL(fileInp.files[0]);
    });
  }

  const res = await fetch(`${API_BASE}/api/vision/screen`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, image_base64 }),
  });
  const data = await res.json();
  if (outBox) {
    outBox.textContent = `Window: ${data.window_title || 'Desktop'}\n\nSummary:\n${data.message || ''}\n\nExtracted OCR Text:\n${data.ocr_text || '(None)'}`;
  }
}


// ==============================================================================
// V4 IMMERSIVE COMPANION CONTROLLER, MODE SWITCHER & LIVE VOICE DIAGNOSTICS
// ==============================================================================
function switchAppMode(mode, optionalTab = null) {
  const m = String(mode || 'immersive').toLowerCase();
  if (m === 'companion') {
    const btnC = document.getElementById('modeBtnCompanion');
    if (btnC) btnC.classList.add('active');
    launchDesktopCompanion();
    return;
  }

  currentAppMode = m === 'control' ? 'control' : 'immersive';
  const immRoot = document.getElementById('immersiveRoot');
  const ctrlRoot = document.getElementById('controlCenterRoot');
  if (immRoot) immRoot.classList.toggle('mode-hidden', currentAppMode !== 'immersive');
  if (ctrlRoot) ctrlRoot.classList.toggle('mode-hidden', currentAppMode !== 'control');

  const btnImm = document.getElementById('modeBtnImmersive');
  const btnCtrl = document.getElementById('modeBtnControl');
  const btnComp = document.getElementById('modeBtnCompanion');
  if (btnImm) btnImm.classList.toggle('active', currentAppMode === 'immersive');
  if (btnCtrl) btnCtrl.classList.toggle('active', currentAppMode === 'control');
  if (btnComp) btnComp.classList.remove('active');

  if (window.BhumiAvatar && typeof window.BhumiAvatar.mountTo === 'function') {
    window.BhumiAvatar.mountTo(currentAppMode === 'control' ? '#bhumiAvatarStage' : '#immersiveAvatarStage');
    window.BhumiAvatar.setOutfit(currentAvatarOutfit);
  }
  if (currentAppMode === 'control' && optionalTab) {
    switchTab(optionalTab);
  }
}

function bindGlobalModeShortcuts() {
  document.addEventListener('keydown', (e) => {
    if (e.ctrlKey && e.key === '1') {
      e.preventDefault();
      switchAppMode('immersive');
    } else if (e.ctrlKey && e.key === '2') {
      e.preventDefault();
      switchAppMode('companion');
    } else if (e.ctrlKey && e.key === '3') {
      e.preventDefault();
      switchAppMode('control');
    } else if (e.key === '/' && currentAppMode === 'immersive' && document.activeElement?.tagName !== 'INPUT' && document.activeElement?.tagName !== 'TEXTAREA') {
      e.preventDefault();
      toggleImmersiveInput(true);
    }
  });
}

function setImmersiveSubtitle(speaker, text) {
  const spEl = document.getElementById('immSubtitleSpeaker');
  const txtEl = document.getElementById('immSubtitleText');
  if (spEl) spEl.textContent = String(speaker || 'BHUMI').toUpperCase();
  if (txtEl && text) txtEl.textContent = text;
}

function toggleImmersiveInput(forceOpen = null) {
  const pill = document.getElementById('immChatPill');
  const inp = document.getElementById('immTextInput');
  if (!pill) return;
  const open = forceOpen !== null ? Boolean(forceOpen) : (pill.style.display === 'none');
  pill.style.display = open ? 'flex' : 'none';
  if (open && inp) setTimeout(() => inp.focus(), 40);
}

function changeAvatarOutfit(outfitName) {
  const o = window.BhumiAvatar ? window.BhumiAvatar.setOutfit(outfitName) : outfitName;
  currentAvatarOutfit = o;
  const sel = document.getElementById('immOutfitSelect');
  if (sel) sel.value = o;
  fetch(`${API_BASE}/api/voice/settings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates: { avatar_outfit: o } }),
  }).catch(() => {});
  showHudToast(`Outfit changed to ${o}`, 'info', 2500);
}

function setEnvironmentTheme(theme) {
  currentEnvironmentTheme = String(theme || 'studio').toLowerCase();
  const root = document.getElementById('immersiveRoot');
  if (!root) return;
  let effective = currentEnvironmentTheme;
  if (effective === 'auto') {
    effective = 'studio';
  }
  root.classList.remove('scene-studio', 'scene-day', 'scene-dusk', 'scene-night');
  root.classList.add(`scene-${effective}`);
  const sel = document.getElementById('immThemeSelect');
  if (sel) sel.value = currentEnvironmentTheme;
  fetch(`${API_BASE}/api/voice/settings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates: { environment_theme: currentEnvironmentTheme } }),
  }).catch(() => {});
}

function toggleAmbientMusic() {
  const btn = document.getElementById('immMusicBtn');
  if (ambientAudioPlaying) {
    ambientAudioPlaying = false;
    try { ambientAudioCtx && ambientAudioCtx.close(); } catch (e) {}
    ambientAudioCtx = null;
    if (btn) btn.classList.remove('active');
    return;
  }
  try {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    ambientAudioCtx = new AC();
    const master = ambientAudioCtx.createGain();
    master.gain.setValueAtTime(0.015, ambientAudioCtx.currentTime);
    master.connect(ambientAudioCtx.destination);
    [220.0, 277.18, 329.63].forEach((freq) => {
      const osc = ambientAudioCtx.createOscillator();
      osc.type = 'sine';
      osc.frequency.value = freq;
      osc.connect(master);
      osc.start();
    });
    ambientAudioPlaying = true;
    if (btn) btn.classList.add('active');
  } catch (e) {
    ambientAudioPlaying = false;
  }
}

async function triggerBargeIn() {
  stopActiveAudio();
  try {
    await fetch(`${API_BASE}/api/voice/barge-in`, { method: 'POST' });
    setAiState('listening', 'Listening (Interrupted)...');
    setImmersiveSubtitle('YOU', 'Interrupted — bolo kya chahiye?');
  } catch (e) {}
}

async function initImmersiveAndVoiceDefaults() {
  try {
    const [vsRes, devRes, permRes] = await Promise.all([
      fetch(`${API_BASE}/api/voice/settings`).then(r => r.json()).catch(() => ({})),
      fetch(`${API_BASE}/api/voice/devices`).then(r => r.json()).catch(() => ({})),
      fetch(`${API_BASE}/api/permissions`).then(r => r.json()).catch(() => ({})),
    ]);
    const st = (vsRes && vsRes.settings) || {};
    const perms = (permRes && permRes.permissions) || {};
    window._bhumiAutoCamAllowed = perms.allow_camera_vision !== false;
    if (st.avatar_outfit) {
      currentAvatarOutfit = st.avatar_outfit;
      if (window.BhumiAvatar) window.BhumiAvatar.setOutfit(currentAvatarOutfit);
      const osel = document.getElementById('immOutfitSelect');
      if (osel) osel.value = currentAvatarOutfit;
    }
    setEnvironmentTheme(st.environment_theme || 'auto');

    // Prefer V4 persistent PC Microphone pipeline whenever real Windows audio input is present
    if (devRes && devRes.available) {
      switchMicMode('desktop', true);
      if (wakeWordEnabled) {
        startDesktopWakeEngine();
      }
    } else if (navigator.brave && typeof navigator.brave.isBrave === 'function' && await navigator.brave.isBrave()) {
      switchMicMode('desktop', true);
      if (wakeWordEnabled) startDesktopWakeEngine();
    }

    const defMode = String(st.ui_default_mode || 'immersive').toLowerCase();
    if (defMode === 'control') switchAppMode('control');
    else switchAppMode('immersive');

    if (window._bhumiAutoCamAllowed) {
      initWebcamVision(true);
    }
  } catch (e) {}
}

function updateVoiceDiagnosticsUI(d) {
  if (!d) return;
  const rms = Number(d.input_level_rms || 0);
  const pct = Math.max(0, Math.min(100, Math.round((rms / 900.0) * 100)));

  const vuFill = document.getElementById('diagVuFill');
  const vuRing = document.getElementById('immMicVuRing');
  if (vuFill) vuFill.style.width = `${pct}%`;
  if (vuRing) vuRing.style.transform = `scale(${(1 + pct / 380).toFixed(3)})`;

  const setText = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
  setText('diagRmsVal', rms.toFixed(1));
  setText('diagDbVal', Number(d.input_level_db ?? -90).toFixed(1));
  setText('diagNoiseVal', Number(d.noise_floor_rms ?? 80).toFixed(1));
  setText('diagVadStage', d.vad_stage || 'SILENCE');
  setText('diagVadProb', Number(d.vad_speech_prob || 0).toFixed(3));
  setText('diagConvStage', d.conversation_state || '--');
  setText('diagWakeScore', `${Number(d.wake_score || 0).toFixed(3)} / ${Number(d.wake_threshold || 0.56).toFixed(2)}`);
  setText('diagLastEngine', d.asr_engine || '--');
  setText('diagLastLatency', `${Number(d.last_latency_ms || 0).toFixed(1)} ms`);
  setText('diagLastConf', Number(d.last_confidence || 0).toFixed(2));
  setText('diagBargeEcho', `${d.barge_in_count || 0} / ${d.echo_rejected_count || 0}`);
  setText('diagLastTranscript', d.last_transcript || '(none yet)');
  setText('diagErrorText', d.error ? `Audio Alert: ${d.error}` : '');
}

async function loadVoiceDiagnosticsPanel() {
  try {
    const [devData, diagData, vsData] = await Promise.all([
      fetch(`${API_BASE}/api/voice/devices`).then(r => r.json()),
      fetch(`${API_BASE}/api/voice/diagnostics`).then(r => r.json()),
      fetch(`${API_BASE}/api/voice/settings`).then(r => r.json()),
    ]);

    const sel = document.getElementById('voiceMicSelect');
    if (sel) {
      sel.innerHTML = '';
      const defOpt = document.createElement('option');
      defOpt.value = '-1';
      defOpt.textContent = `System Default (${devData.default_name || 'Auto'})`;
      sel.appendChild(defOpt);
      (devData.devices || []).forEach(dev => {
        const opt = document.createElement('option');
        opt.value = String(dev.index);
        opt.textContent = `#${dev.index} ${dev.name} (${dev.hostapi || ''})`;
        sel.appendChild(opt);
      });
      sel.value = String(devData.selected_index ?? -1);
    }

    const st = (vsData && vsData.settings) || {};
    const bindVal = (id, val, lblId = null, suffix = '') => {
      const el = document.getElementById(id);
      if (el && val !== undefined && val !== null) el.value = String(val);
      if (lblId && val !== undefined) {
        const lbl = document.getElementById(lblId);
        if (lbl) lbl.textContent = `${val}${suffix}`;
      }
    };
    bindVal('voiceWakeSensSlider', st.wake_word_sensitivity ?? 0.68, 'voiceWakeSensVal');
    bindVal('voiceVadSensSlider', st.vad_sensitivity ?? 0.65, 'voiceVadSensVal');
    bindVal('voicePauseMsSlider', st.vad_pause_tolerance_ms ?? 1150, 'voicePauseMsVal', 'ms');
    bindVal('voiceEngineSelect', st.speech_recognition_engine || 'auto');
    bindVal('voiceModelSizeSelect', st.recognition_model || 'base');
    bindVal('voiceLangSelect', st.speech_language || 'auto');

    const nr = document.getElementById('voiceNoiseRedToggle');
    const ec = document.getElementById('voiceEchoCancelToggle');
    const bi = document.getElementById('voiceBargeInToggle');
    if (nr) nr.checked = Boolean(st.noise_reduction_enabled ?? true);
    if (ec) ec.checked = Boolean(st.echo_cancellation_enabled ?? true);
    if (bi) bi.checked = Boolean(st.barge_in_enabled ?? true);

    updateVoiceDiagnosticsUI(diagData);
    renderVoiceModelsGrid(diagData.models || {});
  } catch (e) {
    console.warn('Voice diagnostics load error:', e);
  }
}

async function loadVoiceModelsStatus() {
  try {
    const res = await fetch(`${API_BASE}/api/voice/models/status`).then(r => r.json());
    renderVoiceModelsGrid(res.models || {});
  } catch (e) {}
}

function renderVoiceModelsGrid(models) {
  const grid = document.getElementById('voiceModelsGrid');
  if (!grid) return;
  grid.innerHTML = '';
  const labels = {
    silero_vad: 'Silero VAD v5 ONNX',
    vosk_en_in: 'Vosk Offline (en-IN)',
    whisper_tiny: 'Whisper CTranslate2 (tiny)',
    whisper_base: 'Whisper CTranslate2 (base)',
  };
  Object.entries(models).forEach(([key, info]) => {
    const cell = document.createElement('div');
    cell.className = 'storage-stat-cell';
    const installed = Boolean(info && info.installed);
    const sz = info && info.size_mb ? `${info.size_mb} MB` : '';
    cell.innerHTML = `
      <span>${labels[key] || key}</span>
      <b style="color:${installed ? '#34d399' : '#fbbf24'};">${installed ? `Ready (${sz})` : 'Not Downloaded'}</b>
      ${!installed ? `<button type="button" class="hud-btn-sm" style="margin-top:6px;" onclick="downloadVoiceModelUI('${key}')">Download</button>` : ''}
    `;
    grid.appendChild(cell);
  });
}

async function downloadVoiceModelUI(modelName) {
  showHudToast(`Downloading ${modelName}...`, 'info', 4000);
  try {
    const res = await fetch(`${API_BASE}/api/voice/models/download`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model_name: modelName }),
    }).then(r => r.json());
    showHudToast(res.success ? `Model ${modelName} ready!` : `Download failed: ${res.error}`, res.success ? 'info' : 'warn');
    loadVoiceModelsStatus();
  } catch (e) {}
}

async function changeMicDeviceUI(val) {
  await fetch(`${API_BASE}/api/voice/settings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates: { mic_device_index: Number(val) } }),
  });
  showHudToast('Microphone device updated.', 'info');
  loadVoiceDiagnosticsPanel();
}

async function saveVoicePipelineSettings() {
  const updates = {
    wake_word_sensitivity: Number(document.getElementById('voiceWakeSensSlider')?.value || 0.68),
    vad_sensitivity: Number(document.getElementById('voiceVadSensSlider')?.value || 0.65),
    vad_pause_tolerance_ms: Number(document.getElementById('voicePauseMsSlider')?.value || 1150),
    speech_recognition_engine: document.getElementById('voiceEngineSelect')?.value || 'auto',
    recognition_model: document.getElementById('voiceModelSizeSelect')?.value || 'base',
    speech_language: document.getElementById('voiceLangSelect')?.value || 'auto',
    noise_reduction_enabled: Boolean(document.getElementById('voiceNoiseRedToggle')?.checked),
    echo_cancellation_enabled: Boolean(document.getElementById('voiceEchoCancelToggle')?.checked),
    barge_in_enabled: Boolean(document.getElementById('voiceBargeInToggle')?.checked),
  };
  await fetch(`${API_BASE}/api/voice/settings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates }),
  });
  showHudToast('Voice pipeline settings saved!', 'info');
  loadVoiceDiagnosticsPanel();
}

async function runVoiceMicTest() {
  const box = document.getElementById('voiceTestResultBox');
  if (box) box.textContent = 'Recording 1.6s real audio from active microphone... Speak now!';
  const res = await fetch(`${API_BASE}/api/voice/mic-test`, { method: 'POST' }).then(r => r.json()).catch(e => ({ success: false, error: String(e) }));
  if (box) {
    box.textContent = res.success
      ? `Mic: ${res.mic_name}\nRMS: ${res.rms} (${res.db} dB) | Peak: ${res.peak}\nMax Silero Speech Prob: ${res.max_vad_prob}\nEngine: ${res.engine} | Conf: ${res.confidence}\nTranscript: "${res.transcript || '(silence)'}"`
      : `Mic Test Error: ${res.error}`;
  }
}

async function calibrateRoomNoiseUI() {
  const box = document.getElementById('voiceTestResultBox');
  if (box) box.textContent = 'Sampling ambient room noise for 0.8s (stay quiet)...';
  const res = await fetch(`${API_BASE}/api/voice/calibrate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ duration_sec: 0.8 }),
  }).then(r => r.json()).catch(e => ({ success: false, error: String(e) }));
  if (box) {
    box.textContent = res.success
      ? `Calibrated Noise Floor: ${res.noise_floor_rms} RMS on ${res.mic_name}`
      : `Calibration failed: ${res.error}`;
  }
  loadVoiceDiagnosticsPanel();
}

async function enrollWakeWordUI() {
  const box = document.getElementById('voiceTestResultBox');
  if (box) box.textContent = 'Recording 1.4s wake sample — Say "Bhumi" now!';
  const res = await fetch(`${API_BASE}/api/voice/wake/calibrate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ duration_sec: 1.4 }),
  }).then(r => r.json()).catch(e => ({ success: false, error: String(e) }));
  if (box) {
    box.textContent = res.success
      ? `Enrolled "Bhumi" voice sample #${res.samples} (${res.frames} frames, RMS ${res.rms}) on ${res.mic_name}!`
      : `Wake enrollment notice: ${res.error}`;
  }
}

async function runVoiceTtsTest() {
  const box = document.getElementById('voiceTestResultBox');
  if (box) box.textContent = 'Synthesizing & playing speaker output test...';
  const res = await fetch(`${API_BASE}/api/voice/tts-test`, { method: 'POST' }).then(r => r.json()).catch(e => ({ success: false, error: String(e) }));
  if (res.success && res.tts_url) {
    speakBrowser(res.text || 'Namaste! Main Bhumi hoon, meri awaaz bilkul saaf aa rahi hai.', 'cheerful', null, null, false, 'happy');
  }
  if (box) {
    box.textContent = res.success
      ? `TTS Engine: ${res.engine} | ${res.bytes} bytes | Latency: ${res.latency_ms} ms\nText: "${res.text}"`
      : `TTS Test Error: ${res.error}`;
  }
}


// ==============================================================================
// WEBCAM PRESENCE VISION & NATURAL GAZE TRACKING
// ==============================================================================
function updateCamButtonState(active) {
  const btn = document.getElementById('immCamBtn');
  if (!btn) return;
  btn.classList.toggle('active', Boolean(active));
  btn.title = active ? 'Webcam Presence Vision ON (Click to pause)' : 'Webcam Presence Vision OFF (Click to enable)';
}

function captureCameraFrameB64(maxWidth = 480) {
  try {
    if (!camVisionEnabled || !camVideoEl || camVideoEl.readyState < 2 || !camVideoEl.videoWidth) {
      return null;
    }
    if (!camCanvasEl) camCanvasEl = document.createElement('canvas');
    const vw = camVideoEl.videoWidth;
    const vh = camVideoEl.videoHeight;
    const scale = Math.min(1, maxWidth / vw);
    camCanvasEl.width = Math.max(1, Math.round(vw * scale));
    camCanvasEl.height = Math.max(1, Math.round(vh * scale));
    const ctx = camCanvasEl.getContext('2d');
    if (!ctx) return null;
    ctx.drawImage(camVideoEl, 0, 0, camCanvasEl.width, camCanvasEl.height);
    const dataUrl = camCanvasEl.toDataURL('image/jpeg', 0.72);
    const idx = dataUrl.indexOf(',');
    return idx >= 0 ? dataUrl.slice(idx + 1) : null;
  } catch (e) {
    return null;
  }
}

async function initWebcamVision(autoStart = false) {
  if (camVisionEnabled && camStream) {
    updateCamButtonState(true);
    return true;
  }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    updateCamButtonState(false);
    return false;
  }
  try {
    if (!camVideoEl) {
      camVideoEl = document.createElement('video');
      camVideoEl.autoplay = true;
      camVideoEl.playsInline = true;
      camVideoEl.muted = true;
      camVideoEl.style.display = 'none';
      document.body.appendChild(camVideoEl);
    }
    camStream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: 'user' },
      audio: false,
    });
    camVideoEl.srcObject = camStream;
    await camVideoEl.play().catch(() => {});
    camVisionEnabled = true;
    updateCamButtonState(true);

    if (camSyncTimer) clearInterval(camSyncTimer);
    camSyncTimer = setInterval(() => {
      if (!camVisionEnabled || document.visibilityState !== 'visible') return;
      const b64 = captureCameraFrameB64(480);
      if (!b64) return;
      fetch(`${API_BASE}/api/vision/webcam/frame`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ image_base64: b64 }),
      }).catch(() => {});
    }, 3500);

    if (camGazeTimer) clearInterval(camGazeTimer);
    if (camFaceDetector) {
      camGazeTimer = setInterval(async () => {
        if (!camVisionEnabled || !camVideoEl || camVideoEl.readyState < 2) return;
        try {
          const faces = await camFaceDetector.detect(camVideoEl);
          if (faces && faces.length > 0 && window.BhumiAvatar && typeof window.BhumiAvatar.setGaze === 'function') {
            const box = faces[0].boundingBox;
            const cx = (box.x + box.width * 0.5) / Math.max(1, camVideoEl.videoWidth);
            const cy = (box.y + box.height * 0.5) / Math.max(1, camVideoEl.videoHeight);
            const gx = Math.max(-1, Math.min(1, (0.5 - cx) * 2.2));
            const gy = Math.max(-1, Math.min(1, (cy - 0.5) * 1.8));
            window.BhumiAvatar.setGaze(gx, gy);
          }
        } catch (e) {}
      }, 280);
    }
    return true;
  } catch (err) {
    camVisionEnabled = false;
    updateCamButtonState(false);
    if (!autoStart) {
      setImmersiveSubtitle('SYSTEM', 'Webcam blocked — backend camera fallback active.');
    }
    return false;
  }
}

function stopWebcamVision() {
  if (camSyncTimer) { clearInterval(camSyncTimer); camSyncTimer = null; }
  if (camGazeTimer) { clearInterval(camGazeTimer); camGazeTimer = null; }
  if (camStream) {
    try { camStream.getTracks().forEach(t => t.stop()); } catch (e) {}
    camStream = null;
  }
  camVisionEnabled = false;
  updateCamButtonState(false);
  if (window.BhumiAvatar && typeof window.BhumiAvatar.setGaze === 'function') {
    window.BhumiAvatar.setGaze(0, 0);
  }
}

async function runWebcamPresenceCheck(force = false) {
  if (isListening || isSpeaking || manualMute || dndEnabled) return false;
  const now = Date.now();
  if (!force && (now - camLastPulseTs) < 55000) return false;
  camLastPulseTs = now;
  try {
    const b64 = captureCameraFrameB64(640);
    const res = await fetch(`${API_BASE}/api/vision/webcam/pulse`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ image_base64: b64, force: Boolean(force) }),
    });
    if (!res.ok) return false;
    const data = await res.json();
    if (data && data.noticed && data.message) {
      lastUserActivityTs = Date.now();
      updateEmotionHUD(currentUserEmotion, data.mood || 'warm');
      if (window.BhumiAvatar) {
        if (data.avatar_expression) window.BhumiAvatar.setExpression(data.avatar_expression);
        if (data.gesture && typeof window.BhumiAvatar.setGesture === 'function') {
          window.BhumiAvatar.setGesture(data.gesture, 3800);
        }
      }
      const ttsMsg = data.tts_text || data.message;
      speakBrowser(ttsMsg, data.mood || 'warm', null, () => {
        appendChatMessage('ai', data.message);
      });
      return true;
    }
  } catch (e) {}
  return false;
}

async function toggleCameraVision() {
  if (camVisionEnabled) {
    stopWebcamVision();
    window._bhumiAutoCamAllowed = false;
    fetch(`${API_BASE}/api/voice/settings`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ updates: { allow_camera_vision: false } }),
    }).catch(() => {});
    setImmersiveSubtitle('SYSTEM', 'Camera vision off kar diya.');
    return;
  }
  window._bhumiAutoCamAllowed = true;
  fetch(`${API_BASE}/api/voice/settings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates: { allow_camera_vision: true } }),
  }).catch(() => {});
  const ok = await initWebcamVision(false);
  if (ok) {
    setImmersiveSubtitle('BHUMI', 'Camera on ho gaya — ab main aapko dekh paa rahi hoon.');
    setTimeout(() => { runWebcamPresenceCheck(true); }, 900);
  }
}
window.toggleCameraVision = toggleCameraVision;

// ==============================================================================
// V4.1 PERFORMANCE TELEMETRY, PROACTIVE COMPANION & MEMORY EXPORT HANDLERS
// ==============================================================================
function renderPerformanceMetrics(m) {
  if (!m) return;
  const setT = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
  setT('perfStartupMs', `${Number(m.startup_ms || 0).toFixed(1)} ms`);
  setT('perfWakeMs', `${Number(m.wake_detect_latency_ms || 0).toFixed(1)} ms`);
  setT('perfAsrMs', `${Number(m.asr_latency_ms || 0).toFixed(1)} ms`);
  setT('perfAiFirstMs', `${Number(m.ai_first_token_ms || 0).toFixed(1)} ms`);
  setT('perfAiFullMs', `${Number(m.ai_full_latency_ms || 0).toFixed(1)} ms`);
  setT('perfTtsMs', `${Number(m.tts_first_audio_ms || 0).toFixed(1)} ms`);
  setT('perfTotalMs', `${Number(m.total_response_ms || 0).toFixed(1)} ms`);
  setT('perfQueueInfo', `${Number(m.audio_queue_delay_ms || 0).toFixed(1)} ms / q=${m.audio_queue_size || 0}`);
  setT('perfResInfo', `${Number(m.process_cpu_percent || 0).toFixed(1)}% / ${Number(m.process_ram_mb || 0).toFixed(1)} MB`);
}

async function loadPerformanceMetrics() {
  try {
    const res = await fetch(`${API_BASE}/api/performance/metrics`).then(r => r.json());
    if (res && res.metrics) renderPerformanceMetrics(res.metrics);
  } catch (e) {}
}

async function updateProactiveSettingUI(key, val) {
  const updates = {};
  updates[key] = val;
  await fetch(`${API_BASE}/api/proactive/settings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates }),
  });
  showHudToast(`Proactive setting '${key}' updated!`, 'info');
}

async function saveProactiveLimitsUI() {
  const cooldown_min = Number(document.getElementById('setProCooldownInput')?.value || 30);
  const daily_max = Number(document.getElementById('setProMaxInput')?.value || 6);
  await fetch(`${API_BASE}/api/proactive/settings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates: { cooldown_min, daily_max } }),
  });
  showHudToast(`Proactive cooldown=${cooldown_min}m, daily max=${daily_max} saved!`, 'info');
}

async function evaluateProactiveNow() {
  const res = await fetch(`${API_BASE}/api/proactive/evaluate?bypass_cooldown=true`, { method: 'POST' }).then(r => r.json());
  if (res.initiated && res.message) {
    showHudToast(res.message, 'info', 5500);
    setImmersiveSubtitle('BHUMI', res.message);
    appendChatMessage('ai', res.message);
    speakBrowser(res.message, 'warm');
  } else {
    showHudToast(`Proactive status: ${res.reason || 'Nothing pending right now.'}`, 'warn');
  }
}

async function exportMemoryUI() {
  const res = await fetch(`${API_BASE}/api/memory/export`).then(r => r.json());
  const blob = new Blob([JSON.stringify(res, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `bhumi_memory_export_${new Date().toISOString().slice(0, 10)}.json`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  showHudToast('Personal memory exported to JSON!', 'info');
}

async function resetMemoryUI() {
  await fetch(`${API_BASE}/api/memory/reset`, { method: 'POST' });
  if (typeof loadMemoriesUI === 'function') loadMemoriesUI();
  showHudToast('Personal memory items cleared cleanly.', 'warn');
}
