import datetime
import os
import re
from pathlib import Path
from PIL import ImageGrab
from logger import log_command, log_error
from voice import speak

SCREENSHOT_DIR = os.path.join(os.getcwd(), "Screenshots")
os.makedirs(SCREENSHOT_DIR, exist_ok=True)

PROTECTED_WORKSPACE_ITEMS = {
    ".env",
    ".env.example",
    ".git",
    ".gitignore",
    "requirements.txt",
    "data",
    "docs",
    "frontend",
    "tests",
    "assets",
    "logs",
    "run.py",
    "server.py",
    "assistant.py",
    "ai_gemini.py",
    "voice.py",
    "voice_models.py",
    "voice_pipeline.py",
    "system.py",
    "browser.py",
    "file_manager.py",
    "multimedia.py",
    "productivity.py",
    "utility.py",
    "weather.py",
    "news.py",
    "logger.py",
    "db_store.py",
    "whatsapp_service.py",
    "lifecycle.py",
    "personality.py",
    "ai_providers.py",
    "priority_tasks.py",
    "vision_ocr.py",
    "avatar_state.py",
    "desktop_companion.py",
    "perf_monitor.py",
    "proactive_engine.py",
    "start_bhumi.bat",
    "start_companion.bat",
}


def get_allowed_roots():
    """Return canonical directory roots safe for file operations."""
    home = os.path.expanduser("~")
    candidates = [
        os.getcwd(),
        os.path.join(home, "Desktop"),
        os.path.join(home, "Documents"),
        os.path.join(home, "Downloads"),
        os.path.join(home, "Pictures"),
    ]
    roots = []
    for c in candidates:
        try:
            roots.append(os.path.realpath(c))
        except Exception:
            pass
    return roots


def resolve_safe_path(raw_path: str, must_exist: bool = False, protect_core: bool = True):
    """
    Resolve raw_path safely inside allowed user/workspace roots and reject traversal
    or modification of protected application files. Returns (resolved_path, error_msg).
    """
    cleaned = (raw_path or "").strip().strip('"').strip("'")
    if not cleaned:
        return None, "Empty path provided."
    if "\x00" in cleaned:
        return None, "Invalid path characters."

    cwd_real = os.path.realpath(os.getcwd())
    candidate = cleaned if os.path.isabs(cleaned) else os.path.join(cwd_real, cleaned)
    resolved = os.path.realpath(candidate)

    allowed = False
    for root in get_allowed_roots():
        try:
            if os.path.commonpath([root, resolved]) == root:
                allowed = True
                break
        except ValueError:
            continue

    if not allowed:
        return None, "Access denied: path must stay within workspace or Desktop/Documents/Downloads/Pictures."

    if protect_core:
        try:
            if os.path.commonpath([cwd_real, resolved]) == cwd_real:
                rel = os.path.relpath(resolved, cwd_real)
                top_part = rel.split(os.sep)[0].lower()
                if rel == "." or top_part in {p.lower() for p in PROTECTED_WORKSPACE_ITEMS}:
                    return None, f"Access denied: '{top_part}' is a protected application file or folder."
        except ValueError:
            pass

    if must_exist and not os.path.exists(resolved):
        return None, f"Path '{cleaned}' does not exist."

    return resolved, None


def open_special_folder(folder_name, speak_out=True):
    from system import _launch_app
    user_home = os.path.expanduser("~")
    folder_map = {
        "downloads": os.path.join(user_home, "Downloads"),
        "documents": os.path.join(user_home, "Documents"),
        "desktop": os.path.join(user_home, "Desktop"),
        "pictures": os.path.join(user_home, "Pictures"),
        "photos": os.path.join(user_home, "Pictures"),
    }

    target_dir = folder_map.get(folder_name.lower().strip())
    if target_dir and os.path.exists(target_dir):
        success, status = _launch_app(target_dir)
        if success:
            msg = f"Opening {folder_name.capitalize()} folder."
            if speak_out:
                speak(msg)
            log_command(f"open {folder_name}", f"Opened folder {target_dir}")
            return {"success": True, "message": msg, "folder": target_dir}
        elif status == "isolated_desktop":
            msg = f"{folder_name.capitalize()} folder background web session se directly open nahi ho sakta."
            return {"success": False, "desktop_isolated": True, "message": msg, "folder": target_dir}
        else:
            msg = f"Could not open {folder_name} folder."
            if speak_out:
                speak(msg)
            return {"success": False, "message": msg}
    else:
        msg = f"Folder {folder_name} not found."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}


