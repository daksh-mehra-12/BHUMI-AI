import os
import re
import subprocess
import urllib.parse
import webbrowser
import httpx
from bs4 import BeautifulSoup
from logger import log_command, log_error
from system import is_interactive_desktop, spawn_on_default_desktop
from voice import speak

WEBSITE_MAP = {
    "youtube": ("YouTube", "https://www.youtube.com"),
    "google": ("Google", "https://www.google.com"),
    "gmail": ("Gmail", "https://mail.google.com"),
    "mail": ("Gmail", "https://mail.google.com"),
    "github": ("GitHub", "https://github.com"),
    "linkedin": ("LinkedIn", "https://www.linkedin.com"),
    "instagram": ("Instagram", "https://www.instagram.com"),
    "insta": ("Instagram", "https://www.instagram.com"),
    "facebook": ("Facebook", "https://www.facebook.com"),
    "whatsapp": ("WhatsApp Web", "https://web.whatsapp.com"),
    "chatgpt": ("ChatGPT", "https://chatgpt.com"),
    "spotify": ("Spotify", "https://open.spotify.com"),
    "netflix": ("Netflix", "https://www.netflix.com"),
    "amazon": ("Amazon", "https://www.amazon.in"),
    "flipkart": ("Flipkart", "https://www.flipkart.com"),
    "twitter": ("X (Twitter)", "https://x.com"),
    "x": ("X (Twitter)", "https://x.com"),
    "reddit": ("Reddit", "https://www.reddit.com"),
    "stackoverflow": ("Stack Overflow", "https://stackoverflow.com"),
    "stack overflow": ("Stack Overflow", "https://stackoverflow.com"),
    "canva": ("Canva", "https://www.canva.com"),
    "play store": ("Google Play Store", "https://play.google.com/store"),
    "wikipedia": ("Wikipedia", "https://www.wikipedia.org"),
    "maps": ("Google Maps", "https://maps.google.com"),
    "google maps": ("Google Maps", "https://maps.google.com"),
}


def _launch_url(url: str) -> bool:
    """
    Launch URL directly into the user's default browser on 'WinSta0\\Default'.
    Returns True if launched at OS level, False when running under tests or when delegated to web UI.
    """
    import db_store

    print(f"[LAUNCH_URL] Target URL requested: '{url}'")
    if not str(url or "").lower().startswith(("http://", "https://", "mailto:")):
        return False
    if not bool(db_store.get_setting("allow_browser_automation", True)):
        print("[LAUNCH_URL] Browser automation permission disabled in settings; delegating to frontend.")
        return False
    if not is_interactive_desktop():
        print("[LAUNCH_URL] Isolated desktop detected; delegating tab launch to web frontend.")
        return False

    if os.name == "nt":
        safe_url = url.replace("'", "''")
        # 1. Spawn via win32process CreateProcessW targeting WinSta0\Default (works even from launcher sub-desktops)
        cmd = f'powershell.exe -NoProfile -WindowStyle Hidden -Command "Start-Process \'{safe_url}\'"'
        ok, pid, method = spawn_on_default_desktop(cmd, hide_console=True)
        if ok:
            print(f"[LAUNCH_URL] WinSta0\\Default ({method}) launched PID {pid} for {url}")
            return True

        # 2. Windows cmd start fallback via WinSta0\Default
        ok_cmd, pid_cmd, m_cmd = spawn_on_default_desktop(f'cmd.exe /c start "" "{url}"', hide_console=True)
        if ok_cmd:
            print(f"[LAUNCH_URL] cmd WinSta0\\Default ({m_cmd}) launched PID {pid_cmd}")
            return True

    # 3. Standard library webbrowser fallback
    try:
        webbrowser.open(url, new=2)
        return True
    except Exception as e:
        print(f"[LAUNCH_URL] webbrowser fallback exception: {e}")
        return False


def _open_url_result(url: str, msg: str, log_key: str, speak_out=True, extra=None, tts_text: str = "") -> dict:
    """Unified helper to open a URL, log it, and return structured response metadata."""
    if speak_out:
        speak(msg)
    server_opened = _launch_url(url)
    log_command(log_key, msg)
    res = {
        "success": True,
        "message": msg,
        "tts_text": tts_text or msg,
        "url": url,
        "server_opened": server_opened,
    }
    if extra:
        res.update(extra)
    return res


