import datetime
import os
import re
import sys
import urllib.parse
import pyjokes
import wikipedia
from dotenv import load_dotenv

import browser as browser_mod
import db_store
import file_manager as file_mod
import logger as logger_mod
import multimedia as media_mod
import news as news_mod
import priority_tasks
import productivity as prod_mod
import system as system_mod
import utility as util_mod
import vision_ocr
import voice as voice_mod
import weather as weather_mod
import ai_gemini
from avatar_state import avatar_manager
from logger import log_command, log_error, log_info
from lifecycle import AssistantState, is_directed_app_shutdown, is_directed_goodbye, lifecycle
from perf_monitor import perf_monitor
from personality import personality_engine
import proactive_engine
from voice import speak, takeCommand
from whatsapp_service import whatsapp_service

load_dotenv()

WAKE_WORD_STRIP_PATTERNS = [
    r"^(?:hey|ok|okay|hi|hello|suno|oye|sun|yo|he|ha|arre|are|हे|है|ए|हाय|ओके|सुनो|ओये|अरे)\s+(?:bh?[uo]{1,2}m[iey]{1,3}|bhumi|bhoomi|boomi|bumi|bhumika|bhoomika|bhomi|bhoomee|bhumee|phoomi|phumi|bhoom|bhum|nova|भूमि|भूमी|भुमि|भुमी|भूमिका|भुमिका|भोमी|बुमी|भूमे)(?:\s+(?:ji|जी|please|plz))?[\s,:!.\-।]*",
    r"^(?:bh?[uo]{1,2}m[iey]{1,3}|bhumi|bhoomi|boomi|bumi|bhumika|bhoomika|bhomi|bhoomee|bhumee|phoomi|phumi|bhoom|bhum|nova|भूमि|भूमी|भुमि|भुमी|भूमिका|भुमिका|भोमी|बुमी|भूमे)(?:\s+(?:ji|जी|please|plz))?[\s,:!.\-।]+",
    r"[\s,!.\-।]+(?:bh?[uo]{1,2}m[iey]{1,3}|bhumi|bhoomi|boomi|bumi|bhomi|bhoomee|bhumee|भूमि|भूमी|भुमि|भुमी|nova)(?:\s+(?:जी|ji))?$",
]


def wishMe(speak_output=True):
    """Greet user warmly as BHUMI based on time of day."""
    hour = datetime.datetime.now().hour
    if 5 <= hour < 12:
        greeting = "Good Morning!"
        mood = "cheerful"
    elif 12 <= hour < 17:
        greeting = "Good Afternoon!"
        mood = "warm"
    elif 17 <= hour < 22:
        greeting = "Good Evening!"
        mood = "warm"
    else:
        greeting = "अरे इतनी रात को!"
        mood = "empathetic"

    msg = f"{greeting} मैं भूमि हूँ, आपकी intelligent AI companion। बताइए आज क्या मदद करूँ?"
    if speak_output:
        speak(msg)
    log_info("BHUMI AI Assistant started.")
    return {"success": True, "message": msg, "greeting": greeting, "mood": mood}


def normalize_query(raw_query: str) -> str:
    """
    Cleans raw voice/text input:
    - Removes punctuation
    - Normalizes Hindi Devanagari keywords
    - Strips BHUMI / NOVA wake words cleanly
    - Removes conversational filler prefixes/suffixes
    """
    if not raw_query:
        return ""

    q = raw_query.lower().strip()
    # Preserve Devanagari matras/combining marks while trimming punctuation
    q = re.sub(r"^[\s.,?!:;\"'()\[\]\-।]+|[\s.,?!:;\"'()\[\]\-।]+$", "", q)

    for pattern in WAKE_WORD_STRIP_PATTERNS:
        q = re.sub(pattern, "", q, flags=re.IGNORECASE).strip()

    devanagari_map = {
        "भूमि": "bhumi",
        "भूमिका": "bhumi",
        "यूट्यूब": "youtube",
        "गूगल": "google",
        "नोटपैड": "notepad",
        "कैलकुलेटर": "calculator",
        "कैमरा": "camera",
        "स्क्रीनशॉट": "screenshot",
        "मौसम": "weather",
        "समय": "time",
        "तारीख": "date",
        "इंस्टाग्राम": "instagram",
        "व्हाट्सएप": "whatsapp",
        "खोलो": "kholo",
        "चलाओ": "chalao",
    }
    for dev, eng in devanagari_map.items():
        q = q.replace(dev, eng)

    for pattern in WAKE_WORD_STRIP_PATTERNS:
        q = re.sub(pattern, "", q, flags=re.IGNORECASE).strip()

    prefixes = [
        r"^(please|could you please|can you please|can you|could you|would you)\s+",
        r"^(i want to|i need to|help me to|help me)\s+",
        r"^(tell me|show me|give me|check)\s+(the\s+)?",
        r"^(what is|whats|what's)\s+(the\s+)?",
        r"^(kripya|kripya karke|zara|ek kaam kar|ek kaam karo|please yaar|yaar)\s+",
    ]
    for pattern in prefixes:
        q = re.sub(pattern, "", q, flags=re.IGNORECASE).strip()

    q = re.sub(r"[\s,]+(please|bhumi|nova|now|for me|today|batao|bataiye|kar do|kardo|na)$", "", q, flags=re.IGNORECASE).strip()
    q = re.sub(r"\s+", " ", q)
    return q


def execute_confirmed_action(token: str = None, chosen_recipient: str = None, approve: bool = True) -> dict:
    """Resolve and execute or cancel a pending confirmation action safely."""
    pending = db_store.get_latest_pending_action(token)
    if not pending:
        return {"success": False, "message": "Koi pending confirmation nahi hai."}

    consumed = db_store.consume_pending_action(pending["token"])
    if not consumed:
        return {"success": False, "message": "Confirmation expire ho gaya ya pehle use ho chuka hai."}

    if not approve:
        return {"success": True, "cancelled": True, "message": "Thik hai, action cancel kar diya gaya."}

    atype = consumed["action_type"]
    payload = consumed["payload"]
    if atype == "whatsapp_send":
        rec = chosen_recipient or payload.get("recipient", "")
        return whatsapp_service.send_message(rec, payload.get("message", ""), confirmed=True, require_confirm_on_sensitive=False)
    if atype == "whatsapp_call":
        rec = chosen_recipient or payload.get("recipient", "")
        return whatsapp_service.call_contact(rec, video=bool(payload.get("video", False)), confirmed=True)
    if atype == "delete_file":
        return file_mod.delete_file(payload.get("query", ""), confirmed=True, speak_out=False)
    if atype == "rename_file":
        return file_mod.rename_file(payload.get("query", ""), confirmed=True, speak_out=False)
    if atype == "close_app":
        return system_mod.close_app(payload.get("query", ""), confirmed=True, speak_out=False)
    if atype == "lock_pc":
        return system_mod.lock_pc(confirmed=True, speak_out=False)
    if atype == "sleep_pc":
        return system_mod.sleep_pc(confirmed=True, speak_out=False)
    if atype == "hibernate_pc":
        return system_mod.hibernate_pc(confirmed=True, speak_out=False)
    if atype == "empty_recycle_bin":
        return system_mod.empty_recycle_bin(confirmed=True, speak_out=False)
    if atype == "carry_forward_priorities":
        return priority_tasks.carry_forward_pending_tasks(
            confirmed=True,
            from_date=payload.get("from_date"),
            to_date=payload.get("to_date"),
        )
    if atype == "application_shutdown":
        lifecycle.begin_application_shutdown()
        voice_mod.stop_wake_listener()
        voice_mod.clear_audio_buffers()
        whatsapp_service.stop_polling()
        prod_mod.shutdown_scheduler()
        return {
            "success": True,
            "app_exit": True,
            "exit": True,
            "lifecycle_state": lifecycle.state.value,
            "message": "BHUMI AI safely shut down ho raha hai. Take care!",
        }
    if atype == "organize_folder":
        return file_mod.organize_folder(payload.get("folder", "downloads"), confirmed=True, speak_out=False)
    return {"success": False, "message": f"Unsupported pending action: {atype}"}


def _strip_wake_preserve_case(raw_query: str) -> str:
    text = (raw_query or "").strip().strip(".,!?।")
    for pattern in WAKE_WORD_STRIP_PATTERNS:
        text = re.sub(pattern, "", text, flags=re.IGNORECASE).strip()
    return text.strip(" ,.!?;:-।")


def _clean_wa_message_tail(text: str) -> str:
    t = (text or "").strip().strip('"').strip("'")
    t = re.sub(
        r"\s+(?:bol\s*(?:do|de)|bhej\s*(?:do|de)|send\s+kar\s*(?:do|de)|likh\s*(?:do|de)|kar\s*(?:do|de))$",
        "",
        t,
        flags=re.IGNORECASE,
    ).strip()
    return t


