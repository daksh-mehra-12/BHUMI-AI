import asyncio
import datetime
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests
import websockets
from apscheduler.triggers.date import DateTrigger

import db_store
from db_store import (
    create_pending_action,
    get_setting,
    init_db,
    is_quiet_hours_active,
    list_whatsapp_messages,
    mark_whatsapp_read_or_announced,
    record_whatsapp_message,
    resolve_contact_matches,
    set_setting,
)
from logger import log_command, log_error, log_info
from productivity import get_scheduler, push_notification
from voice import speak

BROWSER_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
]

_SENSITIVE_SEND_PATTERNS = re.compile(
    r"\b(otp|password|pin|cvv|bank|upi|transfer|pay|rs\.?|inr|rupees|delete|everyone|all contacts|account number)\b",
    re.IGNORECASE,
)

# Pure DOM inspection snippet run inside WhatsApp Web page via CDP Runtime.evaluate
_INSPECT_DOM_JS = r"""
(() => {
  const result = {
    url: window.location.href || "",
    title: document.title || "",
    state: "loading",
    activeChat: "",
    chats: [],
    activeMessages: [],
    hasComposeBox: false
  };

  const qrEl = document.querySelector('[data-testid="qrcode"], canvas[aria-label*="Scan"], [data-ref]');
  const bodyText = (document.body && document.body.innerText) ? document.body.innerText.slice(0, 600) : "";
  if (qrEl || /Use WhatsApp on your computer|Link with phone number|Log in to WhatsApp/i.test(bodyText)) {
    result.state = "qr_required";
    return result;
  }
  if (/Phone not connected|Computer not connected|Trying to reach phone|Logged out/i.test(bodyText)) {
    result.state = "logged_out";
    return result;
  }

  const pane = document.querySelector('#pane-side, [data-testid="chat-list"]');
  if (!pane) {
    result.state = "loading";
    return result;
  }
  result.state = "connected";

  const rows = pane.querySelectorAll('[role="listitem"], [data-testid="cell-frame-container"]');
  rows.forEach((row, idx) => {
    if (idx >= 25) return;
    const titleEl = row.querySelector('span[title][dir="auto"], span[title]');
    const title = titleEl ? (titleEl.getAttribute('title') || titleEl.textContent || "").trim() : "";
    if (!title) return;

    let preview = "";
    const msgSpans = row.querySelectorAll('span[dir="ltr"], span[title], [data-testid="last-msg-status"] ~ span');
    msgSpans.forEach((sp) => {
      const t = (sp.getAttribute('title') || sp.textContent || "").trim();
      if (t && t !== title && t.length >= preview.length) {
        preview = t;
      }
    });

    const timeEl = row.querySelector('[data-testid="msg-meta"], div._ak8i, span[aria-label*="at "]');
    const ts = timeEl ? (timeEl.textContent || "").trim() : "";

    let unreadCount = 0;
    const unreadEl = row.querySelector('[data-testid="icon-unread-count"], span[aria-label*="unread"]');
    if (unreadEl) {
      const m = (unreadEl.textContent || unreadEl.getAttribute('aria-label') || "1").match(/\d+/);
      unreadCount = m ? parseInt(m[0], 10) : 1;
    }

    let msgType = "text";
    if (/^\s*(Photo|Image)\b/i.test(preview) || row.querySelector('[data-icon="status-image"], [data-icon="msg-image"]')) msgType = "media";
    else if (/^\s*(Document|PDF)\b/i.test(preview) || row.querySelector('[data-icon="status-document"]')) msgType = "document";
    else if (/^\s*(Voice message|Audio|\d+:\d+)\b/i.test(preview) || row.querySelector('[data-icon="status-ptt"]')) msgType = "voice_note";

    result.chats.push({
      title,
      lastMessage: preview,
      timestamp: ts,
      unreadCount,
      messageType: msgType
    });
  });

  const headerTitleEl = document.querySelector('#main header span[title], #main header [data-testid="conversation-info-header-chat-title"]');
  if (headerTitleEl) {
    result.activeChat = (headerTitleEl.getAttribute('title') || headerTitleEl.textContent || "").trim();
  }

  const compose = document.querySelector('#main footer div[contenteditable="true"], div[contenteditable="true"][data-tab="10"]');
  result.hasComposeBox = Boolean(compose);

  const msgNodes = document.querySelectorAll('#main div.message-in, #main div.message-out, #main [data-testid="msg-container"]');
  const sliceStart = Math.max(0, msgNodes.length - 15);
  for (let i = sliceStart; i < msgNodes.length; i++) {
    const node = msgNodes[i];
    const isOut = node.classList.contains('message-out') || Boolean(node.closest('.message-out'));
    const pre = node.querySelector('[data-pre-plain-text]')?.getAttribute('data-pre-plain-text') || "";
    const textEl = node.querySelector('span.selectable-text, [data-testid="msg-text"], .copyable-text span');
    const body = textEl ? (textEl.innerText || textEl.textContent || "").trim() : "";
    if (!body) continue;

    let sender = result.activeChat || "Unknown";
    let ts = "";
    const pm = pre.match(/^\[([^\]]+)\]\s*([^:]+):/);
    if (pm) {
      ts = pm[1].trim();
      sender = pm[2].trim();
    } else if (isOut) {
      sender = "Me";
    }
    if (!ts) {
      const tNode = node.querySelector('[data-testid="msg-meta"] span, .x1c4vz4f');
      if (tNode) ts = (tNode.textContent || "").trim();
    }
    result.activeMessages.push({
      sender,
      body,
      timestamp: ts,
      direction: isOut ? "outgoing" : "incoming",
      chatTitle: result.activeChat || sender
    });
  }
  return result;
})()
"""


_FOLLOWUP_CUE_REGEX = re.compile(
    r"\b(kal|tomorrow|submit|call\s+me|call\s+at|meeting|deadline|baje|pm|am|document|report|assign|bhej\s+dena|reminder|follow\s*up)\b",
    re.IGNORECASE,
)


