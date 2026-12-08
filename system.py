import ctypes
import os
import platform
import re
import subprocess
import time
import psutil
from logger import log_command, log_error
from voice import speak

try:
    import screen_brightness_control as sbc
except Exception:
    sbc = None

APP_MAP = {
    "notepad": "notepad",
    "नोटपैड": "notepad",
    "notepad++": "notepad++",
    "chrome": "chrome",
    "google chrome": "chrome",
    "क्रोम": "chrome",
    "brave": "brave",
    "browser": "msedge",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "edge browser": "msedge",
    "calculator": "calc",
    "calc": "calc",
    "कैलकुलेटर": "calc",
    "vs code": "code",
    "vscode": "code",
    "visual studio code": "code",
    "code": "code",
    "paint": "mspaint",
    "ms paint": "mspaint",
    "पेंट": "mspaint",
    "word": "winword",
    "ms word": "winword",
    "winword": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "cmd": "cmd",
    "command prompt": "cmd",
    "powershell": "powershell",
    "terminal": "wt",
    "windows terminal": "wt",
    "explorer": "explorer",
    "file explorer": "explorer",
    "files": "explorer",
    "this pc": "explorer",
    "task manager": "taskmgr",
    "settings": "ms-settings:",
    "control panel": "control",
    "camera": "microsoft.windows.camera:",
    "store": "ms-windows-store:",
    "microsoft store": "ms-windows-store:",
    "clock": "ms-clock:",
    "snipping tool": "ms-screenclip:",
    "spotify": "spotify:",
    "whatsapp": "whatsapp:",
    "discord": "discord",
    "vlc": "vlc",
    "mail": "outlookmail:",
}

PROCESS_MAP = {
    "notepad": ["notepad.exe", "Notepad.exe"],
    "chrome": ["chrome.exe"],
    "google chrome": ["chrome.exe"],
    "brave": ["brave.exe"],
    "browser": ["brave.exe", "chrome.exe", "msedge.exe"],
    "edge": ["msedge.exe"],
    "calculator": ["calc.exe", "CalculatorApp.exe", "Calculator.exe"],
    "calc": ["calc.exe", "CalculatorApp.exe"],
    "vs code": ["Code.exe"],
    "vscode": ["Code.exe"],
    "code": ["Code.exe"],
    "paint": ["mspaint.exe"],
    "word": ["WINWORD.EXE"],
    "excel": ["EXCEL.EXE"],
    "cmd": ["cmd.exe"],
    "command prompt": ["cmd.exe"],
    "terminal": ["WindowsTerminal.exe", "wt.exe"],
    "explorer": ["explorer.exe"],
    "spotify": ["Spotify.exe"],
    "discord": ["Discord.exe"],
    "vlc": ["vlc.exe"],
}

VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF


def get_desktop_name() -> str:
    """Return the active Windows thread desktop name (e.g. 'Default' or 'exebox-...')."""
    if os.name != "nt":
        return "Default"
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hd = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
        buf = ctypes.create_unicode_buffer(256)
        needed = ctypes.c_ulong()
        if user32.GetUserObjectInformationW(hd, 2, buf, 512, ctypes.byref(needed)):
            return buf.value or ""
    except Exception:
        pass
    return ""


def is_interactive_desktop() -> bool:
    """True when BHUMI can launch GUI apps on the user's visible Windows desktop ('WinSta0\\Default')."""
    if os.getenv("PYTEST_CURRENT_TEST"):
        return False
    if os.name != "nt":
        return True
    name = get_desktop_name()
    if not name or name.lower() == "default":
        return True
    # When started from an alternate Windows desktop (e.g. launcher wrapper), verify access to WinSta0\Default
    try:
        hdesk = ctypes.windll.user32.OpenDesktopW("Default", 0, False, 0x0001 | 0x0002 | 0x0080)
        if hdesk:
            ctypes.windll.user32.CloseDesktop(hdesk)
            return True
    except Exception:
        pass
    return False