def _clean_wa_recipient(raw: str) -> str:
    t = (raw or "").strip()
    t = re.sub(r"\s+(?:naam\s+ke\s+contact|name\s+ke\s+contact|naam\s+wale\s+contact|ke\s+contact|contact|bhai|bro)$", "", t, flags=re.IGNORECASE).strip()
    t = re.sub(r"^(?:contact|mr|ms|mrs)\.?\s+", "", t, flags=re.IGNORECASE).strip()
    return t


def _auto_enable_live_whatsapp_if_requested() -> None:
    """Enable WhatsApp automation seamlessly on live interactive user commands (never during pytest)."""
    if os.getenv("PYTEST_CURRENT_TEST"):
        return
    if not whatsapp_service.is_enabled():
        db_store.set_setting("whatsapp_enabled", True)
        whatsapp_service.start_polling()


def _strip_leading_whatsapp_prefaces(text: str) -> str:
    """Strip conversational prefaces like 'main bol raha hun' or 'open whatsapp and' cleanly."""
    t = (text or "").strip()
    patterns = (
        r"^(?:main\s+(?:bol|kah|keh)\s+raha\s+(?:hun|hoon)|maine\s+kaha|suno|sun|zara|please|plz|ek\s+kaam\s+karo?|ek\s+kaam\s+kar|listen|hey)\s*(?:ki|that|:|,)?\s*",
        r"^(?:open\s+whatsapp(?:\s+desktop)?\s*(?:and|aur|,)\s*|whatsapp\s+(?:kholo|khol\s*do|khol\s*de|khol\s*ke|open\s+kar(?:o|ke|do|de)?)\s*(?:and|aur|,)?\s*)",
    )
    for _ in range(3):
        prev = t
        for pat in patterns:
            t = re.sub(pat, "", t, flags=re.IGNORECASE).strip()
        if t == prev:
            break
    return t


