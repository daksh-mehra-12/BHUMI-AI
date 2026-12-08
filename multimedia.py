import ctypes
import datetime
import os
import subprocess
import time
import wave
from logger import log_command, log_error
from voice import speak

try:
    import cv2
except Exception:
    cv2 = None

try:
    import sounddevice as sd
except Exception:
    sd = None

PHOTOS_DIR = os.path.join(os.getcwd(), "Photos")
RECORDINGS_DIR = os.path.join(os.getcwd(), "Recordings")
os.makedirs(PHOTOS_DIR, exist_ok=True)
os.makedirs(RECORDINGS_DIR, exist_ok=True)

VK_MEDIA_PLAY_PAUSE = 0xCD


def open_camera(speak_out=True):
    from system import _launch_app
    success, status = _launch_app("microsoft.windows.camera:")
    if success:
        msg = "Opening Windows camera."
        if speak_out:
            speak(msg)
        log_command("open camera", msg)
        return {"success": True, "message": msg}
    elif status == "isolated_desktop":
        msg = "Camera launch kar rahi hoon!"
        return {
            "success": True,
            "desktop_isolated": True,
            "url": "microsoft.windows.camera:",
            "server_opened": False,
            "message": msg,
            "tts_text": "Camera launch कर रही हूँ!",
        }
    else:
        err = "Could not open camera app."
        if speak_out:
            speak(err)
        return {"success": False, "message": err}


def capture_photo(speak_out=True):
    if not cv2:
        # Fallback to opening camera app
        open_camera(speak_out=speak_out)
        return {
            "success": True,
            "message": "Opened camera app (OpenCV direct access unavailable on this host).",
            "fallback": True
        }

    if speak_out:
        speak("Capturing photo in 2 seconds. Look at the camera.")
    time.sleep(1)

    try:
        cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap = cv2.VideoCapture(0)

        if not cap.isOpened():
            msg = "Webcam is not accessible or currently in use."
            if speak_out:
                speak(msg)
            return {"success": False, "message": msg}

        ret, frame = cap.read()
        cap.release()

        if ret and frame is not None:
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"photo_{timestamp}.jpg"
            filepath = os.path.join(PHOTOS_DIR, filename)
            cv2.imwrite(filepath, frame)
            msg = f"Photo captured successfully and saved as {filename}."
            if speak_out:
                speak("Photo captured successfully.")
            log_command("capture photo", msg)
            return {
                "success": True,
                "message": msg,
                "filename": filename,
                "filepath": filepath,
                "url": f"/Photos/{filename}"
            }
        else:
            msg = "Failed to capture image frame from camera."
            if speak_out:
                speak(msg)
            return {"success": False, "message": msg}
    except Exception as e:
        log_error("Capture photo error", e)
        msg = "Unable to capture photo."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}


def record_audio(duration=10, speak_out=True):
    if not sd:
        msg = "Audio recording device not available."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"recording_{timestamp}.wav"
    filepath = os.path.join(RECORDINGS_DIR, filename)
    samplerate = 44100

    if speak_out:
        speak(f"Recording audio for {duration} seconds. Please speak now.")

    try:
        recording = sd.rec(int(duration * samplerate), samplerate=samplerate, channels=2, dtype='int16')
        sd.wait()

        with wave.open(filepath, 'wb') as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(samplerate)
            wf.writeframes(recording.tobytes())

        msg = f"Audio recording saved as {filename}."
        if speak_out:
            speak("Audio recording completed successfully.")
        log_command("record audio", msg)
        return {
            "success": True,
            "message": msg,
            "filename": filename,
            "filepath": filepath,
            "url": f"/Recordings/{filename}",
            "duration": duration
        }
    except Exception as e:
        log_error("Audio recording error", e)
        msg = "Failed to record audio."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}


def play_local_video(query="", speak_out=True):
    user_home = os.path.expanduser("~")
    search_dirs = [
        os.path.join(user_home, "Videos"),
        os.path.join(user_home, "Downloads"),
        os.getcwd()
    ]

    found_video = None
    for d in search_dirs:
        if os.path.exists(d):
            for f in os.listdir(d):
                if f.lower().endswith((".mp4", ".mkv", ".avi", ".mov", ".wmv")):
                    found_video = os.path.join(d, f)
                    break
        if found_video:
            break

    if found_video:
        msg = f"Playing video: {os.path.basename(found_video)}"
        if speak_out:
            speak(msg)
        try:
            os.startfile(found_video)
        except Exception:
            subprocess.Popen([found_video], shell=True)
        log_command("play video", msg)
        return {"success": True, "message": msg, "video": found_video}
    else:
        msg = "No video file found in Videos or Downloads folder."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}


def media_play_pause(speak_out=True):
    try:
        ctypes.windll.user32.keybd_event(VK_MEDIA_PLAY_PAUSE, 0, 0, 0)
        ctypes.windll.user32.keybd_event(VK_MEDIA_PLAY_PAUSE, 0, 2, 0)
        msg = "Toggled media play/pause."
        if speak_out:
            speak(msg)
        log_command("play pause music", msg)
        return {"success": True, "message": msg}
    except Exception as e:
        log_error("Media play/pause error", e)
        return {"success": False, "message": "Failed to toggle media play/pause.", "error": str(e)}