def get_default_desktop_startupinfo():
    """Return Windows STARTUPINFO targeting interactive 'WinSta0\\Default' when launching GUI apps/tabs."""
    if os.name != "nt":
        return None
    try:
        si = subprocess.STARTUPINFO()
        si.lpDesktop = r"WinSta0\Default"
        return si
    except Exception:
        return None


_START_APP_CACHE = None


def _lookup_uwp_app_id(keyword: str) -> str:
    """Resolve Windows Start Menu UWP/Store AppID (e.g. WhatsApp Desktop) safely once per process."""
    global _START_APP_CACHE
    if os.name != "nt":
        return ""
    if _START_APP_CACHE is None:
        cache = {}
        try:
            res = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                    "Get-StartApps | ForEach-Object { \"$($_.Name)|$($_.AppID)\" }",
                ],
                capture_output=True,
                text=True,
                timeout=6,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
            if res.returncode == 0 and res.stdout:
                for line in res.stdout.splitlines():
                    if "|" in line:
                        nm, aid = line.split("|", 1)
                        nm_l = nm.strip().lower()
                        aid_s = aid.strip()
                        if nm_l and aid_s:
                            cache[nm_l] = aid_s
        except Exception:
            pass
        _START_APP_CACHE = cache

    kw = (keyword or "").strip().lower()
    if not kw or not _START_APP_CACHE:
        return ""
    if kw in _START_APP_CACHE:
        return _START_APP_CACHE[kw]
    for nm, aid in _START_APP_CACHE.items():
        if kw in nm:
            return aid
    return ""


def spawn_on_default_desktop(command_line: str, hide_console: bool = True):
    """
    Spawn a Windows process explicitly bound to 'WinSta0\\Default'.
    Note: CPython's subprocess.Popen ignores STARTUPINFO.lpDesktop, so we use win32process.CreateProcess
    (with ctypes CreateProcessW fallback) so launches from alternate desktops reach the user's real desktop.
    Returns (success: bool, pid: int, method: str).
    """
    if os.name != "nt":
        return False, 0, "non_windows"

    try:
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    except Exception:
        pass

    CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    flags = CREATE_NEW_PROCESS_GROUP | (CREATE_NO_WINDOW if hide_console else 0)

    # 1. Preferred: pywin32 CreateProcess honors lpDesktop='WinSta0\\Default' reliably
    try:
        import win32process
        si = win32process.STARTUPINFO()
        si.lpDesktop = r"WinSta0\Default"
        if not hide_console:
            si.dwFlags = getattr(win32process, "STARTF_USESHOWWINDOW", 1)
            si.wShowWindow = 1  # SW_SHOWNORMAL
        else:
            si.dwFlags = getattr(win32process, "STARTF_USESHOWWINDOW", 1)
            si.wShowWindow = 0  # SW_HIDE
        _, _, pid, _ = win32process.CreateProcess(
            None,
            command_line,
            None,
            None,
            False,
            flags,
            None,
            None,
            si,
        )
        return True, int(pid), "win32process"
    except Exception as e:
        log_error(f"[SPAWN] win32process failed, trying ctypes CreateProcessW: {e}")

    # 2. Pure ctypes CreateProcessW fallback
    try:
        from ctypes import wintypes

        class _STARTUPINFOW(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("lpReserved", wintypes.LPWSTR),
                ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR),
                ("dwX", wintypes.DWORD),
                ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD),
                ("dwYSize", wintypes.DWORD),
                ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD),
                ("dwFillAttribute", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("wShowWindow", wintypes.WORD),
                ("cbReserved2", wintypes.WORD),
                ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
                ("hStdInput", wintypes.HANDLE),
                ("hStdOutput", wintypes.HANDLE),
                ("hStdError", wintypes.HANDLE),
            ]

        class _PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("hProcess", wintypes.HANDLE),
                ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD),
                ("dwThreadId", wintypes.DWORD),
            ]

        si = _STARTUPINFOW()
        si.cb = ctypes.sizeof(_STARTUPINFOW)
        si.lpDesktop = r"WinSta0\Default"
        si.dwFlags = 1
        si.wShowWindow = 0 if hide_console else 1
        pi = _PROCESS_INFORMATION()
        ok = ctypes.windll.kernel32.CreateProcessW(
            None,
            ctypes.create_unicode_buffer(command_line),
            None,
            None,
            False,
            flags,
            None,
            None,
            ctypes.byref(si),
            ctypes.byref(pi),
        )
        if ok:
            pid = int(pi.dwProcessId)
            ctypes.windll.kernel32.CloseHandle(pi.hThread)
            ctypes.windll.kernel32.CloseHandle(pi.hProcess)
            return True, pid, "ctypes_createprocessw"
    except Exception as e:
        log_error(f"[SPAWN] ctypes CreateProcessW failed: {e}")

    return False, 0, "failed"


