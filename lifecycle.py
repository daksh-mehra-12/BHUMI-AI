import datetime
import re
import threading
import time
import uuid
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple

import db_store
from logger import log_info


class AssistantState(str, Enum):
    ACTIVE_CONVERSATION = "ACTIVE_CONVERSATION"
    GOODBYE_PROCESSING = "GOODBYE_PROCESSING"
    WAKE_WORD_ONLY = "WAKE_WORD_ONLY"
    DO_NOT_DISTURB = "DO_NOT_DISTURB"
    APPLICATION_SHUTDOWN = "APPLICATION_SHUTDOWN"


# Exact standalone farewell cores (English, Hinglish, Hindi Devanagari)
_GOODBYE_PHRASES = {
    "bye",
    "bye bye",
    "goodbye",
    "good night",
    "goodnight",
    "gn",
    "tata",
    "ta ta",
    "see you",
    "see you later",
    "see ya",
    "exit",
    "stop",
    "sleep",
    "stop listening",
    "stop talking",
    "go to sleep",
    "sleep now",
    "sleep mode",
    "thats all",
    "that's all",
    "talk to you later",
    "ttyl",
    "bas",
    "bas bhumi",
    "bas karo",
    "bas kar",
    "bas itna hi",
    "ab so jao",
    "ab so ja",
    "so jao",
    "so ja",
    "sojao",
    "soja",
    "chalo bye",
    "band ho jao",
    "band ho ja",
    "band kar",
    "band karo",
    "chup",
    "chup ho jao",
    "chup ho ja",
    "shant ho jao",
    "disturb mat kar",
    "disturb mat karo",
    "mat disturb kar",
    "alvida",
    "बाय",
    "गुड बाय",
    "गुडबाय",
    "गुड नाइट",
    "अब सो जाओ",
    "सो जाओ",
    "सो जा",
    "बंद हो जाओ",
    "बंद करो",
    "बस भूमि",
    "बस",
    "चलो बाय",
    "सुनना बंद करो",
    "चुप हो जाओ",
    "अलविदा",
}

# Phrases indicating user wants to terminate the entire host server/application
_APP_SHUTDOWN_REGEX = re.compile(
    r"^(?:close application|close app bhumi|shut\s*down bhumi|shutdown bhumi|shutdown application|quit application|exit application|terminate bhumi|stop server)$",
    re.IGNORECASE,
)

# Quoted speech, third-person narrative, or non-farewell action indicators
_NON_DIRECTED_MARKERS = re.compile(
    r"(['\"\u201c\u201d].+['\"\u201c\u201d])|"
    r"\b(said|told|asked|wrote|texted|messaged|sent|heard|mean|meaning|translate|translation|movie|song|gaana|gana|music|play|search|open|whatsapp|send|bhej|bhejo|likh|likha|bola|boli|friend|dost|someone|note|todo|remind|reminder|quote)\b",
    re.IGNORECASE,
)

_WAKE_PREFIX_STRIP = re.compile(
    r"^(?:hey|ok|okay|hi|hello|suno|oye|he|ha|chalo|accha|achha|theek hai|thik hai|please|plz|bhai|yaar|हे|ओके|सुनो|अच्छा|चलो)?\s*"
    r"(?:bh?[uo]{1,2}m[ieya]{0,3}|bhumi|bhoomi|boomi|bumi|bhumika|bhoomika|nova|भूमि|भूमी|भूमिका)?\s*(?:ji|जी|please|plz)?[\s,!.\-।]*",
    re.IGNORECASE,
)
_WAKE_SUFFIX_STRIP = re.compile(
    r"[\s,!.\-।]+(?:bhumi|bhoomi|nova|ji|please|plz|yaar|now|ab|भूमि|जी)$",
    re.IGNORECASE,
)


def is_directed_app_shutdown(raw_text: str) -> bool:
    cleaned = re.sub(r"^[\s.,?!;:\-]+|[\s.,?!;:\-]+$", "", (raw_text or "").strip())
    if not cleaned:
        return False
    # Strip optional wake word prefix cleanly
    stripped = _WAKE_PREFIX_STRIP.sub("", cleaned).strip()
    target = stripped or cleaned
    return bool(_APP_SHUTDOWN_REGEX.fullmatch(target))


