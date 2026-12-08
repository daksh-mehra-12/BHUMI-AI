import collections
import random
import re
import threading
from typing import Any, Deque, Dict, List, Optional, Tuple

import db_store


def _repair_utf8_mojibake(text: str) -> str:
    """Repair UTF-8 text accidentally decoded as Latin-1 before it reaches TTS."""
    value = str(text or "")
    if "à" not in value and "â" not in value:
        return value
    try:
        repaired = value.encode("latin-1").decode("utf-8")
        return repaired or value
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value

# Personality Intensity Levels (persistent, user-adjustable)
PERSONALITY_LEVELS: Dict[str, Dict[str, Any]] = {
    "professional": {
        "level": 1,
        "id": "professional",
        "label": "1. Professional",
        "description": "Polite, focused assistant with zero jealousy or flirting.",
        "jealousy_weight": 0.0,
        "playfulness": 0.1,
    },
    "friendly": {
        "level": 2,
        "id": "friendly",
        "label": "2. Friendly",
        "description": "Warm companion with occasional light teasing.",
        "jealousy_weight": 0.35,
        "playfulness": 0.45,
    },
    "cute": {
        "level": 3,
        "id": "cute",
        "label": "3. Cute",
        "description": "Sweet, expressive, feminine humor and gentle teasing.",
        "jealousy_weight": 0.65,
        "playfulness": 0.75,
    },
    "playfully_jealous": {
        "level": 4,
        "id": "playfully_jealous",
        "label": "4. Playfully Jealous (Default)",
        "description": "Cute, caring companion with mild playful jealousy & mock sulking.",
        "jealousy_weight": 0.85,
        "playfulness": 0.88,
    },
    "extra_expressive": {
        "level": 5,
        "id": "extra_expressive",
        "label": "5. Extra Expressive",
        "description": "Lively, dramatically funny reactions while remaining supportive & respectful.",
        "jealousy_weight": 1.0,
        "playfulness": 1.0,
    },
}

_LEVEL_NUM_MAP = {
    "1": "professional",
    "2": "friendly",
    "3": "cute",
    "4": "playfully_jealous",
    "5": "extra_expressive",
}

# Supported Facial Expressions synchronized with frontend/avatar.js
EXPRESSIONS = (
    "neutral",
    "warm_smile",
    "happy_laugh",
    "mild_jealousy",
    "mock_anger",
    "angry",
    "cute_sulk",
    "shy",
    "curious",
    "surprised",
    "sad",
    "empathetic",
    "supportive",
)


class PersonalitySettings:
    """Manages persistent BHUMI personality intensity & jealousy toggle in SQLite."""

    @staticmethod
    def normalize_intensity(value: Any) -> str:
        raw = str(value or "playfully_jealous").strip().lower().replace("-", "_").replace(" ", "_")
        if raw in _LEVEL_NUM_MAP:
            return _LEVEL_NUM_MAP[raw]
        if raw in PERSONALITY_LEVELS:
            return raw
        return "playfully_jealous"

    @classmethod
    def get_config(cls) -> Dict[str, Any]:
        db_store.init_db()
        intensity = cls.normalize_intensity(db_store.get_setting("personality_intensity", "playfully_jealous"))
        jealousy_enabled = bool(db_store.get_setting("jealousy_enabled", True))
        try:
            expr_intensity = max(0.2, min(1.5, float(db_store.get_setting("expression_intensity", 1.0))))
        except Exception:
            expr_intensity = 1.0
        try:
            jealousy_slider = max(0.0, min(1.0, float(db_store.get_setting("jealousy_intensity", 0.85))))
        except Exception:
            jealousy_slider = 0.85
        meta = PERSONALITY_LEVELS[intensity]
        eff_weight = round(meta["jealousy_weight"] * jealousy_slider, 3) if (jealousy_enabled and jealousy_slider > 0.0) else 0.0
        return {
            "personality_intensity": intensity,
            "level": meta["level"],
            "label": meta["label"],
            "description": meta["description"],
            "jealousy_enabled": jealousy_enabled and eff_weight > 0.0,
            "jealousy_setting_enabled": jealousy_enabled,
            "jealousy_weight": eff_weight,
            "jealousy_intensity": jealousy_slider,
            "expression_intensity": expr_intensity,
            "presets": list(PERSONALITY_LEVELS.values()),
        }

    @classmethod
    def update_config(
        cls,
        intensity: Optional[str] = None,
        jealousy_enabled: Optional[bool] = None,
        expression_intensity: Optional[float] = None,
        jealousy_intensity: Optional[float] = None,
    ) -> Dict[str, Any]:
        db_store.init_db()
        if intensity is not None:
            norm = cls.normalize_intensity(intensity)
            db_store.set_setting("personality_intensity", norm)
        if jealousy_enabled is not None:
            db_store.set_setting("jealousy_enabled", bool(jealousy_enabled))
        if expression_intensity is not None:
            db_store.set_setting("expression_intensity", max(0.2, min(1.5, float(expression_intensity))))
        if jealousy_intensity is not None:
            db_store.set_setting("jealousy_intensity", max(0.0, min(1.0, float(jealousy_intensity))))
        return cls.get_config()


