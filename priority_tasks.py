import datetime
import re
import threading
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import db_store
from logger import log_command

IST = ZoneInfo("Asia/Kolkata")

_CHECKIN_CTX_LOCK = threading.Lock()
_LAST_CHECKIN_TASK_ID: Optional[int] = None


def _today_ist() -> str:
    return datetime.datetime.now(IST).date().isoformat()


def _infer_priority_level(text: str, index: int) -> str:
    t = text.lower()
    if any(k in t for k in ("critical", "urgent", "must", "asap", "immediately", "zaroori", "bahut important")):
        return "CRITICAL"
    if any(k in t for k in ("high", "important", "submit", "exam", "interview", "deadline")) or index == 0:
        return "HIGH"
    if any(k in t for k in ("low", "optional", "later")):
        return "LOW"
    return "MEDIUM"


def _infer_category(text: str) -> str:
    t = text.lower()
    if any(k in t for k in ("dsa", "java", "python", "aptitude", "assignment", "exam", "study", "notes", "lab", "project")):
        return "study"
    if any(k in t for k in ("interview", "resume", "placement", "meeting", "client", "office", "deploy")):
        return "career"
    if any(k in t for k in ("workout", "walk", "medicine", "gym", "water", "sleep")):
        return "health"
    return "general"


def _extract_deadline_hint(text: str) -> Optional[str]:
    m = re.search(r"\b(?:by|before|till|at|deadline)\s+(\d{1,2}(?::\d{2})?\s*(?:am|pm|baje)?)\b", text, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return None


def _extract_duration_minutes(text: str) -> int:
    m = re.search(r"\b(\d{1,3})\s*(?:min|mins|minute|minutes)\b", text, re.IGNORECASE)
    if m:
        return max(1, int(m.group(1)))
    m_hr = re.search(r"\b(\d{1,2})\s*(?:hr|hrs|hour|hours|ghante)\b", text, re.IGNORECASE)
    if m_hr:
        return max(15, int(m_hr.group(1)) * 60)
    return 0


def parse_and_create_priority_tasks(raw_query: str) -> Dict[str, Any]:
    """
    Extract single or multiple priority tasks from structured Hinglish/English instructions
    with inferred priority levels, deadlines, estimated duration, categories, and SQLite persistence.
    """
    db_store.init_db()
    body = re.sub(r"^(?:hey|ok|hi)?\s*bhumi[:,]?\s*", "", (raw_query or "").strip(), flags=re.IGNORECASE)
    body = re.sub(
        r"^(?:aaj\s+ki\s+priority\s+tasks\s+(?:ye\s+)?(?:hain|hai)|aaj\s+ki\s+priorities\s+(?:set\s+kar\s+do|(?:ye\s+)?(?:hain|hai))|set\s+(?:today'?s\s+)?priority\s+tasks?(?:\s+to)?|add\s+priority\s+task)[:\s\-]*",
        "",
        body,
        flags=re.IGNORECASE,
    ).strip()

    if not body:
        return {
            "success": False,
            "needs_tasks": True,
            "message": "Aaj ki kaun-kaun si priority tasks save karun? List ya numbers mein bataiye (e.g. 1. DSA 2. Assignment 3. Aptitude).",
        }

    if re.search(r"(?:^|\s)\d+[\.\)]\s+", body):
        parts = re.split(r"(?:^|\s)\d+[\.\)]\s+", body)
    elif "\n" in body:
        parts = body.splitlines()
    elif ";" in body:
        parts = body.split(";")
    else:
        parts = [p for p in re.split(r"\s*,\s*|\s+and\s+|\s+aur\s+", body) if p.strip()]

    raw_items = [re.sub(r"^[\-\*\•\s]+", "", p).strip(" .") for p in parts if p and p.strip(" .")]
    if not raw_items:
        return {"success": False, "message": "Priority tasks samajh nahi aaye — please bullet ya numbered list mein bataiye."}

    today = _today_ist()
    saved = []
    missing_deadlines = []
    for idx, item in enumerate(raw_items):
        lvl = _infer_priority_level(item, idx)
        dl = _extract_deadline_hint(item)
        est = _extract_duration_minutes(item)
        cat = _infer_category(item)
        created = db_store.add_priority_task(
            title=item,
            priority_level=lvl,
            task_date=today,
            deadline_at=dl,
            estimated_minutes=est,
            category=cat,
        )
        saved.append(created)
        if not dl:
            missing_deadlines.append(created["title"])

    names = ", ".join(f"{t['title']} [{t['priority_level']}]" for t in saved)
    deadline_note = (
        f" Agar kisi task ka deadline set karna ho (jaise {missing_deadlines[0]}), toh time bata dein."
        if missing_deadlines
        else ""
    )
    msg = f"Aaj ki {len(saved)} priority task(s) save kar di: {names}.{deadline_note}"
    log_command(raw_query, msg)
    return {
        "success": True,
        "tasks": saved,
        "missing_deadlines": missing_deadlines,
        "message": msg,
    }


def get_priorities_overview(task_date: Optional[str] = None) -> Dict[str, Any]:
    db_store.init_db()
    t_date = task_date or _today_ist()
    tasks = db_store.list_priority_tasks(task_date=t_date)
    if not tasks:
        return {
            "success": True,
            "date": t_date,
            "tasks": [],
            "total": 0,
            "completed_count": 0,
            "pending_count": 0,
            "completion_pct": 0,
            "message": "Aaj ke liye abhi koi priority task set nahi hai.",
        }

    total = len(tasks)
    completed = [t for t in tasks if t["status"] == "COMPLETED"]
    pending = [t for t in tasks if t["status"] not in ("COMPLETED", "CANCELLED")]
    avg_pct = round(sum(int(t["progress_pct"]) for t in tasks) / total)
    summary_items = "; ".join(f"{t['title']} ({t['priority_level']}, {t['status']}, {t['progress_pct']}%)" for t in tasks)
    msg = f"Aaj ki {total} priority tasks mein se {len(completed)} complete aur {len(pending)} pending hain (overall {avg_pct}%): {summary_items}"
    return {
        "success": True,
        "date": t_date,
        "tasks": tasks,
        "total": total,
        "completed_count": len(completed),
        "pending_count": len(pending),
        "completion_pct": avg_pct,
        "message": msg,
    }


def _match_priority_task(query_text: str, task_date: Optional[str] = None) -> tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    tasks = db_store.list_priority_tasks(task_date=task_date or _today_ist())
    if not tasks:
        return None, []
    q = query_text.lower()
    scored = []
    for t in tasks:
        words = [w for w in re.findall(r"[a-zA-Z0-9]+", t["title"].lower()) if len(w) >= 3 and w not in {"complete", "karna", "karni", "submit", "practice", "task"}]
        if not words:
            words = [w for w in re.findall(r"[a-zA-Z0-9]+", t["title"].lower()) if len(w) >= 2]
        hits = sum(1 for w in words if w in q)
        if hits > 0:
            scored.append((hits, t))
    if not scored:
        return None, []
    scored.sort(key=lambda x: x[0], reverse=True)
    top_score = scored[0][0]
    top_matches = [t for sc, t in scored if sc == top_score]
    if len(top_matches) == 1:
        return top_matches[0], top_matches
    return None, top_matches


def handle_priority_progress_update(raw_query: str) -> Dict[str, Any]:
    """
    Update priority task progress/status ONLY from explicit clear user evidence.
    Also resolves contextual replies ("Ab 80% ho gaya") right after a proactive check-in.
    """
    global _LAST_CHECKIN_TASK_ID
    db_store.init_db()
    q = (raw_query or "").lower().strip()
    matched, candidates = _match_priority_task(q)

    if len(candidates) > 1:
        names = ", ".join(c["title"] for c in candidates)
        return {
            "success": False,
            "ambiguous": True,
            "candidates": [c["title"] for c in candidates],
            "message": f"Multiple priority tasks match hue: {names}. Clear naam batayein kis task ko update karun?",
        }

    # Resolve active check-in task when user responds without repeating task title ("Ab 80% ho gaya")
    if not matched:
        with _CHECKIN_CTX_LOCK:
            last_id = _LAST_CHECKIN_TASK_ID
        if last_id:
            all_today = db_store.list_priority_tasks(task_date=_today_ist())
            matched = next((t for t in all_today if t["id"] == last_id and t["status"] not in ("COMPLETED", "CANCELLED")), None)

    if not matched:
        return {
            "success": False,
            "message": "Aaj ki list mein matching priority task nahi mila.",
        }

    before_pct = int(matched.get("progress_pct") or 0)

    def _finish(updated_row: Dict[str, Any], message_txt: str) -> Dict[str, Any]:
        global _LAST_CHECKIN_TASK_ID
        db_store.log_priority_checkin(
            updated_row["id"],
            updated_row["title"],
            "user_progress_update",
            user_reply=raw_query,
            progress_before=before_pct,
            progress_after=int(updated_row["progress_pct"]),
        )
        if updated_row["status"] in ("COMPLETED", "CANCELLED"):
            with _CHECKIN_CTX_LOCK:
                if _LAST_CHECKIN_TASK_ID == updated_row["id"]:
                    _LAST_CHECKIN_TASK_ID = None
        overview = get_priorities_overview()
        return {
            "success": True,
            "task": updated_row,
            "remaining_pending": overview["pending_count"],
            "message": f"{message_txt} (Ab {overview['pending_count']} task(s) pending hain.)",
        }

    m_pct = re.search(r"(\d{1,3})\s*(?:%|percent|pratishat)", q)
    if m_pct:
        pct = max(0, min(100, int(m_pct.group(1))))
        st = "COMPLETED" if pct == 100 else ("NOT_STARTED" if pct == 0 else "PARTIALLY_COMPLETED")
        updated = db_store.update_priority_task(matched["id"], status=st, progress_pct=pct)
        return _finish(updated, f"'{updated['title']}' progress {pct}% ({st}) update ho gaya.")

    if any(k in q for k in ("abhi start nahi", "start nahi", "not started", "pending kar", "mark pending", "reset")):
        updated = db_store.update_priority_task(matched["id"], status="NOT_STARTED", progress_pct=0)
        return _finish(updated, f"'{updated['title']}' ko pending (NOT_STARTED, 0%) mark kar diya.")

    if any(k in q for k in ("block", "blocked", "atka", "stuck")):
        updated = db_store.update_priority_task(matched["id"], status="BLOCKED")
        return _finish(updated, f"'{updated['title']}' ko BLOCKED mark kar diya. Kis cheez par help chahiye?")

    if any(k in q for k in ("cancel", "cancelled", "hatao")):
        updated = db_store.update_priority_task(matched["id"], status="CANCELLED")
        return _finish(updated, f"'{updated['title']}' ko CANCELLED mark kar diya.")

    if any(k in q for k in ("shuru", "in progress", "chal raha", "working on")):
        pct = max(10, int(matched.get("progress_pct") or 20))
        updated = db_store.update_priority_task(matched["id"], status="IN_PROGRESS", progress_pct=pct)
        return _finish(updated, f"'{updated['title']}' IN_PROGRESS ({pct}%) update ho gaya.")

    if re.search(r"\b(complete|completed|done|finished|khatam|finish)\b", q) and not any(neg in q for neg in ("nahi", "not ", "incomplete", "pending")):
        updated = db_store.update_priority_task(matched["id"], status="COMPLETED", progress_pct=100)
        return _finish(updated, f"Shabash! '{updated['title']}' 100% COMPLETED mark kar diya.")

    return {
        "success": False,
        "require_clarification": True,
        "task": matched,
        "message": f"'{matched['title']}' par kitna progress hua (% mein ya complete/pending batayein)? Bina clear confirmation ke main complete mark nahi karti.",
    }


def generate_smart_checkin_prompt(bypass_interval: bool = False) -> Optional[Dict[str, Any]]:
    """Return ONE concise check-in about genuinely pending tasks (never completed ones), honoring sleep & DND."""
    global _LAST_CHECKIN_TASK_ID
    from lifecycle import AssistantState, lifecycle

    if not db_store.get_setting("priority_checkin_enabled", True):
        return None
    if lifecycle.state != AssistantState.ACTIVE_CONVERSATION or lifecycle.is_silent_mode():
        return None

    tasks = db_store.list_priority_tasks(task_date=_today_ist())
    pending = [t for t in tasks if t["status"] in ("NOT_STARTED", "IN_PROGRESS", "PARTIALLY_COMPLETED", "BLOCKED")]
    if not pending:
        return None

    interval_min = max(1, int(db_store.get_setting("priority_checkin_interval_min", 90) or 90))
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    eligible = []
    for t in pending:
        last_ci = t.get("last_checkin_at")
        if last_ci and not bypass_interval:
            prev_dt = datetime.datetime.fromisoformat(last_ci)
            if prev_dt.tzinfo is None:
                prev_dt = prev_dt.replace(tzinfo=datetime.timezone.utc)
            if (now_utc - prev_dt).total_seconds() < interval_min * 60:
                continue
        eligible.append(t)

    if not eligible:
        return None

    focus_task = eligible[0]
    db_store.mark_priority_checkin(focus_task["id"])
    with _CHECKIN_CTX_LOCK:
        _LAST_CHECKIN_TASK_ID = int(focus_task["id"])

    last_txt = f" Last update {focus_task['progress_pct']}% tha." if int(focus_task["progress_pct"] or 0) > 0 else ""
    msg = (
        f"Tumhari {len(pending)} priority task(s) abhi pending hain. "
        f"'{focus_task['title']}' ({focus_task['priority_level']}, {focus_task['progress_pct']}%) kitna complete hua?{last_txt}"
    )
    db_store.log_priority_checkin(
        focus_task["id"],
        focus_task["title"],
        msg,
        user_reply="",
        progress_before=int(focus_task["progress_pct"] or 0),
        progress_after=int(focus_task["progress_pct"] or 0),
    )
    return {"task": focus_task, "pending_count": len(pending), "message": msg}


def get_productivity_report(scope: str = "daily") -> Dict[str, Any]:
    """Generate comprehensive daily or 7-day weekly productivity summary without modifying deadlines."""
    db_store.init_db()
    today_dt = datetime.datetime.now(IST).date()
    today_iso = today_dt.isoformat()

    if scope == "weekly":
        start_iso = (today_dt - datetime.timedelta(days=6)).isoformat()
        tasks = db_store.get_priority_tasks_range(start_iso, today_iso)
        period_label = f"Weekly ({start_iso} to {today_iso})"
    else:
        tasks = db_store.list_priority_tasks(task_date=today_iso)
        period_label = f"Daily ({today_iso})"

    total = len(tasks)
    completed = [t for t in tasks if t["status"] == "COMPLETED"]
    pending = [t for t in tasks if t["status"] in ("NOT_STARTED", "IN_PROGRESS", "PARTIALLY_COMPLETED", "BLOCKED")]
    overdue = [t for t in db_store.list_priority_tasks(include_all=True) if t["task_date"] < today_iso and t["status"] in ("NOT_STARTED", "IN_PROGRESS", "PARTIALLY_COMPLETED", "BLOCKED")]
    important_unfinished = [t for t in pending if t["priority_level"] in ("CRITICAL", "HIGH")]
    avg_pct = round(sum(int(t["progress_pct"]) for t in tasks) / total) if total else 0

    msg = (
        f"{period_label} Report: Total {total} tasks created, {len(completed)} completed, {len(pending)} pending "
        f"(completion {avg_pct}%), aur {len(overdue)} pichhle dinon se overdue tasks hain."
    )
    if important_unfinished:
        msg += " Unfinished important work: " + ", ".join(t["title"] for t in important_unfinished[:4]) + "."
    if overdue:
        msg += " Kal ke pending tasks carry forward karne ke liye 'carry forward priorities' bol sakte hain."

    return {
        "success": True,
        "scope": scope,
        "period": period_label,
        "total_tasks": total,
        "completed_tasks": len(completed),
        "pending_tasks": len(pending),
        "overdue_tasks": len(overdue),
        "completion_pct": avg_pct,
        "important_unfinished": important_unfinished,
        "overdue_items": overdue,
        "checkin_history": db_store.list_priority_checkin_history(limit=15),
        "message": msg,
    }


def carry_forward_pending_tasks(confirmed: bool = False, from_date: Optional[str] = None, to_date: Optional[str] = None) -> Dict[str, Any]:
    """Copy unfinished priority tasks to next day ONLY with explicit user confirmation."""
    db_store.init_db()
    today_dt = datetime.datetime.now(IST).date()
    src_date = from_date or (today_dt - datetime.timedelta(days=1)).isoformat()
    dst_date = to_date or today_dt.isoformat()
    src_tasks = db_store.list_priority_tasks(task_date=src_date)
    incomplete = [t for t in src_tasks if t["status"] in ("NOT_STARTED", "IN_PROGRESS", "PARTIALLY_COMPLETED", "BLOCKED")]
    if not incomplete:
        return {"success": True, "moved": 0, "message": f"{src_date} ke koi incomplete priority tasks nahi mile."}

    if not confirmed:
        names = ", ".join(t["title"] for t in incomplete)
        token = db_store.create_pending_action(
            "carry_forward_priorities",
            {"from_date": src_date, "to_date": dst_date},
            f"Carry forward {len(incomplete)} pending tasks from {src_date} to {dst_date}",
        )
        return {
            "success": False,
            "require_confirmation": True,
            "confirmation_token": token,
            "pending_count": len(incomplete),
            "message": f"{src_date} ke {len(incomplete)} incomplete tasks hain ({names}). Confirm karein kya inhe {dst_date} mein carry forward kar doon?",
        }

    existing_dst = {t["title"].lower() for t in db_store.list_priority_tasks(task_date=dst_date)}
    moved = 0
    for t in incomplete:
        if t["title"].lower() not in existing_dst:
            db_store.add_priority_task(
                t["title"],
                priority_level=t["priority_level"],
                task_date=dst_date,
                deadline_at=t.get("deadline_at"),
                estimated_minutes=int(t.get("estimated_minutes") or 0),
                category=str(t.get("category") or "general"),
            )
            moved += 1
    return {"success": True, "moved": moved, "message": f"{moved} pending priority task(s) {dst_date} mein carry forward ho gaye."}
