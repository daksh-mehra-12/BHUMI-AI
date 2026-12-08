import datetime
import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

from cryptography.fernet import Fernet, InvalidToken

_DB_LOCK = threading.RLock()
_DB_PATH: Optional[str] = None
_DATA_DIR: Optional[str] = None
_INITIALIZED_PATHS: set[str] = set()
_SETTINGS_CACHE: Dict[str, Dict[str, Any]] = {}


def _default_data_dir() -> str:
    env_db = os.getenv("BHUMI_DB_PATH", "").strip()
    if env_db:
        return os.path.dirname(os.path.abspath(env_db)) or os.getcwd()
    env_data = os.getenv("BHUMI_DATA_DIR", "").strip()
    if env_data:
        return os.path.abspath(env_data)
    if os.name == "nt":
        local_app_data = os.getenv("LOCALAPPDATA", "").strip()
        if local_app_data:
            return os.path.join(local_app_data, "BHUMI AI")
    return os.path.join(os.getcwd(), "data")


def _default_db_path() -> str:
    env_db = os.getenv("BHUMI_DB_PATH", "").strip()
    if env_db:
        return os.path.abspath(env_db)
    target = os.path.join(_default_data_dir(), "bhumi.db")
    legacy = os.path.join(os.getcwd(), "data", "bhumi.db")
    if os.path.exists(legacy) and not os.path.exists(target):
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(legacy, target)
        except Exception:
            pass
    return target


DEFAULT_SETTINGS: Dict[str, Any] = {
    "whatsapp_enabled": False,
    "whatsapp_speak_incoming": True,
    "whatsapp_auto_reply_enabled": False,
    "whatsapp_poll_interval_sec": 6,
    "whatsapp_cdp_url": os.getenv("WHATSAPP_CDP_URL", "http://127.0.0.1:9222"),
    "wake_word_enabled": True,
    "conversation_timeout_sec": 120,
    "quiet_hours_enabled": False,
    "quiet_hours_start": "23:00",
    "quiet_hours_end": "07:00",
    "notification_sound_enabled": True,
    "dnd_enabled": False,
    "allow_critical_reminders_during_sleep": False,
    "manual_mute": False,
    "start_in_standby": False,
    "idle_companion_enabled": False,
    "save_raw_media": False,
    "allow_desktop_notifications": True,
    "allow_screen_vision": True,
    "allow_camera_vision": True,
    "allow_desktop_automation": True,
    "allow_browser_automation": True,
    "allow_full_desktop_access": True,
    "log_retention_days": 7,
    "max_conversation_turns": 200,
    "ai_mode": "auto",
    "gemini_model": "gemini-flash-lite-latest",
    "ollama_host": os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434"),
    "ollama_model": "qwen2.5:3b",
    "voice_speed": 1.05,
    "voice_volume": 1.0,
    "voice_pitch_hz": 12,
    "voice_name": "hi-IN-SwaraNeural",
    "vad_energy_threshold": 140,
    "avatar_plugin": "bhumi-holo-avatar",
    "priority_checkin_enabled": True,
    "priority_checkin_interval_min": 90,
    "personality_intensity": "playfully_jealous",
    "jealousy_enabled": True,
    "missed_reminder_policy": "deliver",
    "reminder_followup_enabled": True,
    "reminder_followup_interval_min": 20,
    "windows_autostart_enabled": False,
    "companion_always_on_top": True,
    "companion_transparent_bg": True,
    "companion_transparency": 0.96,
    "companion_click_through": False,
    "companion_compact_mode": False,
    "companion_size": 1.0,
    "animation_quality": "balanced",
    "companion_subtitles": True,
    "companion_x": -1,
    "companion_y": -1,
    "companion_width": 380,
    "companion_height": 540,
    "expression_intensity": 1.0,
    "jealousy_intensity": 0.85,
    "wake_word": "Bhumi",
    "wake_word_sensitivity": 0.68,
    "vad_sensitivity": 0.65,
    "vad_pause_tolerance_ms": 1150,
    "noise_reduction_enabled": True,
    "echo_cancellation_enabled": True,
    "barge_in_enabled": True,
    "mic_device_index": -1,
    "speech_recognition_engine": "auto",
    "recognition_model": "base",
    "speech_language": "auto",
    "recognition_timeout_sec": 10,
    "avatar_outfit": "cardigan",
    "environment_theme": "studio",
    "ui_default_mode": "immersive",
    "ambient_music_enabled": False,
    "proactive_enabled": True,
    "proactive_cooldown_min": 30,
    "proactive_daily_max": 6,
    "proactive_busy_mode": False,
    "proactive_categories": {"reminders": True, "tasks": True, "study": True, "projects": True},
}

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS user_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT '',
    is_encrypted INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    phone TEXT DEFAULT '',
    aliases_json TEXT DEFAULT '[]',
    whatsapp_title TEXT DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 0,
    muted INTEGER NOT NULL DEFAULT 0,
    allow_read INTEGER NOT NULL DEFAULT 1,
    notes TEXT DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL DEFAULT 'default',
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'text',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conv_session ON conversation_turns(session_id);

CREATE TABLE IF NOT EXISTS memory_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'fact',
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    importance INTEGER NOT NULL DEFAULT 3,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    completed INTEGER NOT NULL DEFAULT 0,
    priority TEXT NOT NULL DEFAULT 'normal',
    due_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    tag TEXT NOT NULL DEFAULT 'general',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task TEXT NOT NULL,
    trigger_at TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    recurrence TEXT NOT NULL DEFAULT 'none',
    recurrence_interval INTEGER NOT NULL DEFAULT 0,
    delivery_pref TEXT NOT NULL DEFAULT 'both',
    category TEXT NOT NULL DEFAULT 'general',
    is_critical INTEGER NOT NULL DEFAULT 0,
    followup_state TEXT NOT NULL DEFAULT 'none',
    followup_count INTEGER NOT NULL DEFAULT 0,
    next_followup_at TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    snooze_minutes INTEGER NOT NULL DEFAULT 5,
    fired_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rem_status ON reminders(status);
CREATE INDEX IF NOT EXISTS idx_rem_trig ON reminders(status, trigger_at);

CREATE TABLE IF NOT EXISTS reminder_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reminder_id INTEGER,
    task TEXT NOT NULL,
    event_type TEXT NOT NULL,
    details TEXT DEFAULT '',
    delivered_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS priority_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    priority_level TEXT NOT NULL DEFAULT 'MEDIUM',
    status TEXT NOT NULL DEFAULT 'NOT_STARTED',
    progress_pct INTEGER NOT NULL DEFAULT 0,
    order_index INTEGER NOT NULL DEFAULT 0,
    estimated_minutes INTEGER NOT NULL DEFAULT 0,
    category TEXT NOT NULL DEFAULT 'general',
    depends_on_id INTEGER,
    deadline_at TEXT,
    task_date TEXT NOT NULL,
    last_checkin_at TEXT,
    checkin_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_prio_date ON priority_tasks(task_date);

CREATE TABLE IF NOT EXISTS priority_checkin_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER,
    task_title TEXT NOT NULL,
    prompt_text TEXT NOT NULL,
    user_reply TEXT DEFAULT '',
    progress_before INTEGER NOT NULL DEFAULT 0,
    progress_after INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS research_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query TEXT NOT NULL,
    summary TEXT NOT NULL,
    sources_json TEXT DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS followups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contact TEXT NOT NULL,
    source_msg_id INTEGER,
    summary TEXT NOT NULL,
    suggested_due TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'suggested',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS whatsapp_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    msg_hash TEXT UNIQUE NOT NULL,
    chat_title TEXT NOT NULL,
    sender TEXT NOT NULL,
    direction TEXT NOT NULL DEFAULT 'incoming',
    body TEXT NOT NULL,
    msg_timestamp TEXT DEFAULT '',
    is_unread INTEGER NOT NULL DEFAULT 1,
    announced INTEGER NOT NULL DEFAULT 0,
    message_type TEXT NOT NULL DEFAULT 'text',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wa_chat ON whatsapp_messages(chat_title);

CREATE TABLE IF NOT EXISTS whatsapp_scheduled_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient TEXT NOT NULL,
    message TEXT NOT NULL,
    send_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    sent_at TEXT
);

