"""
BHUMI AI V4.1 — Dedicated Proactive Conversation Engine

Evaluates actual pending tasks, study sessions, deadlines, overdue/triggered reminders,
and approved project memories to initiate helpful, context-grounded conversations while
enforcing DND, Quiet Hours, Busy Mode, daily caps, cooldowns, and anti-duplicate rules.
"""

import datetime
import re
import threading
import time
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import db_store
from logger import log_info

IST = ZoneInfo("Asia/Kolkata")

_PROACTIVE_LOCK = threading.RLock()
_ACTIVE_PROMPT_CTX: Optional[Dict[str, Any]] = None


def _today_ist() -> str:
    return datetime.datetime.now(IST).date().isoformat()


def get_proactive_settings() -> Dict[str, Any]:
    cats = db_store.get_setting("proactive_categories", {"reminders": True, "tasks": True, "study": True, "projects": True})
    if not isinstance(cats, dict):
        cats = {"reminders": True, "tasks": True, "study": True, "projects": True}
    return {
        "enabled": bool(db_store.get_setting("proactive_enabled", True)),
        "busy_mode": bool(db_store.get_setting("proactive_busy_mode", False)),
        "cooldown_min": max(1, int(db_store.get_setting("proactive_cooldown_min", 30) or 30)),
        "daily_max": max(1, min(50, int(db_store.get_setting("proactive_daily_max", 6) or 6))),
        "categories": {
            "reminders": bool(cats.get("reminders", True)),
            "tasks": bool(cats.get("tasks", True)),
            "study": bool(cats.get("study", True)),
            "projects": bool(cats.get("projects", True)),
        },
        "dnd_enabled": bool(db_store.get_setting("dnd_enabled", False)),
        "quiet_hours_active": bool(db_store.is_quiet_hours_active()),
        "today_sent_count": db_store.count_proactive_today(_today_ist()),
    }


def update_proactive_settings(updates: Dict[str, Any]) -> Dict[str, Any]:
    mapping = {
        "enabled": "proactive_enabled",
        "busy_mode": "proactive_busy_mode",
        "cooldown_min": "proactive_cooldown_min",
        "daily_max": "proactive_daily_max",
        "categories": "proactive_categories",
    }
    for src, dst in mapping.items():
        if src in updates:
            db_store.set_setting(dst, updates[src])
    return get_proactive_settings()


def clear_active_proactive_context() -> None:
    global _ACTIVE_PROMPT_CTX
    with _PROACTIVE_LOCK:
        _ACTIVE_PROMPT_CTX = None


def can_initiate_proactive(trigger: str = "scheduler", bypass_cooldown: bool = False) -> tuple[bool, str]:
    from lifecycle import AssistantState, lifecycle

    cfg = get_proactive_settings()
    if not cfg["enabled"]:
        return False, "proactive_disabled"
    if cfg["dnd_enabled"] or lifecycle.state in (AssistantState.DO_NOT_DISTURB, AssistantState.APPLICATION_SHUTDOWN):
        return False, "dnd_or_shutdown"
    if lifecycle.state != AssistantState.ACTIVE_CONVERSATION:
        return False, f"lifecycle:{lifecycle.state.value}"
    if db_store.get_setting("manual_mute", False):
        return False, "manual_mute"
    if cfg["quiet_hours_active"]:
        return False, "quiet_hours"
    if cfg["busy_mode"]:
        return False, "busy_mode"

    # Suppress automatic interruptions while user is actively mid-conversation
    if not bypass_cooldown and trigger == "scheduler":
        last_act = getattr(lifecycle, "_last_activity_ts", 0.0)
        if last_act and (time.monotonic() - last_act) < 45.0:
            return False, "active_conversation_turn"

    if cfg["today_sent_count"] >= cfg["daily_max"]:
        return False, "daily_limit_reached"

    if not bypass_cooldown:
        last_dt = db_store.get_last_proactive_ts()
        if last_dt is not None:
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=datetime.timezone.utc)
            elapsed_min = (datetime.datetime.now(datetime.timezone.utc) - last_dt).total_seconds() / 60.0
            if elapsed_min < cfg["cooldown_min"]:
                return False, f"cooldown_active:{elapsed_min:.1f}m"

    return True, "allowed"


def _already_prompted_today(source_type: str, source_id: Optional[int], today_iso: str) -> bool:
    for item in db_store.list_proactive_logs(limit=40):
        if item.get("day_ist") == today_iso and item.get("source_type") == source_type and item.get("source_id") == source_id and item.get("status") == "sent":
            return True
    return False