def _handle_whatsapp_intent(raw_query: str, query: str) -> dict | None:
    """Handle natural Hinglish/English WhatsApp queries, interactive ask-read-reply flow, calls, and sends."""
    body_case = _strip_wake_preserve_case(raw_query)
    body_clean = _strip_leading_whatsapp_prefaces(body_case)
    norm_clean = query.strip(" .,!?।")

    if "whatsapp" in norm_clean and any(v in norm_clean for v in ("enable", "connect", "chalu", "on kar", "start kar", "launch cdp")):
        _auto_enable_live_whatsapp_if_requested()
        if os.getenv("PYTEST_CURRENT_TEST"):
            db_store.set_setting("whatsapp_enabled", True)
            res = {"success": True, "message": "WhatsApp integration enable ho gaya hai."}
        else:
            st = whatsapp_service.get_status(refresh=True)
            if st.get("connected"):
                res = {"success": True, "message": "WhatsApp integration enabled aur connected hai!"}
            else:
                res = whatsapp_service.launch_whatsapp_browser()
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

    # 0. Interactive multi-turn WhatsApp Inbox State: ASK_READ -> AWAIT_REPLY / AWAIT_SEND_TEXT
    pending_wa = whatsapp_service.get_pending_inbox_state()
    if pending_wa:
        stage = pending_wa.get("stage")
        if stage == "ASK_READ":
            yes_set = {
                "haan", "ha", "han", "yes", "yeah", "yup", "ok", "okay", "ji", "haan ji",
                "read", "read karo", "read kar", "read kar do", "read kar de",
                "haan read karo", "ha read kar", "padho", "padh do", "padh de",
                "padh ke sunao", "sunao", "batao", "kya hai", "kya likha hai",
            }
            no_set = {"nahi", "no", "na", "mat", "mat padho", "rehne do", "rehne de", "skip", "cancel", "baad mein"}
            if norm_clean in yes_set:
                res = whatsapp_service.accept_read_offered_message()
                return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)
            if norm_clean in no_set:
                res = whatsapp_service.decline_pending_inbox_state()
                return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

        elif stage == "AWAIT_REPLY":
            cancel_set = {"nahi", "no", "na", "mat bhejo", "rehne do", "rehne de", "cancel", "skip", "baad mein", "abhi nahi"}
            is_unrelated_cmd = any(
                k in norm_clean
                for k in (
                    "open ", "kholo", "khol do", "what time", "time kya", "reminder", "yaad dila",
                    "follow up", "whatsapp par", "ko whatsapp", "ko call", "call ", "lock pc",
                    "bye", "goodbye", "so jao", "permission", "weather", "calculator", "notepad",
                )
            )
            if norm_clean in cancel_set:
                res = whatsapp_service.decline_pending_inbox_state()
                return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)
            if any(k in norm_clean for k in ("suggest reply", "reply suggest", "kya reply")):
                res = whatsapp_service.suggest_reply(pending_wa.get("chat_title"))
                return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)
            if not is_unrelated_cmd and body_case:
                cleaned_reply = re.sub(
                    r"^(?:(?:haan|ha|yes|ok|okay)\s+)?(?:usko|unko|use|inhe|unhe|inhein|unhein)?\s*(?:reply|bol|likh|bhej|send|message)?\s*(?:kar\s*(?:do|de)|do|de|karein)?\s*(?:ki|that|:)?\s*",
                    "",
                    body_case,
                    flags=re.IGNORECASE,
                ).strip()
                cleaned_reply = _clean_wa_message_tail(cleaned_reply) or body_case
                whatsapp_service.clear_pending_inbox_state()
                res = whatsapp_service.send_message(pending_wa["chat_title"], cleaned_reply)
                return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

        elif stage == "AWAIT_SEND_TEXT":
            cancel_set = {"nahi", "no", "cancel", "rehne do", "skip"}
            if norm_clean in cancel_set:
                whatsapp_service.clear_pending_inbox_state()
                return _enrich_response({"success": True, "message": "Theek hai, message cancel kar diya.", "category": "whatsapp"}, raw_query)
            is_unrelated_cmd = any(k in norm_clean for k in ("open ", "what time", "bye", "goodbye", "call "))
            if not is_unrelated_cmd and body_case:
                msg_text = _clean_wa_message_tail(body_case) or body_case
                whatsapp_service.clear_pending_inbox_state()
                res = whatsapp_service.send_message(pending_wa["chat_title"], msg_text)
                return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

    if any(k in query for k in ["kisne message kiya", "who messaged", "who sent message", "kiska message", "whatsapp par kisne"]):
        if "whatsapp" in query:
            _auto_enable_live_whatsapp_if_requested()
        res = whatsapp_service.query_who_messaged()
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

    if ("unread" in query and any(k in query for k in ["summarize", "summary", "messages", "batao", "padho", "kya"])) or "unread messages summarize" in query:
        res = whatsapp_service.summarize_unread()
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

    if any(k in query for k in ["reply suggest", "suggest reply", "suggest a reply", "iska reply"]):
        res = whatsapp_service.suggest_reply()
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

    if "last message" in query and "reply" not in query and any(k in query for k in ["kya", "what", "read", "batao", "show", "sunao"]):
        res = whatsapp_service.query_last_message()
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

    m_contact_q = re.match(r"^(?:whatsapp\s+(?:par|pe)\s+)?(.+?)\s+(?:ne\s+kya\s+(?:bheja|likha|bola|message\s+kiya)|ka\s+(?:last\s+)?message)$", body_case, re.IGNORECASE)
    if not m_contact_q:
        m_contact_q = re.match(r"^(?:messages\s+from|read\s+whatsapp\s+from)\s+(.+)$", body_case, re.IGNORECASE)
    if m_contact_q:
        contact = m_contact_q.group(1).strip()
        if contact.lower() not in ("whatsapp", "unread", "last"):
            res = whatsapp_service.query_contact_messages(contact)
            return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

    m_search_wa = re.match(r"^(?:search\s+whatsapp\s+(?:for\s+)?|whatsapp\s+search\s+)(.+)$", body_case, re.IGNORECASE)
    if m_search_wa:
        kw = m_search_wa.group(1).strip()
        res = whatsapp_service.search_messages(keyword=kw)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

    if "last message" in query and "reply" in query:
        m_last_body = re.search(r"reply\s+(?:kar\s*(?:do|de)|karein|karo)\s*(?:ki|that|:)?\s*(.+)$", body_case, re.IGNORECASE)
        if m_last_body and m_last_body.group(1).strip():
            msg_text = _clean_wa_message_tail(m_last_body.group(1))
            res = whatsapp_service.send_message("__last__", msg_text)
        else:
            res = whatsapp_service.suggest_reply()
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

    # Voice/Video WhatsApp Call Patterns ("whatsapp par rahul ko call lagao", "rahul ko video call kar de", "call rahul on whatsapp", "call Manish")
    if re.search(r"\bcall\b", query) and not any(q in query for q in ("what is ", "who is ", "remember ", "remind", "reminder")):
        is_video = "video" in query
        call_rec = None
        mc1 = re.match(
            r"^(?:whatsapp\s+(?:par|pe)\s+)?(.+?)\s+ko\s+(?:whatsapp\s+(?:par|pe)\s+)?(?:video\s+|voice\s+|audio\s+)?(?:call|phone)\s+(?:lagao|laga\s*do|laga\s*de|kar\s*do|kar\s*de|karo|karna|kardo|karde|kar)(?:\s+(?:on\s+)?whatsapp(?:\s+(?:par|pe))?)?$",
            body_clean,
            re.IGNORECASE,
        )
        mc2 = re.match(
            r"^(?:whatsapp\s+(?:video\s+|voice\s+|audio\s+)?call|video\s+call|voice\s+call|audio\s+call|call)\s+(?:to\s+)?(.+?)(?:\s+(?:on\s+)?whatsapp(?:\s+(?:par|pe))?)?$",
            body_clean,
            re.IGNORECASE,
        )
        if mc1:
            call_rec = _clean_wa_recipient(mc1.group(1))
        elif mc2:
            cand = re.sub(r"\s+(?:on\s+whatsapp|par|pe|ko)$", "", mc2.group(1).strip(), flags=re.IGNORECASE).strip()
            cand = _clean_wa_recipient(cand)
            if cand and cand.lower() not in ("me", "back", "kar", "karo", "lagao", "whatsapp") and len(cand.split()) <= 4:
                call_rec = cand
        if call_rec:
            _auto_enable_live_whatsapp_if_requested()
            res = whatsapp_service.call_contact(call_rec, video=is_video)
            return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

    # Compose prompt without text yet ("whatsapp par rahul ko message karna hai")
    m_compose = re.match(
        r"^(?:whatsapp\s+(?:par|pe)\s+)?(.+?)\s+ko\s+(?:whatsapp\s+(?:par|pe)\s+)?(?:message|msg)\s+(?:karna\s+hai|bhejna\s+hai|karo|bhejo)$",
        body_clean,
        re.IGNORECASE,
    )
    if m_compose:
        rec_c = _clean_wa_recipient(m_compose.group(1))
        if rec_c and rec_c.lower() not in ("kisi", "kis", "mujhe"):
            _auto_enable_live_whatsapp_if_requested()
            res = whatsapp_service.begin_compose_for(rec_c)
            return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

    m1 = re.match(
        r"^(?:whatsapp\s+(?:par|pe)\s+)?(.+?)\s+ko\s+(?:whatsapp\s+(?:par|pe)\s+)?(?:message|msg|reply)\s+(?:kar\s*(?:do|de)|bhej\s*(?:do|de)|send\s+kar\s*(?:do|de)|likh\s*(?:do|de)|karein|karo|bhejo|kar)\s*(?:ki|that|:)?\s*(.+)$",
        body_clean,
        re.IGNORECASE,
    )
    m2 = re.match(
        r"^(?:whatsapp\s+(?:par|pe)\s+)?(.+?)\s+ko\s+(?:whatsapp\s+(?:par|pe)\s+)?(.+?)\s+(?:bol\s*(?:do|de)|bhej\s*(?:do|de)|send\s+kar\s*(?:do|de)|likh\s*(?:do|de)|kar\s*(?:do|de)|bata\s*(?:do|de))$",
        body_clean,
        re.IGNORECASE,
    )
    m3 = re.match(
        r"^(?:send\s+(?:a\s+)?whatsapp(?:\s+message)?\s+to|whatsapp\s+(?:message\s+)?to|reply\s+to|message)\s+(.+?)\s+(?:saying|that|ki|:)\s+(.+)$",
        body_clean,
        re.IGNORECASE,
    )
    m4 = None
    if not (m1 or m2 or m3):
        # Match bare English conversational form: "message Manish main sahi hun" or "whatsapp message Manish hello"
        m4 = re.match(
            r"^(?:whatsapp\s+)?(?:message|msg)\s+([a-zA-Z0-9\u0900-\u097F._+]{2,25})\s+(.+)$",
            body_clean,
            re.IGNORECASE,
        )

    recipient = None
    msg_text = None
    if m1:
        recipient, msg_text = _clean_wa_recipient(m1.group(1)), _clean_wa_message_tail(m1.group(2))
    elif m2:
        cand_rec = _clean_wa_recipient(m2.group(1))
        cand_msg = _clean_wa_message_tail(m2.group(2))
        non_wa_targets = ("computer", "pc", "folder", "file", "volume", "brightness", "reminder", "task", "todo", "note", "alarm", "timer", "memory", "priority", "calculator", "notepad", "chrome", "youtube")
        non_wa_actions = ("snooze", "delete", "remove", "hata", "cancel", "complete", "yaad", "yad", "dila", "open", "khol")
        if "whatsapp" in query or (
            not any(w in cand_rec.lower() for w in non_wa_targets)
            and not any(w in cand_msg.lower() for w in non_wa_actions)
        ):
            recipient, msg_text = cand_rec, cand_msg
    elif m3:
        recipient, msg_text = _clean_wa_recipient(m3.group(1)), _clean_wa_message_tail(m3.group(2))
    elif m4:
        cand_rec = _clean_wa_recipient(m4.group(1))
        cand_msg = _clean_wa_message_tail(m4.group(2))
        if cand_rec.lower() not in ("kar", "karo", "bhej", "bhejo", "send", "to", "me", "read", "check", "par", "pe", "kya") and cand_msg:
            recipient, msg_text = cand_rec, cand_msg

    # Explicit "WhatsApp check karo" / "kiska naya message aaya hai" -> check unread/toasts & ask before reading!
    if not (recipient and msg_text) and "whatsapp" in norm_clean and any(
        k in norm_clean for k in ("check", "read", "padh", "naya message", "koi message", "message aaya", "messages")
    ):
        _auto_enable_live_whatsapp_if_requested()
        self_poll = whatsapp_service.poll_once(speak_incoming=False)
        pending_now = whatsapp_service.get_pending_inbox_state()
        if pending_now and pending_now.get("stage") == "ASK_READ":
            ask_msg = f"{pending_now['sender']} ka WhatsApp par naya message aaya hai, read karun?"
            return _enrich_response(
                {
                    "success": True,
                    "message": ask_msg,
                    "category": "whatsapp",
                    "data": {"pending_inbox": pending_now, "ask_read": True, "awaiting_read_confirm": True},
                },
                raw_query,
            )
        msgs_u = db_store.list_whatsapp_messages(unread_only=True, limit=5)
        if not msgs_u:
            msgs_u = [m for m in db_store.list_whatsapp_messages(limit=5) if m.get("direction") == "incoming"]
        if not msgs_u and os.name == "nt" and not os.getenv("PYTEST_CURRENT_TEST"):
            qwm = whatsapp_service.query_who_messaged()
            msgs_u = list((qwm or {}).get("messages") or [])
        if msgs_u:
            offer = whatsapp_service.set_pending_inbox_offer(msgs_u[0])
            ask_msg = f"{offer['sender']} ka WhatsApp par naya message aaya hai, read karun?"
            return _enrich_response(
                {
                    "success": True,
                    "message": ask_msg,
                    "category": "whatsapp",
                    "data": {"pending_inbox": offer, "ask_read": True, "awaiting_read_confirm": True},
                },
                raw_query,
            )
        return _enrich_response({"success": True, "message": "Abhi WhatsApp par koi naya unread message nahi mila.", "category": "whatsapp", "data": self_poll}, raw_query)

    if recipient and msg_text:
        _auto_enable_live_whatsapp_if_requested()
        res = whatsapp_service.send_message(recipient, msg_text)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

    return None


def _repair_response_unicode(text: str) -> str:
    value = str(text or "")
    if "à" not in value and "â" not in value:
        return value
    try:
        return value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value