def open_website(site_or_url: str, speak_out=True) -> dict:
    """Open any known website name from WEBSITE_MAP or direct domain/URL."""
    key = site_or_url.lower().strip()
    if key in WEBSITE_MAP:
        display_name, url = WEBSITE_MAP[key]
        return _open_url_result(
            url,
            f"{display_name} open kar rahi hoon!",
            f"open {key}",
            speak_out=speak_out,
            tts_text=f"{display_name} open कर रही हूँ!",
        )

    if key.startswith(("http://", "https://")):
        url = site_or_url.strip()
        return _open_url_result(url, f"{url} open kar rahi hoon!", f"open {url}", speak_out=speak_out)

    if "." in key and " " not in key:
        url = f"https://{key}"
        return _open_url_result(url, f"{key} open kar rahi hoon!", f"open {key}", speak_out=speak_out)

    return {"success": False, "message": f"Website '{site_or_url}' nahi mili."}


def search_youtube(query, speak_out=True):
    term = query.replace("search youtube for", "").replace("search youtube", "").replace("youtube search", "").strip()
    if not term:
        msg = "YouTube par kya search karun?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "tts_text": "YouTube पर क्या search करूँ?"}

    url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(term)}"
    return _open_url_result(
        url,
        f"YouTube par {term} search kar rahi hoon!",
        query,
        speak_out=speak_out,
        extra={"term": term},
        tts_text=f"YouTube पर {term} search कर रही हूँ!",
    )


def play_youtube_music(query, speak_out=True):
    clean = query.lower().strip()
    # Strip conversational wrappers like "open play song" or "play to you song"
    clean = re.sub(r"^(?:open|please|zara|bhai|yaar)\s+", "", clean).strip()
    prefixes = [
        "play me a song", "play a song", "play some music", "play song", "play songs", "play music", "play",
        "koi gana sunao", "koi gana bajao", "koi gana chalao", "koi gana lagao", "koi gana",
        "gana sunao", "gana bajao", "gana chalao", "gana lagao", "gaana bajao", "gaana chalao", "gaana sunao",
        "song sunao", "song bajao", "song chalao", "song play karo", "song", "songs",
        "music chalao", "music bajao", "music",
        "गाना चलाओ", "गाना बजाओ", "गाना सुनाओ", "कोई गाना चलाओ", "गाना", "गीत चलाओ", "गीत", "संगीत"
    ]
    for p in prefixes:
        if clean.startswith(p + " "):
            clean = clean[len(p):].strip()
            break
        elif clean.startswith(p):
            clean = clean[len(p):].strip()
            break

    suffixes = [
        " chalao", " bajao", " sunao", " lagao", " play karo", " song", " songs", " music",
        " चलाओ", " बजाओ", " सुनाओ", " लगाओ"
    ]
    for s in suffixes:
        if clean.endswith(s):
            clean = clean[:-len(s)].strip()

    clean = re.sub(r"^(ka|ke|ki|koi|accha|achha|naya|latest|to you|for me)\s+", "", clean).strip()
    clean = re.sub(r"^(song|songs|music)\s+", "", clean).strip()
    clean = re.sub(r"\s+(ka|ke|ki|chala do|baja do|suna do)$", "", clean).strip()

    song_name = clean.strip()
    if not song_name or len(song_name) < 2 or song_name in ("open", "play", "open play"):
        song_name = "trending songs"

    search_query = song_name if ("song" in song_name or "music" in song_name) else f"{song_name} song"
    url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(search_query)}"
    return _open_url_result(
        url,
        f"YouTube par {song_name} play kar rahi hoon!",
        query,
        speak_out=speak_out,
        extra={"song": song_name},
        tts_text=f"YouTube पर {song_name} play कर रही हूँ!",
    )


def search_github(query, speak_out=True):
    term = query.replace("search github for", "").replace("search github", "").replace("github search", "").strip()
    if not term:
        msg = "What would you like me to search on GitHub?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    url = f"https://github.com/search?q={urllib.parse.quote(term)}"
    return _open_url_result(url, f"Searching GitHub for {term}.", query, speak_out=speak_out, extra={"term": term})


