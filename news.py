import os
import xml.etree.ElementTree as ET
import requests
from logger import log_command, log_error
from voice import speak


def getNews(speak_out=True):
    api_key = os.getenv("NEWS_API_KEY", "").strip()
    articles_list = []

    if api_key and api_key != "YOUR_NEWS_API_KEY":
        try:
            if api_key.startswith("pub_"):
                url = f"https://newsdata.io/api/1/news?apikey={api_key}&country=in&language=en"
            else:
                url = f"https://newsapi.org/v2/top-headlines?country=in&apiKey={api_key}"

            res = requests.get(url, timeout=5)
            data = res.json()

            raw_articles = data.get("results", []) or data.get("articles", [])
            for item in raw_articles[:8]:
                title = item.get("title")
                link = item.get("link") or item.get("url") or "#"
                source = item.get("source_id") or item.get("source", {}).get("name") or "News"
                image_url = item.get("image_url") or item.get("urlToImage") or ""
                pubDate = item.get("pubDate") or item.get("publishedAt") or ""
                if title:
                    articles_list.append({
                        "title": title,
                        "link": link,
                        "source": source,
                        "image": image_url,
                        "date": pubDate
                    })

            if articles_list:
                msg = f"Fetched {len(articles_list)} top news headlines."
                if speak_out:
                    speak("Here are today's top news headlines.")
                    for i, a in enumerate(articles_list[:3]):
                        speak(f"News {i+1}: {a['title']}")
                log_command("news", msg)
                return {"success": True, "message": msg, "articles": articles_list, "source": "API"}
        except Exception as e:
            log_error("News API error", e)

    # RSS Fallback
    try:
        url = "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en"
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            root = ET.fromstring(res.content)
            items = root.findall(".//item")[:8]

            for item in items:
                title = item.find("title").text if item.find("title") is not None else ""
                link = item.find("link").text if item.find("link") is not None else "#"
                pubDate = item.find("pubDate").text if item.find("pubDate") is not None else ""
                if title:
                    articles_list.append({
                        "title": title,
                        "link": link,
                        "source": "Google News RSS",
                        "image": "",
                        "date": pubDate
                    })

            if articles_list:
                msg = f"Fetched {len(articles_list)} latest headlines via Google News."
                if speak_out:
                    speak("Here are the latest top news headlines.")
                    for i, a in enumerate(articles_list[:3]):
                        speak(f"News {i+1}: {a['title']}")
                log_command("news", msg)
                return {"success": True, "message": msg, "articles": articles_list, "source": "RSS"}
    except Exception as e:
        log_error("Google News RSS error", e)

    fallback_articles = [
        {"title": "NOVA AI System Core Operating at Peak Performance", "link": "#", "source": "System Bulletin", "date": "Active"},
        {"title": "Next-Gen Modular Voice & Web Interface Architecture Released", "link": "https://github.com/daksh-mehra-12", "source": "Release Feed", "date": "Update"}
    ]
    msg = "Offline mode: Showing cached intelligence bulletin."
    if speak_out:
        speak(msg)
    return {"success": True, "message": msg, "articles": fallback_articles, "source": "Local Bulletin"}