def _resolve_win_executable(target: str) -> str:
    """Resolve Windows application path via PATH, App Paths registry, UWP StartApps, or common install dirs."""
    if os.name != "nt":
        return target
    if target.endswith(":"):
        proto_base = target.rstrip(":").lower()
        if proto_base == "whatsapp":
            app_id = _lookup_uwp_app_id("whatsapp")
            if app_id:
                return f"shell:AppsFolder\\{app_id}"
        elif proto_base == "spotify":
            local_sp = os.path.join(os.getenv("APPDATA", ""), r"Spotify\Spotify.exe")
            if os.path.exists(local_sp):
                return local_sp
            app_id = _lookup_uwp_app_id("spotify")
            if app_id:
                return f"shell:AppsFolder\\{app_id}"
        return target
    import shutil
    found = shutil.which(target) or shutil.which(target + ".exe")
    if found:
        return found
    try:
        import winreg
        exe_name = target if target.lower().endswith(".exe") else f"{target}.exe"
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for sub in (rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}",):
                try:
                    with winreg.OpenKey(root, sub) as k:
                        val, _ = winreg.QueryValueEx(k, "")
                        if val:
                            cleaned = str(val).strip().strip('"')
                            if os.path.exists(cleaned):
                                return cleaned
                except OSError:
                    pass
    except Exception:
        pass
    local = os.getenv("LOCALAPPDATA", "")
    prog = os.getenv("ProgramFiles", r"C:\Program Files")
    prog86 = os.getenv("ProgramFiles(x86)", r"C:\Program Files (x86)")
    extra_candidates = {
        "chrome": [
            os.path.join(prog, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(prog86, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(local, r"Google\Chrome\Application\chrome.exe"),
        ],
        "msedge": [
            os.path.join(prog86, r"Microsoft\Edge\Application\msedge.exe"),
            os.path.join(prog, r"Microsoft\Edge\Application\msedge.exe"),
        ],
        "brave": [
            os.path.join(prog, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
            os.path.join(local, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
        ],
        "code": [
            os.path.join(local, r"Programs\Microsoft VS Code\Code.exe"),
            os.path.join(prog, r"Microsoft VS Code\Code.exe"),
        ],
        "vlc": [os.path.join(prog, r"VideoLAN\VLC\vlc.exe"), os.path.join(prog86, r"VideoLAN\VLC\vlc.exe")],
        "notepad++": [os.path.join(prog, r"Notepad++\notepad++.exe"), os.path.join(prog86, r"Notepad++\notepad++.exe")],
    }
    for cand in extra_candidates.get(target.lower(), []):
        if os.path.exists(cand):
            return cand
    app_id = _lookup_uwp_app_id(target)
    if app_id:
        return f"shell:AppsFolder\\{app_id}"
    return target


def _sanitize_ps_literal(value: str) -> str:
    return value.replace("'", "''")


def _launch_app(target: str):
    """
    Launch desktop GUI application or folder in user's active foreground desktop session ('WinSta0\\Default').
    Returns (success: bool, status: str).
    """
    import db_store
    print(f"[LAUNCH_APP] Target requested: '{target}'")
    if not bool(db_store.get_setting("allow_desktop_automation", True)):
        return False, "permission_disabled"

    if not is_interactive_desktop():
        desktop = get_desktop_name()
        print(f"[LAUNCH_APP] Skipped OS launch — running in isolated desktop '{desktop}'")
        return False, "isolated_desktop"

    resolved = _resolve_win_executable(target)

    if os.name == "nt":
        # 1. Folders -> Explorer on WinSta0\Default
        if os.path.isdir(resolved):
            ok, pid, m = spawn_on_default_desktop(f'explorer.exe "{resolved}"', hide_console=False)
            if ok:
                print(f"[LAUNCH_APP] Folder WinSta0\\Default ({m}) PID {pid} for {resolved}")
                return True, "launched"

        # 2. UWP AppsFolder or URI protocol (e.g. shell:AppsFolder\..., whatsapp:, ms-settings:)
        if resolved.startswith("shell:") or resolved.endswith(":"):
            safe_target = _sanitize_ps_literal(resolved)
            ok, pid, m = spawn_on_default_desktop(
                f'powershell.exe -NoProfile -WindowStyle Hidden -Command "Start-Process \'{safe_target}\'"',
                hide_console=True,
            )
            if ok:
                print(f"[LAUNCH_APP] UWP/URI WinSta0\\Default ({m}) PID {pid} for {resolved}")
                return True, "launched"

        # 3. Script launchers (.cmd / .bat like code.CMD)
        if resolved.lower().endswith((".cmd", ".bat")) and os.path.exists(resolved):
            ok, pid, m = spawn_on_default_desktop(f'cmd.exe /c "{resolved}"', hide_console=True)
            if ok:
                print(f"[LAUNCH_APP] Script WinSta0\\Default ({m}) PID {pid} for {resolved}")
                return True, "launched"

        # 4. Direct .exe launch on WinSta0\Default
        if os.path.sep in resolved or resolved.lower().endswith(".exe"):
            ok, pid, m = spawn_on_default_desktop(f'"{resolved}"', hide_console=False)
            if ok:
                print(f"[LAUNCH_APP] Exe WinSta0\\Default ({m}) PID {pid} for {resolved}")
                return True, "launched"

        # 5. PowerShell Start-Process fallback via WinSta0\Default
        safe_target = _sanitize_ps_literal(resolved)
        ok, pid, m = spawn_on_default_desktop(
            f'powershell.exe -NoProfile -WindowStyle Hidden -Command "Start-Process \'{safe_target}\'"',
            hide_console=True,
        )
        if ok:
            print(f"[LAUNCH_APP] PowerShell WinSta0\\Default ({m}) PID {pid} for {resolved}")
            return True, "launched"
        return False, "error"

    # Non-Windows POSIX fallback
    try:
        subprocess.Popen([resolved])
        return True, "launched"
    except Exception as e:
        print(f"[LAUNCH_APP] Launch exception: {e}")
        return False, "error"


def open_app(query, speak_out=True):
    clean = query.lower().strip()
    for prefix in ["open app", "open", "launch", "start", "run", "kholo", "chalao"]:
        if clean.startswith(prefix + " "):
            clean = clean[len(prefix):].strip()
            break
        elif clean.startswith(prefix):
            clean = clean[len(prefix):].strip()
            break

    for suffix in [" kholo", " chalao", " open karo", " start karo", " open"]:
        if clean.endswith(suffix):
            clean = clean[:-len(suffix)].strip()
            break

    app_name = re.sub(r"^(the|my)\s+", "", clean).strip()
    app_name = re.sub(r"\s+(desktop\s+mode|desktop|app|application|program|software|browser)$", "", app_name).strip()

    if not app_name:
        msg = "Which application would you like me to open?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    # Security: restrict app launching strictly to APP_MAP allowlist
    if app_name not in APP_MAP:
        return {
            "success": False,
            "unrecognized_app": True,
            "message": f"'{app_name}' allowed applications list mein nahi hai.",
            "target": app_name,
        }

    target = APP_MAP[app_name]
    # Graceful web fallback if Spotify desktop is not installed locally
    if app_name == "spotify" and _resolve_win_executable(target) == "spotify:" and is_interactive_desktop():
        import browser as browser_mod
        return browser_mod.open_website("spotify", speak_out=speak_out)

    try:
        success, status = _launch_app(target)
        if success:
            msg = f"Opening {app_name}."
            if speak_out:
                speak(msg)
            log_command(query, msg)
            return {"success": True, "message": msg, "target": target}
        elif status == "permission_disabled":
            msg = "Desktop Automation permission Settings mein disabled hai. Enable all permissions bolkar enable karein."
            return {"success": False, "permission_denied": True, "message": msg, "target": target}
        elif status == "isolated_desktop":
            ui_widget = None
            uri_map = {
                "code": "vscode://",
                "ms-settings:": "ms-settings:",
                "microsoft.windows.camera:": "microsoft.windows.camera:",
                "ms-windows-store:": "ms-windows-store:",
                "ms-clock:": "ms-clock:",
            }
            if target in ("calc", "calculator"):
                ui_widget = "calculator"
                msg = "Calculator open kar diya hai! Aap yahan directly calculate kar sakte hain."
                tts = "Calculator open कर दिया है! आप यहाँ directly calculate कर सकते हैं।"
                return {
                    "success": True,
                    "desktop_isolated": True,
                    "ui_widget": ui_widget,
                    "message": msg,
                    "tts_text": tts,
                    "target": target,
                }
            elif target == "notepad":
                ui_widget = "notepad"
                msg = "Notepad open kar diya hai! Aap yahan apne notes likh kar save kar sakte hain."
                tts = "Notepad open कर दिया है! आप यहाँ अपने notes लिख कर save कर सकते हैं।"
                return {
                    "success": True,
                    "desktop_isolated": True,
                    "ui_widget": ui_widget,
                    "message": msg,
                    "tts_text": tts,
                    "target": target,
                }
            elif target in uri_map:
                msg = f"{app_name} open kar rahi hoon!"
                tts = f"{app_name} open कर रही हूँ!"
                return {
                    "success": True,
                    "desktop_isolated": True,
                    "url": uri_map[target],
                    "server_opened": False,
                    "message": msg,
                    "tts_text": tts,
                    "target": target,
                }
            else:
                msg = f"'{app_name}' web session mein directly launch nahi ho sakta, par main browser mein aapki baaki help kar sakti hoon!"
                tts = f"{app_name} अभी web session में directly launch नहीं हो सकता, पर मैं आपकी बाकी मदद कर सकती हूँ!"
                return {
                    "success": False,
                    "desktop_isolated": True,
                    "message": msg,
                    "tts_text": tts,
                    "target": target,
                }
        else:
            err_msg = f"Failed to open {app_name}."
            if speak_out:
                speak(err_msg)
            return {"success": False, "message": err_msg, "target": target}
    except Exception as e:
        log_error(f"Could not open {app_name}", e)
        err_msg = f"Failed to open {app_name}."
        if speak_out:
            speak(err_msg)
        return {"success": False, "message": err_msg, "error": str(e)}


_CRITICAL_PROCESSES = {
    "explorer.exe",
    "winlogon.exe",
    "csrss.exe",
    "lsass.exe",
    "svchost.exe",
    "services.exe",
    "dwm.exe",
    "smss.exe",
    "system",
}


def close_app(query, confirmed=False, speak_out=True):
    clean = query.lower()
    for prefix in ["close app", "close", "exit", "quit", "kill", "terminate"]:
        if clean.startswith(prefix + " "):
            clean = clean[len(prefix):].strip()
            break

    app_name = re.sub(r"^(the|my)\s+", "", clean).strip()
    app_name = re.sub(r"\s+(app|application|program)$", "", app_name).strip()

    if not app_name:
        msg = "Which application would you like me to close?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    if app_name not in PROCESS_MAP:
        msg = f"'{app_name}' allowed close list mein nahi hai."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    targets = [t for t in PROCESS_MAP[app_name] if t.lower() not in _CRITICAL_PROCESSES]
    if not targets:
        msg = f"System process '{app_name}' ko close karna blocked hai."
        return {"success": False, "message": msg}

    if not confirmed:
        return {
            "success": False,
            "require_confirmation": True,
            "message": f"Confirm karein: kya main '{app_name}' ko close kar doon?",
            "pending_action": {"type": "close_app", "query": query, "app_name": app_name},
        }

    closed_count = 0
    for proc in psutil.process_iter(['name', 'pid']):
        try:
            if proc.info['name'] and proc.info['name'].lower() in [t.lower() for t in targets]:
                proc.kill()
                closed_count += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass

    if closed_count > 0:
        msg = f"Closed {app_name} successfully."
        success = True
    else:
        msg = f"{app_name} is not currently running."
        success = False

    if speak_out:
        speak(msg)
    log_command(query, msg)
    return {"success": success, "message": msg, "closed_processes": closed_count}


def get_battery_status(speak_out=True):
    try:
        battery = psutil.sensors_battery()
        if battery is None:
            msg = "Battery information unavailable. System is running on AC power or desktop computer."
            data = {"percent": 100, "plugged": True, "power_plugged": True}
        else:
            percent = battery.percent
            plugged = "charging or plugged in" if battery.power_plugged else "running on battery"
            msg = f"Your battery is currently at {percent} percent and is {plugged}."
            data = {"percent": percent, "plugged": battery.power_plugged, "power_plugged": battery.power_plugged}

        if speak_out:
            speak(msg)
        return {"success": True, "message": msg, "data": data}
    except Exception as e:
        log_error("Battery check error", e)
        msg = "Unable to retrieve battery status."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}


def get_system_status(speak_out=True):
    try:
        cpu_usage = psutil.cpu_percent(interval=0.2)
        ram = psutil.virtual_memory()
        ram_percent = ram.percent
        ram_available_gb = round(ram.available / (1024 ** 3), 2)
        ram_total_gb = round(ram.total / (1024 ** 3), 2)
        ram_used_gb = round((ram.total - ram.available) / (1024 ** 3), 2)

        msg = f"CPU usage is at {cpu_usage} percent. RAM usage is at {ram_percent} percent ({ram_used_gb} GB used out of {ram_total_gb} GB)."
        if speak_out:
            speak(msg)
        return {
            "success": True,
            "message": msg,
            "data": {
                "cpu_usage": cpu_usage,
                "ram_percent": ram_percent,
                "ram_used_gb": ram_used_gb,
                "ram_total_gb": ram_total_gb,
                "ram_available_gb": ram_available_gb
            }
        }
    except Exception as e:
        log_error("System status error", e)
        msg = "Unable to retrieve CPU and RAM usage."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}


def get_disk_usage(speak_out=True):
    try:
        disk = psutil.disk_usage('/')
        total_gb = round(disk.total / (1024 ** 3), 2)
        used_gb = round(disk.used / (1024 ** 3), 2)
        free_gb = round(disk.free / (1024 ** 3), 2)
        percent = disk.percent

        msg = f"Disk usage: {percent} percent used. Total: {total_gb} GB, Used: {used_gb} GB, Free space: {free_gb} GB."
        if speak_out:
            speak(msg)
        return {
            "success": True,
            "message": msg,
            "data": {
                "total_gb": total_gb,
                "used_gb": used_gb,
                "free_gb": free_gb,
                "percent": percent
            }
        }
    except Exception as e:
        log_error("Disk usage error", e)
        msg = "Unable to retrieve disk usage."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}


def get_system_info(speak_out=True):
    try:
        os_name = platform.system()
        os_release = platform.release()
        os_version = platform.version()
        arch = platform.architecture()[0]
        processor = platform.processor() or "x86/x64 Processor"
        cores = psutil.cpu_count(logical=True)
        ram_total = round(psutil.virtual_memory().total / (1024 ** 3), 2)

        msg = f"Operating System: {os_name} {os_release} ({arch}). Processor: {processor} with {cores} cores. Total Installed RAM: {ram_total} GB."
        if speak_out:
            speak(f"You are running {os_name} {os_release} with {ram_total} GB of RAM and a {cores} core processor.")
        return {
            "success": True,
            "message": msg,
            "data": {
                "os": os_name,
                "release": os_release,
                "version": os_version,
                "arch": arch,
                "processor": processor,
                "cores": cores,
                "ram_total_gb": ram_total
            }
        }
    except Exception as e:
        log_error("System info error", e)
        msg = "Unable to retrieve system information."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}