def is_directed_goodbye(raw_text: str) -> bool:
    """
    Return True ONLY when raw_text is a direct conversation-ending farewell/sleep command
    addressed to BHUMI, rejecting quotes, third-person speech, or unrelated commands/sentences.
    """
    if not raw_text or not raw_text.strip():
        return False
    raw = raw_text.strip()

    # Quoted speech or non-farewell third-person/command indicators are never treated as goodbye
    if _NON_DIRECTED_MARKERS.search(raw):
        return False

    norm = re.sub(r"[\"'`]+", "", raw.lower()).strip()
    norm = re.sub(r"^[\s.,?!;:\-।]+|[\s.,?!;:\-।]+$", "", norm)

    # Reject explicit app shutdown commands so sleep and app termination stay separate
    if is_directed_app_shutdown(norm):
        return False

    # Iteratively strip polite wrappers & wake name at edges
    prev = None
    cur = norm
    for _ in range(4):
        if cur == prev:
            break
        prev = cur
        cur = _WAKE_PREFIX_STRIP.sub("", cur).strip(" ,.!?;:-।")
        cur = _WAKE_SUFFIX_STRIP.sub("", cur).strip(" ,.!?;:-।")

    if not cur:
        return False

    # Normalize internal separators (e.g., "Bye, goodnight, tata. See you.", "Bhumi, sleep, sleep, Bhumi.")
    cur_space = re.sub(r"[,!?;:\.\-।]+", " ", cur).strip()
    cur_space = re.sub(r"\s+", " ", cur_space)

    # Deduplicate consecutive repeated words/phrases cleanly ("sleep sleep" -> "sleep", "bye bye" -> "bye")
    raw_words = cur_space.split()
    dedup_words = []
    for w in raw_words:
        if not dedup_words or dedup_words[-1] != w:
            dedup_words.append(w)
    dedup_str = " ".join(dedup_words)

    # Direct exact match against English/Hinglish/Hindi farewell set
    if cur in _GOODBYE_PHRASES or cur_space in _GOODBYE_PHRASES or dedup_str in _GOODBYE_PHRASES:
        return True

    # Short comma/space combined farewells e.g. "bas ab so jao", "bye goodnight tata see you", "stop exit"
    if len(dedup_words) <= 8:
        filler_tokens = {
            "ok", "okay", "ab", "now", "theek", "thik", "hai", "chalo", "bas", "toh",
            "please", "plz", "ji", "yaar", "bhumi", "bhoomi", "nova", "bye", "goodnight",
            "good", "night", "tata", "see", "you", "sleep", "stop", "exit", "band", "karo", "kar",
        }
        for phrase in sorted(_GOODBYE_PHRASES, key=len, reverse=True):
            if len(phrase) < 3:
                continue
            for cand_txt in (cur_space, dedup_str):
                if re.search(rf"(?:^|\s){re.escape(phrase)}(?:\s|$)", cand_txt):
                    remainder = re.sub(rf"(?:^|\s){re.escape(phrase)}(?:\s|$)", " ", cand_txt).strip()
                    rem_tokens = [t for t in remainder.split() if t not in filler_tokens]
                    if not rem_tokens:
                        return True
    return False