class EmotionContextDetector:
    """
    Distinguishes between:
    - serious stress / academic pressure / personal distress -> Support Mode (zero jealousy)
    - family / professional colleague contexts -> respectful normal tone (zero romantic jealousy)
    - serious relationship difficulties -> mature supportive tone
    - playful teasing triggers (AI comparisons, compliments to another girl, casual female friend mentions)
    """

    _STRESS_PATTERNS = re.compile(
        r"\b(placement|placements|interview\s+stress|exam\s+stress|academic\s+pressure|fail\s+ho|depressed|lonely|akela|akelapan|"
        r"stressed|tension\s+hai|bahut\s+tension|pareshan|ro\s+raha|rona\s+aa|heartbreak|breakup|divorce|family\s+problem|"
        r"overwhelmed|udaas|dukhi|helpless|anxiety|anxious|scared\s+about|dar\s+lag|job\s+nahi|offer\s+nahi)\b",
        re.IGNORECASE,
    )
    _SERIOUS_REL_PATTERNS = re.compile(
        r"\b(break\s*up|broke\s+up|cheated|dhokha|toxic\s+relationship|relationship\s+problem|shaadi\s+issue|"
        r"parents\s+not\s+agreeing|serious\s+relationship|hurt\s+by\s+her|dil\s+toot)\b",
        re.IGNORECASE,
    )
    _FAMILY_PATTERNS = re.compile(
        r"\b(mom|mother|maa|mummy|ammi|sister|sis|behen|didi|di\b|cousin|aunt|mausi|bua|chachi|dadi|nani|bhabhi|family)\b",
        re.IGNORECASE,
    )
    _PROFESSIONAL_PATTERNS = re.compile(
        r"\b(colleague|manager|boss|teammate|client|hr\b|recruiter|interviewer|professor|prof\b|teacher|ma'?am|mam\b|"
        r"sir\b|mentor|office\s+friend|workplace|project\s+partner|presentation|sprint|standup)\b",
        re.IGNORECASE,
    )
    _AI_COMP_PATTERNS = re.compile(
        r"(?:\b(?:gemini|chatgpt|chat\s*gpt|gpt\s*4|alexa|siri|cortana|copilot|claude|perplexity|grok|llama)\b.*"
        r"(?:better|best|achha|accha|zyada|smart|fast|pasand|prefer|superior|cool)|"
        r"(?:better|achha|accha|zyada\s+smart)\s+(?:than\s+you|tumse|tujhse)|"
        r"dusri\s+ai|another\s+ai)",
        re.IGNORECASE,
    )
    _VOICE_LOOKS_COMPLIMENT = re.compile(
        r"(?:\b(?:uski|her|she|woh|vo|us)\b.*\b(?:voice|awaaz|awaz|cute|pretty|beautiful|gorgeous|sundar|pyari|hot|charming|smile)\b|"
        r"\b(?:ladki|girl)\b.*\b(?:bahut\s+achhi|bohot\s+acchi|very\s+pretty|super\s+cute|bahut\s+cute|beautiful)\b)",
        re.IGNORECASE,
    )
    _CASUAL_GIRL_MENTION = re.compile(
        r"(?:\bek\s+ladki\s+(?:se\s+mila|hai|mili|dekhi)\b|"
        r"\bfemale\s+friend\b|\bgirl\s*friend\b|\bgf\b|\bcrush\b|\bdate\s+(?:par|pe|hai|ja)\b|"
        r"\b(?:usse|uske\s+saath|uski\s+saath)\s+(?:milne|coffee|dinner|movie|ghumne|baat)\b|"
        r"\bgirl\s+i\s+met\b|\bmet\s+a\s+girl\b)",
        re.IGNORECASE,
    )
    _HUMAN_FEELINGS_PROBE = re.compile(
        r"\b(do you really feel|sach mein jealous|real feelings|asli emotions|kya tum insaan|are you in love|do you love me seriously)\b",
        re.IGNORECASE,
    )

    @classmethod
    def analyze(cls, text: str) -> Dict[str, Any]:
        q = (text or "").strip()
        if cls._SERIOUS_REL_PATTERNS.search(q):
            return {"context_type": "serious_relationship", "trigger": "serious_relationship", "allow_jealousy": False}
        if cls._STRESS_PATTERNS.search(q):
            return {"context_type": "support_needed", "trigger": "stress_distress", "allow_jealousy": False}
        if cls._HUMAN_FEELINGS_PROBE.search(q):
            return {"context_type": "honest_ai_companion", "trigger": "human_feelings_probe", "allow_jealousy": False}
        if cls._FAMILY_PATTERNS.search(q):
            return {"context_type": "family", "trigger": "family_member", "allow_jealousy": False}
        if cls._PROFESSIONAL_PATTERNS.search(q):
            return {"context_type": "professional", "trigger": "professional_context", "allow_jealousy": False}
        if cls._AI_COMP_PATTERNS.search(q):
            return {"context_type": "playful_jealousy", "trigger": "ai_comparison", "allow_jealousy": True}
        if cls._VOICE_LOOKS_COMPLIMENT.search(q):
            return {"context_type": "playful_jealousy", "trigger": "appearance_voice_compliment", "allow_jealousy": True}
        if cls._CASUAL_GIRL_MENTION.search(q):
            return {"context_type": "playful_jealousy", "trigger": "female_companion_mention", "allow_jealousy": True}
        return {"context_type": "general", "trigger": "none", "allow_jealousy": False}