def search_file(query, speak_out=True):
    filename = query.replace("search file", "").replace("find file", "").replace("search", "").strip()
    if not filename:
        msg = "What is the name of the file you want to search for?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "files": []}

    if speak_out:
        speak(f"Searching for {filename}...")
    user_home = os.path.expanduser("~")
    matches = []

    search_roots = [
        os.path.join(user_home, "Desktop"),
        os.path.join(user_home, "Downloads"),
        os.path.join(user_home, "Documents"),
        os.getcwd()
    ]

    for root_dir in search_roots:
        if os.path.exists(root_dir):
            for root, dirs, files in os.walk(root_dir):
                for f in files:
                    if filename.lower() in f.lower():
                        matches.append(os.path.join(root, f))
                        if len(matches) >= 10:
                            break
                if len(matches) >= 10:
                    break

    if matches:
        msg = f"Found {len(matches)} matching file(s)."
        if speak_out:
            speak(msg)
        log_command(query, f"Found {len(matches)} files matching {filename}")
        return {"success": True, "message": msg, "files": matches}
    else:
        msg = f"No file matching '{filename}' was found in standard directories."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "files": []}


def create_folder(query, speak_out=True):
    folder_name = query.replace("create folder", "").replace("new folder", "").replace("make folder", "").strip()
    if not folder_name:
        msg = "What should the new folder be named?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    target_path, err = resolve_safe_path(folder_name, must_exist=False, protect_core=True)
    if err:
        if speak_out:
            speak(err)
        return {"success": False, "message": err}

    try:
        os.makedirs(target_path, exist_ok=True)
        msg = f"Folder '{os.path.basename(target_path)}' created successfully."
        if speak_out:
            speak(msg)
        log_command(query, msg)
        return {"success": True, "message": msg, "path": target_path}
    except Exception as e:
        log_error(f"Create folder error for {folder_name}", e)
        msg = f"Failed to create folder {folder_name}."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}


def delete_file(query, confirmed=False, speak_out=True):
    filename = query.replace("delete file", "").replace("remove file", "").strip()
    if not filename:
        msg = "Which file would you like to delete?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    filepath, err = resolve_safe_path(filename, must_exist=True, protect_core=True)
    if err:
        if speak_out:
            speak(err)
        return {"success": False, "message": err}

    if not confirmed:
        if speak_out:
            speak(f"Are you sure you want to permanently delete {os.path.basename(filepath)}?")
            confirm = input(f"Confirm deletion of '{filepath}' (yes/no): ").strip().lower()
            if confirm not in ["yes", "y"]:
                msg = "File deletion cancelled."
                speak(msg)
                return {"success": False, "message": msg}
        else:
            return {
                "success": False,
                "message": f"Confirm karein: kya main '{os.path.basename(filepath)}' ko permanently delete kar doon?",
                "require_confirmation": True,
                "pending_action": {"type": "delete_file", "query": query, "filepath": filepath},
                "filepath": filepath,
            }

    try:
        os.remove(filepath)
        msg = f"File {os.path.basename(filepath)} deleted successfully."
        if speak_out:
            speak(msg)
        log_command(query, msg)
        return {"success": True, "message": msg}
    except Exception as e:
        log_error(f"File deletion error for {filepath}", e)
        msg = "Failed to delete file."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}


def rename_file(query, confirmed=False, speak_out=True):
    parts = query.replace("rename file", "").replace("rename", "").strip().split(" to ")
    if len(parts) < 2:
        msg = "Please specify rename command as: rename file [old name] to [new name]"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    old_name = parts[0].strip()
    new_name = parts[1].strip()

    old_path, old_err = resolve_safe_path(old_name, must_exist=True, protect_core=True)
    if old_err:
        if speak_out:
            speak(old_err)
        return {"success": False, "message": old_err}

    new_path, new_err = resolve_safe_path(new_name, must_exist=False, protect_core=True)
    if new_err:
        if speak_out:
            speak(new_err)
        return {"success": False, "message": new_err}

    if os.path.exists(new_path) and not confirmed:
        return {
            "success": False,
            "require_confirmation": True,
            "message": f"'{os.path.basename(new_path)}' already exists. Confirm karein kya overwrite karna hai?",
            "pending_action": {"type": "rename_file", "query": query, "old_path": old_path, "new_path": new_path},
        }

    try:
        os.rename(old_path, new_path)
        msg = f"Renamed '{os.path.basename(old_path)}' to '{os.path.basename(new_path)}' successfully."
        if speak_out:
            speak(msg)
        log_command(query, msg)
        return {"success": True, "message": msg}
    except Exception as e:
        log_error(f"Rename error: {old_name} -> {new_name}", e)
        msg = "Failed to rename file."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}


