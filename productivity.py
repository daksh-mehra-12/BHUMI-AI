import datetime
import os
import random
import re
import threading
from typing import Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

IST = ZoneInfo("Asia/Kolkata")
import requests

import db_store
from logger import log_command, log_error
from voice import speak

FALLBACK_QUOTES = [
    "The secret of getting ahead is getting started. - Mark Twain",
    "It always seems impossible until it's done. - Nelson Mandela",
    "Don't watch the clock; do what it does. Keep going. - Sam Levenson",
    "Quality is not an act, it is a habit. - Aristotle",
    "Believe you can and you're halfway there. - Theodore Roosevelt",
]

FALLBACK_FACTS = [
    "Honey never spoils. Trace amounts of edible honey have been found in ancient Egyptian tombs.",
    "Bananas are naturally slightly radioactive because of their potassium content.",
    "A day on Venus is longer than a year on Venus.",
    "Octopuses have three hearts and blue blood.",
    "Wombat poop is cube-shaped to prevent it from rolling away.",
]

_SCHEDULER: Optional[BackgroundScheduler] = None
_SCHED_LOCK = threading.RLock()
_NOTIFICATION_CALLBACK: Optional[Callable[[Dict], None]] = None
_NOTIFICATION_QUEUE: List[Dict] = []


def _send_windows_toast(title: str, body: str) -> None:
    """Best-effort desktop notification when allowed and running interactively."""
    if not db_store.get_setting("allow_desktop_notifications", True):
        return
    if os.getenv("PYTEST_CURRENT_TEST"):
        return
    try:
        from system import get_default_desktop_startupinfo, is_interactive_desktop
        if not is_interactive_desktop():
            return
        import subprocess
        ps_script = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
            "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
            f"$t.GetElementsByTagName('text').Item(0).AppendChild($t.CreateTextNode('{title[:60].replace(chr(39), '')}')) > $null;"
            f"$t.GetElementsByTagName('text').Item(1).AppendChild($t.CreateTextNode('{body[:140].replace(chr(39), '')}')) > $null;"
            "$toast=[Windows.UI.Notifications.ToastNotification]::new($t);"
            "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('BHUMI AI').Show($toast)"
        )
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=get_default_desktop_startupinfo(),
        )
    except Exception:
        pass


def push_notification(kind: str, title: str, message: str, meta: Optional[Dict] = None, critical: bool = False) -> Dict:
    from lifecycle import lifecycle
    silent_notifs = not lifecycle.should_speak_notification(kind=kind, critical=critical)
    event = {
        "kind": kind,
        "title": title,
        "message": message,
        "meta": meta or {},
        "critical": critical,
        "silent": silent_notifs,
        "lifecycle_state": lifecycle.state.value,
        "timestamp": datetime.datetime.now().isoformat(),
    }
    with _SCHED_LOCK:
        _NOTIFICATION_QUEUE.append(event)
        if len(_NOTIFICATION_QUEUE) > 50:
            del _NOTIFICATION_QUEUE[:-50]
    if _NOTIFICATION_CALLBACK:
        try:
            _NOTIFICATION_CALLBACK(event)
        except Exception:
            pass
    if lifecycle.should_emit_desktop_notification(kind=kind, critical=critical):
        _send_windows_toast(title, message)
    return event


def pop_pending_notifications() -> List[Dict]:
    with _SCHED_LOCK:
        items = list(_NOTIFICATION_QUEUE)
        _NOTIFICATION_QUEUE.clear()
        return items


def get_scheduler() -> BackgroundScheduler:
    global _SCHEDULER
    with _SCHED_LOCK:
        if _SCHEDULER is None:
            _SCHEDULER = BackgroundScheduler(timezone=IST)
        if not _SCHEDULER.running:
            _SCHEDULER.start()
        return _SCHEDULER


def _sweep_due_reminders_tick() -> None:
    """Database-driven safety sweep ensuring due IST pending reminders fire promptly without missing."""
    try:
        now_ist = datetime.datetime.now(IST)
        for r in db_store.get_pending_reminders():
            try:
                trig = _normalize_ist(datetime.datetime.fromisoformat(r["trigger_at"]))
            except Exception:
                continue
            if trig <= now_ist:
                _fire_reminder_by_id(int(r["id"]), is_recovered_overdue=False)
    except Exception:
        pass


def _run_priority_checkin_tick() -> None:
    try:
        import proactive_engine
        res = proactive_engine.evaluate_and_emit(trigger="scheduler")
        if res and res.get("initiated") and res.get("message"):
            push_notification(
                "proactive_checkin",
                res.get("title", "BHUMI Check-in"),
                res["message"],
                {"proactive": res},
                critical=False,
            )
    except Exception:
        pass


_APPROACHING_NOTIFIED: set[int] = set()


def _run_reminder_followup_tick() -> None:
    """Emit pending reminder follow-ups & approaching critical reminders silently respecting sleep/DND/quiet hours."""
    try:
        from lifecycle import lifecycle
        if not db_store.get_setting("reminder_followup_enabled", True):
            return
        if lifecycle.is_silent_mode():
            return

        now_ist = datetime.datetime.now(IST)
        # 1. Approaching critical / important reminders (within 15 minutes)
        for r in db_store.get_pending_reminders():
            if not r.get("is_critical") or r["id"] in _APPROACHING_NOTIFIED:
                continue
            trig = _normalize_ist(datetime.datetime.fromisoformat(r["trigger_at"]))
            diff_sec = (trig - now_ist).total_seconds()
            if 60 <= diff_sec <= 15 * 60:
                _APPROACHING_NOTIFIED.add(int(r["id"]))
                push_notification(
                    "reminder_approaching",
                    "Upcoming Important Reminder",
                    f"Important reminder '{r['task']}' {max(1, int(round(diff_sec / 60)))} minute mein due hai.",
                    {"reminder_id": r["id"]},
                    critical=True,
                )

        # 2. Due follow-ups on unanswered triggered reminders (max 3 follow-ups, no spam)
        interval_min = max(5, int(db_store.get_setting("reminder_followup_interval_min", 20) or 20))
        for r in db_store.get_due_followup_reminders(now_ist):
            if int(r.get("followup_count") or 0) >= 3:
                db_store.set_reminder_followup_state(r["id"], "none", None, increment_count=False)
                continue
            next_due = now_ist + datetime.timedelta(minutes=interval_min)
            db_store.set_reminder_followup_state(r["id"], "follow_up_due", next_due, increment_count=True)
            db_store.log_reminder_event(r["id"], r["task"], "followup_sent", f"count={int(r.get('followup_count') or 0) + 1}")
            msg = f"'{r['task']}' ka follow-up hai. Ab complete hua?"
            push_notification(
                "reminder_followup",
                "BHUMI Reminder Follow-Up",
                msg,
                {"reminder_id": r["id"]},
                critical=bool(r.get("is_critical")),
            )
    except Exception:
        pass