def search_linkedin(query, speak_out=True):
    term = query.replace("search linkedin for", "").replace("search linkedin", "").replace("linkedin search", "").strip()
    if not term:
        msg = "What would you like me to search on LinkedIn?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    url = f"https://www.linkedin.com/search/results/all/?keywords={urllib.parse.quote(term)}"
    return _open_url_result(url, f"Searching LinkedIn for {term}.", query, speak_out=speak_out, extra={"term": term})


def search_stackoverflow(query, speak_out=True):
    term = query.replace("search stack overflow for", "").replace("search stackoverflow for", "").replace("search stack overflow", "").replace("search stackoverflow", "").strip()
    if not term:
        msg = "What code query would you like to search on Stack Overflow?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    url = f"https://stackoverflow.com/search?q={urllib.parse.quote(term)}"
    return _open_url_result(url, f"Searching Stack Overflow for {term}.", query, speak_out=speak_out, extra={"term": term})


def open_google_maps(query, speak_out=True):
    location = query.replace("open google maps", "").replace("google maps", "").replace("maps", "").strip()
    if location and location not in ["open", "search"]:
        msg = f"Opening Google Maps for {location}."
        url = f"https://www.google.com/maps/search/{urllib.parse.quote(location)}"
    else:
        msg = "Opening Google Maps."
        url = "https://maps.google.com"

    return _open_url_result(url, msg, query, speak_out=speak_out, extra={"location": location})


def _extract_ddg_url(href: str) -> str:
    if not href:
        return ""
    if "uddg=" in href:
        parsed = urllib.parse.urlparse(href)
        qs = urllib.parse.parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return qs["uddg"][0]
    if href.startswith("//"):
        return "https:" + href
    return href


def research_web(query: str, max_results: int = 4, speak_out: bool = True) -> dict:
    """
    Perform real HTTP web search (DuckDuckGo HTML) + BeautifulSoup snippet extraction
    and return verified source links alongside a concise summary.
    """
    term = query
    for p in ("research on", "research about", "web research", "research", "deep search", "search internet for", "google search", "search for"):
        term = re.sub(rf"\b{re.escape(p)}\b", "", term, flags=re.IGNORECASE)
    term = term.strip()
    if not term:
        msg = "Kis topic par web research karun?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "sources": []}

    search_url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(term)}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"
    }
    sources = []
    try:
        with httpx.Client(timeout=8.0, follow_redirects=True, trust_env=False) as client:
            res = client.get(search_url, headers=headers)
        if res.status_code == 200:
            soup = BeautifulSoup(res.text, "html.parser")
            for block in soup.select(".result"):
                a = block.select_one("a.result__a")
                snip = block.select_one(".result__snippet")
                if not a:
                    continue
                url = _extract_ddg_url(a.get("href", ""))
                title = a.get_text(" ", strip=True)
                snippet = snip.get_text(" ", strip=True) if snip else ""
                if title and url.startswith(("http://", "https://")):
                    sources.append({"title": title, "url": url, "snippet": snippet})
                    if len(sources) >= max_results:
                        break
    except Exception as e:
        log_error(f"Web research error for '{term}'", e)

    if not sources:
        fallback_url = f"https://www.google.com/search?q={urllib.parse.quote(term)}"
        msg = f"'{term}' par live web results abhi fetch nahi ho paaye; aap direct search link dekh sakte hain."
        return {
            "success": False,
            "query": term,
            "url": fallback_url,
            "sources": [],
            "message": msg,
        }

    digest_lines = [f"{i+1}. {s['title']}: {s['snippet']} ({s['url']})" for i, s in enumerate(sources)]
    summary = f"'{term}' ke top web research results:\n" + "\n".join(digest_lines[:3])

    if os.getenv("GEMINI_API_KEY", "").strip():
        try:
            import ai_gemini
            ai_summary = ai_gemini.summarize_text_prompt(
                f"Summarize these search results about '{term}' in 2-3 clear Hinglish sentences accurately using ONLY these snippets:\n"
                + "\n".join(digest_lines)
            )
            if ai_summary:
                summary = ai_summary
        except Exception:
            pass

    if speak_out:
        speak(summary)
    try:
        import db_store
        db_store.init_db()
        saved_note = db_store.add_research_note(term, summary, sources)
    except Exception:
        saved_note = None
    log_command(f"research {term}", f"Fetched {len(sources)} sources")
    return {
        "success": True,
        "query": term,
        "summary": summary,
        "message": summary,
        "sources": sources,
        "research_note": saved_note,
        "url": sources[0]["url"],
    }