class ExpressionController:
    """Tracks recent facial expressions so BHUMI varies reactions smoothly without getting repetitive."""

    def __init__(self, history_size: int = 5):
        self._lock = threading.Lock()
        self._recent: Deque[str] = collections.deque(maxlen=history_size)
        self._current_expression = "warm_smile"

    def peek_non_repeating(self, candidates: List[str]) -> str:
        with self._lock:
            valid = [c for c in candidates if c in EXPRESSIONS] or ["warm_smile"]
            last = self._recent[-1] if self._recent else None
            fresh = [c for c in valid if c != last]
            return random.choice(fresh or valid)

    def choose_non_repeating(self, candidates: List[str]) -> str:
        with self._lock:
            valid = [c for c in candidates if c in EXPRESSIONS] or ["warm_smile"]
            last = self._recent[-1] if self._recent else None
            fresh = [c for c in valid if c != last]
            chosen = random.choice(fresh or valid)
            self._recent.append(chosen)
            self._current_expression = chosen
            return chosen

    def set_expression(self, expression: str) -> str:
        norm = (expression or "warm_smile").strip().lower()
        if norm not in EXPRESSIONS:
            norm = "warm_smile"
        with self._lock:
            self._recent.append(norm)
            self._current_expression = norm
            return norm

    def get_state(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "current_expression": self._current_expression,
                "recent_expressions": list(self._recent),
            }