def control_volume(query, speak_out=True):
    def press_vk(vk_code, count=1):
        for _ in range(count):
            ctypes.windll.user32.keybd_event(vk_code, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk_code, 0, 2, 0)
            time.sleep(0.05)

    if "up" in query or "increase" in query:
        press_vk(VK_VOLUME_UP, 5)
        msg = "Volume increased."
        action = "up"
    elif "down" in query or "decrease" in query:
        press_vk(VK_VOLUME_DOWN, 5)
        msg = "Volume decreased."
        action = "down"
    elif "mute" in query or "unmute" in query:
        press_vk(VK_VOLUME_MUTE, 1)
        msg = "Toggled volume mute."
        action = "mute"
    else:
        press_vk(VK_VOLUME_UP, 3)
        msg = "Adjusted volume."
        action = "adjust"

    if speak_out:
        speak(msg)
    log_command(query, msg)
    return {"success": True, "message": msg, "action": action}


def control_brightness(query, speak_out=True):
    try:
        current_val = 50
        if sbc:
            try:
                current = sbc.get_brightness()
                current_val = current[0] if isinstance(current, list) and current else 50
            except Exception:
                pass

        if "increase" in query or "up" in query or "more" in query:
            new_val = min(100, current_val + 20)
        elif "decrease" in query or "down" in query or "less" in query:
            new_val = max(0, current_val - 20)
        elif "max" in query or "full" in query:
            new_val = 100
        elif "min" in query or "low" in query:
            new_val = 10
        elif any(char.isdigit() for char in query):
            import re
            m = re.search(r"\d+", query)
            new_val = int(m.group(0)) if m else 50
            new_val = max(0, min(100, new_val))
        else:
            new_val = 50

        if sbc:
            try:
                sbc.set_brightness(new_val)
            except Exception:
                pass

        msg = f"Screen brightness set to {new_val} percent."
        if speak_out:
            speak(msg)
        log_command(query, msg)
        return {"success": True, "message": msg, "brightness": new_val}
    except Exception as e:
        log_error("Brightness control error", e)
        msg = "Unable to adjust screen brightness on this monitor."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}