def take_screenshot(speak_out=True):
    from system import is_interactive_desktop
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"screenshot_{timestamp}.png"
    filepath = os.path.join(SCREENSHOT_DIR, filename)

    try:
        screenshot = None
        for grabber in (
            lambda: __import__("pyautogui").screenshot(),
            lambda: ImageGrab.grab(all_screens=True),
            lambda: ImageGrab.grab(),
        ):
            try:
                screenshot = grabber()
                if screenshot is not None:
                    break
            except Exception:
                continue

        if screenshot is None:
            raise RuntimeError("screen grab failed")

        screenshot.save(filepath)
        msg = f"Screenshot saved as {filename}."
        if speak_out:
            speak("Screenshot captured successfully.")
        log_command("take screenshot", msg)
        return {
            "success": True,
            "message": msg,
            "filename": filename,
            "filepath": filepath,
            "url": f"/Screenshots/{filename}"
        }
    except Exception as e:
        log_error("Screenshot error", e)
        if not is_interactive_desktop():
            msg = "Background web mode mein OS screen capture available nahi hai."
        else:
            msg = "Screenshot capture nahi ho paya."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "desktop_isolated": not is_interactive_desktop(), "error": str(e)}


def organize_folder(folder_name_or_path: str = "downloads", confirmed: bool = False, speak_out: bool = True) -> dict:
    """Safely organize loose files inside Downloads/Desktop/Documents (or safe subdir) into typed subfolders."""
    user_home = os.path.expanduser("~")
    alias_map = {
        "downloads": os.path.join(user_home, "Downloads"),
        "desktop": os.path.join(user_home, "Desktop"),
        "documents": os.path.join(user_home, "Documents"),
        "pictures": os.path.join(user_home, "Pictures"),
    }
    raw = (folder_name_or_path or "downloads").strip().lower()
    raw_clean = re.sub(r"\b(organize|clean|sort|folder|directory|files)\b", "", raw, flags=re.IGNORECASE).strip() or "downloads"
    target = alias_map.get(raw_clean, raw_clean)

    resolved, err = resolve_safe_path(target, must_exist=True, protect_core=True)
    if err or not os.path.isdir(resolved):
        return {"success": False, "message": err or f"Valid folder nahi mila: {target}"}

    ext_groups = {
        "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"},
        "Documents": {".pdf", ".docx", ".doc", ".txt", ".xlsx", ".csv", ".pptx", ".md"},
        "Videos": {".mp4", ".mkv", ".avi", ".mov"},
        "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
        "Audio": {".mp3", ".wav", ".aac", ".ogg"},
    }
    candidates = [f for f in os.listdir(resolved) if os.path.isfile(os.path.join(resolved, f))]
    plan = []
    for fname in candidates:
        ext = os.path.splitext(fname)[1].lower()
        dest_cat = next((cat for cat, exts in ext_groups.items() if ext in exts), None)
        if dest_cat:
            plan.append((fname, dest_cat))

    if not plan:
        return {"success": True, "moved": 0, "message": f"'{os.path.basename(resolved)}' mein organize karne ke liye koi loose file nahi mili."}

    if not confirmed:
        return {
            "success": False,
            "require_confirmation": True,
            "message": f"Confirm karein: '{os.path.basename(resolved)}' mein {len(plan)} file(s) ko categories (Images/Documents/etc.) mein move kar doon?",
            "pending_action": {"type": "organize_folder", "folder": resolved},
            "planned_count": len(plan),
        }

    moved = 0
    for fname, cat in plan:
        src = os.path.join(resolved, fname)
        dst_dir = os.path.join(resolved, cat)
        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, fname)
        if not os.path.exists(dst):
            os.replace(src, dst)
            moved += 1

    msg = f"'{os.path.basename(resolved)}' ke {moved} file(s) safely organize ho gaye."
    if speak_out:
        speak(msg)
    log_command("organize folder", msg)
    return {"success": True, "moved": moved, "folder": resolved, "message": msg}