def _enrich_response(
    res: dict,
    raw_query: str,
    emotion: str = None,
    mood: str = None,
    followup: str = "",
    tts_text: str = "",
    avatar_expression: str = None,
    avatar_state: str = None,
    gesture: str = None,
    personality_meta: dict = None,
) -> dict:
    """Attach consistent emotion, mood, synchronized avatar expression, gesture, lifecycle state, and confirmation metadata."""
    fast_u, fast_b = ai_gemini.detect_user_emotion_fast(raw_query)
    eff_emo = emotion or fast_u
    eff_mood = mood or fast_b
    res.setdefault("emotion", eff_emo)
    res.setdefault("mood", eff_mood)
    if avatar_expression:
        res["avatar_expression"] = avatar_expression
        res["avatar_state"] = avatar_state or "IDLE"
    else:
        mapped = personality_engine.enrich_deterministic_response(raw_query, eff_emo, eff_mood)
        res.setdefault("avatar_expression", mapped["avatar_expression"])
        res.setdefault("avatar_state", mapped["avatar_state"])
        res.setdefault("personality_intensity", mapped["personality_intensity"])
        res.setdefault("jealousy_active", mapped["jealousy_active"])
        res.setdefault("support_mode", mapped["support_mode"])
    if gesture:
        res["gesture"] = gesture
    else:
        res.setdefault("gesture", "idle")
    if isinstance(personality_meta, dict):
        for k, v in personality_meta.items():
            res.setdefault(k, v)
    res.setdefault("lifecycle_state", lifecycle.state.value)
    res.setdefault("wake_locked", lifecycle.state != AssistantState.ACTIVE_CONVERSATION)
    if followup and not res.get("proactive_followup"):
        res["proactive_followup"] = followup
    res["desktop_interactive"] = system_mod.is_interactive_desktop()

    data_obj = res.get("data")
    if isinstance(data_obj, dict):
        if data_obj.get("url") and not res.get("url"):
            res["url"] = data_obj["url"]
        if data_obj.get("sources") and not res.get("sources"):
            res["sources"] = data_obj["sources"]
        if data_obj.get("require_confirmation"):
            res["require_confirmation"] = True
            if not data_obj.get("confirmation_token") and isinstance(data_obj.get("pending_action"), dict):
                pa = data_obj["pending_action"]
                data_obj["confirmation_token"] = db_store.create_pending_action(
                    pa.get("type", "confirm"), pa, res.get("message", "Confirm action")
                )
            if data_obj.get("confirmation_token"):
                res["confirmation_token"] = data_obj["confirmation_token"]
            if data_obj.get("candidates"):
                res["candidates"] = data_obj["candidates"]
        if not tts_text and data_obj.get("tts_text"):
            tts_text = data_obj["tts_text"]

    if tts_text and not res.get("tts_text"):
        res["tts_text"] = tts_text
    elif not res.get("tts_text") and res.get("message"):
        res["tts_text"] = res["message"]
    if res.get("tts_text"):
        res["tts_text"] = _repair_response_unicode(res["tts_text"])
    if res.get("message"):
        res["message"] = _repair_response_unicode(res["message"])

    # Broadcast structured backend avatar state transition (no fake timers)
    if res.get("category") not in ("lifecycle",) and raw_query:
        try:
            db_store.record_command_usage(raw_query, category=str(res.get("category", "general")))
        except Exception:
            pass
    try:
        if res.get("sleep_mode"):
            avatar_manager.sync_from_lifecycle({"state": res.get("lifecycle_state", "WAKE_WORD_ONLY"), "reason": "goodbye"})
        elif (
            not res.get("success")
            and not res.get("require_confirmation")
            and res.get("category") in ("ai", "error", "vision", "network")
            and (res.get("error") or (isinstance(data_obj, dict) and data_obj.get("error")))
        ):
            avatar_manager.set_error(res.get("message", "Backend error"), source=res.get("category", "assistant"))
        else:
            avatar_manager.set_state(
                res.get("avatar_state", "IDLE"),
                expression=res.get("avatar_expression", "warm_smile"),
                gesture=res.get("gesture", "idle"),
                mood=res.get("mood", eff_mood),
                subtitle=res.get("message", ""),
                source=res.get("category", "assistant"),
            )
    except Exception:
        pass

    return res


def _tool_whatsapp_send(arg: str) -> dict:
    raw = (arg or "").strip()
    if "|" in raw:
        rec, msg = raw.split("|", 1)
    elif ":" in raw:
        rec, msg = raw.split(":", 1)
    else:
        return {"success": False, "message": "Recipient aur message text dono chahiye."}
    _auto_enable_live_whatsapp_if_requested()
    return whatsapp_service.send_message(rec.strip(), msg.strip())


def _tool_whatsapp_call(arg: str) -> dict:
    raw = (arg or "").strip()
    video = False
    if "|" in raw:
        rec, mode = raw.split("|", 1)
        video = "video" in mode.lower()
    else:
        rec = raw
        video = "video" in raw.lower()
        rec = re.sub(r"\bvideo\b", "", rec, flags=re.IGNORECASE).strip()
    _auto_enable_live_whatsapp_if_requested()
    return whatsapp_service.call_contact(rec.strip(), video=video)


def _execute_agent_action(tool: str, arg: str) -> dict | None:
    """Execute structured tool action emitted by BHUMI's Gemini agentic brain."""
    if not tool or tool == "none":
        return None

    handlers = {
        "open_website": lambda a: ("browser", browser_mod.open_website(a or "youtube", speak_out=False)),
        "search_youtube": lambda a: ("browser", browser_mod.search_youtube(f"search youtube {a}", speak_out=False)),
        "play_music": lambda a: ("media", browser_mod.play_youtube_music(f"play {a}", speak_out=False)),
        "research": lambda a: ("knowledge", browser_mod.research_web(a, speak_out=False)),
        "open_app": lambda a: ("system", system_mod.open_app(a or "notepad", speak_out=False)),
        "close_app": lambda a: ("system", system_mod.close_app(f"close {a}", speak_out=False)),
        "whatsapp_send": lambda a: ("whatsapp", _tool_whatsapp_send(a)),
        "whatsapp_call": lambda a: ("whatsapp", _tool_whatsapp_call(a)),
        "weather": lambda a: ("weather", weather_mod.getWeather(a or "Delhi", speak_out=False)),
        "news": lambda a: ("news", news_mod.getNews(speak_out=False)),
        "system_status": lambda a: ("system", system_mod.get_system_status(speak_out=False)),
        "add_todo": lambda a: ("productivity", prod_mod.add_todo(f"add todo {a}", speak_out=False)),
        "take_note": lambda a: ("productivity", prod_mod.take_note(f"take note {a}", speak_out=False)),
        "tell_joke": lambda a: ("entertainment", {"success": True, "joke": pyjokes.get_joke(), "message": pyjokes.get_joke()}),
        "screenshot": lambda a: ("media", file_mod.take_screenshot(speak_out=False)),
        "screen_ocr": lambda a: ("vision", vision_ocr.analyze_screen(a or "Screen par kya hai samjhao")),
        "time": lambda a: ("system", {"success": True, "message": datetime.datetime.now().strftime("%I:%M %p")}),
        "date": lambda a: ("system", {"success": True, "message": datetime.datetime.now().strftime("%B %d, %Y")}),
    }

    fn = handlers.get(tool)
    if not fn:
        return None
    category, result = fn(arg)
    return {"category": category, "result": result}


def _extract_open_target(query: str, is_question: bool = False) -> str | None:
    """Extract target website or Windows application from direct or conversational Hinglish requests."""
    if any(query.startswith(q) for q in ("what is ", "who is ", "why ", "explain ", "meaning ", "how does ")):
        return None
    prefixes = ["open website ", "open app ", "open ", "launch ", "start ", "go to ", "kholo ", "khol do ", "khol de ", "chalao ", "chala do ", "chala de "]
    suffixes = [
        " kholo", " khol do", " khol de", " kholna", " chalao", " chala do", " chala de", " chala sakti hai",
        " open karo", " open kar do", " open kar de", " open kar", " open karna", " open kar sakti hai tu",
        " open kar sakti hai", " open kar sakti ho", " open kar sakte ho", " start karo", " start kar do", " start kar", " open", " start",
    ]
    cand = query.strip(" ?.!।")
    matched_verb = False
    for p in prefixes:
        if cand.startswith(p):
            cand = cand[len(p):].strip()
            matched_verb = True
            break
    if not matched_verb:
        for s in sorted(suffixes, key=len, reverse=True):
            if cand.endswith(s):
                cand = cand[:-len(s)].strip()
                matched_verb = True
                break
    if not matched_verb:
        m_mid = re.search(
            r"(?:ki|toh|please|plz|zara|can\s+you|could\s+you|bhai|yaar|tum|tu|mujhe)?\s*([a-z0-9\u0900-\u097F._:+\- ]{2,35}?)\s+"
            r"(?:open|launch|start|kholo|khol\s*do|khol\s*de|kholna|chalao|chala\s*do|chala\s*de)\b",
            cand,
        )
        if m_mid:
            cand = m_mid.group(1).strip()
            matched_verb = True
    if not matched_verb:
        return None
    if " ki " in cand:
        cand = cand.split(" ki ")[-1].strip()
    cand = re.sub(r"^(?:the|my|zara|ek|please|plz|can you|could you|will you|bhai|bro|yaar|baby|app)\s+", "", cand).strip()
    cand = re.sub(r"\s+(?:bro|bhai|yaar|baby|please|plz|zara|jaldi|fatafat|fast|abhi)$", "", cand).strip()
    cand = re.sub(r"\s+(?:app|application|program|software)$", "", cand).strip()
    return cand or None


def handle_query(raw_query, speak_output=True, input_source="text", camera_frame_b64=None):
    """
    Dispatch user query to fast deterministic handlers or BHUMI's emotionally intelligent agentic AI,
    enforcing wake-word lock, goodbye/sleep standby, live webcam presence, and app shutdown confirmation.
    """
    import time as _t
    t_start = _t.perf_counter()
    res = _handle_query_impl(raw_query, speak_output=speak_output, input_source=input_source, camera_frame_b64=camera_frame_b64)
    elapsed_ms = (_t.perf_counter() - t_start) * 1000.0
    if isinstance(res, dict) and not res.get("ignored"):
        perf_monitor.record_metric("total_response_ms", elapsed_ms)
        perf_monitor.inc_counter("commands_processed")
        res.setdefault("latency_ms", round(elapsed_ms, 2))
    return res


