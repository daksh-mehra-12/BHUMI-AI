#!/usr/bin/env python3
"""
BHUMI AI — Windows Desktop Companion Shell & System Tray Host

Hosts the minimal BHUMI Anime Companion web renderer inside a frameless,
optional transparent-cutout, always-on-top, draggable, resizable, optional
click-through Windows window powered by signed Microsoft Edge/Chrome `--app` +
native pywin32 (`win32gui` / `win32con` / `Shell_NotifyIcon`), backed by the
single authoritative FastAPI brain.
"""

import argparse
import ctypes
from ctypes import wintypes
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from typing import Any, Dict, Optional

import win32api
import win32con
import win32gui
import win32process

try:
    import websockets.sync.client as ws_sync
except Exception:
    ws_sync = None


# Windows constants
LWA_COLORKEY = 0x00000001
LWA_ALPHA = 0x00000002
COLORKEY_BGR = 0x030201  # Matches CSS background #010203 in BGR byte order
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
HOTKEY_CLICK_THROUGH = 101

WM_TRAYICON = win32con.WM_USER + 20
CMD_SHOW = 1001
CMD_HIDE = 1002
CMD_TOPMOST = 1003
CMD_CLICK_THROUGH = 1004
CMD_COMPACT = 1005
CMD_CONSOLE = 1006
CMD_SLEEP_WAKE = 1007
CMD_EXIT_COMPANION = 1008
CMD_QUIT_ALL = 1009


def find_app_browser() -> Optional[str]:
    """Locate signed Chromium app host (Edge preferred on Windows 11)."""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return shutil.which("msedge") or shutil.which("chrome")