def init_scheduler(notification_callback: Optional[Callable[[Dict], None]] = None) -> Dict:
    """Initialize SQLite DB, migrate legacy files once, start APScheduler, recover reminders, and register check-in/follow-up jobs."""
    global _NOTIFICATION_CALLBACK
    if notification_callback is not None:
        _NOTIFICATION_CALLBACK = notification_callback
    db_store.init_db()
    migrated = db_store.migrate_legacy_flat_files()
    sched = get_scheduler()
    recovered = recover_pending_reminders()
    if not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            sched.add_job(_sweep_due_reminders_tick, trigger=IntervalTrigger(seconds=5), id="reminder_due_sweep", replace_existing=True)
            sched.add_job(_run_priority_checkin_tick, trigger=IntervalTrigger(minutes=5), id="priority_checkin_loop", replace_existing=True)
            sched.add_job(_run_reminder_followup_tick, trigger=IntervalTrigger(seconds=30), id="reminder_followup_loop", replace_existing=True)
        except Exception:
            pass
    return {"migrated": migrated, "recovered_reminders": recovered}


def shutdown_scheduler() -> None:
    global _SCHEDULER
    with _SCHED_LOCK:
        if _SCHEDULER and _SCHEDULER.running:
            try:
                _SCHEDULER.shutdown(wait=False)
            except Exception:
                pass
        _SCHEDULER = None


# ---- Todos (SQLite backed) ----

def load_todos() -> List[Dict]:
    db_store.init_db()
    return db_store.list_tasks()


def save_todos(todos: List[Dict]) -> bool:
    db_store.init_db()
    try:
        db_store.replace_tasks(todos)
        return True
    except Exception as e:
        log_error("Failed to save todo list", e)
        return False


def add_todo(query, speak_out=True):
    task = query
    for pat in ("add todo", "todo add", "add to do", "todo"):
        task = re.sub(rf"\b{re.escape(pat)}\b", "", task, flags=re.IGNORECASE)
    task = task.strip()
    if not task:
        msg = "What task would you like to add to your todo list?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "todos": load_todos()}

    db_store.init_db()
    todo_item = db_store.create_task(task)
    todos = load_todos()
    msg = f"Added '{task}' to your todo list."
    if speak_out:
        speak(msg)
    log_command(query, msg)
    return {"success": True, "message": msg, "todos": todos, "item": todo_item}


def read_todos(speak_out=True):
    todos = load_todos()
    if not todos:
        msg = "Your todo list is currently empty."
        if speak_out:
            speak(msg)
        return {"success": True, "message": msg, "todos": []}

    msg = f"You have {len(todos)} task(s) in your todo list."
    if speak_out:
        speak(msg)
    return {"success": True, "message": msg, "todos": todos}


def toggle_todo(item_id: int) -> Dict:
    db_store.init_db()
    res = db_store.toggle_task(item_id)
    if not res:
        return {"success": False, "message": "Todo item not found.", "todos": load_todos()}
    return {
        "success": True,
        "message": f"Task '{res['task']}' marked as {'completed' if res['completed'] else 'pending'}.",
        "todos": load_todos(),
    }


def delete_todo(query, speak_out=True):
    db_store.init_db()
    todos = load_todos()
    if not todos:
        msg = "Your todo list is currently empty."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "todos": []}

    item_to_remove = str(query)
    for pat in ("delete todo", "remove todo", "delete to do"):
        item_to_remove = re.sub(rf"\b{re.escape(pat)}\b", "", item_to_remove, flags=re.IGNORECASE)
    item_to_remove = item_to_remove.strip()

    if not item_to_remove:
        msg = "Which todo item would you like to remove?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "todos": todos}

    removed_title = db_store.delete_task_by_query(item_to_remove, todos)
    new_todos = load_todos()
    if removed_title is not None:
        msg = f"Removed task '{removed_title}' from your todo list."
        if speak_out:
            speak(msg)
        log_command(query, msg)
        return {"success": True, "message": msg, "todos": new_todos}

    not_found_msg = f"Could not find todo item matching '{item_to_remove}'."
    if speak_out:
        speak(not_found_msg)
    return {"success": False, "message": not_found_msg, "todos": new_todos}


# ---- Quotes & Facts ----

def get_daily_quote(speak_out=True):
    try:
        res = requests.get("https://zenquotes.io/api/random", timeout=3)
        if res.status_code == 200:
            data = res.json()
            quote = f"{data[0]['q']} - {data[0]['a']}"
            if speak_out:
                speak("Here is your daily inspirational quote.")
                speak(quote)
            log_command("daily quote", quote)
            return {"success": True, "quote": quote, "source": "zenquotes"}
    except Exception as e:
        log_error("Quote API error", e)

    quote = random.choice(FALLBACK_QUOTES)
    if speak_out:
        speak("Here is your quote of the day.")
        speak(quote)
    log_command("daily quote", quote)
    return {"success": True, "quote": quote, "source": "local"}


def get_random_fact(speak_out=True):
    try:
        res = requests.get("https://uselessfacts.jsph.pl/api/v2/facts/random", timeout=3)
        if res.status_code == 200:
            data = res.json()
            fact = data.get("text", "")
            if fact:
                if speak_out:
                    speak("Here is an interesting random fact.")
                    speak(fact)
                log_command("random fact", fact)
                return {"success": True, "fact": fact, "source": "uselessfacts"}
    except Exception as e:
        log_error("Fact API error", e)

    fact = random.choice(FALLBACK_FACTS)
    if speak_out:
        speak("Here is a random fact.")
        speak(fact)
    log_command("random fact", fact)
    return {"success": True, "fact": fact, "source": "local"}


# ---- Persistent Reminders & Pomodoro (APScheduler + SQLite) ----

def start_pomodoro_timer(duration_minutes=25, speak_out=True):
    duration_minutes = max(1, min(180, int(duration_minutes)))
    msg = f"Starting a {duration_minutes}-minute Pomodoro focus timer."
    if speak_out:
        speak(f"{msg} Happy working!")

    run_at = datetime.datetime.now() + datetime.timedelta(minutes=duration_minutes)

    def _fire_pomodoro():
        from lifecycle import lifecycle
        push_notification(
            "pomodoro",
            "BHUMI Pomodoro Complete",
            f"{duration_minutes} minutes complete! Time for a short break.",
        )
        if lifecycle.should_speak_notification(kind="pomodoro", critical=False):
            speak("Pomodoro focus timer completed! Time to take a 5 minute break.")

    sched = get_scheduler()
    sched.add_job(_fire_pomodoro, trigger=DateTrigger(run_date=run_at), replace_existing=False)
    log_command("pomodoro timer", msg)
    return {"success": True, "message": msg, "duration_minutes": duration_minutes, "ends_at": run_at.isoformat()}