class LifecycleManager:
    """
    Thread-safe conversation lifecycle, wake-word lock, duplicate trigger guard,
    and disturbance-free notification gate.
    """

    def __init__(self):
        self._lock = threading.RLock()
        self._state: AssistantState = AssistantState.ACTIVE_CONVERSATION
        self._session_stage: str = "WAITING_FOR_RESPONSE"
        self._session_id: str = uuid.uuid4().hex[:8]
        self._last_activity_ts: float = time.monotonic()
        self._last_wake_ts: float = 0.0
        self._wake_debounce_sec: float = 1.6
        self._listeners: List[Callable[[Dict[str, Any]], None]] = []

    def init_from_settings(self) -> AssistantState:
        db_store.init_db()
        with self._lock:
            if db_store.get_setting("dnd_enabled", False):
                self._state = AssistantState.DO_NOT_DISTURB
                self._session_stage = "SLEEPING"
            elif db_store.get_setting("start_in_standby", False):
                self._state = AssistantState.WAKE_WORD_ONLY
                self._session_stage = "WAKE_WORD_STANDBY"
            else:
                self._state = AssistantState.ACTIVE_CONVERSATION
                self._session_stage = "WAITING_FOR_RESPONSE"
            self._last_activity_ts = time.monotonic()
            return self._state

    @property
    def state(self) -> AssistantState:
        with self._lock:
            self._check_timeout_locked()
            return self._state

    def set_session_stage(self, stage: str) -> str:
        valid = {
            "WAKE_WORD_STANDBY",
            "WAKE_DETECTED",
            "LISTENING",
            "PROCESSING",
            "SPEAKING",
            "WAITING_FOR_RESPONSE",
            "GOODBYE",
            "SLEEPING",
            "ERROR",
        }
        cleaned = str(stage or "").strip().upper()
        if cleaned not in valid:
            return self.get_session_stage()
        with self._lock:
            self._session_stage = cleaned
            if cleaned in ("WAKE_DETECTED", "LISTENING", "PROCESSING", "SPEAKING", "WAITING_FOR_RESPONSE"):
                self._last_activity_ts = time.monotonic()
            return self._session_stage

    def get_session_stage(self) -> str:
        with self._lock:
            self._check_timeout_locked()
            if self._state == AssistantState.APPLICATION_SHUTDOWN:
                return "SLEEPING"
            if self._state == AssistantState.DO_NOT_DISTURB:
                return "SLEEPING"
            if self._state == AssistantState.WAKE_WORD_ONLY:
                return "WAKE_WORD_STANDBY"
            if self._state == AssistantState.GOODBYE_PROCESSING:
                return "GOODBYE"
            try:
                from avatar_state import AvatarState, avatar_manager
                av = avatar_manager._state
                if av == AvatarState.ERROR:
                    return "ERROR"
                if av == AvatarState.SPEAKING:
                    return "SPEAKING"
                if av == AvatarState.LISTENING:
                    return "LISTENING"
                if av == AvatarState.THINKING:
                    return "PROCESSING"
            except Exception:
                pass
            return self._session_stage or "WAITING_FOR_RESPONSE"

    def register_listener(self, cb: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            if cb not in self._listeners:
                self._listeners.append(cb)

    def _emit_state(self, reason: str = "") -> Dict[str, Any]:
        snap = self.get_snapshot()
        snap["reason"] = reason
        for cb in list(self._listeners):
            try:
                cb(snap)
            except Exception:
                pass
        return snap

    def _check_timeout_locked(self) -> None:
        if self._state != AssistantState.ACTIVE_CONVERSATION:
            return
        timeout_sec = int(db_store.get_setting("conversation_timeout_sec", 120) or 0)
        if timeout_sec > 0 and (time.monotonic() - self._last_activity_ts) >= timeout_sec:
            self._state = AssistantState.WAKE_WORD_ONLY
            log_info(f"[LIFECYCLE] Conversation idle timeout ({timeout_sec}s) -> WAKE_WORD_ONLY")

    def touch_activity(self) -> None:
        with self._lock:
            self._last_activity_ts = time.monotonic()

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            self._check_timeout_locked()
            return {
                "state": self._state.value,
                "session_stage": self.get_session_stage(),
                "session_id": self._session_id,
                "wake_locked": self._state != AssistantState.ACTIVE_CONVERSATION,
                "wake_word_enabled": bool(db_store.get_setting("wake_word_enabled", True)),
                "dnd_enabled": bool(db_store.get_setting("dnd_enabled", False)) or self._state == AssistantState.DO_NOT_DISTURB,
                "manual_mute": bool(db_store.get_setting("manual_mute", False)),
                "notification_sound_enabled": bool(db_store.get_setting("notification_sound_enabled", True)),
                "allow_critical_reminders_during_sleep": bool(db_store.get_setting("allow_critical_reminders_during_sleep", False)),
                "quiet_hours_active": bool(db_store.is_quiet_hours_active()),
                "conversation_timeout_sec": int(db_store.get_setting("conversation_timeout_sec", 120) or 0),
            }

    def begin_goodbye(self) -> Dict[str, Any]:
        with self._lock:
            if self._state == AssistantState.APPLICATION_SHUTDOWN:
                return self.get_snapshot()
            self._state = AssistantState.GOODBYE_PROCESSING
            log_info("[LIFECYCLE] -> GOODBYE_PROCESSING")
            return self._emit_state("goodbye_started")

    def complete_goodbye_to_sleep(self) -> Dict[str, Any]:
        with self._lock:
            if self._state == AssistantState.APPLICATION_SHUTDOWN:
                return self.get_snapshot()
            if db_store.get_setting("dnd_enabled", False):
                self._state = AssistantState.DO_NOT_DISTURB
            else:
                self._state = AssistantState.WAKE_WORD_ONLY
            log_info(f"[LIFECYCLE] Goodbye complete -> {self._state.value}")
            return self._emit_state("sleep_locked")

    def enter_do_not_disturb(self, enabled: bool = True) -> Dict[str, Any]:
        db_store.set_setting("dnd_enabled", bool(enabled))
        with self._lock:
            if self._state == AssistantState.APPLICATION_SHUTDOWN:
                return self.get_snapshot()
            self._state = AssistantState.DO_NOT_DISTURB if enabled else AssistantState.WAKE_WORD_ONLY
            log_info(f"[LIFECYCLE] DND={enabled} -> {self._state.value}")
            return self._emit_state("dnd_toggled")

    def try_activate_from_wake_word(self, transcript: str = "") -> Tuple[bool, str]:
        """
        Validate & debounce wake word activation. Prevents duplicate rapid triggers
        and respects wake_word_enabled + DND + shutdown locks.
        """
        with self._lock:
            if self._state == AssistantState.APPLICATION_SHUTDOWN:
                return False, "application_shutdown"
            if not db_store.get_setting("wake_word_enabled", True):
                return False, "wake_word_disabled"
            if self._state == AssistantState.DO_NOT_DISTURB:
                return False, "do_not_disturb"

            now = time.monotonic()
            if self._state == AssistantState.GOODBYE_PROCESSING:
                return False, "goodbye_in_progress"
            if (now - self._last_wake_ts) < self._wake_debounce_sec:
                return False, "duplicate_wake_debounced"

            self._last_wake_ts = now
            was_sleeping = self._state != AssistantState.ACTIVE_CONVERSATION
            if was_sleeping:
                self._session_id = uuid.uuid4().hex[:8]
            self._state = AssistantState.ACTIVE_CONVERSATION
            self._last_activity_ts = now
            if was_sleeping:
                log_info(f"[LIFECYCLE] Wake word activated fresh session {self._session_id}")
                self._emit_state("wake_activated")
            return True, "activated"

    def activate_explicit_ui_session(self) -> Dict[str, Any]:
        """Allow explicit user text click or manual mic press in UI to reactivate conversation."""
        with self._lock:
            if self._state == AssistantState.APPLICATION_SHUTDOWN:
                return self.get_snapshot()
            if db_store.get_setting("dnd_enabled", False):
                db_store.set_setting("dnd_enabled", False)
            if self._state != AssistantState.ACTIVE_CONVERSATION:
                self._session_id = uuid.uuid4().hex[:8]
            self._state = AssistantState.ACTIVE_CONVERSATION
            self._last_activity_ts = time.monotonic()
            log_info(f"[LIFECYCLE] Explicit UI session activated ({self._session_id})")
            return self._emit_state("explicit_ui_activation")

    def can_process_command(self, input_source: str = "text", has_wake_word: bool = False) -> Tuple[bool, str]:
        """
        Enforce wake-word lock against passive background audio while allowing explicit UI
        or verified wake-word inputs cleanly.
        """
        with self._lock:
            self._check_timeout_locked()
            st = self._state
            if st == AssistantState.APPLICATION_SHUTDOWN:
                return False, "application_shutdown"

            if input_source == "voice_wake":
                # Caller already passed or should pass through try_activate_from_wake_word
                if st == AssistantState.DO_NOT_DISTURB:
                    return False, "do_not_disturb"
                if st != AssistantState.ACTIVE_CONVERSATION:
                    return self.try_activate_from_wake_word()
                self._last_activity_ts = time.monotonic()
                return True, "ok"

            if input_source == "voice_passive":
                if st != AssistantState.ACTIVE_CONVERSATION:
                    return False, f"locked:{st.value}"
                self._last_activity_ts = time.monotonic()
                return True, "ok"

            # Explicit text typed or manual mic click can wake from sleep if not shutdown
            if input_source == "text":
                if st in (AssistantState.WAKE_WORD_ONLY, AssistantState.GOODBYE_PROCESSING):
                    self._session_id = uuid.uuid4().hex[:8]
                    self._state = AssistantState.ACTIVE_CONVERSATION
                    self._emit_state("text_wake")
                elif st == AssistantState.DO_NOT_DISTURB:
                    self._last_activity_ts = time.monotonic()
                    return True, "dnd_silent_text"
                self._last_activity_ts = time.monotonic()
                return True, "ok"

            self._last_activity_ts = time.monotonic()
            return True, "ok"

    def begin_application_shutdown(self) -> Dict[str, Any]:
        with self._lock:
            self._state = AssistantState.APPLICATION_SHUTDOWN
            log_info("[LIFECYCLE] -> APPLICATION_SHUTDOWN")
            return self._emit_state("app_shutdown")

    # ---- Disturbance & Notification Guards ----

    def is_silent_mode(self) -> bool:
        with self._lock:
            self._check_timeout_locked()
            if db_store.get_setting("manual_mute", False):
                return True
            if db_store.is_quiet_hours_active():
                return True
            if db_store.get_setting("dnd_enabled", False):
                return True
            return self._state != AssistantState.ACTIVE_CONVERSATION

    def should_speak_tts(self, is_goodbye_farewell: bool = False) -> bool:
        with self._lock:
            if db_store.get_setting("manual_mute", False):
                return False
            if self._state == AssistantState.APPLICATION_SHUTDOWN:
                return False
            if self._state == AssistantState.DO_NOT_DISTURB or db_store.get_setting("dnd_enabled", False):
                return False
            if is_goodbye_farewell and self._state in (AssistantState.GOODBYE_PROCESSING, AssistantState.WAKE_WORD_ONLY):
                return not db_store.is_quiet_hours_active()
            if self._state != AssistantState.ACTIVE_CONVERSATION:
                return False
            return not db_store.is_quiet_hours_active()

    def should_speak_notification(self, kind: str = "general", critical: bool = False) -> bool:
        with self._lock:
            self._check_timeout_locked()
            if db_store.get_setting("manual_mute", False):
                return False
            if not db_store.get_setting("notification_sound_enabled", True):
                return False
            if db_store.is_quiet_hours_active():
                return False
            if self._state == AssistantState.APPLICATION_SHUTDOWN:
                return False
            if self._state == AssistantState.DO_NOT_DISTURB or db_store.get_setting("dnd_enabled", False):
                return False
            if kind == "whatsapp" and not db_store.get_setting("whatsapp_speak_incoming", True):
                return False
            if self._state != AssistantState.ACTIVE_CONVERSATION:
                # In sleep/wake-word-only mode: silent unless explicit reminder exception enabled
                return bool(
                    kind == "reminder"
                    and critical
                    and db_store.get_setting("allow_critical_reminders_during_sleep", False)
                )
            return True

    def should_emit_desktop_notification(self, kind: str = "general", critical: bool = False) -> bool:
        with self._lock:
            self._check_timeout_locked()
            if not db_store.get_setting("allow_desktop_notifications", True):
                return False
            if db_store.is_quiet_hours_active():
                return False
            if self._state in (AssistantState.DO_NOT_DISTURB, AssistantState.APPLICATION_SHUTDOWN) or db_store.get_setting("dnd_enabled", False):
                return False
            if self._state != AssistantState.ACTIVE_CONVERSATION:
                return bool(
                    kind == "reminder"
                    and critical
                    and db_store.get_setting("allow_critical_reminders_during_sleep", False)
                )
            return True


lifecycle = LifecycleManager()