def get_work_area() -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    if ctypes.windll.user32.SystemParametersInfoW(win32con.SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return rect.left, rect.top, rect.right, rect.bottom
    u32 = ctypes.windll.user32
    return 0, 0, u32.GetSystemMetrics(0), u32.GetSystemMetrics(1)


def is_server_alive(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/avatar/state", timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def post_json(url: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return {}


class DesktopCompanionShell:
    def __init__(self, port: int = 8000, launch_server: bool = True):
        self.port = port
        self.launch_server = launch_server
        self.base_url = f"http://127.0.0.1:{port}"
        env_profile = os.getenv("BHUMI_COMPANION_PROFILE_DIR", "").strip()
        if env_profile:
            self.profile_dir = os.path.abspath(env_profile)
        elif os.name == "nt" and os.getenv("LOCALAPPDATA", "").strip():
            self.profile_dir = os.path.abspath(os.path.join(os.getenv("LOCALAPPDATA"), "BHUMI AI", "companion_profile"))
        else:
            self.profile_dir = os.path.abspath(os.path.join(os.getcwd(), "data", "companion_profile"))
        legacy_profile = os.path.abspath(os.path.join(os.getcwd(), "data", "companion_profile"))
        if self.profile_dir != legacy_profile and os.path.exists(legacy_profile) and not os.path.exists(self.profile_dir):
            try:
                shutil.copytree(legacy_profile, self.profile_dir)
            except Exception:
                pass
        os.makedirs(self.profile_dir, exist_ok=True)

        self.server_proc: Optional[subprocess.Popen] = None
        self.browser_proc: Optional[subprocess.Popen] = None
        self.hwnd: int = 0
        self.tray_hwnd: int = 0
        self.stop_event = threading.Event()
        self._lock = threading.RLock()
        self._drag_active = False
        self._ws_conn = None
        self._tray_added = False

        self.window_cfg: Dict[str, Any] = {
            "always_on_top": True,
            "transparent_bg": True,
            "transparency": 0.96,
            "click_through": False,
            "compact_mode": False,
            "size": 1.0,
            "x": -1,
            "y": -1,
            "width": 380,
            "height": 540,
        }

    def ensure_backend_running(self) -> bool:
        if is_server_alive(self.port):
            return True
        if not self.launch_server:
            for _ in range(25):
                if is_server_alive(self.port):
                    return True
                time.sleep(0.25)
            return False

        run_py = os.path.abspath(os.path.join(os.getcwd(), "run.py"))
        self.server_proc = subprocess.Popen(
            [sys.executable, run_py, "--port", str(self.port), "--no-browser"],
            cwd=os.getcwd(),
        )
        for _ in range(48):
            if is_server_alive(self.port):
                return True
            if self.server_proc.poll() is not None:
                return False
            time.sleep(0.25)
        return is_server_alive(self.port)

    def _compute_target_bounds(self, cfg: Dict[str, Any]) -> tuple[int, int, int, int]:
        wl, wt, wr, wb = get_work_area()
        scale = max(0.65, min(1.5, float(cfg.get("size", 1.0) or 1.0)))
        if cfg.get("compact_mode"):
            base_w, base_h = 250, 320
        else:
            base_w = int(cfg.get("width", 380) or 380)
            base_h = int(cfg.get("height", 540) or 540)
        eff_w = max(220, min(900, int(round(base_w * scale))))
        eff_h = max(270, min(1000, int(round(base_h * scale))))

        x = int(cfg.get("x", -1))
        y = int(cfg.get("y", -1))
        if x < wl or x > wr - 80:
            x = wr - eff_w - 18
        if y < wt or y > wb - 80:
            y = wb - eff_h - 14
        return x, y, eff_w, eff_h

    def _ensure_companion_profile_permissions(self) -> None:
        """Pre-allow microphone, popups, and notifications for BHUMI's local companion profile only."""
        try:
            default_dir = os.path.join(self.profile_dir, "Default")
            os.makedirs(default_dir, exist_ok=True)
            pref_path = os.path.join(default_dir, "Preferences")
            prefs: Dict[str, Any] = {}
            if os.path.exists(pref_path):
                try:
                    with open(pref_path, "r", encoding="utf-8") as fh:
                        prefs = json.load(fh)
                except Exception:
                    prefs = {}
            profile = prefs.setdefault("profile", {})
            cset = profile.setdefault("content_settings", {})
            exc = cset.setdefault("exceptions", {})
            origins = [
                f"http://127.0.0.1:{self.port},*",
                f"http://localhost:{self.port},*",
            ]
            for perm_key in ("media_stream_mic", "popups", "notifications", "automatic_downloads"):
                bucket = exc.setdefault(perm_key, {})
                for orig in origins:
                    bucket[orig] = {"setting": 1}
            with open(pref_path, "w", encoding="utf-8") as fh:
                json.dump(prefs, fh, indent=2)
        except Exception:
            pass

    def launch_browser_window(self) -> bool:
        browser = find_app_browser()
        if not browser:
            raise RuntimeError("Neither Microsoft Edge nor Google Chrome was found on this Windows PC.")
        self._ensure_companion_profile_permissions()

        # Fetch saved window settings first so first frame opens at persisted spot
        try:
            with urllib.request.urlopen(f"{self.base_url}/api/companion/status", timeout=2.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if isinstance(data.get("window"), dict):
                    self.window_cfg.update(data["window"])
        except Exception:
            pass

        x, y, w, h = self._compute_target_bounds(self.window_cfg)
        args = [
            browser,
            f"--app={self.base_url}/companion",
            f"--user-data-dir={self.profile_dir}",
            f"--window-size={w},{h}",
            f"--window-position={x},{y}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-sync",
            "--disable-component-update",
            "--disable-features=msEdgeSidebarV2,Translate",
        ]
        # Disabling GPU child swapchains lets GDI LWA_COLORKEY punch clean cutout holes on Windows 11
        if self.window_cfg.get("transparent_bg", True):
            args.append("--disable-gpu-compositing")

        self.browser_proc = subprocess.Popen(args, cwd=os.getcwd())

        for _ in range(55):
            if self._find_hwnd():
                break
            time.sleep(0.15)

        if self.hwnd:
            time.sleep(0.35)
            self.apply_window_styles(reposition=True)
            return True
        return False

    def _find_hwnd(self) -> int:
        if self.hwnd and win32gui.IsWindow(self.hwnd):
            return self.hwnd

        candidates = []
        target_pid = self.browser_proc.pid if self.browser_proc else -1

        def _enum_cb(h, _):
            try:
                if not win32gui.IsWindowVisible(h):
                    return True
                cls = win32gui.GetClassName(h)
                if "Chrome_WidgetWin" not in cls:
                    return True
                title = win32gui.GetWindowText(h) or ""
                _, pid = win32process.GetWindowThreadProcessId(h)
                if "BHUMI Desktop Companion" in title or (pid == target_pid and title):
                    candidates.append(h)
            except Exception:
                pass
            return True

        win32gui.EnumWindows(_enum_cb, None)
        if candidates:
            self.hwnd = candidates[0]
        return self.hwnd

    def apply_window_styles(self, reposition: bool = False):
        hwnd = self._find_hwnd()
        if not hwnd:
            return
        with self._lock:
            cfg = dict(self.window_cfg)
            st = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
            st &= ~(
                win32con.WS_CAPTION
                | win32con.WS_THICKFRAME
                | win32con.WS_MINIMIZEBOX
                | win32con.WS_MAXIMIZEBOX
                | win32con.WS_SYSMENU
            )
            st |= win32con.WS_POPUP
            win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, st)

            ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            ex |= win32con.WS_EX_LAYERED
            if cfg.get("always_on_top", True):
                ex |= win32con.WS_EX_TOPMOST
            else:
                ex &= ~win32con.WS_EX_TOPMOST

            if cfg.get("click_through", False):
                ex |= win32con.WS_EX_TRANSPARENT
            else:
                ex &= ~win32con.WS_EX_TRANSPARENT
            win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, ex)

            alpha = int(max(0.35, min(1.0, float(cfg.get("transparency", 0.96) or 0.96))) * 255)
            cutout = bool(cfg.get("transparent_bg", True))
            if cutout:
                ctypes.windll.user32.SetLayeredWindowAttributes(hwnd, COLORKEY_BGR, alpha, LWA_COLORKEY | LWA_ALPHA)
                ctypes.windll.user32.SetWindowRgn(hwnd, 0, True)
            else:
                ctypes.windll.user32.SetLayeredWindowAttributes(hwnd, 0, alpha, LWA_ALPHA)

            x, y, w, h = self._compute_target_bounds(cfg)
            z_insert = win32con.HWND_TOPMOST if cfg.get("always_on_top", True) else win32con.HWND_NOTOPMOST
            flags = win32con.SWP_FRAMECHANGED | win32con.SWP_NOACTIVATE
            if not reposition:
                flags |= win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
            win32gui.SetWindowPos(hwnd, z_insert, x, y, w, h, flags)

            if not cutout:
                rect = win32gui.GetWindowRect(hwnd)
                rw = max(100, rect[2] - rect[0])
                rh = max(100, rect[3] - rect[1])
                rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, rw + 1, rh + 1, 24, 24)
                ctypes.windll.user32.SetWindowRgn(hwnd, rgn, True)

    def show_window(self):
        hwnd = self._find_hwnd()
        if not hwnd:
            return
        win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        self.apply_window_styles(reposition=False)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def hide_window(self):
        hwnd = self._find_hwnd()
        if hwnd:
            win32gui.ShowWindow(hwnd, win32con.SW_HIDE)

    def minimize_window(self):
        hwnd = self._find_hwnd()
        if hwnd:
            win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)

    def _start_cursor_drag(self, resize: bool = False):
        hwnd = self._find_hwnd()
        if not hwnd or self._drag_active:
            return

        def _worker():
            self._drag_active = True
            try:
                start_cx, start_cy = win32api.GetCursorPos()
                l, t, r, b = win32gui.GetWindowRect(hwnd)
                start_w = max(220, r - l)
                start_h = max(270, b - t)
                deadline = time.monotonic() + 25.0
                while time.monotonic() < deadline and (win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000):
                    cx, cy = win32api.GetCursorPos()
                    dx = cx - start_cx
                    dy = cy - start_cy
                    if resize:
                        nw = max(230, min(880, start_w + dx))
                        nh = max(280, min(980, start_h + dy))
                        win32gui.SetWindowPos(hwnd, 0, l, t, nw, nh, win32con.SWP_NOMOVE | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
                    else:
                        win32gui.SetWindowPos(hwnd, 0, l + dx, t + dy, 0, 0, win32con.SWP_NOSIZE | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
                    time.sleep(0.008)

                nl, nt, nr, nb = win32gui.GetWindowRect(hwnd)
                nw, nh = max(220, nr - nl), max(270, nb - nt)
                self.window_cfg["x"] = nl
                self.window_cfg["y"] = nt
                scale = max(0.65, min(1.5, float(self.window_cfg.get("size", 1.0) or 1.0)))
                self.window_cfg["width"] = int(round(nw / scale))
                self.window_cfg["height"] = int(round(nh / scale))
                if not self.window_cfg.get("transparent_bg", True):
                    self.apply_window_styles(reposition=False)
                post_json(
                    f"{self.base_url}/api/companion/window",
                    {"action": "bounds", "x": nl, "y": nt, "width": self.window_cfg["width"], "height": self.window_cfg["height"]},
                )
            finally:
                self._drag_active = False

        threading.Thread(target=_worker, daemon=True).start()

    def handle_command(self, msg: Dict[str, Any]):
        if not isinstance(msg, dict):
            return
        if msg.get("type") == "companion_init":
            if isinstance(msg.get("window"), dict):
                self.window_cfg.update(msg["window"])
                self.apply_window_styles(reposition=True)
            return

        if msg.get("type") != "companion_command":
            return
        if isinstance(msg.get("window"), dict):
            self.window_cfg.update(msg["window"])

        act = str(msg.get("action", "")).lower()
        if act == "show":
            self.show_window()
        elif act == "hide":
            self.hide_window()
        elif act == "minimize":
            self.minimize_window()
        elif act == "exit":
            self.shutdown(quit_server=False)
        elif act == "start_drag":
            self._start_cursor_drag(resize=False)
        elif act == "start_resize":
            self._start_cursor_drag(resize=True)
        elif act in ("compact", "full", "size", "reset_position"):
            self.apply_window_styles(reposition=True)
        else:
            self.apply_window_styles(reposition=False)

    def _ws_listener_loop(self):
        if not ws_sync:
            return
        ws_url = f"ws://127.0.0.1:{self.port}/ws/companion"
        while not self.stop_event.is_set():
            try:
                with ws_sync.connect(ws_url, open_timeout=4) as conn:
                    self._ws_conn = conn
                    while not self.stop_event.is_set():
                        raw = conn.recv(timeout=1.0)
                        if raw:
                            self.handle_command(json.loads(raw))
            except TimeoutError:
                continue
            except Exception:
                self._ws_conn = None
                self.stop_event.wait(2.0)

    def _tray_wndproc(self, hwnd, msg, wparam, lparam):
        if msg == win32con.WM_TIMER:
            if self.browser_proc and self.browser_proc.poll() is not None and not self.stop_event.is_set():
                # User closed companion window cleanly (Alt+F4)
                self.shutdown(quit_server=False)
            return 0

        if msg == win32con.WM_HOTKEY and wparam == HOTKEY_CLICK_THROUGH:
            next_ct = not bool(self.window_cfg.get("click_through", False))
            self.window_cfg["click_through"] = next_ct
            self.apply_window_styles(reposition=False)
            post_json(f"{self.base_url}/api/companion/window", {"action": "click_through", "value": next_ct})
            return 0

        if msg == WM_TRAYICON:
            if lparam in (win32con.WM_LBUTTONUP, win32con.WM_LBUTTONDBLCLK):
                self.show_window()
            elif lparam == win32con.WM_RBUTTONUP:
                self._show_tray_menu(hwnd)
            return 0

        if msg == win32con.WM_COMMAND:
            cmd = win32api.LOWORD(wparam)
            if cmd == CMD_SHOW:
                self.show_window()
            elif cmd == CMD_HIDE:
                self.hide_window()
            elif cmd == CMD_TOPMOST:
                nxt = not bool(self.window_cfg.get("always_on_top", True))
                self.window_cfg["always_on_top"] = nxt
                self.apply_window_styles(reposition=False)
                post_json(f"{self.base_url}/api/companion/window", {"action": "always_on_top", "value": nxt})
            elif cmd == CMD_CLICK_THROUGH:
                nxt = not bool(self.window_cfg.get("click_through", False))
                self.window_cfg["click_through"] = nxt
                self.apply_window_styles(reposition=False)
                post_json(f"{self.base_url}/api/companion/window", {"action": "click_through", "value": nxt})
            elif cmd == CMD_COMPACT:
                nxt = not bool(self.window_cfg.get("compact_mode", False))
                self.window_cfg["compact_mode"] = nxt
                self.apply_window_styles(reposition=True)
                post_json(f"{self.base_url}/api/companion/window", {"action": "compact" if nxt else "full"})
            elif cmd == CMD_CONSOLE:
                import webbrowser
                webbrowser.open(f"{self.base_url}/")
            elif cmd == CMD_SLEEP_WAKE:
                post_json(f"{self.base_url}/api/lifecycle/sleep")
            elif cmd == CMD_EXIT_COMPANION:
                self.shutdown(quit_server=False)
            elif cmd == CMD_QUIT_ALL:
                self.shutdown(quit_server=True)
            return 0

        if msg == win32con.WM_DESTROY:
            self._remove_tray()
            win32gui.PostQuitMessage(0)
            return 0

        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    def _show_tray_menu(self, hwnd):
        menu = win32gui.CreatePopupMenu()
        win32gui.AppendMenu(menu, win32con.MF_STRING, CMD_SHOW, "Show / Focus BHUMI")
        win32gui.AppendMenu(menu, win32con.MF_STRING, CMD_HIDE, "Hide BHUMI (Keep Running)")
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        top_flg = win32con.MF_CHECKED if self.window_cfg.get("always_on_top", True) else win32con.MF_UNCHECKED
        ct_flg = win32con.MF_CHECKED if self.window_cfg.get("click_through", False) else win32con.MF_UNCHECKED
        cmp_flg = win32con.MF_CHECKED if self.window_cfg.get("compact_mode", False) else win32con.MF_UNCHECKED
        win32gui.AppendMenu(menu, win32con.MF_STRING | top_flg, CMD_TOPMOST, "Always on Top")
        win32gui.AppendMenu(menu, win32con.MF_STRING | ct_flg, CMD_CLICK_THROUGH, "Click-Through (Ctrl+Alt+B)")
        win32gui.AppendMenu(menu, win32con.MF_STRING | cmp_flg, CMD_COMPACT, "Compact Mode")
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(menu, win32con.MF_STRING, CMD_CONSOLE, "Open Full Web Console")
        win32gui.AppendMenu(menu, win32con.MF_STRING, CMD_SLEEP_WAKE, "Put BHUMI to Sleep")
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(menu, win32con.MF_STRING, CMD_EXIT_COMPANION, "Exit Companion Window")
        win32gui.AppendMenu(menu, win32con.MF_STRING, CMD_QUIT_ALL, "Quit BHUMI Completely")
        pos = win32gui.GetCursorPos()
        win32gui.SetForegroundWindow(hwnd)
        win32gui.TrackPopupMenu(menu, win32con.TPM_LEFTALIGN, pos[0], pos[1], 0, hwnd, None)
        win32gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)

    def _add_tray(self, hwnd):
        try:
            ico_path = os.path.abspath(os.path.join(os.getcwd(), "assets", "bhumi_tray.ico"))
            if os.path.exists(ico_path):
                hicon = win32gui.LoadImage(0, ico_path, win32con.IMAGE_ICON, 0, 0, win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE)
            else:
                hicon = win32gui.LoadIcon(0, win32con.IDI_APPLICATION)
            nid = (
                hwnd,
                0,
                win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP,
                WM_TRAYICON,
                hicon,
                "BHUMI AI Desktop Companion (Ctrl+Alt+B Click-Through)",
            )
            win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, nid)
            self._tray_added = True
        except Exception as e:
            self._tray_added = False
            print(f"[COMPANION] Tray icon skipped on this desktop session: {e}")

    def _remove_tray(self):
        if self._tray_added and self.tray_hwnd:
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (self.tray_hwnd, 0))
            except Exception:
                pass
            self._tray_added = False

    def shutdown(self, quit_server: bool = False):
        if self.stop_event.is_set():
            return
        self.stop_event.set()
        if self.hwnd and win32gui.IsWindow(self.hwnd):
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self.browser_proc and self.browser_proc.poll() is None:
            try:
                self.browser_proc.terminate()
            except Exception:
                pass
        if quit_server and self.server_proc and self.server_proc.poll() is None:
            try:
                self.server_proc.terminate()
            except Exception:
                pass
        if self.tray_hwnd:
            try:
                ctypes.windll.user32.UnregisterHotKey(self.tray_hwnd, HOTKEY_CLICK_THROUGH)
                win32gui.PostMessage(self.tray_hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass

    def run(self):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

        if not self.ensure_backend_running():
            print("[COMPANION] ERROR: Could not connect to or start BHUMI FastAPI backend.")
            return 1

        if not self.launch_browser_window():
            print("[COMPANION] WARNING: Companion HWND handle delayed; continuing with tray host.")

        threading.Thread(target=self._ws_listener_loop, daemon=True).start()

        wc = win32gui.WNDCLASS()
        wc.lpfnWndProc = self._tray_wndproc
        wc.lpszClassName = f"BhumiTrayHost_{os.getpid()}"
        wc.hInstance = win32api.GetModuleHandle(None)
        class_atom = win32gui.RegisterClass(wc)
        self.tray_hwnd = win32gui.CreateWindow(
            class_atom, wc.lpszClassName, 0, 0, 0, 0, 0, 0, 0, wc.hInstance, None
        )
        self._add_tray(self.tray_hwnd)
        try:
            ctypes.windll.user32.RegisterHotKey(self.tray_hwnd, HOTKEY_CLICK_THROUGH, MOD_CONTROL | MOD_ALT, ord("B"))
        except Exception:
            pass
        ctypes.windll.user32.SetTimer(self.tray_hwnd, 1, 1000, None)

        win32gui.PumpMessages()
        return 0


def main():
    parser = argparse.ArgumentParser(description="BHUMI AI Windows Desktop Companion")
    parser.add_argument("--port", type=int, default=8000, help="BHUMI FastAPI backend port")
    parser.add_argument("--no-server", action="store_true", help="Attach to existing backend without spawning run.py")
    args = parser.parse_args()

    shell = DesktopCompanionShell(port=args.port, launch_server=not args.no_server)
    sys.exit(shell.run())


if __name__ == "__main__":
    main()