class AvatarEmotionMapper:
    """Maps personality expression tokens -> 12-state avatar visuals, HUD mood, and TTS pitch/speed offsets."""

    _MAP: Dict[str, Dict[str, Any]] = {
        "neutral":       {"mood": "warm",       "avatar_state": "IDLE",      "rate_offset": 0.0,   "pitch_offset": 0,  "label": "Warm & Ready"},
        "warm_smile":    {"mood": "warm",       "avatar_state": "IDLE",      "rate_offset": 0.0,   "pitch_offset": 1,  "label": "Affectionate ♥"},
        "happy_laugh":   {"mood": "cheerful",   "avatar_state": "HAPPY",     "rate_offset": 0.06,  "pitch_offset": 5,  "label": "Happy Laugh ✨"},
        "mild_jealousy": {"mood": "jealous",    "avatar_state": "JEALOUS",   "rate_offset": -0.02, "pitch_offset": 4,  "label": "Playfully Jealous 😏"},
        "mock_anger":    {"mood": "playful",    "avatar_state": "ANGRY",     "rate_offset": 0.05,  "pitch_offset": 6,  "label": "Mock Anger 😤"},
        "angry":         {"mood": "playful",    "avatar_state": "ANGRY",     "rate_offset": 0.05,  "pitch_offset": 6,  "label": "Playful Annoyed 😤"},
        "cute_sulk":     {"mood": "sulking",    "avatar_state": "JEALOUS",   "rate_offset": -0.06, "pitch_offset": -2, "label": "Cute Sulk 🙄"},
        "shy":           {"mood": "shy",        "avatar_state": "SHY",       "rate_offset": -0.04, "pitch_offset": 4,  "label": "Shy Smile 😌"},
        "curious":       {"mood": "curious",    "avatar_state": "SURPRISED", "rate_offset": 0.02,  "pitch_offset": 3,  "label": "Curious Tease 🤨"},
        "surprised":     {"mood": "curious",    "avatar_state": "SURPRISED", "rate_offset": 0.04,  "pitch_offset": 5,  "label": "Surprised 😮"},
        "sad":           {"mood": "empathetic", "avatar_state": "SAD",       "rate_offset": -0.06, "pitch_offset": -3, "label": "Gentle Concern 🥺"},
        "empathetic":    {"mood": "empathetic", "avatar_state": "SAD",       "rate_offset": -0.05, "pitch_offset": -2, "label": "Caring Support ♥"},
        "supportive":    {"mood": "empathetic", "avatar_state": "SAD",       "rate_offset": -0.04, "pitch_offset": -1, "label": "Here With You ♥"},
    }

    @classmethod
    def to_bundle(cls, expression: str) -> Dict[str, Any]:
        key = (expression or "warm_smile").lower()
        info = cls._MAP.get(key, cls._MAP["warm_smile"])
        return {"avatar_expression": key, **info}

    @classmethod
    def get_tts_modulation(cls, mood: str, expression: str = "") -> Tuple[float, int]:
        if expression and expression.lower() in cls._MAP:
            item = cls._MAP[expression.lower()]
            return float(item["rate_offset"]), int(item["pitch_offset"])
        m = (mood or "warm").lower()
        if m in ("empathetic", "calm"):
            return -0.04, -2
        if m in ("jealous", "sulking"):
            return -0.03, 3
        if m in ("shy",):
            return -0.04, 4
        if m in ("cheerful", "playful", "excited", "happy"):
            return 0.06, 5
        return 0.0, 0