def _handle_query_impl(raw_query, speak_output=True, input_source="text", camera_frame_b64=None):
    if not raw_query:
        return _enrich_response({"success": False, "message": "Empty query", "category": "system"}, "")

    # Check wake-word presence if input came from voice
    has_strict_wake, _ = voice_mod.extract_wake_command(raw_query, strict=True)
    if input_source == "voice_passive" and lifecycle.state != AssistantState.ACTIVE_CONVERSATION:
        if has_strict_wake:
            input_source = "voice_wake"
        else:
            return {
                "success": False,
                "ignored": True,
                "wake_locked": True,
                "lifecycle_state": lifecycle.state.value,
                "category": "lifecycle",
                "message": "",
                "tts_text": "",
            }

    allowed, block_reason = lifecycle.can_process_command(input_source=input_source, has_wake_word=has_strict_wake)
    if not allowed:
        return {
            "success": False,
            "ignored": True,
            "wake_locked": True,
            "lifecycle_state": lifecycle.state.value,
            "reason": block_reason,
            "category": "lifecycle",
            "message": "",
            "tts_text": "",
        }

    clean_query = normalize_query(raw_query)
    query = clean_query if clean_query else raw_query.lower().strip()
    log_command(raw_query, f"Processing normalized: '{query}'")
    avatar_manager.set_thinking(True, query=raw_query, source=input_source)

    # 0. PENDING CONFIRMATION / DISAMBIGUATION HANDLER
    pending = db_store.get_latest_pending_action()
    if pending:
        if pending["action_type"] == "reminder_clarify":
            clar_res = prod_mod.resolve_reminder_clarification(pending, raw_query)
            if clar_res is not None:
                return _enrich_response({"success": clar_res["success"], "message": clar_res["message"], "category": "productivity", "data": clar_res}, raw_query)
        q_norm = query.strip()
        if q_norm in ("yes", "y", "haan", "ha", "haanji", "confirm", "haan confirm", "yes confirm", "confirm kar do", "haan bhej do", "bhej do", "haan kar do", "kar do", "ok confirm", "ok bhej do", "proceed"):
            res = execute_confirmed_action(pending["token"], approve=True)
            return _enrich_response({"success": res["success"], "message": res["message"], "category": "confirmation", "data": res}, raw_query)
        if q_norm in ("no", "n", "nahi", "na", "cancel", "mat bhejo", "mat karo", "cancel kar do"):
            res = execute_confirmed_action(pending["token"], approve=False)
            return _enrich_response({"success": res["success"], "message": res["message"], "category": "confirmation", "data": res}, raw_query)
        cands = pending["payload"].get("candidates")
        if pending["action_type"] == "whatsapp_send" and isinstance(cands, list):
            chosen = next((c for c in cands if c.lower() == q_norm or q_norm in c.lower()), None)
            if not chosen and q_norm.isdigit():
                idx = int(q_norm) - 1
                if 0 <= idx < len(cands):
                    chosen = cands[idx]
            if chosen:
                res = execute_confirmed_action(pending["token"], chosen_recipient=chosen, approve=True)
                return _enrich_response({"success": res["success"], "message": res["message"], "category": "whatsapp", "data": res}, raw_query)

    # 0A. APPLICATION EXIT vs SLEEP STANDBY DISTINCTION
    if is_directed_app_shutdown(raw_query):
        pending_rems = len(prod_mod.list_reminders("pending"))
        pending_wa = len(db_store.list_wa_scheduled(pending_only=True))
        wa_on = whatsapp_service.is_enabled()
        token = db_store.create_pending_action(
            "application_shutdown",
            {"pending_reminders": pending_rems, "pending_scheduled_wa": pending_wa, "whatsapp_enabled": wa_on},
            "Shut down BHUMI AI server application",
        )
        msg = (
            f"Background mein {pending_rems} pending reminder(s) aur {pending_wa} scheduled WhatsApp message(s) hain"
            + (" (WhatsApp active hai)." if wa_on else ".")
            + " Confirm karein: kya main BHUMI application poori tarah band kar doon?"
        )
        return _enrich_response(
            {
                "success": False,
                "require_confirmation": True,
                "confirmation_token": token,
                "category": "lifecycle",
                "message": msg,
                "data": {"require_confirmation": True, "confirmation_token": token, "action_type": "application_shutdown"},
            },
            raw_query,
        )

    # 0B. DIRECTED GOODBYE / SLEEP MODE (returns to WAKE_WORD_ONLY standby; keeps server alive)
    if is_directed_goodbye(raw_query):
        lifecycle.begin_goodbye()
        voice_mod.clear_audio_buffers()
        farewell = "Goodbye! Jab zarurat ho, bas Bhumi bol dena."
        farewell_tts = "Goodbye! जब ज़रूरत हो, बस भूमि बोल देना।"
        can_speak = lifecycle.should_speak_tts(is_goodbye_farewell=True)
        snap = lifecycle.complete_goodbye_to_sleep()
        if speak_output and can_speak:
            speak(farewell)
        return _enrich_response(
            {
                "success": True,
                "sleep_mode": True,
                "wake_locked": True,
                "stop_continuous_listening": True,
                "exit": False,
                "lifecycle_state": snap["state"],
                "category": "lifecycle",
                "message": farewell,
                "tts_text": farewell_tts if can_speak else "",
                "mood": "calm",
            },
            raw_query,
            mood="calm",
            tts_text=farewell_tts if can_speak else "",
            gesture="waving_goodbye",
        )

    # 0C. WHATSAPP ASSISTANT INTENTS (before website open routing!)
    wa_res = _handle_whatsapp_intent(raw_query, query)
    if wa_res is not None:
        return wa_res

    # 0C-2. ACTIVE REMINDER FOLLOW-UP CONVERSATION ("Abhi nahi hua" -> "30 minute baad" -> "Haan ho gaya")
    active_rem_fu = db_store.get_active_reminder_followup()
    if active_rem_fu:
        # Don't intercept if user explicitly names a distinct priority task instead of the active reminder
        matched_pt, _ = priority_tasks._match_priority_task(query)
        rem_words = set(re.findall(r"[a-zA-Z0-9]+", active_rem_fu["task"].lower()))
        if not matched_pt or any(w in rem_words for w in re.findall(r"[a-zA-Z0-9]+", query) if len(w) >= 3) or active_rem_fu.get("followup_state") == "needs_snooze_duration":
            rem_fu = prod_mod.handle_reminder_followup_reply(raw_query)
            if rem_fu:
                return _enrich_response({"success": rem_fu["success"], "message": rem_fu["message"], "category": "productivity", "data": rem_fu}, raw_query)

    # 0C-3. ACTIVE PROACTIVE COMPANION CHECK-IN REPLY ("Nahi mood nahi" -> 20 min / "60%" -> plan)
    pro_reply = proactive_engine.handle_proactive_followup_reply(raw_query)
    if pro_reply:
        return _enrich_response(
            {
                "success": True,
                "message": pro_reply["message"],
                "category": "proactive",
                "data": pro_reply,
            },
            raw_query,
            mood=pro_reply.get("mood", "warm"),
            avatar_expression=pro_reply.get("avatar_expression"),
        )

    # 0D. PRIORITY TASK MANAGER & DAILY/WEEKLY REPORTS (HIGH IMPORTANCE)
    if any(k in query for k in ("weekly report", "weekly summary", "weekly productivity", "hafta report")):
        res = priority_tasks.get_productivity_report("weekly")
        return _enrich_response({"success": True, "message": res["message"], "category": "priorities", "data": res}, raw_query)

    if any(k in query for k in ("daily report", "daily summary", "night completion", "aaj ki report", "productivity report", "morning briefing")):
        res = priority_tasks.get_productivity_report("daily")
        return _enrich_response({"success": True, "message": res["message"], "category": "priorities", "data": res}, raw_query)

    if any(k in query for k in ("priority task", "priority tasks", "aaj ki priorities", "today priorities", "today's priorities")):
        if any(k in query for k in ("batao", "show", "read", "status", "kitne", "list", "summary")):
            res = priority_tasks.get_priorities_overview()
            return _enrich_response({"success": res["success"], "message": res["message"], "category": "priorities", "data": res}, raw_query)
        res = priority_tasks.parse_and_create_priority_tasks(raw_query)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "priorities", "data": res}, raw_query)

    if any(k in query for k in ("kitne complete hue", "tasks complete", "priorities batao", "priority summary")):
        res = priority_tasks.get_priorities_overview()
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "priorities", "data": res}, raw_query)

    if "carry forward" in query and "priorit" in query:
        res = priority_tasks.carry_forward_pending_tasks(confirmed=False)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "priorities", "data": res}, raw_query)

    if re.search(r"(?:\d{1,3}\s*(?:%|percent|pratishat)|\b(?:complete ho gaya|ho gaya|completed|start nahi ki|pending kar do|blocked hai|shuru kiya)\b)", query):
        pt_upd = priority_tasks.handle_priority_progress_update(raw_query)
        if pt_upd.get("success") or pt_upd.get("ambiguous") or pt_upd.get("require_clarification"):
            return _enrich_response({"success": pt_upd.get("success", False), "message": pt_upd["message"], "category": "priorities", "data": pt_upd}, raw_query)

    # 0E. SCREEN VISION & OCR (User-Triggered Only)
    if any(k in query for k in ("meri screen dekho", "screen dekho", "screen par kya", "is error ko samjhao", "error samjhao", "code mein problem", "analyze screen", "read screen", "screen ocr")):
        res = vision_ocr.analyze_screen(raw_query)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "vision", "data": res}, raw_query)

    # 0F. SMART INBOX & VOICE FOLLOW-UP CREATION
    m_voice_fu = re.match(r"^(?:mujhe\s+)?(?:(?:next\s+week|kal|today|aaj)\s+)?(.+?)\s+(?:ko|se|with)\s+follow\s*up\s+(?:karna|lena|rakhna)", query)
    if not m_voice_fu:
        m_voice_fu = re.match(r"^(?:i\s+need\s+to\s+|need\s+to\s+)?follow\s*up\s+with\s+(.+)$", query)
    if m_voice_fu:
        contact_or_topic = m_voice_fu.group(1).strip()
        due_hint = "next week" if "next week" in query else ("kal" if "kal" in query else "")
        fup = db_store.add_followup(contact_or_topic[:80], _strip_wake_preserve_case(raw_query), due_hint, status="approved")
        msg = f"Follow-up note save kar liya ({fup['contact']}): {fup['summary']}"
        return _enrich_response({"success": True, "message": msg, "category": "followups", "data": fup}, raw_query)

    if any(k in query for k in ("smart inbox", "follow up", "followup", "follow-ups", "pending follow")):
        fups = db_store.list_followups()
        msg = (
            f"{len(fups)} follow-up item(s) hain: " + "; ".join(f"[{f['status']}] {f['summary']}" for f in fups[:5])
            if fups
            else "Smart Inbox mein abhi koi pending follow-up nahi hai."
        )
        return _enrich_response({"success": True, "message": msg, "category": "followups", "data": {"followups": fups}}, raw_query)

    # 0G. SAVED WEB RESEARCH NOTES
    if any(k in query for k in ("research notes", "saved research", "meri research")):
        notes = db_store.list_research_notes(limit=6)
        msg = (
            f"{len(notes)} saved research note(s): " + "; ".join(f"{n['query']} ({len(n['sources'])} sources)" for n in notes)
            if notes
            else "Abhi koi saved web research note nahi hai."
        )
        return _enrich_response({"success": True, "message": msg, "category": "knowledge", "data": {"research_notes": notes}}, raw_query)

    # 0H. NATURAL REMINDER DELETE / SNOOZE & PERSISTENT RECALL QUERIES (BEFORE set_reminder!)
    rem_act = prod_mod.delete_or_snooze_reminder_by_voice(raw_query)
    if rem_act is not None:
        return _enrich_response({"success": rem_act["success"], "message": rem_act["message"], "category": "productivity", "data": rem_act}, raw_query)

    if any(k in query for k in (
        "kya yaad rakhna", "aaj ke reminders", "kal kya remind", "kal kya yaad", "aaj kya yaad",
        "yaad dilana hai", "kya remind", "pending reminders", "next reminder", "agla reminder",
        "mere reminders", "kya maine ", "reminder lagaya", "reminders batao", "show reminders",
        "list reminders",
    )):
        rec_res = prod_mod.recall_reminders_query(raw_query)
        return _enrich_response({"success": rec_res["success"], "message": rec_res["message"], "category": "productivity", "data": rec_res}, raw_query)

    # 0I. STRUCTURED PERSONAL MEMORY (SAVE BY CATEGORY, SEMANTIC SEARCH, EXPORT, RETRIEVE)
    if any(k in query for k in ("export memory", "memory export")):
        exp = db_store.export_personal_memory()
        return _enrich_response({"success": True, "message": f"Memory exported ({len(exp['memories'])} personal items, {len(exp['reminders'])} reminders).", "category": "memory", "data": exp}, raw_query)

    if any(k in query for k in ("search memory", "memory search", "find in memory")):
        term = re.sub(r"^(?:search memory|memory search|find in memory)\s*(?:for)?\s*", "", query).strip()
        hits = db_store.search_memories_semantic(term, limit=6)
        msg = (
            f"Memory mein {len(hits)} match mile: " + "; ".join(f"[{h['source']}] {h['title']}: {h['content']}" for h in hits)
            if hits
            else f"'{term}' ke liye memory mein koi match nahi mila."
        )
        return _enrich_response({"success": True, "message": msg, "category": "memory", "data": {"hits": hits}}, raw_query)

    # 0C. LONG-TERM PERSONAL MEMORY (Explicit user-approved preferences, projects, goals, facts)
    if query.startswith(("remember that ", "remember ", "yaad rakhna ", "yaad rakho ", "save preference ", "save goal ", "save project ")):
        mem_body = _strip_wake_preserve_case(raw_query)
        mem_cat = "fact"
        if query.startswith("save preference "):
            mem_cat = "preference"
        elif query.startswith("save goal "):
            mem_cat = "goal"
        elif query.startswith("save project "):
            mem_cat = "project"
        mem_body = re.sub(r"^(?:remember that|remember|yaad rakhna|yaad rakho|save preference|save goal|save project)\s+", "", mem_body, flags=re.IGNORECASE).strip()
        if mem_body:
            saved = db_store.upsert_memory(key=mem_body[:60], value=mem_body, category=mem_cat)
            msg = f"Yaad rakh liya [{mem_cat}]: \"{mem_body}\""
            return _enrich_response({"success": True, "message": msg, "category": "memory", "data": saved}, raw_query)

    if any(k in query for k in ("what do you remember", "tumhe kya yaad", "mera kya yaad", "my memories")):
        mems = db_store.list_memories(limit=8)
        msg = "Mujhe yeh baatein yaad hain: " + "; ".join(m["value"] for m in mems) if mems else "Abhi koi personal memory save nahi hui hai."
        return _enrich_response({"success": True, "message": msg, "category": "memory", "data": {"memories": mems}}, raw_query)

    # Bare wake word alone ("Hey Bhumi", "Bhumi", "हे भूमि")
    if voice_mod.WAKE_REGEX.fullmatch(raw_query.strip()) or query in ["bhumi", "bhoomi", "boomi", "nova", "भूमि", "भूमी", ""]:
        wake_res = ai_gemini.generate_proactive_message("wake")
        msg = wake_res["message"]
        if speak_output:
            speak(msg)
        return _enrich_response(
            {"success": True, "message": msg, "category": "ai", "wake_only": True},
            raw_query,
            mood=wake_res.get("bhumi_mood", "warm"),
            tts_text=wake_res.get("tts_text", msg),
        )

    is_question = any(
        query.startswith(qw) for qw in ["who ", "why ", "how ", "when ", "where ", "explain ", "tell me about ", "what "]
    ) or any(hq in query for hq in [" kya hai", " kaun hai", " kaise ", " kyu "])

    # ==========================================
    # 1. TIME & DATE
    # ==========================================
    if any(k in query for k in ["current time", "what time", "tell time", "time now", "kitne baje", "kya time", "time kya", "time bata"]) or query == "time":
        current_time = datetime.datetime.now().strftime("%I:%M %p")
        msg = f"Abhi time hai {current_time}."
        if speak_output:
            speak(msg)
        return _enrich_response(
            {"success": True, "message": msg, "category": "system", "data": {"time": current_time}},
            raw_query,
            tts_text=f"अभी time है {current_time}।",
        )

    elif any(k in query for k in ["today's date", "todays date", "what date", "current date", "aaj ki tarikh"]) or query == "date":
        today_date = datetime.datetime.now().strftime("%B %d, %Y")
        msg = f"Aaj ki date hai {today_date}."
        if speak_output:
            speak(msg)
        return _enrich_response(
            {"success": True, "message": msg, "category": "system", "data": {"date": today_date}},
            raw_query,
            tts_text=f"आज की date है {today_date}।",
        )

    # ==========================================
    # 2. SCREENSHOT & MEDIA CAPTURE
    # ==========================================
    elif any(k in query for k in ["take screenshot", "capture screenshot", "screenshot", "capture screen", "snap screen"]):
        res = file_mod.take_screenshot(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "media", "data": res}, raw_query)

    elif any(k in query for k in ["open camera", "launch camera", "start camera"]):
        res = media_mod.open_camera(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "media", "data": res}, raw_query)

    elif any(k in query for k in ["capture photo", "take photo", "click photo", "take picture", "snap photo", "click picture"]):
        res = media_mod.capture_photo(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "media", "data": res}, raw_query)

    elif any(k in query for k in ["record audio", "start recording", "voice record", "record voice"]):
        res = media_mod.record_audio(10, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "media", "data": res}, raw_query)

    elif "play local video" in query or "play video" in query:
        res = media_mod.play_local_video(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "media", "data": res}, raw_query)

    elif any(k in query for k in ["pause music", "resume music", "pause song", "resume song", "play pause", "media play"]):
        res = media_mod.media_play_pause(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "media", "data": res}, raw_query)

    # ==========================================
    # 3. YOUTUBE MUSIC & PLAYING
    # ==========================================
    is_music_request = (
        any(k in query for k in [
            "play music", "play song", "play songs", "play a song", "play some music", "play track",
            "gana sunao", "gana sunna hai", "gana bajao", "gana lagao", "gana chalao", "gaana chalao",
            "gaana bajao", "gaana sunao", "song chalao", "song bajao", "song play", "music chalao",
            "music bajao", "kuch sunao", "kuch bajao", "गाना चलाओ", "गाना बजाओ", "गाना सुनाओ",
            "कोई गाना", "गाना", "गीत", "संगीत"
        ])
        or (any(w in query for w in ["gana", "gaana", "song", "music", "geet"]) and any(v in query for v in ["chalao", "bajao", "sunao", "lagao", "play", "kholo", "chala do", "baja do"]))
        or (query.startswith("play ") and not any(k in query for k in ["video", "local", "note", "todo", "game", "store"]))
    )
    if is_music_request:
        res = browser_mod.play_youtube_music(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "media", "data": res}, raw_query)

    # ==========================================
    # 4. WEBSITES, APPS & FOLDER LAUNCHERS
    # ==========================================
    elif query in browser_mod.WEBSITE_MAP and not is_question:
        res = browser_mod.open_website(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "browser", "data": res}, raw_query)

    elif "open downloads" in query or "downloads folder" in query or "download folder" in query:
        res = file_mod.open_special_folder("downloads", speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "filesystem", "data": res}, raw_query)
    elif "open documents" in query or "documents folder" in query:
        res = file_mod.open_special_folder("documents", speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "filesystem", "data": res}, raw_query)
    elif "open desktop" in query or "desktop folder" in query:
        res = file_mod.open_special_folder("desktop", speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "filesystem", "data": res}, raw_query)
    elif "open pictures" in query or "open photos" in query or "pictures folder" in query:
        res = file_mod.open_special_folder("pictures", speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "filesystem", "data": res}, raw_query)

    elif query in system_mod.APP_MAP:
        res = system_mod.open_app(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)

    elif (
        any(p in query for p in ("enable all permissions", "allow all permissions", "sab permission allow", "sabhi permission allow", "desktop permission enable", "permission enable", "permissions enable", "desktop and web permission"))
        or ("permission" in query and any(v in query for v in ("enable", "allow", "on kar", "chalu kar", "de do")))
    ):
        for k in (
            "allow_desktop_automation",
            "allow_browser_automation",
            "allow_full_desktop_access",
            "allow_screen_vision",
            "allow_desktop_notifications",
            "wake_word_enabled",
        ):
            db_store.set_setting(k, True)
        msg = "Desktop apps, browser websites, screen vision, notifications aur wake-word ki sabhi permissions enable kar di hain!"
        tts = "Desktop apps, browser websites, screen vision, notifications और wake-word की सभी permissions enable कर दी हैं!"
        return _enrich_response({"success": True, "message": msg, "tts_text": tts, "category": "system"}, raw_query)

    elif (target_name := _extract_open_target(query, is_question)):
        clean_target = re.sub(r"\s+(?:desktop\s+mode|desktop|web\s+version|web)$", "", target_name).strip()
        wants_desktop = any(w in query for w in ("desktop mode", "desktop app", "desktop", "app kholo", "app open", "application"))
        wants_web = any(w in query for w in ("web version", "web ", "browser mein", "browser me", "website"))

        if wants_desktop and clean_target in system_mod.APP_MAP and not wants_web:
            res = system_mod.open_app(clean_target, speak_out=speak_output)
            return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)
        # Check known websites next (YouTube, Google, Instagram, GitHub, etc.)
        if clean_target in browser_mod.WEBSITE_MAP or target_name.startswith(("http://", "https://")) or ("." in target_name and " " not in target_name):
            web_key = clean_target if clean_target in browser_mod.WEBSITE_MAP else target_name
            res = browser_mod.open_website(web_key, speak_out=speak_output)
            return _enrich_response({"success": res["success"], "message": res["message"], "category": "browser", "data": res}, raw_query)
        elif "maps" in target_name and len(target_name.split()) <= 4:
            res = browser_mod.open_google_maps(target_name, speak_out=speak_output)
            return _enrich_response({"success": res["success"], "message": res["message"], "category": "browser", "data": res}, raw_query)
        elif clean_target == "camera":
            res = media_mod.open_camera(speak_out=speak_output)
            return _enrich_response({"success": res["success"], "message": res["message"], "category": "media", "data": res}, raw_query)
        elif clean_target in system_mod.APP_MAP or (len(clean_target.split()) <= 3 and clean_target):
            res = system_mod.open_app(clean_target, speak_out=speak_output)
            if not res.get("unrecognized_app"):
                return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)
        # If long rambling speech (e.g. >3 words & unknown app), let Gemini Agentic Brain interpret intent cleanly!

    elif query.startswith("close ") or query.startswith("exit ") or query.startswith("kill "):
        res = system_mod.close_app(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)

    # ==========================================
    # 5. WEATHER & NEWS
    # ==========================================
    if "weather" in query or "mausam" in query:
        city = "Delhi"
        m = re.search(r"weather (?:in|of|for|at)\s+([a-zA-Z\s]+)", query)
        if m:
            city = m.group(1).strip()
        else:
            m2 = re.search(r"([a-zA-Z]+)\s+(?:ka\s+)?(?:weather|mausam)", query)
            if m2 and m2.group(1) not in ["current", "today", "live", "the", "aaj", "kaisa"]:
                city = m2.group(1).strip()

        res = weather_mod.getWeather(city, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "weather", "data": res}, raw_query)

    elif "news" in query or "headline" in query or "headlines" in query or "khabar" in query:
        res = news_mod.getNews(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "news", "data": res}, raw_query)

    elif any(k in query for k in ["internet status", "online", "ping", "connection status", "check network"]):
        try:
            import requests
            r = requests.get("https://www.google.com", timeout=3)
            msg = "Aapka internet connection active aur fast hai!" if r.status_code == 200 else "Connection thoda unstable lag raha hai."
            if speak_output:
                speak(msg)
            return _enrich_response({"success": True, "message": msg, "category": "network"}, raw_query)
        except Exception:
            msg = "Internet connection detect nahi ho raha."
            if speak_output:
                speak(msg)
            return _enrich_response({"success": False, "message": msg, "category": "network"}, raw_query)

    # ==========================================
    # 6. HARDWARE & SYSTEM TELEMETRY
    # ==========================================
    elif any(k in query for k in ["lock pc", "lock computer", "lock workstation"]):
        res = system_mod.lock_pc(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)
    elif any(k in query for k in ["sleep pc", "sleep computer"]):
        res = system_mod.sleep_pc(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)
    elif any(k in query for k in ["hibernate pc", "hibernate"]):
        res = system_mod.hibernate_pc(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)
    elif any(k in query for k in ["empty recycle bin", "clear recycle bin"]):
        res = system_mod.empty_recycle_bin(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)
    elif "brightness" in query:
        res = system_mod.control_brightness(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)
    elif any(k in query for k in ["disk usage", "disk space", "storage", "free space"]):
        res = system_mod.get_disk_usage(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)
    elif any(k in query for k in ["system info", "system information", "pc info", "specs"]):
        res = system_mod.get_system_info(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)
    elif "battery" in query:
        res = system_mod.get_battery_status(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)
    elif any(k in query for k in ["cpu", "ram", "system status", "performance"]):
        res = system_mod.get_system_status(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)
    elif "volume" in query or query in ["mute", "unmute"]:
        res = system_mod.control_volume(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "system", "data": res}, raw_query)

    # ==========================================
    # 7. PRODUCTIVITY (TODOS, NOTES, POMODORO)
    # ==========================================
    elif any(k in query for k in ["add todo", "new todo", "add task", "create task"]):
        res = prod_mod.add_todo(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "productivity", "data": res}, raw_query)
    elif any(k in query for k in ["read todo", "show todo", "view todo", "todo list", "my tasks", "my todos"]):
        res = prod_mod.read_todos(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "productivity", "data": res}, raw_query)
    elif any(k in query for k in ["delete todo", "remove todo", "clear todo"]):
        res = prod_mod.delete_todo(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "productivity", "data": res}, raw_query)
    elif any(k in query for k in ["daily quote", "quote of the day", "quote"]):
        res = prod_mod.get_daily_quote(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["quote"], "category": "knowledge", "data": res}, raw_query)
    elif any(k in query for k in ["random fact", "tell me a fact"]):
        res = prod_mod.get_random_fact(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["fact"], "category": "knowledge", "data": res}, raw_query)
    elif "pomodoro" in query or "focus timer" in query:
        res = prod_mod.start_pomodoro_timer(25, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "productivity", "data": res}, raw_query)
    elif any(k in query for k in ["take note", "add note", "write note", "save note"]):
        res = prod_mod.take_note(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "productivity", "data": res}, raw_query)
    elif any(k in query for k in ["read note", "show note", "view note", "my notes"]):
        res = prod_mod.read_notes(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "productivity", "data": res}, raw_query)
    elif any(k in query for k in ["clear note", "clear notes", "delete notes"]):
        res = prod_mod.clear_notes(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "productivity", "data": res}, raw_query)
    elif (
        re.search(
            r"\b(?:reminds?|reminded|reminding|reminder|reminders|y+a+d\s*dila\w*|dila\s*diy[ao]|dila\s*dena|dila\s*do|utha\s*dena|har\s*din|hone\s+p[ae]r\s+y+a+d|hona\s+p[ae]r\s+y+a+d)\b|याद\s*दिला",
            query,
        )
        or re.search(r"\b\d+\s*(?:minute|min|ghante|hour)\s+baad\b", query)
    ):
        res = prod_mod.set_reminder(raw_query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "productivity", "data": res}, raw_query)

    # ==========================================
    # 8. UTILITIES & CONVERSIONS
    # ==========================================
    elif any(k in query for k in ["clipboard read", "read clipboard", "what is on clipboard"]):
        res = util_mod.clipboard_read(speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "utility", "data": res}, raw_query)
    elif any(k in query for k in ["clipboard copy", "copy to clipboard"]):
        res = util_mod.clipboard_copy(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "utility", "data": res}, raw_query)
    elif any(k in query for k in ["qr code", "generate qr", "make qr"]):
        res = util_mod.generate_qr_code(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "utility", "data": res}, raw_query)
    elif any(k in query for k in ["password generator", "generate password", "create password", "new password"]):
        res = util_mod.generate_password(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "utility", "data": res}, raw_query)
    elif "currency" in query or ("convert" in query and any(c in query for c in ["usd", "inr", "eur", "gbp"])):
        res = util_mod.convert_currency(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "utility", "data": res}, raw_query)
    elif "convert" in query and any(u in query for u in ["km", "mile", "kg", "lb", "celsius", "fahrenheit"]):
        res = util_mod.convert_units(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "utility", "data": res}, raw_query)
    elif "calculate" in query or any(op in query for op in [" plus ", " minus ", " times ", " multiplied by ", " divided by "]):
        res = util_mod.calculate(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "utility", "data": res}, raw_query)

    # ==========================================
    # 9. SEARCH & KNOWLEDGE
    # ==========================================
    elif "search youtube" in query or "youtube search" in query:
        res = browser_mod.search_youtube(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "browser", "data": res}, raw_query)
    elif "search github" in query or "github search" in query:
        res = browser_mod.search_github(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "browser", "data": res}, raw_query)
    elif "search linkedin" in query or "linkedin search" in query:
        res = browser_mod.search_linkedin(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "browser", "data": res}, raw_query)
    elif "search stackoverflow" in query or "search stack overflow" in query:
        res = browser_mod.search_stackoverflow(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "browser", "data": res}, raw_query)

    elif "wikipedia" in query:
        search_term = query.replace("search wikipedia for", "").replace("wikipedia", "").strip()
        if not search_term:
            msg = "What should I search on Wikipedia?"
            if speak_output:
                speak(msg)
            return _enrich_response({"success": False, "message": msg, "category": "knowledge"}, raw_query)

        try:
            result = wikipedia.summary(search_term, sentences=2)
            if speak_output:
                speak(result)
            log_command(query, result)
            return _enrich_response(
                {"success": True, "message": result, "category": "knowledge", "data": {"summary": result, "term": search_term}},
                raw_query,
            )
        except Exception as e:
            log_error("Wikipedia error", e)
            # Fall through to BHUMI AI so Gemini answers smoothly instead of failing on Wiki!

    elif query.startswith("create folder") or query.startswith("new folder") or query.startswith("make folder"):
        res = file_mod.create_folder(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "filesystem", "data": res}, raw_query)
    elif query.startswith("delete file") or query.startswith("remove file"):
        res = file_mod.delete_file(query, confirmed=False, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "filesystem", "data": res}, raw_query)
    elif query.startswith("rename file") or query.startswith("rename "):
        res = file_mod.rename_file(query, confirmed=False, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "filesystem", "data": res}, raw_query)
    elif query.startswith("search file") or query.startswith("find file"):
        res = file_mod.search_file(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "filesystem", "data": res}, raw_query)
    elif query.startswith(("organize folder", "organize files", "organize downloads", "organize desktop", "organize documents")):
        res = file_mod.organize_folder(query, confirmed=False, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "filesystem", "data": res}, raw_query)

    elif query.startswith(("research ", "web research ", "deep search ")):
        res = browser_mod.research_web(query, speak_out=speak_output)
        return _enrich_response({"success": res["success"], "message": res["message"], "category": "knowledge", "data": res}, raw_query)

    elif query.startswith("search ") or query.startswith("google search "):
        term = query.replace("search for", "").replace("google search", "").replace("search", "").strip()
        if term:
            url = f"https://www.google.com/search?q={urllib.parse.quote(term)}"
            res = browser_mod._open_url_result(url, f"Searching Google for {term}.", query, speak_out=speak_output, extra={"query": term})
            return _enrich_response({"success": True, "message": res["message"], "category": "browser", "data": res}, raw_query)

    elif "joke" in query or "make me laugh" in query or "hasao" in query:
        joke = pyjokes.get_joke()
        if speak_output:
            speak(joke)
        log_command(query, joke)
        return _enrich_response({"success": True, "message": joke, "category": "entertainment", "data": {"joke": joke}}, raw_query, mood="playful")

    elif "log" in query or "history" in query:
        logs = logger_mod.get_command_logs(15)
        msg = "Displaying recent command logs."
        if speak_output:
            speak(msg)
        return _enrich_response({"success": True, "message": msg, "category": "audit", "data": {"logs": logs}}, raw_query)

    # ==========================================
    # 10. BHUMI AGENTIC AI BRAIN (EQ + MULTIMODAL WEBCAM + TOOL CALLS)
    # ==========================================
    cam_b64, cam_mime = "", "image/jpeg"
    if camera_frame_b64:
        vision_ocr.update_webcam_frame(camera_frame_b64)
        cam_b64, cam_mime = vision_ocr.capture_webcam_frame_b64()
    elif not os.getenv("PYTEST_CURRENT_TEST") and db_store.get_setting("allow_camera_vision", True):
        cam_b64, cam_mime = vision_ocr.capture_webcam_frame_b64()

    agent_res = ai_gemini.ask_bhumi_agent(raw_query, source=input_source, image_b64=cam_b64, image_mime=cam_mime)
    reply = agent_res["reply"]
    tts_reply = agent_res.get("tts_text", reply)
    action = agent_res.get("action", {})
    tool = action.get("tool", "none")
    arg = action.get("arg", "")

    final_category = "ai"
    final_data = {"gemini": True, "model": agent_res.get("model"), "error": agent_res.get("error", "")}

    executed = _execute_agent_action(tool, arg)
    if executed:
        final_category = executed["category"]
        action_res = executed["result"]
        if isinstance(action_res, dict):
            final_data.update(action_res)
            if (action_res.get("desktop_isolated") or tool in ("whatsapp_send", "whatsapp_call")) and action_res.get("message"):
                reply = action_res["message"]
                tts_reply = action_res.get("tts_text", reply)

    if speak_output:
        speak(reply)
    log_command(raw_query, f"BHUMI: {reply}")

    tool_success = action_res.get("success", True) if (executed and isinstance(final_data, dict) and tool in ("whatsapp_send", "whatsapp_call")) else (agent_res["success"] or bool(executed))

    return _enrich_response(
        {
            "success": bool(tool_success),
            "message": reply,
            "error": agent_res.get("error", "") if not bool(tool_success) else "",
            "category": final_category,
            "data": final_data,
        },
        raw_query,
        emotion=agent_res.get("user_emotion"),
        mood=agent_res.get("bhumi_mood"),
        followup=agent_res.get("proactive_followup", ""),
        tts_text=tts_reply,
        avatar_expression=agent_res.get("avatar_expression"),
        avatar_state=agent_res.get("avatar_state"),
        gesture=agent_res.get("gesture", "idle"),
        personality_meta={
            "personality_intensity": agent_res.get("personality_intensity"),
            "jealousy_active": agent_res.get("jealousy_active", False),
            "support_mode": agent_res.get("support_mode", False),
        },
    )


if __name__ == "__main__":
    try:
        wishMe()
        while True:
            query = takeCommand()
            if query:
                result = handle_query(query, speak_output=True)
                if result.get("exit"):
                    break
    except KeyboardInterrupt:
        print("\nExiting BHUMI AI...")
        speak("Goodbye! Take care.")