def lock_pc(confirmed=False, speak_out=True):
    if not confirmed:
        return {
            "success": False,
            "require_confirmation": True,
            "message": "Confirm karein: kya main PC lock kar doon?",
            "pending_action": {"type": "lock_pc"},
        }
    msg = "Locking PC workstation."
    if speak_out:
        speak(msg)
    log_command("lock pc", msg)
    try:
        ctypes.windll.user32.LockWorkStation()
        return {"success": True, "message": msg}
    except Exception as e:
        log_error("Lock workstation error", e)
        return {"success": False, "message": "Failed to lock PC.", "error": str(e)}


def sleep_pc(confirmed=False, speak_out=True):
    if not confirmed:
        return {
            "success": False,
            "require_confirmation": True,
            "message": "Confirm karein: kya main PC ko sleep mode mein daal doon?",
            "pending_action": {"type": "sleep_pc"},
        }
    msg = "Triggering PC sleep mode."
    if speak_out:
        speak(msg)
    log_command("sleep pc", msg)
    try:
        subprocess.run(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], check=False)
        return {"success": True, "message": msg}
    except Exception as e:
        log_error("Sleep PC error", e)
        return {"success": False, "message": "Failed to put PC to sleep.", "error": str(e)}


def hibernate_pc(confirmed=False, speak_out=True):
    if not confirmed:
        return {
            "success": False,
            "require_confirmation": True,
            "message": "Confirm karein: kya main PC ko hibernate kar doon?",
            "pending_action": {"type": "hibernate_pc"},
        }
    msg = "Triggering PC hibernation."
    if speak_out:
        speak(msg)
    log_command("hibernate pc", msg)
    try:
        subprocess.run(["shutdown", "/h"], check=False)
        return {"success": True, "message": msg}
    except Exception as e:
        log_error("Hibernate PC error", e)
        return {"success": False, "message": "Failed to hibernate PC.", "error": str(e)}