def _normalize_ist(dt: datetime.datetime) -> datetime.datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def _fire_reminder_by_id(reminder_id: int, is_recovered_overdue: bool = False) -> None:
    """Atomically trigger a reminder once if pending, set follow-up state, reschedule recurring, and respect sleep/DND."""
    from lifecycle import lifecycle
    with _SCHED_LOCK:
        row_d = db_store.mark_reminder_triggered_if_pending(int(reminder_id))
    if row_d:
        task_text = row_d["task"]
        if is_recovered_overdue:
            db_store.log_reminder_event(int(reminder_id), task_text, "recovered_overdue", f"missed_trigger={row_d['trigger_at']}")
        if row_d.get("next_trigger_at"):
            try:
                _schedule_reminder_job(int(reminder_id), datetime.datetime.fromisoformat(row_d["next_trigger_at"]))
            except Exception:
                pass
        elif db_store.get_setting("reminder_followup_enabled", True):
            interval_min = max(5, int(db_store.get_setting("reminder_followup_interval_min", 20) or 20))
            nxt_fu = datetime.datetime.now(IST) + datetime.timedelta(minutes=interval_min)
            db_store.set_reminder_followup_state(int(reminder_id), "awaiting_reply", nxt_fu, increment_count=False)

        pref = (row_d.get("delivery_pref") or "both").lower()
        is_crit = bool(row_d.get("is_critical")) or (pref != "silent")
        alert_msg = f"{task_text} — time ho gaya hai! Complete hua ya snooze karun?"
        push_notification(
            "reminder",
            "BHUMI Reminder" + (" (Recovered)" if is_recovered_overdue else ""),
            alert_msg,
            {"reminder_id": reminder_id, "recurrence": row_d.get("recurrence", "none"), "task": task_text, "recovered": is_recovered_overdue},
            critical=is_crit,
        )
        if (
            pref in ("both", "voice")
            and lifecycle.should_speak_notification(kind="reminder", critical=is_crit)
            and not os.getenv("PYTEST_CURRENT_TEST")
        ):
            try:
                speak(f"Reminder Alert! {task_text} ka time ho gaya hai.")
            except Exception:
                pass


def _schedule_reminder_job(reminder_id: int, trigger_at: datetime.datetime, is_recovery: bool = False) -> None:
    sched = get_scheduler()
    job_id = f"reminder_{reminder_id}"
    trig_ist = _normalize_ist(trigger_at)
    now_ist = datetime.datetime.now(IST)
    if trig_ist <= now_ist:
        policy = str(db_store.get_setting("missed_reminder_policy", "deliver")).lower()
        if is_recovery and policy == "skip":
            db_store.update_reminder_status_db(int(reminder_id), "dismissed")
            db_store.log_reminder_event(int(reminder_id), "", "missed_skipped", "Skipped per missed_reminder_policy=skip")
            return
        if is_recovery and policy == "queue_summary":
            db_store.set_reminder_followup_state(int(reminder_id), "follow_up_due", now_ist, increment_count=False)
            db_store.log_reminder_event(int(reminder_id), "", "missed_queued", "Queued for follow-up summary")
            return
        _fire_reminder_by_id(reminder_id, is_recovered_overdue=is_recovery)
    else:
        sched.add_job(
            _fire_reminder_by_id,
            args=[reminder_id],
            trigger=DateTrigger(run_date=trig_ist),
            id=job_id,
            replace_existing=True,
        )


def recover_pending_reminders() -> int:
    """Re-schedule future reminders and recover missed/overdue reminders cleanly after restart."""
    db_store.init_db()
    rows = db_store.get_pending_reminders()
    recovered = 0
    for r in rows:
        trig = datetime.datetime.fromisoformat(r["trigger_at"])
        _schedule_reminder_job(r["id"], trig, is_recovery=True)
        recovered += 1
    return recovered


_MONTH_MAP = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

_WEEKDAY_MAP = {
    "monday": 0, "mon": 0, "somwar": 0, "somvar": 0,
    "tuesday": 1, "tue": 1, "tues": 1, "mangalwar": 1, "mangalvar": 1,
    "wednesday": 2, "wed": 2, "budhwar": 2, "budhvar": 2,
    "thursday": 3, "thu": 3, "thurs": 3, "guruwar": 3, "brihaspatiwar": 3,
    "friday": 4, "fri": 4, "shukrawar": 4, "shukravar": 4,
    "saturday": 5, "sat": 5, "shaniwar": 5, "shanivar": 5,
    "sunday": 6, "sun": 6, "raviwar": 6, "ravivar": 6,
}


