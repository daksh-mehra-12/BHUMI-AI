// ==============================================================================
// BHUMI AI — Modular Rigged Anime Companion Avatar & Plugin System
// States (12): IDLE | LISTENING | THINKING | SPEAKING | HAPPY | SAD | ANGRY |
//              JEALOUS | SLEEPING | ERROR | SURPRISED | SHY
// ==============================================================================

(function () {
  const VALID_STATES = new Set([
    'IDLE', 'LISTENING', 'THINKING', 'SPEAKING',
    'HAPPY', 'SAD', 'ANGRY', 'JEALOUS',
    'SLEEPING', 'ERROR', 'SURPRISED', 'SHY',
  ]);

  const STATE_ALIASES = {
    ONLINE: 'IDLE',
    READY: 'IDLE',
    DND: 'SLEEPING',
    CONFUSED: 'SURPRISED',
    CURIOUS: 'SURPRISED',
    EXCITED: 'HAPPY',
    EMPATHETIC: 'SAD',
    SUPPORTIVE: 'SAD',
    MOCK_ANGER: 'ANGRY',
    MILD_JEALOUSY: 'JEALOUS',
    CUTE_SULK: 'JEALOUS',
  };

  const STATE_PALETTES = {
    IDLE:      { glow: '#22d3ee', sec: '#a78bfa', label: 'READY • SAY "BHUMI"' },
    LISTENING: { glow: '#f43f5e', sec: '#38bdf8', label: 'LISTENING...' },
    THINKING:  { glow: '#818cf8', sec: '#c084fc', label: 'THINKING...' },
    SPEAKING:  { glow: '#00f0ff', sec: '#34d399', label: 'SPEAKING...' },
    HAPPY:     { glow: '#34d399', sec: '#fbbf24', label: 'HAPPY ✨' },
    SAD:       { glow: '#60a5fa', sec: '#94a3b8', label: 'CARING 🥺' },
    ANGRY:     { glow: '#fb7185', sec: '#f97316', label: 'MOCK ANGER 😤' },
    JEALOUS:   { glow: '#f472b6', sec: '#c084fc', label: 'JEALOUS TEASE 😏' },
    SLEEPING:  { glow: '#64748b', sec: '#475569', label: 'SLEEPING • SAY "BHUMI"' },
    ERROR:     { glow: '#ef4444', sec: '#f59e0b', label: 'OFFLINE / ERROR' },
    SURPRISED: { glow: '#fbbf24', sec: '#38bdf8', label: 'SURPRISED 😮' },
    SHY:       { glow: '#fda4af', sec: '#f472b6', label: 'SHY SMILE 😌' },
  };

  const SUPPORTED_EXPRESSIONS = [
    'happy', 'excited', 'curious', 'thinking', 'confused',
    'surprised', 'shy', 'blushing', 'sad', 'concerned',
    'angry', 'jealous', 'sleeping', 'listening', 'speaking',
  ];

  const SUPPORTED_OUTFITS = ['cardigan', 'hoodie', 'uniform'];

  const EXPRESSION_PALETTES = {
    happy:     { glow: '#34d399', sec: '#fbbf24' },
    excited:   { glow: '#10b981', sec: '#fde047' },
    curious:   { glow: '#38bdf8', sec: '#818cf8' },
    thinking:  { glow: '#818cf8', sec: '#c084fc' },
    confused:  { glow: '#f59e0b', sec: '#a78bfa' },
    surprised: { glow: '#fbbf24', sec: '#38bdf8' },
    shy:       { glow: '#fda4af', sec: '#f472b6' },
    blushing:  { glow: '#fb7185', sec: '#fda4af' },
    sad:       { glow: '#60a5fa', sec: '#94a3b8' },
    concerned: { glow: '#38bdf8', sec: '#93c5fd' },
    angry:     { glow: '#fb7185', sec: '#f97316' },
    jealous:   { glow: '#f472b6', sec: '#c084fc' },
    sleeping:  { glow: '#64748b', sec: '#475569' },
    listening: { glow: '#f43f5e', sec: '#38bdf8' },
    speaking:  { glow: '#00f0ff', sec: '#34d399' },
  };

  const QUALITY_CONFIG = {
    low:      { minFrameMs: 46, lerp: 0.22, particles: false, hairLag: 0.35 },
    balanced: { minFrameMs: 28, lerp: 0.16, particles: true,  hairLag: 0.75 },
    high:     { minFrameMs: 14, lerp: 0.14, particles: true,  hairLag: 1.0 },
  };

  function lerp(a, b, k) {
    return a + (b - a) * k;
  }

  class AvatarPluginRegistry {
    constructor() {
      this._plugins = new Map();
    }

    register(id, meta, factoryFn) {
      this._plugins.set(id, { id, name: meta.name || id, description: meta.description || '', factory: factoryFn });
    }

    list() {
      return Array.from(this._plugins.values()).map(({ id, name, description }) => ({ id, name, description }));
    }

    get(id) {
      return this._plugins.get(id) || this._plugins.get('bhumi-holo-avatar');
    }
  }

  const registry = new AvatarPluginRegistry();

  // ---------------------------------------------------------------------------
  // Built-in Plugin 1: Studio-Film Cel-Shaded Anime Companion ("BHUMI")
  // Kyoto-Animation proportions, faceted amber/cool hair highlights, luminous
  // chestnut irises w/ sky-blue cornea bounce, sunset apricot neck cel-shadow,
  // glacier cardigan over sky-blue tee, and articulated animated hand gestures.
  // ---------------------------------------------------------------------------
  function createAnimeCompanionRig(stageEl, ctrl) {
    const uid = 'av_' + Math.random().toString(36).slice(2, 7);
    const wrap = document.createElement('div');
    wrap.className = 'bhumi-char-wrap bhumi-anime-wrap';
    wrap.innerHTML = `
      <svg viewBox="0 0 420 460" preserveAspectRatio="xMidYMax meet" class="bhumi-char-svg bhumi-anime-svg" aria-label="BHUMI Anime Companion Portrait">
        <defs>
          <filter id="${uid}_blushBlur" x="-60%" y="-60%" width="220%" height="220%">
            <feGaussianBlur stdDeviation="8.2"/>
          </filter>
          <filter id="${uid}_softGlow" x="-30%" y="-30%" width="160%" height="160%">
            <feGaussianBlur stdDeviation="1.8"/>
          </filter>
          <radialGradient id="${uid}_aura" cx="50%" cy="48%" r="52%">
            <stop offset="0%" stop-color="var(--av-glow, #38bdf8)" stop-opacity="0.06"/>
            <stop offset="100%" stop-color="#020305" stop-opacity="0"/>
          </radialGradient>

          <!-- Warm Peach-Ivory Skin & Sunset Apricot Cel-Shadow -->
          <radialGradient id="${uid}_skin" cx="48%" cy="38%" r="64%">
            <stop offset="0%" stop-color="#fff4ea"/>
            <stop offset="56%" stop-color="#ffe6d2"/>
            <stop offset="88%" stop-color="#facdb0"/>
            <stop offset="100%" stop-color="#efb596"/>
          </radialGradient>
          <linearGradient id="${uid}_neckSkin" x1="0%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stop-color="#ee9b73"/>
            <stop offset="38%" stop-color="#fbb69d"/>
            <stop offset="82%" stop-color="#ffe1c9"/>
            <stop offset="100%" stop-color="#ffebd9"/>
          </linearGradient>
          <linearGradient id="${uid}_handSkin" x1="15%" y1="0%" x2="85%" y2="100%">
            <stop offset="0%" stop-color="#ffebd9"/>
            <stop offset="68%" stop-color="#fac8ab"/>
            <stop offset="100%" stop-color="#eca887"/>
          </linearGradient>

          <!-- Obsidian-Charcoal Painted Bob Hair + Rim Highlights -->
          <linearGradient id="${uid}_hairDark" x1="18%" y1="0%" x2="82%" y2="100%">
            <stop offset="0%" stop-color="#222329"/>
            <stop offset="52%" stop-color="#18191f"/>
            <stop offset="100%" stop-color="#0d0e13"/>
          </linearGradient>
          <linearGradient id="${uid}_hairBackGrad" x1="30%" y1="0%" x2="50%" y2="100%">
            <stop offset="0%" stop-color="#17181d"/>
            <stop offset="65%" stop-color="#101116"/>
            <stop offset="100%" stop-color="#0b0c10"/>
          </linearGradient>
          <linearGradient id="${uid}_hairAmberHi" x1="0%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stop-color="#f7dfc6" stop-opacity="0.72"/>
            <stop offset="45%" stop-color="#d49f7b" stop-opacity="0.58"/>
            <stop offset="100%" stop-color="#4f4b48" stop-opacity="0.18"/>
          </linearGradient>

          <!-- Luminous Sclera & Deep Espresso-Amber Iris w/ Aqua Cornea Reflection -->
          <linearGradient id="${uid}_scleraGrad" x1="0%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stop-color="#ccd6e2"/>
            <stop offset="28%" stop-color="#f5f8fc"/>
            <stop offset="100%" stop-color="#ffffff"/>
          </linearGradient>
          <linearGradient id="${uid}_irisGrad" x1="0%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stop-color="#1d181a"/>
            <stop offset="42%" stop-color="#352b2a"/>
            <stop offset="76%" stop-color="#5d4d48"/>
            <stop offset="94%" stop-color="#7c7374"/>
            <stop offset="100%" stop-color="#231d1d"/>
          </linearGradient>

          <!-- Sky-Blue Scoop Tee & Glacier-Ice Cardigan -->
          <linearGradient id="${uid}_teeBlue" x1="15%" y1="0%" x2="85%" y2="100%">
            <stop offset="0%" stop-color="#69d2ec"/>
            <stop offset="58%" stop-color="#4ac1de"/>
            <stop offset="100%" stop-color="#3496b3"/>
          </linearGradient>
          <linearGradient id="${uid}_cardigan" x1="10%" y1="0%" x2="90%" y2="100%">
            <stop offset="0%" stop-color="#eaf7ff"/>
            <stop offset="52%" stop-color="#d7f1ff"/>
            <stop offset="100%" stop-color="#b4d7ef"/>
          </linearGradient>
          <linearGradient id="${uid}_hoodie" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stop-color="#4c1d95"/>
            <stop offset="55%" stop-color="#6d28d9"/>
            <stop offset="100%" stop-color="#831843"/>
          </linearGradient>
          <linearGradient id="${uid}_uniform" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stop-color="#172038"/>
            <stop offset="100%" stop-color="#0c1121"/>
          </linearGradient>

          <!-- Clean Expressive Almond Anime Eye Clip Regions -->
          <clipPath id="${uid}_eyeClipL">
            <path d="M159,163 C162,143 193,142 197,162 C193,179 164,179 159,163 Z"/>
          </clipPath>
          <clipPath id="${uid}_eyeClipR">
            <path d="M223,162 C227,142 258,143 261,163 C256,179 227,179 223,162 Z"/>
          </clipPath>
        </defs>

        <!-- Minimal Studio Ambient Aura -->
        <g id="${uid}_backdropAura" class="av-backdrop-layer">
          <ellipse cx="210" cy="245" rx="205" ry="215" fill="url(#${uid}_aura)"/>
        </g>

        <g id="${uid}_sparkles" opacity="0.14">
          <circle cx="96" cy="140" r="1.5" fill="#fde68a" opacity="0.55"/>
          <circle cx="324" cy="152" r="1.5" fill="#bae6fd" opacity="0.55"/>
        </g>

        <!-- ROOT CHARACTER RIG -->
        <g id="${uid}_root">
          <!-- LAYER 1: BACK BOB HAIR MASS WITH SOFT JAW VOLUME & COLLARBONE C-CURLS -->
          <g id="${uid}_hairBack">
            <path d="M140,104 C115,152 109,230 124,278 C134,302 154,309 166,304 C159,294 155,278 154,254 L266,254 C265,278 261,294 254,304 C266,309 286,302 296,278 C311,230 305,152 280,104 C260,67 236,58 210,58 C184,58 160,67 140,104 Z"
                  fill="url(#${uid}_hairBackGrad)" stroke="#090a0e" stroke-width="1.2" stroke-linejoin="round"/>
            <!-- Soft Curved Outer Bob Ends -->
            <path d="M130,270 C135,293 150,307 167,309 C155,302 145,288 139,268 Z" fill="#14161c"/>
            <path d="M290,270 C285,293 270,307 253,309 C265,302 275,288 281,268 Z" fill="#14161c"/>
            <!-- Soft Glacier Rim Separating Dark Hair From Black Studio -->
            <path d="M143,100 C121,150 115,226 128,274 C135,291 147,302 162,306" fill="none" stroke="#bbd5eb" stroke-opacity="0.30" stroke-width="1.45" stroke-linecap="round"/>
            <path d="M277,100 C299,150 305,226 292,274 C285,291 273,302 258,306" fill="none" stroke="#bbd5eb" stroke-opacity="0.28" stroke-width="1.45" stroke-linecap="round"/>
            <path d="M168,70 C188,58 232,58 252,70" fill="none" stroke="#bbd5eb" stroke-opacity="0.24" stroke-width="1.2" stroke-linecap="round"/>
          </g>

          <!-- LAYER 2: PROPORTIONED TORSO, TRAPEZIUS, CLAVICLES & CARDIGAN/TEE -->
          <g id="${uid}_torsoGroup">
            <!-- Natural Sloped Trapezius & Upper Chest Skin (fits strictly inside neckline & shoulders) -->
            <path d="M192,248 C186,267 175,274 166,280 L169,332 L251,332 L254,280 C245,274 234,267 228,248 Z" fill="url(#${uid}_skin)"/>
            <!-- Sunset Apricot Neck-to-Clavicle Cel Shadow Triangle -->
            <path d="M190,248 C187,267 178,277 170,283 Q210,312 250,283 C242,277 233,267 230,248 Q210,257 190,248 Z" fill="#f3a683" opacity="0.60"/>
            <!-- Delicate Collarbone V-Strokes -->
            <path d="M177,286 Q197,295 206,291 M243,286 Q223,295 214,291" fill="none" stroke="#cc7d5c" stroke-width="1.15" stroke-linecap="round" opacity="0.78"/>
            <path d="M196,296 Q210,304 224,296" fill="none" stroke="#ea9c7d" stroke-width="0.9" opacity="0.45"/>

            <!-- OUTFIT 1: Sky-Blue Ribbed Tee + Pale Glacier Cardigan (Reference Faithful) -->
            <g id="${uid}_outfitCardigan">
              <!-- Fitted Sky-Blue Scoop Tee -->
              <path d="M166,276 C178,308 194,319 210,319 C226,319 242,308 254,276 L278,285 L268,460 L152,460 L142,285 Z"
                    fill="url(#${uid}_teeBlue)" stroke="#2e7e98" stroke-width="1.1" stroke-linejoin="round"/>
              <!-- Crisp Ribbed Neckline Trim & Vertical Cotton Creases -->
              <path d="M167,277 C179,310 194,321 210,321 C226,321 241,310 253,277"
                    fill="none" stroke="#3496b3" stroke-width="4.2" stroke-linecap="round" opacity="0.72"/>
              <path d="M170,278 C181,307 195,317 210,317 C225,317 239,307 250,278"
                    fill="none" stroke="#9ee8fb" stroke-width="1.2" opacity="0.75"/>
              <path d="M196,318 L194,323 M203,320 L202,324 M210,320 L210,325 M217,320 L218,324 M224,318 L226,323"
                    stroke="#2d7a94" stroke-width="0.95" opacity="0.65"/>
              <path d="M214,328 Q206,385 210,456 M228,342 Q223,398 225,456 M191,346 Q186,404 189,456"
                    fill="none" stroke="#2c84a2" stroke-opacity="0.42" stroke-width="1.8" stroke-linecap="round"/>

              <!-- Left & Right Draped Open Glacier-Ice Cardigan (Natural 20° Shoulder Slope) -->
              <path d="M170,273 C140,280 112,296 98,344 L80,460 L166,460 C170,394 176,334 181,274 Z"
                    fill="url(#${uid}_cardigan)" stroke="#7eb3d8" stroke-width="1.2" stroke-linejoin="round"/>
              <path d="M250,273 C280,280 308,296 322,344 L340,460 L254,460 C250,394 244,334 239,274 Z"
                    fill="url(#${uid}_cardigan)" stroke="#7eb3d8" stroke-width="1.2" stroke-linejoin="round"/>
              <!-- Crisp Cel-Shadow Lapel & Arm Sleeve Creases -->
              <path d="M178,277 C173,338 167,398 163,460 M242,277 C247,338 253,398 257,460"
                    fill="none" stroke="#9fcceb" stroke-width="2.0" opacity="0.78"/>
              <path d="M120,334 C112,374 107,418 103,460 M300,334 C308,374 313,418 317,460"
                    fill="none" stroke="#9ecae9" stroke-width="1.8" stroke-linecap="round" opacity="0.72"/>
              <path d="M134,358 Q144,398 138,448 M286,358 Q276,398 282,448"
                    fill="none" stroke="#85b7dc" stroke-width="1.4" stroke-linecap="round" opacity="0.54"/>
            </g>

            <!-- OUTFIT 2: Cozy Modern Studio Hoodie -->
            <g id="${uid}_outfitHoodie" style="display:none;">
              <path d="M168,272 C136,278 110,296 96,344 L80,460 L340,460 L324,344 C310,296 284,278 252,272 C234,290 222,304 210,310 C198,304 186,290 168,272 Z"
                    fill="url(#${uid}_hoodie)" stroke="#1e1b4b" stroke-width="1.15" stroke-linejoin="round"/>
              <path d="M172,278 Q210,322 248,278 Q230,308 210,310 Q190,308 172,278 Z" fill="#c084fc" fill-opacity="0.32" stroke="#31103f" stroke-width="0.9"/>
              <path d="M210,310 L210,458" stroke="#e9d5ff" stroke-opacity="0.42" stroke-width="1.4"/>
              <path d="M196,304 L191,366 M224,304 L229,366" stroke="#f8fafc" stroke-width="2.0" stroke-linecap="round"/>
            </g>

            <!-- OUTFIT 3: Tailored Academy Blazer -->
            <g id="${uid}_outfitUniform" style="display:none;">
              <path d="M170,272 C136,278 110,296 96,344 L80,460 L340,460 L324,344 C310,296 284,278 250,272 L230,274 L210,352 L190,274 Z"
                    fill="url(#${uid}_uniform)" stroke="#0f172a" stroke-width="1.15" stroke-linejoin="round"/>
              <path d="M180,274 L210,360 L240,274 Z" fill="#ffffff" stroke="#cbd5e1" stroke-width="1.0"/>
              <path d="M210,298 L201,360 L210,388 L219,360 Z" fill="#be123c" stroke="#4c0519" stroke-width="0.8"/>
            </g>

            <circle id="${uid}_chestGem" cx="210" cy="332" r="0" fill="#ffffff" opacity="0"/>

            <!-- ARTICULATED ANIMATED GESTURE HANDS & ARMS -->
            <g id="${uid}_armsDefault" opacity="1"></g>

            <!-- Attentive Listen Lean -->
            <g id="${uid}_armsListen" opacity="0">
              <path d="M314,412 Q302,368 288,336" fill="none" stroke="#85b7dc" stroke-width="1.8" stroke-linecap="round"/>
            </g>

            <!-- Thoughtful Hand Near Chin -->
            <g id="${uid}_armsThink" opacity="0">
              <path d="M276,460 C280,404 268,360 250,322 C240,300 228,266 222,250 L208,256 C216,276 228,310 238,340 C248,376 254,418 252,460 Z"
                    fill="url(#${uid}_cardigan)" stroke="#7eb3d8" stroke-width="1.15"/>
              <path d="M222,250 L209,225 C205,221 200,224 202,232 L211,256 Z" fill="url(#${uid}_handSkin)" stroke="#c77d5c" stroke-width="1.0"/>
              <path d="M209,225 L202,217 M213,228 L206,220" stroke="#c77d5c" stroke-width="0.95" stroke-linecap="round"/>
            </g>

            <!-- Playful Crossed / Sulking Fold -->
            <g id="${uid}_armsCrossed" opacity="0">
              <path d="M98,424 C146,392 274,392 322,424 L318,452 C270,428 150,428 102,452 Z"
                    fill="url(#${uid}_cardigan)" stroke="#7eb3d8" stroke-width="1.15"/>
              <path d="M148,408 Q210,418 272,408" fill="none" stroke="#85b7dc" stroke-width="1.6" stroke-linecap="round"/>
            </g>

            <!-- Shy Flirt Clasped Hands Raised Before Collarbone (frame_10 Reference Match!) -->
            <g id="${uid}_armsShy" opacity="0">
              <!-- Left raised sleeve & dainty curved hand -->
              <path d="M114,460 C118,402 134,358 166,324 L185,333 C166,368 158,410 155,460 Z"
                    fill="url(#${uid}_cardigan)" stroke="#7eb3d8" stroke-width="1.15" stroke-linejoin="round"/>
              <path d="M167,325 C169,310 179,294 191,286 C198,281 204,285 203,293 C201,301 196,312 190,322 L185,332 Z"
                    fill="url(#${uid}_handSkin)" stroke="#c77d5c" stroke-width="1.0" stroke-linejoin="round"/>
              <path d="M176,304 C180,294 186,288 193,287 M180,311 C185,300 191,293 197,292 M185,317 C190,306 195,299 201,297"
                    fill="none" stroke="#c77d5c" stroke-width="0.85" stroke-linecap="round"/>
              <!-- Right raised sleeve & dainty curved hand -->
              <path d="M306,460 C302,402 286,358 254,324 L235,333 C254,368 262,410 265,460 Z"
                    fill="url(#${uid}_cardigan)" stroke="#7eb3d8" stroke-width="1.15" stroke-linejoin="round"/>
              <path d="M253,325 C251,310 241,294 229,286 C222,281 216,285 217,293 C219,301 224,312 230,322 L235,332 Z"
                    fill="url(#${uid}_handSkin)" stroke="#c77d5c" stroke-width="1.0" stroke-linejoin="round"/>
              <path d="M244,304 C240,294 234,288 227,287 M240,311 C235,300 229,293 223,292 M235,317 C230,306 225,299 219,297"
                    fill="none" stroke="#c77d5c" stroke-width="0.85" stroke-linecap="round"/>
            </g>
          </g>

          <!-- SLENDER PROPORTIONED ANIME NECK + WARM CHIN CEL-SHADOW (Seamless Neck-Chest Blend!) -->
          <path d="M192,212 L228,212 L230,265 C219,272 201,272 190,265 Z" fill="url(#${uid}_neckSkin)"/>
          <path d="M192,216 L190,256 M228,216 L230,256" fill="none" stroke="#c97d5d" stroke-width="0.95" stroke-linecap="round"/>
          <path d="M192,214 Q210,240 228,214 L228,242 Q210,254 192,242 Z" fill="#ee9b73" opacity="0.68"/>

          <!-- LAYER 3: HEAD, EARS, LUSH EYES, SOFT BLUSH, MOUTH & PARTED BOB -->
          <g id="${uid}_headGroup">
            <!-- Delicate Small Ears Framing Side Hair -->
            <path d="M150,166 C142,165 141,187 151,191" fill="url(#${uid}_skin)" stroke="#c77d5e" stroke-width="1.1"/>
            <path d="M147,173 C145,178 146,184 150,187" fill="none" stroke="#d4896c" stroke-width="0.9" stroke-linecap="round"/>
            <path d="M270,166 C278,165 279,187 269,191" fill="url(#${uid}_skin)" stroke="#c77d5e" stroke-width="1.1"/>
            <path d="M273,173 C275,178 274,184 270,187" fill="none" stroke="#d4896c" stroke-width="0.9" stroke-linecap="round"/>

            <!-- Soft Rounded-Cheek Tapering to Delicate V-Chin -->
            <path d="M150,148 C149,104 173,82 210,82 C247,82 271,104 270,148 C270,185 251,211 221,225 C214,228 206,228 199,225 C169,211 150,185 150,148 Z"
                  fill="url(#${uid}_skin)" stroke="#c57b5d" stroke-width="1.1"/>

            <!-- Wide Feathered Gaussian Coral-Peach Cheek & Nose-Bridge Blush -->
            <g id="${uid}_blushGroup" opacity="0.48">
              <ellipse cx="169" cy="182" rx="18" ry="8.5" fill="#fd9e8d" filter="url(#${uid}_blushBlur)"/>
              <ellipse cx="251" cy="182" rx="18" ry="8.5" fill="#fd9e8d" filter="url(#${uid}_blushBlur)"/>
              <ellipse cx="210" cy="179" rx="10" ry="5.0" fill="#fd9e8d" opacity="0.65" filter="url(#${uid}_blushBlur)"/>
            </g>

            <!-- LUSH ANIME EYES: Upper Crease + Cyan Cornea Glow + Dual Catchlights -->
            <g id="${uid}_eyesNormal">
              <!-- Delicate Double Eyelid Fold -->
              <path d="M162,144 Q178,137 195,145" fill="none" stroke="#c88367" stroke-width="0.95" stroke-linecap="round" opacity="0.55"/>
              <path d="M225,145 Q242,137 258,144" fill="none" stroke="#c88367" stroke-width="0.95" stroke-linecap="round" opacity="0.55"/>

              <!-- Left Eye -->
              <g clip-path="url(#${uid}_eyeClipL)">
                <rect x="157" y="141" width="42" height="40" fill="url(#${uid}_scleraGrad)"/>
                <g id="${uid}_eyeBallL">
                  <ellipse cx="178.5" cy="162" rx="10.4" ry="12.2" fill="url(#${uid}_irisGrad)"/>
                  <ellipse id="${uid}_pupilL" cx="178.5" cy="162" rx="4.5" ry="5.2" fill="#0d0c0f"/>
                  <!-- Vivid Sky-Aqua Lower Cornea Reflection Crescent -->
                  <path d="M170,166.5 Q178.5,175.5 187,166.5 Q178.5,172 170,166.5 Z" fill="#6fd2fb" opacity="0.88"/>
                  <!-- Crisp Top Specular & Secondary Pinpoint -->
                  <ellipse cx="173.4" cy="156.2" rx="3.5" ry="2.9" transform="rotate(-14 173.4 156.2)" fill="#ffffff" opacity="0.98"/>
                  <circle cx="183.4" cy="167.8" r="1.5" fill="#ffffff" opacity="0.94"/>
                </g>
                <rect id="${uid}_lidCoverL" x="156" y="128" width="44" height="10" fill="#ffe6d2"/>
              </g>
              <path id="${uid}_lashL" d="M159,157 Q178,139 197,157" fill="none" stroke="#111217" stroke-width="3.25" stroke-linecap="round"/>
              <path d="M155,153 L160,157 M156,158 L161,160" stroke="#111217" stroke-width="1.5" stroke-linecap="round"/>
              <circle id="${uid}_tearL" cx="167" cy="176" r="2.2" fill="#e0f2fe" opacity="0"/>

              <!-- Right Eye -->
              <g clip-path="url(#${uid}_eyeClipR)">
                <rect x="221" y="141" width="42" height="40" fill="url(#${uid}_scleraGrad)"/>
                <g id="${uid}_eyeBallR">
                  <ellipse cx="241.5" cy="162" rx="10.4" ry="12.2" fill="url(#${uid}_irisGrad)"/>
                  <ellipse id="${uid}_pupilR" cx="241.5" cy="162" rx="4.5" ry="5.2" fill="#0d0c0f"/>
                  <path d="M233,166.5 Q241.5,175.5 250,166.5 Q241.5,172 233,166.5 Z" fill="#6fd2fb" opacity="0.88"/>
                  <ellipse cx="236.4" cy="156.2" rx="3.5" ry="2.9" transform="rotate(-14 236.4 156.2)" fill="#ffffff" opacity="0.98"/>
                  <circle cx="246.4" cy="167.8" r="1.5" fill="#ffffff" opacity="0.94"/>
                </g>
                <rect id="${uid}_lidCoverR" x="220" y="128" width="44" height="10" fill="#ffe6d2"/>
              </g>
              <path id="${uid}_lashR" d="M223,157 Q242,139 261,157" fill="none" stroke="#111217" stroke-width="3.25" stroke-linecap="round"/>
              <path d="M265,153 L260,157 M264,158 L259,160" stroke="#111217" stroke-width="1.5" stroke-linecap="round"/>
              <circle id="${uid}_tearR" cx="253" cy="176" r="2.2" fill="#e0f2fe" opacity="0"/>
            </g>

            <!-- Soft Happy Curved Laugh Eyes (frame_01 / frame_05) -->
            <g id="${uid}_eyesHappy" opacity="0">
              <path d="M164,163 Q179,149 195,163" fill="none" stroke="#111217" stroke-width="3.2" stroke-linecap="round"/>
              <path d="M160,160 L165,162 M161,165 L166,165" stroke="#111217" stroke-width="1.5" stroke-linecap="round"/>
              <path d="M225,163 Q241,149 256,163" fill="none" stroke="#111217" stroke-width="3.2" stroke-linecap="round"/>
              <path d="M260,160 L255,162 M259,165 L254,165" stroke="#111217" stroke-width="1.5" stroke-linecap="round"/>
            </g>

            <!-- Fine Tapered Eyebrows -->
            <path id="${uid}_browL" d="M166,136 Q180,131 193,136" fill="none" stroke="#181920" stroke-width="1.75" stroke-linecap="round"/>
            <path id="${uid}_browR" d="M227,136 Q240,131 254,136" fill="none" stroke="#181920" stroke-width="1.75" stroke-linecap="round"/>

            <!-- Delicate Minimal Anime Nose Shadow Stroke -->
            <path d="M209.6,184 L210.4,187" fill="none" stroke="#b97258" stroke-width="1.3" stroke-linecap="round" opacity="0.72"/>

            <!-- Expressive Mouth w/ Pearly Teeth & Sunset Coral Tongue (frame_05) -->
            <path id="${uid}_mouthOuter" d="M206,204 Q210,205.5 214,204" fill="#260d04" fill-opacity="0.06" stroke="#8b423a" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round"/>
            <path id="${uid}_mouthTeeth" d="M201,203.5 Q210,202.8 219,203.5 L217,206.4 Q210,207 203,206.4 Z" fill="#ebf9ff" opacity="0"/>
            <path id="${uid}_mouthTongue" d="M202,207 Q210,204.2 218,207 Q210,214.8 202,207 Z" fill="#ff9e53" opacity="0"/>
            <path id="${uid}_mouthLipGleam" d="M205,213 Q210,214.6 215,213" fill="none" stroke="#ffffff" stroke-opacity="0.75" stroke-width="1.15" stroke-linecap="round" opacity="0"/>

            <!-- NATURAL PARTED BOB SIDE HAIR LOCKS WITH SOFT LAYERED TIPS -->
            <g id="${uid}_hairSides">
              <path d="M152,106 C132,160 128,228 144,282 C151,297 162,303 169,303 C161,288 155,258 154,214 C153,178 155,140 162,116 Z"
                    fill="url(#${uid}_hairDark)" stroke="#090a0e" stroke-width="1.1" stroke-linejoin="round"/>
              <path d="M146,272 C151,289 161,300 173,305 C163,296 157,283 153,268 Z" fill="#16171d"/>
              <path d="M268,106 C288,160 292,228 276,282 C269,297 258,303 251,303 C259,288 265,258 266,214 C267,178 265,140 258,116 Z"
                    fill="url(#${uid}_hairDark)" stroke="#090a0e" stroke-width="1.1" stroke-linejoin="round"/>
              <path d="M274,272 C269,289 259,300 247,305 C257,296 263,283 267,268 Z" fill="#16171d"/>
            </g>

            <!-- Soft Rounded Center-Parted Crown Hairline (Proportionate Natural Forehead!) -->
            <path d="M145,143 C143,84 172,62 210,62 C248,62 277,84 275,143 C268,118 250,101 221,98 C215,97 212,99 210,102 C208,99 205,97 199,98 C170,101 152,118 145,143 Z"
                  fill="url(#${uid}_hairDark)" stroke="#090a0e" stroke-width="1.1" stroke-linejoin="round"/>

            <!-- Delicate Tapered Wispy Curtain Hair Strands Over Forehead (frame_00 / frame_04 Match) -->
            <path d="M196,97 C193,111 190,121 187,130 C191,119 195,109 199,97 Z" fill="#181920" opacity="0.90"/>
            <path d="M223,97 C226,111 229,121 232,130 C228,119 224,109 220,97 Z" fill="#181920" opacity="0.88"/>
            <path d="M208,99 C207,108 205,115 203,121 C206,114 208,107 210,99 Z" fill="#181920" opacity="0.72"/>

            <!-- Clean Sweeping Film-Anime Crown Hair Sheen (Warm Left Caramel + Cool Right Silver!) -->
            <path d="M150,108 C154,91 163,78 176,71 C170,83 163,96 157,112 Z" fill="url(#${uid}_hairAmberHi)" opacity="0.82"/>
            <path d="M178,74 C182,71 187,69 193,70 C188,73 183,77 179,82 Z" fill="url(#${uid}_hairAmberHi)" opacity="0.65"/>
            <path d="M242,74 C252,81 260,91 265,104 C258,95 250,86 239,79 Z" fill="#e6eef8" opacity="0.40"/>
            <path d="M229,72 C235,74 241,78 245,83" fill="none" stroke="#e6eef8" stroke-opacity="0.45" stroke-width="1.5" stroke-linecap="round"/>
            <!-- Subtle Side Cool Specular Strands -->
            <path d="M146,166 C143,198 144,230 148,256" fill="none" stroke="#bbd5eb" stroke-opacity="0.28" stroke-width="1.2" stroke-linecap="round"/>
            <path d="M274,166 C277,198 276,230 272,256" fill="none" stroke="#bbd5eb" stroke-opacity="0.24" stroke-width="1.2" stroke-linecap="round"/>

            <!-- Hidden Clean Anchor Compatibility -->
            <g id="${uid}_ahoge" style="transform-origin: 210px 64px; opacity: 0;">
              <path d="M210,64 C208,56 215,52 218,56 C214,57 212,60 211,64 Z" fill="url(#${uid}_hairDark)"/>
            </g>
            <g id="${uid}_badgeGroup" opacity="0">
              <circle cx="288" cy="100" r="11" fill="#0f172a" stroke="var(--av-glow, #38bdf8)" stroke-width="1.2"/>
              <text id="${uid}_badgeText" x="288" y="104" text-anchor="middle" font-size="11" font-weight="800" fill="#ffffff" font-family="Plus Jakarta Sans, sans-serif">♪</text>
            </g>
          </g>

          <!-- LAYER 4: SEAMLESS FOREGROUND RAISED ARM & HAND GESTURE (frame_04 Hair Brush Pose!) -->
          <g id="${uid}_armsTeaseHair" opacity="0">
            <!-- Continuous Pale Ice-Blue Cardigan Forearm Anchored Directly From Left Shoulder -->
            <path d="M78,460 C82,368 90,292 108,196 L136,204 C124,284 124,372 132,460 Z"
                  fill="url(#${uid}_cardigan)" stroke="#7eb3d8" stroke-width="1.2" stroke-linejoin="round"/>
            <path d="M108,198 Q122,203 135,204" fill="none" stroke="#85b7dc" stroke-width="1.6" stroke-linecap="round"/>
            <!-- Slender Curved Anime Hand & Delicate Fingers Brushing Upper Temple Hair (Leaves Eye Clear!) -->
            <path d="M110,197 C110,174 114,146 125,122 C130,113 137,116 135,127 L130,145 L141,115 C146,108 152,111 148,122 L140,145 L153,120 C158,114 163,118 159,129 L148,153 L159,136 C163,131 166,136 161,145 L147,178 C142,191 138,200 134,203 Z"
                  fill="url(#${uid}_handSkin)" stroke="#c77d5c" stroke-width="1.05" stroke-linejoin="round"/>
            <path d="M130,146 L136,150 M140,146 L146,150 M148,153 L153,157" fill="none" stroke="#c77d5c" stroke-width="0.9" stroke-linecap="round" opacity="0.78"/>
          </g>
        </g>
      </svg>
    `;

    stageEl.innerHTML = '';
    stageEl.appendChild(wrap);

    const $ = (suffix) => wrap.querySelector(`#${uid}_${suffix}`);
    const rootEl = $('root');
    const headEl = $('headGroup');
    const torsoEl = $('torsoGroup');
    const hairBackEl = $('hairBack');
    const hairSidesEl = $('hairSides');
    const ahogeEl = $('ahoge');
    const backdropEl = $('backdropAura');
    const sparklesEl = $('sparkles');
    const chestGem = $('chestGem');

    const blushEl = $('blushGroup');
    const eyesNormal = $('eyesNormal');
    const eyesHappy = $('eyesHappy');
    const eyeBallL = $('eyeBallL');
    const eyeBallR = $('eyeBallR');
    const pupilL = $('pupilL');
    const pupilR = $('pupilR');
    const lidL = $('lidCoverL');
    const lidR = $('lidCoverR');
    const lashL = $('lashL');
    const lashR = $('lashR');
    const tearL = $('tearL');
    const tearR = $('tearR');
    const browL = $('browL');
    const browR = $('browR');
    const mouthOuter = $('mouthOuter');
    const mouthTeeth = $('mouthTeeth');
    const mouthTongue = $('mouthTongue');
    const mouthLipGleam = $('mouthLipGleam');
    const badgeG = $('badgeGroup');
    const badgeTxt = $('badgeText');

    const armGroups = {
      default: $('armsDefault'),
      listen: $('armsListen'),
      think: $('armsThink'),
      crossed: $('armsCrossed'),
      shy: $('armsShy'),
      tease_hair: $('armsTeaseHair'),
    };
    const outfitGroups = {
      cardigan: $('outfitCardigan'),
      hoodie: $('outfitHoodie'),
      uniform: $('outfitUniform'),
    };

    function applyOutfit(outfitName) {
      const o = SUPPORTED_OUTFITS.includes(outfitName) ? outfitName : 'cardigan';
      Object.entries(outfitGroups).forEach(([name, el]) => {
        if (el) el.style.display = name === o ? 'inline' : 'none';
      });
    }

    const cur = {
      headX: 0, headY: 0, headTilt: 0,
      bodyBob: 0, breathScale: 1,
      hairSway: 0, ahogeAngle: 0,
      gazeX: 0, gazeY: 0,
      eyeOpenL: 1, eyeOpenR: 1, pupilScale: 1, happyEyes: 0,
      browY_L: 0, browY_R: 0, browTilt_L: 0, browTilt_R: 0,
      blush: 0.44, tear: 0,
      mouthOpen: 0, mouthWidth: 1.0, mouthSmile: 0.35, mouthPout: 0,
      poseDefault: 1, poseListen: 0, poseThink: 0, poseCrossed: 0, poseShy: 0, poseTeaseHair: 0,
      badgeOpacity: 0,
    };

    let nextBlinkTs = performance.now() + 2400;
    let blinkProgress = 0;
    let isBlinking = false;
    let blinkStartTs = 0;
    let lastRenderTs = 0;
    let rafId = 0;
    let active = true;
    let activeBadge = '';

    function applyPalette(st, expr) {
      const pal = STATE_PALETTES[st] || STATE_PALETTES.IDLE;
      let glow = pal.glow;
      let sec = pal.sec;
      const exKey = String(expr || '').toLowerCase();
      if (EXPRESSION_PALETTES[exKey] && st !== 'SLEEPING' && st !== 'ERROR') {
        glow = EXPRESSION_PALETTES[exKey].glow;
        sec = EXPRESSION_PALETTES[exKey].sec;
      }
      wrap.style.setProperty('--av-glow', glow);
      wrap.style.setProperty('--av-sec', sec);
      wrap.classList.toggle('av-cutout-mode', Boolean(ctrl.transparentCutout));
      if (backdropEl) {
        backdropEl.style.display = ctrl.transparentCutout ? 'none' : 'inline';
      }
    }

    function computeTargets(st, expr, now, lip, gesture) {
      const t = now * 0.001;
      const intensity = Math.max(0.25, Math.min(1.5, Number(ctrl.expressionIntensity || 1.0)));
      const ex = String(expr || 'warm_smile').toLowerCase();
      const ges = String(gesture || 'idle').toLowerCase();

      let eff = st;
      if (st === 'IDLE' || st === 'SPEAKING') {
        if (ex === 'jealous' || ex === 'mild_jealousy' || ex === 'cute_sulk') eff = 'JEALOUS';
        else if (ex === 'angry' || ex === 'mock_anger') eff = 'ANGRY';
        else if (ex === 'blushing') eff = 'BLUSHING';
        else if (ex === 'shy' || ges === 'shy_flirt') eff = 'SHY';
        else if (ex === 'excited') eff = 'EXCITED';
        else if (ex === 'happy' || ex === 'happy_laugh' || ges === 'happy_laugh') eff = 'HAPPY';
        else if (ex === 'concerned' || ges === 'concerned') eff = 'CONCERNED';
        else if (ex === 'sad' || ex === 'empathetic' || ex === 'supportive') eff = 'SAD';
        else if (ex === 'confused') eff = 'CONFUSED';
        else if (ex === 'curious') eff = 'CURIOUS';
        else if (ex === 'surprised') eff = 'SURPRISED';
        else if (ex === 'thinking' || ges === 'thinking') eff = 'THINKING';
        else if (ex === 'listening' || ges === 'listen_lean') eff = 'LISTENING';
        else if (ex === 'sleeping') eff = 'SLEEPING';
      }

      const idleMicroX = (Math.abs(ctrl.lookX) < 0.05) ? (Math.sin(t * 0.65) * 1.15 + Math.sin(t * 2.15) * 0.35) : 0;
      const idleMicroY = (Math.abs(ctrl.lookY) < 0.05) ? (Math.cos(t * 0.85) * 0.55) : 0;

      const tgt = {
        headX: 0, headY: 0, headTilt: Math.sin(t * 0.8) * 1.15,
        bodyBob: Math.sin(t * 2.0) * 2.4,
        breathScale: 1 + Math.sin(t * 2.0 - 0.5) * 0.012,
        hairSway: Math.sin(t * 1.45) * 2.2,
        ahogeAngle: Math.sin(t * 2.6) * 4.0,
        gazeX: ctrl.lookX * 3.8 + idleMicroX,
        gazeY: ctrl.lookY * 2.4 + idleMicroY,
        eyeOpenL: 1.0, eyeOpenR: 1.0, pupilScale: 1.0, happyEyes: 0,
        browY_L: 0, browY_R: 0, browTilt_L: 0, browTilt_R: 0,
        blush: 0.48, tear: 0,
        mouthOpen: 0, mouthWidth: 1.0, mouthSmile: 0.38, mouthPout: 0,
        pose: 'default',
        badge: '',
      };

      if (ctrl._reactionUntil > now) {
        tgt.eyeOpenR = 0.08;
        tgt.headTilt = -6.0;
        tgt.mouthSmile = 0.85;
        tgt.blush = 0.72;
      }

      if (eff === 'LISTENING') {
        tgt.headTilt = -3.8 * intensity;
        tgt.headY = -2.0;
        tgt.pupilScale = 1.14;
        tgt.browY_L = -3.8; tgt.browY_R = -3.8;
        tgt.mouthSmile = 0.25;
        tgt.pose = 'listen';
        tgt.badge = '●';
      } else if (eff === 'THINKING') {
        tgt.headTilt = 5.5 * intensity;
        tgt.headX = 2.0;
        tgt.gazeX = Math.sin(t * 1.6) * 3.5 + 1.5;
        tgt.gazeY = -3.6;
        tgt.eyeOpenL = 0.88; tgt.eyeOpenR = 0.94;
        tgt.browY_L = -2.5; tgt.browY_R = 1.5;
        tgt.mouthSmile = -0.05;
        tgt.pose = 'think';
        tgt.badge = '…';
      } else if (eff === 'CURIOUS') {
        tgt.headTilt = -6.5 * intensity;
        tgt.headY = -1.6;
        tgt.pupilScale = 1.18;
        tgt.eyeOpenL = 1.06; tgt.eyeOpenR = 0.96;
        tgt.browY_L = -5.8; tgt.browY_R = -1.4;
        tgt.mouthSmile = 0.32;
        tgt.mouthWidth = 0.88;
        tgt.pose = 'listen';
      } else if (eff === 'CONFUSED') {
        tgt.headTilt = 7.5 * intensity;
        tgt.gazeX = -3.2; tgt.gazeY = -2.0;
        tgt.eyeOpenL = 0.96; tgt.eyeOpenR = 0.76;
        tgt.browY_L = -4.2; tgt.browY_R = 2.2;
        tgt.browTilt_L = -6; tgt.browTilt_R = -8;
        tgt.mouthSmile = -0.14;
        tgt.mouthPout = 0.42;
        tgt.pose = 'think';
      } else if (eff === 'EXCITED') {
        tgt.bodyBob = Math.sin(t * 5.2) * 4.5;
        tgt.headTilt = Math.sin(t * 2.8) * 3.8 * intensity;
        tgt.happyEyes = st === 'SPEAKING' ? 0 : 1;
        tgt.pupilScale = 1.16;
        tgt.browY_L = -6.2; tgt.browY_R = -6.2;
        tgt.blush = 0.68;
        tgt.mouthSmile = 1.0;
        tgt.mouthOpen = st === 'SPEAKING' ? 0 : 6.0;
        tgt.pose = 'default';
      } else if (eff === 'HAPPY') {
        tgt.bodyBob = Math.sin(t * 4.2) * 3.8;
        tgt.headTilt = Math.sin(t * 2.2) * 3.2 * intensity;
        tgt.browY_L = -5.0; tgt.browY_R = -5.0;
        tgt.blush = 0.62;
        tgt.mouthSmile = 0.95;
        if (ex === 'happy_laugh' || ges === 'happy_laugh') {
          tgt.happyEyes = (st === 'SPEAKING' && lip.active) ? 0 : 1;
          if (!lip.active) tgt.mouthOpen = 6.2;
        }
        tgt.pose = 'default';
      } else if (eff === 'CONCERNED') {
        tgt.bodyBob = Math.sin(t * 1.5) * 1.5 + 2.0;
        tgt.headY = 2.8;
        tgt.headTilt = -4.5 * intensity;
        tgt.gazeY = 1.6;
        tgt.eyeOpenL = 0.92; tgt.eyeOpenR = 0.92;
        tgt.browY_L = 1.2; tgt.browY_R = 1.2;
        tgt.browTilt_L = -9.5; tgt.browTilt_R = 9.5;
        tgt.tear = 0.35;
        tgt.blush = 0.42;
        tgt.mouthSmile = -0.25;
        tgt.pose = 'default';
      } else if (eff === 'SAD') {
        tgt.bodyBob = Math.sin(t * 1.4) * 1.5 + 3.0;
        tgt.headY = 4.2;
        tgt.headTilt = -3.4 * intensity;
        tgt.gazeY = 2.8;
        tgt.eyeOpenL = 0.85; tgt.eyeOpenR = 0.85;
        tgt.browY_L = 2.2; tgt.browY_R = 2.2;
        tgt.browTilt_L = -8.5; tgt.browTilt_R = 8.5;
        tgt.tear = 0.72;
        tgt.blush = 0.36;
        tgt.mouthSmile = -0.45;
        tgt.pose = 'default';
      } else if (eff === 'ANGRY') {
        tgt.headTilt = -3.0 * intensity;
        tgt.browY_L = 3.2; tgt.browY_R = 3.2;
        tgt.browTilt_L = 12 * intensity; tgt.browTilt_R = -12 * intensity;
        tgt.blush = 0.56;
        tgt.mouthSmile = -0.55;
        tgt.mouthPout = 0.55;
        tgt.pose = 'crossed';
      } else if (eff === 'JEALOUS') {
        tgt.headTilt = 4.2 * intensity;
        tgt.gazeX = 4.2; tgt.gazeY = -1.2;
        tgt.eyeOpenL = 0.78; tgt.eyeOpenR = 0.9;
        tgt.browY_L = -3.6; tgt.browY_R = 2.2;
        tgt.browTilt_L = 4; tgt.browTilt_R = -8;
        tgt.blush = 0.68;
        tgt.mouthSmile = -0.2;
        tgt.mouthPout = 0.8;
        tgt.pose = 'crossed';
      } else if (eff === 'SLEEPING') {
        tgt.bodyBob = Math.sin(t * 1.1) * 1.6 + 4.5;
        tgt.breathScale = 1 + Math.sin(t * 1.1) * 0.016;
        tgt.headY = 5.5;
        tgt.headTilt = -4.2;
        tgt.eyeOpenL = 0.0; tgt.eyeOpenR = 0.0;
        tgt.browY_L = 2.5; tgt.browY_R = 2.5;
        tgt.blush = 0.32;
        tgt.mouthSmile = 0.1;
        tgt.pose = 'default';
        tgt.badge = 'Zzz';
      } else if (eff === 'ERROR') {
        tgt.headTilt = 6.2;
        tgt.eyeOpenL = 0.85; tgt.eyeOpenR = 0.65;
        tgt.pupilScale = 0.82;
        tgt.browY_L = -2; tgt.browY_R = 3.5;
        tgt.browTilt_L = -9; tgt.browTilt_R = 9;
        tgt.mouthSmile = -0.5;
        tgt.pose = 'think';
        tgt.badge = '!';
      } else if (eff === 'SURPRISED') {
        tgt.headY = -3.2;
        tgt.eyeOpenL = 1.14; tgt.eyeOpenR = 1.14;
        tgt.pupilScale = 0.78;
        tgt.browY_L = -7.0 * intensity; tgt.browY_R = -7.0 * intensity;
        tgt.mouthOpen = st === 'SPEAKING' ? 0 : 6.6;
        tgt.mouthWidth = 0.62;
        tgt.mouthSmile = 0.0;
        tgt.pose = 'default';
      } else if (eff === 'BLUSHING' || eff === 'SHY') {
        tgt.headTilt = -7.2 * intensity;
        tgt.headY = 3.2;
        tgt.eyeOpenL = 0.0; tgt.eyeOpenR = 0.0;
        tgt.browY_L = -1.5; tgt.browY_R = -1.5;
        tgt.browTilt_L = -5; tgt.browTilt_R = 5;
        tgt.blush = 0.96;
        tgt.mouthSmile = 0.45;
        tgt.pose = 'shy';
      }

      // Explicit Physical Signature Gesture Overrides (frame_04 hair fluff & frame_10 shy clasp!)
      if (st !== 'SLEEPING' && st !== 'ERROR') {
        if (ges === 'tease_hair') {
          tgt.pose = 'tease_hair';
          tgt.headTilt = -4.5 + Math.sin(t * 3.5) * 1.4;
          tgt.gazeY = -1.6;
          tgt.mouthSmile = Math.max(tgt.mouthSmile, 0.72);
          tgt.blush = Math.max(tgt.blush, 0.62);
        } else if (ges === 'shy_flirt') {
          tgt.pose = 'shy';
          tgt.headTilt = -8.0;
          tgt.headY = 3.8;
          tgt.eyeOpenL = 0.0; tgt.eyeOpenR = 0.0;
          tgt.blush = 0.96;
        } else if (ges === 'happy_laugh') {
          tgt.happyEyes = (st === 'SPEAKING' && lip.active) ? 0 : 1;
          tgt.mouthSmile = 1.0;
          if (!lip.active) tgt.mouthOpen = Math.max(tgt.mouthOpen, 6.2);
          tgt.blush = Math.max(tgt.blush, 0.70);
        } else if (ges === 'sulk') {
          tgt.pose = 'crossed';
        } else if (ges === 'nod') {
          tgt.headY = 2.8 + Math.sin(t * 7.5) * 4.8;
          tgt.bodyBob = Math.sin(t * 7.5) * 2.2;
          tgt.mouthSmile = Math.max(tgt.mouthSmile, 0.45);
        } else if (ges === 'shake_head') {
          tgt.headX = Math.sin(t * 8.5) * 5.8;
          tgt.headTilt = Math.sin(t * 8.5) * 4.0;
        } else if (ges === 'wave' || ges === 'waving_goodbye') {
          tgt.headTilt = -4.0 + Math.sin(t * 2.4) * 1.8;
          tgt.bodyBob = 1.5 + Math.sin(t * 4.0) * 2.0;
          tgt.mouthSmile = Math.max(tgt.mouthSmile, 0.72);
          tgt.blush = Math.max(tgt.blush, 0.58);
        }
      }

      // Live audio-driven lip-sync overlay (STRICTLY zero when not SPEAKING / no audio)
      if (st === 'SPEAKING' && lip.active) {
        tgt.mouthOpen = Math.max(0.55, lip.open * 13.5);
        tgt.mouthWidth = 0.64 + lip.width * 0.54;
        tgt.bodyBob += Math.sin(t * 9.0) * (0.8 + lip.open * 1.4);
      }

      // Smooth blinking
      if (eff !== 'SLEEPING' && tgt.happyEyes < 0.5 && tgt.eyeOpenL > 0.2) {
        if (!isBlinking && now >= nextBlinkTs) {
          isBlinking = true;
          blinkStartTs = now;
        }
        if (isBlinking) {
          const dt = now - blinkStartTs;
          const dur = 160;
          if (dt >= dur) {
            isBlinking = false;
            nextBlinkTs = now + 2400 + Math.random() * 2800;
          } else {
            const p = dt / dur;
            blinkProgress = p < 0.5 ? p * 2 : (1 - p) * 2;
            const lidFactor = 1 - blinkProgress;
            tgt.eyeOpenL = Math.min(tgt.eyeOpenL, lidFactor);
            tgt.eyeOpenR = Math.min(tgt.eyeOpenR, lidFactor);
          }
        }
      }

      return tgt;
    }

    function applyTransforms() {
      if (rootEl) rootEl.setAttribute('transform', `translate(0, ${cur.bodyBob.toFixed(2)})`);
      if (torsoEl) torsoEl.setAttribute('transform', `translate(210, 355) scale(1, ${cur.breathScale.toFixed(4)}) translate(-210, -355)`);
      if (hairBackEl) hairBackEl.setAttribute('transform', `translate(${(cur.hairSway * 0.55).toFixed(2)}, 0) rotate(${(cur.hairSway * 0.4).toFixed(2)}, 210, 120)`);
      if (hairSidesEl) hairSidesEl.setAttribute('transform', `rotate(${(cur.hairSway * 0.25).toFixed(2)}, 210, 100)`);
      if (headEl) headEl.setAttribute('transform', `translate(${cur.headX.toFixed(2)}, ${cur.headY.toFixed(2)}) rotate(${cur.headTilt.toFixed(2)}, 210, 224)`);
      if (blushEl) blushEl.setAttribute('opacity', Math.max(0.32, cur.blush).toFixed(2));
      if (tearL) tearL.setAttribute('opacity', cur.tear.toFixed(2));
      if (tearR) tearR.setAttribute('opacity', cur.tear.toFixed(2));

      const gx = (cur.gazeX * 0.72).toFixed(2);
      const gy = (cur.gazeY * 0.72).toFixed(2);
      if (eyeBallL) eyeBallL.setAttribute('transform', `translate(${gx}, ${gy})`);
      if (eyeBallR) eyeBallR.setAttribute('transform', `translate(${gx}, ${gy})`);
      if (pupilL) {
        pupilL.setAttribute('rx', (4.3 * cur.pupilScale).toFixed(2));
        pupilL.setAttribute('ry', (5.1 * cur.pupilScale).toFixed(2));
      }
      if (pupilR) {
        pupilR.setAttribute('rx', (4.3 * cur.pupilScale).toFixed(2));
        pupilR.setAttribute('ry', (5.1 * cur.pupilScale).toFixed(2));
      }

      const hL = 10 + (1 - Math.max(0, Math.min(1.16, cur.eyeOpenL))) * 41;
      const hR = 10 + (1 - Math.max(0, Math.min(1.16, cur.eyeOpenR))) * 41;
      if (lidL) lidL.setAttribute('height', hL.toFixed(1));
      if (lidR) lidR.setAttribute('height', hR.toFixed(1));
      const lashY_L = 158 + (1 - Math.max(0, Math.min(1.15, cur.eyeOpenL))) * 12;
      const lashY_R = 158 + (1 - Math.max(0, Math.min(1.15, cur.eyeOpenR))) * 12;
      if (lashL) {
        const arch = cur.eyeOpenL < 0.25 ? lashY_L + 3.5 : lashY_L - 19.0 * Math.min(1.1, cur.eyeOpenL);
        lashL.setAttribute('d', `M161,${lashY_L.toFixed(1)} Q179,${arch.toFixed(1)} 196,${(lashY_L - 0.5).toFixed(1)}`);
      }
      if (lashR) {
        const arch = cur.eyeOpenR < 0.25 ? lashY_R + 3.5 : lashY_R - 19.0 * Math.min(1.1, cur.eyeOpenR);
        lashR.setAttribute('d', `M224,${(lashY_R - 0.5).toFixed(1)} Q241,${arch.toFixed(1)} 259,${lashY_R.toFixed(1)}`);
      }
      if (eyesNormal && eyesHappy) {
        eyesNormal.setAttribute('opacity', (1 - cur.happyEyes).toFixed(2));
        eyesHappy.setAttribute('opacity', cur.happyEyes.toFixed(2));
      }

      if (browL) {
        const y0 = 136 + cur.browY_L * 0.65 + cur.browTilt_L * 0.25;
        const y1 = 136 + cur.browY_L * 0.65 - cur.browTilt_L * 0.25;
        const ym = (y0 + y1) / 2 - 4.8;
        browL.setAttribute('d', `M166,${y0.toFixed(1)} Q180,${ym.toFixed(1)} 193,${y1.toFixed(1)}`);
      }
      if (browR) {
        const y0 = 136 + cur.browY_R * 0.65 + cur.browTilt_R * 0.25;
        const y1 = 136 + cur.browY_R * 0.65 - cur.browTilt_R * 0.25;
        const ym = (y0 + y1) / 2 - 4.8;
        browR.setAttribute('d', `M227,${y0.toFixed(1)} Q240,${ym.toFixed(1)} 254,${y1.toFixed(1)}`);
      }

      if (mouthOuter) {
        const open = cur.mouthOpen;
        const baseW = (open > 0.7 || cur.mouthSmile > 0.65) ? 11.2 * cur.mouthWidth : (4.8 + cur.mouthSmile * 4.4) * cur.mouthWidth;
        const xL = (210 - baseW).toFixed(1);
        const xR = (210 + baseW).toFixed(1);
        if (open > 0.7) {
          const yTop = (203.2 - open * 0.22).toFixed(1);
          const yBot = (205.4 + open * 1.18).toFixed(1);
          mouthOuter.setAttribute('d', `M${xL},204.2 Q210,${yTop} ${xR},204.2 Q210,${yBot} ${xL},204.2 Z`);
          mouthOuter.setAttribute('fill-opacity', '0.94');
          if (mouthTeeth) {
            const tBot = (204.2 + Math.min(2.8, open * 0.35)).toFixed(1);
            mouthTeeth.setAttribute('d', `M${(210 - baseW * 0.74).toFixed(1)},204.3 Q210,${yTop} ${(210 + baseW * 0.74).toFixed(1)},204.3 L${(210 + baseW * 0.60).toFixed(1)},${tBot} Q210,${(Number(tBot) + 0.5).toFixed(1)} ${(210 - baseW * 0.60).toFixed(1)},${tBot} Z`);
            mouthTeeth.setAttribute('opacity', open > 1.7 ? '0.96' : '0');
          }
          if (mouthTongue) {
            const tgTop = (206.8 + open * 0.25).toFixed(1);
            const tgBot = (205.2 + open * 1.0).toFixed(1);
            mouthTongue.setAttribute('d', `M${(210 - baseW * 0.54).toFixed(1)},${tgTop} Q210,${(Number(tgTop) - 1.8).toFixed(1)} ${(210 + baseW * 0.54).toFixed(1)},${tgTop} Q210,${tgBot} ${(210 - baseW * 0.54).toFixed(1)},${tgTop} Z`);
            mouthTongue.setAttribute('opacity', open > 2.2 ? '0.95' : '0');
          }
          if (mouthLipGleam) {
            mouthLipGleam.setAttribute('d', `M205,${(Number(yBot) + 1.8).toFixed(1)} Q210,${(Number(yBot) + 3.0).toFixed(1)} 215,${(Number(yBot) + 1.8).toFixed(1)}`);
            mouthLipGleam.setAttribute('opacity', open > 2.5 ? '0.75' : '0');
          }
        } else if (cur.mouthPout > 0.35) {
          const pOff = (cur.mouthPout * 2.4).toFixed(1);
          mouthOuter.setAttribute('d', `M204,205.5 Q207,${203.2 + cur.mouthPout * 1.2} 210,204.5 Q213,${(203.2 + Number(pOff)).toFixed(1)} 216,204.5`);
          mouthOuter.setAttribute('fill-opacity', '0.16');
          if (mouthTeeth) mouthTeeth.setAttribute('opacity', '0');
          if (mouthTongue) mouthTongue.setAttribute('opacity', '0');
          if (mouthLipGleam) mouthLipGleam.setAttribute('opacity', '0');
        } else {
          const midY = (204.0 + cur.mouthSmile * 3.6).toFixed(1);
          mouthOuter.setAttribute('d', `M${xL},204.3 Q210,${midY} ${xR},204.3`);
          mouthOuter.setAttribute('fill-opacity', cur.mouthSmile > 0.55 ? '0.20' : '0.05');
          if (mouthTeeth) mouthTeeth.setAttribute('opacity', '0');
          if (mouthTongue) mouthTongue.setAttribute('opacity', '0');
          if (mouthLipGleam) mouthLipGleam.setAttribute('opacity', '0');
        }
      }

      if (armGroups.default) armGroups.default.setAttribute('opacity', cur.poseDefault.toFixed(2));
      if (armGroups.listen)  armGroups.listen.setAttribute('opacity', cur.poseListen.toFixed(2));
      if (armGroups.think)   armGroups.think.setAttribute('opacity', cur.poseThink.toFixed(2));
      if (armGroups.crossed) armGroups.crossed.setAttribute('opacity', cur.poseCrossed.toFixed(2));
      if (armGroups.shy)     armGroups.shy.setAttribute('opacity', cur.poseShy.toFixed(2));
      if (armGroups.tease_hair) {
        const thOp = cur.poseTeaseHair;
        armGroups.tease_hair.setAttribute('opacity', thOp.toFixed(2));
        if (thOp > 0.02) {
          const dy = Math.sin(performance.now() * 0.006) * 2.4;
          armGroups.tease_hair.setAttribute('transform', `translate(0, ${((1 - thOp) * 22 + dy).toFixed(2)})`);
        }
      }

      if (badgeG && badgeTxt) {
        badgeG.setAttribute('opacity', cur.badgeOpacity.toFixed(2));
        if (activeBadge && badgeTxt.textContent !== activeBadge) badgeTxt.textContent = activeBadge;
      }
      if (sparklesEl) {
        sparklesEl.style.display = ctrl._qualityCfg().particles ? 'inline' : 'none';
      }
    }

    function tick(now) {
      if (!active) return;
      try {
        const qCfg = ctrl._qualityCfg();
        if (now - lastRenderTs >= qCfg.minFrameMs) {
          lastRenderTs = now;
          const st = ctrl.state;
          const expr = (st === 'SLEEPING' || st === 'ERROR') ? 'neutral' : (ctrl.expression || 'warm_smile');
          const lip = ctrl.getAudioLipMetrics();
          const t = computeTargets(st, expr, now, lip, ctrl.gesture);
          const k = qCfg.lerp;
          const fastK = Math.min(0.65, k * 2.6);

          cur.headX = lerp(cur.headX, t.headX, k);
          cur.headY = lerp(cur.headY, t.headY, k);
          cur.headTilt = lerp(cur.headTilt, t.headTilt, k);
          cur.bodyBob = lerp(cur.bodyBob, t.bodyBob, k * 1.2);
          cur.breathScale = lerp(cur.breathScale, t.breathScale, k);
          cur.hairSway = lerp(cur.hairSway, t.hairSway * qCfg.hairLag, k * 0.8);
          cur.ahogeAngle = lerp(cur.ahogeAngle, t.ahogeAngle, k * 1.4);
          cur.gazeX = lerp(cur.gazeX, t.gazeX, k * 1.6);
          cur.gazeY = lerp(cur.gazeY, t.gazeY, k * 1.6);
          cur.eyeOpenL = lerp(cur.eyeOpenL, t.eyeOpenL, fastK);
          cur.eyeOpenR = lerp(cur.eyeOpenR, t.eyeOpenR, fastK);
          cur.pupilScale = lerp(cur.pupilScale, t.pupilScale, k * 1.4);
          cur.happyEyes = lerp(cur.happyEyes, t.happyEyes, fastK * 0.8);
          cur.browY_L = lerp(cur.browY_L, t.browY_L, k * 1.5);
          cur.browY_R = lerp(cur.browY_R, t.browY_R, k * 1.5);
          cur.browTilt_L = lerp(cur.browTilt_L, t.browTilt_L, k * 1.5);
          cur.browTilt_R = lerp(cur.browTilt_R, t.browTilt_R, k * 1.5);
          cur.blush = lerp(cur.blush, t.blush, k);
          cur.tear = lerp(cur.tear, t.tear, k);
          cur.mouthOpen = lerp(cur.mouthOpen, t.mouthOpen, fastK);
          cur.mouthWidth = lerp(cur.mouthWidth, t.mouthWidth, fastK);
          cur.mouthSmile = lerp(cur.mouthSmile, t.mouthSmile, k * 1.4);
          cur.mouthPout = lerp(cur.mouthPout, t.mouthPout, k * 1.4);

          cur.poseDefault = lerp(cur.poseDefault, t.pose === 'default' ? 1 : 0, k * 1.6);
          cur.poseListen = lerp(cur.poseListen, t.pose === 'listen' ? 1 : 0, k * 1.6);
          cur.poseThink = lerp(cur.poseThink, t.pose === 'think' ? 1 : 0, k * 1.6);
          cur.poseCrossed = lerp(cur.poseCrossed, t.pose === 'crossed' ? 1 : 0, k * 1.6);
          cur.poseShy = lerp(cur.poseShy, t.pose === 'shy' ? 1 : 0, k * 1.6);
          cur.poseTeaseHair = lerp(cur.poseTeaseHair, t.pose === 'tease_hair' ? 1 : 0, k * 1.6);

          if (t.badge) activeBadge = t.badge;
          cur.badgeOpacity = lerp(cur.badgeOpacity, t.badge ? 0.94 : 0.0, k * 1.4);

          applyTransforms();
        }
        rafId = requestAnimationFrame(tick);
      } catch (err) {
        console.error('Avatar renderer error:', err);
        ctrl.handleRendererCrash(err);
      }
    }

    applyPalette(ctrl.state, ctrl.expression);
    applyOutfit(ctrl.outfit);
    rafId = requestAnimationFrame(tick);

    return {
      onStateChange(st, expr) {
        applyPalette(st, expr || ctrl.expression);
      },
      onOutfitChange(outfitName) {
        applyOutfit(outfitName);
      },
      destroy() {
        active = false;
        cancelAnimationFrame(rafId);
        wrap.remove();
      },
    };
  }

  registry.register(
    'bhumi-holo-avatar',
    { name: 'BHUMI Anime Companion Rig', description: 'Layered 2D rigged anime female character with 12 smooth states, hair physics & audio lip-sync' },
    createAnimeCompanionRig
  );

  // Built-in Plugin 2: Minimalist 3D Neural Particle Orb
  registry.register(
    'neural-orb',
    { name: '3D Neural Particle Orb', description: 'Classic rotating holographic point-cloud sphere' },
    (stageEl) => {
      stageEl.innerHTML = '<canvas id="bhumiOrb3D" width="260" height="260"></canvas>';
      const canvas = stageEl.querySelector('#bhumiOrb3D');
      if (typeof window.init3DBhumiOrb === 'function' && canvas) {
        window.init3DBhumiOrb();
      }
      return {
        onStateChange() {},
        destroy() { stageEl.innerHTML = ''; },
      };
    }
  );

  // Built-in Plugin 3: User-provided GLB/VRM 3D avatar adapter.
  // No model is bundled or redistributed; the user explicitly selects a licensed file.
  registry.register(
    'external-vrm-bridge',
    { name: 'GLB / VRM External Avatar', description: 'Loads a user-selected properly licensed GLB or VRM model locally' },
    (stageEl, ctrl) => {
      stageEl.innerHTML = `
        <div class="external-avatar-shell">
          <canvas class="external-avatar-canvas"></canvas>
          <label class="external-avatar-picker">
            <input type="file" accept=".glb,.vrm,model/gltf-binary,model/gltf+json" />
            <span>Load licensed .glb or .vrm</span>
          </label>
          <div class="external-avatar-status">No external model loaded</div>
        </div>
      `;

      const shell = stageEl.querySelector('.external-avatar-shell');
      const canvas = stageEl.querySelector('.external-avatar-canvas');
      const input = stageEl.querySelector('input');
      const status = stageEl.querySelector('.external-avatar-status');
      let renderer = null;
      let scene = null;
      let camera = null;
      let vrm = null;
      let rootModel = null;
      let rafId = 0;
      let active = true;
      let objectUrl = '';
      let modelBytes = null;

      async function loadModel(file) {
        if (!file) return;
        const lower = file.name.toLowerCase();
        if (!lower.endsWith('.glb') && !lower.endsWith('.vrm')) {
          status.textContent = 'Unsupported model format';
          return;
        }
        status.textContent = 'Loading 3D model...';
        try {
          const THREE = await import('https://esm.sh/three@0.170.0');
          const GLTFLoaderMod = await import('https://esm.sh/three@0.170.0/examples/jsm/loaders/GLTFLoader.js');
          const VRMMod = lower.endsWith('.vrm')
            ? await import('https://esm.sh/@pixiv/three-vrm@3.3.5')
            : null;

          if (!renderer) {
            scene = new THREE.Scene();
            camera = new THREE.PerspectiveCamera(24, 1, 0.1, 100);
            camera.position.set(0, 1.35, 4.2);
            renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: ctrl.quality !== 'low' });
            renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, ctrl.quality === 'high' ? 2 : 1.5));
            renderer.outputColorSpace = THREE.SRGBColorSpace;
            scene.add(new THREE.HemisphereLight(0xffffff, 0x44516a, 2.1));
            const key = new THREE.DirectionalLight(0xffd7b5, 2.4);
            key.position.set(2, 3, 4);
            scene.add(key);
          }

          if (objectUrl) URL.revokeObjectURL(objectUrl);
          modelBytes = await file.arrayBuffer();
          objectUrl = URL.createObjectURL(new Blob([modelBytes], { type: lower.endsWith('.vrm') ? 'model/vrm' : 'model/gltf-binary' }));
          const loader = new GLTFLoaderMod.GLTFLoader();
          if (VRMMod) loader.register((parser) => new VRMMod.VRMLoaderPlugin(parser));

          const gltf = await loader.parseAsync(modelBytes, '');
          if (rootModel) scene.remove(rootModel);
          vrm = null;

          if (VRMMod && gltf.userData.vrm) {
            vrm = gltf.userData.vrm;
            rootModel = vrm.scene;
          } else {
            rootModel = gltf.scene;
          }

          scene.add(rootModel);
          if (rootModel) {
            const box = new THREE.Box3().setFromObject(rootModel);
            const size = box.getSize(new THREE.Vector3());
            const height = Math.max(size.y, 0.1);
            rootModel.position.y -= box.min.y;
            rootModel.position.x = 0;
            camera.position.set(0, height * 0.58, Math.max(3.2, height * 2.2));
            camera.lookAt(0, height * 0.55, 0);
          }

          status.textContent = `${file.name} loaded locally`;
        } catch (err) {
          status.textContent = `Could not load model: ${String(err.message || err)}`;
        }
      }

      input.addEventListener('change', () => loadModel(input.files && input.files[0]));
      const resize = () => {
        if (!renderer || !camera) return;
        const rect = canvas.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        renderer.setSize(rect.width, rect.height, false);
        camera.aspect = rect.width / rect.height;
        camera.updateProjectionMatrix();
      };
      window.addEventListener('resize', resize);

      function tick(now) {
        if (!active) return;
        resize();
        if (renderer && scene && camera) {
          const lip = ctrl.getAudioLipMetrics();
          if (vrm) {
            try {
              const expressions = vrm.expressionManager;
              if (expressions) {
                const open = ctrl.state === 'SPEAKING' && lip.active ? lip.open : 0;
                expressions.setValue('aa', open);
                expressions.setValue('happy', ['HAPPY', 'SHY'].includes(ctrl.state) ? 0.55 : 0);
                expressions.setValue('sad', ctrl.state === 'SAD' ? 0.55 : 0);
                expressions.setValue('blink', ctrl.state === 'SLEEPING' ? 1 : 0);
              }
              vrm.update(Math.min(0.05, (now - (tick.lastNow || now)) / 1000));
              tick.lastNow = now;
              if (vrm.humanoid) {
                const head = vrm.humanoid.getNormalizedBoneNode('head');
                if (head) {
                  head.rotation.y = ctrl.lookX * 0.16 + Math.sin(now * 0.0007) * 0.025;
                  head.rotation.x = ctrl.lookY * 0.08;
                  if (ctrl.gesture === 'nod') head.rotation.x += Math.sin(now * 0.012) * 0.12;
                  if (ctrl.gesture === 'shake_head') head.rotation.y += Math.sin(now * 0.014) * 0.18;
                  if (ctrl.gesture === 'wave') head.rotation.z = Math.sin(now * 0.008) * 0.04;
                }
              }
            } catch (_) {}
          }
          renderer.render(scene, camera);
        }
        rafId = requestAnimationFrame(tick);
      }
      rafId = requestAnimationFrame(tick);

      return {
        onStateChange() {},
        onOutfitChange() {},
        destroy() {
          active = false;
          cancelAnimationFrame(rafId);
          window.removeEventListener('resize', resize);
          if (objectUrl) URL.revokeObjectURL(objectUrl);
          if (renderer) renderer.dispose();
          shell.remove();
        },
      };
    }
  );

  class AvatarController {
    constructor() {
      this.state = 'IDLE';
      this.expression = 'warm_smile';
      this.gesture = 'idle';
      this.outfit = 'cardigan';
      this.pluginId = 'bhumi-holo-avatar';
      this.quality = 'balanced';
      this.expressionIntensity = 1.0;
      this.transparentCutout = false;
      this.instance = null;
      this.stageEl = null;
      this.lookX = 0;
      this.lookY = 0;
      this._reactionUntil = 0;
      this._audioCtx = null;
      this._analyser = null;
      this._freqBins = null;
      this._connectedAudioEls = new WeakSet();
      this._synthSpeaking = false;
      this._boundaryAmp = 0;
      this._boundaryTs = 0;
      this._lastAmp = 0;
    }

    _qualityCfg() {
      return QUALITY_CONFIG[this.quality] || QUALITY_CONFIG.balanced;
    }

    _bindPointer(el) {
      if (!el || el._bhumiPointerBound) return;
      el._bhumiPointerBound = true;
      el.addEventListener('mousemove', (e) => {
        const r = el.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) {
          this.lookX = Math.max(-1, Math.min(1, ((e.clientX - r.left) / r.width - 0.5) * 2));
          this.lookY = Math.max(-1, Math.min(1, ((e.clientY - r.top) / r.height - 0.5) * 2));
        }
      });
      el.addEventListener('mouseleave', () => { this.lookX = 0; this.lookY = 0; });
    }

    init(stageSelector = '#bhumiAvatarStage') {
      const target = typeof stageSelector === 'string' ? document.querySelector(stageSelector) : stageSelector;
      if (!target) return;
      this.stageEl = target;
      this._bindPointer(this.stageEl);
      this.switchPlugin(this.pluginId);
    }

    mountTo(stageSelector) {
      const target = typeof stageSelector === 'string' ? document.querySelector(stageSelector) : stageSelector;
      if (!target || target === this.stageEl) return;
      this.stageEl = target;
      this._bindPointer(this.stageEl);
      this.switchPlugin(this.pluginId);
    }

    setOutfit(outfitName) {
      const o = SUPPORTED_OUTFITS.includes(String(outfitName || '').toLowerCase())
        ? String(outfitName).toLowerCase()
        : 'cardigan';
      this.outfit = o;
      if (this.instance && typeof this.instance.onOutfitChange === 'function') {
        this.instance.onOutfitChange(o);
      }
      return o;
    }

    getOutfit() {
      return this.outfit;
    }

    getSupportedExpressions() {
      return [...SUPPORTED_EXPRESSIONS];
    }

    getSupportedOutfits() {
      return [...SUPPORTED_OUTFITS];
    }

    switchPlugin(pluginId) {
      if (!this.stageEl) return;
      const spec = registry.get(pluginId);
      if (!spec) return;
      try {
        if (this.instance && typeof this.instance.destroy === 'function') {
          this.instance.destroy();
        }
        this.pluginId = spec.id;
        this.instance = spec.factory(this.stageEl, this);
        this.setState(this.state);
      } catch (err) {
        this.handleRendererCrash(err);
      }
    }

    handleRendererCrash(err) {
      if (this.instance && typeof this.instance.destroy === 'function') {
        try { this.instance.destroy(); } catch (e) {}
      }
      this.instance = null;
      this.state = 'ERROR';
      if (this.stageEl) {
        this.stageEl.innerHTML = `<div style="padding:14px;border-radius:14px;background:rgba(127,29,29,0.75);border:1px solid #ef4444;color:#fecaca;text-align:center;font-size:0.82rem;">Avatar Renderer Safe Recovery<br><small>${String(err && err.message || err || 'Render error')}</small></div>`;
      }
    }

    listPlugins() {
      return registry.list();
    }

    registerPlugin(id, meta, factoryFn) {
      registry.register(id, meta, factoryFn);
    }

    setQuality(quality) {
      const q = String(quality || 'balanced').toLowerCase();
      this.quality = QUALITY_CONFIG[q] ? q : 'balanced';
    }

    setExpressionIntensity(val) {
      const n = Number(val);
      this.expressionIntensity = Number.isFinite(n) ? Math.max(0.2, Math.min(1.5, n)) : 1.0;
    }

    setCutoutMode(flag) {
      this.transparentCutout = Boolean(flag);
      if (this.instance && typeof this.instance.onStateChange === 'function') {
        this.instance.onStateChange(this.state, this.expression);
      }
    }

    triggerReaction() {
      this._reactionUntil = performance.now() + 950;
    }

    setExpression(exprName) {
      const normalized = String(exprName || 'warm_smile').toLowerCase();
      this.expression = normalized;
      if (this.instance && typeof this.instance.onStateChange === 'function') {
        this.instance.onStateChange(this.state, this.expression);
      }
    }

    setGesture(gestureName, durationMs = 4800) {
      const norm = String(gestureName || 'idle').trim().toLowerCase() || 'idle';
      this.gesture = norm;
      if (this._gestureTimer) clearTimeout(this._gestureTimer);
      if (norm !== 'idle' && durationMs > 0) {
        this._gestureTimer = setTimeout(() => {
          this.gesture = 'idle';
        }, durationMs);
      }
    }

    setGaze(xNorm, yNorm) {
      this.lookX = Math.max(-1, Math.min(1, Number(xNorm) || 0));
      this.lookY = Math.max(-1, Math.min(1, Number(yNorm) || 0));
    }

    setState(rawState) {
      const upper = String(rawState || 'IDLE').toUpperCase().replace(/[^A-Z0-9_]/g, '_');
      const mapped = STATE_ALIASES[upper] || (VALID_STATES.has(upper) ? upper : 'IDLE');
      this.state = mapped;
      if (this.state === 'SLEEPING') {
        this.expression = 'neutral';
        this.gesture = 'idle';
      }
      if (this.state !== 'SPEAKING') {
        this._synthSpeaking = false;
        this._boundaryAmp = 0;
        this._lastAmp = 0;
      }
      if (this.instance && typeof this.instance.onStateChange === 'function') {
        this.instance.onStateChange(this.state, this.expression);
      }
    }

    attachAudioElement(audioEl) {
      if (!audioEl || this._connectedAudioEls.has(audioEl)) return;
      try {
        const AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) return;
        if (!this._audioCtx) this._audioCtx = new AC();
        if (this._audioCtx.state === 'suspended') this._audioCtx.resume();
        if (!this._analyser) {
          this._analyser = this._audioCtx.createAnalyser();
          this._analyser.fftSize = 128;
          this._analyser.smoothingTimeConstant = 0.42;
          this._analyser.connect(this._audioCtx.destination);
          this._freqBins = new Uint8Array(this._analyser.frequencyBinCount);
        }
        const src = this._audioCtx.createMediaElementSource(audioEl);
        src.connect(this._analyser);
        this._connectedAudioEls.add(audioEl);
      } catch (e) {
        // Safe fallback if browser restricts MediaElementSource
      }
    }

    setSynthSpeaking(flag) {
      this._synthSpeaking = Boolean(flag);
      if (!this._synthSpeaking) {
        this._boundaryAmp = 0;
      }
    }

    pulseSpeechBoundary(charLen = 4) {
      if (!this._synthSpeaking || this.state !== 'SPEAKING') return;
      this._boundaryAmp = Math.min(0.95, 0.45 + Math.min(8, Number(charLen) || 4) * 0.06);
      this._boundaryTs = performance.now();
    }

    getAudioLipMetrics() {
      if (this.state !== 'SPEAKING') {
        return { active: false, open: 0, width: 1.0 };
      }
      if (this._analyser && this._freqBins && this._audioCtx) {
        this._analyser.getByteFrequencyData(this._freqBins);
        // Sample FFT bins (~344 Hz/bin at 44.1kHz fftSize=128):
        // Low vocal fundamental (bins 1-3), mid formants (bins 4-9), high fricatives (bins 10-16)
        let low = 0, mid = 0, high = 0;
        for (let i = 1; i <= 3 && i < this._freqBins.length; i++) low += this._freqBins[i];
        for (let i = 4; i <= 9 && i < this._freqBins.length; i++) mid += this._freqBins[i];
        for (let i = 10; i <= 16 && i < this._freqBins.length; i++) high += this._freqBins[i];
        const lowN = (low / 3) / 145;
        const midN = (mid / 6) / 130;
        const highN = (high / 7) / 110;
        const energy = Math.min(1.0, lowN * 0.55 + midN * 0.35 + highN * 0.15);
        if (energy > 0.03) {
          this._lastAmp = this._lastAmp * 0.45 + energy * 0.55;
          const width = Math.max(0.55, Math.min(1.3, 0.9 + (midN - lowN) * 0.55));
          return { active: true, open: this._lastAmp, width };
        }
      }
      // Fallback WebSpeech boundary envelope (decays to 0 smoothly on pause)
      if (this._synthSpeaking) {
        const age = performance.now() - this._boundaryTs;
        const env = age < 260 ? this._boundaryAmp * (1 - age / 260) : 0.08 + Math.abs(Math.sin(performance.now() * 0.015)) * 0.14;
        return { active: true, open: env, width: 0.95 };
      }
      return { active: false, open: 0, width: 1.0 };
    }

    getAudioAmplitude() {
      return this.getAudioLipMetrics().open;
    }
  }

  window.BhumiAvatar = new AvatarController();
})();