def _select_candidate(cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    today = _today_ist()
    now_ist = datetime.datetime.now(IST)
    cats = cfg["categories"]

    # 1. Triggered / overdue / awaiting-reply reminders from DB
    if cats.get("reminders", True):
        for r in db_store.list_reminders_db():
            if r["status"] in ("completed", "dismissed"):
                continue
            try:
                trig = datetime.datetime.fromisoformat(r["trigger_at"])
                if trig.tzinfo is None:
                    trig = trig.replace(tzinfo=IST)
            except Exception:
                continue
            is_overdue_or_triggered = r["status"] == "triggered" or trig <= now_ist
            is_approaching = 0 < (trig - now_ist).total_seconds() <= 30 * 60
            if (is_overdue_or_triggered or is_approaching) and not _already_prompted_today("reminder", r["id"], today):
                title_txt = r.get("task") or "reminder"
                time_label = trig.astimezone(IST).strftime("%I:%M %p").lstrip("0")
                if is_overdue_or_triggered:
                    msg = f"Tumne {time_label} '{title_txt}' ka reminder lagaya tha. Ho gaya?"
                else:
                    msg = f"'{title_txt}' reminder {time_label} IST par due hone wala hai — ready ho?"
                return {
                    "category": "reminders",
                    "source_type": "reminder",
                    "source_id": int(r["id"]),
                    "title": f"Reminder: {title_txt}",
                    "message": msg,
                    "tts_text": msg,
                    "meta": {"reminder": r},
                }

    # 2. Incomplete Today Priority / Study Tasks
    if cats.get("tasks", True) or cats.get("study", True):
        tasks = [t for t in db_store.list_priority_tasks(task_date=today) if t.get("status") != "COMPLETED"]
        tasks.sort(key=lambda t: (int(t.get("checkin_count") or 0), t.get("order_index", 0)))
        for t in tasks:
            is_study = t.get("category") in ("study", "career") or any(
                k in (t.get("title") or "").lower() for k in ("dsa", "assignment", "study", "exam", "practice", "java", "python")
            )
            cat_key = "study" if is_study else "tasks"
            if not cats.get(cat_key, True):
                continue
            if _already_prompted_today("priority_task", t["id"], today):
                continue
            pct = int(t.get("progress_pct") or 0)
            title = t["title"]
            if pct <= 0:
                msg = f"Aaj '{title}' complete karne wale the. Start kiya?"
            else:
                msg = f"'{title}' abhi {pct}% par hai — remaining {100 - pct}% ke liye aage badhein?"
            return {
                "category": cat_key,
                "source_type": "priority_task",
                "source_id": int(t["id"]),
                "title": f"Task Check-in: {title}",
                "message": msg,
                "tts_text": msg,
                "meta": {"task": t},
            }

    # 3. Open Approved Follow-ups / Ongoing Projects
    if cats.get("projects", True):
        fups = db_store.list_followups(status_filter="approved")
        for f in fups[:5]:
            if _already_prompted_today("followup", f["id"], today):
                continue
            msg = f"'{f['contact']}' se follow-up planned tha ({f['summary']}). Status update karun?"
            return {
                "category": "projects",
                "source_type": "followup",
                "source_id": int(f["id"]),
                "title": f"Follow-up: {f['contact']}",
                "message": msg,
                "tts_text": msg,
                "meta": {"followup": f},
            }
    return None


def evaluate_and_emit(trigger: str = "scheduler", bypass_cooldown: bool = False) -> Dict[str, Any]:
    """Evaluate genuine pending context and initiate a non-annoying proactive message if warranted."""
    global _ACTIVE_PROMPT_CTX
    db_store.init_db()
    ok, reason = can_initiate_proactive(trigger=trigger, bypass_cooldown=bypass_cooldown)
    if not ok:
        return {"initiated": False, "reason": reason}

    cfg = get_proactive_settings()
    cand = _select_candidate(cfg)
    if not cand:
        return {"initiated": False, "reason": "no_relevant_pending_context"}

    logged = db_store.log_proactive_interaction(
        category=cand["category"],
        title=cand["title"],
        message=cand["message"],
        source_type=cand["source_type"],
        source_id=cand["source_id"],
        day_ist=_today_ist(),
        status="sent",
    )
    if cand["source_type"] == "priority_task" and cand["source_id"]:
        try:
            db_store.mark_priority_checkin(cand["source_id"])
            import priority_tasks
            priority_tasks.set_last_checkin_context(cand["source_id"])
        except Exception:
            pass

    with _PROACTIVE_LOCK:
        _ACTIVE_PROMPT_CTX = {
            **cand,
            "log_id": logged["id"],
            "created_at": time.monotonic(),
        }

    log_info(f"[PROACTIVE] Initiated ({cand['category']}): {cand['message']}")
    return {
        "initiated": True,
        "reason": "ok",
        "log": logged,
        **cand,
    }


def handle_proactive_followup_reply(raw_query: str) -> Optional[Dict[str, Any]]:
    """
    Handle natural follow-up conversation turns immediately after a proactive BHUMI prompt:
    - Mood / low energy ('nahi yaar, mood nahi hai') -> empathetic 20-minute micro-start offer
    - Progress reply ('60%') -> updates task progress & suggests plan for remaining percentage
    - Reminder confirmation ('haan' / 'ho gaya') -> completes reminder in DB
    """
    global _ACTIVE_PROMPT_CTX
    with _PROACTIVE_LOCK:
        ctx = dict(_ACTIVE_PROMPT_CTX) if _ACTIVE_PROMPT_CTX else None
    if not ctx or (time.monotonic() - ctx.get("created_at", 0.0)) > 600:
        return None

    ql = (raw_query or "").lower().strip()
    src_type = ctx.get("source_type")
    src_id = ctx.get("source_id")

    if src_type == "reminder" and src_id:
        if ql in ("haan", "yes", "haan ji", "done", "ho gaya", "complete", "completed", "kar liya"):
            import productivity
            productivity.update_reminder_status(int(src_id), "completed")
            clear_active_proactive_context()
            return {"success": True, "message": "Okay, completed! Future follow-ups band kar diye hain.", "mood": "cheerful", "avatar_expression": "happy"}
        if any(k in ql for k in ("nahi", "baad mein", "later", "snooze")):
            import productivity
            productivity.snooze_reminder(int(src_id), minutes=20)
            clear_active_proactive_context()
            return {"success": True, "message": "Koi baat nahi, main 20 minute baad phir yaad dila dungi.", "mood": "warm", "avatar_expression": "concerned"}

    if src_type == "priority_task" and src_id:
        # 1) Progress percentage update -> update task & propose remaining plan
        m_pct = re.search(r"\b(\d{1,3})\s*(?:%|percent|pratishat)?\b", ql)
        if m_pct and (len(ql.split()) <= 4 or "%" in ql or "percent" in ql):
            pct = max(0, min(100, int(m_pct.group(1))))
            st = "COMPLETED" if pct >= 100 else ("IN_PROGRESS" if pct > 0 else "NOT_STARTED")
            db_store.update_priority_task(int(src_id), progress_pct=pct, status=st)
            clear_active_proactive_context()
            if pct >= 100:
                return {"success": True, "message": "Awesome! 100% completed mark kar diya hai.", "mood": "cheerful", "avatar_expression": "excited"}
            rem = 100 - pct
            return {
                "success": True,
                "message": f"Achha, {pct}% update kar diya! Remaining {rem}% ke liye aaj ek short plan bana dein?",
                "mood": "warm",
                "avatar_expression": "happy",
            }

        # 2) Low motivation / resistance ("Nahi yaar, mood nahi hai") -> empathetic 20-min offer
        if any(k in ql for k in ("mood nahi", "mann nahi", "man nahi", "thak gaya", "bore", "nahi yaar", "baad mein", "not in mood", "don't feel like")):
            return {
                "success": True,
                "message": "Koi baat nahi. 20 minutes se start kar lete hain — bas ek chhota step leke dekhte hain?",
                "mood": "empathetic",
                "avatar_expression": "concerned",
            }

        # 3) Agreement to micro-start ("Chalo theek", "haan start karte")
        if any(k in ql for k in ("chalo", "theek hai", "ok start", "haan start", "kar lete", "yes")):
            db_store.update_priority_task(int(src_id), status="IN_PROGRESS")
            clear_active_proactive_context()
            return {
                "success": True,
                "message": "Shabash! Chalo 20-minute focus session shuru karte hain — koi distraction nahi.",
                "mood": "cheerful",
                "avatar_expression": "excited",
            }

    return None