def _clean_rem_task(text: str) -> str:
    t = re.sub(
        r"\b(y+a+d\s*dila(?:na|o|ya|ye|\s+do|\s+dena|\s+diyo|\s+diya)?|dila\s*(?:diyo|diya|dena|do)|hone\s+p[ae]r|hona\s+p[ae]r|remind\s+me\s+(?:to|for|about)?|reminder\s+(?:lagana|laga\s*do|set\s*karna|for|to)?|set\s+(?:a\s+)?reminder(?:\s+for)?|karne\s+ka\s+reminder|ke\s+liye|ka\s+reminder|remind\s+karna|karna\s+yaad\s+dilana|dilana)\b",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    t = re.sub(r"^\s*(?:bhumi|hey|please|plz|tu|mujhe|mujhko|hume|mere\s+ko|merko|na|ki|ko)\b[\s,:\-]*", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^\s*(?:mujhe|tu|ki|na)\b[\s,:\-]*", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(bhumi|hey|please|ko|at|par|per|pe|mein|in|ka|ke|ki|na)\s*$", "", t, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", t).strip(" ,.?!:-")


def _parse_reminder_query(query: str, default_date: Optional[datetime.date] = None):
    """
    Parse natural English/Hindi/Hinglish reminders in Asia/Kolkata:
    Supports relative ('30 minute baad paani'), exact dates ('2 December ko 11 AM'),
    weekdays ('Sunday ko 5 PM assignment'), Indian time words ('raat 10 baje', 'subah 8 baje'),
    recurrence ('har din', 'weekly'), and ambiguity clarification.
    Returns dict {task, trigger_at, seconds, recurrence, ambiguous, partial}
    """
    q = (query or "").strip()
    ql = q.lower()
    now_ist = datetime.datetime.now(IST)

    # 1. Relative English/Hinglish: "30 minute baad paani yaad dilana" / "remind me to drink water in 10 minutes"
    m_rel_en = re.search(
        r"(?:remind\s+(?:me\s+)?(?:to\s+|about\s+|for\s+)?|reminder\s+(?:for\s+|to\s+)?)?(.*?)\s+in\s+(\d+)\s*(second|seconds|sec|minute|minutes|min|mins|hour|hours|hr|hrs)\b",
        q,
        re.IGNORECASE,
    )
    m_rel_hi = re.search(
        r"(\d+)\s*(second|seconds|sec|minute|minutes|min|mins|ghanta|ghante|hour|hours|hr|hrs)\s+(?:baad|ke\s+baad|mein)\s+(.+)$",
        q,
        re.IGNORECASE,
    )
    if m_rel_en and _clean_rem_task(m_rel_en.group(1)):
        task = _clean_rem_task(m_rel_en.group(1))
        amount = int(m_rel_en.group(2))
        unit = m_rel_en.group(3).lower()
        seconds = amount * (60 if unit.startswith("min") else (3600 if unit.startswith("h") else 1))
        trig = now_ist + datetime.timedelta(seconds=seconds)
        return {"task": task or m_rel_en.group(1).strip(), "trigger_at": trig, "seconds": seconds, "recurrence": "none", "ambiguous": None}
    if m_rel_hi:
        amount = int(m_rel_hi.group(1))
        unit = m_rel_hi.group(2).lower()
        task = _clean_rem_task(m_rel_hi.group(3)) or "reminder"
        seconds = amount * (3600 if unit.startswith(("h", "g")) else (60 if unit.startswith("m") else 1))
        trig = now_ist + datetime.timedelta(seconds=seconds)
        return {"task": task, "trigger_at": trig, "seconds": seconds, "recurrence": "none", "ambiguous": None}

    # 2. Recurrence detection ("har din", "daily", "every day", "har week", "weekly")
    recurrence = "none"
    if re.search(r"\b(har\s+din|roj|roz|daily|every\s*day|everyday)\b", ql):
        recurrence = "daily"
    elif re.search(r"\b(har\s+week|weekly|every\s+week|har\s+hafte)\b", ql):
        recurrence = "weekly"

    # 3. Date extraction ("2 December ko", "December 2", "Sunday ko", "kal", "parso", "aaj")
    target_date = default_date or now_ist.date()
    explicit_date = default_date is not None
    date_span = None

    m_dmy = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(_MONTH_MAP.keys()) + r")(?:\s+(\d{4}))?\s*(?:ko|on)?\b", ql)
    m_mdy = re.search(r"\b(" + "|".join(_MONTH_MAP.keys()) + r")\s+(\d{1,2})(?:st|nd|rd|th)?(?:\s+(\d{4}))?\s*(?:ko|on)?\b", ql)
    m_wd = re.search(r"\b(?:next\s+|agla\s+|is\s+)?(" + "|".join(_WEEKDAY_MAP.keys()) + r")\s*(?:ko|on)?\b", ql)

    if m_dmy:
        day, mon = int(m_dmy.group(1)), _MONTH_MAP[m_dmy.group(2)]
        yr = int(m_dmy.group(3)) if m_dmy.group(3) else now_ist.year
        try:
            target_date = datetime.date(yr, mon, day)
            if not m_dmy.group(3) and target_date < now_ist.date():
                target_date = datetime.date(yr + 1, mon, day)
            explicit_date = True
            date_span = m_dmy.group(0)
        except ValueError:
            pass
    elif m_mdy:
        mon, day = _MONTH_MAP[m_mdy.group(1)], int(m_mdy.group(2))
        yr = int(m_mdy.group(3)) if m_mdy.group(3) else now_ist.year
        try:
            target_date = datetime.date(yr, mon, day)
            if not m_mdy.group(3) and target_date < now_ist.date():
                target_date = datetime.date(yr + 1, mon, day)
            explicit_date = True
            date_span = m_mdy.group(0)
        except ValueError:
            pass
    elif m_wd:
        wd_idx = _WEEKDAY_MAP[m_wd.group(1)]
        days_ahead = (wd_idx - now_ist.weekday()) % 7
        if days_ahead == 0 or "next " in m_wd.group(0) or "agla " in m_wd.group(0):
            days_ahead = days_ahead if days_ahead > 0 else 7
        target_date = now_ist.date() + datetime.timedelta(days=days_ahead)
        explicit_date = True
        date_span = m_wd.group(0)
        if recurrence == "none" and re.search(r"\b(every|har)\s+" + re.escape(m_wd.group(1)), ql):
            recurrence = "weekly"
    elif re.search(r"\b(parso|day\s+after\s+tomorrow)\b", ql):
        target_date = now_ist.date() + datetime.timedelta(days=2)
        explicit_date = True
    elif re.search(r"\b(kal|tomorrow)\b", ql):
        target_date = now_ist.date() + datetime.timedelta(days=1)
        explicit_date = True
    elif re.search(r"\b(aaj|today)\b", ql):
        explicit_date = True

    # 4. Time extraction with Indian time-of-day hints, 'hone par' / 'per' / ASR 4-digit HHMM ("1247 per")
    time_candidates = list(
        re.finditer(
            r"(?:\b(subah|savere|morning|dopahar|afternoon|shaam|sham|evening|raat|night)\s+)?"
            r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|baje|hone\s+p[ae]r|hona\s+p[ae]r|p[ae]r|pe)?\b",
            ql,
        )
    )
    chosen_time = None
    compact_hhmm_match = None
    for cand in time_candidates:
        full_c = cand.group(0).strip()
        if date_span and full_c.isdigit() and re.search(rf"\b{re.escape(full_c)}\b", date_span):
            continue
        if cand.group(1) or cand.group(3) or cand.group(4):
            chosen_time = cand
            break

    if not chosen_time:
        # Handle ASR spoken 3/4-digit clock time like "1247 per" or "930 hone par"
        m_compact = re.search(
            r"(?:\b(subah|savere|morning|dopahar|afternoon|shaam|sham|evening|raat|night)\s+)?"
            r"\b(\d{3,4})\s*(am|pm|baje|hone\s+p[ae]r|hona\s+p[ae]r|p[ae]r|pe|ko|at)?\b",
            ql,
        )
        if m_compact:
            digits = m_compact.group(2)
            ch = int(digits[:-2])
            cm = int(digits[-2:])
            if 0 <= ch <= 23 and 0 <= cm <= 59 and not (len(digits) == 4 and 1900 <= int(digits) <= 2099 and date_span and digits in date_span):
                compact_hhmm_match = m_compact

    # Extract task clean preview in case clarification is needed
    task_str = q
    seg_time = chosen_time.group(0) if chosen_time else (compact_hhmm_match.group(0) if compact_hhmm_match else None)
    for seg in [seg_time, date_span]:
        if seg:
            task_str = re.sub(re.escape(seg), " ", task_str, flags=re.IGNORECASE)
    task_str = re.sub(r"\b(har\s+din|roj|roz|daily|every\s*day|har\s+week|weekly|kal|tomorrow|parso|aaj|today|subah|savere|morning|raat|night|shaam|sham|evening|dopahar|afternoon|hone\s+p[ae]r|hona\s+p[ae]r|ko)\b", " ", task_str, flags=re.IGNORECASE)
    task_clean = _clean_rem_task(task_str)

    if not chosen_time and not compact_hhmm_match:
        if explicit_date:
            return {
                "task": task_clean or "Reminder",
                "trigger_at": None,
                "seconds": 0,
                "recurrence": recurrence,
                "ambiguous": f"{target_date.strftime('%d %b %Y')} note kar liya! Kis time par remind karun? (e.g. 9 AM, 5 PM, raat 9 baje)",
                "partial": {"task": task_clean or "Reminder", "target_date": target_date.isoformat(), "recurrence": recurrence},
            }
        if re.search(r"\b(?:hone\s+p[ae]r|hona\s+p[ae]r|is\s+time|ss\s+time)\b", ql):
            return {
                "task": task_clean or "Reminder",
                "trigger_at": None,
                "seconds": 0,
                "recurrence": recurrence,
                "ambiguous": "Kis exact time par yaad dilaun? (e.g. '12:55', '1:10 AM', ya '10 minute baad')",
                "partial": {"task": task_clean or "Reminder", "target_date": target_date.isoformat(), "recurrence": recurrence},
            }
        return {"task": None, "trigger_at": None, "seconds": 0, "recurrence": recurrence, "ambiguous": None}

    if compact_hhmm_match:
        tod = (compact_hhmm_match.group(1) or "").lower()
        digits = compact_hhmm_match.group(2)
        hour = int(digits[:-2])
        minute = int(digits[-2:])
        mer = (compact_hhmm_match.group(3) or "").lower()
        has_colon_or_compact = True
    else:
        tod = (chosen_time.group(1) or "").lower()
        hour = int(chosen_time.group(2))
        minute = int(chosen_time.group(3) or 0)
        mer = (chosen_time.group(4) or "").lower()
        has_colon_or_compact = chosen_time.group(3) is not None

    if mer == "pm" and hour < 12:
        hour += 12
    elif mer == "am" and hour == 12:
        hour = 0
    elif mer not in ("am", "pm"):
        if tod in ("raat", "night", "shaam", "sham", "evening"):
            if 1 <= hour < 12:
                hour += 12
        elif tod in ("dopahar", "afternoon"):
            if 1 <= hour <= 5:
                hour += 12
        elif tod in ("subah", "savere", "morning"):
            if hour == 12:
                hour = 0
        elif 1 <= hour <= 12 and not tod:
            # Smart disambiguation: if exact HH:MM / compact HHMM or "per/hone par" matches an immediate upcoming slot today (<3h), use it directly!
            resolved_immediate = False
            if not explicit_date and (has_colon_or_compact or any(w in mer for w in ("hone", "hona", "per", "par", "pe"))):
                h_am = 0 if hour == 12 else hour
                h_pm = 12 if hour == 12 else hour + 12
                cands = []
                for hc in (h_am, h_pm):
                    if 0 <= minute <= 59:
                        dt_c = datetime.datetime(now_ist.year, now_ist.month, now_ist.day, hc, minute, 0, tzinfo=IST)
                        diff = (dt_c - now_ist).total_seconds()
                        if 0 < diff <= 3 * 3600:
                            cands.append((diff, hc))
                if cands:
                    cands.sort(key=lambda x: x[0])
                    hour = cands[0][1]
                    resolved_immediate = True
            if not resolved_immediate and (mer == "baje" or (explicit_date and not has_colon_or_compact)):
                return {
                    "task": task_clean or "Reminder",
                    "trigger_at": None,
                    "seconds": 0,
                    "recurrence": recurrence,
                    "ambiguous": f"Time {hour}:{minute:02d} clear nahi hai — {hour} AM (subah) ya {hour} PM (shaam/raat) ke liye set karun?",
                    "partial": {"task": task_clean or "Reminder", "target_date": target_date.isoformat(), "hour": hour, "minute": minute, "recurrence": recurrence},
                }
            if not resolved_immediate:
                # Default to next upcoming AM/PM occurrence for ambiguous '12:55 per' today
                h_am = 0 if hour == 12 else hour
                h_pm = 12 if hour == 12 else hour + 12
                cand_dts = []
                for day_off in (0, 1):
                    d_base = target_date + datetime.timedelta(days=day_off)
                    for hc in (h_am, h_pm):
                        dt_c = datetime.datetime(d_base.year, d_base.month, d_base.day, hc, minute, 0, tzinfo=IST)
                        if dt_c > now_ist:
                            cand_dts.append((dt_c, hc))
                if cand_dts:
                    cand_dts.sort(key=lambda x: x[0])
                    target_date = cand_dts[0][0].date()
                    hour = cand_dts[0][1]

    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return {"task": None, "trigger_at": None, "seconds": 0, "recurrence": recurrence, "ambiguous": "Time format sahi nahi lag raha."}

    trig = datetime.datetime(target_date.year, target_date.month, target_date.day, hour, minute, 0, tzinfo=IST)
    if not explicit_date and trig <= now_ist:
        trig += datetime.timedelta(days=1)

    task = task_clean or "Reminder"
    seconds = max(1, int((trig - now_ist).total_seconds()))
    return {"task": task, "trigger_at": trig, "seconds": seconds, "recurrence": recurrence, "ambiguous": None}