def empty_recycle_bin(confirmed=False, speak_out=True):
    if not confirmed:
        return {
            "success": False,
            "require_confirmation": True,
            "message": "Confirm karein: kya main Recycle Bin permanently empty kar doon?",
            "pending_action": {"type": "empty_recycle_bin"},
        }
    try:
        ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 7)
        msg = "Recycle bin emptied successfully."
        if speak_out:
            speak(msg)
        log_command("empty recycle bin", msg)
        return {"success": True, "message": msg}
    except Exception as e:
        log_error("Empty recycle bin error", e)
        msg = "Unable to empty recycle bin."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}


def get_windows_startup_status(startup_dir: str = None) -> dict:
    """Inspect user-controlled Windows Startup folder registration for BHUMI AI."""
    target_dir = startup_dir or os.path.join(
        os.environ.get("APPDATA", os.path.expanduser("~")),
        "Microsoft",
        "Windows",
        "Start Menu",
        "Programs",
        "Startup",
    )
    launcher = os.path.join(target_dir, "BHUMI_AI_Startup.bat")
    return {
        "enabled": os.path.exists(launcher),
        "launcher_path": launcher,
        "startup_dir": target_dir,
    }


def set_windows_autostart(enable: bool, startup_dir: str = None, companion_mode: bool = False) -> dict:
    """Create or remove user-controlled Windows Startup launcher pointing to start_bhumi.bat or start_companion.bat."""
    import db_store
    info = get_windows_startup_status(startup_dir=startup_dir)
    target_dir = info["startup_dir"]
    launcher = info["launcher_path"]
    target_script = "start_companion.bat" if companion_mode else "start_bhumi.bat"
    bat_target = os.path.abspath(os.path.join(os.getcwd(), target_script))

    try:
        if enable:
            os.makedirs(target_dir, exist_ok=True)
            with open(launcher, "w", encoding="utf-8") as f:
                f.write(f'@echo off\nstart "" /min "{bat_target}"\n')
            db_store.set_setting("windows_autostart_enabled", True)
            return {
                "success": True,
                "enabled": True,
                "launcher_path": launcher,
                "message": "Windows Startup auto-start enabled cleanly via BHUMI_AI_Startup.bat.",
            }
        else:
            if os.path.exists(launcher):
                os.remove(launcher)
            db_store.set_setting("windows_autostart_enabled", False)
            return {
                "success": True,
                "enabled": False,
                "launcher_path": launcher,
                "message": "Windows Startup auto-start disabled cleanly.",
            }
    except Exception as e:
        log_error("Windows autostart error", e)
        return {"success": False, "enabled": os.path.exists(launcher), "message": f"Startup configuration failed: {e}"}