CREATE TABLE IF NOT EXISTS whatsapp_auto_reply_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_filter TEXT NOT NULL,
    keyword_pattern TEXT DEFAULT '',
    reply_text TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    cooldown_minutes INTEGER NOT NULL DEFAULT 30,
    last_triggered_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_actions (
    token TEXT PRIMARY KEY,
    action_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    summary TEXT DEFAULT '',
    expires_at TEXT NOT NULL,
    consumed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS proactive_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    source_type TEXT DEFAULT 'proactive_engine',
    source_id INTEGER,
    day_ist TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'sent',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_proactive_day ON proactive_logs(day_ist, category);

CREATE TABLE IF NOT EXISTS command_stats (
    command_key TEXT PRIMARY KEY,
    display_text TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'general',
    run_count INTEGER NOT NULL DEFAULT 1,
    last_used_at TEXT NOT NULL
);
"""


def _now_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def _get_secret_key_path() -> str:
    data_dir = _DATA_DIR or _default_data_dir()
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, ".secret.key")


def _get_fernet() -> Fernet:
    env_key = os.getenv("BHUMI_SECRET_KEY", "").strip()
    if env_key:
        try:
            return Fernet(env_key.encode("utf-8"))
        except Exception:
            pass
    key_path = _get_secret_key_path()
    if os.path.exists(key_path):
        with open(key_path, "rb") as f:
            key = f.read().strip()
        return Fernet(key)
    key = Fernet.generate_key()
    with open(key_path, "wb") as f:
        f.write(key)
    return Fernet(key)


def encrypt_secret(plain: str) -> str:
    return _get_fernet().encrypt(plain.encode("utf-8")).decode("utf-8")


def decrypt_secret(token: str) -> str:
    try:
        return _get_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        return ""


def get_db_path() -> str:
    global _DB_PATH
    if _DB_PATH is None:
        init_db()
    return _DB_PATH  # type: ignore


def get_data_dir() -> str:
    global _DATA_DIR
    if _DATA_DIR is None:
        init_db()
    return _DATA_DIR  # type: ignore


def init_db(db_path: Optional[str] = None) -> str:
    """Initialize SQLite schema cleanly using Python stdlib sqlite3 with fast-path path caching."""
    global _DB_PATH, _DATA_DIR
    with _DB_LOCK:
        target = os.path.abspath(db_path) if db_path else _default_db_path()
        if db_path is None and _DB_PATH == target and target in _INITIALIZED_PATHS and os.path.exists(target):
            return target
        if db_path is not None and target in _INITIALIZED_PATHS and os.path.exists(target):
            _DB_PATH = target
            _DATA_DIR = os.path.dirname(target) or os.getcwd()
            return target

        _DB_PATH = target
        _DATA_DIR = os.path.dirname(target) or os.getcwd()
        os.makedirs(_DATA_DIR, exist_ok=True)
        os.makedirs(os.path.join(_DATA_DIR, "backups"), exist_ok=True)

        conn = sqlite3.connect(target, timeout=15.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA temp_store=MEMORY;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.executescript(_SCHEMA_SQL)
            # Safe additive schema migration for pre-existing databases
            rem_cols = {r[1] for r in conn.execute("PRAGMA table_info(reminders)").fetchall()}
            for col_def in (
                ("title", "TEXT DEFAULT ''"),
                ("description", "TEXT DEFAULT ''"),
                ("priority", "TEXT NOT NULL DEFAULT 'normal'"),
                ("timezone", "TEXT NOT NULL DEFAULT 'Asia/Kolkata'"),
                ("recurrence", "TEXT NOT NULL DEFAULT 'none'"),
                ("recurrence_interval", "INTEGER NOT NULL DEFAULT 0"),
                ("delivery_pref", "TEXT NOT NULL DEFAULT 'both'"),
                ("category", "TEXT NOT NULL DEFAULT 'general'"),
                ("is_critical", "INTEGER NOT NULL DEFAULT 0"),
                ("followup_state", "TEXT NOT NULL DEFAULT 'none'"),
                ("followup_count", "INTEGER NOT NULL DEFAULT 0"),
                ("next_followup_at", "TEXT"),
                ("last_notified_at", "TEXT"),
                ("completed_at", "TEXT"),
            ):
                if col_def[0] not in rem_cols:
                    conn.execute(f"ALTER TABLE reminders ADD COLUMN {col_def[0]} {col_def[1]}")
            prio_cols = {r[1] for r in conn.execute("PRAGMA table_info(priority_tasks)").fetchall()}
            for col_def in (
                ("estimated_minutes", "INTEGER NOT NULL DEFAULT 0"),
                ("category", "TEXT NOT NULL DEFAULT 'general'"),
                ("depends_on_id", "INTEGER"),
            ):
                if col_def[0] not in prio_cols:
                    conn.execute(f"ALTER TABLE priority_tasks ADD COLUMN {col_def[0]} {col_def[1]}")
            conn.commit()
        finally:
            conn.close()
        _INITIALIZED_PATHS.add(target)
        _SETTINGS_CACHE.pop(target, None)
        _seed_default_settings()
        return target


@contextmanager
def get_conn():
    db_path = get_db_path()
    with _DB_LOCK:
        conn = sqlite3.connect(db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA synchronous=NORMAL;")
        try:
            yield conn
            if conn.in_transaction:
                conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()


def _seed_default_settings() -> None:
    now = _now_iso()
    db_path = get_db_path()
    with get_conn() as c:
        for k, v in DEFAULT_SETTINGS.items():
            c.execute(
                "INSERT OR IGNORE INTO user_settings(key, value, is_encrypted, updated_at) VALUES (?, ?, 0, ?)",
                (k, json.dumps(v), now),
            )
    _SETTINGS_CACHE.pop(db_path, None)


def get_setting(key: str, default: Any = None) -> Any:
    db_path = get_db_path()
    with _DB_LOCK:
        cache = _SETTINGS_CACHE.setdefault(db_path, {})
        if key in cache:
            val = cache[key]
            return DEFAULT_SETTINGS.get(key, default) if val is None else val
    with get_conn() as c:
        row = c.execute("SELECT value, is_encrypted FROM user_settings WHERE key = ?", (key,)).fetchone()
        if not row:
            res = DEFAULT_SETTINGS.get(key, default)
            if key in DEFAULT_SETTINGS:
                with _DB_LOCK:
                    _SETTINGS_CACHE.setdefault(db_path, {})[key] = res
            return res
        if row["is_encrypted"]:
            val = decrypt_secret(row["value"]) or default
            with _DB_LOCK:
                _SETTINGS_CACHE.setdefault(db_path, {})[key] = val
            return val
        try:
            val = json.loads(row["value"])
        except Exception:
            val = row["value"]
        with _DB_LOCK:
            _SETTINGS_CACHE.setdefault(db_path, {})[key] = val
        return val


def set_setting(key: str, value: Any, encrypted: bool = False) -> None:
    stored = encrypt_secret(str(value)) if encrypted else json.dumps(value)
    now = _now_iso()
    db_path = get_db_path()
    with get_conn() as c:
        c.execute(
            """
            INSERT INTO user_settings(key, value, is_encrypted, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value, is_encrypted=excluded.is_encrypted, updated_at=excluded.updated_at
            """,
            (key, stored, 1 if encrypted else 0, now),
        )
        _SETTINGS_CACHE.setdefault(db_path, {})[key] = value


def get_all_public_settings() -> Dict[str, Any]:
    with get_conn() as c:
        rows = c.execute("SELECT key, value, is_encrypted FROM user_settings").fetchall()
    out: Dict[str, Any] = dict(DEFAULT_SETTINGS)
    for row in rows:
        if row["is_encrypted"]:
            out[row["key"]] = "[ENCRYPTED]"
        else:
            try:
                out[row["key"]] = json.loads(row["value"])
            except Exception:
                out[row["key"]] = row["value"]
    return out


def is_quiet_hours_active(now: Optional[datetime.datetime] = None) -> bool:
    if not get_setting("quiet_hours_enabled", False):
        return False
    now = now or datetime.datetime.now()
    start_str = str(get_setting("quiet_hours_start", "23:00"))
    end_str = str(get_setting("quiet_hours_end", "07:00"))
    try:
        sh, sm = [int(x) for x in start_str.split(":")]
        eh, em = [int(x) for x in end_str.split(":")]
    except Exception:
        return False
    cur_m = now.hour * 60 + now.minute
    start_m = sh * 60 + sm
    end_m = eh * 60 + em
    if start_m <= end_m:
        return start_m <= cur_m < end_m
    return cur_m >= start_m or cur_m < end_m


def migrate_legacy_flat_files() -> Dict[str, int]:
    """Import existing todo.json and notes.txt once into SQLite without deleting originals."""
    if get_setting("_migrated_legacy_v1", False):
        return {"todos": 0, "notes": 0}
    imported_todos = 0
    imported_notes = 0
    now = _now_iso()

    todo_file = os.path.join(os.getcwd(), "todo.json")
    if os.path.exists(todo_file) and os.path.getsize(todo_file) > 2:
        try:
            with open(todo_file, "r", encoding="utf-8") as f:
                items = json.load(f)
            if isinstance(items, list) and items:
                with get_conn() as c:
                    cnt = c.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
                    if cnt == 0:
                        for item in items:
                            if isinstance(item, dict) and item.get("task"):
                                c.execute(
                                    "INSERT INTO tasks(title, completed, priority, created_at) VALUES (?, ?, 'normal', ?)",
                                    (str(item["task"])[:400], 1 if item.get("completed") else 0, now),
                                )
                                imported_todos += 1
        except Exception:
            pass

    notes_file = os.path.join(os.getcwd(), "notes.txt")
    if os.path.exists(notes_file) and os.path.getsize(notes_file) > 0:
        try:
            with open(notes_file, "r", encoding="utf-8") as f:
                lines = [ln.strip() for ln in f.readlines() if ln.strip()]
            if lines:
                with get_conn() as c:
                    cnt = c.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
                    if cnt == 0:
                        for ln in lines:
                            c.execute(
                                "INSERT INTO notes(content, tag, created_at) VALUES (?, 'migrated', ?)",
                                (ln, now),
                            )
                            imported_notes += 1
        except Exception:
            pass

    set_setting("_migrated_legacy_v1", True)
    return {"todos": imported_todos, "notes": imported_notes}


# ---- Tasks, Notes & Reminders ----

def list_tasks() -> List[Dict[str, Any]]:
    with get_conn() as c:
        rows = c.execute("SELECT id, title, completed, priority, due_at, created_at FROM tasks ORDER BY completed ASC, id ASC").fetchall()
    return [
        {
            "id": r["id"],
            "task": r["title"],
            "completed": bool(r["completed"]),
            "priority": r["priority"],
            "due_at": r["due_at"],
            "created_at": (r["created_at"] or "")[:16].replace("T", " "),
        }
        for r in rows
    ]


def replace_tasks(todos: List[Dict[str, Any]]) -> None:
    now = _now_iso()
    with get_conn() as c:
        c.execute("DELETE FROM tasks")
        for item in todos:
            if isinstance(item, dict) and item.get("task"):
                c.execute(
                    "INSERT INTO tasks(title, completed, priority, created_at) VALUES (?, ?, ?, ?)",
                    (str(item["task"])[:400], 1 if item.get("completed") else 0, str(item.get("priority", "normal")), now),
                )


def create_task(title: str) -> Dict[str, Any]:
    now = _now_iso()
    with get_conn() as c:
        cur = c.execute(
            "INSERT INTO tasks(title, completed, priority, created_at) VALUES (?, 0, 'normal', ?)",
            (title[:400], now),
        )
        tid = cur.lastrowid
    return {"id": tid, "task": title[:400], "completed": False, "created_at": now[:16].replace("T", " ")}


def toggle_task(item_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as c:
        row = c.execute("SELECT id, title, completed FROM tasks WHERE id = ?", (int(item_id),)).fetchone()
        if not row:
            return None
        new_val = 0 if row["completed"] else 1
        c.execute("UPDATE tasks SET completed = ? WHERE id = ?", (new_val, int(item_id)))
        return {"id": row["id"], "task": row["title"], "completed": bool(new_val)}


def delete_task_by_query(item_to_remove: str, todos_snapshot: List[Dict[str, Any]]) -> Optional[str]:
    with get_conn() as c:
        if item_to_remove.isdigit():
            num = int(item_to_remove)
            row = c.execute("SELECT id, title FROM tasks WHERE id = ?", (num,)).fetchone()
            if not row and 1 <= num <= len(todos_snapshot):
                row = c.execute("SELECT id, title FROM tasks WHERE id = ?", (todos_snapshot[num - 1]["id"],)).fetchone()
            if row:
                c.execute("DELETE FROM tasks WHERE id = ?", (row["id"],))
                return row["title"]
        else:
            row = c.execute("SELECT id, title FROM tasks WHERE LOWER(title) LIKE ? LIMIT 1", (f"%{item_to_remove.lower()}%",)).fetchone()
            if row:
                c.execute("DELETE FROM tasks WHERE id = ?", (row["id"],))
                return row["title"]
    return None


def add_note_record(content: str, tag: str = "general") -> int:
    now = _now_iso()
    with get_conn() as c:
        cur = c.execute("INSERT INTO notes(content, tag, created_at) VALUES (?, ?, ?)", (content, tag, now))
        return int(cur.lastrowid)


def list_note_records() -> List[Dict[str, Any]]:
    with get_conn() as c:
        rows = c.execute("SELECT id, content, tag, created_at FROM notes ORDER BY id ASC").fetchall()
    return [dict(r) for r in rows]


def clear_note_records() -> None:
    with get_conn() as c:
        c.execute("DELETE FROM notes")


def add_reminder(
    task: str,
    trigger_at: datetime.datetime,
    status: str = "pending",
    timezone: str = "Asia/Kolkata",
    recurrence: str = "none",
    recurrence_interval: int = 0,
    delivery_pref: str = "both",
    category: str = "general",
    is_critical: bool = False,
    title: Optional[str] = None,
    description: str = "",
    priority: Optional[str] = None,
) -> int:
    now = _now_iso()
    eff_title = (title or task).strip()[:160]
    eff_prio = priority or ("critical" if is_critical else "normal")
    with get_conn() as c:
        cur = c.execute(
            """
            INSERT INTO reminders(title, task, description, priority, trigger_at, timezone, recurrence, recurrence_interval, delivery_pref, category, is_critical, followup_state, followup_count, status, snooze_minutes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'none', 0, ?, 5, ?)
            """,
            (
                eff_title,
                task[:400],
                (description or "")[:600],
                eff_prio,
                trigger_at.isoformat(),
                timezone,
                recurrence,
                int(recurrence_interval),
                delivery_pref,
                (category or "general").strip()[:60],
                1 if is_critical else 0,
                status,
                now,
            ),
        )
        rid = int(cur.lastrowid)
        c.execute(
            "INSERT INTO reminder_history(reminder_id, task, event_type, details, delivered_at) VALUES (?, ?, 'created', ?, ?)",
            (rid, task[:400], f"trigger_at={trigger_at.isoformat()} recurrence={recurrence} critical={bool(is_critical)}", now),
        )
        return rid


def log_reminder_event(reminder_id: int, task: str, event_type: str, details: str = "") -> None:
    with get_conn() as c:
        c.execute(
            "INSERT INTO reminder_history(reminder_id, task, event_type, details, delivered_at) VALUES (?, ?, ?, ?, ?)",
            (int(reminder_id), (task or "")[:400], event_type, details[:300], _now_iso()),
        )


def set_reminder_followup_state(
    reminder_id: int,
    followup_state: str,
    next_followup_at: Optional[datetime.datetime] = None,
    increment_count: bool = False,
) -> Optional[Dict[str, Any]]:
    with get_conn() as c:
        row = c.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
        if not row:
            return None
        new_cnt = int(row["followup_count"] or 0) + (1 if increment_count else 0)
        nxt_iso = next_followup_at.isoformat() if next_followup_at else None
        c.execute(
            "UPDATE reminders SET followup_state = ?, next_followup_at = ?, followup_count = ? WHERE id = ?",
            (followup_state, nxt_iso, new_cnt, int(reminder_id)),
        )
        return dict(c.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone())


def get_active_reminder_followup() -> Optional[Dict[str, Any]]:
    with get_conn() as c:
        row = c.execute(
            """
            SELECT * FROM reminders
            WHERE status NOT IN ('completed', 'dismissed')
              AND followup_state IN ('awaiting_reply', 'needs_snooze_duration', 'follow_up_due')
            ORDER BY COALESCE(fired_at, trigger_at) DESC, id DESC LIMIT 1
            """
        ).fetchone()
    return dict(row) if row else None


def get_due_followup_reminders(now_dt: Optional[datetime.datetime] = None) -> List[Dict[str, Any]]:
    now_iso = (now_dt or datetime.datetime.now()).isoformat()
    with get_conn() as c:
        rows = c.execute(
            """
            SELECT * FROM reminders
            WHERE status IN ('triggered', 'pending')
              AND followup_state IN ('awaiting_reply', 'follow_up_due')
              AND next_followup_at IS NOT NULL AND next_followup_at <= ?
            ORDER BY next_followup_at ASC
            """,
            (now_iso,),
        ).fetchall()
    return [dict(r) for r in rows]


def search_reminders_db(
    query_text: Optional[str] = None,
    date_prefix: Optional[str] = None,
    category: Optional[str] = None,
    status_filter: Optional[str] = None,
) -> List[Dict[str, Any]]:
    clauses = []
    params: List[Any] = []
    if status_filter:
        clauses.append("status = ?")
        params.append(status_filter)
    if date_prefix:
        clauses.append("trigger_at LIKE ?")
        params.append(f"{date_prefix}%")
    if category:
        clauses.append("LOWER(category) = LOWER(?)")
        params.append(category.strip())
    if query_text:
        clauses.append("LOWER(task) LIKE ?")
        params.append(f"%{query_text.strip().lower()}%")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_conn() as c:
        rows = c.execute(f"SELECT * FROM reminders {where} ORDER BY trigger_at ASC", tuple(params)).fetchall()
    return [dict(r) for r in rows]


def get_pending_reminders() -> List[Dict[str, Any]]:
    with get_conn() as c:
        rows = c.execute("SELECT * FROM reminders WHERE status = 'pending' ORDER BY trigger_at ASC").fetchall()
    return [dict(r) for r in rows]


def _compute_next_recurrence(cur_iso: str, recurrence: str, interval: int) -> Optional[datetime.datetime]:
    dt = datetime.datetime.fromisoformat(cur_iso)
    now = datetime.datetime.now(dt.tzinfo) if dt.tzinfo else datetime.datetime.now()
    if recurrence == "daily":
        nxt = dt + datetime.timedelta(days=1)
        while nxt <= now:
            nxt += datetime.timedelta(days=1)
        return nxt
    if recurrence == "weekly":
        nxt = dt + datetime.timedelta(days=7)
        while nxt <= now:
            nxt += datetime.timedelta(days=7)
        return nxt
    if recurrence == "interval_minutes" and interval > 0:
        return now + datetime.timedelta(minutes=interval)
    return None


def mark_reminder_triggered_if_pending(reminder_id: int) -> Optional[Dict[str, Any]]:
    now = _now_iso()
    with get_conn() as c:
        row = c.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
        if not row or row["status"] != "pending":
            return None
        row_d = dict(row)
        nxt = _compute_next_recurrence(row_d["trigger_at"], row_d.get("recurrence", "none"), int(row_d.get("recurrence_interval") or 0))
        if nxt is not None:
            c.execute("UPDATE reminders SET trigger_at = ?, fired_at = ?, last_notified_at = ?, status = 'pending' WHERE id = ?", (nxt.isoformat(), now, now, int(reminder_id)))
            row_d["next_trigger_at"] = nxt.isoformat()
        else:
            c.execute("UPDATE reminders SET status = 'triggered', fired_at = ?, last_notified_at = ? WHERE id = ?", (now, now, int(reminder_id)))
        c.execute(
            "INSERT INTO reminder_history(reminder_id, task, event_type, details, delivered_at) VALUES (?, ?, 'triggered', ?, ?)",
            (int(reminder_id), row_d["task"], f"recurrence={row_d.get('recurrence', 'none')}", now),
        )
        return row_d


def edit_reminder_db(reminder_id: int, task: Optional[str] = None, trigger_at: Optional[datetime.datetime] = None, recurrence: Optional[str] = None) -> Optional[Dict[str, Any]]:
    with get_conn() as c:
        row = c.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
        if not row:
            return None
        new_task = task.strip()[:400] if task else row["task"]
        new_trig = trigger_at.isoformat() if trigger_at else row["trigger_at"]
        new_rec = recurrence if recurrence is not None else row["recurrence"]
        c.execute("UPDATE reminders SET task = ?, trigger_at = ?, recurrence = ?, status = 'pending' WHERE id = ?", (new_task, new_trig, new_rec, int(reminder_id)))
        updated = c.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
        return dict(updated)


def delete_reminder_db(reminder_id: int) -> bool:
    with get_conn() as c:
        cur = c.execute("DELETE FROM reminders WHERE id = ?", (int(reminder_id),))
        return cur.rowcount > 0


def list_reminder_history(limit: int = 30) -> List[Dict[str, Any]]:
    with get_conn() as c:
        rows = c.execute("SELECT * FROM reminder_history ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [dict(r) for r in rows]


def list_reminders_db(status_filter: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn() as c:
        if status_filter:
            rows = c.execute("SELECT * FROM reminders WHERE status = ? ORDER BY trigger_at ASC", (status_filter,)).fetchall()
        else:
            rows = c.execute("SELECT * FROM reminders ORDER BY trigger_at ASC").fetchall()
    return [dict(r) for r in rows]


def snooze_reminder_db(reminder_id: int, new_time: datetime.datetime, minutes: int) -> Optional[str]:
    with get_conn() as c:
        row = c.execute("SELECT task FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
        if not row:
            return None
        c.execute(
            "UPDATE reminders SET trigger_at = ?, status = 'pending', snooze_minutes = ?, followup_state = 'none', next_followup_at = NULL WHERE id = ?",
            (new_time.isoformat(), int(minutes), int(reminder_id)),
        )
        c.execute(
            "INSERT INTO reminder_history(reminder_id, task, event_type, details, delivered_at) VALUES (?, ?, 'snoozed', ?, ?)",
            (int(reminder_id), row["task"], f"minutes={minutes} next={new_time.isoformat()}", _now_iso()),
        )
        return row["task"]


def update_reminder_status_db(reminder_id: int, new_status: str) -> bool:
    with get_conn() as c:
        row = c.execute("SELECT task FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
        if not row:
            return False
        now_iso = _now_iso()
        comp_at = now_iso if new_status == "completed" else None
        cur = c.execute(
            "UPDATE reminders SET status = ?, followup_state = 'none', next_followup_at = NULL, completed_at = COALESCE(?, completed_at) WHERE id = ?",
            (new_status, comp_at, int(reminder_id)),
        )
        c.execute(
            "INSERT INTO reminder_history(reminder_id, task, event_type, details, delivered_at) VALUES (?, ?, ?, '', ?)",
            (int(reminder_id), row["task"], new_status, now_iso),
        )
        return cur.rowcount > 0


# ---- Priority Task Manager Helpers ----

def add_priority_task(
    title: str,
    priority_level: str = "MEDIUM",
    task_date: Optional[str] = None,
    deadline_at: Optional[str] = None,
    order_index: Optional[int] = None,
    estimated_minutes: int = 0,
    category: str = "general",
    depends_on_id: Optional[int] = None,
) -> Dict[str, Any]:
    now = _now_iso()
    t_date = task_date or datetime.date.today().isoformat()
    lvl = priority_level.upper() if priority_level.upper() in ("CRITICAL", "HIGH", "MEDIUM", "LOW") else "MEDIUM"
    with get_conn() as c:
        if order_index is None:
            mx = c.execute("SELECT COALESCE(MAX(order_index), 0) FROM priority_tasks WHERE task_date = ?", (t_date,)).fetchone()[0]
            order_index = int(mx) + 1
        cur = c.execute(
            """
            INSERT INTO priority_tasks(title, priority_level, status, progress_pct, order_index, estimated_minutes, category, depends_on_id, deadline_at, task_date, created_at, updated_at)
            VALUES (?, ?, 'NOT_STARTED', 0, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                title.strip()[:300],
                lvl,
                int(order_index),
                max(0, int(estimated_minutes or 0)),
                (category or "general").strip()[:60],
                int(depends_on_id) if depends_on_id else None,
                deadline_at,
                t_date,
                now,
                now,
            ),
        )
        row = c.execute("SELECT * FROM priority_tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def list_priority_tasks(task_date: Optional[str] = None, include_all: bool = False) -> List[Dict[str, Any]]:
    prio_rank = "CASE priority_level WHEN 'CRITICAL' THEN 0 WHEN 'HIGH' THEN 1 WHEN 'MEDIUM' THEN 2 ELSE 3 END"
    with get_conn() as c:
        if include_all:
            rows = c.execute(f"SELECT * FROM priority_tasks ORDER BY task_date DESC, {prio_rank}, order_index ASC").fetchall()
        else:
            t_date = task_date or datetime.date.today().isoformat()
            rows = c.execute(
                f"SELECT * FROM priority_tasks WHERE task_date = ? ORDER BY {prio_rank}, order_index ASC, id ASC",
                (t_date,),
            ).fetchall()
    return [dict(r) for r in rows]


def update_priority_task(
    task_id: int,
    status: Optional[str] = None,
    progress_pct: Optional[int] = None,
    priority_level: Optional[str] = None,
    deadline_at: Optional[str] = None,
    title: Optional[str] = None,
    estimated_minutes: Optional[int] = None,
    category: Optional[str] = None,
    depends_on_id: Optional[int] = None,
    order_index: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    now = _now_iso()
    with get_conn() as c:
        row = c.execute("SELECT * FROM priority_tasks WHERE id = ?", (int(task_id),)).fetchone()
        if not row:
            return None
        r = dict(row)
        new_status = status if status in ("NOT_STARTED", "IN_PROGRESS", "PARTIALLY_COMPLETED", "COMPLETED", "BLOCKED", "CANCELLED") else r["status"]
        new_pct = max(0, min(100, int(progress_pct))) if progress_pct is not None else r["progress_pct"]
        if new_status == "COMPLETED" and progress_pct is None:
            new_pct = 100
        elif new_status == "NOT_STARTED" and progress_pct is None:
            new_pct = 0
        elif new_pct == 100 and status is None:
            new_status = "COMPLETED"
        elif 0 < new_pct < 100 and status is None and r["status"] in ("NOT_STARTED", "COMPLETED"):
            new_status = "PARTIALLY_COMPLETED"
        new_lvl = priority_level.upper() if priority_level and priority_level.upper() in ("CRITICAL", "HIGH", "MEDIUM", "LOW") else r["priority_level"]
        new_dl = deadline_at if deadline_at is not None else r["deadline_at"]
        new_title = title.strip()[:300] if title else r["title"]
        new_est = max(0, int(estimated_minutes)) if estimated_minutes is not None else int(r.get("estimated_minutes") or 0)
        new_cat = category.strip()[:60] if category else str(r.get("category") or "general")
        new_dep = int(depends_on_id) if depends_on_id is not None else r.get("depends_on_id")
        new_ord = int(order_index) if order_index is not None else int(r.get("order_index") or 0)
        c.execute(
            """
            UPDATE priority_tasks
            SET title = ?, priority_level = ?, status = ?, progress_pct = ?, deadline_at = ?,
                estimated_minutes = ?, category = ?, depends_on_id = ?, order_index = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_title, new_lvl, new_status, int(new_pct), new_dl, new_est, new_cat, new_dep, new_ord, now, int(task_id)),
        )
        updated = c.execute("SELECT * FROM priority_tasks WHERE id = ?", (int(task_id),)).fetchone()
        return dict(updated)


def reorder_priority_tasks(ordered_ids: List[int]) -> List[Dict[str, Any]]:
    now = _now_iso()
    with get_conn() as c:
        for idx, tid in enumerate(ordered_ids, start=1):
            c.execute("UPDATE priority_tasks SET order_index = ?, updated_at = ? WHERE id = ?", (idx, now, int(tid)))
    return list_priority_tasks()


def get_priority_tasks_range(start_date_iso: str, end_date_iso: str) -> List[Dict[str, Any]]:
    with get_conn() as c:
        rows = c.execute(
            "SELECT * FROM priority_tasks WHERE task_date >= ? AND task_date <= ? ORDER BY task_date DESC, order_index ASC",
            (start_date_iso, end_date_iso),
        ).fetchall()
    return [dict(r) for r in rows]


def log_priority_checkin(
    task_id: Optional[int],
    task_title: str,
    prompt_text: str,
    user_reply: str = "",
    progress_before: int = 0,
    progress_after: int = 0,
) -> Dict[str, Any]:
    now = _now_iso()
    with get_conn() as c:
        cur = c.execute(
            """
            INSERT INTO priority_checkin_history(task_id, task_title, prompt_text, user_reply, progress_before, progress_after, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (task_id, task_title[:300], prompt_text[:500], user_reply[:500], int(progress_before), int(progress_after), now),
        )
        row = c.execute("SELECT * FROM priority_checkin_history WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def list_priority_checkin_history(limit: int = 25) -> List[Dict[str, Any]]:
    with get_conn() as c:
        rows = c.execute("SELECT * FROM priority_checkin_history ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [dict(r) for r in rows]


def mark_priority_checkin(task_id: int) -> None:
    with get_conn() as c:
        c.execute(
            "UPDATE priority_tasks SET last_checkin_at = ?, checkin_count = checkin_count + 1 WHERE id = ?",
            (_now_iso(), int(task_id)),
        )


def delete_priority_task(task_id: int) -> bool:
    with get_conn() as c:
        cur = c.execute("DELETE FROM priority_tasks WHERE id = ?", (int(task_id),))
        return cur.rowcount > 0


# ---- Smart Inbox Follow-Ups Helpers ----

def add_followup(contact: str, summary: str, suggested_due: str = "", source_msg_id: Optional[int] = None, status: str = "suggested") -> Dict[str, Any]:
    now = _now_iso()
    with get_conn() as c:
        if source_msg_id is not None:
            existing = c.execute("SELECT * FROM followups WHERE source_msg_id = ?", (int(source_msg_id),)).fetchone()
            if existing:
                return dict(existing)
        cur = c.execute(
            "INSERT INTO followups(contact, source_msg_id, summary, suggested_due, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (contact.strip()[:160], source_msg_id, summary.strip()[:500], suggested_due.strip()[:80], status, now),
        )
        row = c.execute("SELECT * FROM followups WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def list_followups(status_filter: Optional[str] = None, keyword: Optional[str] = None) -> List[Dict[str, Any]]:
    clauses = []
    params: List[Any] = []
    if status_filter:
        clauses.append("status = ?")
        params.append(status_filter)
    if keyword:
        clauses.append("(LOWER(contact) LIKE ? OR LOWER(summary) LIKE ?)")
        pat = f"%{keyword.strip().lower()}%"
        params.extend([pat, pat])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_conn() as c:
        rows = c.execute(f"SELECT * FROM followups {where} ORDER BY id DESC LIMIT 60", tuple(params)).fetchall()
    return [dict(r) for r in rows]


def update_followup_status(followup_id: int, status: str) -> Optional[Dict[str, Any]]:
    if status not in ("suggested", "approved", "completed", "dismissed"):
        return None
    with get_conn() as c:
        row = c.execute("SELECT * FROM followups WHERE id = ?", (int(followup_id),)).fetchone()
        if not row:
            return None
        c.execute("UPDATE followups SET status = ? WHERE id = ?", (status, int(followup_id)))
        return dict(c.execute("SELECT * FROM followups WHERE id = ?", (int(followup_id),)).fetchone())


# ---- Conversation & Memory ----

def add_conversation_turn(role: str, content: str, source: str = "text", session_id: str = "default") -> None:
    if not content:
        return
    max_turns = int(get_setting("max_conversation_turns", 200))
    now = _now_iso()
    with get_conn() as c:
        c.execute(
            "INSERT INTO conversation_turns(session_id, role, content, source, created_at) VALUES (?, ?, ?, ?, ?)",
            (session_id, role, content[:4000], source, now),
        )
        cnt = c.execute("SELECT COUNT(*) FROM conversation_turns").fetchone()[0]
        if cnt > max_turns:
            excess = cnt - max_turns
            c.execute(
                "DELETE FROM conversation_turns WHERE id IN (SELECT id FROM conversation_turns ORDER BY id ASC LIMIT ?)",
                (excess,),
            )


def get_recent_conversation(limit: int = 16, session_id: str = "default") -> List[Dict[str, Any]]:
    with get_conn() as c:
        rows = c.execute(
            "SELECT id, role, content, source, created_at FROM conversation_turns WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
    rows_rev = list(reversed(rows))
    return [dict(r) for r in rows_rev]


def clear_conversation_history(session_id: Optional[str] = None) -> int:
    with get_conn() as c:
        if session_id:
            cur = c.execute("DELETE FROM conversation_turns WHERE session_id = ?", (session_id,))
        else:
            cur = c.execute("DELETE FROM conversation_turns")
        return cur.rowcount


def upsert_memory(key: str, value: str, category: str = "fact", importance: int = 3) -> Dict[str, Any]:
    clean_key = key.strip()[:160]
    now = _now_iso()
    with get_conn() as c:
        row = c.execute("SELECT id FROM memory_items WHERE LOWER(key) = LOWER(?)", (clean_key,)).fetchone()
        if row:
            c.execute(
                "UPDATE memory_items SET value = ?, category = ?, importance = ?, updated_at = ? WHERE id = ?",
                (value.strip(), category, int(importance), now, row["id"]),
            )
            mid = row["id"]
        else:
            cur = c.execute(
                "INSERT INTO memory_items(category, key, value, importance, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (category, clean_key, value.strip(), int(importance), now, now),
            )
            mid = int(cur.lastrowid)
    return {"id": mid, "category": category, "key": clean_key, "value": value.strip(), "importance": importance}


def list_memories(limit: int = 30) -> List[Dict[str, Any]]:
    with get_conn() as c:
        rows = c.execute(
            "SELECT id, category, key, value, importance FROM memory_items ORDER BY importance DESC, updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def delete_memory(memory_id: int) -> bool:
    with get_conn() as c:
        cur = c.execute("DELETE FROM memory_items WHERE id = ?", (int(memory_id),))
        return cur.rowcount > 0


def update_memory_by_id(
    memory_id: int,
    key: Optional[str] = None,
    value: Optional[str] = None,
    category: Optional[str] = None,
    importance: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    now = _now_iso()
    with get_conn() as c:
        row = c.execute("SELECT * FROM memory_items WHERE id = ?", (int(memory_id),)).fetchone()
        if not row:
            return None
        r = dict(row)
        c.execute(
            "UPDATE memory_items SET key = ?, value = ?, category = ?, importance = ?, updated_at = ? WHERE id = ?",
            (
                key.strip()[:160] if key else r["key"],
                value.strip() if value else r["value"],
                category.strip()[:60] if category else r["category"],
                int(importance) if importance is not None else r["importance"],
                now,
                int(memory_id),
            ),
        )
        upd = c.execute("SELECT id, category, key, value, importance FROM memory_items WHERE id = ?", (int(memory_id),)).fetchone()
        return dict(upd)


def search_memories_semantic(query_text: str, limit: int = 12) -> List[Dict[str, Any]]:
    """Token-weighted semantic/keyword retrieval across memories, notes, priorities, reminders & research notes."""
    tokens = [t for t in re.findall(r"[a-zA-Z0-9\u0900-\u097F]+", (query_text or "").lower()) if len(t) >= 2]
    results: List[Dict[str, Any]] = []

    def score_text(text: str, bonus: float = 1.0) -> float:
        low = (text or "").lower()
        if not tokens:
            return bonus
        hits = sum(1 for tok in tokens if tok in low)
        return (hits * 2.0 + (1.5 if query_text.lower() in low else 0.0)) * bonus if hits > 0 else 0.0

    with get_conn() as c:
        for r in c.execute("SELECT id, category, key, value, importance FROM memory_items").fetchall():
            sc = score_text(f"{r['key']} {r['value']} {r['category']}", bonus=1.0 + 0.1 * int(r["importance"] or 1))
            if sc > 0:
                results.append({"source": "memory", "id": r["id"], "category": r["category"], "title": r["key"], "content": r["value"], "score": round(sc, 2)})
        for r in c.execute("SELECT id, content, tag FROM notes").fetchall():
            sc = score_text(f"{r['content']} {r['tag']}", bonus=1.0)
            if sc > 0:
                results.append({"source": "note", "id": r["id"], "category": r["tag"], "title": f"Note #{r['id']}", "content": r["content"], "score": round(sc, 2)})
        for r in c.execute("SELECT id, title, priority_level, status, progress_pct, task_date FROM priority_tasks").fetchall():
            sc = score_text(f"{r['title']} {r['priority_level']} {r['status']}", bonus=1.1)
            if sc > 0:
                results.append({"source": "priority", "id": r["id"], "category": r["priority_level"], "title": r["title"], "content": f"{r['status']} ({r['progress_pct']}%) [{r['task_date']}]", "score": round(sc, 2)})
        for r in c.execute("SELECT id, task, trigger_at, status FROM reminders").fetchall():
            sc = score_text(f"{r['task']} {r['status']}", bonus=1.1)
            if sc > 0:
                results.append({"source": "reminder", "id": r["id"], "category": r["status"], "title": r["task"], "content": f"At {r['trigger_at']} [{r['status']}]", "score": round(sc, 2)})
        for r in c.execute("SELECT id, query, summary FROM research_notes").fetchall():
            sc = score_text(f"{r['query']} {r['summary']}", bonus=1.1)
            if sc > 0:
                results.append({"source": "research", "id": r["id"], "category": "research", "title": r["query"], "content": r["summary"][:280], "score": round(sc, 2)})

    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:limit]


# ---- Web Research Notes Helpers ----

def add_research_note(query: str, summary: str, sources: List[Dict[str, Any]]) -> Dict[str, Any]:
    now = _now_iso()
    with get_conn() as c:
        cur = c.execute(
            "INSERT INTO research_notes(query, summary, sources_json, created_at) VALUES (?, ?, ?, ?)",
            (query.strip()[:240], summary.strip()[:2000], json.dumps(sources or []), now),
        )
        row = c.execute("SELECT * FROM research_notes WHERE id = ?", (cur.lastrowid,)).fetchone()
        d = dict(row)
        d["sources"] = json.loads(d.pop("sources_json", "[]") or "[]")
        return d


def list_research_notes(limit: int = 20, keyword: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn() as c:
        if keyword:
            pat = f"%{keyword.strip().lower()}%"
            rows = c.execute(
                "SELECT * FROM research_notes WHERE LOWER(query) LIKE ? OR LOWER(summary) LIKE ? ORDER BY id DESC LIMIT ?",
                (pat, pat, int(limit)),
            ).fetchall()
        else:
            rows = c.execute("SELECT * FROM research_notes ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["sources"] = json.loads(d.pop("sources_json", "[]") or "[]")
        except Exception:
            d["sources"] = []
        out.append(d)
    return out


# ---- Contacts & Preferences ----

def ensure_contact_exists(name: str) -> None:
    clean = (name or "").strip()
    if not clean:
        return
    now = _now_iso()
    with get_conn() as c:
        c.execute(
            "INSERT OR IGNORE INTO contacts(name, whatsapp_title, updated_at) VALUES (?, ?, ?)",
            (clean, clean, now),
        )


def upsert_contact(
    name: str,
    phone: str = "",
    aliases: Optional[List[str]] = None,
    whatsapp_title: str = "",
    priority: Optional[bool] = None,
    muted: Optional[bool] = None,
    allow_read: Optional[bool] = None,
    notes: str = "",
) -> Dict[str, Any]:
    clean_name = name.strip()
    now = _now_iso()
    with get_conn() as c:
        row = c.execute("SELECT * FROM contacts WHERE LOWER(name) = LOWER(?)", (clean_name,)).fetchone()
        if not row:
            c.execute(
                """
                INSERT INTO contacts(name, phone, aliases_json, whatsapp_title, priority, muted, allow_read, notes, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_name,
                    phone.strip(),
                    json.dumps(aliases or []),
                    whatsapp_title or clean_name,
                    1 if priority else 0,
                    1 if muted else 0,
                    0 if allow_read is False else 1,
                    notes,
                    now,
                ),
            )
        else:
            c.execute(
                """
                UPDATE contacts SET
                    phone = COALESCE(NULLIF(?, ''), phone),
                    aliases_json = COALESCE(?, aliases_json),
                    whatsapp_title = COALESCE(NULLIF(?, ''), whatsapp_title),
                    priority = COALESCE(?, priority),
                    muted = COALESCE(?, muted),
                    allow_read = COALESCE(?, allow_read),
                    notes = COALESCE(NULLIF(?, ''), notes),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    phone.strip(),
                    json.dumps(aliases) if aliases is not None else None,
                    whatsapp_title,
                    (1 if priority else 0) if priority is not None else None,
                    (1 if muted else 0) if muted is not None else None,
                    (1 if allow_read else 0) if allow_read is not None else None,
                    notes,
                    now,
                    row["id"],
                ),
            )
        updated = c.execute("SELECT * FROM contacts WHERE LOWER(name) = LOWER(?)", (clean_name,)).fetchone()
        return _contact_row_to_dict(updated)


def _contact_row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    try:
        aliases = json.loads(row["aliases_json"] or "[]")
    except Exception:
        aliases = []
    return {
        "id": row["id"],
        "name": row["name"],
        "phone": row["phone"] or "",
        "aliases": aliases,
        "whatsapp_title": row["whatsapp_title"] or row["name"],
        "priority": bool(row["priority"]),
        "muted": bool(row["muted"]),
        "allow_read": bool(row["allow_read"]),
        "notes": row["notes"] or "",
    }


def list_contacts() -> List[Dict[str, Any]]:
    with get_conn() as c:
        rows = c.execute("SELECT * FROM contacts ORDER BY priority DESC, name ASC").fetchall()
    return [_contact_row_to_dict(r) for r in rows]


def resolve_contact_matches(query_name: str) -> List[Dict[str, Any]]:
    needle = (query_name or "").strip().lower()
    if not needle:
        return []
    contacts = list_contacts()
    exact = []
    partial = []
    for c in contacts:
        names = [c["name"].lower(), c["whatsapp_title"].lower()] + [str(a).lower() for a in c.get("aliases", [])]
        if needle in names:
            exact.append(c)
        elif any(needle in n or n in needle for n in names if n):
            partial.append(c)
    return exact if exact else partial


# ---- WhatsApp Messages, Schedule & Auto-Reply Rules ----

def compute_wa_msg_hash(chat_title: str, sender: str, body: str, msg_timestamp: str, direction: str = "incoming") -> str:
    raw = f"{direction}|{chat_title.strip().lower()}|{sender.strip().lower()}|{msg_timestamp.strip()}|{body.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def record_whatsapp_message(
    chat_title: str,
    sender: str,
    body: str,
    msg_timestamp: str = "",
    direction: str = "incoming",
    is_unread: bool = True,
    message_type: str = "text",
) -> Optional[Dict[str, Any]]:
    ts = msg_timestamp.strip() or datetime.datetime.now().strftime("%H:%M")
    msg_hash = compute_wa_msg_hash(chat_title, sender, body, ts, direction)
    now = _now_iso()
    with get_conn() as c:
        existing = c.execute("SELECT id FROM whatsapp_messages WHERE msg_hash = ?", (msg_hash,)).fetchone()
        if existing:
            return None
        cur = c.execute(
            """
            INSERT INTO whatsapp_messages
            (msg_hash, chat_title, sender, direction, body, msg_timestamp, is_unread, announced, message_type, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                msg_hash,
                chat_title.strip(),
                sender.strip(),
                direction,
                body.strip(),
                ts,
                1 if is_unread else 0,
                message_type,
                now,
            ),
        )
        row = c.execute("SELECT * FROM whatsapp_messages WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _wa_row_to_dict(row)


def _wa_row_to_dict(r: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": r["id"],
        "msg_hash": r["msg_hash"],
        "chat_title": r["chat_title"],
        "sender": r["sender"],
        "direction": r["direction"],
        "body": r["body"],
        "msg_timestamp": r["msg_timestamp"],
        "is_unread": bool(r["is_unread"]),
        "announced": bool(r["announced"]),
        "message_type": r["message_type"],
        "created_at": r["created_at"],
    }


def list_whatsapp_messages(contact: Optional[str] = None, keyword: Optional[str] = None, unread_only: bool = False, limit: int = 30) -> List[Dict[str, Any]]:
    clauses = []
    params: List[Any] = []
    if unread_only:
        clauses.append("is_unread = 1 AND direction = 'incoming'")
    if contact:
        clauses.append("(LOWER(chat_title) LIKE ? OR LOWER(sender) LIKE ?)")
        pat = f"%{contact.strip().lower()}%"
        params.extend([pat, pat])
    if keyword:
        clauses.append("LOWER(body) LIKE ?")
        params.append(f"%{keyword.strip().lower()}%")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT * FROM whatsapp_messages {where} ORDER BY id DESC LIMIT ?"
    params.append(int(limit))
    with get_conn() as c:
        rows = c.execute(sql, tuple(params)).fetchall()
    return [_wa_row_to_dict(r) for r in rows]


def mark_whatsapp_read_or_announced(msg_ids: List[int], mark_read: bool = False, mark_announced: bool = False) -> None:
    if not msg_ids:
        return
    sets = []
    if mark_read:
        sets.append("is_unread = 0")
    if mark_announced:
        sets.append("announced = 1")
    if not sets:
        return
    placeholders = ",".join("?" for _ in msg_ids)
    with get_conn() as c:
        c.execute(f"UPDATE whatsapp_messages SET {', '.join(sets)} WHERE id IN ({placeholders})", tuple(int(i) for i in msg_ids))


def create_wa_scheduled(recipient: str, message: str, send_at: datetime.datetime) -> int:
    now = _now_iso()
    with get_conn() as c:
        cur = c.execute(
            "INSERT INTO whatsapp_scheduled_messages(recipient, message, send_at, status, error, created_at) VALUES (?, ?, ?, 'pending', '', ?)",
            (recipient.strip(), message.strip(), send_at.isoformat(), now),
        )
        return int(cur.lastrowid)


def get_pending_wa_scheduled_for_exec(sched_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as c:
        row = c.execute("SELECT * FROM whatsapp_scheduled_messages WHERE id = ? AND status = 'pending'", (int(sched_id),)).fetchone()
        return dict(row) if row else None


def update_wa_scheduled_status(sched_id: int, status: str, error: str = "") -> None:
    sent_at = _now_iso() if status == "sent" else None
    with get_conn() as c:
        c.execute(
            "UPDATE whatsapp_scheduled_messages SET status = ?, error = ?, sent_at = COALESCE(?, sent_at) WHERE id = ?",
            (status, error, sent_at, int(sched_id)),
        )


def list_wa_scheduled(pending_only: bool = False) -> List[Dict[str, Any]]:
    with get_conn() as c:
        if pending_only:
            rows = c.execute("SELECT * FROM whatsapp_scheduled_messages WHERE status = 'pending' ORDER BY send_at ASC").fetchall()
        else:
            rows = c.execute("SELECT * FROM whatsapp_scheduled_messages ORDER BY send_at DESC LIMIT 50").fetchall()
    return [dict(r) for r in rows]


def list_wa_auto_reply_rules(enabled_only: bool = False) -> List[Dict[str, Any]]:
    with get_conn() as c:
        if enabled_only:
            rows = c.execute("SELECT * FROM whatsapp_auto_reply_rules WHERE enabled = 1 ORDER BY id DESC").fetchall()
        else:
            rows = c.execute("SELECT * FROM whatsapp_auto_reply_rules ORDER BY id DESC").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["enabled"] = bool(d["enabled"])
        out.append(d)
    return out


def add_wa_auto_reply_rule(contact_filter: str, reply_text: str, keyword_pattern: str = "", enabled: bool = False, cooldown_minutes: int = 30) -> int:
    now = _now_iso()
    with get_conn() as c:
        cur = c.execute(
            """
            INSERT INTO whatsapp_auto_reply_rules(contact_filter, keyword_pattern, reply_text, enabled, cooldown_minutes, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (contact_filter.strip() or "*", keyword_pattern.strip(), reply_text.strip(), 1 if enabled else 0, max(1, int(cooldown_minutes)), now),
        )
        return int(cur.lastrowid)


def mark_wa_rule_triggered(rule_id: int) -> None:
    with get_conn() as c:
        c.execute("UPDATE whatsapp_auto_reply_rules SET last_triggered_at = ? WHERE id = ?", (_now_iso(), int(rule_id)))


# ---- Pending Confirmations ----

def create_pending_action(action_type: str, payload: Dict[str, Any], summary: str, ttl_seconds: int = 300) -> str:
    token = uuid.uuid4().hex[:12]
    now = _now_utc()
    expires = (now + datetime.timedelta(seconds=ttl_seconds)).isoformat()
    with get_conn() as c:
        c.execute(
            "INSERT INTO pending_actions(token, action_type, payload_json, summary, expires_at, consumed, created_at) VALUES (?, ?, ?, ?, ?, 0, ?)",
            (token, action_type, json.dumps(payload), summary[:500], expires, now.isoformat()),
        )
    return token


def get_latest_pending_action(token: Optional[str] = None) -> Optional[Dict[str, Any]]:
    now_iso = _now_iso()
    with get_conn() as c:
        if token:
            row = c.execute("SELECT * FROM pending_actions WHERE token = ?", (token,)).fetchone()
        else:
            row = c.execute(
                "SELECT * FROM pending_actions WHERE consumed = 0 AND expires_at >= ? ORDER BY created_at DESC LIMIT 1",
                (now_iso,),
            ).fetchone()
    if not row or row["consumed"] or row["expires_at"] < now_iso:
        return None
    return {
        "token": row["token"],
        "action_type": row["action_type"],
        "payload": json.loads(row["payload_json"]),
        "summary": row["summary"],
    }


def consume_pending_action(token: str) -> Optional[Dict[str, Any]]:
    now_iso = _now_iso()
    with get_conn() as c:
        row = c.execute("SELECT * FROM pending_actions WHERE token = ?", (token,)).fetchone()
        if not row or row["consumed"] or row["expires_at"] < now_iso:
            return None
        c.execute("UPDATE pending_actions SET consumed = 1 WHERE token = ?", (token,))
        return {
            "token": row["token"],
            "action_type": row["action_type"],
            "payload": json.loads(row["payload_json"]),
            "summary": row["summary"],
        }


# ---- Backup, Restore & Storage Accounting ----

def _dir_size(path: str) -> Dict[str, Any]:
    total = 0
    files = 0
    if not os.path.exists(path):
        return {"bytes": 0, "files": 0}
    for root, _, filenames in os.walk(path):
        for fn in filenames:
            fp = os.path.join(root, fn)
            try:
                total += os.path.getsize(fp)
                files += 1
            except OSError:
                pass
    return {"bytes": total, "files": files}


def get_storage_stats() -> Dict[str, Any]:
    db_path = get_db_path()
    data_dir = get_data_dir()
    db_bytes = os.path.getsize(db_path) if os.path.exists(db_path) else 0
    backups = _dir_size(os.path.join(data_dir, "backups"))
    logs = _dir_size(os.path.join(os.getcwd(), "logs"))
    screenshots = _dir_size(os.path.join(os.getcwd(), "Screenshots"))
    photos = _dir_size(os.path.join(os.getcwd(), "Photos"))
    recordings = _dir_size(os.path.join(os.getcwd(), "Recordings"))
    qrcodes = _dir_size(os.path.join(os.getcwd(), "QRCodes"))

    with get_conn() as c:
        counts = {
            "conversations": c.execute("SELECT COUNT(*) FROM conversation_turns").fetchone()[0],
            "memories": c.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0],
            "tasks": c.execute("SELECT COUNT(*) FROM tasks").fetchone()[0],
            "notes": c.execute("SELECT COUNT(*) FROM notes").fetchone()[0],
            "reminders": c.execute("SELECT COUNT(*) FROM reminders").fetchone()[0],
            "whatsapp_messages": c.execute("SELECT COUNT(*) FROM whatsapp_messages").fetchone()[0],
            "contacts": c.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],
        }

    total_tracked = (
        db_bytes
        + backups["bytes"]
        + logs["bytes"]
        + screenshots["bytes"]
        + photos["bytes"]
        + recordings["bytes"]
        + qrcodes["bytes"]
    )
    return {
        "db_path": db_path,
        "db_bytes": db_bytes,
        "backups": backups,
        "logs": logs,
        "media": {
            "screenshots": screenshots,
            "photos": photos,
            "recordings": recordings,
            "qrcodes": qrcodes,
        },
        "total_bytes": total_tracked,
        "records": counts,
    }


def backup_database(label: str = "manual") -> Dict[str, Any]:
    db_path = get_db_path()
    backup_dir = os.path.join(get_data_dir(), "backups")
    os.makedirs(backup_dir, exist_ok=True)
    safe_label = "".join(ch for ch in (label or "manual") if ch.isalnum() or ch in ("-", "_"))[:24] or "manual"
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    filename = f"bhumi_{safe_label}_{ts}.db"
    dst_path = os.path.join(backup_dir, filename)

    with _DB_LOCK:
        src_conn = sqlite3.connect(db_path)
        dst_conn = sqlite3.connect(dst_path)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

    return {
        "success": True,
        "filename": filename,
        "path": dst_path,
        "bytes": os.path.getsize(dst_path),
    }


def list_backups() -> List[Dict[str, Any]]:
    backup_dir = os.path.join(get_data_dir(), "backups")
    if not os.path.exists(backup_dir):
        return []
    out = []
    for name in sorted(os.listdir(backup_dir), reverse=True):
        if not name.endswith(".db"):
            continue
        p = os.path.join(backup_dir, name)
        if os.path.isfile(p):
            out.append(
                {
                    "filename": name,
                    "bytes": os.path.getsize(p),
                    "modified_at": datetime.datetime.fromtimestamp(os.path.getmtime(p)).isoformat(),
                }
            )
    return out


def restore_database(backup_filename: str) -> Dict[str, Any]:
    clean_name = os.path.basename(backup_filename or "")
    if not clean_name or clean_name != backup_filename or not clean_name.endswith(".db"):
        return {"success": False, "message": "Invalid backup filename."}

    backup_dir = os.path.realpath(os.path.join(get_data_dir(), "backups"))
    src_path = os.path.realpath(os.path.join(backup_dir, clean_name))
    if os.path.commonpath([backup_dir, src_path]) != backup_dir or not os.path.exists(src_path):
        return {"success": False, "message": "Backup file not found."}

    try:
        conn = sqlite3.connect(src_path)
        check = conn.execute("PRAGMA integrity_check").fetchone()
        conn.close()
        if not check or check[0].lower() != "ok":
            return {"success": False, "message": "Backup file failed SQLite integrity check."}
    except Exception as e:
        return {"success": False, "message": f"Corrupt backup file: {e}"}

    db_path = get_db_path()
    safety_backup = backup_database(label="pre_restore")

    with _DB_LOCK:
        for suf in ("-wal", "-shm"):
            p = db_path + suf
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        shutil.copy2(src_path, db_path)
        _INITIALIZED_PATHS.discard(db_path)
        _SETTINGS_CACHE.pop(db_path, None)
        init_db(db_path)

    return {
        "success": True,
        "message": f"Database restored cleanly from '{clean_name}'.",
        "restored_from": clean_name,
        "safety_backup": safety_backup["filename"],
    }


def cleanup_storage(max_log_bytes: int = 256 * 1024, max_backup_age_days: int = 7, keep_backups: int = 10) -> Dict[str, Any]:
    from logger import cleanup_logs

    log_res = cleanup_logs(max_bytes_per_file=max_log_bytes, max_backup_age_days=max_backup_age_days)
    freed = log_res.get("bytes_freed", 0)

    cutoff = (_now_utc() - datetime.timedelta(hours=12)).isoformat()
    with get_conn() as c:
        c.execute("DELETE FROM pending_actions WHERE consumed = 1 OR expires_at < ?", (cutoff,))

    backups = list_backups()
    backups_deleted = []
    if len(backups) > keep_backups:
        backup_dir = os.path.join(get_data_dir(), "backups")
        for b in backups[keep_backups:]:
            fp = os.path.join(backup_dir, b["filename"])
            try:
                sz = os.path.getsize(fp)
                os.remove(fp)
                freed += sz
                backups_deleted.append(b["filename"])
            except OSError:
                pass

    return {
        "success": True,
        "bytes_freed": freed,
        "logs_cleaned": log_res,
        "backups_deleted": backups_deleted,
    }


# ---- Proactive Logs, Command Frequency & Structured Memory Export ----

def log_proactive_interaction(
    category: str,
    title: str,
    message: str,
    source_type: str = "proactive_engine",
    source_id: Optional[int] = None,
    day_ist: Optional[str] = None,
    status: str = "sent",
) -> Dict[str, Any]:
    now = _now_iso()
    day_str = day_ist or datetime.datetime.now().strftime("%Y-%m-%d")
    with get_conn() as c:
        cur = c.execute(
            "INSERT INTO proactive_logs(category, title, message, source_type, source_id, day_ist, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (category[:40], title[:140], message[:500], source_type[:40], source_id, day_str, status[:30], now),
        )
        return {
            "id": int(cur.lastrowid),
            "category": category,
            "title": title,
            "message": message,
            "source_type": source_type,
            "source_id": source_id,
            "day_ist": day_str,
            "status": status,
            "created_at": now,
        }


def list_proactive_logs(limit: int = 30) -> List[Dict[str, Any]]:
    with get_conn() as c:
        rows = c.execute("SELECT * FROM proactive_logs ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]


def count_proactive_today(day_ist: str) -> int:
    with get_conn() as c:
        row = c.execute("SELECT COUNT(*) AS cnt FROM proactive_logs WHERE day_ist = ? AND status = 'sent'", (day_ist,)).fetchone()
        return int(row["cnt"]) if row else 0


def get_last_proactive_ts() -> Optional[datetime.datetime]:
    with get_conn() as c:
        row = c.execute("SELECT created_at FROM proactive_logs WHERE status = 'sent' ORDER BY id DESC LIMIT 1").fetchone()
        if not row or not row["created_at"]:
            return None
        try:
            return datetime.datetime.fromisoformat(row["created_at"])
        except Exception:
            return None


def record_command_usage(raw_text: str, category: str = "general") -> None:
    cleaned = re.sub(r"\s+", " ", (raw_text or "").strip())
    if not cleaned or len(cleaned) < 2:
        return
    key = cleaned.lower()[:90]
    now = _now_iso()
    with get_conn() as c:
        c.execute(
            """
            INSERT INTO command_stats(command_key, display_text, category, run_count, last_used_at)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(command_key) DO UPDATE SET run_count=run_count+1, last_used_at=excluded.last_used_at, category=excluded.category
            """,
            (key, cleaned[:120], category[:40], now),
        )


def get_frequent_commands(limit: int = 12) -> List[Dict[str, Any]]:
    with get_conn() as c:
        rows = c.execute("SELECT * FROM command_stats ORDER BY run_count DESC, last_used_at DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]


def export_personal_memory() -> Dict[str, Any]:
    with get_conn() as c:
        memories = [dict(r) for r in c.execute("SELECT id, category, key, value, importance, created_at, updated_at FROM memory_items ORDER BY importance DESC, id DESC").fetchall()]
        priorities = [dict(r) for r in c.execute("SELECT id, title, priority_level, status, progress_pct, category, task_date, deadline_at FROM priority_tasks ORDER BY id DESC LIMIT 50").fetchall()]
        reminders = [dict(r) for r in c.execute("SELECT id, title, task, trigger_at, timezone, recurrence, status, category FROM reminders ORDER BY id DESC LIMIT 50").fetchall()]
        followups = [dict(r) for r in c.execute("SELECT id, contact, summary, suggested_due, status, created_at FROM followups ORDER BY id DESC LIMIT 50").fetchall()]
        summaries = [dict(r) for r in c.execute("SELECT id, query, summary, created_at FROM research_notes ORDER BY id DESC LIMIT 30").fetchall()]
        freq_cmds = [dict(r) for r in c.execute("SELECT command_key, display_text, category, run_count, last_used_at FROM command_stats ORDER BY run_count DESC LIMIT 25").fetchall()]
    return {
        "exported_at": _now_iso(),
        "memories": memories,
        "priority_tasks": priorities,
        "reminders": reminders,
        "followups": followups,
        "research_summaries": summaries,
        "frequent_commands": freq_cmds,
    }


def clear_personal_memory(include_conversation: bool = False) -> Dict[str, int]:
    with get_conn() as c:
        m_del = c.execute("DELETE FROM memory_items").rowcount
        c_del = c.execute("DELETE FROM command_stats").rowcount
        t_del = c.execute("DELETE FROM conversation_turns").rowcount if include_conversation else 0
    return {"memories_deleted": m_del, "command_stats_deleted": c_del, "turns_deleted": t_del}