def _infer_reminder_meta(query_text: str) -> tuple[str, bool]:
    ql = (query_text or "").lower()
    is_crit = any(k in ql for k in ("critical", "important", "urgent", "zaroori", "jaroori", "must "))
    cat = "general"
    if any(k in ql for k in ("medicine", "dawai", "paani", "water", "workout", "walk", "doctor")):
        cat = "health"
    elif any(k in ql for k in ("assignment", "class", "exam", "dsa", "study", "homework", "college")):
        cat = "study"
    elif any(k in ql for k in ("meeting", "call", "client", "office", "submit", "interview")):
        cat = "work"
    return cat, is_crit


def set_reminder(
    query,
    speak_out=True,
    trigger_at: Optional[datetime.datetime] = None,
    task_override: Optional[str] = None,
    recurrence: str = "none",
    delivery_pref: str = "both",
    category: Optional[str] = None,
    is_critical: Optional[bool] = None,
    description: str = "",
):
    db_store.init_db()
    inferred_cat, inferred_crit = _infer_reminder_meta(str(query or task_override or ""))
    eff_cat = category or inferred_cat
    eff_crit = inferred_crit if is_critical is None else bool(is_critical)
    if trigger_at:
        task = (task_override or str(query or "")).strip() or "Reminder"
        trig_ist = _normalize_ist(trigger_at)
        seconds = max(1, int((trig_ist - datetime.datetime.now(IST)).total_seconds()))
        return _persist_and_schedule_reminder(
            query=str(query or task),
            task=task,
            trig_ist=trig_ist,
            seconds=seconds,
            recurrence=recurrence,
            delivery_pref=delivery_pref,
            eff_cat=eff_cat,
            eff_crit=eff_crit,
            description=description,
            speak_out=speak_out,
        )

    raw_q = (query or "").strip()
    # Support multiple reminders in one sentence (e.g. "Raat 10 baje medicine aur kal subah 8 baje walk yaad dilana")
    parts = [
        p.strip(" ,.")
        for p in re.split(
            r"(?:\s+(?:and|aur)\s+|\s*;\s*|\s*,\s*)(?=(?:\d+\s*(?:min|minute|minutes|ghanta|ghante|hour|hours|sec|am|pm|baje)|kal\b|parso\b|aaj\b|tomorrow\b|sunday\b|monday\b|tuesday\b|wednesday\b|thursday\b|friday\b|saturday\b|har\s+din\b|subah\b|raat\b|shaam\b|dopahar\b|remind\b))",
            raw_q,
            flags=re.IGNORECASE,
        )
        if p and p.strip(" ,.")
    ]
    if len(parts) <= 1:
        parts = [raw_q]

    created_list = []
    for part in parts:
        parsed = _parse_reminder_query(part)
        if parsed.get("ambiguous"):
            partial = parsed.get("partial") or {}
            token = db_store.create_pending_action(
                "reminder_clarify",
                {"partial": partial, "raw_part": part},
                parsed["ambiguous"],
            )
            if speak_out:
                speak(parsed["ambiguous"])
            return {
                "success": False,
                "ambiguous": True,
                "require_clarification": True,
                "confirmation_token": token,
                "partial": partial,
                "message": parsed["ambiguous"],
                "created": created_list,
            }
        t_val = parsed["task"]
        trig_val = parsed["trigger_at"]
        sec_val = parsed["seconds"]
        rec_val = parsed.get("recurrence") or recurrence
        if not t_val or not trig_val:
            if created_list:
                continue
            msg = "Reminder format samajh nahi aaya — jaise 'Raat 10 baje medicine yaad dilana' ya 'Sunday ko 5 PM assignment complete karne ka reminder lagana' bol kar dekhein."
            if speak_out:
                speak(msg)
            return {"success": False, "message": msg}
        p_cat, p_crit = _infer_reminder_meta(part)
        created_list.append(
            _persist_and_schedule_reminder(
                query=part,
                task=t_val,
                trig_ist=trig_val,
                seconds=sec_val,
                recurrence=rec_val if rec_val != "none" else recurrence,
                delivery_pref=delivery_pref,
                eff_cat=category or p_cat,
                eff_crit=(p_crit if is_critical is None else bool(is_critical)),
                description=description,
                speak_out=False,
            )
        )

    if len(created_list) == 1:
        single = dict(created_list[0])
        if speak_out:
            speak(single["message"])
        return single

    combined_msg = f"{len(created_list)} reminders set kar diye: " + " | ".join(
        f"'{x['task']}' ({datetime.datetime.fromisoformat(x['trigger_at']).strftime('%d %b %I:%M %p')})"
        for x in created_list
    )
    if speak_out:
        speak(combined_msg)
    return {
        "success": True,
        "id": created_list[0]["id"],
        "ids": [x["id"] for x in created_list],
        "reminders": created_list,
        "message": combined_msg,
        "task": created_list[0]["task"],
        "trigger_at": created_list[0]["trigger_at"],
    }


