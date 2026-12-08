"""
BHUMI AI — Backend Avatar State Machine & Real-Time Event Bus

Maintains the authoritative runtime state across the 12 anime avatar states
(IDLE, LISTENING, THINKING, SPEAKING, HAPPY, SAD, ANGRY, JEALOUS, SLEEPING,
ERROR, SURPRISED, SHY) and dispatches structured events (`AVATAR_*`) over
WebSockets without relying on fake frontend timers.
"""

from enum import Enum
import threading
import time
from typing import Any, Callable, Dict, List, Optional


class AvatarState(str, Enum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    HAPPY = "HAPPY"
    SAD = "SAD"
    ANGRY = "ANGRY"
    JEALOUS = "JEALOUS"
    SLEEPING = "SLEEPING"
    ERROR = "ERROR"
    SURPRISED = "SURPRISED"
    SHY = "SHY"


_STATE_ALIASES: Dict[str, AvatarState] = {
    "ONLINE": AvatarState.IDLE,
    "READY": AvatarState.IDLE,
    "IDLE": AvatarState.IDLE,
    "LISTENING": AvatarState.LISTENING,
    "THINKING": AvatarState.THINKING,
    "PROCESSING": AvatarState.THINKING,
    "SPEAKING": AvatarState.SPEAKING,
    "HAPPY": AvatarState.HAPPY,
    "EXCITED": AvatarState.HAPPY,
    "SAD": AvatarState.SAD,
    "CONCERNED": AvatarState.SAD,
    "EMPATHETIC": AvatarState.SAD,
    "SUPPORTIVE": AvatarState.SAD,
    "ANGRY": AvatarState.ANGRY,
    "MOCK_ANGER": AvatarState.ANGRY,
    "JEALOUS": AvatarState.JEALOUS,
    "MILD_JEALOUSY": AvatarState.JEALOUS,
    "CUTE_SULK": AvatarState.JEALOUS,
    "SLEEPING": AvatarState.SLEEPING,
    "DND": AvatarState.SLEEPING,
    "WAKE_WORD_ONLY": AvatarState.SLEEPING,
    "GOODBYE_PROCESSING": AvatarState.SLEEPING,
    "APPLICATION_SHUTDOWN": AvatarState.SLEEPING,
    "ERROR": AvatarState.ERROR,
    "SURPRISED": AvatarState.SURPRISED,
    "CONFUSED": AvatarState.SURPRISED,
    "CURIOUS": AvatarState.SURPRISED,
    "SHY": AvatarState.SHY,
    "BLUSHING": AvatarState.SHY,
}


def normalize_avatar_state(raw: Any, default: AvatarState = AvatarState.IDLE) -> AvatarState:
    if isinstance(raw, AvatarState):
        return raw
    val = raw.value if isinstance(raw, Enum) else raw
    key = str(val or "").strip().upper().replace("-", "_").replace(" ", "_")
    if key.startswith("AVATARSTATE."):
        key = key.split(".", 1)[1]
    return _STATE_ALIASES.get(key, default)


def state_to_event_name(state: AvatarState) -> str:
    return f"AVATAR_{state.value}"


class AvatarStateManager:
    """Thread-safe coordinator emitting structured AVATAR_* events to UI & desktop shell."""

    def __init__(self):
        self._lock = threading.RLock()
        self._state: AvatarState = AvatarState.IDLE
        self._expression: str = "warm_smile"
        self._gesture: str = "idle"
        self._mood: str = "warm"
        self._subtitle: str = ""
        self._source: str = "system"
        self._error_message: str = ""
        self._mic_active: bool = False
        self._audio_active: bool = False
        self._seq: int = 0
        self._updated_at: float = time.time()
        self._listeners: List[Callable[[Dict[str, Any]], None]] = []

    def register_listener(self, cb: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            if cb not in self._listeners:
                self._listeners.append(cb)

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "type": "avatar_state",
                "state": self._state.value,
                "event": state_to_event_name(self._state),
                "expression": self._expression,
                "gesture": self._gesture,
                "mood": self._mood,
                "subtitle": self._subtitle,
                "source": self._source,
                "error_message": self._error_message,
                "mic_active": self._mic_active,
                "audio_active": self._audio_active,
                "seq": self._seq,
                "updated_at": self._updated_at,
            }

    def _emit_locked(self) -> Dict[str, Any]:
        self._seq += 1
        self._updated_at = time.time()
        snap = self.get_snapshot()
        listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb(snap)
            except Exception:
                pass
        return snap

    def set_state(
        self,
        raw_state: Any,
        *,
        expression: Optional[str] = None,
        gesture: Optional[str] = None,
        mood: Optional[str] = None,
        subtitle: Optional[str] = None,
        source: str = "backend",
        error_message: Optional[str] = None,
        mic_active: Optional[bool] = None,
        audio_active: Optional[bool] = None,
    ) -> Dict[str, Any]:
        target = normalize_avatar_state(raw_state)
        with self._lock:
            if mic_active is not None:
                self._mic_active = bool(mic_active)
            if audio_active is not None:
                self._audio_active = bool(audio_active)

            # Enforce strict honesty: never claim LISTENING without an active mic,
            # and never claim SPEAKING without active audio playback.
            if target == AvatarState.LISTENING and not self._mic_active:
                target = AvatarState.IDLE
            if target == AvatarState.SPEAKING and not self._audio_active:
                target = AvatarState.IDLE

            self._state = target
            self._source = source
            if expression is not None:
                self._expression = str(expression).strip().lower() or "warm_smile"
            elif target == AvatarState.SLEEPING:
                self._expression = "neutral"
            if gesture is not None:
                self._gesture = str(gesture).strip().lower() or "idle"
            elif target in (AvatarState.SLEEPING, AvatarState.ERROR):
                self._gesture = "idle"
            if mood is not None:
                self._mood = str(mood).strip().lower() or "warm"
            if subtitle is not None:
                self._subtitle = str(subtitle)[:320]
            if target == AvatarState.ERROR:
                self._error_message = str(error_message or "Service unavailable")
            elif error_message is not None:
                self._error_message = str(error_message)
            else:
                self._error_message = ""

            return self._emit_locked()

    def set_listening(self, active: bool, source: str = "mic") -> Dict[str, Any]:
        with self._lock:
            self._mic_active = bool(active)
            if active:
                return self.set_state(
                    AvatarState.LISTENING,
                    expression="curious",
                    mood="focused",
                    source=source,
                    mic_active=True,
                )
            if self._state == AvatarState.LISTENING:
                return self.set_state(
                    AvatarState.IDLE,
                    expression="warm_smile",
                    source=source,
                    mic_active=False,
                )
            return self.get_snapshot()

    def set_thinking(self, active: bool = True, query: str = "", source: str = "assistant") -> Dict[str, Any]:
        with self._lock:
            if active:
                return self.set_state(
                    AvatarState.THINKING,
                    expression="curious",
                    mood="focused",
                    subtitle="",
                    source=source,
                    mic_active=False,
                )
            return self.get_snapshot()

    def set_speaking(self, active: bool, subtitle: Optional[str] = None, expression: Optional[str] = None, source: str = "tts") -> Dict[str, Any]:
        with self._lock:
            self._audio_active = bool(active)
            if active:
                return self.set_state(
                    AvatarState.SPEAKING,
                    expression=expression or self._expression,
                    subtitle=subtitle,
                    source=source,
                    audio_active=True,
                )
            return self.set_state(
                AvatarState.IDLE,
                expression="warm_smile",
                source=source,
                audio_active=False,
            )

    def set_error(self, message: str, source: str = "system") -> Dict[str, Any]:
        return self.set_state(
            AvatarState.ERROR,
            expression="empathetic",
            mood="calm",
            subtitle=message,
            source=source,
            error_message=message,
            mic_active=False,
            audio_active=False,
        )

    def sync_from_lifecycle(self, lifecycle_snapshot: Dict[str, Any]) -> Dict[str, Any]:
        lc_state = str((lifecycle_snapshot or {}).get("state", "ACTIVE_CONVERSATION")).upper()
        reason = str((lifecycle_snapshot or {}).get("reason", "") or "lifecycle")
        with self._lock:
            if lc_state in ("WAKE_WORD_ONLY", "DO_NOT_DISTURB", "GOODBYE_PROCESSING", "APPLICATION_SHUTDOWN"):
                return self.set_state(
                    AvatarState.SLEEPING,
                    expression="neutral",
                    mood="calm",
                    source=f"lifecycle:{reason}",
                    mic_active=False,
                    audio_active=False,
                )
            if self._state == AvatarState.SLEEPING and lc_state == "ACTIVE_CONVERSATION":
                return self.set_state(
                    AvatarState.IDLE,
                    expression="warm_smile",
                    mood="warm",
                    source=f"lifecycle:{reason}",
                )
            return self.get_snapshot()


avatar_manager = AvatarStateManager()
