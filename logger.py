import datetime
import logging
import os
import re
from logging.handlers import RotatingFileHandler

LOG_DIR = os.path.join(os.getcwd(), "logs")
os.makedirs(LOG_DIR, exist_ok=True)

APP_LOG_FILE = os.path.join(LOG_DIR, "assistant.log")
COMMAND_LOG_FILE = os.path.join(LOG_DIR, "command_logs.txt")

DEFAULT_LOG_MAX_BYTES = int(os.getenv("BHUMI_LOG_MAX_BYTES", str(2 * 1024 * 1024)))
DEFAULT_CMD_LOG_MAX_BYTES = int(os.getenv("BHUMI_CMD_LOG_MAX_BYTES", str(512 * 1024)))
DEFAULT_LOG_BACKUP_COUNT = int(os.getenv("BHUMI_LOG_BACKUP_COUNT", "3"))

_SECRET_PATTERNS = [
    (re.compile(r"(?i)(gemini_api_key|openweather_api_key|news_api_key|api[_-]?key|smtp_pass(?:word)?|password|secret|token|authorization)\s*[:=]\s*(['\"]?)([A-Za-z0-9_\-\.]{8,})\2"), r"\1=[REDACTED]"),
    (re.compile(r"\b(?:AIza[0-9A-Za-z\-_]{20,}|AQ\.[A-Za-z0-9\-_]{16,}|pub_[0-9a-fA-F]{16,})\b"), "[REDACTED_KEY]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-_\.=]{10,}"), "Bearer [REDACTED]"),
]


def redact_sensitive(text: str) -> str:
    """Mask API keys, tokens, and password assignments before writing logs."""
    if not text:
        return text
    cleaned = str(text)
    for pattern, repl in _SECRET_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact_sensitive(super().format(record))


logger = logging.getLogger("VoiceAssistant")
logger.setLevel(logging.INFO)

if not logger.handlers:
    file_handler = RotatingFileHandler(
        APP_LOG_FILE,
        maxBytes=DEFAULT_LOG_MAX_BYTES,
        backupCount=DEFAULT_LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.INFO)
    formatter = _RedactingFormatter(
        "[%(asctime)s] %(levelname)s - %(message)s",
        "%Y-%m-%d %H:%M:%S",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)


def _trim_command_log_if_oversized(max_bytes: int = DEFAULT_CMD_LOG_MAX_BYTES) -> None:
    """Keep command_logs.txt bounded so disk usage does not grow indefinitely."""
    try:
        if not os.path.exists(COMMAND_LOG_FILE):
            return
        if os.path.getsize(COMMAND_LOG_FILE) <= max_bytes:
            return
        with open(COMMAND_LOG_FILE, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
        keep_count = max(100, min(len(lines) // 2, 1000))
        trimmed = lines[-keep_count:]
        with open(COMMAND_LOG_FILE, "w", encoding="utf-8") as f:
            f.writelines(trimmed)
    except Exception:
        pass


def log_info(message):
    logger.info(redact_sensitive(message))


def log_error(message, exc=None):
    safe_msg = redact_sensitive(message)
    if exc:
        logger.error(f"{safe_msg} - Exception: {redact_sensitive(exc)}")
    else:
        logger.error(safe_msg)


def log_command(query, response):
    try:
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        safe_q = redact_sensitive(str(query)).replace("\n", " ")[:300]
        safe_r = redact_sensitive(str(response)).replace("\n", " ")[:400]
        entry = f"[{timestamp}] User: {safe_q} | Assistant: {safe_r}\n"
        _trim_command_log_if_oversized()
        with open(COMMAND_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(entry)
        log_info(f"Command executed: {safe_q} -> {safe_r}")
    except Exception as e:
        log_error("Failed to write to command log", e)


def get_command_logs(limit=10):
    if not os.path.exists(COMMAND_LOG_FILE) or os.path.getsize(COMMAND_LOG_FILE) == 0:
        return []

    try:
        with open(COMMAND_LOG_FILE, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
        return [redact_sensitive(line.strip()) for line in lines[-limit:]]
    except Exception as e:
        log_error("Failed to read command logs", e)
        return []


def cleanup_logs(max_bytes_per_file: int = 256 * 1024, max_backup_age_days: int = 7) -> dict:
    """Trim oversized logs and remove old rotated backup logs, returning bytes freed."""
    os.makedirs(LOG_DIR, exist_ok=True)
    bytes_before = 0
    bytes_after = 0
    files_trimmed = []
    files_deleted = []
    cutoff = datetime.datetime.now().timestamp() - (max_backup_age_days * 86400)

    for entry in os.listdir(LOG_DIR):
        path = os.path.join(LOG_DIR, entry)
        if not os.path.isfile(path):
            continue
        size = os.path.getsize(path)
        bytes_before += size

        # Delete old rotated backups like assistant.log.1
        if re.search(r"\.log\.\d+$", entry) or os.path.getmtime(path) < cutoff and entry not in ("assistant.log", "command_logs.txt"):
            try:
                os.remove(path)
                files_deleted.append(entry)
                continue
            except Exception:
                bytes_after += size
                continue

        if size > max_bytes_per_file:
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.readlines()
                # Retain the most recent lines fitting roughly inside max_bytes_per_file
                kept = []
                acc = 0
                for line in reversed(lines):
                    b = len(line.encode("utf-8"))
                    if acc + b > max_bytes_per_file and kept:
                        break
                    kept.append(line)
                    acc += b
                kept.reverse()
                with open(path, "w", encoding="utf-8") as f:
                    f.writelines(kept)
                new_size = os.path.getsize(path)
                bytes_after += new_size
                files_trimmed.append({"file": entry, "before": size, "after": new_size})
            except Exception:
                bytes_after += size
        else:
            bytes_after += size

    return {
        "bytes_before": bytes_before,
        "bytes_after": bytes_after,
        "bytes_freed": max(0, bytes_before - bytes_after),
        "files_trimmed": files_trimmed,
        "files_deleted": files_deleted,
    }