def _persist_and_schedule_reminder(
    query: str,
    task: str,
    trig_ist: datetime.datetime,
    seconds: int,
    recurrence: str,
    delivery_pref: str,
    eff_cat: str,
    eff_crit: bool,
    description: str = "",
    speak_out: bool = False,
) -> Dict:
    rid = db_store.add_reminder(
        task,
        trig_ist,
        status="pending",
        timezone="Asia/Kolkata",
        recurrence=recurrence,
        delivery_pref=delivery_pref,
        category=eff_cat,
        is_critical=eff_crit,
        title=task,
        description=description,
        priority="critical" if eff_crit else "normal",
    )
    _schedule_reminder_job(rid, trig_ist)
    rec_note = f" ({recurrence})" if recurrence != "none" else ""
    msg = f"Reminder set{rec_note} for '{task}' at {trig_ist.strftime('%d %b %Y %I:%M %p')} IST."
    if speak_out:
        speak(msg)
    log_command(query, msg)
    return {
        "success": True,
        "id": rid,
        "message": msg,
        "task": task,
        "seconds": seconds,
        "recurrence": recurrence,
        "category": eff_cat,
        "is_critical": eff_crit,
        "timezone": "Asia/Kolkata",
        "trigger_at": trig_ist.isoformat(),
    }


def resolve_reminder_clarification(pending_action: Dict, user_reply: str) -> Optional[Dict]:
    """Complete a previously clarified ambiguous date/time reminder from natural follow-up reply."""
    payload = pending_action.get("payload", {}) if isinstance(pending_action, dict) else {}
    partial = payload.get("partial") or {}
    if not partial:
        return None
    reply = (user_reply or "").strip().lower()
    if any(k in reply for k in ("cancel", "mat karo", "rehne do", "no")):
        db_store.consume_pending_action(pending_action["token"])
        return {"success": True, "message": "Theek hai, reminder cancel kar diya."}

    now_ist = datetime.datetime.now(IST)
    target_date = datetime.date.fromisoformat(partial.get("target_date") or now_ist.date().isoformat())
    task = partial.get("task") or "Reminder"
    rec = partial.get("recurrence") or "none"

    if "hour" in partial and not re.search(r"\d", reply):
        hr = int(partial["hour"])
        mn = int(partial.get("minute") or 0)
        if any(k in reply for k in ("pm", "shaam", "sham", "raat", "evening", "night")) and hr < 12:
            hr += 12
        elif any(k in reply for k in ("am", "subah", "morning")) and hr == 12:
            hr = 0
        elif not any(k in reply for k in ("am", "pm", "subah", "shaam", "raat", "morning", "evening", "night")):
            return None
        trig = datetime.datetime(target_date.year, target_date.month, target_date.day, hr, mn, 0, tzinfo=IST)
        if trig <= now_ist:
            trig += datetime.timedelta(days=1)
        db_store.consume_pending_action(pending_action["token"])
        return set_reminder(payload.get("raw_part", task), speak_out=False, trigger_at=trig, task_override=task, recurrence=rec)

    parsed = _parse_reminder_query(f"{user_reply} {task}", default_date=target_date)
    if parsed.get("trigger_at"):
        db_store.consume_pending_action(pending_action["token"])
        return set_reminder(payload.get("raw_part", task), speak_out=False, trigger_at=parsed["trigger_at"], task_override=task, recurrence=rec)
    return None