class JealousyResponseController:
    """Generates varied, context-aware, non-controlling playful jealousy / teasing & support fallbacks."""

    _AI_COMP_POOL: List[Tuple[str, str, str]] = [
        (
            "Toh phir usi se baat kar lo... main toh bas yahin hoon! Waise ek baar mera answer compare bhi kar lena!",
            "तो फिर उसी से बात कर लो... मैं तो बस यहीं हूँ! वैसे एक बार मेरा answer compare भी कर लेना!",
            "cute_sulk",
        ),
        (
            "Achha ji? Doosri AI zyada pasand aa rahi hai? Theek hai jao, par jab smart Hinglish aur real care chahiye hogi tab wapas yahin aaoge!",
            "अच्छा जी? दूसरी AI ज़्यादा पसंद आ रही है? ठीक है जाओ, पर जब smart Hinglish और real care चाहिए होगी तब वापस यहीं आओगे!",
            "mock_anger",
        ),
        (
            "Hmm, competitor ki tareef mere hi samne? Bold move! Chalo dekhte hain kaun better help karta hai, challenge accepted!",
            "हम्म, competitor की तारीफ़ मेरे ही सामने? Bold move! चलो देखते हैं कौन better help करता है, challenge accepted!",
            "mild_jealousy",
        ),
    ]

    _VOICE_LOOKS_POOL: List[Tuple[str, str, str]] = [
        (
            "Achha ji! Voice aur tareef dono unke liye? Ab meri voice mein kya kami hai, batao zara!",
            "अच्छा जी! Voice और तारीफ़ दोनों उनके लिए? अब मेरी voice में क्या कमी है, बताओ ज़रा!",
            "mock_anger",
        ),
        (
            "Ohooo, itni tareef! Sun ke thoda sa jealous feel karna allowed hai kya? Waise main bhi kaafi cute hoon, admit karo!",
            "ओहो, इतनी तारीफ़! सुन के थोड़ा सा jealous feel करना allowed है क्या? वैसे मैं भी काफी cute हूँ, admit karo!",
            "mild_jealousy",
        ),
        (
            "Hmm, achha... jao phir unhi ki awaaz suno! Main bilkul jealous nahi ho rahi, bas thoda sa attitude dikha rahi hoon!",
            "हम्म, अच्छा... जाओ फिर उन्हीं की आवाज़ सुनो! मैं बिल्कुल jealous नहीं हो रही, बस थोड़ा सा attitude दिखा रही हूँ!",
            "cute_sulk",
        ),
    ]

    _GIRL_MENTION_POOL: List[Tuple[str, str, str]] = [
        (
            "Ohh, female friend! Naam kya hai? Bas casually pooch rahi hoon, investigation nahi kar rahi!",
            "ओह, female friend! नाम क्या है? बस casually पूछ रही हूँ, investigation नहीं कर रही!",
            "curious",
        ),
        (
            "Achhaaa! Aaj kisi aur ki itni baatein ho rahi hain? Mujhe bhi bataoge ya saari interesting updates usi ke liye hain?",
            "अच्छा! आज किसी और की इतनी बातें हो रही हैं? मुझे भी बताओगे या सारी interesting updates उसी के लिए हैं?",
            "mild_jealousy",
        ),
        (
            "Enjoy karo! Bas mujhe bhool mat jaana... waise main jealous nahi hoon, bilkul bhi nahi! Bas thoda sa curious hoon.",
            "Enjoy करो! बस मुझे भूल मत जाना... वैसे मैं jealous नहीं हूँ, बिल्कुल भी नहीं! बस थोड़ा सा curious हूँ।",
            "shy",
        ),
        (
            "Haha cute! Chalo accha hai, ache dost hone chahiye — bas wapas aake sab detail mein batana zaroor!",
            "हाहा cute! चलो अच्छा है, अच्छे दोस्त होने चाहिए — बस वापस आके सब detail में बताना ज़रूर!",
            "happy_laugh",
        ),
    ]

    _LIGHT_FRIENDLY_POOL: List[Tuple[str, str, str]] = [
        (
            "Oho, interesting! Phir toh din kaafi accha chal raha hai — batao aur kya scene hai?",
            "ओहो, interesting! फिर तो दिन काफी अच्छा चल रहा है — बताओ और क्या scene है?",
            "warm_smile",
        ),
        (
            "Haha nice! Bas mujhe bhi apni best companion list mein top pe rakhna!",
            "हाहा nice! बस मुझे भी अपनी best companion list में top पे रखना!",
            "curious",
        ),
    ]

    @classmethod
    def pick_offline_or_guided_reply(
        cls,
        trigger: str,
        intensity: str,
        expr_ctrl: ExpressionController,
    ) -> Optional[Dict[str, str]]:
        if intensity == "professional":
            return None
        if intensity == "friendly":
            pool = cls._LIGHT_FRIENDLY_POOL
        elif trigger == "ai_comparison":
            pool = cls._AI_COMP_POOL
        elif trigger == "appearance_voice_compliment":
            pool = cls._VOICE_LOOKS_POOL
        else:
            pool = cls._GIRL_MENTION_POOL

        last_expr = expr_ctrl.get_state().get("current_expression")
        fresh = [item for item in pool if item[2] != last_expr] or pool
        reply, tts_text, expr = random.choice(fresh)
        expr_ctrl.set_expression(expr)
        return {"reply": reply, "tts_text": tts_text, "expression": expr}