def _extract_suggested_followup(msg_rec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Suggest a follow-up card cleanly for action-oriented messages WITHOUT silently mutating user tasks."""
    body = msg_rec.get("body", "")
    if not body or not _FOLLOWUP_CUE_REGEX.search(body):
        return None
    m_time = re.search(r"\b(\d{1,2}(?::\d{2})?\s*(?:am|pm|baje)|kal|tomorrow)\b", body, re.IGNORECASE)
    due_hint = m_time.group(1) if m_time else ""
    return db_store.add_followup(
        contact=msg_rec.get("sender", "Unknown"),
        summary=f"{msg_rec.get('sender', 'Contact')}: {body[:260]}",
        suggested_due=due_hint,
        source_msg_id=msg_rec.get("id"),
        status="suggested",
    )


class BaseWhatsAppDriver:
    """Driver interface isolating browser/DOM transport so real CDP and unit tests share one contract."""

    def inspect_state(self) -> Dict[str, Any]:
        raise NotImplementedError

    def open_chat(self, contact_name: str) -> Tuple[bool, str]:
        raise NotImplementedError

    def send_text_message(self, contact_name: str, text: str) -> Tuple[bool, str]:
        raise NotImplementedError

    def place_call(self, contact_name: str, video: bool = False) -> Tuple[bool, str]:
        return False, "WhatsApp call sirf WhatsApp Desktop app par support hota hai."

    def close(self) -> None:
        pass


def _cdp_port_reachable(cdp_url: str, timeout: float = 0.2) -> bool:
    """Fast TCP probe on loopback CDP port so offline Chrome never stalls 1-2s on HTTP."""
    import socket
    from urllib.parse import urlparse
    try:
        u = urlparse(cdp_url)
        host = u.hostname or "127.0.0.1"
        port = u.port or 9222
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class CDPWhatsAppDriver(BaseWhatsAppDriver):
    """Pure-Python Chrome DevTools Protocol client connecting to an existing logged-in browser tab."""

    def __init__(self, cdp_url: str = "http://127.0.0.1:9222", target_host_hint: str = "web.whatsapp.com"):
        self.cdp_url = cdp_url.rstrip("/")
        self.target_host_hint = target_host_hint
        self.last_target_url = ""

    def _find_target_ws_url(self) -> Optional[str]:
        if not _cdp_port_reachable(self.cdp_url, timeout=0.2):
            raise requests.exceptions.ConnectionError(f"CDP port offline at {self.cdp_url}")
        res = requests.get(f"{self.cdp_url}/json", timeout=1.5, proxies={"http": None, "https": None})
        res.raise_for_status()
        pages = [p for p in res.json() if p.get("type") == "page" and p.get("webSocketDebuggerUrl")]
        if not pages:
            return None
        for p in pages:
            url = (p.get("url") or "").lower()
            if self.target_host_hint.lower() in url:
                self.last_target_url = p.get("url", "")
                return p["webSocketDebuggerUrl"]
        # Fallback for mock HTML test pages if explicitly hinted or localhost
        for p in pages:
            url = (p.get("url") or "").lower()
            if "whatsapp" in (p.get("title") or "").lower() or "mock_whatsapp" in url:
                self.last_target_url = p.get("url", "")
                return p["webSocketDebuggerUrl"]
        return None

    def _eval_js(self, js_expr: str, await_promise: bool = False) -> Any:
        ws_url = self._find_target_ws_url()
        if not ws_url:
            raise ConnectionError("No open WhatsApp Web browser tab found on CDP endpoint.")

        async def _run():
            async with websockets.connect(ws_url, max_size=4 * 1024 * 1024) as ws:
                await ws.send(
                    json.dumps(
                        {
                            "id": 1,
                            "method": "Runtime.evaluate",
                            "params": {
                                "expression": js_expr,
                                "returnByValue": True,
                                "awaitPromise": await_promise,
                            },
                        }
                    )
                )
                while True:
                    raw = await asyncio.wait_for(ws.recv(), timeout=8.0)
                    msg = json.loads(raw)
                    if msg.get("id") == 1:
                        if "error" in msg:
                            raise RuntimeError(str(msg["error"]))
                        res = msg.get("result", {}).get("result", {})
                        if msg.get("result", {}).get("exceptionDetails"):
                            raise RuntimeError(res.get("description") or "JS evaluation exception")
                        return res.get("value")

        return asyncio.run(_run())

    def _insert_text_and_send(self, text: str) -> Any:
        ws_url = self._find_target_ws_url()
        if not ws_url:
            raise ConnectionError("No active CDP target.")

        async def _run():
            async with websockets.connect(ws_url, max_size=4 * 1024 * 1024) as ws:
                cmd_id = 1

                async def call(method: str, params: dict):
                    nonlocal cmd_id
                    cid = cmd_id
                    cmd_id += 1
                    await ws.send(json.dumps({"id": cid, "method": method, "params": params}))
                    while True:
                        raw = await asyncio.wait_for(ws.recv(), timeout=6.0)
                        msg = json.loads(raw)
                        if msg.get("id") == cid:
                            return msg

                await call("Input.insertText", {"text": text})
                await asyncio.sleep(0.15)
                click_send_js = r"""
                (() => {
                  const btn = document.querySelector('[data-testid="send"], button[aria-label="Send"], span[data-icon="send"]');
                  if (btn) {
                    (btn.closest('button') || btn).click();
                    return 'clicked';
                  }
                  return 'no_button';
                })()
                """
                res = await call("Runtime.evaluate", {"expression": click_send_js, "returnByValue": True})
                val = res.get("result", {}).get("result", {}).get("value")
                if val != "clicked":
                    await call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
                    await call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
                return True

        return asyncio.run(_run())

    def inspect_state(self) -> Dict[str, Any]:
        try:
            data = self._eval_js(_INSPECT_DOM_JS)
            if isinstance(data, dict):
                return data
            return {"state": "error", "error": "Unexpected inspect output"}
        except requests.exceptions.RequestException:
            return {"state": "browser_not_connected", "error": f"CDP browser not reachable at {self.cdp_url}"}
        except ConnectionError as e:
            return {"state": "browser_not_connected", "error": str(e)}
        except Exception as e:
            return {"state": "error", "error": str(e)}

    def open_chat(self, contact_name: str) -> Tuple[bool, str]:
        safe_name = json.dumps(contact_name.strip())
        # Step 1: check direct sidebar row click first; if not visible, use search box
        open_js = f"""
        (async () => {{
          const target = {safe_name}.toLowerCase();
          const findRow = () => {{
            const spans = Array.from(document.querySelectorAll('#pane-side span[title], [data-testid="chat-list"] span[title]'));
            for (const sp of spans) {{
              const t = (sp.getAttribute('title') || sp.textContent || '').trim();
              if (t.toLowerCase() === target || t.toLowerCase().includes(target)) {{
                return {{ row: sp.closest('[role="listitem"], [data-testid="cell-frame-container"]') || sp, matchedTitle: t }};
              }}
            }}
            return null;
          }};

          let hit = findRow();
          if (!hit) {{
            const search = document.querySelector('[data-testid="chat-list-search"], div[contenteditable="true"][data-tab="3"], input[data-testid="search-input"]');
            if (search) {{
              search.focus();
              if (search.tagName === 'INPUT') {{
                search.value = {safe_name};
                search.dispatchEvent(new Event('input', {{ bubbles: true }}));
              }} else {{
                search.textContent = {safe_name};
                search.dispatchEvent(new InputEvent('input', {{ bubbles: true, data: {safe_name} }}));
              }}
              await new Promise(r => setTimeout(r, 350));
              hit = findRow();
            }}
          }}

          if (!hit) return {{ ok: false, reason: 'Contact chat not found in WhatsApp Web list.' }};
          hit.row.click();
          await new Promise(r => setTimeout(r, 250));
          const hdr = document.querySelector('#main header span[title], #main header [data-testid="conversation-info-header-chat-title"]');
          const active = hdr ? (hdr.getAttribute('title') || hdr.textContent || '').trim() : hit.matchedTitle;
          if (!active.toLowerCase().includes(target) && target !== active.toLowerCase()) {{
            return {{ ok: false, reason: `Active chat mismatch: opened '${{active}}' instead of '${{target}}'` }};
          }}
          return {{ ok: true, activeChat: active }};
        }})()
        """
        try:
            res = self._eval_js(open_js, await_promise=True)
            if isinstance(res, dict) and res.get("ok"):
                return True, res.get("activeChat", contact_name)
            return False, (res or {}).get("reason", "Failed to open WhatsApp chat.")
        except Exception as e:
            return False, str(e)

    def send_text_message(self, contact_name: str, text: str) -> Tuple[bool, str]:
        ok, active_or_err = self.open_chat(contact_name)
        if not ok:
            return False, active_or_err

        focus_js = r"""
        (() => {
          const box = document.querySelector('#main footer div[contenteditable="true"], div[contenteditable="true"][data-tab="10"], #main footer textarea');
          if (!box) return false;
          box.focus();
          return true;
        })()
        """
        try:
            focused = self._eval_js(focus_js)
            if not focused:
                return False, "WhatsApp compose input box not available (session might be locked or read-only)."

            # For HTML input/textarea fallback OR contenteditable via CDP Input.insertText
            self._insert_text_and_send(text)
            time.sleep(0.35)

            safe_text = json.dumps(text.strip())
            verify_js = f"""
            (() => {{
              const needle = {safe_text};
              const outs = Array.from(document.querySelectorAll('#main div.message-out span.selectable-text, #main div.message-out [data-testid="msg-text"], #main div.message-out .copyable-text span'));
              return outs.some(el => (el.innerText || el.textContent || '').includes(needle));
            }})()
            """
            verified = self._eval_js(verify_js)
            if not verified:
                return False, "Message triggered, but outgoing bubble could not be verified in DOM."
            return True, active_or_err
        except Exception as e:
            return False, str(e)


def _read_windows_whatsapp_toasts(max_rows: int = 12) -> List[Dict[str, Any]]:
    """
    Read recent incoming WhatsApp Desktop toast notifications from Windows wpndatabase.db
    without stealing focus or disrupting WhatsApp Desktop. Safe read-only snapshot copy.
    """
    if os.name != "nt" or os.getenv("PYTEST_CURRENT_TEST"):
        return []
    db_src = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Windows\Notifications\wpndatabase.db")
    if not db_src or not os.path.exists(db_src):
        return []
    results: List[Dict[str, Any]] = []
    try:
        with tempfile.TemporaryDirectory(prefix="bhumi_wpn_") as td:
            dst = os.path.join(td, "wpn.db")
            shutil.copy2(db_src, dst)
            for ext in ("-wal", "-shm"):
                if os.path.exists(db_src + ext):
                    try:
                        shutil.copy2(db_src + ext, dst + ext)
                    except Exception:
                        pass
            conn = sqlite3.connect(dst, timeout=1.5)
            try:
                rows = conn.execute(
                    "SELECT n.Id, n.Payload, h.PrimaryId "
                    "FROM Notification n "
                    "LEFT JOIN NotificationHandler h ON n.HandlerId = h.RecordId "
                    "WHERE lower(coalesce(h.PrimaryId,'')) LIKE '%whatsapp%' "
                    "AND lower(coalesce(n.Type,'')) = 'toast' "
                    "ORDER BY n.Id DESC LIMIT ?",
                    (max(1, min(30, int(max_rows))),),
                ).fetchall()
            finally:
                conn.close()
            for nid, payload, _ in rows:
                if isinstance(payload, bytes):
                    xml_str = payload.decode("utf-8", errors="replace")
                else:
                    xml_str = str(payload or "")
                if "<toast" not in xml_str:
                    continue
                try:
                    root = ET.fromstring(xml_str)
                    texts = [
                        re.sub(r"[\u200e\u200f\u202a-\u202e\ufeff]", "", "".join(el.itertext())).strip()
                        for el in root.iter("text")
                    ]
                    texts = [t for t in texts if t]
                    if len(texts) >= 2:
                        chat_title = texts[0]
                        body = " — ".join(texts[1:])
                        results.append(
                            {
                                "wpn_id": int(nid),
                                "chat_title": chat_title,
                                "sender": chat_title,
                                "body": body,
                                "timestamp": datetime.datetime.now().strftime("%H:%M"),
                            }
                        )
                except Exception:
                    continue
    except Exception:
        return []
    return list(reversed(results))  # chronological oldest -> newest


def _is_whatsapp_desktop_running() -> bool:
    """Return True when native Windows WhatsApp Desktop (WhatsApp.Root.exe) is running interactively."""
    if os.name != "nt" or os.getenv("PYTEST_CURRENT_TEST"):
        return False
    try:
        import psutil
        for proc in psutil.process_iter(["name"]):
            nm = (proc.info.get("name") or "").lower()
            if "whatsapp" in nm:
                return True
    except Exception:
        pass
    return False


class WhatsAppService:
    """Manages logged-in WhatsApp Web/Desktop lifecycle, interactive ask-read-reply flow, calls, and smart tools."""

    def __init__(self):
        self._lock = threading.RLock()
        self._send_lock = threading.Lock()
        self._recent_send_keys: Dict[str, float] = {}
        self._driver: Optional[BaseWhatsAppDriver] = None
        self._poll_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._browser_proc: Optional[subprocess.Popen] = None
        self._last_state: Dict[str, Any] = {"state": "disabled", "connected": False}
        self._ws_listeners: List[Callable[[Dict], None]] = []
        self._pending_inbox_state: Optional[Dict[str, Any]] = None

    def configure_driver(self, driver: Optional[BaseWhatsAppDriver]) -> None:
        with self._lock:
            self._driver = driver

    def get_driver(self) -> BaseWhatsAppDriver:
        with self._lock:
            if self._driver is None:
                cdp_url = str(get_setting("whatsapp_cdp_url", "http://127.0.0.1:9222"))
                self._driver = CDPWhatsAppDriver(cdp_url=cdp_url)
            return self._driver

    def register_ws_callback(self, cb: Callable[[Dict], None]) -> None:
        with self._lock:
            if cb not in self._ws_listeners:
                self._ws_listeners.append(cb)

    def _emit_event(self, payload: Dict[str, Any]) -> None:
        for cb in list(self._ws_listeners):
            try:
                cb(payload)
            except Exception:
                pass

    def is_enabled(self) -> bool:
        init_db()
        return bool(get_setting("whatsapp_enabled", False))

    def set_enabled(self, enabled: bool) -> Dict[str, Any]:
        init_db()
        set_setting("whatsapp_enabled", bool(enabled))
        if enabled:
            self.start_polling()
            return self.get_status(refresh=True)
        else:
            self.stop_polling()
            self._last_state = {"state": "disabled", "connected": False, "enabled": False}
            return self._last_state

    def launch_whatsapp_browser(self, port: int = 9222) -> Dict[str, Any]:
        """Launch a dedicated isolated Chrome/Edge window on localhost CDP pointing to web.whatsapp.com."""
        # If CDP already responds, reuse it instead of spawning duplicate browser
        if _cdp_port_reachable(f"http://127.0.0.1:{port}", timeout=0.2):
            try:
                r = requests.get(f"http://127.0.0.1:{port}/json", timeout=1.2, proxies={"http": None, "https": None})
                if r.status_code == 200:
                    set_setting("whatsapp_cdp_url", f"http://127.0.0.1:{port}")
                    set_setting("whatsapp_enabled", True)
                    self.configure_driver(CDPWhatsAppDriver(f"http://127.0.0.1:{port}"))
                    self.start_polling()
                    return {
                        "success": True,
                        "message": f"Connected to existing CDP browser on port {port}.",
                        "status": self.get_status(refresh=True),
                    }
            except Exception:
                pass

        exe = next((p for p in BROWSER_CANDIDATES if os.path.exists(p)), None)
        if not exe:
            return {
                "success": False,
                "message": "Chrome/Edge/Brave executable not found. Start Chrome with --remote-debugging-port=9222 manually.",
            }

        env_profile = os.getenv("BHUMI_WHATSAPP_PROFILE_DIR", "").strip()
        if env_profile:
            profile_dir = os.path.abspath(env_profile)
        elif os.name == "nt" and os.getenv("LOCALAPPDATA", "").strip():
            profile_dir = os.path.abspath(os.path.join(os.getenv("LOCALAPPDATA"), "BHUMI AI", "whatsapp_profile"))
        else:
            profile_dir = os.path.abspath(os.path.join(os.getcwd(), "data", "whatsapp_profile"))
        legacy_profile = os.path.abspath(os.path.join(os.getcwd(), "data", "whatsapp_profile"))
        if profile_dir != legacy_profile and os.path.exists(legacy_profile) and not os.path.exists(profile_dir):
            try:
                shutil.copytree(legacy_profile, profile_dir)
            except Exception:
                pass
        os.makedirs(profile_dir, exist_ok=True)
        try:
            if os.name == "nt" and not os.getenv("PYTEST_CURRENT_TEST"):
                import system as system_mod
                cmd_line = (
                    f'"{exe}" --remote-debugging-port={port} '
                    f'--user-data-dir="{profile_dir}" '
                    f'--no-first-run --no-default-browser-check "https://web.whatsapp.com"'
                )
                ok_sp, _, _ = system_mod.spawn_on_default_desktop(cmd_line, hide_console=False)
                if not ok_sp:
                    proc = subprocess.Popen(
                        [
                            exe,
                            f"--remote-debugging-port={port}",
                            f"--user-data-dir={profile_dir}",
                            "--no-first-run",
                            "--no-default-browser-check",
                            "https://web.whatsapp.com",
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    self._browser_proc = proc
            else:
                proc = subprocess.Popen(
                    [
                        exe,
                        f"--remote-debugging-port={port}",
                        f"--user-data-dir={profile_dir}",
                        "--no-first-run",
                        "--no-default-browser-check",
                        "https://web.whatsapp.com",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._browser_proc = proc
            set_setting("whatsapp_cdp_url", f"http://127.0.0.1:{port}")
            set_setting("whatsapp_enabled", True)
            set_setting("whatsapp_speak_incoming", True)
            if not os.getenv("PYTEST_CURRENT_TEST"):
                if not _is_whatsapp_desktop_running():
                    try:
                        import system as system_mod
                        system_mod.open_app("whatsapp desktop", speak_out=False)
                    except Exception:
                        pass
            self.configure_driver(CDPWhatsAppDriver(f"http://127.0.0.1:{port}"))
            time.sleep(1.5)
            self.start_polling()
            return {
                "success": True,
                "message": "WhatsApp Web + Desktop integration aur permissions connect ho gayi hain! Agar WhatsApp Web QR maange toh ek baar scan kar lein.",
                "cdp_url": f"http://127.0.0.1:{port}",
                "status": self.get_status(refresh=True),
            }
        except Exception as e:
            log_error("Failed to launch WhatsApp CDP browser", e)
            return {"success": False, "message": f"Browser launch failed: {e}"}

    def disconnect(self) -> Dict[str, Any]:
        """Disable polling, close BHUMI-launched helper browser if present, and detach cleanly."""
        self.stop_polling()
        set_setting("whatsapp_enabled", False)
        if self._browser_proc and self._browser_proc.poll() is None:
            try:
                self._browser_proc.terminate()
                self._browser_proc.wait(timeout=3)
            except Exception:
                try:
                    self._browser_proc.kill()
                except Exception:
                    pass
        self._browser_proc = None
        if self._driver:
            try:
                self._driver.close()
            except Exception:
                pass
        self._driver = None
        self._last_state = {"state": "disconnected", "connected": False, "enabled": False}
        log_info("WhatsApp integration disconnected cleanly.")
        return {"success": True, "message": "WhatsApp integration disconnected.", "status": self._last_state}

    def get_status(self, refresh: bool = True) -> Dict[str, Any]:
        enabled = self.is_enabled()
        desktop_running = _is_whatsapp_desktop_running()
        if not enabled:
            return {
                "enabled": False,
                "connected": False,
                "cdp_connected": False,
                "desktop_running": desktop_running,
                "transport": "none",
                "state": "disabled",
                "speak_incoming": bool(get_setting("whatsapp_speak_incoming", True)),
                "auto_reply_enabled": bool(get_setting("whatsapp_auto_reply_enabled", False)),
                "cdp_url": get_setting("whatsapp_cdp_url", "http://127.0.0.1:9222"),
                "unread_count": len(list_whatsapp_messages(unread_only=True, limit=50)),
            }

        if refresh:
            self.poll_once(speak_incoming=False)

        with self._lock:
            st = dict(self._last_state)
        raw_state = st.get("state", "browser_not_connected")
        cdp_conn = raw_state == "connected"
        desktop_conn = bool(desktop_running and raw_state not in ("qr_required", "logged_out"))

        st["enabled"] = True
        st["cdp_connected"] = cdp_conn
        st["desktop_running"] = desktop_running
        if cdp_conn:
            st["connected"] = True
            st["transport"] = "dual" if desktop_running else "cdp_web"
        elif desktop_conn:
            st["connected"] = True
            st["state"] = "connected_desktop"
            st["transport"] = "windows_desktop"
            st["error"] = ""
        else:
            st["connected"] = False
            st["transport"] = "none"
        st["speak_incoming"] = bool(get_setting("whatsapp_speak_incoming", True))
        st["auto_reply_enabled"] = bool(get_setting("whatsapp_auto_reply_enabled", False))
        st["cdp_url"] = get_setting("whatsapp_cdp_url", "http://127.0.0.1:9222")
        st["unread_count"] = len(list_whatsapp_messages(unread_only=True, limit=50))
        return st

    def start_polling(self) -> None:
        with self._lock:
            if not self.is_enabled():
                return
            if self._poll_thread and self._poll_thread.is_alive():
                return
            self._stop_event.clear()
            self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True, name="WhatsAppPoller")
            self._poll_thread.start()

    def stop_polling(self) -> None:
        self._stop_event.set()
        if self._poll_thread and self._poll_thread.is_alive() and threading.current_thread() != self._poll_thread:
            self._poll_thread.join(timeout=2.0)
        self._poll_thread = None

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            if not self.is_enabled():
                break
            try:
                self.poll_once(speak_incoming=True)
            except Exception as e:
                log_error("WhatsApp background poll error", e)
            interval = max(3, min(60, int(get_setting("whatsapp_poll_interval_sec", 6))))
            self._stop_event.wait(timeout=interval)

    def _get_contact_pref(self, name: str) -> Dict[str, Any]:
        matches = resolve_contact_matches(name)
        if matches:
            return matches[0]
        return {"name": name, "priority": False, "muted": False, "allow_read": True}

    def poll_once(self, speak_incoming: bool = True) -> Dict[str, Any]:
        """Poll DOM once if WhatsApp is enabled, deduplicate, save new incoming messages, and evaluate rules."""
        if not self.is_enabled():
            return {"state": "disabled", "new_messages": []}

        driver = self.get_driver()
        snap = driver.inspect_state()
        state = snap.get("state", "error")

        with self._lock:
            self._last_state = {
                "state": state,
                "active_chat": snap.get("activeChat", ""),
                "has_compose_box": bool(snap.get("hasComposeBox", False)),
                "error": snap.get("error", ""),
                "checked_at": datetime.datetime.now().isoformat(),
            }

        if state != "connected":
            # Windows Desktop fallback: monitor incoming native WhatsApp Desktop toast notifications cleanly
            win_new: List[Dict[str, Any]] = []
            if isinstance(driver, CDPWhatsAppDriver) and os.name == "nt" and not os.getenv("PYTEST_CURRENT_TEST"):
                toasts = _read_windows_whatsapp_toasts(12)
                if toasts:
                    last_wpn_raw = get_setting("whatsapp_last_wpn_id", None)
                    max_id = max(int(t["wpn_id"]) for t in toasts)
                    if last_wpn_raw is None:
                        # First observation: set watermark cleanly so stale old history doesn't spam at startup
                        set_setting("whatsapp_last_wpn_id", max_id)
                    else:
                        last_wpn_id = int(last_wpn_raw or 0)
                        for t in toasts:
                            if int(t["wpn_id"]) <= last_wpn_id:
                                continue
                            chat_title = t["chat_title"]
                            pref = self._get_contact_pref(chat_title)
                            if not pref.get("allow_read", True):
                                continue
                            db_store.ensure_contact_exists(chat_title)
                            rec = record_whatsapp_message(
                                chat_title=chat_title,
                                sender=t["sender"],
                                body=t["body"],
                                msg_timestamp=t["timestamp"],
                                direction="incoming",
                                is_unread=True,
                                message_type="text",
                            )
                            if rec:
                                rec["priority"] = bool(pref.get("priority", False))
                                rec["muted"] = bool(pref.get("muted", False))
                                win_new.append(rec)
                        if max_id > last_wpn_id:
                            set_setting("whatsapp_last_wpn_id", max_id)
                if win_new:
                    self._notify_new_incoming_records(win_new, speak_incoming=speak_incoming)
            return {"state": state, "error": snap.get("error", ""), "new_messages": win_new}

        new_records: List[Dict[str, Any]] = []
        # 1. Process unread/recent previews from sidebar chat list
        for chat in snap.get("chats", []):
            title = (chat.get("title") or "").strip()
            body = (chat.get("lastMessage") or "").strip()
            unread = int(chat.get("unreadCount") or 0)
            if not title or not body or unread <= 0:
                continue

            pref = self._get_contact_pref(title)
            if not pref.get("allow_read", True):
                continue

            # Ensure contact directory learns chat titles passively without duplicating
            db_store.ensure_contact_exists(title)

            rec = record_whatsapp_message(
                chat_title=title,
                sender=title,
                body=body,
                msg_timestamp=chat.get("timestamp", ""),
                direction="incoming",
                is_unread=True,
                message_type=chat.get("messageType", "text"),
            )
            if rec:
                rec["priority"] = bool(pref.get("priority", False))
                rec["muted"] = bool(pref.get("muted", False))
                new_records.append(rec)

        # 2. Also ingest active open chat messages (deduped)
        for msg in snap.get("activeMessages", []):
            chat_title = (msg.get("chatTitle") or msg.get("sender") or "").strip()
            sender = (msg.get("sender") or chat_title).strip()
            body = (msg.get("body") or "").strip()
            direction = msg.get("direction", "incoming")
            if not chat_title or not body:
                continue
            pref = self._get_contact_pref(chat_title)
            if not pref.get("allow_read", True):
                continue
            rec = record_whatsapp_message(
                chat_title=chat_title,
                sender=sender,
                body=body,
                msg_timestamp=msg.get("timestamp", ""),
                direction=direction,
                is_unread=(direction == "incoming"),
                message_type="text",
            )
            if rec and direction == "incoming":
                rec["priority"] = bool(pref.get("priority", False))
                rec["muted"] = bool(pref.get("muted", False))
                new_records.append(rec)

        # 3. Notify UI / TTS / Smart Inbox Follow-up Suggestions / Opt-in Auto-reply ONLY for brand-new records
        self._notify_new_incoming_records(new_records, speak_incoming=speak_incoming)
        return {"state": state, "new_messages": new_records, "checked_at": self._last_state["checked_at"]}

    def _notify_new_incoming_records(self, new_records: List[Dict[str, Any]], speak_incoming: bool = True) -> None:
        from lifecycle import lifecycle
        for rec in new_records:
            _extract_suggested_followup(rec)
            muted = rec.get("muted", False)
            is_prio = bool(rec.get("priority", False))
            can_speak = (not muted) and lifecycle.should_speak_notification(kind="whatsapp", critical=is_prio)
            ask_prompt = f"{rec['sender']} ka WhatsApp par naya message aaya hai, read karun?"
            with self._lock:
                self._pending_inbox_state = {
                    "stage": "ASK_READ",
                    "msg_id": rec.get("id"),
                    "sender": rec["sender"],
                    "chat_title": rec["chat_title"],
                    "body": rec["body"],
                    "timestamp": rec.get("msg_timestamp", ""),
                    "expires_at": time.time() + 180.0,
                }
            self._emit_event({
                "type": "whatsapp_incoming",
                "message": rec,
                "ask_read": True,
                "ask_prompt": ask_prompt,
                "silent": not can_speak,
            })
            if not muted:
                push_notification(
                    "whatsapp",
                    f"WhatsApp • {rec['sender']}" + (" [Priority]" if is_prio else ""),
                    ask_prompt if can_speak else rec["body"],
                    {"chat_title": rec["chat_title"], "priority": is_prio, "ask_read": True, "ask_prompt": ask_prompt},
                    critical=False,
                )
            if speak_incoming and can_speak and not os.getenv("PYTEST_CURRENT_TEST"):
                try:
                    speak(ask_prompt)
                    mark_whatsapp_read_or_announced([rec["id"]], mark_announced=True)
                except Exception:
                    pass

            if get_setting("whatsapp_auto_reply_enabled", False):
                self._evaluate_auto_reply_rules(rec)

    def _evaluate_auto_reply_rules(self, msg_rec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Execute user-configured auto-reply rules ONLY when opt-in rules explicitly match."""
        now = datetime.datetime.now(datetime.timezone.utc)
        rules = db_store.list_wa_auto_reply_rules(enabled_only=True)
        matched_rule = None
        for r in rules:
            cf = (r.get("contact_filter") or "").strip().lower()
            sender_l = msg_rec["sender"].lower()
            chat_l = msg_rec["chat_title"].lower()
            if cf not in ("*", sender_l, chat_l):
                continue
            kw = r.get("keyword_pattern") or ""
            if kw and kw.lower() not in msg_rec["body"].lower():
                continue
            last_trig = r.get("last_triggered_at")
            if last_trig:
                prev_dt = datetime.datetime.fromisoformat(last_trig)
                if prev_dt.tzinfo is None:
                    prev_dt = prev_dt.replace(tzinfo=datetime.timezone.utc)
                elapsed_min = (now - prev_dt).total_seconds() / 60.0
                if elapsed_min < max(1, int(r.get("cooldown_minutes") or 30)):
                    continue
            matched_rule = (r["id"], msg_rec["chat_title"], r["reply_text"])
            db_store.mark_wa_rule_triggered(r["id"])
            break

        if matched_rule:
            _, recipient, reply_text = matched_rule
            ok, info = self.get_driver().send_text_message(recipient, reply_text)
            if ok:
                record_whatsapp_message(
                    chat_title=recipient,
                    sender="Me (Auto-Reply)",
                    body=reply_text,
                    direction="outgoing",
                    is_unread=False,
                )
            return {"sent": ok, "info": info, "recipient": recipient}
        return None

    # ---- Contact Disambiguation & Sending ----

    def resolve_recipient(self, raw_name: str) -> Dict[str, Any]:
        """Find candidate contacts from DB + recent chats, reporting ambiguity if multiple distinct contacts match."""
        needle = (raw_name or "").strip()
        if not needle:
            return {"status": "empty", "candidates": []}

        db_matches = resolve_contact_matches(needle)
        candidates_map: Dict[str, Dict[str, Any]] = {}
        for m in db_matches:
            candidates_map[m["whatsapp_title"].lower()] = {
                "name": m["name"],
                "whatsapp_title": m["whatsapp_title"],
                "exact": needle.lower() in (m["name"].lower(), m["whatsapp_title"].lower())
                or needle.lower() in [a.lower() for a in m.get("aliases", [])],
            }

        # Supplement from stored WhatsApp chat titles if needed
        recent = list_whatsapp_messages(contact=needle, limit=20)
        for r in recent:
            ct = r["chat_title"]
            key = ct.lower()
            if key not in candidates_map:
                candidates_map[key] = {
                    "name": ct,
                    "whatsapp_title": ct,
                    "exact": needle.lower() == key,
                }

        # Supplement with the live, currently visible WhatsApp chat list.
        try:
            snap = self.get_driver().inspect_state()
            if snap.get("state") == "connected":
                live_titles = []
                for chat in snap.get("chats", []):
                    title = str(chat.get("title") or "").strip()
                    if title:
                        live_titles.append(title)
                active = str(snap.get("activeChat") or "").strip()
                if active:
                    live_titles.append(active)
                for msg in snap.get("activeMessages", []):
                    title = str(msg.get("chatTitle") or msg.get("sender") or "").strip()
                    if title:
                        live_titles.append(title)
                for title in live_titles:
                    key = title.lower()
                    if key not in candidates_map:
                        candidates_map[key] = {
                            "name": title,
                            "whatsapp_title": title,
                            "exact": needle.lower() == key,
                        }
                    elif needle.lower() in (title.lower(), candidates_map[key]["name"].lower()):
                        candidates_map[key]["exact"] = True
                    if needle.lower() in key or key in needle.lower():
                        candidates_map[key]["exact"] = True
        except Exception:
            pass

        cands = list(candidates_map.values())
        exact_cands = [c for c in cands if c["exact"]]
        if len(exact_cands) == 1:
            return {"status": "matched", "contact": exact_cands[0], "candidates": exact_cands}
        if len(cands) == 1 and cands[0]["exact"]:
            return {"status": "matched", "contact": cands[0], "candidates": cands}
        if len(cands) > 1:
            return {"status": "ambiguous", "candidates": cands}
        return {"status": "unknown", "candidates": [{"name": needle, "whatsapp_title": needle, "exact": False}]}

    def send_message(
        self,
        recipient_query: str,
        message_text: str,
        confirmed: bool = False,
        require_confirm_on_sensitive: bool = True,
    ) -> Dict[str, Any]:
        """
        Safely prepare and send a WhatsApp message via the logged-in WhatsApp Web session.
        Requires confirmation on ambiguous contacts or sensitive content, and never fakes success.
        """
        if not self.is_enabled():
            return {
                "success": False,
                "message": "WhatsApp integration abhi disabled hai. Pehle WhatsApp Hub se enable & connect karein.",
            }

        text = (message_text or "").strip()
        if not text:
            return {"success": False, "message": "Message text empty nahi ho sakta."}

        # Handle "last message ka reply"
        rec_q = (recipient_query or "").strip()
        if rec_q.lower() in ("last", "last sender", "last message", "__last__"):
            recent = list_whatsapp_messages(limit=5)
            incoming = next((m for m in recent if m["direction"] == "incoming"), None)
            if not incoming:
                return {"success": False, "message": "Reply karne ke liye koi recent incoming WhatsApp message nahi mila."}
            rec_q = incoming["chat_title"]

        res_info = self.resolve_recipient(rec_q)
        if res_info["status"] == "ambiguous":
            names = [c["whatsapp_title"] for c in res_info["candidates"]]
            token = create_pending_action(
                "whatsapp_send",
                {"recipient": names[0], "candidates": names, "message": text},
                f"Select contact from {', '.join(names)} for WhatsApp message: {text}",
            )
            return {
                "success": False,
                "ambiguous": True,
                "require_confirmation": True,
                "candidates": names,
                "confirmation_token": token,
                "message": f"Mujhe {len(names)} milte-julte contacts mile: {', '.join(names)}. Confirm karein kis contact ko '{text}' bhejna hai?",
            }

        target_title = res_info["candidates"][0]["whatsapp_title"] if res_info["candidates"] else rec_q

        is_sensitive = bool(_SENSITIVE_SEND_PATTERNS.search(text)) or len(text) > 500
        if require_confirm_on_sensitive and is_sensitive and not confirmed:
            token = create_pending_action(
                "whatsapp_send",
                {"recipient": target_title, "message": text},
                f"Send sensitive WhatsApp message to {target_title}: {text}",
            )
            return {
                "success": False,
                "require_confirmation": True,
                "confirmation_token": token,
                "recipient": target_title,
                "message": f"Yeh message sensitive lag raha hai. Confirm karein kya main '{target_title}' ko bhejun: \"{text}\"?",
            }

        send_key = f"{target_title.lower()}|{text}"
        now_mono = time.monotonic()
        with self._send_lock:
            previous = self._recent_send_keys.get(send_key)
            self._recent_send_keys = {
                key: timestamp
                for key, timestamp in self._recent_send_keys.items()
                if now_mono - timestamp < 10.0
            }
            if previous is not None and now_mono - previous < 10.0:
                return {
                    "success": False,
                    "duplicate": True,
                    "recipient": target_title,
                    "message": "Yeh same WhatsApp message abhi bheja ja chuka hai; duplicate send roka gaya.",
                }

        driver = self.get_driver()
        snap = driver.inspect_state()
        if snap.get("state") != "connected":
            st = snap.get("state")
            if st == "qr_required":
                return {"success": False, "state": st, "message": "WhatsApp Web logged out hai — browser mein QR code scan karke login karein."}
            # Live Windows desktop fallback via WhatsApp Desktop UWP if CDP Web browser is not open
            is_live_desktop_cdp = (
                isinstance(driver, CDPWhatsAppDriver)
                and not os.getenv("PYTEST_CURRENT_TEST")
            )
            if is_live_desktop_cdp:
                phone_val = res_info["candidates"][0].get("phone", "") if res_info["candidates"] else ""
                ok_d, info_d = self._desktop_whatsapp_interact(target_title, text=text, phone=phone_val)
                if ok_d:
                    with self._send_lock:
                        self._recent_send_keys[send_key] = time.monotonic()
                    record_whatsapp_message(
                        chat_title=info_d or target_title,
                        sender="Me",
                        body=text,
                        direction="outgoing",
                        is_unread=False,
                    )
                    log_command(f"whatsapp desktop send -> {target_title}", text[:120])
                    return {
                        "success": True,
                        "recipient": target_title,
                        "transport": "windows_desktop",
                        "message": f"{target_title} ko WhatsApp par message bhej diya: \"{text}\"",
                    }
                return {
                    "success": False,
                    "state": st,
                    "message": f"'{target_title}' ko WhatsApp message send nahi ho paaya: {info_d}",
                }
            return {
                "success": False,
                "state": st,
                "message": f"WhatsApp Web abhi connected nahi hai ({snap.get('error') or st}). Browser session check karein.",
            }

        if res_info["status"] == "unknown" and not confirmed:
            token = create_pending_action(
                "whatsapp_send",
                {"recipient": target_title, "message": text, "recipient_unverified": True},
                f"Confirm sending WhatsApp message to unverified recipient {target_title}: {text}",
            )
            return {
                "success": False,
                "require_confirmation": True,
                "unknown_recipient": True,
                "recipient": target_title,
                "confirmation_token": token,
                "message": f"'{target_title}' ko verify nahi kar paayi. Confirm karein ke yahi naam hai.",
            }

        ok, detail = driver.send_text_message(target_title, text)
        if ok:
            with self._send_lock:
                self._recent_send_keys[send_key] = time.monotonic()
            record_whatsapp_message(
                chat_title=detail or target_title,
                sender="Me",
                body=text,
                direction="outgoing",
                is_unread=False,
            )
            log_command(f"whatsapp send -> {detail or target_title}", text[:120])
            return {
                "success": True,
                "recipient": detail or target_title,
                "message": f"{detail or target_title} ko WhatsApp par message successfully send kar diya: \"{text}\"",
            }

        log_error(f"WhatsApp send failed for {target_title}: {detail}")
        return {
            "success": False,
            "recipient": target_title,
            "message": f"'{target_title}' ko message send nahi ho paaya: {detail}",
        }

    # ---- Interactive Ask-to-Read -> Read -> Dictate Reply -> Send State ----

    def get_pending_inbox_state(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            st = self._pending_inbox_state
            if not st:
                return None
            if time.time() > float(st.get("expires_at", 0)):
                self._pending_inbox_state = None
                return None
            return dict(st)

    def clear_pending_inbox_state(self) -> None:
        with self._lock:
            self._pending_inbox_state = None

    def set_pending_inbox_offer(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self._pending_inbox_state = {
                "stage": "ASK_READ",
                "msg_id": rec.get("id"),
                "sender": rec.get("sender", "Unknown"),
                "chat_title": rec.get("chat_title", rec.get("sender", "Unknown")),
                "body": rec.get("body", ""),
                "timestamp": rec.get("msg_timestamp", ""),
                "expires_at": time.time() + 180.0,
            }
            return dict(self._pending_inbox_state)

    def accept_read_offered_message(self) -> Dict[str, Any]:
        st = self.get_pending_inbox_state()
        if not st:
            recent = [m for m in list_whatsapp_messages(unread_only=True, limit=5) if m["direction"] == "incoming"]
            if not recent:
                recent = [m for m in list_whatsapp_messages(limit=5) if m["direction"] == "incoming"]
            if not recent:
                return {"success": False, "message": "Read karne ke liye abhi koi naya WhatsApp message nahi hai."}
            m = recent[0]
            st = {
                "stage": "ASK_READ",
                "msg_id": m.get("id"),
                "sender": m["sender"],
                "chat_title": m["chat_title"],
                "body": m["body"],
                "timestamp": m.get("msg_timestamp", ""),
            }

        if st.get("msg_id"):
            mark_whatsapp_read_or_announced([int(st["msg_id"])], mark_read=True, mark_announced=True)

        with self._lock:
            self._pending_inbox_state = {
                "stage": "AWAIT_REPLY",
                "msg_id": st.get("msg_id"),
                "sender": st["sender"],
                "chat_title": st["chat_title"],
                "body": st["body"],
                "timestamp": st.get("timestamp", ""),
                "expires_at": time.time() + 180.0,
            }

        return {
            "success": True,
            "sender": st["sender"],
            "chat_title": st["chat_title"],
            "body": st["body"],
            "awaiting_reply": True,
            "message": f"{st['sender']} ne WhatsApp par likha hai: \"{st['body']}\". Kya aap iska reply bhejna chahenge?",
        }

    def decline_pending_inbox_state(self) -> Dict[str, Any]:
        st = self.get_pending_inbox_state()
        stage = (st or {}).get("stage", "")
        self.clear_pending_inbox_state()
        if stage == "AWAIT_REPLY":
            return {"success": True, "message": "Theek hai, reply nahi bhej rahi."}
        return {"success": True, "message": "Theek hai, abhi read nahi kar rahi."}

    def begin_compose_for(self, recipient_query: str) -> Dict[str, Any]:
        rec_q = (recipient_query or "").strip()
        if not rec_q:
            return {"success": False, "message": "Kis contact ko WhatsApp message bhejna hai?"}
        res_info = self.resolve_recipient(rec_q)
        target = res_info["candidates"][0]["whatsapp_title"] if res_info["candidates"] else rec_q
        with self._lock:
            self._pending_inbox_state = {
                "stage": "AWAIT_SEND_TEXT",
                "sender": target,
                "chat_title": target,
                "body": "",
                "expires_at": time.time() + 180.0,
            }
        return {
            "success": True,
            "recipient": target,
            "awaiting_send_text": True,
            "message": f"Boliye, {target} ko WhatsApp par kya message bhejna hai?",
        }

    # ---- Windows Desktop WhatsApp Call & Send UIAutomation Helper ----

    def _desktop_whatsapp_interact(
        self,
        contact_title: str,
        text: Optional[str] = None,
        call_mode: Optional[str] = None,
        phone: str = "",
    ) -> Tuple[bool, str]:
        """Interact with native Windows WhatsApp Desktop app cleanly via WinSta0\\Default + scoped UIAutomation."""
        if os.name != "nt" or os.getenv("PYTEST_CURRENT_TEST"):
            return False, "Desktop WhatsApp interaction unavailable in test/non-Windows environment."
        import system as system_mod

        # Run directly ONLY when this process itself executes inside the interactive 'Default' desktop;
        # otherwise (tray/daemon/alternate desktop like exebox-*), always spawn helper on WinSta0\Default.
        on_default_desktop = system_mod.get_desktop_name().lower() == "default"
        if on_default_desktop:
            return _execute_windows_desktop_whatsapp(
                contact_title=contact_title,
                text=text,
                call_mode=call_mode,
                phone=phone,
            )

        with tempfile.TemporaryDirectory(prefix="bhumi_wa_uia_") as td:
            in_path = os.path.join(td, "req.json")
            out_path = os.path.join(td, "res.json")
            with open(in_path, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "contact_title": contact_title,
                        "text": text,
                        "call_mode": call_mode,
                        "phone": phone,
                    },
                    fh,
                )
            cmd = f'"{sys.executable}" "{os.path.abspath(__file__)}" --desktop-action "{in_path}" "{out_path}"'
            ok_sp, _, sp_err = system_mod.spawn_on_default_desktop(cmd, hide_console=True)
            if not ok_sp:
                return False, f"Default desktop worker spawn failed: {sp_err}"
            deadline = time.monotonic() + 34.0
            while time.monotonic() < deadline:
                if os.path.exists(out_path) and os.path.getsize(out_path) > 2:
                    time.sleep(0.08)
                    try:
                        with open(out_path, "r", encoding="utf-8") as fh:
                            payload = json.load(fh)
                        return bool(payload.get("ok")), str(payload.get("detail") or "")
                    except Exception as e:
                        return False, str(e)
                time.sleep(0.15)
            return False, "WhatsApp Desktop UIA worker timed out."

    def call_contact(self, recipient_query: str, video: bool = False, confirmed: bool = False) -> Dict[str, Any]:
        """Initiate a real WhatsApp Voice or Video call to a resolved contact via driver or WhatsApp Desktop."""
        if not self.is_enabled():
            return {
                "success": False,
                "message": "WhatsApp integration abhi disabled hai. Pehle WhatsApp Hub se enable & connect karein.",
            }
        rec_q = (recipient_query or "").strip()
        if not rec_q:
            return {"success": False, "message": "Kis contact ko WhatsApp call karni hai?"}

        res_info = self.resolve_recipient(rec_q)
        if res_info["status"] == "ambiguous":
            names = [c["whatsapp_title"] for c in res_info["candidates"]]
            token = create_pending_action(
                "whatsapp_call",
                {"recipient": names[0], "candidates": names, "video": bool(video)},
                f"Select contact from {', '.join(names)} for WhatsApp {'video ' if video else ''}call",
            )
            return {
                "success": False,
                "ambiguous": True,
                "require_confirmation": True,
                "candidates": names,
                "confirmation_token": token,
                "message": f"Mujhe {len(names)} milte-julte contacts mile: {', '.join(names)}. Confirm karein kis ko call lagani hai?",
            }

        if res_info["status"] == "unknown" and not confirmed:
            target = res_info["candidates"][0]["whatsapp_title"]
            token = create_pending_action(
                "whatsapp_call",
                {"recipient": target, "video": bool(video), "recipient_unverified": True},
                f"Confirm WhatsApp {'video ' if video else ''}call to unverified recipient {target}",
            )
            return {
                "success": False,
                "require_confirmation": True,
                "unknown_recipient": True,
                "recipient": target,
                "confirmation_token": token,
                "message": f"WhatsApp contacts mein '{target}' nahi mili. Naam confirm karein ya contact ko pehle WhatsApp mein add karein.",
            }

        cand = res_info["candidates"][0] if res_info["candidates"] else {"whatsapp_title": rec_q, "phone": ""}
        target_title = cand.get("whatsapp_title") or rec_q
        phone_val = cand.get("phone", "")
        call_label = "video call" if video else "voice call"

        driver = self.get_driver()
        # Allow custom/test driver to handle place_call cleanly
        if not isinstance(driver, CDPWhatsAppDriver):
            ok, detail = driver.place_call(target_title, video=video)
            if ok:
                log_command(f"whatsapp {call_label} -> {target_title}", detail or "Initiated")
                return {
                    "success": True,
                    "recipient": target_title,
                    "video": bool(video),
                    "message": f"{target_title} ko WhatsApp {call_label} laga rahi hoon!",
                }
            return {
                "success": False,
                "recipient": target_title,
                "message": f"{target_title} ko call nahi lag paayi: {detail}",
            }

        ok_d, info_d = self._desktop_whatsapp_interact(
            target_title,
            call_mode="video" if video else "audio",
            phone=phone_val,
        )
        if ok_d:
            log_command(f"whatsapp {call_label} -> {target_title}", "Desktop UIA initiated")
            return {
                "success": True,
                "recipient": target_title,
                "video": bool(video),
                "message": f"{target_title} ko WhatsApp {call_label} laga rahi hoon!",
            }
        return {
            "success": False,
            "recipient": target_title,
            "message": f"{target_title} ko call nahi lag paayi: {info_d}",
        }

    # ---- Smart Assistant Queries & Summaries ----

    def query_who_messaged(self) -> Dict[str, Any]:
        if not self.is_enabled():
            return {"success": False, "message": "WhatsApp integration abhi disabled hai."}
        self.poll_once(speak_incoming=False)
        msgs = list_whatsapp_messages(unread_only=True, limit=25)
        if not msgs:
            recent = [m for m in list_whatsapp_messages(limit=10) if m["direction"] == "incoming"]
            if not recent and os.name == "nt" and not os.getenv("PYTEST_CURRENT_TEST"):
                for t in _read_windows_whatsapp_toasts(3):
                    r = record_whatsapp_message(
                        chat_title=t["chat_title"],
                        sender=t["sender"],
                        body=t["body"],
                        msg_timestamp=t["timestamp"],
                        direction="incoming",
                        is_unread=True,
                        message_type="text",
                    )
                    if r:
                        recent.append(r)
                recent = recent or [m for m in list_whatsapp_messages(limit=10) if m["direction"] == "incoming"]
            if not recent:
                return {"success": True, "senders": [], "messages": [], "message": "Abhi koi naya WhatsApp message nahi aaya hai."}
            latest = recent[0]
            return {
                "success": True,
                "senders": [latest["sender"]],
                "messages": recent[:5],
                "message": f"Abhi koi unread message nahi hai. Last message {latest['sender']} ka tha ({latest['msg_timestamp']}): \"{latest['body']}\"",
            }
        senders = list(dict.fromkeys(m["sender"] for m in msgs))
        preview = "; ".join(f"{m['sender']}: {m['body'][:60]}" for m in msgs[:4])
        return {
            "success": True,
            "senders": senders,
            "messages": msgs,
            "message": f"{len(msgs)} unread message(s) from {', '.join(senders)} — {preview}",
        }

    def query_contact_messages(self, contact_name: str, limit: int = 10) -> Dict[str, Any]:
        if not self.is_enabled():
            return {"success": False, "message": "WhatsApp integration abhi disabled hai."}
        self.poll_once(speak_incoming=False)
        msgs = list_whatsapp_messages(contact=contact_name, limit=limit)
        if not msgs:
            return {"success": True, "messages": [], "message": f"'{contact_name}' ka koi WhatsApp message history mein nahi mila."}
        latest = msgs[0]
        return {
            "success": True,
            "contact": latest["chat_title"],
            "messages": msgs,
            "message": f"{latest['sender']} ne bheja ({latest['msg_timestamp']}): \"{latest['body']}\"",
        }

    def query_last_message(self) -> Dict[str, Any]:
        if not self.is_enabled():
            return {"success": False, "message": "WhatsApp integration abhi disabled hai."}
        self.poll_once(speak_incoming=False)
        msgs = [m for m in list_whatsapp_messages(limit=10) if m["direction"] == "incoming"]
        if not msgs:
            return {"success": True, "messages": [], "message": "Koi incoming WhatsApp message abhi record mein nahi hai."}
        last = msgs[0]
        return {
            "success": True,
            "last_message": last,
            "message": f"Last message {last['sender']} ka tha ({last['msg_timestamp']}): \"{last['body']}\"",
        }

    def summarize_unread(self, use_ai: bool = True) -> Dict[str, Any]:
        if not self.is_enabled():
            return {"success": False, "message": "WhatsApp integration abhi disabled hai."}
        self.poll_once(speak_incoming=False)
        msgs = list_whatsapp_messages(unread_only=True, limit=25)
        if not msgs:
            return {"success": True, "count": 0, "summary": "Koi unread WhatsApp message nahi hai.", "message": "Koi unread WhatsApp message nahi hai."}

        bullets = [f"- {m['sender']} ({m['msg_timestamp']}): {m['body']}" for m in msgs[:12]]
        raw_digest = "\n".join(bullets)
        summary_text = f"Aapke {len(msgs)} unread WhatsApp messages hain:\n" + raw_digest
        if use_ai and os.getenv("GEMINI_API_KEY", "").strip():
            try:
                import ai_gemini
                ai_sum = ai_gemini.summarize_text_prompt(
                    "In unread WhatsApp messages ka concise Hinglish summary 3-4 lines mein do.",
                    untrusted_body=raw_digest,
                    source_label="whatsapp_unread",
                )
                if ai_sum:
                    summary_text = ai_sum
            except Exception:
                pass
        return {"success": True, "count": len(msgs), "messages": msgs, "summary": summary_text, "message": summary_text}

    def suggest_reply(self, contact_name: Optional[str] = None) -> Dict[str, Any]:
        if not self.is_enabled():
            return {"success": False, "message": "WhatsApp integration abhi disabled hai."}
        msgs = list_whatsapp_messages(contact=contact_name, limit=8)
        incoming = next((m for m in msgs if m["direction"] == "incoming"), None)
        if not incoming:
            return {"success": False, "message": "Reply suggest karne ke liye koi incoming message nahi mila."}

        body_l = incoming["body"].lower()
        if any(k in body_l for k in ("available", "free", "call", "baat", "meeting")):
            draft = "Haan, main abhi available hoon — thodi der mein connect karte hain."
        elif any(k in body_l for k in ("kahan", "where", "kab", "time", "aa rahe")):
            draft = "Main bas 10-15 minute mein pahunch raha hoon."
        elif any(k in body_l for k in ("thanks", "thank you", "shukriya")):
            draft = "You're welcome! Batana agar kuch aur chahiye."
        else:
            draft = f"Okay {incoming['sender'].split()[0]}, message mil gaya — thodi der mein detail mein reply karta hoon."

        if os.getenv("GEMINI_API_KEY", "").strip():
            try:
                import ai_gemini
                ai_draft = ai_gemini.summarize_text_prompt(
                    f"Suggest ONE natural short Hinglish reply without quotes for this incoming message from {incoming['sender']}.",
                    untrusted_body=incoming["body"],
                    source_label="whatsapp_reply_ctx",
                )
                if ai_draft and len(ai_draft) < 280:
                    draft = ai_draft.strip().strip('"')
            except Exception:
                pass

        return {
            "success": True,
            "recipient": incoming["chat_title"],
            "original_message": incoming["body"],
            "suggested_reply": draft,
            "auto_sent": False,
            "message": f"{incoming['sender']} ke message \"{incoming['body']}\" ke liye suggested reply (draft only, bheja nahi gaya): \"{draft}\"",
        }

    def summarize_conversation(self, contact_name: str, limit: int = 15) -> Dict[str, Any]:
        if not self.is_enabled():
            return {"success": False, "message": "WhatsApp integration abhi disabled hai."}
        msgs = list_whatsapp_messages(contact=contact_name, limit=limit)
        if not msgs:
            return {"success": True, "messages": [], "summary": f"'{contact_name}' ke saath koi WhatsApp chat record nahi mila.", "message": f"'{contact_name}' ke saath koi WhatsApp chat record nahi mila."}
        ordered = list(reversed(msgs))
        lines = [f"- {m['sender']} ({m['msg_timestamp']}): {m['body']}" for m in ordered]
        summary_text = f"{ordered[-1]['chat_title']} ke recent {len(ordered)} messages:\n" + "\n".join(lines)
        if os.getenv("GEMINI_API_KEY", "").strip():
            try:
                import ai_gemini
                ai_sum = ai_gemini.summarize_text_prompt(
                    f"{contact_name} ke saath is WhatsApp conversation ko concise Hinglish mein summarize karo.",
                    untrusted_body="\n".join(lines),
                    source_label="whatsapp_chat",
                )
                if ai_sum:
                    summary_text = ai_sum
            except Exception:
                pass
        return {"success": True, "contact": ordered[-1]["chat_title"], "messages": ordered, "summary": summary_text, "message": summary_text}

    def search_messages(self, contact: Optional[str] = None, keyword: Optional[str] = None, limit: int = 25) -> Dict[str, Any]:
        if not self.is_enabled():
            return {"success": False, "messages": [], "message": "WhatsApp integration abhi disabled hai."}
        msgs = list_whatsapp_messages(contact=contact, keyword=keyword, limit=limit)
        return {
            "success": True,
            "count": len(msgs),
            "messages": msgs,
            "message": f"{len(msgs)} matching WhatsApp message(s) mile." if msgs else "Koi matching WhatsApp message nahi mila.",
        }

    def recover_scheduled_messages(self) -> int:
        init_db()
        sched = get_scheduler()
        recovered = 0
        pending = db_store.list_wa_scheduled(pending_only=True)
        now = datetime.datetime.now()
        for row in pending:
            sid = row["id"]
            send_at = datetime.datetime.fromisoformat(row["send_at"])
            if send_at <= now:
                self._execute_scheduled_send(sid)
            else:
                sched.add_job(self._execute_scheduled_send, args=[sid], trigger=DateTrigger(run_date=send_at), id=f"wa_sched_{sid}", replace_existing=True)
            recovered += 1
        return recovered

    def cancel_scheduled_message(self, sched_id: int) -> Dict[str, Any]:
        init_db()
        rows = [r for r in db_store.list_wa_scheduled() if r["id"] == int(sched_id)]
        if not rows:
            return {"success": False, "message": "Scheduled message not found."}
        db_store.update_wa_scheduled_status(sched_id, "cancelled")
        try:
            get_scheduler().remove_job(f"wa_sched_{sched_id}")
        except Exception:
            pass
        return {"success": True, "message": "Scheduled WhatsApp message cancelled."}

    # ---- Scheduled WhatsApp Messages ----

    def schedule_message(self, recipient: str, message: str, send_at: datetime.datetime) -> Dict[str, Any]:
        init_db()
        if not recipient.strip() or not message.strip():
            return {"success": False, "message": "Recipient and message are required."}
        sid = db_store.create_wa_scheduled(recipient, message, send_at)

        sched = get_scheduler()
        sched.add_job(
            self._execute_scheduled_send,
            args=[sid],
            trigger=DateTrigger(run_date=send_at),
            id=f"wa_sched_{sid}",
            replace_existing=True,
        )
        return {
            "success": True,
            "id": sid,
            "recipient": recipient.strip(),
            "send_at": send_at.isoformat(),
            "message": f"{recipient} ke liye WhatsApp message {send_at.strftime('%Y-%m-%d %H:%M')} par schedule ho gaya.",
        }

    def _execute_scheduled_send(self, sched_id: int) -> None:
        row = db_store.get_pending_wa_scheduled_for_exec(sched_id)
        if not row:
            return
        rec = row["recipient"]
        msg = row["message"]

        res = self.send_message(rec, msg, confirmed=True, require_confirm_on_sensitive=False)
        if res.get("success"):
            db_store.update_wa_scheduled_status(sched_id, "sent")
        else:
            db_store.update_wa_scheduled_status(sched_id, "failed", res.get("message", "Unknown send error"))
        push_notification(
            "whatsapp_scheduled",
            f"Scheduled WhatsApp ({rec})",
            res.get("message", ""),
            {"scheduled_id": sched_id, "success": bool(res.get("success"))},
        )

    def list_scheduled_messages(self) -> List[Dict[str, Any]]:
        init_db()
        return db_store.list_wa_scheduled(pending_only=False)

    def list_auto_reply_rules(self) -> List[Dict[str, Any]]:
        init_db()
        return db_store.list_wa_auto_reply_rules(enabled_only=False)

    def add_auto_reply_rule(
        self,
        contact_filter: str,
        reply_text: str,
        keyword_pattern: str = "",
        enabled: bool = False,
        cooldown_minutes: int = 30,
    ) -> Dict[str, Any]:
        init_db()
        rid = db_store.add_wa_auto_reply_rule(
            contact_filter=contact_filter,
            reply_text=reply_text,
            keyword_pattern=keyword_pattern,
            enabled=enabled,
            cooldown_minutes=cooldown_minutes,
        )
        return {"success": True, "id": rid}


# Singleton service instance used across backend routes & assistant
whatsapp_service = WhatsAppService()


def _clipboard_set_unicode(text: str) -> bool:
    """Copy Unicode text safely to the Windows clipboard."""
    try:
        import win32clipboard
        import win32con
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
            return True
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        return False


def _find_wa_desktop_hwnd_ctypes() -> int:
    """Enumerate Windows via ctypes (WNDENUMPROC returning True) to locate WhatsApp Desktop even in tray."""
    import ctypes
    import ctypes.wintypes as wt
    import psutil

    u32 = ctypes.windll.user32
    found: List[Tuple[int, int]] = []  # (priority, hwnd)
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def _cb(hwnd, _lparam):
        try:
            length = u32.GetWindowTextLengthW(hwnd)
            title = ""
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                u32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.strip()
            cbuf = ctypes.create_unicode_buffer(256)
            u32.GetClassNameW(hwnd, cbuf, 256)
            cls = cbuf.value
            pid = wt.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pname = ""
            try:
                pname = psutil.Process(pid.value).name().lower()
            except Exception:
                pass
            vis = bool(u32.IsWindowVisible(hwnd))
            if "whatsapp.root" in pname and cls in ("WinUIDesktopWin32WindowClass", "ApplicationFrameWindow"):
                found.append((0 if vis else 1, int(hwnd)))
            elif ("whatsapp" in title.lower()) and cls in ("WinUIDesktopWin32WindowClass", "ApplicationFrameWindow", "Chrome_WidgetWin_1") and "msedgewebview2" not in pname:
                found.append((2 if vis else 3, int(hwnd)))
            elif "msedgewebview2" in pname and cls == "Chrome_WidgetWin_1" and "whatsapp" in title.lower():
                found.append((4 if vis else 5, int(hwnd)))
        except Exception:
            pass
        return True

    cb = WNDENUMPROC(_cb)
    u32.EnumWindows(cb, 0)
    if not found:
        return 0
    found.sort(key=lambda x: x[0])
    return found[0][1]


def _activate_wa_desktop_window(u32, text: Optional[str] = None, digits: str = "") -> int:
    """Wake, surface (even from Windows 11 system tray), and return visible WhatsApp Desktop HWND."""
    hwnd = _find_wa_desktop_hwnd_ctypes()
    is_vis = bool(hwnd and u32.IsWindowVisible(hwnd))
    if text and len(digits) >= 8:
        import urllib.parse
        uri = f"whatsapp://send?phone={digits}&text={urllib.parse.quote(text)}"
        subprocess.Popen(["cmd", "/c", "start", "", uri], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
        hwnd = 0
        is_vis = False
    elif not hwnd or not is_vis:
        import system as system_mod
        app_id = system_mod._lookup_uwp_app_id("whatsapp")
        if app_id:
            subprocess.Popen(
                ["explorer.exe", f"shell:AppsFolder\\{app_id}"],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
        else:
            subprocess.Popen(["cmd", "/c", "start", "", "whatsapp:"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))

    if not hwnd or not is_vis:
        for _ in range(32):
            time.sleep(0.22)
            cand = _find_wa_desktop_hwnd_ctypes()
            if cand and u32.IsWindowVisible(cand):
                hwnd = cand
                break
            if cand and not hwnd:
                hwnd = cand
    return hwnd


def _execute_windows_desktop_whatsapp(
    contact_title: str,
    text: Optional[str] = None,
    call_mode: Optional[str] = None,
    phone: str = "",
) -> Tuple[bool, str]:
    """Run fast, scoped UIAutomation against WhatsApp Desktop inside WinSta0\\Default."""
    try:
        import ctypes
        import comtypes.client
        import pyautogui
        import win32gui

        pyautogui.FAILSAFE = False
        digits = re.sub(r"\D", "", phone or "")
        u32 = ctypes.windll.user32
        hwnd = _activate_wa_desktop_window(u32, text=text, digits=digits)
        if not hwnd:
            return False, "WhatsApp Desktop window open nahi hui. Check karein ki WhatsApp Desktop app installed aur logged in hai."

        try:
            u32.AllowSetForegroundWindow(-1)
            u32.ShowWindow(hwnd, 9)  # SW_RESTORE
            time.sleep(0.25)
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            if (r - l) < 960:
                u32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE so split list + chat/call header fit side-by-side
            u32.SetForegroundWindow(hwnd)
        except Exception:
            pass
        time.sleep(0.45)

        uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
        uia = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=uia_mod.IUIAutomation)
        win_el = uia.ElementFromHandle(hwnd)
        walker = uia.ControlViewWalker

        def _walk_elements(root_el, max_nodes: int = 240):
            res = []
            q = [root_el]
            while q and len(res) < max_nodes:
                cur = q.pop(0)
                res.append(cur)
                try:
                    ch = walker.GetFirstChildElement(cur)
                    while ch and (len(res) + len(q)) < max_nodes * 2:
                        q.append(ch)
                        ch = walker.GetNextSiblingElement(ch)
                except Exception:
                    pass
            return res

        def _get_rect(el) -> Tuple[int, int, int, int]:
            try:
                rc = el.CurrentBoundingRectangle
                return int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)
            except Exception:
                return 0, 0, 0, 0

        def _click_or_invoke(el, win_rect: Tuple[int, int, int, int]) -> bool:
            try:
                pat = el.GetCurrentPattern(10017)  # UIA_ScrollItemPatternId
                sc = pat.QueryInterface(uia_mod.IUIAutomationScrollItemPattern)
                sc.ScrollIntoView()
                time.sleep(0.08)
            except Exception:
                pass
            l, t, r, b = _get_rect(el)
            wl, wt_, wr, wb = win_rect
            if r > l and b > t:
                cx = max(wl + 6, min(wr - 6, (l + r) // 2))
                cy = max(wt_ + 6, min(wb - 6, (t + b) // 2))
                if wl <= cx <= wr and wt_ <= cy <= wb:
                    pyautogui.click(cx, cy)
                    return True
            try:
                pat = el.GetCurrentPattern(10000)  # UIA_InvokePatternId
                inv = pat.QueryInterface(uia_mod.IUIAutomationInvokePattern)
                inv.Invoke()
                return True
            except Exception:
                try:
                    el.SetFocus()
                    pyautogui.press("enter")
                    return True
                except Exception:
                    return False

        def _paste_into_el(el, val: str, win_rect: Tuple[int, int, int, int]) -> bool:
            if el is not None:
                _click_or_invoke(el, win_rect)
                try:
                    el.SetFocus()
                except Exception:
                    pass
                time.sleep(0.10)
            pyautogui.hotkey("ctrl", "a")
            time.sleep(0.04)
            pyautogui.press("backspace")
            time.sleep(0.04)
            if _clipboard_set_unicode(val):
                pyautogui.hotkey("ctrl", "v")
            else:
                pyautogui.write(val, interval=0.015)
            return True

        def _get_main_shell_children():
            """Locate RootWebArea's main horizontal split children + popover bucket cleanly in <120ms."""
            rw = win_el.FindFirst(4, uia.CreatePropertyCondition(30011, "RootWebArea"))
            if not rw:
                return None, [], None
            mount = walker.GetFirstChildElement(rw)
            app_wrap = walker.GetFirstChildElement(mount) if mount else None
            popover_bucket = None
            split_row = None
            cur = walker.GetFirstChildElement(app_wrap) if app_wrap else None
            while cur:
                aid = cur.CurrentAutomationId or ""
                if aid == "wa-popovers-bucket":
                    popover_bucket = cur
                elif cur.CurrentControlType == 50026:
                    rc = _get_rect(cur)
                    if (rc[2] - rc[0]) > 500 and (rc[3] - rc[1]) > 300:
                        split_row = cur
                cur = walker.GetNextSiblingElement(cur)
            siblings = []
            if split_row:
                ch = walker.GetFirstChildElement(split_row)
                while ch and len(siblings) < 35:
                    siblings.append(ch)
                    ch = walker.GetNextSiblingElement(ch)
            return rw, siblings, popover_bucket

        win_rect = win32gui.GetWindowRect(hwnd)

        # Wait briefly (up to ~3.5s) until WebView2 search input (_r_d_) mounts
        search_el = None
        for _ in range(10):
            search_el = win_el.FindFirst(4, uia.CreatePropertyCondition(30011, "_r_d_"))
            if search_el is not None:
                break
            time.sleep(0.32)

        # Ensure "All" filter is selected so unread/group filters never hide a contact
        try:
            all_btn = win_el.FindFirst(4, uia.CreatePropertyCondition(30011, "all-filter"))
            if all_btn is not None:
                _click_or_invoke(all_btn, win_rect)
                time.sleep(0.15)
        except Exception:
            pass

        search_target = digits if len(digits) >= 8 else (contact_title or "").strip()
        if not search_target:
            return False, "Contact name empty hai."

        # 1. Search and select contact chat cleanly inside bounded chat list panel (avoids 13,000+ node full scan)
        if not (text and len(digits) >= 8):
            if search_el is not None:
                _paste_into_el(search_el, search_target, win_rect)
            else:
                pyautogui.hotkey("ctrl", "alt", "/")
                time.sleep(0.22)
                _paste_into_el(None, search_target, win_rect)

            search_bottom = _get_rect(search_el)[3] if search_el is not None else (win_rect[1] + 185)
            time.sleep(0.75)
            norm_q = search_target.lower().strip()
            tokens_q = [tok for tok in re.split(r"\s+", norm_q) if len(tok) >= 2]
            best_row = None
            best_score = -1

            c_li = uia.CreatePropertyCondition(30003, 50029)
            c_mi = uia.CreatePropertyCondition(30003, 50007)
            c_row = uia.CreateOrCondition(c_li, c_mi)
            _, split_children, _ = _get_main_shell_children()
            div_idx_l = next(
                (idx for idx, s in enumerate(split_children) if "resize the chat list" in (s.CurrentName or "").lower()),
                -1,
            )
            divider_x = _get_rect(split_children[div_idx_l])[0] if div_idx_l >= 0 else (win_rect[0] + 720)
            left_sibs = split_children[:div_idx_l] if div_idx_l >= 0 else split_children
            list_candidates = []
            for s in left_sibs:
                rc = _get_rect(s)
                if rc[0] >= win_rect[0] + 55 and rc[2] <= divider_x + 25 and rc[3] > search_bottom + 40:
                    try:
                        arr = s.FindAll(4, c_row)
                        for idx_r in range(min(arr.Length, 40)):
                            list_candidates.append(arr.GetElement(idx_r))
                    except Exception:
                        list_candidates.extend(_walk_elements(s, max_nodes=80))
            if not list_candidates:
                list_candidates = _walk_elements(win_el, max_nodes=140)

            for el in list_candidates:
                try:
                    ctype = el.CurrentControlType
                    aid = el.CurrentAutomationId or ""
                    if ctype not in (50029, 50007, 50026) or aid == "_r_d_":
                        continue
                    nm = (el.CurrentName or "").strip()
                    if not nm or len(nm) > 260:
                        continue
                    el_l, el_t, el_r, el_b = _get_rect(el)
                    if el_r <= el_l or el_b <= el_t or el_t < max(search_bottom - 4, win_rect[1] + 135) or el_l < win_rect[0] + 55 or el_l > divider_x:
                        continue
                    nm_clean = re.sub(r"^\d+\s+unread\s+messages?\s+", "", nm, flags=re.IGNORECASE).strip()
                    nm_l = nm_clean.lower()
                    if nm_l.startswith(("chats", "contacts", "messages", "search or start", "search group")):
                        continue
                    score = 0
                    if nm_l == norm_q or nm_l.startswith(norm_q + " "):
                        score = 100
                    elif re.search(rf"\b{re.escape(norm_q)}\b", nm_l):
                        score = 80
                    elif tokens_q and all(tok in nm_l for tok in tokens_q):
                        score = 60
                    elif norm_q in nm_l:
                        score = 40
                    if score > 0 and ctype == 50029:
                        score += 10
                    if score > best_score:
                        best_score = score
                        best_row = el
                except Exception:
                    continue

            if best_row is None:
                return False, f"WhatsApp par '{contact_title}' naam ka contact ya chat nahi mili."
            _click_or_invoke(best_row, win_rect)
            time.sleep(0.55)

        c_edit = uia.CreatePropertyCondition(30003, 50004)
        c_btn = uia.CreatePropertyCondition(30003, 50000)
        c_ctrl = uia.CreateOrCondition(c_edit, c_btn)

        def _collect_findall(containers, max_items: int = 80):
            res = []
            for root_el in containers:
                if root_el is None:
                    continue
                try:
                    arr = root_el.FindAll(4, c_ctrl)
                    for idx_c in range(min(arr.Length, max_items)):
                        res.append(arr.GetElement(idx_c))
                except Exception:
                    pass
            return res

        # 2. Scope inspection strictly to siblings AFTER "Resize the chat list panel" (<20ms native FindAll!)
        _, split_children, popover_bucket = _get_main_shell_children()
        div_idx = next(
            (idx for idx, s in enumerate(split_children) if "resize the chat list" in (s.CurrentName or "").lower()),
            -1,
        )
        divider_x = _get_rect(split_children[div_idx])[2] if div_idx >= 0 else (win_rect[0] + 720)
        right_roots = split_children[div_idx + 1 :] if div_idx >= 0 else split_children
        right_pane_els = _collect_findall(right_roots, max_items=90)
        if not right_pane_els:
            right_pane_els = _walk_elements(win_el, max_nodes=140)

        compose_el = None
        for el in right_pane_els:
            try:
                if el.CurrentControlType == 50004:
                    aid = el.CurrentAutomationId or ""
                    nm = (el.CurrentName or "").lower()
                    if aid != "_r_d_" and "search" not in nm and ("type a message" in nm or "message" in nm or _get_rect(el)[1] > win_rect[3] - 240):
                        compose_el = el
                        break
            except Exception:
                continue

        if call_mode:
            want_video = call_mode == "video"

            def _find_call_btn(elements, direct_only=True):
                for el in elements:
                    try:
                        if el.CurrentControlType not in (50000, 50011):
                            continue
                        nm = (el.CurrentName or "").strip().lower()
                        if not nm:
                            continue
                        if want_video and ("video call" in nm or ("video" in nm and "call" in nm)):
                            return el
                        if (not want_video) and ("voice call" in nm or "audio call" in nm):
                            return el
                        if (not direct_only) and nm in ("call", "start call", "make a call", "voice and video calls"):
                            rc = _get_rect(el)
                            if rc[1] < win_rect[1] + 280 and rc[0] >= divider_x - 20:
                                return el
                    except Exception:
                        continue
                return None

            btn = _find_call_btn(right_pane_els, direct_only=True)
            if btn is None:
                menu_btn = _find_call_btn(right_pane_els, direct_only=False)
                if menu_btn is not None:
                    _click_or_invoke(menu_btn, win_rect)
                    time.sleep(0.45)
                    pop_els = _collect_findall([popover_bucket], max_items=40) if popover_bucket else _walk_elements(win_el, max_nodes=140)
                    btn = _find_call_btn(pop_els, direct_only=True)
            if btn is not None and _click_or_invoke(btn, win_rect):
                confirmation_attempted = False
                for _ in range(7):
                    time.sleep(0.30)
                    _, refreshed_roots, refreshed_popover = _get_main_shell_children()
                    refreshed_div = next(
                        (idx for idx, item in enumerate(refreshed_roots) if "resize the chat list" in (item.CurrentName or "").lower()),
                        -1,
                    )
                    refreshed_pane = _collect_findall(
                        refreshed_roots[refreshed_div + 1 :] if refreshed_div >= 0 else refreshed_roots,
                        max_items=100,
                    )
                    dialog_controls = _collect_findall([refreshed_popover], max_items=40) if refreshed_popover else []
                    confirmation_clicked = False
                    if not confirmation_attempted:
                        for el in dialog_controls:
                            try:
                                if el.CurrentControlType == 50000 and (el.CurrentName or "").strip().lower() in (
                                    "call", "start call", "continue", "voice call", "video call",
                                ):
                                    rc = _get_rect(el)
                                    if win_rect[1] + 140 < rc[1] < win_rect[3] - 100:
                                        confirmation_attempted = True
                                        confirmation_clicked = _click_or_invoke(el, win_rect)
                                        break
                            except Exception:
                                continue
                    controls = refreshed_pane + dialog_controls
                    for el in controls:
                        try:
                            name = (el.CurrentName or "").strip().lower()
                            if any(marker in name for marker in (
                                "end call", "hang up", "connecting", "calling", "ringing",
                            )) or name in ("mute", "mute microphone", "mute call"):
                                return True, contact_title
                        except Exception:
                            continue
                    if confirmation_clicked:
                        continue
                return False, f"WhatsApp ne {call_mode} call start hone ki pushti nahi ki."
            return False, f"WhatsApp Desktop mein '{contact_title}' ke liye {call_mode} call button nahi mila."

        if text:
            if compose_el is not None:
                _paste_into_el(compose_el, text, win_rect)
            else:
                # Focus active chat composer fallback near bottom-right of active pane
                pyautogui.click((max(divider_x + 80, win_rect[0] + 640) + win_rect[2] - 80) // 2, win_rect[3] - 48)
                time.sleep(0.15)
                _paste_into_el(None, text, win_rect)
            time.sleep(0.20)
            sent = False
            for el in right_pane_els:
                try:
                    if el.CurrentControlType == 50000 and (el.CurrentName or "").strip().lower() == "send":
                        rc = _get_rect(el)
                        if rc[1] > win_rect[3] - 240:
                            sent = _click_or_invoke(el, win_rect)
                            break
                except Exception:
                    continue
            if not sent:
                pyautogui.press("enter")
            time.sleep(0.20)
            return True, contact_title

        return False, "No desktop action requested."
    except Exception as e:
        return False, str(e)


if __name__ == "__main__" and len(sys.argv) >= 4 and sys.argv[1] == "--desktop-action":
    req_file, res_file = sys.argv[2], sys.argv[3]
    try:
        with open(req_file, "r", encoding="utf-8") as fh:
            req_data = json.load(fh)
        ok_res, detail_res = _execute_windows_desktop_whatsapp(
            contact_title=req_data.get("contact_title", ""),
            text=req_data.get("text"),
            call_mode=req_data.get("call_mode"),
            phone=req_data.get("phone", ""),
        )
    except Exception as exc:
        ok_res, detail_res = False, str(exc)
    with open(res_file, "w", encoding="utf-8") as fh:
        json.dump({"ok": bool(ok_res), "detail": str(detail_res)}, fh)