def delete_or_snooze_reminder_by_voice(raw_query: str) -> Optional[Dict]:
    """Support natural voice delete & snooze commands: 'is reminder ko delete kar do', '30 minutes snooze kar do'."""
    db_store.init_db()
    ql = (raw_query or "").lower().strip()
    is_del = any(k in ql for k in ("delete reminder", "remove reminder", "reminder delete", "reminder hata", "reminder ko delete", "cancel reminder"))
    is_snooze = "snooze" in ql
    if not (is_del or is_snooze):
        return None

    all_rems = [r for r in db_store.list_reminders_db() if r["status"] in ("pending", "triggered")]
    if not all_rems:
        return {"success": False, "message": "Abhi koi active ya pending reminder nahi hai."}

    # Match specific reminder by topic tokens, or pick most recent pending/triggered ("is reminder ko")
    clean_kw = re.sub(r"\b(is|this|reminder|ko|ka|ki|delete|remove|kar\s*do|karo|snooze|for|minutes|min|minute|please)\b", " ", ql)
    tokens = [w for w in re.findall(r"[a-zA-Z0-9\u0900-\u097F]+", clean_kw) if len(w) >= 3]
    target = None
    if tokens:
        for r in all_rems:
            if any(t in r["task"].lower() for t in tokens):
                target = r
                break
    if not target:
        target = db_store.get_active_reminder_followup() or all_rems[0]

    if is_del:
        delete_reminder(target["id"])
        return {"success": True, "deleted_id": target["id"], "message": f"Reminder '{target['task']}' delete kar diya."}

    m_min = re.search(r"(\d+)\s*(minute|minutes|min|ghante|ghanta|hour|hours|hr|hrs)?", ql)
    mins = 10
    if m_min and m_min.group(1):
        amt = int(m_min.group(1))
        mins = amt * 60 if (m_min.group(2) or "").startswith(("g", "h")) else amt
    return snooze_reminder(target["id"], minutes=mins)


def recall_reminders_query(raw_query: str) -> Dict:
    """
    Answer natural-language recall queries strictly from persistent SQLite storage:
    - "Mujhe kya yaad rakhna tha?"
    - "Aaj ke reminders kya hain?" / "Kal kya remind karna hai?"
    - "Mere pending reminders batao." / "Next reminder kab hai?"
    - "Kya maine assignment ke liye reminder lagaya tha?"
    """
    db_store.init_db()
    ql = (raw_query or "").lower().strip()
    now_ist = datetime.datetime.now(IST)
    today_iso = now_ist.date().isoformat()
    tomorrow_iso = (now_ist.date() + datetime.timedelta(days=1)).isoformat()

    all_rems = db_store.list_reminders_db()
    pending_rems = [r for r in all_rems if r["status"] in ("pending", "triggered") and r["status"] not in ("completed", "dismissed")]

    # Keyword check: "Kya maine <topic> ke liye reminder lagaya tha?"
    m_topic = re.search(r"kya\s+maine\s+(.+?)\s+(?:ke\s+liye|ka|ki)\s+reminder", ql)
    if not m_topic:
        m_topic = re.search(r"(?:reminder\s+(?:for|about)\s+|search\s+reminders?\s+(?:for\s+)?)(.+)$", ql)
    if m_topic:
        kw = m_topic.group(1).strip(" ?.!,")
        kw_tokens = [w for w in re.findall(r"[a-zA-Z0-9\u0900-\u097F]+", kw) if len(w) >= 3]
        matched = [
            r for r in all_rems
            if kw in r["task"].lower() or any(t in r["task"].lower() for t in kw_tokens)
        ]
        if not matched:
            return {"success": True, "reminders": [], "message": f"'{kw}' ke liye database mein koi saved reminder nahi mila."}
        items = "; ".join(
            f"{r['task']} ({_normalize_ist(datetime.datetime.fromisoformat(r['trigger_at'])).strftime('%d %b %I:%M %p')} IST, {r['status']})"
            for r in matched[:6]
        )
        return {"success": True, "reminders": matched, "message": f"Haan, '{kw}' ke {len(matched)} reminder(s) mile: {items}"}

    if any(k in ql for k in ("next reminder", "agla reminder", "next kab")):
        future = [r for r in db_store.get_pending_reminders()]
        if not future:
            return {"success": True, "reminders": [], "message": "Abhi koi upcoming pending reminder scheduled nahi hai."}
        nxt = future[0]
        dt_str = _normalize_ist(datetime.datetime.fromisoformat(nxt["trigger_at"])).strftime("%d %b %Y %I:%M %p IST")
        return {"success": True, "reminders": [nxt], "message": f"Next reminder '{nxt['task']}' ka hai ({dt_str})."}

    if any(k in ql for k in ("kal ", "tomorrow")):
        rows = db_store.search_reminders_db(date_prefix=tomorrow_iso)
        if not rows:
            return {"success": True, "reminders": [], "message": "Kal ke liye abhi koi reminder saved nahi hai."}
        items = "; ".join(f"{r['task']} ({_normalize_ist(datetime.datetime.fromisoformat(r['trigger_at'])).strftime('%I:%M %p')})" for r in rows)
        return {"success": True, "reminders": rows, "message": f"Kal ({tomorrow_iso}) ke {len(rows)} reminder(s) hain: {items}"}

    if any(k in ql for k in ("aaj ", "today")):
        rows = db_store.search_reminders_db(date_prefix=today_iso)
        if not rows:
            return {"success": True, "reminders": [], "message": "Aaj ke liye koi reminder saved nahi hai."}
        items = "; ".join(f"{r['task']} ({_normalize_ist(datetime.datetime.fromisoformat(r['trigger_at'])).strftime('%I:%M %p')}, {r['status']})" for r in rows)
        return {"success": True, "reminders": rows, "message": f"Aaj ({today_iso}) ke {len(rows)} reminder(s) hain: {items}"}

    if not pending_rems:
        return {"success": True, "reminders": [], "message": "Abhi aapke paas koi pending ya active follow-up reminder nahi hai."}

    summary = "; ".join(
        f"{r['task']} ({_normalize_ist(datetime.datetime.fromisoformat(r['trigger_at'])).strftime('%d %b %I:%M %p')} IST, {r['status']})"
        for r in pending_rems[:8]
    )
    return {"success": True, "reminders": pending_rems, "message": f"Aapke {len(pending_rems)} reminder(s) hain: {summary}"}