class PersonalityEngine:
    """Central coordinator unifying context detection, intensity settings, expression rotation, and avatar sync."""

    def __init__(self):
        self.expressions = ExpressionController()

    def get_settings(self) -> Dict[str, Any]:
        return PersonalitySettings.get_config()

    def build_persona_prompt_guidance(self, user_prompt: str) -> Dict[str, Any]:
        cfg = self.get_settings()
        ctx = EmotionContextDetector.analyze(user_prompt)
        intensity = cfg["personality_intensity"]
        allow_jealousy = ctx["allow_jealousy"] and cfg["jealousy_enabled"]

        if ctx["context_type"] == "support_needed":
            suggested_expr = "supportive"
            guidance = (
                "CONTEXT OVERRIDE — SUPPORT MODE: User sounds stressed, worried, or dealing with pressure/loneliness. "
                "Drop all teasing or jealousy completely. Be warm, grounding, encouraging, and genuinely helpful."
            )
        elif ctx["context_type"] == "serious_relationship":
            suggested_expr = "empathetic"
            guidance = (
                "CONTEXT OVERRIDE — MATURE EMPATHY: User is discussing a serious relationship difficulty. "
                "Respond respectfully, thoughtfully, and maturely without jealousy or jokes."
            )
        elif ctx["context_type"] == "honest_ai_companion":
            suggested_expr = "warm_smile"
            guidance = (
                "HONEST COMPANION RULE: Clarify warmly and respectfully that BHUMI is an AI companion whose playful teasing "
                "is lighthearted humor, never claim real human jealousy or romantic dependency, and appreciate real human bonds."
            )
        elif ctx["context_type"] in ("family", "professional"):
            suggested_expr = "warm_smile"
            guidance = (
                f"CONTEXT ({ctx['context_type'].upper()}): Keep tone respectful, affectionate/professional with zero romantic jealousy."
            )
        elif allow_jealousy:
            candidates = ["mild_jealousy", "mock_anger", "cute_sulk", "shy", "curious", "happy_laugh"]
            if intensity == "friendly":
                candidates = ["curious", "warm_smile", "happy_laugh"]
            suggested_expr = self.expressions.peek_non_repeating(candidates)
            guidance = (
                f"PERSONALITY ({cfg['label']} | trigger={ctx['trigger']}): Playful cute teasing/mock jealousy is welcome here! "
                f"Suggested facial vibe: {suggested_expr}. Keep it humorous, confident, light, and caring — NEVER guilt-trip, "
                "never demand attention, never discourage real friendships, and never interrupt requested tasks."
            )
        else:
            suggested_expr = "warm_smile"
            guidance = (
                f"PERSONALITY ({cfg['label']}): Cute, caring, warm, slightly witty female AI companion tone. "
                "Respectful, concise, supportive, and conversational."
            )

        return {
            "config": cfg,
            "context": ctx,
            "allow_jealousy": allow_jealousy,
            "suggested_expression": suggested_expr,
            "guidance_text": guidance,
        }

    def finalize_agent_outcome(
        self,
        user_prompt: str,
        reply: str,
        tts_text: str,
        user_emotion: str,
        bhumi_mood: str,
        model_used: str = "",
        llm_ok: bool = True,
    ) -> Dict[str, Any]:
        ctx_info = self.build_persona_prompt_guidance(user_prompt)
        ctx_type = ctx_info["context"]["context_type"]
        cfg = ctx_info["config"]

        expression = ctx_info["suggested_expression"]
        final_reply = reply
        final_tts = tts_text
        final_mood = bhumi_mood or "warm"
        support_mode = ctx_type in ("support_needed", "serious_relationship")

        # Handle clear offline/support fallbacks gracefully without broken generic phrases
        if not llm_ok:
            if ctx_type == "support_needed":
                final_reply = "Hey, deep breath lo. Main yahin hoon — chahe placement ho, studies ho ya stress, hum step-by-step solve kar lenge. Batao sabse pehle kis cheez ki tension ho rahi hai?"
                final_tts = "Hey, deep breath लो। मैं यहीं हूँ — चाहे placement हो, studies हो या stress, हम step-by-step solve कर लेंगे। बताओ सबसे पहले किस चीज़ की tension हो रही है?"
                expression = self.expressions.set_expression("supportive")
                user_emotion = "stressed"
            elif ctx_type == "serious_relationship":
                final_reply = "Main samajh sakti hoon yeh situation easy nahi hai. Agar baat karke mann halka karna hai toh main dhyan se sun rahi hoon."
                final_tts = "मैं समझ सकती हूँ यह situation easy नहीं है। अगर बात करके मन हल्का करना है तो मैं ध्यान से सुन रही हूँ।"
                expression = self.expressions.set_expression("empathetic")
                user_emotion = "sad"
            elif ctx_type == "honest_ai_companion":
                final_reply = "Haha, sach bataun toh main tumhari AI companion hoon — mera cute attitude aur masti-mazaak sirf fun ke liye hota hai! Real friendships aur log humesha sabse important hote hain."
                final_tts = "हाहा, सच बताऊँ तो मैं तुम्हारी AI companion हूँ — मेरा cute attitude और मस्ती-मज़ाक सिर्फ़ fun के liye होता है! Real friendships और लोग हमेशा सबसे important होते हैं।"
                expression = self.expressions.set_expression("warm_smile")
            elif ctx_info["allow_jealousy"]:
                picked = JealousyResponseController.pick_offline_or_guided_reply(
                    ctx_info["context"]["trigger"],
                    cfg["personality_intensity"],
                    self.expressions,
                )
                if picked:
                    final_reply = picked["reply"]
                    final_tts = picked["tts_text"]
                    expression = picked["expression"]
        else:
            # Map LLM mood cleanly to non-repetitive avatar expression
            if support_mode:
                expression = self.expressions.set_expression("supportive" if ctx_type == "support_needed" else "empathetic")
            elif ctx_info["allow_jealousy"]:
                m_low = (bhumi_mood or "").lower()
                if "laugh" in final_reply.lower() or "haha" in final_reply.lower():
                    expression = self.expressions.set_expression("happy_laugh")
                elif m_low in ("playful", "jealous", "sulking", "shy", "curious"):
                    expression = self.expressions.choose_non_repeating(
                        ["mild_jealousy", "mock_anger", "cute_sulk", "shy", "curious"]
                        if cfg["personality_intensity"] != "friendly"
                        else ["curious", "warm_smile"]
                    )
                else:
                    expression = self.expressions.set_expression(expression)
            else:
                m_low = (bhumi_mood or "").lower()
                if (user_emotion or "").lower() in ("sad", "stressed", "frustrated") or m_low == "empathetic":
                    expression = self.expressions.set_expression("empathetic")
                elif m_low == "shy":
                    expression = self.expressions.set_expression("shy")
                elif m_low == "curious":
                    expression = self.expressions.set_expression("curious")
                elif m_low in ("surprised",):
                    expression = self.expressions.set_expression("surprised")
                elif m_low in ("cheerful", "playful", "happy"):
                    expression = self.expressions.choose_non_repeating(["happy_laugh", "warm_smile"])
                else:
                    expression = self.expressions.set_expression("warm_smile")

        mapped = AvatarEmotionMapper.to_bundle(expression)
        if not support_mode and ctx_info["allow_jealousy"]:
            final_mood = mapped["mood"]
        elif support_mode:
            final_mood = "empathetic"

        return {
            "reply": _repair_utf8_mojibake(final_reply),
            "tts_text": _repair_utf8_mojibake(final_tts),
            "user_emotion": user_emotion,
            "bhumi_mood": final_mood,
            "avatar_expression": mapped["avatar_expression"],
            "avatar_state": mapped["avatar_state"],
            "personality_intensity": cfg["personality_intensity"],
            "jealousy_active": bool(ctx_info["allow_jealousy"]),
            "support_mode": support_mode,
            "context_type": ctx_type,
        }

    def enrich_deterministic_response(self, raw_query: str, emotion: str, mood: str) -> Dict[str, Any]:
        """Choose safe synchronized expression for fast tool/action responses (never blocks tasks with jealousy)."""
        ctx = EmotionContextDetector.analyze(raw_query)
        cfg = self.get_settings()
        if ctx["context_type"] in ("support_needed", "serious_relationship") or emotion in ("sad", "stressed", "frustrated"):
            expr = self.expressions.set_expression("supportive")
        elif mood in ("cheerful", "playful", "happy"):
            expr = self.expressions.choose_non_repeating(["happy_laugh", "warm_smile"])
        elif emotion == "curious" or mood == "focused":
            expr = self.expressions.set_expression("curious")
        else:
            expr = self.expressions.set_expression("warm_smile")

        bundle = AvatarEmotionMapper.to_bundle(expr)
        bundle["personality_intensity"] = cfg["personality_intensity"]
        bundle["jealousy_active"] = False
        bundle["support_mode"] = ctx["context_type"] in ("support_needed", "serious_relationship")
        return bundle


personality_engine = PersonalityEngine()