def handle_reminder_followup_reply(raw_query: str) -> Optional[Dict]:
    """
    Handle natural follow-up answers when a reminder has fired and is awaiting user feedback:
    - "Abhi nahi hua" -> asks "Theek hai. Kitni der baad yaad dilau?"
    - "30 minute baad" -> snoozes active follow-up reminder cleanly & stops duplicates
    - "Haan ho gaya" -> marks completed and stops all future follow-ups
    """
    db_store.init_db()
    active = db_store.get_active_reminder_followup()
    if not active:
        return None

    ql = (raw_query or "").lower().strip()
    state = active.get("followup_state", "none")

    # Parse snooze duration directly if given ("30 minute baad", "15 min", "1 hour", "2 ghante")
    m_dur = re.search(r"(\d+)\s*(minute|minutes|min|ghante|ghanta|hour|hours|hr|hrs)\b", ql)

    if any(k in ql for k in ("abhi nahi", "nahi hua", "not done", "not yet", "incomplete", "baaki hai", "baki hai", "pending hai", "rehne do abhi")):
        if m_dur:
            amt = int(m_dur.group(1))
            mins = amt * 60 if m_dur.group(2).startswith(("g", "h")) else amt
            res = snooze_reminder(active["id"], minutes=mins)
            return {"success": True, "action": "snoozed", "reminder_id": active["id"], "message": f"Theek hai, '{active['task']}' ka reminder {mins} minute baad ke liye set kar diya."}
        db_store.set_reminder_followup_state(active["id"], "needs_snooze_duration", None, increment_count=False)
        return {"success": True, "action": "ask_snooze", "reminder_id": active["id"], "message": "Theek hai. Kitni der baad yaad dilau?"}

    if state == "needs_snooze_duration" and m_dur:
        amt = int(m_dur.group(1))
        mins = amt * 60 if m_dur.group(2).startswith(("g", "h")) else amt
        snooze_reminder(active["id"], minutes=mins)
        return {"success": True, "action": "snoozed", "reminder_id": active["id"], "message": f"Done! '{active['task']}' ko {mins} minute baad ke liye snooze/update kar diya."}

    if any(k in ql for k in ("haan ho gaya", "ho gaya", "kar liya", "done hai", "complete ho gaya", "completed", "haan complete")) and "nahi" not in ql:
        update_reminder_status(active["id"], "completed")
        return {"success": True, "action": "completed", "reminder_id": active["id"], "message": f"Shabash! '{active['task']}' completed mark kar diya aur future follow-ups band kar diye."}

    if state == "follow_up_due" and ql in ("haan", "yes", "done", "ok done", "ji haan"):
        update_reminder_status(active["id"], "completed")
        return {"success": True, "action": "completed", "reminder_id": active["id"], "message": f"Great! '{active['task']}' completed mark kar diya aur further reminders stop kar diye."}

    if any(k in ql for k in ("dismiss", "cancel reminder", "band kar do reminder", "mat yaad dilana")):
        update_reminder_status(active["id"], "dismissed")
        return {"success": True, "action": "dismissed", "reminder_id": active["id"], "message": f"'{active['task']}' reminder dismiss kar diya."}

    return None


def list_reminders(status_filter: Optional[str] = None) -> List[Dict]:
    db_store.init_db()
    return db_store.list_reminders_db(status_filter=status_filter)


def get_reminder_history(limit: int = 30) -> List[Dict]:
    db_store.init_db()
    return db_store.list_reminder_history(limit=limit)


def edit_reminder(reminder_id: int, task: Optional[str] = None, trigger_at: Optional[datetime.datetime] = None, recurrence: Optional[str] = None) -> Dict:
    db_store.init_db()
    norm_trig = _normalize_ist(trigger_at) if trigger_at else None
    updated = db_store.edit_reminder_db(reminder_id, task=task, trigger_at=norm_trig, recurrence=recurrence)
    if not updated:
        return {"success": False, "message": "Reminder not found."}
    _schedule_reminder_job(int(reminder_id), datetime.datetime.fromisoformat(updated["trigger_at"]))
    return {"success": True, "reminder": updated, "message": f"Reminder '{updated['task']}' updated."}


def delete_reminder(reminder_id: int) -> Dict:
    db_store.init_db()
    try:
        get_scheduler().remove_job(f"reminder_{reminder_id}")
    except Exception:
        pass
    ok = db_store.delete_reminder_db(reminder_id)
    return {"success": ok, "message": "Reminder deleted." if ok else "Reminder not found."}


def snooze_reminder(reminder_id: int, minutes: int = 5) -> Dict:
    db_store.init_db()
    minutes = max(1, min(240, int(minutes)))
    new_time = datetime.datetime.now(IST) + datetime.timedelta(minutes=minutes)
    task_name = db_store.snooze_reminder_db(reminder_id, new_time, minutes)
    if not task_name:
        return {"success": False, "message": "Reminder not found."}
    _schedule_reminder_job(int(reminder_id), new_time)
    return {"success": True, "message": f"Reminder '{task_name}' snoozed for {minutes} minutes.", "trigger_at": new_time.isoformat()}


def update_reminder_status(reminder_id: int, new_status: str) -> Dict:
    if new_status not in ("dismissed", "completed"):
        return {"success": False, "message": "Invalid reminder status."}
    db_store.init_db()
    ok = db_store.update_reminder_status_db(reminder_id, new_status)
    if not ok:
        return {"success": False, "message": "Reminder not found."}
    try:
        get_scheduler().remove_job(f"reminder_{reminder_id}")
    except Exception:
        pass
    return {"success": True, "message": f"Reminder marked {new_status}."}


# ---- Notes (SQLite backed) ----

def take_note(query, speak_out=True):
    note_content = str(query)
    for pat in ("take note", "add note", "write note"):
        note_content = re.sub(rf"\b{re.escape(pat)}\b", "", note_content, flags=re.IGNORECASE)
    note_content = note_content.strip()
    if not note_content:
        msg = "What note would you like me to take?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    db_store.init_db()
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    nid = db_store.add_note_record(note_content)

    msg = f"Note saved: '{note_content}'"
    if speak_out:
        speak("Note saved successfully.")
    log_command(query, msg)
    return {"success": True, "id": nid, "message": msg, "content": note_content, "timestamp": timestamp}


def read_notes(speak_out=True):
    db_store.init_db()
    rows = db_store.list_note_records()
    notes = [
        f"[{r['created_at'][:16].replace('T', ' ')}] {r['content']}"
        for r in rows
    ]
    if not notes:
        msg = "You have no saved notes."
        if speak_out:
            speak(msg)
        return {"success": True, "message": msg, "notes": []}

    msg = f"You have {len(notes)} saved notes."
    if speak_out:
        speak(msg)
        for note in notes[-3:]:
            speak(note)
    return {"success": True, "message": msg, "notes": notes}


def clear_notes(speak_out=True):
    db_store.init_db()
    db_store.clear_note_records()
    msg = "All notes have been cleared."
    if speak_out:
        speak(msg)
    log_command("clear notes", msg)
    return {"success": True, "message": msg}
